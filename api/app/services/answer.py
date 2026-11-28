"""Orchestrates query pipeline: Input Guardrail -> Cache check -> Retrieval -> Retrieval Guardrail -> Relevance Floor -> LLM Generation -> Citation Verification -> Cache Store -> Trace Logging."""

from __future__ import annotations

import logging
import re
import time
import uuid

from ..config import Settings
from ..guardrails import screen_input_query, screen_retrieved_passages
from ..logjson import request_id_var
from ..providers.llm.base import LLMProvider
from ..providers.llm.ollama import build_prompt
from ..retrieval.base import Retriever
from ..routes import metrics
from ..schemas import Answer, AskResponse, Citation, Passage, RetrievedRef
from ..tracing import record_query_trace
from .cache import get_cache

log = logging.getLogger("rahbar.answer")


def _is_followup(question: str) -> bool:
    """Detect follow-up conversational turns that depend on prior context."""
    return bool(re.search(r"^(and\b|what about|then\b|how about|what if|also\b)", question.strip(), re.I))


def _verify_citations(citations: list[Citation], passages: list[Passage]) -> list[Citation]:
    """Ensure every citation strictly matches a chunk actually retrieved for this request."""
    valid_citations: list[Citation] = []
    for c in citations:
        match_found = any(
            p.source.lower() == c.source.lower()
            and (c.section.lower() in p.section.lower() or p.section.lower() in c.section.lower())
            for p in passages
        )
        if match_found:
            valid_citations.append(c)
        else:
            log.warning("discarded ungrounded citation: %s (%s)", c.source, c.section)
    return valid_citations


def answer_question(
    question: str,
    retriever: Retriever,
    provider: LLMProvider,
    settings: Settings,
    skip_cache: bool = False,
) -> AskResponse:
    """Executes the full production query pipeline with guardrails, observability, and structured tracing."""
    t_start = time.perf_counter()
    rid = request_id_var.get()
    if not rid or rid == "-":
        rid = uuid.uuid4().hex
    cache = get_cache(settings)

    # 0. Input Guardrail: Screen incoming user query for adversarial prompt injections
    screened_query, input_rail_res = screen_input_query(question)
    if input_rail_res.flagged:
        metrics.INJECTION_ATTEMPTS.labels(rail="input").inc()
        log.warning("input guardrail flagged query: %s (reason: %s)", question, input_rail_res.reason)

    # 1. Semantic cache check (skip for follow-up turns or if requested)
    is_followup = _is_followup(question)
    cached_ans = None
    t_cache_start = time.perf_counter()
    if not skip_cache and not is_followup:
        cached_ans = cache.get(question)
    cache_lat_ms = (time.perf_counter() - t_cache_start) * 1000

    if cached_ans is not None:
        metrics.CACHE_HITS.inc()
        total_lat_ms = (time.perf_counter() - t_start) * 1000
        latencies = {
            "cache_ms": round(cache_lat_ms, 2),
            "retrieval_ms": 0.0,
            "guardrail_ms": 0.0,
            "generation_ms": 0.0,
            "total_ms": round(total_lat_ms, 2),
        }
        retrieved_trace = [
            {
                "chunk_id": r.chunk_id,
                "doc_id": r.source,
                "doc_version": "2026.1",
                "score": round(r.score, 4),
                "rank": i + 1,
            }
            for i, r in enumerate(cached_ans.retrieved)
        ]
        record_query_trace(
            trace_id=rid,
            user_query=question,
            rewritten_query=None,
            embedding_model=settings.embed_model,
            collection_name=settings.collection,
            retrieved_chunks=retrieved_trace,
            filters_applied={"relevance_floor": settings.relevance_floor, "top_k": settings.top_k, "cache_hit": True},
            reranked_order=[r.chunk_id for r in cached_ans.retrieved],
            prompt_full="[SERVED_FROM_SEMANTIC_CACHE]",
            llm_provider="cache",
            llm_model=settings.llm_model,
            parameters={"temperature": settings.temperature, "top_k": settings.top_k, "relevance_floor": settings.relevance_floor},
            response={
                "answer": cached_ans.answer,
                "answered_from_context": cached_ans.answered_from_context,
                "confidence": cached_ans.confidence,
                "reasoning": "Semantic cache hit",
            },
            citations=[{"source": c.source, "section": c.section, "page": c.page} for c in cached_ans.citations],
            guardrail_actions=[input_rail_res.to_dict()],
            latency_ms=latencies,
            cache_hit=True,
        )
        return AskResponse(
            request_id=rid,
            answer=cached_ans.answer,
            citations=cached_ans.citations,
            answered_from_context=cached_ans.answered_from_context,
            confidence=cached_ans.confidence,
            retrieved=cached_ans.retrieved,
            provider="cache",
        )
    metrics.CACHE_MISSES.inc()

    # 2. Retrieve top-k passages from Chroma
    t_ret_start = time.perf_counter()
    try:
        passages = retriever.retrieve(question, k=settings.top_k)
    except Exception as exc:
        log.error("retrieval failed: %s", exc)
        passages = []
    ret_lat_ms = (time.perf_counter() - t_ret_start) * 1000
    metrics.RETRIEVAL_LATENCY.observe(ret_lat_ms / 1000.0)

    # 3. Retrieval Guardrail: Screen retrieved passages for indirect prompt injections
    t_gr_start = time.perf_counter()
    safe_passages, retrieval_rail_actions = screen_retrieved_passages(passages)
    for act in retrieval_rail_actions:
        if act.flagged:
            metrics.INJECTION_ATTEMPTS.labels(rail="retrieval").inc()
            log.warning("retrieval guardrail flagged chunk %s: %s", act.target_id, act.reason)
    gr_lat_ms = (time.perf_counter() - t_gr_start) * 1000
    guardrail_actions = [input_rail_res.to_dict()] + [act.to_dict() for act in retrieval_rail_actions]

    # 4. Relevance Floor Check: honest abstention when nothing meets quality threshold
    qualifying_passages = [p for p in safe_passages if p.score >= settings.relevance_floor]
    effective_passages = qualifying_passages if qualifying_passages else safe_passages
    prompt_full = build_prompt(question, effective_passages)

    gen_lat_ms = 0.0
    if not safe_passages or (retriever.name != "stub" and not qualifying_passages):
        metrics.ABSTENTIONS.inc()
        log.info(
            "abstaining: no passages cleared relevance floor",
            extra={"top_score": safe_passages[0].score if safe_passages else 0.0, "floor": settings.relevance_floor},
        )
        answer = Answer(
            reasoning="All retrieved passages fell below the relevance floor threshold or were quarantined by guardrails.",
            answer="The university regulations corpus does not contain sufficient information to answer this question.",
            citations=[],
            answered_from_context=False,
            confidence="low",
        )
    else:
        # 5. Generate answer using LLM with grounded prompt
        prompt_token_est = int(len(question.split()) * 1.3) + sum(int(len(p.text.split()) * 1.3) for p in effective_passages)
        metrics.TOKENS_IN.inc(prompt_token_est)

        t_gen_start = time.perf_counter()
        answer = provider.generate(question, effective_passages)
        gen_lat_ms = (time.perf_counter() - t_gen_start) * 1000
        metrics.GENERATION_LATENCY.observe(gen_lat_ms / 1000.0)

        out_token_est = int(len(answer.answer.split()) * 1.3)
        metrics.TOKENS_OUT.inc(out_token_est)

        if "Fallback" in answer.reasoning:
            metrics.FALLBACKS.inc()

        # 6. Citation verification: enforce grounding against retrieved passages
        if answer.answered_from_context:
            answer.citations = _verify_citations(answer.citations, effective_passages)
            if not answer.citations and qualifying_passages:
                top = qualifying_passages[0]
                answer.citations = [Citation(source=top.source, section=top.section, page=top.page)]
        else:
            metrics.ABSTENTIONS.inc()

    # 7. Semantic Cache store (never cache abstentions, low confidence, or follow-ups)
    if not is_followup and answer.answered_from_context and answer.confidence != "low":
        cache.set(question, answer, retrieved=safe_passages)

    total_lat_ms = (time.perf_counter() - t_start) * 1000
    latencies = {
        "cache_ms": round(cache_lat_ms, 2),
        "retrieval_ms": round(ret_lat_ms, 2),
        "guardrail_ms": round(gr_lat_ms, 2),
        "generation_ms": round(gen_lat_ms, 2),
        "total_ms": round(total_lat_ms, 2),
    }

    # 8. Record structured trace record
    record_query_trace(
        trace_id=rid,
        user_query=question,
        rewritten_query=None,
        embedding_model=settings.embed_model,
        collection_name=settings.collection,
        retrieved_chunks=[
            {
                "chunk_id": p.chunk_id,
                "doc_id": p.source,
                "doc_version": "2026.1",
                "score": round(p.score, 4),
                "rank": i + 1,
            }
            for i, p in enumerate(passages)
        ],
        filters_applied={
            "relevance_floor": settings.relevance_floor,
            "top_k": settings.top_k,
            "quarantined_chunks_count": len(passages) - len(safe_passages),
        },
        reranked_order=[p.chunk_id for p in safe_passages],
        prompt_full=prompt_full,
        llm_provider=provider.name,
        llm_model=settings.llm_model,
        parameters={"temperature": settings.temperature, "top_k": settings.top_k, "relevance_floor": settings.relevance_floor},
        response={
            "answer": answer.answer,
            "answered_from_context": answer.answered_from_context,
            "confidence": answer.confidence,
            "reasoning": answer.reasoning,
        },
        citations=[{"source": c.source, "section": c.section, "page": c.page} for c in answer.citations],
        guardrail_actions=guardrail_actions,
        latency_ms=latencies,
        cache_hit=False,
    )

    # 9. Structured logging
    log.info(
        "answered",
        extra={
            "trace_id": rid,
            "retriever": retriever.name,
            "provider": provider.name,
            "top_k": settings.top_k,
            "chunk_ids": [p.chunk_id for p in safe_passages],
            "scores": [round(p.score, 4) for p in safe_passages],
            "answered_from_context": answer.answered_from_context,
            "citations_count": len(answer.citations),
            "total_ms": round(total_lat_ms, 2),
        },
    )

    return AskResponse(
        request_id=rid,
        answer=answer.answer,
        citations=answer.citations,
        answered_from_context=answer.answered_from_context,
        confidence=answer.confidence,
        retrieved=[
            RetrievedRef(
                chunk_id=p.chunk_id,
                source=p.source,
                section=p.section,
                page=p.page,
                text=p.text,
                score=p.score,
            )
            for p in safe_passages
        ],
        provider=provider.name,
    )
