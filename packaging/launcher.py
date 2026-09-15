"""Frozen-application entry point.

PyInstaller executes its entry script as a top-level module with no package context, so the
relative imports in ``markitdown_gui/__main__.py`` cannot work there. This launcher uses absolute
imports instead.

``__main__.py`` is retained for development use (``python -m markitdown_gui``); this file is the
entry point for the packaged build.
"""

import multiprocessing
import sys


def self_check(report_path: str | None) -> int:
    """Verify the compliance controls **in the installed application**.

    Run against a deployed installation:

        MarkItDownGUI.exe --self-check report.txt

    This produces evidence about the artefact that is actually on the machine, rather than about
    a development checkout. The output is intended for the compliance pack (specification §5.5).
    Because the packaged application has no console, results are written to *report_path*.
    """
    import io
    import socket
    import traceback

    out = io.StringIO()
    failures = 0

    def check(label, condition, detail=""):
        nonlocal failures
        ok = bool(condition)
        if not ok:
            failures += 1
        out.write(f"[{'PASS' if ok else 'FAIL'}] {label}\n")
        if detail:
            out.write(f"        {detail}\n")

    out.write("MarkItDown GUI - installed application self-check\n")
    out.write("=" * 64 + "\n\n")

    try:
        from markitdown_gui import __version__
        from markitdown_gui.engine import bootstrap, egress_guard, registry
        from markitdown_gui.engine.errors import NetworkAccessBlockedError

        bootstrap(diagnostics=False)
        out.write(f"Version: {__version__}\nFrozen:  {getattr(sys, 'frozen', False)}\n\n")

        out.write("-- A1 control 1: converter registry --\n")
        md = registry.build_markitdown()
        names = set(registry.registered_converter_names(md))
        check(
            "Registry matches the approved allow-list",
            names == set(registry.ALLOWED_CONVERTERS),
            f"{len(names)} converters registered",
        )
        for excluded in sorted(registry.EXCLUDED_CONVERTERS):
            check(f"Not registered: {excluded}", excluded not in names)

        out.write("\n-- A1 control 2: excluded code absent from package --\n")
        for module_name, symbol in [
            ("markitdown.converters._youtube_converter", "YouTubeConverter"),
            ("markitdown.converters._wikipedia_converter", "WikipediaConverter"),
            ("markitdown.converters._bing_serp_converter", "BingSerpConverter"),
            ("markitdown.converters._doc_intel_converter", "DocumentIntelligenceConverter"),
            ("markitdown.converters._cu_converter", "ContentUnderstandingConverter"),
            ("markitdown.converters._audio_converter", "AudioConverter"),
        ]:
            module = sys.modules.get(module_name)
            is_stub = getattr(module, "_markitdown_gui_stub", False)
            check(f"Stubbed, real code absent: {module_name}", is_stub)
            if is_stub:
                try:
                    getattr(module, symbol)()
                    check(f"  {symbol} construction refused", False, "it was constructed")
                except RuntimeError:
                    check(f"  {symbol} construction refused", True)
                except Exception as exc:
                    check(f"  {symbol} construction refused", False, repr(exc))

        for banned in ("azure", "openai", "youtube_transcript_api", "speech_recognition", "pydub"):
            try:
                __import__(banned)
                check(f"Cloud/network SDK absent: {banned}", False, "it imported")
            except ImportError:
                check(f"Cloud/network SDK absent: {banned}", True)

        out.write("\n-- A1 control 3: runtime egress guard --\n")
        check("Guard installed", egress_guard.is_installed())
        for label, call in [
            ("DNS resolution blocked", lambda: socket.getaddrinfo("example.com", 443)),
            (
                "Outbound connection blocked",
                lambda: socket.create_connection(("example.com", 443), timeout=2),
            ),
            (
                "Connection by raw IP blocked",
                lambda: socket.socket().connect(("93.184.216.34", 80)),
            ),
        ]:
            try:
                call()
                check(label, False, "the call succeeded")
            except NetworkAccessBlockedError:
                check(label, True)
            except Exception as exc:
                check(label, False, f"blocked, but by {type(exc).__name__}")

        try:
            import requests

            requests.get("https://example.com", timeout=2)
            check("requests library blocked", False, "the call succeeded")
        except Exception as exc:
            check("requests library blocked", "Network access is disabled" in repr(exc))

        out.write("\n-- A1 control 4: models bundled locally --\n")
        from markitdown_gui.engine.ocr.engine import model_dir, verify_models
        from markitdown_gui.engine.ocr.tables import TableRecogniser

        models = verify_models()
        check("OCR models present", len(models) == 3, str(model_dir()))
        check("Table model present", (model_dir() / TableRecogniser.MODEL_FILE).is_file())

        out.write("\n-- functional --\n")
        import tempfile
        from pathlib import Path

        from markitdown_gui.engine.converter import Converter, OcrOptions

        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "selfcheck.csv"
            sample.write_text("name,role\nA Patel,Ops\n", encoding="utf-8")
            result = Converter(ocr=OcrOptions(enabled=False)).convert_file(sample)
            check("Conversion produces output", "Patel" in result.markdown)

        out.write("\n-- A3: logging --\n")
        import logging

        check(
            "Diagnostics off by default",
            all(isinstance(h, logging.NullHandler) for h in logging.getLogger().handlers)
            or not logging.getLogger().handlers,
        )

    except Exception:
        failures += 1
        out.write("\nSELF-CHECK ABORTED:\n" + traceback.format_exc())

    out.write("\n" + "=" * 64 + "\n")
    out.write(
        "RESULT: " + ("ALL CHECKS PASSED\n" if failures == 0 else f"{failures} CHECK(S) FAILED\n")
    )

    text = out.getvalue()
    if report_path:
        try:
            with open(report_path, "w", encoding="utf-8") as handle:
                handle.write(text)
        except OSError:
            pass
    try:
        print(text)
    except Exception:
        pass
    return 0 if failures == 0 else 1


def main() -> int:
    # Required before any process pool is created in a frozen build, or each worker would
    # relaunch the full application instead of running the worker function.
    multiprocessing.freeze_support()

    if "--self-check" in sys.argv:
        index = sys.argv.index("--self-check")
        report = sys.argv[index + 1] if len(sys.argv) > index + 1 else None
        return self_check(report)

    from markitdown_gui.gui.app import main as run_app

    return run_app()


if __name__ == "__main__":
    sys.exit(main())
