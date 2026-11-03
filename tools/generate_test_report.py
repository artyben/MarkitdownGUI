r"""Generate the compliance-pack test report from a real test run.

Runs the suite in this process, records each test's outcome from pytest's own reports, and
writes `compliance/TEST_REPORT.md`. Generated rather than hand-written so the report cannot drift
from what the tests actually do.

    python tools\\generate_test_report.py
"""

from __future__ import annotations

import platform
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

# The version is declared once, by the package. Reading it here rather than repeating it keeps
# the report from stating a version the product does not carry.
from build_release import package_version

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = PROJECT_ROOT / "compliance" / "TEST_REPORT.md"

#: Test file -> (section title, what it demonstrates to a reviewer)
SECTIONS = {
    "test_compliance_a1_network.py": (
        "Requirement A1 — fully local operation",
        "Verifies all four network controls: the converter registry carries only offline "
        "converters; excluded converters are absent and refuse construction; the runtime egress "
        "guard blocks DNS, outbound connections, raw-IP connections, UDP and the `requests` "
        "library while permitting loopback; and all four OCR models resolve locally. Includes a "
        "drift guard that **fails the build** if a future MarkItDown upgrade introduces a "
        "converter that has not been assessed.",
    ),
    "test_compliance_a2_retention.py": (
        "Requirement A2 — no duplication or retention",
        "Verifies that temporary directories are destroyed on success, on exception and when "
        "orphaned; that source files are byte-for-byte unchanged after conversion (checked by "
        "hashing before and after); that no file is created outside the chosen output folder; "
        "that collision policies never destroy existing output; and that the settings structure "
        "contains no input-file identity.",
    ),
    "test_compliance_a3_logging.py": (
        "Requirement A3 — no logging of file details",
        "Converts the entire corpus with diagnostics **forced on at DEBUG**, the most verbose "
        "configuration the product allows, using a file whose name and contents are deliberately "
        "distinctive, then asserts that neither appears in any log record. Also covers exception "
        "tracebacks (which embed paths) and third-party library loggers. A canary assertion "
        "proves logging was genuinely capturing during the run, so the test cannot pass merely "
        "because nothing was logged.",
    ),
    "test_conversion.py": (
        "Conversion correctness",
        "Per-format conversion across PDF, DOCX, PPTX, XLSX, CSV, JSON, HTML and images; "
        "PowerPoint charts converting to Markdown data tables; scanned PDFs recovered by OCR; "
        "images of tables becoming real Markdown tables; OCR proven additive (extracted text is "
        "never lost when OCR is enabled); and typed, presentable errors for every failure mode.",
    ),
    "test_estimate_and_merge.py": (
        "Estimation, scanning and OCR merge logic",
        "Directory scanning correctly separating convertible from unsupported files with a "
        "reason for each; time estimation; duplicate suppression; reading-order reconstruction; "
        "HTML-to-Markdown table conversion; rejection of sparse grids so a diagram is not "
        "misreported as a table; and refusal to fetch externally referenced images.",
    ),
    "test_image_export.py": (
        "Image export",
        "Covers the optional export of document figures as image files: filtering of undersized "
        "and near-uniform images, deduplication of repeated images, preservation of original "
        "bytes and format, references that resolve relative to the Markdown, and export working "
        "independently of OCR. Includes build-gating compliance checks that **no image is written "
        "outside the user's chosen output folder**, that a crafted Office file whose image part "
        "is named `../../../evil.png` cannot escape the sidecar folder, and that exported image "
        "names and paths never reach a log.",
    ),
    "test_gui.py": (
        "Interface behaviour",
        "Drives the real window without a user: scanning a folder lists convertible and skipped "
        "files with a reason for each; conversion locks every registered control and releases "
        "them afterwards; a failing file is reported without stopping the batch; cancelling keeps "
        "files already converted; the batch progress bar appears only for multiple files; "
        "sub-options follow the option they depend on; and settings persist across sessions. The "
        "suite drives a shared Tk root and does not skip when a window cannot be created, so a "
        "genuine fault cannot be reported as an absent display.",
    ),
    "test_output_shaping.py": (
        "Output prepared for a retrieval system",
        "Covers the settings that shape output for a downstream AI system: page markers, "
        "heading inference from section numbering, a provenance block, and dividing a long "
        "document or combining several short ones to suit an upload limit. Two of these assert "
        "that the document's own words are unchanged, since marking and inference must add "
        "structure without altering content.",
    ),
    "test_completeness_and_calibration.py": (
        "Reporting what a conversion lost, and estimating honestly",
        "Covers the count of pages that produced no text: that a scanned page among typeset "
        "ones is counted when recognition is off (the case that otherwise converts silently and "
        "looks complete), that recognition recovers it, and that the loss reaches the result's "
        "notes and the front matter. Also covers learning this machine's speed from completed "
        "conversions, including that one absurd reading cannot ruin every later estimate.",
    ),
    "test_advisor.py": (
        "Advice on settings before converting",
        "Fixes each of the analyser's rules against a fixture exhibiting the condition it is "
        "for: a scan, a typeset document, ruled tables, unnumbered sections, images, office "
        "formats, damaged and unsupported files. Holds it to its promises: that advice is never "
        "applied without being asked for, that analysis writes nothing, that its findings "
        "repeat no document content, that it can be cancelled, and that one poor text layer in "
        "a batch does not force slow recognition on every other document.",
    ),
    "test_headless.py": (
        "Operation without the interface",
        "Drives the command-line entry point: conversion and analysis, usage errors and a "
        "missing source reported with distinct exit codes, one damaged file not stopping a run, "
        "failures reported by kind, content loss reported in the JSON record, an interrupted "
        "run resumed rather than repeated, and settings chosen by analysis recorded alongside "
        "the advice that chose them.",
    ),
    "test_licences.py": (
        "Licence notices",
        "Holds the licence notices that ship with the product to what actually ships: the "
        "runtime lockfile and PyInstaller, whose bootloader is embedded, and nothing else. Runs "
        "in a build environment with the test tools installed, so it would catch them being "
        "listed, which every release up to 0.4.1 did. A missing package or a version other than "
        "the one pinned stops the collection.",
    ),
    "test_stress.py": (
        "Hostile and edge-case inputs",
        "Large documents (120 pages), 50-sheet workbooks, password-protected PDFs, seven classes "
        "of malformed container, extension mismatch, nested archives, highly compressible "
        "archives, archive path traversal, eight awkward filename forms including non-Latin "
        "scripts and emoji, prompt cancellation, and batch resilience — one bad file never stops "
        "a batch, and the converter remains usable after a failure.",
    ),
}


class _ResultRecorder:
    """A pytest plugin that records the outcome of every test as it finishes.

    The suite runs in this process through :func:`pytest.main`, not by launching a second
    interpreter, and outcomes are read from pytest's own report objects. The previous version of
    this script parsed ``-v`` console output with regular expressions, which needed special
    handling for parametrised identifiers containing spaces and would have broken silently on
    any change to pytest's output format.
    """

    def __init__(self) -> None:
        """Start with nothing recorded."""
        #: Final outcome of each test, keyed by node identifier.
        self.outcomes: dict[str, str] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Fold one phase of one test into its outcome. Called by pytest for each phase.

        A test runs in three phases. A failure in any of them fails the test, including a
        teardown failure after the test body passed.
        """
        if report.failed:
            self.outcomes[report.nodeid] = "failed"
        elif report.nodeid in self.outcomes:
            return
        elif report.skipped:
            self.outcomes[report.nodeid] = "skipped"
        elif report.when == "call" and report.passed:
            self.outcomes[report.nodeid] = "passed"


@dataclass(frozen=True)
class _SuiteResult:
    """What one run of the suite produced."""

    #: Passed and failed counts for each test file, keyed by file name.
    per_file: dict[str, tuple[int, int]]
    passed: int
    failed: int
    skipped: int
    seconds: float
    #: Test files that ran but have no section in the report.
    undocumented: list[str]


def _run_suite() -> _SuiteResult:
    """Run the whole suite in this process and tally the results by file."""
    recorder = _ResultRecorder()
    started = time.perf_counter()
    pytest.main(["--rootdir", str(PROJECT_ROOT), str(PROJECT_ROOT / "tests")], plugins=[recorder])
    seconds = time.perf_counter() - started

    counts: dict[str, list[int]] = {}
    for node_id, outcome in recorder.outcomes.items():
        file_name = node_id.replace("\\", "/").split("::", 1)[0].rsplit("/", 1)[-1]
        tally = counts.setdefault(file_name, [0, 0, 0])
        tally[("passed", "failed", "skipped").index(outcome)] += 1

    return _SuiteResult(
        per_file={name: (tally[0], tally[1]) for name, tally in counts.items()},
        passed=sum(tally[0] for tally in counts.values()),
        failed=sum(tally[1] for tally in counts.values()),
        skipped=sum(tally[2] for tally in counts.values()),
        seconds=seconds,
        undocumented=sorted(name for name in counts if name not in SECTIONS),
    )


def main() -> int:
    """Run the test suite and write the report.

    Returns:
        0 if every test passed, 1 if any failed, 2 if a test file has no section in the report.
    """
    print("Running the test suite...")
    result = _run_suite()

    # A test file with no section here would be run and counted but described nowhere, so the
    # report would understate what the suite covers. Refusing is better than a quiet omission.
    if result.undocumented:
        print(
            "Report not written: these test files have no section in SECTIONS: "
            + ", ".join(result.undocumented)
        )
        return 2

    failed = result.failed
    per_file = {name: result.per_file.get(name, (0, 0)) for name in SECTIONS}
    total = result.passed
    summary = f"{result.passed} passed"
    if result.failed:
        summary += f", {result.failed} failed"
    if result.skipped:
        summary += f", {result.skipped} skipped"
    summary += f" in {result.seconds:.1f}s"
    verdict = "**ALL TESTS PASSED**" if failed == 0 else f"**{failed} TEST(S) FAILED**"

    lines = [
        "# Test Report",
        "",
        f"**Product:** MarkItDown GUI {package_version()} · "
        f"**Date:** {datetime.now(UTC).strftime('%d %B %Y')}",
        f"**Platform:** Windows · Python {platform.python_version()}",
        "",
        "Generated from an actual test run by `tools/generate_test_report.py`, which records each "
        "test's outcome from pytest's own reports. The report is not written if any test file "
        "that ran has no section below, so it cannot understate what the suite covers.",
        "",
        f"## Result: {verdict}",
        "",
        f"`{summary}`",
        "",
        "The whole suite runs as a build gate. `tools/build_release.py` runs it before packaging "
        "and produces no installer if any test fails. Which test verifies which requirement is "
        "recorded in `../docs/TRACEABILITY.md`, generated from the same suite.",
        "",
        "| Suite | Tests | Result |",
        "|---|---|---|",
    ]
    for name, (title, _) in SECTIONS.items():
        p, f = per_file[name]
        lines.append(f"| {title} | {p} | {'PASS' if f == 0 else f'{f} FAILED'} |")
    lines.append(f"| **Total** | **{total}** | **{'PASS' if failed == 0 else 'FAIL'}** |")

    lines += ["", "---", "", "## What each suite demonstrates", ""]
    for name, (title, description) in SECTIONS.items():
        p, f = per_file[name]
        lines += [
            f"### {title}",
            "",
            f"`tests/{name}` — {p} tests, {'all passing' if f == 0 else f'{f} FAILING'}",
            "",
            description,
            "",
        ]

    lines += [
        "---",
        "",
        "## Verification beyond the test suite",
        "",
        "| Evidence | Where |",
        "|---|---|",
        "| Self-check of the **installed** application "
        "| run `MarkItDownGUI.exe --self-check <file>` |",
        "| Per-user, no-admin installation verified by install, uninstall and reinstall "
        "| `COMPLIANCE_PACK.md` §7 |",
        "| Requirement-to-test traceability | `../docs/TRACEABILITY.md` |",
        "| Lint, format and strict type checking | `../docs/CODE_QUALITY_BASELINE.md` |",
        "| Performance and memory measurements | `PERFORMANCE_REPORT.md` |",
        "| Dependency inventory (57 components) | `SBOM-cyclonedx.json` |",
        "| No identifying information in source or binaries "
        "| `python tools/check_no_identifying_info.py --dist <dir>` |",
        "",
        "## Reproducing",
        "",
        "```",
        "python -m pytest              # full suite",
        "python -m pytest -m stress    # hostile-input suite only",
        "python tools/build_release.py   # gated release build",
        "```",
        "",
        "The test corpus is generated by the test fixtures rather than committed, so the suite is "
        "self-contained and the repository carries no binary blobs or sample documents.",
        "",
    ]

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n{summary}")
    print(f"Report written to {OUTPUT}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
