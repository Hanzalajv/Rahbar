#!/usr/bin/env python3
"""Trace Summary and Metrics Aggregator (RAGOps Section 3.2.3, 5.1 & Deliverable D3).

Computes across a time window or trace file:
  - Top-1 retrieval similarity distribution (mean, min, max, p50, p90, p95)
  - Abstention rate
  - Cache hit rate
  - Latency per stage (p50, p95)
  - Number of injection attempts flagged

Usage:
    python scripts/trace_summary.py [--file traces/traces.jsonl] [--output-dir eval/results]
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    k = (len(values) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(values) - 1)
    d = k - f
    sorted_vals = sorted(values)
    return sorted_vals[f] + d * (sorted_vals[c] - sorted_vals[f])


def summarize_traces(trace_file: Path, output_dir: Path) -> dict[str, Any]:
    if not trace_file.exists():
        print(f"[WARN] Trace file {trace_file} does not exist yet. Returning empty summary.")
        return {}

    records: list[dict[str, Any]] = []
    with open(trace_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("TRACE_RECORD "):
                line = line[len("TRACE_RECORD ") :]
            try:
                records.append(json.loads(line))
            except Exception:
                continue

    total_queries = len(records)
    if total_queries == 0:
        print("[WARN] No trace records found.")
        return {}

    top1_scores: list[float] = []
    abstentions = 0
    cache_hits = 0
    flagged_injections = 0

    latencies: dict[str, list[float]] = {
        "cache_ms": [],
        "retrieval_ms": [],
        "guardrail_ms": [],
        "generation_ms": [],
        "total_ms": [],
    }

    for r in records:
        # 1. Top-1 score
        chunks = r.get("retrieved_chunks", [])
        if chunks:
            top1_scores.append(chunks[0].get("score", 0.0))

        # 2. Abstention
        resp = r.get("response", {})
        if not resp.get("answered_from_context", False):
            abstentions += 1

        # 3. Cache hit
        if r.get("cache_hit", False):
            cache_hits += 1

        # 4. Latencies
        lat_dict = r.get("latency_ms", {})
        for stage in latencies:
            if stage in lat_dict:
                latencies[stage].append(lat_dict[stage])

        # 5. Injections
        for g in r.get("guardrail_actions", []):
            if g.get("flagged", False):
                flagged_injections += 1

    summary = {
        "total_queries": total_queries,
        "abstention_count": abstentions,
        "abstention_rate": round(abstentions / total_queries, 4),
        "cache_hit_count": cache_hits,
        "cache_hit_rate": round(cache_hits / total_queries, 4),
        "flagged_injections_count": flagged_injections,
        "top1_similarity": {
            "count": len(top1_scores),
            "mean": round(sum(top1_scores) / len(top1_scores), 4) if top1_scores else 0.0,
            "min": round(min(top1_scores), 4) if top1_scores else 0.0,
            "max": round(max(top1_scores), 4) if top1_scores else 0.0,
            "p50": round(percentile(top1_scores, 50), 4) if top1_scores else 0.0,
            "p90": round(percentile(top1_scores, 90), 4) if top1_scores else 0.0,
            "p95": round(percentile(top1_scores, 95), 4) if top1_scores else 0.0,
        },
        "latencies_ms": {
            stage: {
                "p50": round(percentile(vals, 50), 2) if vals else 0.0,
                "p95": round(percentile(vals, 95), 2) if vals else 0.0,
                "mean": round(sum(vals) / len(vals), 2) if vals else 0.0,
            }
            for stage, vals in latencies.items()
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "trace_summary.json"
    md_path = output_dir / "trace_summary.md"

    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    # Markdown report
    md_content = f"""# RAGOps Trace Observability Summary

**Generated At:** {summary['generated_at']}
**Total Traced Queries:** {summary['total_queries']}

## Key Performance Indicators (Deliverable D3)

| Metric | Value |
|---|---|
| **Abstention Rate** | {summary['abstention_rate'] * 100:.2f}% ({summary['abstention_count']}/{summary['total_queries']}) |
| **Semantic Cache Hit Rate** | {summary['cache_hit_rate'] * 100:.2f}% ({summary['cache_hit_count']}/{summary['total_queries']}) |
| **Flagged Injection Attempts** | {summary['flagged_injections_count']} |

## Top-1 Retrieval Similarity Distribution

| Statistic | Score |
|---|---|
| Mean | {summary['top1_similarity']['mean']} |
| Min | {summary['top1_similarity']['min']} |
| Max | {summary['top1_similarity']['max']} |
| **p50 (Median)** | {summary['top1_similarity']['p50']} |
| **p90** | {summary['top1_similarity']['p90']} |
| **p95** | {summary['top1_similarity']['p95']} |

## Stage Latencies (ms)

| Stage | Mean (ms) | p50 (ms) | p95 (ms) |
|---|---|---|---|
| Cache Check | {summary['latencies_ms']['cache_ms']['mean']} | {summary['latencies_ms']['cache_ms']['p50']} | {summary['latencies_ms']['cache_ms']['p95']} |
| Vector Retrieval | {summary['latencies_ms']['retrieval_ms']['mean']} | {summary['latencies_ms']['retrieval_ms']['p50']} | {summary['latencies_ms']['retrieval_ms']['p95']} |
| Guardrails Screen | {summary['latencies_ms']['guardrail_ms']['mean']} | {summary['latencies_ms']['guardrail_ms']['p50']} | {summary['latencies_ms']['guardrail_ms']['p95']} |
| LLM Generation | {summary['latencies_ms']['generation_ms']['mean']} | {summary['latencies_ms']['generation_ms']['p50']} | {summary['latencies_ms']['generation_ms']['p95']} |
| **Total Query Latency** | {summary['latencies_ms']['total_ms']['mean']} | {summary['latencies_ms']['total_ms']['p50']} | {summary['latencies_ms']['total_ms']['p95']} |
"""
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)

    print(md_content)
    print(f"\n[OK] Summary saved to {json_path} and {md_path}")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize RAGOps traces and KPIs")
    parser.add_argument(
        "--file",
        default=os.environ.get("TRACE_FILE", "traces/traces.jsonl"),
        help="Path to traces.jsonl (default: traces/traces.jsonl)",
    )
    parser.add_argument(
        "--output-dir",
        default="eval/results",
        help="Output directory for reports (default: eval/results)",
    )
    args = parser.parse_args()
    summarize_traces(Path(args.file), Path(args.output_dir))


if __name__ == "__main__":
    main()
