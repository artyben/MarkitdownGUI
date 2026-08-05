# Test Report

**Product:** MarkItDown GUI 0.1.0 · **Date:** 05 August 2026
**Platform:** Windows · Python 3.12.10

## Result: **ALL TESTS PASSED**

`154 passed in 45.65s`

The three compliance suites (A1, A2, A3) are **build gates**: `tools/build_release.py` runs them before packaging and produces no installer if any fails. They are enforcement, not documentation.

| Suite | Tests | Result |
|---|---|---|
| Requirement A1 — fully local operation | 21 | PASS |
| Requirement A2 — no duplication or retention | 11 | PASS |
| Requirement A3 — no logging of file details | 14 | PASS |
| Conversion correctness | 22 | PASS |
| Estimation, scanning and OCR merge logic | 30 | PASS |
| Image export | 28 | PASS |
| Hostile and edge-case inputs | 28 | PASS |
| **Total** | **154** | **PASS** |

---

## What each suite demonstrates

### Requirement A1 — fully local operation

`tests/test_compliance_a1_network.py` — 21 tests, all passing

Verifies all four network controls: the converter registry carries only offline converters; excluded converters are absent and refuse construction; the runtime egress guard blocks DNS, outbound connections, raw-IP connections, UDP and the `requests` library while permitting loopback; and all four OCR models resolve locally. Includes a drift guard that **fails the build** if a future MarkItDown upgrade introduces a converter that has not been assessed.

### Requirement A2 — no duplication or retention

`tests/test_compliance_a2_retention.py` — 11 tests, all passing

Verifies that temporary directories are destroyed on success, on exception and when orphaned; that source files are byte-for-byte unchanged after conversion (checked by hashing before and after); that no file is created outside the chosen output folder; that collision policies never destroy existing output; and that the settings structure contains no input-file identity.

### Requirement A3 — no logging of file details

`tests/test_compliance_a3_logging.py` — 14 tests, all passing

Converts the entire corpus with diagnostics **forced on at DEBUG**, the most verbose configuration the product allows, using a file whose name and contents are deliberately distinctive, then asserts that neither appears in any log record. Also covers exception tracebacks (which embed paths) and third-party library loggers. A canary assertion proves logging was genuinely capturing during the run, so the test cannot pass merely because nothing was logged.

### Conversion correctness

`tests/test_conversion.py` — 22 tests, all passing

Per-format conversion across PDF, DOCX, PPTX, XLSX, CSV, JSON, HTML and images; PowerPoint charts converting to Markdown data tables; scanned PDFs recovered by OCR; images of tables becoming real Markdown tables; OCR proven additive (extracted text is never lost when OCR is enabled); and typed, presentable errors for every failure mode.

### Estimation, scanning and OCR merge logic

`tests/test_estimate_and_merge.py` — 30 tests, all passing

Directory scanning correctly separating convertible from unsupported files with a reason for each; time estimation; duplicate suppression; reading-order reconstruction; HTML-to-Markdown table conversion; rejection of sparse grids so a diagram is not misreported as a table; and refusal to fetch externally referenced images.

### Image export

`tests/test_image_export.py` — 28 tests, all passing

Covers the optional export of document figures as image files: filtering of undersized and near-uniform images, deduplication of repeated images, preservation of original bytes and format, references that resolve relative to the Markdown, and export working independently of OCR. Includes build-gating compliance checks that **no image is written outside the user's chosen output folder**, that a crafted Office file whose image part is named `../../../evil.png` cannot escape the sidecar folder, and that exported image names and paths never reach a log.

### Hostile and edge-case inputs

`tests/test_stress.py` — 28 tests, all passing

Large documents (120 pages), 50-sheet workbooks, password-protected PDFs, seven classes of malformed container, extension mismatch, nested archives, highly compressible archives, archive path traversal, eight awkward filename forms including non-Latin scripts and emoji, prompt cancellation, and batch resilience — one bad file never stops a batch, and the converter remains usable after a failure.

---

## Verification beyond the test suite

| Evidence | Where |
|---|---|
| Self-check of the **installed** application | run `MarkItDownGUI.exe --self-check <file>` |
| Per-user, no-admin installation verified by install/uninstall/reinstall | `COMPLIANCE_PACK.md` §5 |
| Performance and memory measurements | `PERFORMANCE_REPORT.md` |
| Dependency inventory (57 components) | `SBOM-cyclonedx.json` |
| No identifying information in source or binaries | `python tools/check_no_identifying_info.py --dist <dir>` |

## Reproducing

```
python -m pytest              # full suite
python -m pytest -m stress    # hostile-input suite only
python tools/build_release.py --version 0.1.0   # gated release build
```

The test corpus is **generated by the test fixtures**, not committed, so the suite is self-contained and the repository carries no binary blobs or sample documents.
