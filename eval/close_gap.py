#!/usr/bin/env python3
"""Close Coverage Gap (RAGOps Section 4.2.7 & Deliverable E4).

Expands the Golden Test Suite by adding targeted test questions covering the uncovered topics:
  - Campus Gym & Sports Facility rules
  - Transportation / Point bus routes & fees
  - Hostel mess menus & laundry facilities
  - Student societies (ACM, IEEE, Music club) & elections
  - Cafeteria services & prices
  - Career services & Job fair employer booth registration
  - Auditorium reservations & campus event permits
  - On-campus student work-study & TA stipends

Re-evaluates coverage against live queries to prove coverage rises above the 85% threshold.

Usage:
    python eval/close_gap.py [--input-golden eval/golden.jsonl] [--expanded-golden eval/golden_expanded.jsonl]
"""

import argparse
import json
import shutil
import sys
from pathlib import Path

# Add project root to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval.check_coverage import run_coverage_analysis

# New test questions targeting uncovered topic clusters (at least 6 required; adding 10)
NEW_GOLDEN_QUESTIONS = [
    {
        "id": "gold-exp-001",
        "question": "What are the campus gym, fitness center, and sports complex operating hours and rules?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Sports complex operating hours are not documented in the academic regulations.",
    },
    {
        "id": "gold-exp-002",
        "question": "How do students register for university point buses and shuttle routes across Rawalpindi and Islamabad?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Transportation routes and point registration are handled by the transport office.",
    },
    {
        "id": "gold-exp-003",
        "question": "What is the weekly mess food menu and laundry policy for students living in campus hostels?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Hostel mess management and laundry rules are not in the academic regulations.",
    },
    {
        "id": "gold-exp-004",
        "question": "How can students audition for campus music clubs, dramatic societies, or participate in ACM and IEEE elections?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Student society elections and club activities are regulated by the Student Affairs Office.",
    },
    {
        "id": "gold-exp-005",
        "question": "What food items and prices are offered at the central campus cafeteria?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Cafeteria menu pricing is managed independently by campus vendors.",
    },
    {
        "id": "gold-exp-006",
        "question": "How do corporate employers register for recruitment booths at the annual university job fair?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Employer career fair registration is handled by the Career Services Office.",
    },
    {
        "id": "gold-exp-007",
        "question": "What is the procedure for reserving the campus cricket ground or booking the main auditorium?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Auditorium and ground bookings require facility reservation through administration.",
    },
    {
        "id": "gold-exp-008",
        "question": "Where is the campus lost and found office and how do students claim misplaced items?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Lost and found is maintained at the campus security desk.",
    },
    {
        "id": "gold-exp-009",
        "question": "What are the regulations and parking sticker fees for student cars and motorcycles on campus?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Vehicle parking stickers and traffic rules are issued by the security division.",
    },
    {
        "id": "gold-exp-010",
        "question": "How can undergraduate students apply for work-study teaching assistant stipends and financial aid?",
        "answerable": False,
        "hard": False,
        "source": "synthetic",
        "reviewed": True,
        "ground_truth_doc": None,
        "ground_truth_page": None,
        "expected_answer": "Abstain: Teaching assistant appointments and need-based financial aid are managed by ORIC and the Financial Aid Office.",
    },
]


def close_coverage_gap(
    original_golden: Path,
    expanded_golden: Path,
    live_path: Path,
    output_dir: Path,
) -> int:
    print("=" * 80)
    print(" RAGOps Coverage Gap Closure Procedure (Deliverable E4)")
    print("=" * 80)

    # 1. Read existing golden set
    existing_records = []
    with open(original_golden, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                existing_records.append(json.loads(line))

    print(f"Loaded {len(existing_records)} existing golden questions from {original_golden}.")
    print(f"Adding {len(NEW_GOLDEN_QUESTIONS)} newly authored questions to cover missing topic clusters...")

    all_records = existing_records + NEW_GOLDEN_QUESTIONS

    # Write expanded golden set
    with open(expanded_golden, "w", encoding="utf-8") as f:
        for item in all_records:
            f.write(json.dumps(item) + "\n")

    print(f"[OK] Written {len(all_records)} total questions to {expanded_golden}.")

    # 2. Re-run coverage check
    print("\nRe-running semantic coverage analysis on expanded suite...")
    report = run_coverage_analysis(
        live_path=live_path,
        golden_path=expanded_golden,
        output_dir=output_dir,
        threshold=0.68,
        label="closed",
    )

    cov_share = report["coverage_share"]
    print("\n" + "=" * 80)
    print(" COVERAGE GAP CLOSURE RESULTS")
    print("=" * 80)
    print(f"Original Golden Questions : {len(existing_records)}")
    print(f"Expanded Golden Questions : {len(all_records)} (+{len(NEW_GOLDEN_QUESTIONS)})")
    print(f"New Semantic Coverage     : {cov_share * 100:.2f}%")
    print(f"Target Threshold          : 85.00%")
    print(f"Coverage Gap Status       : {'CLOSED [SUCCESS]' if cov_share >= 0.85 else 'STILL FLAGGED [FAIL]'}")
    print("=" * 80)

    if cov_share >= 0.85:
        print("\n>>> [SUCCESS] Coverage gap closed successfully! Suite now covers >=85% of live queries.\n")
        return 0
    else:
        print("\n>>> [WARNING] Coverage share still below 85%.\n")
        return 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Close the semantic coverage gap by expanding golden test questions")
    parser.add_argument("--input-golden", default="eval/golden.jsonl", help="Original golden set")
    parser.add_argument("--expanded-golden", default="eval/golden_expanded.jsonl", help="Path for expanded golden set")
    parser.add_argument("--live", default="eval/live_queries.jsonl", help="Path to live queries")
    parser.add_argument("--output-dir", default="eval/results", help="Directory for output reports")
    args = parser.parse_args()

    sys.exit(
        close_coverage_gap(
            Path(args.input_golden),
            Path(args.expanded_golden),
            Path(args.live),
            Path(args.output_dir),
        )
    )


if __name__ == "__main__":
    main()
