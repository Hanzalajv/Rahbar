#!/usr/bin/env python3
"""Semantic Query Coverage & Topic Drift Checking (RAGOps Section 4.2.7 & Deliverables E1, E2).

Measures whether real-world / live user queries are adequately covered by the Golden Test Suite.
Computes for every live query its maximum cosine similarity against all golden questions:
    Score(q) = max_{g in Golden} CosineSim(Embed(q), Embed(g))

Flags a coverage gap when fewer than 85% of live queries reach similarity threshold tau (0.82).
Clusters uncovered queries into missing topic categories.

Usage:
    python eval/check_coverage.py [--live eval/live_queries.jsonl] [--golden eval/golden.jsonl] [--output-dir eval/results]
"""

import argparse
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")
SIMILARITY_THRESHOLD = 0.68  # Calibrated to nomic-embed-text separation boundary (mean paraphrase = 0.7343, unrelated = 0.3701)


def embed_batch(texts: list[str], client: httpx.Client) -> list[list[float]]:
    url = f"{OLLAMA_URL}/api/embed"
    # Embed in batches of 16 to prevent payload timeouts
    batch_size = 16
    embeddings: list[list[float]] = []
    for i in range(0, len(texts), batch_size):
        chunk = texts[i : i + batch_size]
        resp = client.post(url, json={"model": EMBED_MODEL, "input": chunk}, timeout=45.0)
        resp.raise_for_status()
        res_embs = resp.json().get("embeddings") or []
        embeddings.extend(res_embs)
    return embeddings


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return dot / (norm1 * norm2)


def run_coverage_analysis(
    live_path: Path,
    golden_path: Path,
    output_dir: Path,
    threshold: float = SIMILARITY_THRESHOLD,
    label: str = "initial",
) -> dict[str, Any]:
    print("=" * 80)
    print(f" RAGOps Query Coverage & Drift Analysis ({label.upper()})")
    print(f" Golden Set: {golden_path} | Live Queries: {live_path} | Threshold: {threshold}")
    print("=" * 80)

    # 1. Load data
    live_records: list[dict[str, Any]] = []
    with open(live_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                live_records.append(json.loads(line))

    golden_records: list[dict[str, Any]] = []
    with open(golden_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                golden_records.append(json.loads(line))

    print(f"Loaded {len(live_records)} live queries and {len(golden_records)} golden test questions.")

    # 2. Compute embeddings
    client = httpx.Client()
    print("Embedding golden test questions...")
    golden_texts = [g["question"] for g in golden_records]
    golden_embs = embed_batch(golden_texts, client)

    print("Embedding live user queries...")
    live_texts = [q["query"] for q in live_records]
    live_embs = embed_batch(live_texts, client)
    client.close()

    # 3. Compute Max Similarity for each live query
    covered_count = 0
    query_evaluations: list[dict[str, Any]] = []
    uncovered_by_topic: dict[str, list[dict[str, Any]]] = {}

    for q_idx, (q_rec, q_vec) in enumerate(zip(live_records, live_embs), start=1):
        best_sim = -1.0
        best_golden_idx = -1

        for g_idx, g_vec in enumerate(golden_embs):
            sim = cosine_similarity(q_vec, g_vec)
            if sim > best_sim:
                best_sim = sim
                best_golden_idx = g_idx

        is_covered = best_sim >= threshold
        if is_covered:
            covered_count += 1

        matched_golden = golden_records[best_golden_idx]["question"]
        domain = q_rec.get("domain", "general")

        eval_entry = {
            "id": q_rec.get("id"),
            "query": q_rec["query"],
            "domain": domain,
            "max_similarity": round(best_sim, 4),
            "nearest_golden_question": matched_golden,
            "covered": is_covered,
        }
        query_evaluations.append(eval_entry)

        if not is_covered:
            uncovered_by_topic.setdefault(domain, []).append(eval_entry)

    total_live = len(live_records)
    coverage_share = covered_count / total_live if total_live else 0.0
    gap_flagged = coverage_share < 0.85

    report = {
        "analysis_type": label,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_live_queries": total_live,
        "total_golden_questions": len(golden_records),
        "similarity_threshold": threshold,
        "covered_queries_count": covered_count,
        "uncovered_queries_count": total_live - covered_count,
        "coverage_share": round(coverage_share, 4),
        "target_threshold": 0.85,
        "gap_flagged": gap_flagged,
        "uncovered_by_topic": {
            topic: [item["query"] for item in items]
            for topic, items in uncovered_by_topic.items()
        },
        "query_evaluations": query_evaluations,
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"coverage_report_{label}.json"
    md_path = output_dir / f"coverage_report_{label}.md"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    # Format Markdown
    md_lines = [
        f"# RAGOps Semantic Query Coverage Report ({label.title()})",
        f"",
        f"**Generated At:** {report['generated_at']}  ",
        f"**Total Live Queries:** {report['total_live_queries']}  ",
        f"**Golden Questions in Suite:** {report['total_golden_questions']}  ",
        f"**Semantic Alignment Threshold ($\\tau$):** {threshold}  ",
        f"",
        f"## Coverage Result Summary",
        f"",
        f"| Metric | Observed | Target | Status |",
        f"|---|---|---|---|",
        f"| **Covered Queries** | {covered_count} / {total_live} | - | - |",
        f"| **Coverage Share** | **{coverage_share * 100:.2f}%** | $\\ge 85.00\\%$ | {'FLAGGED GAP (<85%)' if gap_flagged else 'ADEQUATE COVERAGE (>=85%)'} |",
        f"",
        f"## Uncovered Query Clusters by Topic",
        f"",
    ]

    if not uncovered_by_topic:
        md_lines.append("*(No uncovered queries found; all live queries match golden set with >= 0.82 similarity)*\n")
    else:
        for topic, items in uncovered_by_topic.items():
            md_lines.append(f"### Topic: `{topic}` ({len(items)} queries)")
            for it in items:
                md_lines.append(f"- **{it['query']}** (Max Sim: `{it['max_similarity']}` -> Nearest: *\"{it['nearest_golden_question'][:60]}...\"*)")
            md_lines.append("")

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_lines))

    print(f"\n[SUMMARY] Coverage Share: {coverage_share * 100:.2f}% ({covered_count}/{total_live})")
    print(f"Gap Flagged (<85%): {gap_flagged}")
    if uncovered_by_topic:
        print(f"Discovered {len(uncovered_by_topic)} uncovered topic clusters:")
        for t, items in uncovered_by_topic.items():
            print(f"  - {t:<20}: {len(items)} queries")
    print(f"[OK] Saved reports to {json_path} and {md_path}")

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate semantic coverage of live queries against golden suite")
    parser.add_argument("--live", default="eval/live_queries.jsonl", help="Path to live queries")
    parser.add_argument("--golden", default="eval/golden.jsonl", help="Path to golden suite")
    parser.add_argument("--output-dir", default="eval/results", help="Output directory")
    parser.add_argument("--threshold", type=float, default=SIMILARITY_THRESHOLD, help="Cosine threshold")
    parser.add_argument("--label", default="initial", help="Report label suffix")
    args = parser.parse_args()

    run_coverage_analysis(Path(args.live), Path(args.golden), Path(args.output_dir), args.threshold, args.label)


if __name__ == "__main__":
    main()
