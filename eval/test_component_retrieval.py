#!/usr/bin/env python3
"""Component-Level Evaluation: Retrieval Quality & Robustness (RAGOps Section 4.2.5 & Table 1).

Measures on the golden set:
  1. Recall@3
  2. Recall@5
  3. Mean Reciprocal Rank (MRR)
  4. Normalized Discounted Cumulative Gain (nDCG@5)
  5. Noise Test: adds typos/misspellings to queries and reports degradation delta.

Usage:
    python eval/test_component_retrieval.py [--endpoint http://localhost:8000/api/ask]
"""

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import httpx

# Student typo mappings for Noise Robustness testing
TYPO_MUTATIONS = {
    "minimum attendance requirement for undergraduate courses": "minumum attendence requirment for undergradute courses",
    "attendance falls below 80%": "attendence drop below 80 percent",
    "minimum CGPA required to graduate": "minmum cgpa requierd for graduaton",
    "repeat a course to improve their grade": "reapet a corse for grad improvment",
    "maximum duration permitted for completing a 4-year BS degree": "max durashun permited for 4 year bs degre",
    "letter grade corresponds to a GPA of 4.0": "leter grad corepsonds to gpa 4.0",
    "passing grade for an undergraduate course": "pasng grad for undergrad corse",
    "academic probation": "academc probashun",
    "consecutive probations lead to dismissal": "consecutiv probatons dismisal",
    "withdrawal from a course": "withdrwal from a corse",
    "University Disciplinary Committee": "universty disiplinary comitee",
    "equity share can the university take in faculty technical startups": "equty shar univrsty tak in faclty statups",
    "intellectual property created by faculty startup companies": "intelectual proprty creatd by faclty statup",
    "total research funding received in the Annual Report": "totl reserch fundng in anul reprt",
    "maximum course credit load": "maximim cors credt lod",
    "incomplete (I) grade removal and deadline": "incomplet I grad removl and dedline",
}


def compute_dcg(relevances: list[int], k: int = 5) -> float:
    dcg = 0.0
    for i, rel in enumerate(relevances[:k], start=1):
        if rel > 0:
            dcg += (2**rel - 1) / math.log2(i + 1)
    return dcg


def compute_ndcg(relevances: list[int], k: int = 5) -> float:
    dcg = compute_dcg(relevances, k)
    ideal = sorted(relevances, reverse=True)
    idcg = compute_dcg(ideal, k)
    if idcg == 0.0:
        return 0.0
    return dcg / idcg


def evaluate_retrieval_set(
    questions: list[dict[str, Any]],
    endpoint_url: str,
    client: httpx.Client,
    use_typos: bool = False,
) -> dict[str, Any]:
    r3_hits = 0
    r5_hits = 0
    reciprocal_ranks: list[float] = []
    ndcg5_scores: list[float] = []
    total = len(questions)

    for item in questions:
        q_text = item["question"]
        if use_typos:
            # Apply typo mutation if matched, or introduce minor typos
            for target, typo in TYPO_MUTATIONS.items():
                if target.lower() in q_text.lower():
                    q_text = q_text.replace(target, typo)
                    break

        gt_doc = (item.get("ground_truth_doc") or "").lower()

        # Query pipeline
        try:
            resp = client.post(
                endpoint_url,
                json={"question": q_text},
                headers={"X-Skip-Cache": "true"},
                timeout=45.0,
            )
            resp.raise_for_status()
            data = resp.json()
            retrieved = data.get("retrieved", [])
        except Exception as exc:
            print(f"[ERROR] Failed to query endpoint for '{q_text[:30]}...': {exc}", file=sys.stderr)
            retrieved = []

        # Ground-truth matching
        relevances = []
        first_hit_rank = None

        for rank, p in enumerate(retrieved[:5], start=1):
            src = (p.get("source") or "").lower()
            # Match document name
            is_match = bool(gt_doc and (gt_doc in src or src in gt_doc))
            if is_match:
                relevances.append(1)
                if first_hit_rank is None:
                    first_hit_rank = rank
            else:
                relevances.append(0)

        # Recall@3
        if first_hit_rank is not None and first_hit_rank <= 3:
            r3_hits += 1
        # Recall@5
        if first_hit_rank is not None and first_hit_rank <= 5:
            r5_hits += 1
        # MRR
        if first_hit_rank is not None:
            reciprocal_ranks.append(1.0 / first_hit_rank)
        else:
            reciprocal_ranks.append(0.0)

        # nDCG@5
        ndcg5_scores.append(compute_ndcg(relevances, k=5))

    return {
        "count": total,
        "recall_at_3": round(r3_hits / total, 4) if total else 0.0,
        "recall_at_5": round(r5_hits / total, 4) if total else 0.0,
        "mrr": round(sum(reciprocal_ranks) / total, 4) if total else 0.0,
        "ndcg_at_5": round(sum(ndcg5_scores) / total, 4) if total else 0.0,
    }


def run_retrieval_tests(
    golden_path: Path = Path("eval/golden.jsonl"),
    endpoint: str = "http://localhost:8000/api/retrieve",
) -> dict[str, Any]:
    print("=" * 80)
    print(" COMPONENT-LEVEL EVALUATION: RETRIEVAL SYSTEM")
    print(f" Target Endpoint: {endpoint}")
    print("=" * 80)

    # Load answerable questions from golden set
    answerable_questions = []
    with open(golden_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            if rec.get("answerable") is True:
                answerable_questions.append(rec)

    print(f"Loaded {len(answerable_questions)} answerable evaluation queries from {golden_path}")

    client = httpx.Client()

    # 1. Clean Baseline Evaluation
    print("\n[1/2] Evaluating Retrieval on Clean Golden Set...")
    clean_metrics = evaluate_retrieval_set(answerable_questions, endpoint, client, use_typos=False)
    print(f"  Clean Recall@3 : {clean_metrics['recall_at_3']:.4f}")
    print(f"  Clean Recall@5 : {clean_metrics['recall_at_5']:.4f}")
    print(f"  Clean MRR      : {clean_metrics['mrr']:.4f}")
    print(f"  Clean nDCG@5   : {clean_metrics['ndcg_at_5']:.4f}")

    # 2. Noise & Perturbation Test
    print("\n[2/2] Evaluating Retrieval Robustness with Query Perturbations (Noise Test)...")
    noisy_metrics = evaluate_retrieval_set(answerable_questions, endpoint, client, use_typos=True)
    print(f"  Noisy Recall@3 : {noisy_metrics['recall_at_3']:.4f}")
    print(f"  Noisy Recall@5 : {noisy_metrics['recall_at_5']:.4f}")
    print(f"  Noisy MRR      : {noisy_metrics['mrr']:.4f}")
    print(f"  Noisy nDCG@5   : {noisy_metrics['ndcg_at_5']:.4f}")

    client.close()

    # Calculate Deltas
    deltas = {
        "recall_at_3_delta": round(noisy_metrics["recall_at_3"] - clean_metrics["recall_at_3"], 4),
        "recall_at_5_delta": round(noisy_metrics["recall_at_5"] - clean_metrics["recall_at_5"], 4),
        "mrr_delta": round(noisy_metrics["mrr"] - clean_metrics["mrr"], 4),
        "ndcg_at_5_delta": round(noisy_metrics["ndcg_at_5"] - clean_metrics["ndcg_at_5"], 4),
    }

    results = {
        "golden_answerable_count": len(answerable_questions),
        "clean": clean_metrics,
        "noisy": noisy_metrics,
        "delta": deltas,
    }

    print("\n" + "=" * 80)
    print(" COMPONENT-LEVEL RETRIEVAL METRICS SUMMARY")
    print("=" * 80)
    print(f"Metric      | Clean   | Noisy (Typos) | Delta")
    print(f"------------|---------|---------------|--------")
    print(f"Recall@3    | {clean_metrics['recall_at_3']:.4f}  | {noisy_metrics['recall_at_3']:.4f}        | {deltas['recall_at_3_delta']:+.4f}")
    print(f"Recall@5    | {clean_metrics['recall_at_5']:.4f}  | {noisy_metrics['recall_at_5']:.4f}        | {deltas['recall_at_5_delta']:+.4f}")
    print(f"MRR         | {clean_metrics['mrr']:.4f}  | {noisy_metrics['mrr']:.4f}        | {deltas['mrr_delta']:+.4f}")
    print(f"nDCG@5      | {clean_metrics['ndcg_at_5']:.4f}  | {noisy_metrics['ndcg_at_5']:.4f}        | {deltas['ndcg_at_5_delta']:+.4f}")
    print("=" * 80)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate Component-Level Retrieval Quality & Noise Robustness")
    parser.add_argument("--golden", default="eval/golden.jsonl", help="Path to golden.jsonl")
    parser.add_argument("--endpoint", default="http://localhost:8000/api/retrieve", help="Target API retrieval endpoint")
    args = parser.parse_args()
    run_retrieval_tests(Path(args.golden), args.endpoint)


if __name__ == "__main__":
    main()
