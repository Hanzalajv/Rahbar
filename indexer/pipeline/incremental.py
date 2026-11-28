"""Incremental update and archival engine (RAGOps Section 4.2.3 & 4.2.4).

Requirements:
  1. Re-running ingestion on an unchanged corpus embeds ZERO chunks.
  2. A changed document replaces ONLY its own chunks.
  3. A deleted document leaves ZERO orphan chunks in the vector store.
  4. A superseded version is archived to corpus/archive/ and excluded from retrieval through metadata.
  5. Rollback restores the archived document and reverts metadata.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .chunk import chunk
from .clean import clean
from .config import IndexerSettings
from .embed import embed
from .extract import extract
from .models import Document
from .store import get_client


@dataclass
class DocumentIngestionReport:
    source: str
    status: str       # "UNCHANGED", "NEW", "UPDATED", "DELETED", "SUPERSEDED"
    doc_version: str
    chunks_existing: int
    chunks_embedded: int
    chunks_stored: int
    chunks_deleted: int
    content_hash: str
    superseded: bool = False
    archived_to: str | None = None


@dataclass
class IncrementalRunReport:
    run_id: str
    timestamp: str
    total_documents: int
    total_chunks_in_store: int
    total_embedded: int
    total_added: int
    total_deleted: int
    documents: list[DocumentIngestionReport] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "summary": {
                "total_documents": self.total_documents,
                "total_chunks_in_store": self.total_chunks_in_store,
                "total_embedded": self.total_embedded,
                "total_added": self.total_added,
                "total_deleted": self.total_deleted,
            },
            "documents": [asdict(d) for d in self.documents],
        }


class IngestionLedger:
    """Persistent ledger tracking document hashes and chunk IDs to guarantee zero re-embedding."""

    def __init__(self, ledger_path: Path) -> None:
        self.ledger_path = ledger_path
        self.data: dict[str, Any] = {"version": 1, "documents": {}}
        self.load()

    def load(self) -> None:
        if self.ledger_path.exists():
            try:
                self.data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            except Exception:
                self.data = {"version": 1, "documents": {}}

    def save(self) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self.ledger_path.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def get_document(self, source: str) -> dict[str, Any] | None:
        return self.data.get("documents", {}).get(source)

    def update_document(
        self,
        source: str,
        content_hash: str,
        doc_version: str,
        chunk_ids: list[str],
        superseded: bool = False,
    ) -> None:
        self.data.setdefault("documents", {})[source] = {
            "content_hash": content_hash,
            "doc_version": doc_version,
            "chunk_count": len(chunk_ids),
            "chunk_ids": chunk_ids,
            "superseded": superseded,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        self.save()

    def remove_document(self, source: str) -> dict[str, Any] | None:
        doc = self.data.get("documents", {}).pop(source, None)
        self.save()
        return doc


def compute_doc_hash(file_path: Path, doc: Document) -> str:
    """Compute deterministic SHA-256 hash combining file content and metadata."""
    h = hashlib.sha256()
    if file_path.exists():
        with open(file_path, "rb") as f:
            while b := f.read(65536):
                h.update(b)
    else:
        for p in doc.pages:
            h.update(p.text.encode("utf-8"))
    h.update(str(doc.doc_version).encode("utf-8"))
    h.update(str(doc.superseded).encode("utf-8"))
    return h.hexdigest()


def run_incremental_ingestion(
    documents: list[tuple[Path, str, bool]],
    settings: IndexerSettings,
    ledger_path: Path | None = None,
    archive_dir: Path | None = None,
    client: Any | None = None,
) -> IncrementalRunReport:
    """Execute incremental ingestion:
      - 0 embeddings for unchanged documents
      - Selective chunk replacement for modified documents
      - Orphan chunk pruning for deleted documents
      - Metadata flagging and archival for superseded policies
    """
    if ledger_path is None:
        ledger_path = Path(settings.corpus_dir) / ".ledger.json"
    if archive_dir is None:
        archive_dir = Path("corpus/archive")
    archive_dir.mkdir(parents=True, exist_ok=True)

    ledger = IngestionLedger(ledger_path)
    if client is None:
        client = get_client(settings)

    # Ensure collection exists
    try:
        col = client.get_collection(settings.collection)
    except Exception:
        col = client.create_collection(
            name=settings.collection,
            metadata={
                "hnsw:space": "cosine",
                "embed_model": settings.embed_model,
                "dimension": 768,
            },
        )

    run_id = f"inc_{int(time.time())}"
    timestamp = datetime.now(timezone.utc).isoformat()
    total_embedded = 0
    total_added = 0
    total_deleted = 0
    doc_reports: list[DocumentIngestionReport] = []

    current_sources = {path.name for path, _, _ in documents}

    # Step 1: Process current verified documents
    for path, doc_version, superseded in documents:
        source_name = path.name
        doc = clean(extract(str(path), doc_version, superseded))
        curr_hash = compute_doc_hash(path, doc)

        existing_entry = ledger.get_document(source_name)

        # Check if unchanged
        if existing_entry and existing_entry.get("content_hash") == curr_hash:
            # UNCHANGED: Re-embed ZERO chunks
            existing_chunks = existing_entry.get("chunk_count", 0)
            doc_reports.append(
                DocumentIngestionReport(
                    source=source_name,
                    status="UNCHANGED",
                    doc_version=doc_version,
                    chunks_existing=existing_chunks,
                    chunks_embedded=0,
                    chunks_stored=0,
                    chunks_deleted=0,
                    content_hash=curr_hash,
                    superseded=superseded,
                )
            )
            continue

        # Document is NEW or MODIFIED
        chunks_deleted = 0
        if existing_entry:
            # MODIFIED: Purge only its own existing chunks from Chroma
            old_chunk_ids = existing_entry.get("chunk_ids", [])
            if old_chunk_ids:
                try:
                    col.delete(ids=old_chunk_ids)
                    chunks_deleted = len(old_chunk_ids)
                    total_deleted += chunks_deleted
                except Exception:
                    # Fallback to delete by where clause
                    try:
                        col.delete(where={"source": source_name})
                    except Exception:
                        pass
            status = "UPDATED"
        else:
            status = "NEW"

        # Chunk and embed
        pieces = chunk(doc, settings.chunk_size, settings.chunk_overlap)
        if pieces:
            vectors = embed([c.text for c in pieces], settings)
            col.add(
                ids=[c.id for c in pieces],
                documents=[c.text for c in pieces],
                metadatas=[c.metadata() for c in pieces],
                embeddings=vectors,
            )
            embedded_count = len(pieces)
            added_count = len(pieces)
            total_embedded += embedded_count
            total_added += added_count
            chunk_ids = [c.id for c in pieces]
        else:
            embedded_count = 0
            added_count = 0
            chunk_ids = []

        # Update ledger
        ledger.update_document(source_name, curr_hash, doc_version, chunk_ids, superseded)

        doc_reports.append(
            DocumentIngestionReport(
                source=source_name,
                status=status,
                doc_version=doc_version,
                chunks_existing=0 if status == "NEW" else chunks_deleted,
                chunks_embedded=embedded_count,
                chunks_stored=added_count,
                chunks_deleted=chunks_deleted,
                content_hash=curr_hash,
                superseded=superseded,
            )
        )

    # Step 2: Handle deletions (documents in ledger but missing from current corpus)
    ledger_sources = list(ledger.data.get("documents", {}).keys())
    for old_source in ledger_sources:
        if old_source not in current_sources:
            old_entry = ledger.get_document(old_source) or {}
            old_ids = old_entry.get("chunk_ids", [])
            del_count = 0
            if old_ids:
                try:
                    col.delete(ids=old_ids)
                    del_count = len(old_ids)
                except Exception:
                    pass
            try:
                col.delete(where={"source": old_source})
            except Exception:
                pass

            ledger.remove_document(old_source)
            total_deleted += del_count

            doc_reports.append(
                DocumentIngestionReport(
                    source=old_source,
                    status="DELETED",
                    doc_version=str(old_entry.get("doc_version", "unknown")),
                    chunks_existing=del_count,
                    chunks_embedded=0,
                    chunks_stored=0,
                    chunks_deleted=del_count,
                    content_hash=old_entry.get("content_hash", ""),
                    superseded=False,
                )
            )

    total_chunks = col.count()
    report = IncrementalRunReport(
        run_id=run_id,
        timestamp=timestamp,
        total_documents=len(current_sources),
        total_chunks_in_store=total_chunks,
        total_embedded=total_embedded,
        total_added=total_added,
        total_deleted=total_deleted,
        documents=doc_reports,
    )

    # Write result file
    eval_dir = Path("eval/results")
    eval_dir.mkdir(parents=True, exist_ok=True)
    report_file = eval_dir / f"incremental_report_{run_id}.json"
    latest_file = eval_dir / "incremental_report_latest.json"
    rep_dict = report.to_dict()
    report_file.write_text(json.dumps(rep_dict, indent=2), encoding="utf-8")
    latest_file.write_text(json.dumps(rep_dict, indent=2), encoding="utf-8")

    return report


def archive_superseded_document(
    source_name: str,
    corpus_dir: Path,
    archive_dir: Path,
    settings: IndexerSettings,
    client: Any | None = None,
) -> bool:
    """Archive older superseded document version and update its Chroma metadata to superseded=True."""
    if client is None:
        client = get_client(settings)
    col = client.get_collection(settings.collection)

    src_file = corpus_dir / source_name
    if src_file.exists():
        archive_dir.mkdir(parents=True, exist_ok=True)
        dest_file = archive_dir / source_name
        shutil.copy2(src_file, dest_file)

    # Update metadata in Chroma
    results = col.get(where={"source": source_name}, include=["metadatas"])
    ids = results.get("ids", [])
    metas = results.get("metadatas", [])
    if ids and metas:
        new_metas = [{**m, "superseded": True} for m in metas]
        col.update(ids=ids, metadatas=new_metas)

    # Update ledger
    ledger_path = corpus_dir / ".ledger.json"
    ledger = IngestionLedger(ledger_path)
    entry = ledger.get_document(source_name)
    if entry:
        ledger.update_document(
            source=source_name,
            content_hash=entry["content_hash"],
            doc_version=entry["doc_version"],
            chunk_ids=entry["chunk_ids"],
            superseded=True,
        )
    return True


def rollback_superseded_document(
    source_name: str,
    newer_source_to_purge: str | None,
    corpus_dir: Path,
    archive_dir: Path,
    settings: IndexerSettings,
    client: Any | None = None,
) -> bool:
    """Rollback demo: Restore archived version, revert superseded=False in Chroma, and remove candidate."""
    if client is None:
        client = get_client(settings)
    col = client.get_collection(settings.collection)

    archived_file = archive_dir / source_name
    if archived_file.exists():
        shutil.copy2(archived_file, corpus_dir / source_name)

    # Revert superseded=False in Chroma for the restored document
    results = col.get(where={"source": source_name}, include=["metadatas"])
    ids = results.get("ids", [])
    metas = results.get("metadatas", [])
    if ids and metas:
        new_metas = [{**m, "superseded": False} for m in metas]
        col.update(ids=ids, metadatas=new_metas)

    # Purge newer candidate chunks if requested
    if newer_source_to_purge:
        try:
            col.delete(where={"source": newer_source_to_purge})
            newer_file = corpus_dir / newer_source_to_purge
            if newer_file.exists():
                newer_file.unlink()
        except Exception:
            pass

    # Update ledger
    ledger_path = corpus_dir / ".ledger.json"
    ledger = IngestionLedger(ledger_path)
    entry = ledger.get_document(source_name)
    if entry:
        ledger.update_document(
            source=source_name,
            content_hash=entry["content_hash"],
            doc_version=entry["doc_version"],
            chunk_ids=entry["chunk_ids"],
            superseded=False,
        )
    if newer_source_to_purge:
        ledger.remove_document(newer_source_to_purge)

    return True
