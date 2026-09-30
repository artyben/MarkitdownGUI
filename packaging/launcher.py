"""Entry point for the packaged application.

PyInstaller runs its entry script as a top-level module with no package context, so the relative
imports in ``markitdown_gui/__main__.py`` cannot work there. This launcher uses absolute imports.
``__main__.py`` is retained for development use via ``python -m markitdown_gui``.

The launcher also provides ``--self-check``, which verifies the application's operating
constraints against the installed artefact rather than against a development checkout. The
packaged application has no console, so the report is written to a file.
"""

from __future__ import annotations

import io
import multiprocessing
import socket
import sys
import tempfile
import traceback
from contextlib import suppress
from pathlib import Path

#: Modules excluded from the package, with the symbol each one exports. Each must be present as
#: a stub whose construction is refused.
_EXCLUDED_MODULES: tuple[tuple[str, str], ...] = (
    ("markitdown.converters._youtube_converter", "YouTubeConverter"),
    ("markitdown.converters._wikipedia_converter", "WikipediaConverter"),
    ("markitdown.converters._bing_serp_converter", "BingSerpConverter"),
    ("markitdown.converters._doc_intel_converter", "DocumentIntelligenceConverter"),
    ("markitdown.converters._cu_converter", "ContentUnderstandingConverter"),
    ("markitdown.converters._audio_converter", "AudioConverter"),
)

#: Packages that must not be importable, because each one can transmit data off the machine.
_EXCLUDED_PACKAGES: tuple[str, ...] = (
    "azure",
    "openai",
    "youtube_transcript_api",
    "speech_recognition",
    "pydub",
)

#: Width of the rules separating sections of the report.
_RULE_WIDTH = 64

#: Timeout, in seconds, for the deliberate connection attempts made during the check.
_CONNECT_TIMEOUT = 2

#: A public address used only to confirm that connecting to it is refused. It is never reached.
_UNREACHABLE_ADDRESS = ("93.184.216.34", 80)


class _Report:
    """Collects check results and counts failures."""

    def __init__(self) -> None:
        """Start an empty report."""
        self._out = io.StringIO()
        self.failures = 0

    def write(self, text: str) -> None:
        """Append raw text to the report."""
        self._out.write(text)

    def section(self, title: str) -> None:
        """Begin a new section."""
        self._out.write(f"\n-- {title} --\n")

    def check(self, label: str, *, passed: bool, detail: str = "") -> None:
        """Record the outcome of one check.

        Args:
            label: What was checked.
            passed: Whether it held.
            detail: Additional context, shown beneath the result.
        """
        if not passed:
            self.failures += 1
        self._out.write(f"[{'PASS' if passed else 'FAIL'}] {label}\n")
        if detail:
            self._out.write(f"        {detail}\n")

    def text(self) -> str:
        """Return the complete report."""
        return self._out.getvalue()


def _check_registry(report: _Report) -> None:
    """Verify that only the approved converters are registered."""
    from markitdown_gui.engine import registry  # noqa: PLC0415  (deferred: see module docstring)

    report.section("A1 control 1: converter registry")
    markitdown = registry.build_markitdown()
    names = set(registry.registered_converter_names(markitdown))
    report.check(
        "Registry matches the approved allow-list",
        passed=names == set(registry.ALLOWED_CONVERTERS),
        detail=f"{len(names)} converters registered",
    )
    for excluded in sorted(registry.EXCLUDED_CONVERTERS):
        report.check(f"Not registered: {excluded}", passed=excluded not in names)


def _check_excluded_code(report: _Report) -> None:
    """Verify that excluded code is absent from the package and refuses construction."""
    report.section("A1 control 2: excluded code absent from package")
    for module_name, symbol in _EXCLUDED_MODULES:
        module = sys.modules.get(module_name)
        is_stub = getattr(module, "_markitdown_gui_stub", False)
        report.check(f"Stubbed, real code absent: {module_name}", passed=bool(is_stub))
        if is_stub:
            report.check(
                f"  {symbol} construction refused",
                passed=_construction_is_refused(module, symbol),
            )

    for package in _EXCLUDED_PACKAGES:
        report.check(f"Cloud or network package absent: {package}", passed=_is_absent(package))


def _construction_is_refused(module: object, symbol: str) -> bool:
    """Return whether constructing *symbol* from *module* raises as intended."""
    try:
        getattr(module, symbol)()
    except RuntimeError:
        return True
    except Exception:  # noqa: BLE001  (any other failure means the stub is not behaving)
        return False
    return False


def _is_absent(package: str) -> bool:
    """Return whether *package* cannot be imported."""
    try:
        __import__(package)
    except ImportError:
        return True
    return False


def _check_egress(report: _Report) -> None:
    """Verify that the network egress block is installed and effective."""
    from markitdown_gui.engine import egress_guard  # noqa: PLC0415  (deferred: see docstring)
    from markitdown_gui.engine.errors import (  # noqa: PLC0415  (deferred: see docstring)
        NetworkAccessBlockedError,
    )

    report.section("A1 control 3: runtime egress guard")
    report.check("Guard installed", passed=egress_guard.is_installed())

    attempts: tuple[tuple[str, object], ...] = (
        ("DNS resolution blocked", lambda: socket.getaddrinfo("example.com", 443)),
        (
            "Outbound connection blocked",
            lambda: socket.create_connection(("example.com", 443), timeout=_CONNECT_TIMEOUT),
        ),
        (
            "Connection by raw IP blocked",
            lambda: socket.socket().connect(_UNREACHABLE_ADDRESS),
        ),
    )
    for label, attempt in attempts:
        try:
            attempt()  # type: ignore[operator]
        except NetworkAccessBlockedError:
            report.check(label, passed=True)
        except Exception as exc:  # noqa: BLE001  (blocked, but not by the guard)
            report.check(label, passed=False, detail=f"blocked by {type(exc).__name__}")
        else:
            report.check(label, passed=False, detail="the call succeeded")

    report.check("HTTP client blocked", passed=_http_client_is_blocked())


def _http_client_is_blocked() -> bool:
    """Return whether the HTTP client every dependency reaches for is unable to connect."""
    import requests  # noqa: PLC0415  (deferred: see module docstring)

    try:
        requests.get("https://example.com", timeout=_CONNECT_TIMEOUT)
    except Exception as exc:  # noqa: BLE001  (the guard's message must survive the wrapper)
        return "Network access is disabled" in repr(exc)
    return False


def _check_models(report: _Report) -> None:
    """Verify that every model is present locally."""
    from markitdown_gui.engine.ocr.engine import (  # noqa: PLC0415  (deferred: see module docstring)
        model_dir,
        verify_models,
    )
    from markitdown_gui.engine.ocr.tables import (  # noqa: PLC0415  (deferred: see docstring)
        TableRecogniser,
    )

    report.section("A1 control 4: models bundled locally")
    models = verify_models()
    report.check("Recognition models present", passed=len(models) == 3, detail=str(model_dir()))
    report.check("Table model present", passed=(model_dir() / TableRecogniser.MODEL_FILE).is_file())


def _check_conversion(report: _Report) -> None:
    """Verify that the application converts a document."""
    from markitdown_gui.engine.converter import (  # noqa: PLC0415  (deferred: see module docstring)
        Converter,
        OcrOptions,
    )

    report.section("Functional")
    with tempfile.TemporaryDirectory() as temporary:
        sample = Path(temporary) / "selfcheck.csv"
        sample.write_text("name,role\nJ Doe,Operations\n", encoding="utf-8")
        result = Converter(ocr=OcrOptions(enabled=False)).convert_file(sample)
        report.check("Conversion produces output", passed="J Doe" in result.markdown)


def _check_headless(report: _Report) -> None:
    """Verify that the headless entry points work on the built artefact.

    Checked here rather than only in the test suite because the headless path is the one a
    pipeline uses unattended, where a failure is discovered late or not at all.
    """
    from markitdown_gui.cli import EXIT_OK, run  # noqa: PLC0415  (deferred: see module docstring)

    report.section("Headless")
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        sample = root / "selfcheck.csv"
        sample.write_text("name,role\nJ Doe,Operations\n", encoding="utf-8")
        destination = root / "out"
        destination.mkdir()

        code = run(["--convert", str(sample), "--output", str(destination), "--quiet"])
        written = destination / "selfcheck.md"
        report.check("Headless conversion runs", passed=code == EXIT_OK)
        report.check("Headless conversion writes output", passed=written.is_file())

        report.check(
            "Headless analysis runs", passed=run(["--analyse", str(sample), "--quiet"]) == EXIT_OK
        )


def _check_logging(report: _Report) -> None:
    """Verify that diagnostics are disabled by default."""
    import logging  # noqa: PLC0415  (deferred: see module docstring)

    report.section("A3: logging")
    handlers = logging.getLogger().handlers
    report.check(
        "Diagnostics off by default",
        passed=not handlers or all(isinstance(h, logging.NullHandler) for h in handlers),
    )


def self_check(report_path: str | None) -> int:
    """Verify the application's operating constraints against the installed artefact.

    Args:
        report_path: File the report is written to. The packaged application has no console,
            so the report would otherwise be unavailable.

    Returns:
        0 if every check passed, 1 otherwise.
    """
    report = _Report()
    report.write("MarkItDown GUI - installed application self-check\n")
    report.write("=" * _RULE_WIDTH + "\n")

    try:
        from markitdown_gui import __version__  # noqa: PLC0415  (deferred: see module docstring)
        from markitdown_gui.engine import bootstrap  # noqa: PLC0415  (deferred: see docstring)

        bootstrap(diagnostics=False)
        report.write(f"\nVersion: {__version__}\nFrozen:  {getattr(sys, 'frozen', False)}\n")

        _check_registry(report)
        _check_excluded_code(report)
        _check_egress(report)
        _check_models(report)
        _check_conversion(report)
        _check_headless(report)
        _check_logging(report)
    except Exception:  # noqa: BLE001  (any failure here is itself a reportable result)
        report.failures += 1
        report.write("\nSELF-CHECK ABORTED:\n" + traceback.format_exc())

    report.write("\n" + "=" * _RULE_WIDTH + "\n")
    passed = report.failures == 0
    report.write(
        "RESULT: " + ("ALL CHECKS PASSED\n" if passed else f"{report.failures} CHECK(S) FAILED\n")
    )

    text = report.text()
    if report_path:
        # The report is also printed, so an unwritable path does not lose the result.
        with suppress(OSError):
            Path(report_path).write_text(text, encoding="utf-8")
    print(text)
    return 0 if passed else 1


def main() -> int:
    """Start the application, or run the self-check if asked.

    Returns:
        The process exit code.
    """
    # Harmless and required on Windows for any packaged application that might ever spawn a
    # child interpreter: without it a child relaunches the whole application instead of running
    # the worker function. This software creates no child processes of its own, but a
    # dependency may, and the call costs nothing in the parent.
    multiprocessing.freeze_support()

    if "--self-check" in sys.argv:
        index = sys.argv.index("--self-check")
        report_path = sys.argv[index + 1] if len(sys.argv) > index + 1 else None
        return self_check(report_path)

    # Headless mode, when the command line asks for it. The window is not created at all: a
    # scheduled task has no desktop to create it on.
    if any(argument in sys.argv for argument in ("--convert", "--analyse")):
        from markitdown_gui.cli import run  # noqa: PLC0415  (deferred: see docstring)

        return run(sys.argv[1:])

    from markitdown_gui.gui.app import main as run_app  # noqa: PLC0415  (deferred: see docstring)

    return run_app()


if __name__ == "__main__":
    sys.exit(main())
