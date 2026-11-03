r"""One-command reproducible release build — specification §7.3.

Runs the full pipeline with the compliance tests as gates. A failure in any gate stops the
build, so no artefact can be produced from a tree that does not satisfy them.

    python tools\\build_release.py

The version comes from the package's own ``__version__``; ``--version`` only restates it and
fails if the two disagree. Output goes to ``%USERPROFILE%\.markitdown-gui\build`` unless
``MDGUI_BUILD_ROOT`` says otherwise.

Steps, in order:
    1. verify bundled model hashes against the manifest
    2. run the code quality gates: ruff check, ruff format --check, mypy --strict
    3. run the test suite (build gate)
    4. verify the traceability matrix is current (build gate)
    5. collect third-party licence texts
    6. PyInstaller build
    7. verify the frozen application (self-check, run against the built artefact)
    8. Inno Setup installer
    9. record SHA-256 of the installer and write a build report

Every step runs inside this process except three: ruff, Inno Setup's compiler, and the frozen
self-check. Each is a separate program with no in-process alternative, and each is started only
through :mod:`external_programs`, the one module the project's lint rule permits to launch a
program.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

# The sibling tools are imported and called as functions rather than launched as programs.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import collect_licences
import external_programs
import fetch_models
import generate_traceability
from external_programs import Program

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _default_build_root() -> Path:
    """Return the directory to build into when MDGUI_BUILD_ROOT is not set.

    A build produces roughly 700 MB of regenerable artefacts, which must not land in the source
    tree, in a synchronising folder such as OneDrive, or at the root of a drive. The local
    application-data folder looks like the conventional answer and is not: when a build runs
    from inside a packaged Windows application, as it does when an assistant running in the
    Claude desktop app builds the project, Windows silently redirects every write under
    ``AppData`` into that application's private storage. The build then succeeds, and the
    installer it reports is somewhere the developer cannot see. That happened to the 0.3.0 to
    0.4.1 builds.

    A folder in the user's profile but outside ``AppData`` is seen identically by every process,
    packaged or not, so the same files are visible whoever runs the build.

    Returns:
        The default build root.
    """
    return Path.home() / ".markitdown-gui" / "build"


#: Build output location. Override with MDGUI_BUILD_ROOT.
BUILD_ROOT = Path(os.environ.get("MDGUI_BUILD_ROOT") or _default_build_root())
DIST = BUILD_ROOT / "dist"
WORK = BUILD_ROOT / "work"
RELEASE = BUILD_ROOT / "release"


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


def package_version() -> str:
    """Return the version declared by the package, which is the single source for it.

    Read from the source text rather than by importing, so that the build does not depend on the
    package being importable in the interpreter running it.

    Returns:
        The version string.

    Raises:
        SystemExit: If no version declaration is found.
    """
    source = (PROJECT_ROOT / "src" / "markitdown_gui" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__ = "([^"]+)"', source, re.MULTILINE)
    if match is None:
        message = "BUILD FAILED: no __version__ declared in src/markitdown_gui/__init__.py"
        raise SystemExit(message)
    return match.group(1)


def _parse_args() -> argparse.Namespace:
    """Parse the command line.

    Raises:
        SystemExit: If an explicit --version disagrees with the package version.
    """
    declared = package_version()
    parser = argparse.ArgumentParser(description="Build a release of MarkItDown GUI.")
    parser.add_argument(
        "--version",
        default=declared,
        help=(
            "optional; must match the package version. Given only to state the expected "
            "version explicitly, so a stale command line cannot mislabel an artefact."
        ),
    )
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
    args = parser.parse_args()
    if args.version != declared:
        message = (
            f"BUILD FAILED: --version {args.version} disagrees with the package version "
            f"{declared}. Change src/markitdown_gui/__init__.py, not the command line."
        )
        raise SystemExit(message)
    return args


def step(label: str, action: Callable[[], int]) -> None:
    """Run one build step, stopping the build if it fails.

    Args:
        label: Step name, shown before the step runs.
        action: The step. Returns an exit status, zero for success.

    Raises:
        SystemExit: If the step returns a non-zero status.
    """
    print(f"\n=== {label} ===", flush=True)
    status = int(action())
    if status != 0:
        message = f"BUILD FAILED at: {label} (exit {status})"
        raise SystemExit(message)


def _pytest(arguments: list[str]) -> Callable[[], int]:
    """Return a step that runs pytest in this process."""
    import pytest  # noqa: PLC0415  (deferred: build-time dependency)

    return lambda: int(pytest.main(arguments))


def _mypy() -> int:
    """Run the strict type check in this process, using the configuration in pyproject.toml."""
    from mypy import api  # noqa: PLC0415  (deferred: build-time dependency)

    stdout, stderr, status = api.run([])
    print(stdout, end="")
    print(stderr, end="", file=sys.stderr)
    return status


def _ruff(arguments: list[str]) -> Callable[[], int]:
    """Return a step that runs the linter, one of the three permitted external programs."""
    return lambda: external_programs.run(Program.RUFF, arguments, cwd=PROJECT_ROOT)


def _run_gates(*, skip_quality: bool, skip_tests: bool) -> None:
    """Run the model, quality and test gates.

    Args:
        skip_quality: Whether to skip lint, format and type checks.
        skip_tests: Whether to skip the test suite.

    Raises:
        SystemExit: If any gate fails.
    """
    step("Verify bundled models", lambda: fetch_models.main(["--verify"]))

    # Configuration for all three quality gates is in pyproject.toml.
    if skip_quality:
        print("\n!! QUALITY GATES SKIPPED - this artefact must not be released !!")
    else:
        step("Lint (ruff)", _ruff(["check", "."]))
        step("Format check (ruff)", _ruff(["format", "--check", "."]))
        step("Static types (mypy --strict)", _mypy)

    if skip_tests:
        print("\n!! TESTS SKIPPED - this artefact must not be released !!")
    else:
        step(
            "Test suite (build gate: A1/A2/A3 compliance)",
            _pytest(["--rootdir", str(PROJECT_ROOT), str(PROJECT_ROOT / "tests")]),
        )
        # Fails if a requirement cites a test that no longer exists, or if the committed
        # matrix no longer matches the registry.
        step("Traceability matrix (build gate)", lambda: generate_traceability.main(["--check"]))


def _freeze() -> Path:
    """Build the one-folder application with PyInstaller, in this process.

    Returns:
        The built executable.

    Raises:
        SystemExit: If the build fails or produces no executable.
    """
    for stale in (DIST / "MarkItDownGUI", WORK):
        if stale.exists():
            shutil.rmtree(stale, ignore_errors=True)

    def build() -> int:
        import PyInstaller.__main__  # noqa: PLC0415  (deferred: build-time dependency)

        # PyInstaller reports failure by raising SystemExit, as its command line does.
        try:
            PyInstaller.__main__.run(
                [
                    str(PROJECT_ROOT / "packaging" / "markitdown_gui.spec"),
                    "--noconfirm",
                    "--distpath",
                    str(DIST),
                    "--workpath",
                    str(WORK),
                ]
            )
        except SystemExit as exit_:
            return exit_.code if isinstance(exit_.code, int) else 1
        return 0

    step("PyInstaller build", build)
    app = DIST / "MarkItDownGUI" / "MarkItDownGUI.exe"
    if not app.is_file():
        message = "BUILD FAILED: application executable not produced"
        raise SystemExit(message)
    return app


def _verify_frozen(app: Path) -> None:
    """Run the self-check against the artefact just built, not against the source tree.

    Everything before this point tests the source. What is installed is a frozen bundle with its
    own copy of every dependency, its own module stubs and its own model paths, and it is the
    bundle that has to satisfy the operating constraints. Running it is the only way to know.

    Args:
        app: The built executable.

    Raises:
        SystemExit: If the self-check fails.
    """
    report = BUILD_ROOT / "selfcheck.txt"
    print("\n=== Frozen application self-check ===", flush=True)
    status = external_programs.run(
        Program.BUILT_APPLICATION,
        ["--self-check", str(report)],
        cwd=BUILD_ROOT,
        built_application=app,
    )
    if report.is_file():
        print(report.read_text(encoding="utf-8"))
    if status != 0:
        message = "BUILD FAILED: the frozen application failed its self-check"
        raise SystemExit(message)


def _build_installer(version: str) -> Path:
    """Compile the installer with Inno Setup.

    Args:
        version: Version to stamp into the installer.

    Returns:
        The installer produced.

    Raises:
        SystemExit: If Inno Setup is missing, fails, or produces no installer.
    """
    RELEASE.mkdir(parents=True, exist_ok=True)
    try:
        step(
            "Inno Setup installer",
            lambda: external_programs.run(
                Program.INNO_SETUP,
                [
                    "installer.iss",
                    f"/DAppVersion={version}",
                    f"/DSourceDir={DIST / 'MarkItDownGUI'}",
                    f"/DOutputDir={RELEASE}",
                ],
                cwd=PROJECT_ROOT / "packaging",
            ),
        )
    except external_programs.ProgramNotFoundError as exc:
        message = f"BUILD FAILED: {exc}"
        raise SystemExit(message) from exc

    installer = RELEASE / f"MarkItDownGUI-{version}-Setup.exe"
    if not installer.is_file():
        message = "BUILD FAILED: installer not produced"
        raise SystemExit(message)
    return installer


def _write_provenance(
    args: argparse.Namespace, installer: Path, started: datetime
) -> tuple[Path, str]:
    """Record the installer's digest and the conditions it was built under.

    Args:
        args: The build's command line.
        installer: The installer produced.
        started: When the build began.

    Returns:
        The report written, and the installer's SHA-256.
    """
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
    return report_path, digest


def main() -> int:
    """Run the full release pipeline.

    Returns:
        0 on success.

    Raises:
        SystemExit: If any gate or build step fails.
    """
    args = _parse_args()
    # Every step runs from the project root, which is where the quality tools and pytest read
    # their configuration. Setting it once replaces passing it to each launched command.
    os.chdir(PROJECT_ROOT)

    started = datetime.now(UTC)
    print(f"MarkItDown GUI release build {args.version}")
    print(f"Started {started.isoformat()}")

    _run_gates(skip_quality=args.skip_quality, skip_tests=args.skip_tests)
    step("Collect licence texts", collect_licences.main)
    app = _freeze()
    _verify_frozen(app)
    installer = _build_installer(args.version)
    report_path, digest = _write_provenance(args, installer, started)

    print("\n" + "=" * 64)
    print(f"BUILD SUCCEEDED\n  {installer}\n  SHA-256 {digest}")
    print(f"  Report: {report_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
