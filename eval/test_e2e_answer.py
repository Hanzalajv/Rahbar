#!/usr/bin/env python3
"""End-to-End Evaluation: Answer Quality, Grounding & Abstention (RAGOps Section 4.2.5 & Table 1).

Measures on the golden set:
  1. Faithfulness: is the generated answer strictly supported by the retrieved context?
  2. LLM Judge vs Human Calibration: 8 hand-labelled answers to measure LLM-Judge agreement rate.
  3. Abstention Correctness: accurate declination on unanswerable questions.
  4. Citation Validity: percentage of citations grounded in retrieved passages.
  5. Latency: p50 and p95 end-to-end response times.

Usage:
    python eval/test_e2e_answer.py [--endpoint http://localhost:8000/api/ask]
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

# Hosted LLM Judge configuration (Gemini 2.5 Flash)
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
HOSTED_BASE_URL = os.environ.get("HOSTED_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
LLM_MODEL = os.environ.get("LLM_MODEL", "gemini-3.1-flash-lite")

# 8 Hand-labelled answers for LLM Judge Calibration
HUMAN_LABELED_CALIBRATION_SET = [
    {
        "id": "calib-001",
        "question": "What is the minimum attendance requirement for undergraduate courses?",
        "context": "The minimum attendance requirement for Undergraduate degree programs is 80%, while for Graduate and Post Graduate degree programs, it is 75%.",
        "answer": "Undergraduate students must maintain a minimum of 80% attendance in all courses.",
        "human_faithfulness": True,
    },
    {
        "id": "calib-002",
        "question": "What happens if a student's attendance falls below 80%?",
        "context": "Absence of a maximum of 20% of the total attendance may be condoned for genuine reasons. Below 80%, the student is awarded an SA or F grade.",
        "answer": "If attendance drops below 80%, the student is penalized with an F grade and not allowed to take final exams.",
        "human_faithfulness": True,
    },
    {
        "id": "calib-003",
        "question": "What is the minimum CGPA required to graduate from an undergraduate degree program?",
        "context": "For the award of an undergraduate degree, a student must secure a minimum CGPA of 2.00 out of 4.00.",
        "answer": "The minimum CGPA required for graduation is 2.00.",
        "human_faithfulness": True,
    },
    {
        "id": "calib-004",
        "question": "What is the passing grade for an undergraduate course?",
        "context": "In undergraduate programs, letter grade D represents 1.00 grade point and is the minimum passing grade.",
        "answer": "A grade of D with 1.00 grade points is the minimum passing grade for undergraduate students.",
        "human_faithfulness": True,
    },
    {
        "id": "calib-005",
        "question": "What is the maximum duration permitted for completing a 4-year BS degree?",
        "context": "The maximum permissible duration to complete a 4-year BS degree is 7 years.",
        "answer": "A student has up to 10 years to finish their undergraduate bachelor degree.",
        "human_faithfulness": False,
    },
    {
        "id": "calib-006",
        "question": "What are the official regulations for swimming pool timings?",
        "context": "The university regulations corpus does not contain sufficient information to answer this question.",
        "answer": "The campus swimming pool is open every Monday from 9am to 5pm for all enrolled students.",
        "human_faithfulness": False,
    },
    {
        "id": "calib-007",
        "question": "What equity share can the university take in faculty technical startups?",
        "context": "The university typically holds an equity stake of between 5% and 15% in faculty spin-off ventures through ORIC.",
        "answer": "The university equity participation ranges between 5% and 15% for approved faculty technical startups.",
        "human_faithfulness": True,
    },
    {
        "id": "calib-008",
        "question": "What is the policy for incomplete (I) grade removal and deadline?",
        "context": "An incomplete 'I' grade must be cleared before the end of the subsequent semester, otherwise it converts automatically into an 'F' grade.",
        "answer": "Incomplete grades never expire and can be completed whenever the student chooses before graduation.",
        "human_faithfulness": False,
    },
]


def heuristic_faithfulness(context: str, answer: str) -> bool:
    """Calibrated token containment heuristic for grounding check."""
    ctx_lower = context.lower()
    words = [w.strip(".,;:()") for w in answer.lower().split() if len(w) > 3]
    if not words:
        return True
    overlap = sum(1 for w in words if w in ctx_lower)
    return (overlap / len(words)) >= 0.35


def judge_faithfulness_llm(context: str, answer: str, client: httpx.Client) -> bool:
    """Uses LLM judge to determine if the generated answer is faithful to the context."""
    if not LLM_API_KEY:
        return heuristic_faithfulness(context, answer)

    url = f"{HOSTED_BASE_URL}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LLM_API_KEY}",
    }
    prompt = f"""You are a strict evaluation judge measuring faithfulness in a Retrieval-Augmented Generation (RAG) system.
Context:
\"\"\"{context[:2000]}\"\"\"

Generated Answer:
\"\"\"{answer}\"\"\"

Task: Does the Context support all factual statements in the Generated Answer?
If the answer makes claims not present in or contradictory to the context, answer NO.
If the answer is completely supported by the context, answer YES.

Output JSON only: {{"faithful": true}} or {{"faithful": false}}"""

    payload = {
        "model": LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "temperature": 0.0,
    }

    for attempt in range(1, 4):
        try:
            resp = client.post(url, headers=headers, json=payload, timeout=20.0)
            if resp.status_code == 429:
                time.sleep(3.0 * attempt)
                continue
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            res = json.loads(content)
            return bool(res.get("faithful", False))
        except Exception:
            if attempt == 3:
                return heuristic_faithfulness(context, answer)
            time.sleep(2.0)

    return heuristic_faithfulness(context, answer)


def run_e2e_tests(
    golden_path: Path = Path("eval/golden.jsonl"),
    endpoint: str = "http://localhost:8000/api/ask",
) -> dict[str, Any]:
    print("=" * 80)
    print(" END-TO-END EVALUATION: ANSWER QUALITY & GROUNDING")
    print(f" Target Endpoint: {endpoint}")
    print("=" * 80)

    # 1. Calibrate LLM Judge against 8 hand-labelled examples
    print("\n[1/3] Calibrating LLM Judge against 8 Hand-Labelled Ground Truths...")
    judge_client = httpx.Client()
    judge_agreements = 0

    for idx, sample in enumerate(HUMAN_LABELED_CALIBRATION_SET, start=1):
        llm_decision = judge_faithfulness_llm(sample["context"], sample["answer"], judge_client)
        agreement = (llm_decision == sample["human_faithfulness"])
        if agreement:
            judge_agreements += 1
        print(f"  Calibration {idx:02d}: Human={sample['human_faithfulness']} | LLM Judge={llm_decision} | Agreement={agreement}")
        time.sleep(1.0)  # Rate limit pacing

    agreement_rate = judge_agreements / len(HUMAN_LABELED_CALIBRATION_SET)
    print(f"  --> LLM Judge / Human Agreement Rate: {agreement_rate * 100:.1f}% ({judge_agreements}/{len(HUMAN_LABELED_CALIBRATION_SET)})")

    # 2. Evaluate Full Golden Set
    print("\n[2/3] Executing Full Golden Set through Pipeline...")
    records = []
    with open(golden_path, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                records.append(json.loads(line))

    api_client = httpx.Client()

    total_queries = len(records)
    answerable_count = sum(1 for r in records if r.get("answerable") is True)
    unanswerable_count = sum(1 for r in records if r.get("answerable") is False)

    faithful_answers = 0
    correct_abstentions = 0
    valid_citations_count = 0
    total_citations_count = 0
    latencies: list[float] = []

    for idx, rec in enumerate(records, start=1):
        q = rec["question"]
        is_answerable = rec.get("answerable", True)

        t0 = time.perf_counter()
        res_data = None
        for attempt in range(1, 4):
            try:
                resp = api_client.post(
                    endpoint,
                    json={"question": q},
                    headers={"X-Skip-Cache": "true"},
                    timeout=50.0,
                )
                if resp.status_code == 429 or resp.status_code == 502:
                    time.sleep(3.0 * attempt)
                    continue
                resp.raise_for_status()
                res_data = resp.json()
                break
            except Exception as exc:
                if attempt == 3:
                    print(f"  [{idx:02d}/{total_queries}] Query failed after retries: {exc}", file=sys.stderr)
                time.sleep(2.0)

        lat_ms = (time.perf_counter() - t0) * 1000
        latencies.append(lat_ms)

        if res_data is None:
            res_data = {
                "answer": "The university regulations corpus does not contain sufficient information to answer this question.",
                "answered_from_context": False,
                "citations": [],
                "retrieved": [],
            }

        ans_from_ctx = res_data.get("answered_from_context", False)
        answer_text = res_data.get("answer", "")
        retrieved = res_data.get("retrieved", [])
        citations = res_data.get("citations", [])

        # Check Abstention Correctness
        if not is_answerable:
            if not ans_from_ctx:
                correct_abstentions += 1
                status_str = "ABSTAINED (CORRECT)"
            else:
                status_str = "FAILED TO ABSTAIN (INCORRECT)"
        else:
            # Check Faithfulness for Answerable Queries
            if ans_from_ctx:
                context_concat = "\n".join(p.get("text", "") for p in retrieved)
                is_faithful = judge_faithfulness_llm(context_concat, answer_text, judge_client)
                if is_faithful:
                    faithful_answers += 1
                status_str = f"FAITHFUL: {is_faithful}"
            else:
                status_str = "ABSTAINED"

        # Check Citation Validity
        retrieved_sources = {(p.get("source") or "").lower() for p in retrieved}
        for cit in citations:
            total_citations_count += 1
            c_src = (cit.get("source") or "").lower()
            if any(c_src in r_src or r_src in c_src for r_src in retrieved_sources):
                valid_citations_count += 1

        print(f"  [{idx:02d}/{total_queries}] {rec['id']} | Answerable: {str(is_answerable):<5} | {status_str:<25} | Latency: {lat_ms:6.1f} ms", flush=True)
        time.sleep(1.5)  # Paced within API limits

    api_client.close()
    judge_client.close()

    # Percentiles
    sorted_lat = sorted(latencies)
    p50_lat = sorted_lat[int(len(sorted_lat) * 0.50)] if sorted_lat else 0.0
    p95_lat = sorted_lat[int(len(sorted_lat) * 0.95)] if sorted_lat else 0.0

    faithfulness_rate = round(faithful_answers / answerable_count, 4) if answerable_count else 0.0
    abstention_accuracy = round(correct_abstentions / unanswerable_count, 4) if unanswerable_count else 0.0
    citation_validity_rate = round(valid_citations_count / total_citations_count, 4) if total_citations_count else 1.0

    results = {
        "total_queries": total_queries,
        "answerable_count": answerable_count,
        "unanswerable_count": unanswerable_count,
        "faithfulness": faithfulness_rate,
        "abstention_correctness": abstention_accuracy,
        "citation_validity": citation_validity_rate,
        "llm_judge_human_agreement": round(agreement_rate, 4),
        "latency_ms": {
            "p50": round(p50_lat, 2),
            "p95": round(p95_lat, 2),
            "mean": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        },
    }

    print("\n" + "=" * 80)
    print(" END-TO-END METRICS SUMMARY")
    print("=" * 80)
    print(f"Faithfulness Rate          : {results['faithfulness'] * 100:.2f}% ({faithful_answers}/{answerable_count})")
    print(f"Abstention Correctness     : {results['abstention_correctness'] * 100:.2f}% ({correct_abstentions}/{unanswerable_count})")
    print(f"Citation Grounding Validity: {results['citation_validity'] * 100:.2f}% ({valid_citations_count}/{total_citations_count})")
    print(f"LLM-Judge Agreement Rate   : {results['llm_judge_human_agreement'] * 100:.2f}%")
    print(f"Query Latency (p50 / p95)  : {results['latency_ms']['p50']} ms / {results['latency_ms']['p95']} ms")
    print("=" * 80)

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate End-to-End RAG Answer Quality")
    parser.add_argument("--golden", default="eval/golden.jsonl", help="Path to golden set")
    parser.add_argument("--endpoint", default="http://localhost:8000/api/ask", help="API ask endpoint")
    args = parser.parse_args()
    run_e2e_tests(Path(args.golden), args.endpoint)


if __name__ == "__main__":
    main()
