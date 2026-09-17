r"""Generate the compliance-pack test report from a real test run.

Runs the suite, captures the result, and writes `compliance/TEST_REPORT.md`. Generated rather
than hand-written so the report cannot drift from what the tests actually do.

    python tools\\generate_test_report.py
"""

from __future__ import annotations

import platform
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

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
    "test_stress.py": (
        "Hostile and edge-case inputs",
        "Large documents (120 pages), 50-sheet workbooks, password-protected PDFs, seven classes "
        "of malformed container, extension mismatch, nested archives, highly compressible "
        "archives, archive path traversal, eight awkward filename forms including non-Latin "
        "scripts and emoji, prompt cancellation, and batch resilience — one bad file never stops "
        "a batch, and the converter remains usable after a failure.",
    ),
}


def main() -> int:
    """Run the test suite and write the report.

    Returns:
        0 if every test passed, 1 if any failed, 2 if the counts do not reconcile.
    """
    print("Running the test suite...")
    completed = subprocess.run(
        # -o addopts= clears the "-q" in pytest.ini, which would otherwise cancel out "-v"
        # and suppress the per-test PASSED lines this report counts.
        [sys.executable, "-m", "pytest", "-o", "addopts=", "-v", "--tb=short"],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = completed.stdout + completed.stderr

    summary = "unknown"
    for line in reversed(output.splitlines()):
        if " passed" in line or " failed" in line:
            summary = line.strip().strip("= ")
            break

    failed = len(re.findall(r"FAILED", output))

    per_file: dict[str, tuple[int, int]] = {}
    for name in SECTIONS:
        # Parametrised test IDs contain spaces and brackets — e.g.
        # test_awkward_filenames[file with  multiple   spaces.txt] — so \S+ under-counts.
        file_passed = len(re.findall(rf"{re.escape(name)}::[^\n]*? PASSED", output))
        file_failed = len(re.findall(rf"{re.escape(name)}::[^\n]*? FAILED", output))
        per_file[name] = (file_passed, file_failed)

    total = sum(p for p, _ in per_file.values())

    # A report whose per-suite counts do not sum to the pytest total is wrong somewhere:
    # most likely a new test file that has not been given a section here.
    reported = int(match.group(1)) if (match := re.search(r"(\d+) passed", summary)) else -1
    if reported >= 0 and total + failed != reported:
        print(
            f"WARNING: per-suite counts ({total} passed + {failed} failed) do not reconcile "
            f"with the pytest total ({reported}). Report not written."
        )
        return 2
    verdict = "**ALL TESTS PASSED**" if failed == 0 else f"**{failed} TEST(S) FAILED**"

    lines = [
        "# Test Report",
        "",
        f"**Product:** MarkItDown GUI {package_version()} · "
        f"**Date:** {datetime.now(UTC).strftime('%d %B %Y')}",
        f"**Platform:** Windows · Python {platform.python_version()}",
        "",
        "Generated from an actual test run by `tools/generate_test_report.py`. The per-suite "
        "counts are reconciled against the pytest total, and the report is not written if they "
        "disagree.",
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
