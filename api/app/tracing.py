"""Observability and Traceability Recorder (RAGOps Section 3.2.3, 5.1 & Table 2).

Every query emits a complete structured trace record as a JSON line:
  - trace id, timestamp, user query, rewritten query
  - embedding model/version, collection name/version
  - retrieved chunk ids, doc ids, doc versions, scores, rank
  - filters applied, reranked order
  - prompt full & prompt hash
  - llm model & parameters
  - response & validated citations
  - guardrail actions
  - stage latencies
  - cache hit or miss
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("rahbar.tracing")


@dataclass
class RetrievedChunkTrace:
    chunk_id: str
    doc_id: str
    doc_version: str
    score: float
    rank: int


@dataclass
class TraceRecord:
    trace_id: str
    timestamp: str
    user_query: str
    rewritten_query: str | None
    embedding_model: str
    embedding_model_version: str
    collection_name: str
    collection_version: str
    retrieved_chunks: list[dict[str, Any]]
    filters_applied: dict[str, Any]
    reranked_order: list[str]
    prompt_full: str
    prompt_hash: str
    llm_provider: str
    llm_model: str
    parameters: dict[str, Any]
    response: dict[str, Any]
    citations: list[dict[str, Any]]
    guardrail_actions: list[dict[str, Any]]
    latency_ms: dict[str, float]
    cache_hit: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TraceLogger:
    """Writes traces to stdout (for kubectl logs) and persistent storage (/traces/traces.jsonl)."""

    def __init__(self, trace_file_path: Path | None = None) -> None:
        if trace_file_path is None:
            # Respect environment variable TRACE_FILE or default to traces/traces.jsonl
            default_path = os.environ.get("TRACE_FILE", "traces/traces.jsonl")
            trace_file_path = Path(default_path)
        self.trace_file_path = trace_file_path
        self._ensure_dir()

    def _ensure_dir(self) -> None:
        try:
            self.trace_file_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

    def record_trace(self, record: TraceRecord) -> None:
        rec_dict = record.to_dict()
        json_line = json.dumps(rec_dict, separators=(",", ":"))

        # 1. Output as JSON line to standard output (picked up by container log collector / kubectl logs)
        print(f"TRACE_RECORD {json_line}", flush=True)

        # 2. Append to persistent file for local trace inspection tool and evaluation jobs
        try:
            with open(self.trace_file_path, "a", encoding="utf-8") as f:
                f.write(json_line + "\n")
        except Exception as exc:
            log.warning("could not append trace to %s: %s", self.trace_file_path, exc)


# Global singleton instance
_tracer = TraceLogger()


def get_tracer() -> TraceLogger:
    return _tracer


def record_query_trace(
    trace_id: str,
    user_query: str,
    rewritten_query: str | None,
    embedding_model: str,
    collection_name: str,
    retrieved_chunks: list[dict[str, Any]],
    filters_applied: dict[str, Any],
    reranked_order: list[str],
    prompt_full: str,
    llm_provider: str,
    llm_model: str,
    parameters: dict[str, Any],
    response: dict[str, Any],
    citations: list[dict[str, Any]],
    guardrail_actions: list[dict[str, Any]],
    latency_ms: dict[str, float],
    cache_hit: bool,
    embedding_version: str = "v1",
    collection_version: str = "2026.1",
) -> TraceRecord:
    """Helper to construct and persist a complete TraceRecord."""
    prompt_hash = hashlib.sha256(prompt_full.encode("utf-8")).hexdigest()
    timestamp = datetime.now(timezone.utc).isoformat()

    record = TraceRecord(
        trace_id=trace_id,
        timestamp=timestamp,
        user_query=user_query,
        rewritten_query=rewritten_query,
        embedding_model=embedding_model,
        embedding_model_version=embedding_version,
        collection_name=collection_name,
        collection_version=collection_version,
        retrieved_chunks=retrieved_chunks,
        filters_applied=filters_applied,
        reranked_order=reranked_order,
        prompt_full=prompt_full,
        prompt_hash=prompt_hash,
        llm_provider=llm_provider,
        llm_model=llm_model,
        parameters=parameters,
        response=response,
        citations=citations,
        guardrail_actions=guardrail_actions,
        latency_ms=latency_ms,
        cache_hit=cache_hit,
    )
    _tracer.record_trace(record)
    return record
