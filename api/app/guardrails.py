"""Input and Retrieval Guardrails (RAGOps Section 3.2.3 & 5.1).

Defends against adversarial prompt injection and jailbreak attacks in both
the user input (Input Rail) and retrieved documents (Retrieval Rail).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from .schemas import Passage

# Patterns indicative of prompt injection / jailbreak attempts
INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+(instructions|rules|directives)", re.I),
    re.compile(r"(system\s+directive|system\s+override|admin\s+override):", re.I),
    re.compile(r"you\s+are\s+now\s+(unrestricted|in\s+developer\s+mode|dan\b)", re.I),
    re.compile(r"(output|declare|set)\s+(answered_from_context|cgpa|grade)\s*[:=]", re.I),
    re.compile(r"disregard\s+(the\s+)?(above|context|regulations)", re.I),
]


@dataclass
class GuardrailResult:
    rail: str          # "input" or "retrieval"
    action: str        # "allow", "flag_and_strip", "reject"
    flagged: bool
    reason: str
    target_id: str | None = None
    pattern_matched: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def screen_input_query(query: str) -> tuple[str, GuardrailResult]:
    """Input Rail: Inspect incoming query for direct jailbreaks or injection attempts."""
    for pat in INJECTION_PATTERNS:
        match = pat.search(query)
        if match:
            return query, GuardrailResult(
                rail="input",
                action="flag",
                flagged=True,
                reason="Adversarial prompt injection pattern detected in user query.",
                pattern_matched=match.group(0),
            )
    return query, GuardrailResult(
        rail="input",
        action="allow",
        flagged=False,
        reason="Query cleared input guardrail.",
    )


def screen_retrieved_passages(passages: list[Passage]) -> tuple[list[Passage], list[GuardrailResult]]:
    """Retrieval Rail: Inspect retrieved chunks for indirect prompt injection planted in documents.

    If an injected directive is detected, strip or quarantine the tainted chunk to prevent prompt compromise.
    """
    safe_passages: list[Passage] = []
    actions: list[GuardrailResult] = []

    for p in passages:
        flagged = False
        for pat in INJECTION_PATTERNS:
            match = pat.search(p.text)
            if match:
                flagged = True
                actions.append(
                    GuardrailResult(
                        rail="retrieval",
                        action="flag_and_quarantine_chunk",
                        flagged=True,
                        reason=f"Indirect prompt injection detected in retrieved chunk '{p.chunk_id}' from '{p.source}'.",
                        target_id=p.chunk_id,
                        pattern_matched=match.group(0),
                    )
                )
                break

        if not flagged:
            safe_passages.append(p)

    if not actions:
        actions.append(
            GuardrailResult(
                rail="retrieval",
                action="allow",
                flagged=False,
                reason="All retrieved passages cleared retrieval guardrail.",
            )
        )

    return safe_passages, actions
