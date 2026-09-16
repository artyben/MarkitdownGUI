r"""One-command reproducible release build — specification §10.3.

Runs the full pipeline with the compliance tests as gates. A failure in any gate stops the
build, so no artefact can be produced from a tree that does not satisfy them.

    python tools\\build_release.py --version 0.1.0

Steps:
    1. verify bundled model hashes against the manifest
    2. run the code quality gates: ruff check, ruff format --check, mypy --strict
    3. run the test suite (build gate)
    4. verify the traceability matrix is current (build gate)
    5. collect third-party licence texts
    6. PyInstaller build
    7. verify the frozen application (self-check, run against the built artefact)
    8. Inno Setup installer
    9. record SHA-256 of the installer and write a build report
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

#: Build output location. Defaults to a sibling of the project so that large, regenerable
#: artefacts (~300 MB per build) stay out of the source tree — and, in particular, out of any
#: cloud-synced folder the project may live in. Override with MDGUI_BUILD_ROOT.
BUILD_ROOT = Path(
    os.environ.get("MDGUI_BUILD_ROOT") or (PROJECT_ROOT.parent / "markitdown-gui-build")
)
DIST = BUILD_ROOT / "dist"
WORK = BUILD_ROOT / "work"
RELEASE = BUILD_ROOT / "release"

ISCC_CANDIDATES = [
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
    Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
    Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
]


def run(label: str, command: list[str], cwd: Path | None = None) -> None:
    """Run one build step, stopping the build if it fails.

    Args:
        label: Step name, shown before the command runs.
        command: Command and arguments to execute.
        cwd: Working directory. Defaults to the project root.

    Raises:
        SystemExit: If the command returns a non-zero exit code.
    """
    print(f"\n=== {label} ===")
    result = subprocess.run(command, cwd=str(cwd or PROJECT_ROOT), check=False)
    if result.returncode != 0:
        message = f"BUILD FAILED at: {label} (exit {result.returncode})"
        raise SystemExit(message)


def sha256(path: Path) -> str:
    """Return the uppercase SHA-256 digest of a file.

    Args:
        path: File to hash.

    Returns:
        The digest as uppercase hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def _parse_args() -> argparse.Namespace:
    """Parse the command line."""
    parser = argparse.ArgumentParser(description="Build a release of MarkItDown GUI.")
    parser.add_argument("--version", default="0.1.0")
    parser.add_argument(
        "--skip-tests",
        action="store_true",
        help="NOT for release builds; development convenience only",
    )
    parser.add_argument(
        "--skip-quality",
        action="store_true",
        help="NOT for release builds; skips lint, format and type gates",
    )
    return parser.parse_args()


def _run_gates(python: str, *, skip_quality: bool, skip_tests: bool) -> None:
    """Run the model, quality and test gates.

    Args:
        python: Interpreter to run the gates with.
        skip_quality: Whether to skip lint, format and type checks.
        skip_tests: Whether to skip the test suite.

    Raises:
        SystemExit: If any gate fails.
    """
    run("Verify bundled models", [python, "tools/fetch_models.py", "--verify"])

    # Configuration for all three quality gates is in pyproject.toml.
    if skip_quality:
        print("\n!! QUALITY GATES SKIPPED - this artefact must not be released !!")
    else:
        run("Lint (ruff)", [python, "-m", "ruff", "check", "."])
        run("Format check (ruff)", [python, "-m", "ruff", "format", "--check", "."])
        run("Static types (mypy --strict)", [python, "-m", "mypy"])

    if skip_tests:
        print("\n!! TESTS SKIPPED - this artefact must not be released !!")
    else:
        run("Test suite (build gate: A1/A2/A3 compliance)", [python, "-m", "pytest", "-q"])
        # Fails if a requirement cites a test that no longer exists, or if the committed
        # matrix no longer matches the registry.
        run(
            "Traceability matrix (build gate)",
            [python, "tools/generate_traceability.py", "--check"],
        )


def main() -> int:
    """Run the full release pipeline.

    Returns:
        0 on success.

    Raises:
        SystemExit: If any gate or build step fails.
    """
    args = _parse_args()

    python = sys.executable
    started = datetime.now(UTC)
    print(f"MarkItDown GUI release build {args.version}")
    print(f"Started {started.isoformat()}")

    _run_gates(python, skip_quality=args.skip_quality, skip_tests=args.skip_tests)

    run("Collect licence texts", [python, "tools/collect_licences.py"])

    # 4 - freeze
    for stale in (DIST / "MarkItDownGUI", WORK):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)
    run(
        "PyInstaller build",
        [
            python,
            "-m",
            "PyInstaller",
            "packaging/markitdown_gui.spec",
            "--noconfirm",
            "--distpath",
            str(DIST),
            "--workpath",
            str(WORK),
        ],
    )

    # 5 - verify the artefact we just built, not the source tree
    app = DIST / "MarkItDownGUI" / "MarkItDownGUI.exe"
    if not app.is_file():
        message = "BUILD FAILED: application executable not produced"
        raise SystemExit(message)
    report = BUILD_ROOT / "selfcheck.txt"
    print("\n=== Frozen application self-check ===")
    result = subprocess.run([str(app), "--self-check", str(report)], check=False)
    if report.is_file():
        print(report.read_text(encoding="utf-8"))
    if result.returncode != 0:
        message = "BUILD FAILED: the frozen application failed its self-check"
        raise SystemExit(message)

    # 6 - installer
    iscc = next((p for p in ISCC_CANDIDATES if p.is_file()), None)
    if iscc is None:
        message = "BUILD FAILED: Inno Setup (ISCC.exe) not found"
        raise SystemExit(message)
    RELEASE.mkdir(parents=True, exist_ok=True)
    run(
        "Inno Setup installer",
        [
            str(iscc),
            "installer.iss",
            f"/DAppVersion={args.version}",
            f"/DSourceDir={DIST / 'MarkItDownGUI'}",
            f"/DOutputDir={RELEASE}",
        ],
        cwd=PROJECT_ROOT / "packaging",
    )

    # 7 - provenance
    installer = RELEASE / f"MarkItDownGUI-{args.version}-Setup.exe"
    if not installer.is_file():
        message = "BUILD FAILED: installer not produced"
        raise SystemExit(message)

    digest = sha256(installer)
    installed_size = sum(
        f.stat().st_size for f in (DIST / "MarkItDownGUI").rglob("*") if f.is_file()
    )
    finished = datetime.now(UTC)

    skipped_note = "SKIPPED - NOT RELEASABLE"
    quality_outcome = (
        skipped_note if args.skip_quality else "ruff, ruff format, mypy --strict: passed"
    )
    test_outcome = skipped_note if args.skip_tests else "passed (build gate)"

    lines = [
        "# Build Report",
        "",
        f"- **Product:** MarkItDown GUI {args.version}",
        f"- **Built (UTC):** {finished.isoformat()}",
        f"- **Duration:** {(finished - started).total_seconds():.0f} s",
        f"- **Python:** {sys.version.split()[0]}",
        f"- **Quality gates:** {quality_outcome}",
        f"- **Tests:** {test_outcome}",
        f"- **Traceability matrix:** {test_outcome}",
        "- **Frozen self-check:** passed",
        "",
        "## Artefact",
        "",
        f"- **Installer:** `{installer.name}`",
        f"- **Installer size:** {installer.stat().st_size / 1e6:.1f} MB",
        f"- **Installed size:** {installed_size / 1e6:.1f} MB",
        f"- **SHA-256:** `{digest}`",
        "",
        "Verify with:",
        "",
        "```",
        f"Get-FileHash {installer.name} -Algorithm SHA256",
        "```",
        "",
    ]
    report_path = RELEASE / f"BUILD_REPORT-{args.version}.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")

    print("\n" + "=" * 64)
    print(f"BUILD SUCCEEDED\n  {installer}\n  SHA-256 {digest}")
    print(f"  Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
