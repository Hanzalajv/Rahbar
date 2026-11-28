"""The indexer Job's entry point. It runs once and exits (section 4.2).

    python -m pipeline.run --dummy    # week 1: three fake chunks, no model needed
    python -m pipeline.run            # the real pipeline: extract, clean, chunk, embed, store

Exit code 0 means the index was written; anything else fails the Job, and
Kubernetes retries it up to the Job's backoffLimit.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .config import IndexerSettings, get_settings
from .models import Chunk


def log(msg: str, **fields: object) -> None:
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      "logger": "rahbar.indexer", "msg": msg, **fields}), flush=True)


def _front_matter(path: Path) -> dict[str, str]:
    """Read `key: value` lines between leading '---' markers (used by eval/fixtures)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    return meta


def discover(corpus_dir: str) -> list[tuple[Path, str, bool]]:
    """List (path, doc_version, superseded) for every document to index.

    corpus/fetch.py writes _index.json next to the files it downloads; use it when
    present. Otherwise read Markdown front matter (the CI fixtures work this way).
    """
    root = Path(corpus_dir)
    index = root / "_index.json"
    if index.exists():
        entries = json.loads(index.read_text(encoding="utf-8"))
        return [(root / e["file"], str(e.get("doc_version", "unknown")),
                 bool(e.get("superseded", False))) for e in entries]
    found = []
    for path in sorted(root.glob("*")):
        if path.suffix.lower() not in {".pdf", ".md", ".html", ".txt"}:
            continue
        if path.name.lower().startswith("readme"):
            continue
        meta = _front_matter(path) if path.suffix.lower() == ".md" else {}
        found.append((path, meta.get("doc_version", "unknown"),
                      meta.get("superseded", "false").lower() == "true"))
    return found


def run_pipeline(settings: IndexerSettings, run_verification: bool = True) -> int:
    from .incremental import run_incremental_ingestion
    from .verify import verify_corpus

    documents = discover(settings.corpus_dir)
    if not documents:
        raise SystemExit(f"no documents found in {settings.corpus_dir}")

    # Stage 0: Verification (Quality, Completeness, Recency, Uniqueness)
    if run_verification:
        base_dir = "corpus/raw" if settings.corpus_dir != "corpus/raw" and Path("corpus/raw").exists() else None
        report, passed_paths = verify_corpus(
            corpus_dir=settings.corpus_dir,
            quarantine_dir=settings.quarantine_dir,
            baseline_corpus_dir=base_dir,
        )
        log(
            "verification complete",
            total=report.total_evaluated,
            passed=report.passed_count,
            failed=report.failed_count,
            quarantine=settings.quarantine_dir,
        )
        verified_docs = [d for d in documents if d[0] in passed_paths]
    else:
        verified_docs = documents

    if not verified_docs:
        log("no documents passed verification; skipping ingestion", corpus=settings.corpus_dir)
        return 0

    # Stage 1-5: Incremental Update (Embed 0 if unchanged, replace modified, prune orphans)
    rep = run_incremental_ingestion(verified_docs, settings)
    log(
        "incremental ingestion complete",
        total_chunks=rep.total_chunks_in_store,
        embedded=rep.total_embedded,
        added=rep.total_added,
        deleted=rep.total_deleted,
    )
    return rep.total_chunks_in_store


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the RAHBAR index, then exit.")
    parser.add_argument("--dummy", action="store_true", help="write three fake chunks")
    parser.add_argument("--verify-only", action="store_true", help="run verification checks only")
    parser.add_argument("--corpus", type=str, default="", help="override corpus directory")
    parser.add_argument("--batch-b", action="store_true", help="run verification and ingestion on Batch B")
    args = parser.parse_args()

    settings = get_settings()
    if args.corpus:
        object.__setattr__(settings, "corpus_dir", args.corpus)
    elif args.batch_b:
        object.__setattr__(settings, "corpus_dir", "corpus/batch_b")

    log("indexer starting", dummy=args.dummy, embed_model=settings.embed_model,
        collection=settings.collection, chroma=f"{settings.chroma_host}:{settings.chroma_port}",
        corpus=settings.corpus_dir, pod=os.environ.get("HOSTNAME", "-"))
    started = time.perf_counter()
    try:
        if args.dummy:
            from .dummy import write_dummy_index
            from .store import get_client

            count = write_dummy_index(settings, get_client(settings))
        elif args.verify_only:
            from .verify import verify_corpus
            base_dir = "corpus/raw" if settings.corpus_dir != "corpus/raw" and Path("corpus/raw").exists() else None
            rep, passed = verify_corpus(settings.corpus_dir, settings.quarantine_dir, baseline_corpus_dir=base_dir)
            log("verify-only finished", passed=len(passed), failed=rep.failed_count)
            count = len(passed)
        else:
            count = run_pipeline(settings)
    except NotImplementedError as exc:
        log("indexer stage not implemented yet", error=str(exc))
        return 2
    log("indexer finished", chunks=count, seconds=round(time.perf_counter() - started, 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
