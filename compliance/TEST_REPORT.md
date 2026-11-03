# Test Report

**Product:** MarkItDown GUI 0.4.2 · **Date:** 03 November 2026
**Platform:** Windows · Python 3.12.10

Generated from an actual test run by `tools/generate_test_report.py`, which records each test's outcome from pytest's own reports. The report is not written if any test file that ran has no section below, so it cannot understate what the suite covers.

## Result: **ALL TESTS PASSED**

`291 passed in 139.1s`

The whole suite runs as a build gate. `tools/build_release.py` runs it before packaging and produces no installer if any test fails. Which test verifies which requirement is recorded in `../docs/TRACEABILITY.md`, generated from the same suite.

| Suite | Tests | Result |
|---|---|---|
| Requirement A1 — fully local operation | 23 | PASS |
| Requirement A2 — no duplication or retention | 11 | PASS |
| Requirement A3 — no logging of file details | 15 | PASS |
| Conversion correctness | 31 | PASS |
| Estimation, scanning and OCR merge logic | 38 | PASS |
| Image export | 35 | PASS |
| Interface behaviour | 15 | PASS |
| Output prepared for a retrieval system | 22 | PASS |
| Reporting what a conversion lost, and estimating honestly | 24 | PASS |
| Advice on settings before converting | 27 | PASS |
| Operation without the interface | 15 | PASS |
| Licence notices | 7 | PASS |
| Hostile and edge-case inputs | 28 | PASS |
| **Total** | **291** | **PASS** |

---

## What each suite demonstrates

### Requirement A1 — fully local operation

`tests/test_compliance_a1_network.py` — 23 tests, all passing

Verifies all four network controls: the converter registry carries only offline converters; excluded converters are absent and refuse construction; the runtime egress guard blocks DNS, outbound connections, raw-IP connections, UDP and the `requests` library while permitting loopback; and all four OCR models resolve locally. Includes a drift guard that **fails the build** if a future MarkItDown upgrade introduces a converter that has not been assessed.

### Requirement A2 — no duplication or retention

`tests/test_compliance_a2_retention.py` — 11 tests, all passing

Verifies that temporary directories are destroyed on success, on exception and when orphaned; that source files are byte-for-byte unchanged after conversion (checked by hashing before and after); that no file is created outside the chosen output folder; that collision policies never destroy existing output; and that the settings structure contains no input-file identity.

### Requirement A3 — no logging of file details

`tests/test_compliance_a3_logging.py` — 15 tests, all passing

Converts the entire corpus with diagnostics **forced on at DEBUG**, the most verbose configuration the product allows, using a file whose name and contents are deliberately distinctive, then asserts that neither appears in any log record. Also covers exception tracebacks (which embed paths) and third-party library loggers. A canary assertion proves logging was genuinely capturing during the run, so the test cannot pass merely because nothing was logged.

### Conversion correctness

`tests/test_conversion.py` — 31 tests, all passing

Per-format conversion across PDF, DOCX, PPTX, XLSX, CSV, JSON, HTML and images; PowerPoint charts converting to Markdown data tables; scanned PDFs recovered by OCR; images of tables becoming real Markdown tables; OCR proven additive (extracted text is never lost when OCR is enabled); and typed, presentable errors for every failure mode.

### Estimation, scanning and OCR merge logic

`tests/test_estimate_and_merge.py` — 38 tests, all passing

Directory scanning correctly separating convertible from unsupported files with a reason for each; time estimation; duplicate suppression; reading-order reconstruction; HTML-to-Markdown table conversion; rejection of sparse grids so a diagram is not misreported as a table; and refusal to fetch externally referenced images.

### Image export

`tests/test_image_export.py` — 35 tests, all passing

Covers the optional export of document figures as image files: filtering of undersized and near-uniform images, deduplication of repeated images, preservation of original bytes and format, references that resolve relative to the Markdown, and export working independently of OCR. Includes build-gating compliance checks that **no image is written outside the user's chosen output folder**, that a crafted Office file whose image part is named `../../../evil.png` cannot escape the sidecar folder, and that exported image names and paths never reach a log.

### Interface behaviour

`tests/test_gui.py` — 15 tests, all passing

Drives the real window without a user: scanning a folder lists convertible and skipped files with a reason for each; conversion locks every registered control and releases them afterwards; a failing file is reported without stopping the batch; cancelling keeps files already converted; the batch progress bar appears only for multiple files; sub-options follow the option they depend on; and settings persist across sessions. The suite drives a shared Tk root and does not skip when a window cannot be created, so a genuine fault cannot be reported as an absent display.

### Output prepared for a retrieval system

`tests/test_output_shaping.py` — 22 tests, all passing

Covers the settings that shape output for a downstream AI system: page markers, heading inference from section numbering, a provenance block, and dividing a long document or combining several short ones to suit an upload limit. Two of these assert that the document's own words are unchanged, since marking and inference must add structure without altering content.

### Reporting what a conversion lost, and estimating honestly

`tests/test_completeness_and_calibration.py` — 24 tests, all passing

Covers the count of pages that produced no text: that a scanned page among typeset ones is counted when recognition is off (the case that otherwise converts silently and looks complete), that recognition recovers it, and that the loss reaches the result's notes and the front matter. Also covers learning this machine's speed from completed conversions, including that one absurd reading cannot ruin every later estimate.

### Advice on settings before converting

`tests/test_advisor.py` — 27 tests, all passing

Fixes each of the analyser's rules against a fixture exhibiting the condition it is for: a scan, a typeset document, ruled tables, unnumbered sections, images, office formats, damaged and unsupported files. Holds it to its promises: that advice is never applied without being asked for, that analysis writes nothing, that its findings repeat no document content, that it can be cancelled, and that one poor text layer in a batch does not force slow recognition on every other document.

### Operation without the interface

`tests/test_headless.py` — 15 tests, all passing

Drives the command-line entry point: conversion and analysis, usage errors and a missing source reported with distinct exit codes, one damaged file not stopping a run, failures reported by kind, content loss reported in the JSON record, an interrupted run resumed rather than repeated, and settings chosen by analysis recorded alongside the advice that chose them.

### Licence notices

`tests/test_licences.py` — 7 tests, all passing

Holds the licence notices that ship with the product to what actually ships: the runtime lockfile and PyInstaller, whose bootloader is embedded, and nothing else. Runs in a build environment with the test tools installed, so it would catch them being listed, which every release up to 0.4.1 did. A missing package or a version other than the one pinned stops the collection.

### Hostile and edge-case inputs

`tests/test_stress.py` — 28 tests, all passing

Large documents (120 pages), 50-sheet workbooks, password-protected PDFs, seven classes of malformed container, extension mismatch, nested archives, highly compressible archives, archive path traversal, eight awkward filename forms including non-Latin scripts and emoji, prompt cancellation, and batch resilience — one bad file never stops a batch, and the converter remains usable after a failure.

---

## Verification beyond the test suite

| Evidence | Where |
|---|---|
| Self-check of the **installed** application | run `MarkItDownGUI.exe --self-check <file>` |
| Per-user, no-admin installation verified by install, uninstall and reinstall | `COMPLIANCE_PACK.md` §7 |
| Requirement-to-test traceability | `../docs/TRACEABILITY.md` |
| Lint, format and strict type checking | `../docs/CODE_QUALITY_BASELINE.md` |
| Performance and memory measurements | `PERFORMANCE_REPORT.md` |
| Dependency inventory (57 components) | `SBOM-cyclonedx.json` |
| No identifying information in source or binaries | `python tools/check_no_identifying_info.py --dist <dir>` |

## Reproducing

```
python -m pytest              # full suite
python -m pytest -m stress    # hostile-input suite only
python tools/build_release.py   # gated release build
```

The test corpus is generated by the test fixtures rather than committed, so the suite is self-contained and the repository carries no binary blobs or sample documents.
