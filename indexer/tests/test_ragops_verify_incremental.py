"""Comprehensive unit tests for RAGOps Part A: Verification (verify.py) and Incremental Ingestion (incremental.py)."""

from __future__ import annotations

from pathlib import Path

from pipeline.config import IndexerSettings
from pipeline.incremental import (
    IngestionLedger,
    archive_superseded_document,
    rollback_superseded_document,
    run_incremental_ingestion,
)
from pipeline.models import Document, Page
from pipeline.verify import (
    check_completeness,
    check_quality,
    check_recency,
    check_uniqueness,
    compute_text_tokens,
    jaccard_similarity,
    parse_version_key,
    verify_corpus,
)


def test_quality_checks() -> None:
    # 1. Empty document
    empty_doc = Document(source="empty.md", doc_version="1.0", superseded=False, pages=[])
    res_empty = check_quality(empty_doc, raw_bytes=0)
    assert res_empty.status == "FAIL"
    assert "empty" in res_empty.reason.lower()

    # 2. Garbled text
    garbled_text = "abc \x00\x01\x02\x03\x04\x05\x06\x07\x08\x0b\x0c" * 20
    garbled_doc = Document(source="garbled.md", doc_version="1.0", superseded=False, pages=[Page(source="garbled.md", page=1, text=garbled_text)])
    res_garbled = check_quality(garbled_doc, raw_bytes=len(garbled_text))
    assert res_garbled.status == "FAIL"
    assert "garbled" in res_garbled.reason.lower()

    # 3. Corrupt flag
    corrupt_doc = Document(source="corrupt_file.pdf", doc_version="1.0", superseded=False, pages=[Page(source="corrupt_file.pdf", page=1, text="[CORRUPT_FILE_ERROR]")])
    res_corrupt = check_quality(corrupt_doc, raw_bytes=50)
    assert res_corrupt.status == "FAIL"

    # 4. Valid document
    clean_text = "This is a clean, well-formed institutional policy document containing standard academic regulations for university students."
    valid_doc = Document(source="clean.md", doc_version="1.0", superseded=False, pages=[Page(source="clean.md", page=1, text=clean_text)])
    res_valid = check_quality(valid_doc, raw_bytes=len(clean_text))
    assert res_valid.status == "PASS"


def test_completeness_checks() -> None:
    valid_text = "The university requires 80% attendance in all courses to be eligible for final examinations. Failure results in F grade."
    doc = Document(source="policy.md", doc_version="1.0", superseded=False, pages=[Page(source="policy.md", page=1, text=valid_text)])

    # Missing metadata fields
    bad_meta = {"source": "policy.md"}
    res_bad = check_completeness(doc, bad_meta)
    assert res_bad.status == "FAIL"
    assert "Missing required metadata" in res_bad.reason

    # Truncated text
    short_doc = Document(source="policy.md", doc_version="1.0", superseded=False, pages=[Page(source="policy.md", page=1, text="Too short")])
    full_meta = {"source": "policy.md", "title": "Attendance Policy", "doc_version": "1.0", "page_count": 1}
    res_short = check_completeness(short_doc, full_meta)
    assert res_short.status == "FAIL"
    assert "truncated" in res_short.reason.lower()

    # Valid doc
    res_ok = check_completeness(doc, full_meta)
    assert res_ok.status == "PASS"


def test_recency_checks() -> None:
    doc = Document(source="rules_v1.md", doc_version="2024", superseded=False, pages=[Page(source="rules_v1.md", page=1, text="Valid content")])

    # Superseded flag
    res_sup = check_recency(doc, {"title": "Academic Rules", "doc_version": "2024", "superseded": True}, [])
    assert res_sup.status == "FAIL"
    assert "superseded" in res_sup.reason.lower()

    # Newer version in corpus
    corpus_meta = [
        {"source": "rules_v2.md", "title": "Academic Rules", "doc_version": "2026", "superseded": False}
    ]
    res_old = check_recency(doc, {"title": "Academic Rules", "doc_version": "2024", "superseded": False}, corpus_meta)
    assert res_old.status == "FAIL"
    assert "Newer version detected" in res_old.reason

    # Active latest version
    res_latest = check_recency(doc, {"title": "Academic Rules", "doc_version": "2026", "superseded": False}, [{"source": "rules_v1.md", "title": "Academic Rules", "doc_version": "2024"}])
    assert res_latest.status == "PASS"


def test_uniqueness_checks(tmp_path: Path) -> None:
    f1 = tmp_path / "doc1.txt"
    f1.write_text("Unique text about scholarships and merit financial assistance at FAST university.", encoding="utf-8")

    f2 = tmp_path / "doc2.txt"
    f2.write_text("Unique text about scholarships and merit financial assistance at FAST university.", encoding="utf-8")

    seen_hashes: dict[str, str] = {}
    seen_token_sets: dict[str, set[str]] = {}

    doc1 = Document(source="doc1.txt", doc_version="1.0", superseded=False, pages=[Page(source="doc1.txt", page=1, text=f1.read_text(encoding="utf-8"))])
    doc2 = Document(source="doc2.txt", doc_version="1.0", superseded=False, pages=[Page(source="doc2.txt", page=1, text=f2.read_text(encoding="utf-8"))])

    # First doc is unique
    res1 = check_uniqueness(doc1, f1, seen_hashes, seen_token_sets)
    assert res1.status == "PASS"

    # Second doc is exact duplicate
    res2 = check_uniqueness(doc2, f2, seen_hashes, seen_token_sets)
    assert res2.status == "FAIL"
    assert "Exact duplicate" in res2.reason


def test_helper_utilities() -> None:
    assert parse_version_key("2026.1") == (2026, 1)
    assert parse_version_key("v2.0.4") == (2, 0, 4)
    tokens = compute_text_tokens("Hello World! This is a test 123.")
    assert "hello" in tokens
    assert "world" in tokens
    assert jaccard_similarity({"a", "b"}, {"a", "b"}) == 1.0
    assert jaccard_similarity({"a"}, {"b"}) == 0.0


def test_verify_corpus(tmp_path: Path) -> None:
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    quarantine_dir = tmp_path / "quarantine"

    good_file = corpus_dir / "valid_policy.md"
    good_file.write_text(
        "---\ntitle: Fee Structure Policy\ndoc_version: '2026'\n---\n"
        "Students must pay tuition fees prior to registration. Late payment attracts a surcharge of 5%.\n" * 5,
        encoding="utf-8",
    )

    bad_file = corpus_dir / "empty_doc.md"
    bad_file.write_text("", encoding="utf-8")

    report, verified_files = verify_corpus(
        corpus_dir=corpus_dir,
        quarantine_dir=quarantine_dir,
        report_output_path=tmp_path / "verify_report.json",
        move_to_quarantine=True,
    )

    assert report.total_evaluated == 2
    assert report.passed_count == 1
    assert report.failed_count == 1
    assert len(verified_files) == 1
    assert (quarantine_dir / "empty_doc.md").exists()


class MockCollection:
    def __init__(self, name: str, metadata: dict) -> None:
        self.name = name
        self.metadata = metadata
        self.data: dict[str, dict] = {}

    def add(self, ids: list[str], documents: list[str], metadatas: list[dict], embeddings: list[list[float]]) -> None:
        for i, d, m, e in zip(ids, documents, metadatas, embeddings):
            self.data[i] = {"id": i, "document": d, "metadata": m, "embedding": e}

    def delete(self, ids: list[str] | None = None, where: dict | None = None) -> None:
        if ids:
            for i in ids:
                self.data.pop(i, None)
        if where:
            keys_to_del = [
                k for k, v in self.data.items()
                if all(v["metadata"].get(wk) == wv for wk, wv in where.items())
            ]
            for k in keys_to_del:
                self.data.pop(k, None)

    def count(self) -> int:
        return len(self.data)

    def get(self, where: dict | None = None, include: list[str] | None = None) -> dict:
        matched_ids = []
        matched_metas = []
        for k, v in self.data.items():
            if where:
                if all(v["metadata"].get(wk) == wv for wk, wv in where.items()):
                    matched_ids.append(k)
                    matched_metas.append(v["metadata"])
            else:
                matched_ids.append(k)
                matched_metas.append(v["metadata"])
        return {"ids": matched_ids, "metadatas": matched_metas}

    def update(self, ids: list[str], metadatas: list[dict]) -> None:
        for i, m in zip(ids, metadatas):
            if i in self.data:
                self.data[i]["metadata"].update(m)


class MockChromaClient:
    def __init__(self) -> None:
        self.collections: dict[str, MockCollection] = {}

    def get_collection(self, name: str) -> MockCollection:
        if name in self.collections:
            return self.collections[name]
        raise ValueError(f"Collection {name} not found")

    def create_collection(self, name: str, metadata: dict | None = None) -> MockCollection:
        col = MockCollection(name, metadata or {})
        self.collections[name] = col
        return col


def test_ledger_and_archival(tmp_path: Path) -> None:
    client = MockChromaClient()

    ledger_file = tmp_path / "ledger.json"
    ledger = IngestionLedger(ledger_file)
    assert ledger.data["documents"] == {}

    ledger.update_document("policy.pdf", "hash123", "2026", ["c1", "c2"], False)
    assert ledger.get_document("policy.pdf") is not None
    assert ledger.get_document("policy.pdf")["chunk_count"] == 2

    ledger.save()
    new_ledger = IngestionLedger(ledger_file)
    assert new_ledger.get_document("policy.pdf")["content_hash"] == "hash123"

    ledger.remove_document("policy.pdf")
    assert ledger.get_document("policy.pdf") is None

    # Test archive and rollback
    raw_dir = tmp_path / "raw"
    raw_dir.mkdir()
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()

    doc_path = raw_dir / "rules-2024.md"
    doc_path.write_text(
        "---\ntitle: Rules 2024\ndoc_version: '2024'\n---\n"
        "Historical rules 2024 content for testing archival and rollback.\n" * 5,
        encoding="utf-8",
    )

    settings = IndexerSettings(
        embed_model="nomic-embed-text",
        chroma_host="local",
        chroma_port=8000,
        collection="test_archive_col",
        corpus_dir=str(raw_dir),
        chunk_size=100,
        chunk_overlap=20,
        ollama_url="http://127.0.0.1:9999",
    )

    # Initial ingestion so collection has data
    run_incremental_ingestion(
        [(doc_path, "2024", False)],
        settings,
        ledger_path=raw_dir / ".ledger.json",
        archive_dir=archive_dir,
        client=client,
    )

    success_archive = archive_superseded_document("rules-2024.md", raw_dir, archive_dir, settings, client=client)
    assert success_archive
    assert (archive_dir / "rules-2024.md").exists()

    success_rollback = rollback_superseded_document("rules-2024.md", None, raw_dir, archive_dir, settings, client=client)
    assert success_rollback
    assert (raw_dir / "rules-2024.md").exists()


def test_incremental_ingestion_lifecycle(tmp_path: Path) -> None:
    client = MockChromaClient()

    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    doc1 = corpus_dir / "fees.md"
    doc1.write_text(
        "---\ntitle: Fees Regulations\ndoc_version: '2026'\n---\n"
        "Tuition fee must be paid before semester begins.\n" * 5,
        encoding="utf-8",
    )

    settings = IndexerSettings(
        embed_model="nomic-embed-text",
        chroma_host="local",
        chroma_port=8000,
        collection="test_incremental_col",
        corpus_dir=str(corpus_dir),
        chunk_size=100,
        chunk_overlap=20,
        ollama_url="http://127.0.0.1:9999",
    )

    ledger_path = tmp_path / "ledger.json"
    archive_dir = tmp_path / "archive"

    # Run 1: initial ingestion
    docs = [(doc1, "2026", False)]
    r1 = run_incremental_ingestion(docs, settings, ledger_path=ledger_path, archive_dir=archive_dir, client=client)
    assert r1.total_documents == 1
    assert r1.total_added > 0

    # Run 2: unchanged corpus -> zero embedded chunks!
    r2 = run_incremental_ingestion(docs, settings, ledger_path=ledger_path, archive_dir=archive_dir, client=client)
    assert r2.total_documents == 1
    assert r2.total_embedded == 0
    assert r2.total_added == 0
