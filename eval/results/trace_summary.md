# RAGOps Trace Observability Summary

**Generated At:** 2026-11-28T09:52:51.538158+00:00
**Total Traced Queries:** 63

## Key Performance Indicators (Deliverable D3)

| Metric | Value |
|---|---|
| **Abstention Rate** | 53.97% (34/63) |
| **Semantic Cache Hit Rate** | 9.52% (6/63) |
| **Flagged Injection Attempts** | 1 |

## Top-1 Retrieval Similarity Distribution

| Statistic | Score |
|---|---|
| Mean | 0.7353 |
| Min | 0.6257 |
| Max | 0.91 |
| **p50 (Median)** | 0.7407 |
| **p90** | 0.8176 |
| **p95** | 0.857 |

## Stage Latencies (ms)

| Stage | Mean (ms) | p50 (ms) | p95 (ms) |
|---|---|---|---|
| Cache Check | 534.54 | 144.78 | 1274.98 |
| Vector Retrieval | 232.96 | 147.88 | 587.5 |
| Guardrails Screen | 1.45 | 1.29 | 3.45 |
| LLM Generation | 14599.49 | 6979.9 | 51196.56 |
| **Total Query Latency** | 15510.43 | 7366.8 | 51540.45 |
