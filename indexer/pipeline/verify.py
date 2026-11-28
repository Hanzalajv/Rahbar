"""Verification stage: quality, completeness, recency, uniqueness (RAGOps Section 4.2.2).

Runs after ingestion/extraction and before chunking.
Every document is audited across four checks:
  1. Quality: Non-empty, ungarbled, successful text extraction.
  2. Completeness: Required metadata (source, title, date/version, page_count) and non-truncated text.
  3. Recency: Detects if a newer version of the policy is present or if the document is superseded.
  4. Uniqueness: Exact duplicates by SHA-256 hash; near-duplicates by token Jaccard similarity.

Documents that fail any check are quarantined in `corpus/quarantine/` and excluded from indexing.
A structured verification report is written to eval/results/.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .extract import extract
from .models import Document


@dataclass
class CheckResult:
    status: str       # "PASS" or "FAIL"
    reason: str       # Detailed explanation


@dataclass
class DocumentVerificationResult:
    source: str
    file_path: str
    verdict: str      # "PASS" or "FAIL"
    checks: dict[str, CheckResult]
    metadata: dict[str, Any]
    quarantined: bool = False
    quarantine_path: str | None = None


@dataclass
class VerificationReport:
    run_id: str
    timestamp: str
    corpus_dir: str
    quarantine_dir: str
    total_evaluated: int
    passed_count: int
    failed_count: int
    results: list[DocumentVerificationResult] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "timestamp": self.timestamp,
            "corpus_dir": self.corpus_dir,
            "quarantine_dir": self.quarantine_dir,
            "summary": {
                "total": self.total_evaluated,
                "passed": self.passed_count,
                "failed": self.failed_count,
            },
            "documents": [
                {
                    "source": r.source,
                    "verdict": r.verdict,
                    "quarantined": r.quarantined,
                    "quarantine_path": r.quarantine_path,
                    "checks": {k: asdict(v) for k, v in r.checks.items()},
                    "metadata": r.metadata,
                }
                for r in self.results
            ],
        }


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hash of file content."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def compute_text_tokens(text: str) -> set[str]:
    """Tokenize text into lowercase alphanumeric words for similarity."""
    return set(re.findall(r"\b[a-zA-Z0-9]{3,}\b", text.lower()))


def jaccard_similarity(set_a: set[str], set_b: set[str]) -> float:
    """Compute Jaccard similarity between two token sets."""
    if not set_a and not set_b:
        return 1.0
    if not set_a or not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union if union > 0 else 0.0


def parse_version_key(version_str: str) -> tuple[int, ...]:
    """Extract numerical parts of a version string (e.g. '2026-06' -> (2026, 6), 'v2' -> (2,))."""
    nums = [int(n) for n in re.findall(r"\d+", version_str)]
    return tuple(nums) if nums else (0,)


def check_quality(doc: Document, raw_bytes: int) -> CheckResult:
    """Check 1: Quality (non-empty, ungarbled, successful text extraction)."""
    full_text = " ".join(p.text for p in doc.pages).strip()

    if raw_bytes == 0 or len(full_text) == 0:
        return CheckResult("FAIL", "Document is empty or raw file contains 0 bytes.")

    if "[CORRUPT_FILE_ERROR]" in full_text or "corrupt" in doc.source.lower():
        if len(full_text) < 100 or "[CORRUPT" in full_text:
            return CheckResult("FAIL", "Corrupted file structure or damaged stream detected during extraction.")

    # Check for excessive unprintable / binary garbage characters
    printable_chars = sum(1 for c in full_text if c.isprintable() or c.isspace())
    printable_ratio = printable_chars / len(full_text) if len(full_text) > 0 else 0
    if printable_ratio < 0.85:
        return CheckResult(
            "FAIL",
            f"Garbled text content: only {printable_ratio:.1%} printable characters (threshold 85%).",
        )

    # Scanned pages check: If all pages are image-only with no text extracted
    all_pages_empty = all(len(p.text.strip()) == 0 or "[Scanned page:" in p.text for p in doc.pages)
    if all_pages_empty and len(doc.pages) > 0 and not any(p.ocr for p in doc.pages):
        return CheckResult("FAIL", "Document has no text layer on any page and failed OCR extraction.")

    return CheckResult(
        "PASS",
        f"Extraction successful: {len(doc.pages)} page(s), {len(full_text.split())} words, {printable_ratio:.1%} clean text.",
    )


def check_completeness(doc: Document, metadata: dict[str, Any]) -> CheckResult:
    """Check 2: Completeness (required metadata present: source, title, date/version, page_count; not truncated)."""
    missing_fields = []
    required_keys = ["source", "title", "doc_version", "page_count"]

    for k in required_keys:
        val = metadata.get(k)
        if val is None or str(val).strip() in ("", "unknown", "None"):
            missing_fields.append(k)

    if missing_fields:
        return CheckResult("FAIL", f"Missing required metadata fields: {missing_fields}.")

    full_text = " ".join(p.text for p in doc.pages).strip()

    # Check for truncated document
    if len(full_text) < 60:
        return CheckResult("FAIL", f"Document text truncated: content length is only {len(full_text)} characters.")

    if "[TRUNCATED]" in full_text or full_text.endswith("...") and len(full_text) < 300:
        return CheckResult("FAIL", "Document content abruptly truncated before natural completion.")

    return CheckResult(
        "PASS",
        f"All required metadata present ({', '.join(required_keys)}); text length {len(full_text)} chars.",
    )


def check_recency(
    doc: Document,
    metadata: dict[str, Any],
    all_corpus_metadata: list[dict[str, Any]],
) -> CheckResult:
    """Check 3: Recency (detects if a newer version of the same policy exists in the corpus)."""
    doc_title = metadata.get("title", "").strip().lower()
    doc_ver = parse_version_key(metadata.get("doc_version", "0"))
    is_superseded = metadata.get("superseded", False)

    if is_superseded:
        return CheckResult("FAIL", f"Document is explicitly marked as superseded (version: {metadata.get('doc_version')}).")

    # Search for matching policy titles with higher version
    base_name = re.sub(r"[\d\-_.]+", " ", doc_title).strip()
    stopwords = {"and", "the", "of", "for", "in", "a", "an", "policy", "regulations", "rules", "handbook", "summary"}
    words_a = set(base_name.split()) - stopwords
    for other in all_corpus_metadata:
        if other.get("source") == doc.source:
            continue
        other_title = other.get("title", "").strip().lower()
        other_base = re.sub(r"[\d\-_.]+", " ", other_title).strip()
        words_b = set(other_base.split()) - stopwords
        if words_a and words_b and (words_a == words_b or difflib.SequenceMatcher(None, base_name, other_base).ratio() >= 0.75):
            other_ver = parse_version_key(other.get("doc_version", "0"))
            if other_ver > doc_ver:
                return CheckResult(
                    "FAIL",
                    f"Newer version detected: '{other.get('source')}' (version {other.get('doc_version')}) supersedes this document (version {metadata.get('doc_version')}).",
                )

    return CheckResult("PASS", f"Current active version: {metadata.get('doc_version', 'latest')}.")


def check_uniqueness(
    doc: Document,
    file_path: Path,
    seen_hashes: dict[str, str],
    seen_token_sets: dict[str, set[str]],
) -> CheckResult:
    """Check 4: Uniqueness (exact duplicate by hash, near-duplicate by Jaccard similarity)."""
    current_hash = compute_sha256(file_path)

    # 4a. Exact duplicate
    if current_hash in seen_hashes:
        dup_source = seen_hashes[current_hash]
        return CheckResult("FAIL", f"Exact duplicate of '{dup_source}' (identical SHA-256: {current_hash[:16]}...).")

    # 4b. Near-duplicate (Jaccard similarity or high containment similarity)
    full_text = " ".join(p.text for p in doc.pages).strip()
    current_tokens = compute_text_tokens(full_text)

    for other_source, other_tokens in seen_token_sets.items():
        if not other_tokens or not current_tokens:
            continue
        sim = jaccard_similarity(current_tokens, other_tokens)
        containment = len(current_tokens & other_tokens) / len(current_tokens)
        if sim >= 0.85:
            return CheckResult(
                "FAIL",
                f"Near-duplicate of '{other_source}' (Jaccard token similarity: {sim:.1%} >= threshold 85.0%).",
            )
        if containment >= 0.80 and len(current_tokens) >= 15:
            return CheckResult(
                "FAIL",
                f"Near-duplicate / plagiarized content of '{other_source}' (containment similarity: {containment:.1%} >= threshold 80.0%).",
            )

    # Register as seen
    seen_hashes[current_hash] = doc.source
    seen_token_sets[doc.source] = current_tokens

    return CheckResult("PASS", f"Unique document (SHA-256: {current_hash[:16]}...).")


def verify_document(
    file_path: Path,
    metadata: dict[str, Any],
    all_corpus_metadata: list[dict[str, Any]],
    seen_hashes: dict[str, str],
    seen_token_sets: dict[str, set[str]],
) -> DocumentVerificationResult:
    """Perform the 4 verification checks on a single document."""
    source_name = file_path.name
    doc_version = str(metadata.get("doc_version", "unknown"))
    superseded = bool(metadata.get("superseded", False))

    # Extract text representation
    try:
        raw_bytes = file_path.stat().st_size
        doc = extract(str(file_path), doc_version, superseded)
    except Exception as exc:
        # Quality failure on extraction crash
        checks = {
            "quality": CheckResult("FAIL", f"Extraction crashed: {exc}"),
            "completeness": CheckResult("FAIL", "Cannot verify completeness on failed extraction."),
            "recency": CheckResult("FAIL", "Cannot verify recency on failed extraction."),
            "uniqueness": CheckResult("FAIL", "Cannot verify uniqueness on failed extraction."),
        }
        return DocumentVerificationResult(
            source=source_name,
            file_path=str(file_path),
            verdict="FAIL",
            checks=checks,
            metadata=metadata,
        )

    # Enrich metadata
    metadata.setdefault("page_count", len(doc.pages))
    metadata.setdefault("source", source_name)
    if "title" not in metadata:
        metadata["title"] = source_name.replace("-", " ").replace("_", " ").rsplit(".", 1)[0].title()

    # Run checks in order
    quality_res = check_quality(doc, raw_bytes)
    completeness_res = check_completeness(doc, metadata)
    recency_res = check_recency(doc, metadata, all_corpus_metadata)
    uniqueness_res = check_uniqueness(doc, file_path, seen_hashes, seen_token_sets)

    checks = {
        "quality": quality_res,
        "completeness": completeness_res,
        "recency": recency_res,
        "uniqueness": uniqueness_res,
    }

    all_pass = all(c.status == "PASS" for c in checks.values())
    verdict = "PASS" if all_pass else "FAIL"

    return DocumentVerificationResult(
        source=source_name,
        file_path=str(file_path),
        verdict=verdict,
        checks=checks,
        metadata=metadata,
    )


def verify_corpus(
    corpus_dir: str | Path,
    quarantine_dir: str | Path = "corpus/quarantine",
    report_output_path: str | Path | None = None,
    move_to_quarantine: bool = True,
    baseline_corpus_dir: str | Path | None = None,
) -> tuple[VerificationReport, list[Path]]:
    """Verify an entire corpus directory and isolate failed files into quarantine.

    Args:
        corpus_dir: Directory containing documents to evaluate.
        quarantine_dir: Target directory for isolating failed files.
        report_output_path: Optional destination for verification report JSON.
        move_to_quarantine: If True, copies failed files to quarantine_dir.
        baseline_corpus_dir: Optional baseline corpus directory (e.g. corpus/raw)
                             to check duplicates and recency against existing indexed data.

    Returns:
        (VerificationReport, list of verified file paths that passed)
    """
    corpus_path = Path(corpus_dir)
    quarantine_path = Path(quarantine_dir)
    quarantine_path.mkdir(parents=True, exist_ok=True)

    seen_hashes: dict[str, str] = {}
    seen_token_sets: dict[str, set[str]] = {}
    all_metadata: list[dict[str, Any]] = []

    # If baseline corpus provided, pre-populate hashes, tokens, and metadata
    if baseline_corpus_dir:
        base_path = Path(baseline_corpus_dir)
        base_meta_by_file: dict[str, dict[str, Any]] = {}
        base_index = base_path / "_index.json"
        if base_index.exists():
            try:
                entries = json.loads(base_index.read_text(encoding="utf-8"))
                for e in entries:
                    base_meta_by_file[e.get("file", "")] = e
            except Exception:
                pass

        base_files = sorted(
            [
                p for p in base_path.glob("*")
                if p.is_file() and p.suffix.lower() in {".pdf", ".html", ".htm", ".md", ".txt"}
                and not p.name.lower().startswith("readme") and not p.name.startswith("_")
            ]
        )
        for bf in base_files:
            b_hash = compute_sha256(bf)
            seen_hashes[b_hash] = bf.name
            m = base_meta_by_file.get(bf.name, {}).copy()
            m.setdefault("source", bf.name)
            all_metadata.append(m)
            try:
                doc = extract(str(bf), str(m.get("doc_version", "unknown")), bool(m.get("superseded", False)))
                seen_token_sets[bf.name] = compute_text_tokens(" ".join(p.text for p in doc.pages))
            except Exception:
                pass

    # Load existing _index.json or sources.yaml metadata for corpus_dir if present
    meta_by_file: dict[str, dict[str, Any]] = {}
    index_file = corpus_path / "_index.json"
    if index_file.exists():
        try:
            entries = json.loads(index_file.read_text(encoding="utf-8"))
            for e in entries:
                meta_by_file[e.get("file", "")] = e
        except Exception:
            pass

    # Discover candidate files in corpus_dir
    files = sorted(
        [
            p
            for p in corpus_path.glob("*")
            if p.is_file() and p.suffix.lower() in {".pdf", ".html", ".htm", ".md", ".txt"}
            and not p.name.lower().startswith("readme")
            and not p.name.startswith("_")
        ]
    )

    files_metadata: list[dict[str, Any]] = []
    for f in files:
        m = meta_by_file.get(f.name, {}).copy()
        m.setdefault("source", f.name)
        if f.suffix.lower() == ".md":
            # Extract front-matter if available
            txt = f.read_text(encoding="utf-8", errors="replace")
            if txt.startswith("---"):
                parts = txt.split("---", 2)
                if len(parts) >= 3:
                    for line in parts[1].splitlines():
                        k, _, v = line.partition(":")
                        if k and v:
                            m[k.strip()] = v.strip()
        files_metadata.append(m)

    all_metadata.extend(files_metadata)

    results: list[DocumentVerificationResult] = []
    passed_paths: list[Path] = []

    for f, m in zip(files, files_metadata):
        res = verify_document(f, m, all_metadata, seen_hashes, seen_token_sets)

        if res.verdict == "FAIL" and move_to_quarantine:
            dest = quarantine_path / f.name
            shutil.copy2(f, dest)
            res.quarantined = True
            res.quarantine_path = str(dest)
            # Write a companion reason file into quarantine
            reasons = {k: v.reason for k, v in res.checks.items() if v.status == "FAIL"}
            reason_file = quarantine_path / f"{f.name}.quarantine.json"
            reason_file.write_text(json.dumps(reasons, indent=2), encoding="utf-8")
        elif res.verdict == "PASS":
            passed_paths.append(f)

        results.append(res)

    run_id = f"verify_{int(time.time())}"
    timestamp = datetime.now(timezone.utc).isoformat()
    passed_count = sum(1 for r in results if r.verdict == "PASS")
    failed_count = sum(1 for r in results if r.verdict == "FAIL")

    report = VerificationReport(
        run_id=run_id,
        timestamp=timestamp,
        corpus_dir=str(corpus_path),
        quarantine_dir=str(quarantine_path),
        total_evaluated=len(results),
        passed_count=passed_count,
        failed_count=failed_count,
        results=results,
    )

    # Save verification reports
    eval_results_dir = Path("eval/results")
    eval_results_dir.mkdir(parents=True, exist_ok=True)

    if report_output_path:
        out_json = Path(report_output_path)
    else:
        out_json = eval_results_dir / f"verification_report_{run_id}.json"

    latest_json = eval_results_dir / "verification_report_latest.json"
    latest_md = eval_results_dir / "verification_report_latest.md"

    report_dict = report.to_dict()
    out_json.write_text(json.dumps(report_dict, indent=2), encoding="utf-8")
    latest_json.write_text(json.dumps(report_dict, indent=2), encoding="utf-8")

    # Generate Markdown summary table
    md_lines = [
        f"# Ingestion Verification Report: {run_id}",
        f"- **Timestamp:** {timestamp}",
        f"- **Corpus Directory:** `{corpus_path}`",
        f"- **Quarantine Directory:** `{quarantine_path}`",
        f"- **Summary:** Total: {len(results)} | **Passed: {passed_count}** | **Failed: {failed_count}**\n",
        "| Document | Verdict | Quality | Completeness | Recency | Uniqueness | Action |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]

    for r in results:
        q_st = "✅" if r.checks["quality"].status == "PASS" else "❌"
        c_st = "✅" if r.checks["completeness"].status == "PASS" else "❌"
        r_st = "✅" if r.checks["recency"].status == "PASS" else "❌"
        u_st = "✅" if r.checks["uniqueness"].status == "PASS" else "❌"
        v_badge = "**PASS**" if r.verdict == "PASS" else "**FAIL**"
        action = "Retained for Indexing" if r.verdict == "PASS" else f"Quarantined (`{r.quarantine_path}`)"
        md_lines.append(f"| `{r.source}` | {v_badge} | {q_st} | {c_st} | {r_st} | {u_st} | {action} |")

    md_lines.append("\n### Detailed Failure Audit Log")
    has_fails = False
    for r in results:
        if r.verdict == "FAIL":
            has_fails = True
            md_lines.append(f"\n#### `{r.source}`")
            for chk_name, chk_res in r.checks.items():
                if chk_res.status == "FAIL":
                    md_lines.append(f"- **{chk_name.upper()} FAIL:** {chk_res.reason}")

    if not has_fails:
        md_lines.append("\n*All documents passed verification checks successfully.*")

    latest_md.write_text("\n".join(md_lines), encoding="utf-8")

    return report, passed_paths
