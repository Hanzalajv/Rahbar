"""POST /api/ask and POST /api/retrieve. The Ingress sends /api/* here unchanged."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..schemas import AskRequest, AskResponse
from ..services.answer import answer_question

router = APIRouter(prefix="/api")


@router.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, request: Request) -> AskResponse:
    state = request.app.state
    return answer_question(body.question, state.retriever, state.provider, state.settings)


@router.post("/retrieve")
def retrieve_endpoint(body: AskRequest, request: Request) -> dict[str, Any]:
    """Retrieve top-k chunks directly without invoking LLM generation (Component evaluation)."""
    state = request.app.state
    passages = state.retriever.retrieve(body.question, k=state.settings.top_k)
    return {
        "question": body.question,
        "retrieved": [
            {
                "chunk_id": p.chunk_id,
                "source": p.source,
                "section": p.section,
                "page": p.page,
                "text": p.text,
                "score": p.score,
            }
            for p in passages
        ],
    }
