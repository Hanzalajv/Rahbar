#!/usr/bin/env python3
"""Trace Inspection Tool (RAGOps Section 3.2.3, 5.1 & Deliverable D2).

Takes a trace ID and reconstructs the exact context chunks, prompt, guardrail decisions,
and generated answer.

Usage:
    python scripts/trace_inspect.py <trace_id> [--file traces/traces.jsonl]
"""

import argparse
import json
import os
import sys
from pathlib import Path


def inspect_trace(trace_id: str, trace_file: Path) -> int:
    if not trace_file.exists():
        print(f"[ERROR] Trace log file not found at: {trace_file}", file=sys.stderr)
        return 1

    matched_record = None
    with open(trace_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            # Strip TRACE_RECORD prefix if captured from container stdout
            if line.startswith("TRACE_RECORD "):
                line = line[len("TRACE_RECORD ") :]
            try:
                rec = json.loads(line)
                if rec.get("trace_id") == trace_id:
                    matched_record = rec
                    break
            except Exception:
                continue

    if not matched_record:
        print(f"[NOT FOUND] No trace record matches trace_id: {trace_id}", file=sys.stderr)
        return 1

    r = matched_record
    print("=" * 80)
    print(f" RAGOps Trace Record: {r.get('trace_id')}")
    print("=" * 80)
    print(f"Timestamp        : {r.get('timestamp')}")
    print(f"User Query       : {r.get('user_query')}")
    if r.get("rewritten_query"):
        print(f"Rewritten Query  : {r.get('rewritten_query')}")
    print(f"Embedding Model  : {r.get('embedding_model')} ({r.get('embedding_model_version', 'v1')})")
    print(f"Collection       : {r.get('collection_name')} ({r.get('collection_version', 'v1')})")
    print(f"LLM Provider/Mod : {r.get('llm_provider')} / {r.get('llm_model')}")
    print(f"Cache Hit        : {r.get('cache_hit')}")

    print("\n" + "-" * 80)
    print(" STAGE LATENCIES (ms)")
    print("-" * 80)
    latencies = r.get("latency_ms", {})
    for stage, ms in latencies.items():
        print(f"  - {stage:<16}: {ms:>8.2f} ms")

    print("\n" + "-" * 80)
    print(" GUARDRAIL ACTIONS")
    print("-" * 80)
    guardrails = r.get("guardrail_actions", [])
    if not guardrails:
        print("  (No guardrail actions recorded)")
    for g in guardrails:
        flag_status = "FLAGGED" if g.get("flagged") else "OK"
        print(f"  [{flag_status}] Rail: {g.get('rail'):<10} Action: {g.get('action'):<20} Target: {g.get('target_id', 'query')}")
        print(f"          Reason: {g.get('reason')}")
        if g.get("pattern_matched"):
            print(f"          Pattern: '{g.get('pattern_matched')}'")

    print("\n" + "-" * 80)
    print(" RETRIEVED CHUNKS & EVIDENCE CONTEXT")
    print("-" * 80)
    chunks = r.get("retrieved_chunks", [])
    if not chunks:
        print("  (No passages retrieved or cleared relevance floor)")
    for c in chunks:
        print(f"  [Rank {c.get('rank')}] Chunk ID: {c.get('chunk_id')} | Score: {c.get('score')} | Doc: {c.get('doc_id')}")

    print("\n" + "-" * 80)
    print(" FULL PROMPT SENT TO GENERATOR")
    print("-" * 80)
    print(f"Prompt SHA-256 Hash : {r.get('prompt_hash')}")
    print("Prompt Body:")
    print(r.get("prompt_full", "[NO PROMPT]"))

    print("\n" + "-" * 80)
    print(" RESPONSE & CITATIONS")
    print("-" * 80)
    resp = r.get("response", {})
    print(f"Answered From Context : {resp.get('answered_from_context')}")
    print(f"Confidence            : {resp.get('confidence')}")
    print(f"Reasoning             : {resp.get('reasoning')}")
    print(f"Answer Body           :\n{resp.get('answer')}")

    citations = r.get("citations", [])
    print(f"\nValidated Citations ({len(citations)}):")
    for cit in citations:
        print(f"  - [{cit.get('source')} - {cit.get('section')}, p. {cit.get('page')}]")

    print("=" * 80)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect a RAGOps query trace record by ID")
    parser.add_argument("trace_id", help="UUID or request ID of the trace")
    parser.add_argument(
        "--file",
        default=os.environ.get("TRACE_FILE", "traces/traces.jsonl"),
        help="Path to traces.jsonl file (default: traces/traces.jsonl)",
    )
    args = parser.parse_args()
    sys.exit(inspect_trace(args.trace_id, Path(args.file)))


if __name__ == "__main__":
    main()
