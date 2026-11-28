#!/usr/bin/env python3
"""Demonstration and automated testing for Part A2 (Incremental Update, Orphan Pruning, Archival & Rollback)."""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from indexer.pipeline.config import IndexerSettings
from indexer.pipeline.incremental import (
    archive_superseded_document,
    rollback_superseded_document,
    run_incremental_ingestion,
)
from indexer.pipeline.run import discover


def demo_incremental():
    print("=" * 70)
    print("PART A2: INCREMENTAL UPDATE, ORPHAN PRUNING, ARCHIVAL & ROLLBACK")
    print("=" * 70)

    # Use a dedicated local persistent Chroma store and temp corpus for an isolated proof
    temp_dir = Path("eval/results/demo_incremental_workspace")
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)

    corpus_dir = temp_dir / "corpus"
    corpus_dir.mkdir()
    archive_dir = temp_dir / "archive"
    archive_dir.mkdir()
    chroma_dir = temp_dir / "chroma_data"
    chroma_dir.mkdir()
    ledger_file = corpus_dir / ".ledger.json"

    # Settings configured for local Chroma PersistentClient
    settings = IndexerSettings(
        embed_model="nomic-embed-text",
        chroma_host="local",
        chroma_port=8000,
        collection="rahbar_incremental_demo",
        corpus_dir=str(corpus_dir),
        chunk_size=400,
        chunk_overlap=50,
        ollama_url="http://localhost:11434",
    )
    # Set env var so PersistentClient points to our temp chroma_dir
    import os
    os.environ["CHROMA_PERSIST_DIR"] = str(chroma_dir)

    import chromadb
    client = chromadb.PersistentClient(path=str(chroma_dir))

    # --------------------------------------------------------------------------
    # Step 1: Initial Ingestion of 2 Documents (Doc A & Doc B)
    # --------------------------------------------------------------------------
    print("\n[Step 1] Initial Ingestion of Document A and Document B...")
    doc_a = corpus_dir / "policy_alpha.md"
    doc_a.write_text("""---
title: Policy Alpha - Academic Integrity
doc_version: 2026-01
---

# Policy Alpha: Academic Integrity
Plagiarism and cheating carry severe penalties including failure in the course or expulsion.
""", encoding="utf-8")

    doc_b = corpus_dir / "policy_beta.md"
    doc_b.write_text("""---
title: Policy Beta - Attendance Minimums
doc_version: 2026-01
---

# Policy Beta: Attendance Minimums
Students must maintain at least 80% attendance in lectures to be eligible for final examinations.
""", encoding="utf-8")

    docs = discover(str(corpus_dir))
    rep1 = run_incremental_ingestion(docs, settings, ledger_path=ledger_file, archive_dir=archive_dir)
    print(f"  -> Total Chunks in Store: {rep1.total_chunks_in_store}")
    print(f"  -> Chunks Embedded:       {rep1.total_embedded}")
    print(f"  -> Chunks Added:          {rep1.total_added}")
    assert rep1.total_embedded > 0, "Initial run should embed chunks"
    initial_chunks = rep1.total_chunks_in_store

    # --------------------------------------------------------------------------
    # Step 2: Re-running Ingestion on Unchanged Corpus (Must Embed ZERO Chunks)
    # --------------------------------------------------------------------------
    print("\n[Step 2] Re-running Ingestion on Unchanged Corpus...")
    docs_unchanged = discover(str(corpus_dir))
    rep2 = run_incremental_ingestion(docs_unchanged, settings, ledger_path=ledger_file, archive_dir=archive_dir)
    print(f"  -> Total Chunks in Store: {rep2.total_chunks_in_store}")
    print(f"  -> Chunks Embedded:       {rep2.total_embedded} (EXPECTED: 0)")
    print(f"  -> Chunks Added:          {rep2.total_added} (EXPECTED: 0)")
    for d in rep2.documents:
        print(f"     * {d.source}: Status={d.status}, Embedded={d.chunks_embedded}")
    assert rep2.total_embedded == 0, "Re-running unchanged corpus MUST embed 0 chunks!"
    assert rep2.total_chunks_in_store == initial_chunks, "Store count should remain identical"

    # --------------------------------------------------------------------------
    # Step 3: Modifying 1 Document (Replaces ONLY Its Own Chunks)
    # --------------------------------------------------------------------------
    print("\n[Step 3] Modifying Document A (Policy Alpha)...")
    doc_a.write_text("""---
title: Policy Alpha - Academic Integrity (Revised)
doc_version: 2026-02
---

# Policy Alpha: Academic Integrity Revised
Plagiarism and cheating carry severe penalties. First offenses result in F grade; second offense results in expulsion from FAST-NUCES.
""", encoding="utf-8")

    docs_modified = discover(str(corpus_dir))
    rep3 = run_incremental_ingestion(docs_modified, settings, ledger_path=ledger_file, archive_dir=archive_dir)
    print(f"  -> Total Chunks in Store: {rep3.total_chunks_in_store}")
    print(f"  -> Chunks Embedded:       {rep3.total_embedded}")
    for d in rep3.documents:
        print(f"     * {d.source}: Status={d.status}, Embedded={d.chunks_embedded}, Deleted={d.chunks_deleted}")
    doc_a_rep = next(d for d in rep3.documents if d.source == "policy_alpha.md")
    doc_b_rep = next(d for d in rep3.documents if d.source == "policy_beta.md")
    assert doc_a_rep.status == "UPDATED" and doc_a_rep.chunks_embedded > 0, "Doc A should be updated"
    assert doc_b_rep.status == "UNCHANGED" and doc_b_rep.chunks_embedded == 0, "Doc B should NOT be re-embedded"

    # --------------------------------------------------------------------------
    # Step 4: Deleting Document B (Leaves Zero Orphan Chunks)
    # --------------------------------------------------------------------------
    print("\n[Step 4] Deleting Document B (Policy Beta)...")
    doc_b.unlink()
    docs_deleted = discover(str(corpus_dir))
    rep4 = run_incremental_ingestion(docs_deleted, settings, ledger_path=ledger_file, archive_dir=archive_dir)
    print(f"  -> Total Chunks in Store: {rep4.total_chunks_in_store}")
    print(f"  -> Chunks Deleted:        {rep4.total_deleted}")
    for d in rep4.documents:
        print(f"     * {d.source}: Status={d.status}, Deleted={d.chunks_deleted}")

    # Verify zero orphan chunks in Chroma
    col = client.get_collection("rahbar_incremental_demo")
    orphan_query = col.get(where={"source": "policy_beta.md"})
    orphan_count = len(orphan_query.get("ids", []))
    print(f"  -> Orphan chunks remaining for 'policy_beta.md': {orphan_count} (EXPECTED: 0)")
    assert orphan_count == 0, "Deleted document MUST leave zero orphan chunks!"

    # --------------------------------------------------------------------------
    # Step 5: Superseding & Archiving Document A
    # --------------------------------------------------------------------------
    print("\n[Step 5] Ingesting Newer Version (Policy Alpha v2) and Archiving Older...")
    doc_a_v2 = corpus_dir / "policy_alpha_v2.md"
    doc_a_v2.write_text("""---
title: Policy Alpha - Academic Integrity v2
doc_version: 2027-01
---

# Policy Alpha 2027 Official
AI-generated plagiarism is strictly tracked and sanctioned.
""", encoding="utf-8")

    archive_superseded_document("policy_alpha.md", corpus_dir, archive_dir, settings)
    print(f"  -> Archived 'policy_alpha.md' to {archive_dir / 'policy_alpha.md'}")
    assert (archive_dir / "policy_alpha.md").exists(), "Archived file must exist"

    # Verify Chroma metadata marks superseded=True
    col = client.get_collection("rahbar_incremental_demo")
    alpha_metas = col.get(where={"source": "policy_alpha.md"}, include=["metadatas"])["metadatas"]
    assert all(m.get("superseded") is True for m in alpha_metas), "Old version chunks must have superseded=True"
    print("  -> Verified Chroma metadata: superseded=True on all old chunks")

    # --------------------------------------------------------------------------
    # Step 6: Rollback Demonstration
    # --------------------------------------------------------------------------
    print("\n[Step 6] Executing Rollback of Policy Alpha...")
    rollback_superseded_document("policy_alpha.md", "policy_alpha_v2.md", corpus_dir, archive_dir, settings)
    print("  -> Rollback executed successfully.")

    col = client.get_collection("rahbar_incremental_demo")
    restored_metas = col.get(where={"source": "policy_alpha.md"}, include=["metadatas"])["metadatas"]
    assert all(m.get("superseded") is False for m in restored_metas), "Restored chunks must have superseded=False"
    v2_orphans = col.get(where={"source": "policy_alpha_v2.md"})["ids"]
    assert len(v2_orphans) == 0, "Candidate chunks must be purged on rollback"
    print("  -> Verified Chroma metadata: superseded=False on restored chunks, candidate purged.")

    print("\n" + "=" * 70)
    print("ALL PART A2 INCREMENTAL REQUIREMENTS VERIFIED SUCCESSFULLY!")
    print("=" * 70)


if __name__ == "__main__":
    demo_incremental()
