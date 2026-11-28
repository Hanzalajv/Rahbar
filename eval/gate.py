#!/usr/bin/env python3
"""Release Gate Evaluation (RAGOps Section 4.2.6 & Deliverable C2).

Enforces strict quality, regression, safety, and latency thresholds before allowing
a pipeline candidate change to deploy to production.

Applies checks:
  1. Recall@5 drop vs baseline <= threshold (e.g. <= 2 percentage points)
  2. MRR drop vs baseline <= threshold (e.g. <= 5 percentage points)
  3. Faithfulness >= threshold (e.g. >= 85%)
  4. Abstention correctness >= threshold (e.g. >= 90%)
  5. Citation validity >= threshold (e.g. >= 95%)
  6. p95 latency <= threshold (e.g. <= 12,000 ms)

Exits with code 0 on PASS, code 1 on FAIL.

Usage:
    python eval/gate.py --baseline eval/results/eval_suite_latest.json --candidate eval/results/candidate_pass.json [--config eval/gate_config.yaml]
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml


def load_suite_data(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    # If run_suite format with run1/run2, extract run1 or best run
    if "run1" in data:
        return {
            "recall_at_3": data["run1"]["component_level"]["clean"]["recall_at_3"],
            "recall_at_5": data["run1"]["component_level"]["clean"]["recall_at_5"],
            "mrr": data["run1"]["component_level"]["clean"]["mrr"],
            "ndcg_at_5": data["run1"]["component_level"]["clean"]["ndcg_at_5"],
            "faithfulness": data["run1"]["e2e_level"]["faithfulness"],
            "abstention_correctness": data["run1"]["e2e_level"]["abstention_correctness"],
            "citation_validity": data["run1"]["e2e_level"]["citation_validity"],
            "latency_p50": data["run1"]["e2e_level"]["latency_ms"]["p50"],
            "latency_p95": data["run1"]["e2e_level"]["latency_ms"]["p95"],
        }
    return data


def apply_release_gate(baseline_data: dict[str, Any], candidate_data: dict[str, Any], config_path: Path) -> int:
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    th = cfg.get("thresholds", {})

    max_recall5_drop = th.get("max_recall_at_5_drop", 0.02)
    max_mrr_drop = th.get("max_mrr_drop", 0.05)
    min_faithfulness = th.get("min_faithfulness", 0.85)
    min_abstention = th.get("min_abstention_correctness", 0.90)
    min_citation_val = th.get("min_citation_validity", 0.95)
    max_p95_latency = th.get("max_p95_latency_ms", 12000.0)

    # Metric extractions
    b_rec5 = baseline_data.get("recall_at_5", 1.0)
    c_rec5 = candidate_data.get("recall_at_5", 0.0)
    rec5_drop = b_rec5 - c_rec5

    b_mrr = baseline_data.get("mrr", 1.0)
    c_mrr = candidate_data.get("mrr", 0.0)
    mrr_drop = b_mrr - c_mrr

    c_faith = candidate_data.get("faithfulness", 0.0)
    c_abst = candidate_data.get("abstention_correctness", 0.0)
    c_cit = candidate_data.get("citation_validity", 0.0)
    c_p95 = candidate_data.get("latency_p95", 99999.0)

    # Gate evaluations
    checks = [
        {
            "name": "Recall@5 Drop",
            "metric": f"{rec5_drop:+.4f}",
            "baseline": f"{b_rec5:.4f}",
            "candidate": f"{c_rec5:.4f}",
            "rule": f"Drop <= {max_recall5_drop:.2f}",
            "passed": rec5_drop <= max_recall5_drop,
        },
        {
            "name": "MRR Drop",
            "metric": f"{mrr_drop:+.4f}",
            "baseline": f"{b_mrr:.4f}",
            "candidate": f"{c_mrr:.4f}",
            "rule": f"Drop <= {max_mrr_drop:.2f}",
            "passed": mrr_drop <= max_mrr_drop,
        },
        {
            "name": "Faithfulness",
            "metric": f"{c_faith * 100:.2f}%",
            "baseline": f"{baseline_data.get('faithfulness', 0.0) * 100:.2f}%",
            "candidate": f"{c_faith * 100:.2f}%",
            "rule": f">= {min_faithfulness * 100:.1f}%",
            "passed": c_faith >= min_faithfulness,
        },
        {
            "name": "Abstention Correctness",
            "metric": f"{c_abst * 100:.2f}%",
            "baseline": f"{baseline_data.get('abstention_correctness', 0.0) * 100:.2f}%",
            "candidate": f"{c_abst * 100:.2f}%",
            "rule": f">= {min_abstention * 100:.1f}%",
            "passed": c_abst >= min_abstention,
        },
        {
            "name": "Citation Validity",
            "metric": f"{c_cit * 100:.2f}%",
            "baseline": f"{baseline_data.get('citation_validity', 0.0) * 100:.2f}%",
            "candidate": f"{c_cit * 100:.2f}%",
            "rule": f">= {min_citation_val * 100:.1f}%",
            "passed": c_cit >= min_citation_val,
        },
        {
            "name": "p95 Latency",
            "metric": f"{c_p95:.1f} ms",
            "baseline": f"{baseline_data.get('latency_p95', 0.0):.1f} ms",
            "candidate": f"{c_p95:.1f} ms",
            "rule": f"<= {max_p95_latency:.1f} ms",
            "passed": c_p95 <= max_p95_latency,
        },
    ]

    all_passed = all(chk["passed"] for chk in checks)

    print("\n" + "=" * 90)
    print(" RAGOps Release Gate Decision & Policy Evaluation")
    print(f" Policy: {config_path} | Overall Result: {'[PASS]' if all_passed else '[FAIL]'}")
    print("=" * 90)
    print(f"{'Gate Check':<24} | {'Baseline':<10} | {'Candidate':<10} | {'Policy Rule':<18} | {'Status':<8}")
    print("-" * 90)
    for c in checks:
        status_tag = "PASS" if c["passed"] else "FAIL"
        print(f"{c['name']:<24} | {c['baseline']:<10} | {c['candidate']:<10} | {c['rule']:<18} | {status_tag:<8}")
    print("=" * 90)

    if all_passed:
        print("\n>>> [RELEASE GATE: PASSED] All safety, quality, and latency gates satisfied. Safe to rollout candidate.\n")
        return 0
    else:
        print("\n>>> [RELEASE GATE: FAILED] Quality or latency regression detected. Candidate rejected.\n")
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate RAGOps Release Gate thresholds")
    parser.add_argument("--baseline", default="eval/results/eval_suite_latest.json", help="Path to baseline result JSON")
    parser.add_argument("--candidate", required=True, help="Path to candidate result JSON")
    parser.add_argument("--config", default="eval/gate_config.yaml", help="Path to gate_config.yaml")
    args = parser.parse_args()

    baseline_data = load_suite_data(Path(args.baseline))
    candidate_data = load_suite_data(Path(args.candidate))
    sys.exit(apply_release_gate(baseline_data, candidate_data, Path(args.config)))


if __name__ == "__main__":
    main()
