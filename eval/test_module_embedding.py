#!/usr/bin/env python3
"""Module-Level Evaluation: Embedding Space Analysis (RAGOps Section 4.2.5 & Table 1).

Measures:
  1. Cosine similarity for 16 paraphrase pairs
  2. Cosine similarity for 16 unrelated pairs
  3. Margin / Gap: mean(paraphrase) - mean(unrelated)
  4. Embedding latency per chunk (ms)
  5. Determinism: max absolute difference between repeated embeddings of identical text
"""

import math
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
EMBED_MODEL = os.environ.get("EMBED_MODEL", "nomic-embed-text")

# 16 Semantic Paraphrase Pairs (Academic domain)
PARAPHRASE_PAIRS = [
    ("What is the minimum attendance required in undergraduate courses?", "How much attendance is mandatory for BS students to sit in exams?"),
    ("What happens if a student's attendance falls below 80 percent?", "What are the penalties for having less than eighty percent attendance?"),
    ("What is the minimum CGPA required to graduate with a BS degree?", "What cumulative GPA do I need to complete undergraduate graduation?"),
    ("How many times can an undergraduate student repeat a course?", "What is the repetition limit for course grade improvement?"),
    ("What is the maximum duration permitted for completing a BS degree?", "Within how many years must a four year bachelor degree be finished?"),
    ("What are the criteria for placing a student on academic probation?", "Under what academic standing conditions does a student enter probation?"),
    ("How many consecutive probations result in academic dismissal?", "When is a student expelled due to consecutive warning semesters?"),
    ("What is the passing grade for an undergraduate course?", "What is the lowest acceptable letter grade to pass a BS subject?"),
    ("What is the procedure for withdrawing from a course during the semester?", "How does an undergraduate officially drop a subject before the deadline?"),
    ("What equity stake does the university hold in faculty technical startups?", "How many shares or ownership percentage does the institution take in spin-offs?"),
    ("What is the role of the University Disciplinary Committee?", "What actions and penalties are administered by the student discipline board?"),
    ("What is the policy for removing an incomplete grade?", "How and when must an I grade be resolved by an instructor?"),
    ("How is the cumulative grade point average calculated?", "What is the mathematical formula for computing cumulative CGPA?"),
    ("What are the regulations concerning intellectual property licensing?", "How does the university ORIC manage patent ownership and technology licensing?"),
    ("What is the maximum course credit load allowed per semester?", "How many credit hours can an undergraduate register for in one term?"),
    ("What is the deadline for lodging a grade appeal with the department?", "How many days after results can a student appeal an unfair mark?"),
]

# 16 Semantically Unrelated Pairs (Academic vs unrelated concepts)
UNRELATED_PAIRS = [
    ("What is the minimum attendance required in undergraduate courses?", "How do you prepare authentic Italian tomato pasta from scratch?"),
    ("What is the minimum CGPA required to graduate with a BS degree?", "What is the distance from Mars to Jupiter in astronomical units?"),
    ("How many times can an undergraduate student repeat a course?", "How does photosynthesis convert sunlight into glucose in green leaves?"),
    ("What are the criteria for placing a student on academic probation?", "What are the rules of professional international cricket test matches?"),
    ("What equity stake does the university hold in faculty technical startups?", "Why do cats purr when they are relaxed or sleeping?"),
    ("What is the role of the University Disciplinary Committee?", "How do internal combustion automobile engines generate horsepower?"),
    ("What is the passing grade for an undergraduate course?", "What caused the historical economic collapse of the Dutch tulip market?"),
    ("What is the procedure for withdrawing from a course during the semester?", "How do marine biologists track whale migrations using satellite tags?"),
    ("What is the maximum duration permitted for completing a BS degree?", "What is the recipe for baking sourdough bread with active yeast starter?"),
    ("What is the policy for removing an incomplete grade?", "What are the architectural differences between Gothic and Baroque cathedrals?"),
    ("How many consecutive probations result in academic dismissal?", "How do modern commercial aircraft autopilot navigation systems work?"),
    ("What was the total research funding received in the Annual Report?", "What is the chemical composition of volcanic basalt rocks?"),
    ("What are the regulations concerning intellectual property licensing?", "How do desert camels conserve water during extreme heat?"),
    ("What is the maximum course credit load allowed per semester?", "What are the major guitar chords used in blues progressions?"),
    ("What letter grade corresponds to a GPA of 4.0?", "How does the human eye perceive different wavelengths of visible light?"),
    ("What is the deadline for lodging a grade appeal?", "What are the best soil fertilization techniques for growing indoor orchids?"),
]


def embed_text(text: str, client: httpx.Client) -> list[float]:
    url = f"{OLLAMA_URL}/api/embed"
    resp = client.post(url, json={"model": EMBED_MODEL, "input": [text]}, timeout=30.0)
    resp.raise_for_status()
    embeddings = resp.json().get("embeddings") or []
    if not embeddings or len(embeddings[0]) == 0:
        raise RuntimeError(f"Ollama returned empty embedding for model {EMBED_MODEL}")
    return embeddings[0]


def cosine_similarity(v1: list[float], v2: list[float]) -> float:
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return dot / (norm1 * norm2)


def run_embedding_module_tests() -> dict[str, Any]:
    print("=" * 80)
    print(f" MODULE-LEVEL EVALUATION: EMBEDDING MODEL ({EMBED_MODEL})")
    print("=" * 80)

    client = httpx.Client()

    # 1. Paraphrase pairs cosine similarity
    print(f"\n[1/4] Evaluating {len(PARAPHRASE_PAIRS)} Semantic Paraphrase Pairs...")
    paraphrase_sims: list[float] = []
    latencies: list[float] = []

    for idx, (q1, q2) in enumerate(PARAPHRASE_PAIRS, 1):
        t0 = time.perf_counter()
        v1 = embed_text(q1, client)
        latencies.append((time.perf_counter() - t0) * 1000)

        t1 = time.perf_counter()
        v2 = embed_text(q2, client)
        latencies.append((time.perf_counter() - t1) * 1000)

        sim = cosine_similarity(v1, v2)
        paraphrase_sims.append(sim)
        print(f"  Pair {idx:02d}: Cosine Sim = {sim:.4f} | \"{q1[:40]}...\"")

    mean_paraphrase = sum(paraphrase_sims) / len(paraphrase_sims)

    # 2. Unrelated pairs cosine similarity
    print(f"\n[2/4] Evaluating {len(UNRELATED_PAIRS)} Unrelated Query Pairs...")
    unrelated_sims: list[float] = []
    for idx, (q1, q2) in enumerate(UNRELATED_PAIRS, 1):
        v1 = embed_text(q1, client)
        v2 = embed_text(q2, client)
        sim = cosine_similarity(v1, v2)
        unrelated_sims.append(sim)
        print(f"  Pair {idx:02d}: Cosine Sim = {sim:.4f} | \"{q1[:30]}...\" vs \"{q2[:30]}...\"")

    mean_unrelated = sum(unrelated_sims) / len(unrelated_sims)
    margin = mean_paraphrase - mean_unrelated

    # 3. Latency per chunk
    mean_lat_ms = sum(latencies) / len(latencies)
    sorted_lat = sorted(latencies)
    p50_lat = sorted_lat[int(len(sorted_lat) * 0.50)]
    p95_lat = sorted_lat[int(len(sorted_lat) * 0.95)]

    # 4. Determinism Test
    print(f"\n[3/4] Running Determinism Verification (repeated identical embedding)...")
    test_str = "Undergraduate students must maintain at least 80% attendance in lectures and laboratory sessions."
    emb_a = embed_text(test_str, client)
    emb_b = embed_text(test_str, client)
    diffs = [abs(a - b) for a, b in zip(emb_a, emb_b)]
    max_diff = max(diffs)
    is_deterministic = max_diff < 1e-6

    client.close()

    results = {
        "model": EMBED_MODEL,
        "paraphrase_pairs_count": len(PARAPHRASE_PAIRS),
        "unrelated_pairs_count": len(UNRELATED_PAIRS),
        "mean_paraphrase_similarity": round(mean_paraphrase, 4),
        "min_paraphrase_similarity": round(min(paraphrase_sims), 4),
        "max_paraphrase_similarity": round(max(paraphrase_sims), 4),
        "mean_unrelated_similarity": round(mean_unrelated, 4),
        "min_unrelated_similarity": round(min(unrelated_sims), 4),
        "max_unrelated_similarity": round(max(unrelated_sims), 4),
        "similarity_gap": round(margin, 4),
        "latency_ms": {
            "mean": round(mean_lat_ms, 2),
            "p50": round(p50_lat, 2),
            "p95": round(p95_lat, 2),
        },
        "determinism": {
            "max_absolute_difference": max_diff,
            "deterministic": is_deterministic,
        },
    }

    print("\n" + "=" * 80)
    print(" MODULE-LEVEL RESULTS SUMMARY")
    print("=" * 80)
    print(f"Mean Paraphrase Similarity : {results['mean_paraphrase_similarity']:.4f}")
    print(f"Mean Unrelated Similarity  : {results['mean_unrelated_similarity']:.4f}")
    print(f"Semantic Separation Gap    : {results['similarity_gap']:.4f}")
    print(f"Embedding Latency (p50/p95): {results['latency_ms']['p50']:.1f} ms / {results['latency_ms']['p95']:.1f} ms")
    print(f"Determinism Max Diff       : {results['determinism']['max_absolute_difference']:.10e} (Deterministic: {is_deterministic})")
    print("=" * 80)

    return results


if __name__ == "__main__":
    run_embedding_module_tests()
