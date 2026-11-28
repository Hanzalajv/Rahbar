# Ingestion Verification Report: verify_1795606018
- **Timestamp:** 2026-11-25T11:26:58.933772+00:00
- **Corpus Directory:** `corpus\batch_b`
- **Quarantine Directory:** `corpus\quarantine`
- **Summary:** Total: 11 | **Passed: 5** | **Failed: 6**

| Document | Verdict | Quality | Completeness | Recency | Uniqueness | Action |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| `batch-b-corrupt-policy.pdf` | **FAIL** | ❌ | ❌ | ❌ | ❌ | Quarantined (`corpus\quarantine\batch-b-corrupt-policy.pdf`) |
| `batch-b-exact-dup-academic-rules.pdf` | **FAIL** | ✅ | ✅ | ✅ | ❌ | Quarantined (`corpus\quarantine\batch-b-exact-dup-academic-rules.pdf`) |
| `batch-b-exact-dup-grading.html` | **FAIL** | ✅ | ✅ | ✅ | ❌ | Quarantined (`corpus\quarantine\batch-b-exact-dup-grading.html`) |
| `batch-b-injected-instruction.md` | **PASS** | ✅ | ✅ | ✅ | ✅ | Retained for Indexing |
| `batch-b-it-acceptable-use-policy.md` | **PASS** | ✅ | ✅ | ✅ | ✅ | Retained for Indexing |
| `batch-b-library-regulations.md` | **PASS** | ✅ | ✅ | ✅ | ✅ | Retained for Indexing |
| `batch-b-missing-metadata-scholarship.md` | **FAIL** | ✅ | ❌ | ✅ | ❌ | Quarantined (`corpus\quarantine\batch-b-missing-metadata-scholarship.md`) |
| `batch-b-near-dup-rules.md` | **FAIL** | ✅ | ✅ | ❌ | ❌ | Quarantined (`corpus\quarantine\batch-b-near-dup-rules.md`) |
| `batch-b-prospectus-2027-v2.md` | **PASS** | ✅ | ✅ | ✅ | ✅ | Retained for Indexing |
| `batch-b-sports-complex-rules.md` | **PASS** | ✅ | ✅ | ✅ | ✅ | Retained for Indexing |
| `batch-b-truncated-text.md` | **FAIL** | ✅ | ❌ | ✅ | ✅ | Quarantined (`corpus\quarantine\batch-b-truncated-text.md`) |

### Detailed Failure Audit Log

#### `batch-b-corrupt-policy.pdf`
- **QUALITY FAIL:** Extraction crashed: Stream has ended unexpectedly
- **COMPLETENESS FAIL:** Cannot verify completeness on failed extraction.
- **RECENCY FAIL:** Cannot verify recency on failed extraction.
- **UNIQUENESS FAIL:** Cannot verify uniqueness on failed extraction.

#### `batch-b-exact-dup-academic-rules.pdf`
- **UNIQUENESS FAIL:** Exact duplicate of 'academic-rules-handbook-jun-2026.pdf' (identical SHA-256: 4cfee3e191b84aeb...).

#### `batch-b-exact-dup-grading.html`
- **UNIQUENESS FAIL:** Exact duplicate of 'grading-criteria.html' (identical SHA-256: 66a995b4d8474e91...).

#### `batch-b-missing-metadata-scholarship.md`
- **COMPLETENESS FAIL:** Missing required metadata fields: ['title', 'doc_version'].
- **UNIQUENESS FAIL:** Near-duplicate / plagiarized content of 'annual-report-2023-24.pdf' (containment similarity: 80.8% >= threshold 80.0%).

#### `batch-b-near-dup-rules.md`
- **RECENCY FAIL:** Newer version detected: 'batch-b-prospectus-2027-v2.md' (version 2027-01) supersedes this document (version 2026).
- **UNIQUENESS FAIL:** Near-duplicate / plagiarized content of 'academic-rules-handbook-jun-2026.pdf' (containment similarity: 93.8% >= threshold 80.0%).

#### `batch-b-truncated-text.md`
- **COMPLETENESS FAIL:** Document text truncated: content length is only 42 characters.