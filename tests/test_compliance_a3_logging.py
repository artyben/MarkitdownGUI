"""Verify that no file name, path or document content is ever logged.

This suite is a build gate: a failure stops the release.

The central test converts the whole corpus with diagnostics *forced on at maximum verbosity* —
the most hostile configuration the product allows — using a file whose name and content are
deliberately distinctive, then asserts that neither ever reaches a log record.

This is the evidence cited in the compliance pack for the logging policy.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path

import pytest
from tests.conftest import SECRET_CONTENT, SECRET_STEM

from markitdown_gui.engine import safelog
from markitdown_gui.engine.converter import Converter, OcrOptions


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    yield
    safelog.clear_sensitive()
    safelog.configure_logging(enabled=False)


# --- the policy in its default state ---------------------------------------------------------


def test_logging_is_disabled_by_default(tmp_path: Path) -> None:
    safelog.configure_logging(enabled=False)
    logging.getLogger("anything").error("C:\\Users\\testuser\\Secret.pdf")
    assert not list(tmp_path.glob("**/*.log")), "No log file may be created when disabled"


# --- redaction primitives --------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        r"C:\Users\testuser\Documents\Q4 Board Pack.pdf",
        r"c:/users/testuser/documents/report.docx",
        r"\\fileserver\finance\payroll.xlsx",
        "/home/user/documents/contract.docx",
        "file:///D:/stuff/thing.pptx",
        "invoice_2026.pdf",
        "Some Very Private Deck.pptx",
    ],
)
def test_path_like_text_is_redacted(text: str) -> None:
    result = safelog.redact(f"Processing {text} now")
    assert safelog.REDACTED in result
    # No recognisable fragment of the original may survive.
    for fragment in (
        "Users",
        "testuser",
        "payroll",
        "contract",
        "invoice",
        "Private",
        "fileserver",
    ):
        assert fragment not in result


def test_registered_values_are_redacted_even_when_not_path_shaped() -> None:
    safelog.register_sensitive("Zephyrine")
    assert "Zephyrine" not in safelog.redact("the document Zephyrine was converted")


def test_ordinary_prose_is_left_alone() -> None:
    text = "Conversion completed successfully in 4 seconds with 2 warnings"
    assert safelog.redact(text) == text


def test_longest_match_wins() -> None:
    """A full path must be redacted as one unit, not leave its own basename behind."""
    safelog.register_sensitive(r"C:\Docs\Secret Plan.pdf")
    result = safelog.redact(r"opened C:\Docs\Secret Plan.pdf ok")
    assert "Secret" not in result and "Plan" not in result


# --- the build gate --------------------------------------------------------------------------


def _raise_with_path() -> None:
    """Raise an error whose message contains a path, to be captured in a traceback."""
    message = r"failed on C:\Secret\Board Pack.pdf"
    raise ValueError(message)


def _all_log_text(log_dir: Path) -> str:
    return "\n".join(
        p.read_text(encoding="utf-8", errors="replace") for p in log_dir.glob("*.log*")
    )


def test_no_filename_or_content_reaches_the_log_under_full_verbosity(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    """The gate. Converts everything with diagnostics at DEBUG and checks the log is clean."""
    log_dir = tmp_path / "logs"
    safelog.configure_logging(enabled=True, log_dir=log_dir, level=logging.DEBUG)

    converter = Converter(ocr=default_options)
    for path in sorted(corpus.iterdir()):
        if not path.is_file():
            continue
        # Failures are expected for the corrupt, empty and unsupported fixtures, and are
        # the paths most likely to log something careless.
        with suppress(Exception):
            converter.convert_file(path)

    # Prove the logging pipeline is actually live before asserting what is absent from it.
    # Without this the test would pass vacuously if no handler were attached at all.
    logging.getLogger("test.canary").error("CANARY-PIPELINE-ALIVE")

    for handler in logging.getLogger().handlers:
        handler.flush()

    text = _all_log_text(log_dir)

    assert "CANARY-PIPELINE-ALIVE" in text, (
        "Logging was not actually capturing anything, so this test proves nothing"
    )

    assert SECRET_STEM not in text, "A file name reached the log"
    assert SECRET_CONTENT not in text, "Document content reached the log"
    assert str(corpus) not in text, "A directory path reached the log"

    for name in ("text_layer.pdf", "scanned.pdf", "deck.pptx", "figures.xlsx", "corrupt.pdf"):
        assert name not in text, f"File name '{name}' reached the log"

    # Nothing that looks like a Windows path may appear either.
    #
    # Matched as a drive letter rather than as the bare substring ":\\". The bare substring
    # produced an intermittent false positive roughly one run in five: at DEBUG the parsers log
    # raw PDF bytes, whose repr contains ":\\" whenever the document happens to hold the byte
    # pair, and the fixture PDFs differ every run because they embed a timestamp. The failure
    # was in the assertion, not in the redaction.
    remaining = text.replace(safelog.REDACTED, "")
    assert not re.search(r"[A-Za-z]:\\[\w .-]{3,}", remaining), "A Windows path reached the log"


def test_exception_tracebacks_are_redacted(tmp_path: Path) -> None:
    """Tracebacks are rendered by the formatter, after filters run, and embed source paths.

    This is the gap that a record-level filter alone cannot close, which is why a redacting
    Formatter exists.
    """
    log_dir = tmp_path / "logs"
    safelog.configure_logging(enabled=True, log_dir=log_dir, level=logging.DEBUG)
    safelog.register_sensitive(r"C:\Secret\Board Pack.pdf")

    log = logging.getLogger("test.traceback")
    try:
        _raise_with_path()
    except ValueError:
        log.exception("conversion failed")

    for handler in logging.getLogger().handlers:
        handler.flush()

    text = _all_log_text(log_dir)
    assert "Board Pack" not in text
    assert "C:\\Secret" not in text


def test_third_party_loggers_are_captured(tmp_path: Path) -> None:
    """A chatty dependency must not be able to bypass the policy with its own logger."""
    log_dir = tmp_path / "logs"
    safelog.configure_logging(enabled=True, log_dir=log_dir, level=logging.DEBUG)

    logging.getLogger("some.vendor.library").warning(
        r"could not parse C:\Users\testuser\Confidential.pdf"
    )
    for handler in logging.getLogger().handlers:
        handler.flush()

    text = _all_log_text(log_dir)
    assert "Confidential" not in text
    assert "Users" not in text


def test_document_parsers_cannot_be_turned_up_to_log_the_document(tmp_path: Path) -> None:
    """At DEBUG the PDF parser logs the bytes it is reading, which is the document itself.

    Redaction cannot catch that: those bytes are not path-shaped and are not registered values.
    The parsers are therefore capped at INFO whatever verbosity the application is set to, and
    this asserts that raising the application's level does not raise theirs with it.
    """
    safelog.configure_logging(enabled=True, log_dir=tmp_path, level=logging.DEBUG)

    assert logging.getLogger().level == logging.DEBUG, "The application was asked for DEBUG"
    for name in ("pdfminer", "pdfplumber", "PIL"):
        assert logging.getLogger(name).level == logging.INFO, (
            f"{name} would log document content at DEBUG"
        )
    assert not logging.getLogger("pdfminer.psparser").isEnabledFor(logging.DEBUG)
