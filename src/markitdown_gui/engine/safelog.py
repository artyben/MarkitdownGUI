"""Logging that cannot record file names, file paths or document content.

Diagnostics are disabled by default; no log file exists unless :func:`configure_logging` is
called with ``enabled=True`` by explicit user action.

When enabled, every record passes through two independent layers:

1. :class:`RedactingFilter` rewrites the message and its arguments before any handler formats
   them.
2. :class:`RedactingFormatter` redacts the fully formatted record. This layer is required because
   exception tracebacks are rendered by the formatter, after filters have run, and embed the path
   of every source file in the stack.

Redaction combines pattern matching against path-shaped text with an explicitly registered set of
values in play, so the name of the file currently being converted is removed even when it does
not resemble a path.

Handlers are attached to the root logger so that third-party libraries are subject to the same
policy and cannot bypass it with their own logger. The document-parsing libraries are additionally
held at INFO, because at DEBUG they log the contents of what they are parsing, which redaction
cannot recognise as sensitive: those bytes are not path-shaped and are not registered values, they
are simply the document.

Verified by ``tests/test_compliance_a3_logging.py``.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import threading
from pathlib import Path

#: Replacement text substituted for any redacted value.
REDACTED = "[redacted]"

#: Maximum size of a single diagnostics file, in bytes, before rotation.
_MAX_LOG_BYTES = 1_000_000

#: Number of rotated diagnostics files retained.
_LOG_BACKUP_COUNT = 2

#: Third-party loggers held at INFO however verbose the application is asked to be.
#:
#: The document parsers log the *contents* of what they are parsing at DEBUG: pdfminer emits
#: every token and object it reads, including raw byte strings lifted out of the PDF. The
#: redaction layers cannot help here, because those bytes are not path-shaped and are not
#: registered values — they are simply the document. Nothing in the application asks for DEBUG
#: today, so this closes a hazard rather than fixing a leak, but the cost of the guard is one
#: line per library and the cost of the leak would be a log file full of document content.
_NOISY_LIBRARIES: tuple[str, ...] = (
    "pdfminer",
    "pdfplumber",
    "PIL",
    "fontTools",
)

#: Level those libraries are capped at.
_LIBRARY_LEVEL = logging.INFO

#: Shortest value accepted by :func:`register_sensitive`. Shorter strings would match ordinary
#: prose and redact text that carries no file identity.
_MIN_SENSITIVE_LENGTH = 3

_DOC_EXTENSIONS = (
    "pdf|docx|doc|pptx|ppt|xlsx|xls|xlsm|csv|tsv|json|xml|rss|html?|htm|txt|md|markdown"
    "|epub|msg|eml|zip|ipynb|png|jpe?g|tiff?|bmp|gif|webp|wav|mp3|m4a|onnx"
)

# Order is significant: more specific forms match before more general ones. In particular
# file:// precedes the drive-letter pattern, which would otherwise match "e:///D:/..." starting
# inside the word "file".
_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"file://[^\s\"'<>|)\]]*", re.IGNORECASE),
    re.compile(r"\\\\[^\s\"'<>|)\]]+"),
    re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|)\]]*"),
    re.compile(r"(?<![\w.])/(?:[\w.\-+ ]+/)+[\w.\-+]+"),
    re.compile(rf"[\w.\-+()\[\]{{}}~!@#$%^&' ]+\.(?:{_DOC_EXTENSIONS})\b", re.IGNORECASE),
)

_lock = threading.Lock()
_sensitive: set[str] = set()


def register_sensitive(*values: str | Path | None) -> None:
    """Register values to be removed from all subsequent log output.

    For each value, its full text, base name and stem are registered. Called by the converter for
    each file it processes so that the name in play is redacted even when it is not path-shaped.

    Args:
        *values: Paths or strings to redact. ``None`` and values shorter than three characters
            are ignored.
    """
    new: set[str] = set()
    for value in values:
        if not value:
            continue
        path = Path(str(value))
        for candidate in (str(path), path.name, path.stem):
            if candidate and len(candidate) >= _MIN_SENSITIVE_LENGTH:
                new.add(candidate)
    if new:
        with _lock:
            _sensitive.update(new)


def clear_sensitive() -> None:
    """Discard all registered sensitive values."""
    with _lock:
        _sensitive.clear()


def redact(text: str) -> str:
    """Remove path-like content and registered sensitive values from *text*.

    Args:
        text: Text to redact.

    Returns:
        The text with every match replaced by :data:`REDACTED`. Text containing no matches is
        returned unchanged.
    """
    if not text:
        return text

    with _lock:
        # Longest first, so a full path is replaced before its own base name.
        secrets = sorted(_sensitive, key=len, reverse=True)

    for secret in secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)

    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)

    return text


def _redact_value(value: object) -> object:
    """Redact a single logging argument, leaving non-textual values unchanged."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Path):
        return REDACTED
    return value


class RedactingFilter(logging.Filter):
    """Redact a record's message and arguments before any handler formats them."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Redact *record* in place.

        Args:
            record: Record about to be handled.

        Returns:
            True always; records are redacted rather than discarded.
        """
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {key: _redact_value(value) for key, value in record.args.items()}
            else:
                record.args = tuple(_redact_value(arg) for arg in record.args)
        return True


class RedactingFormatter(logging.Formatter):
    """Redact the fully formatted record, including any exception traceback."""

    def format(self, record: logging.LogRecord) -> str:
        """Format *record* and redact the result.

        Args:
            record: Record to format.

        Returns:
            The formatted, redacted text.
        """
        return redact(super().format(record))


class _LoggingState:
    """Configuration state, held on an object so no module-level ``global`` is required."""

    configured: bool = False


_logging_state = _LoggingState()


def configure_logging(
    enabled: bool = False,
    log_dir: Path | None = None,
    level: int = logging.WARNING,
) -> None:
    """Configure application logging.

    When disabled, all logging is routed to a null handler and no file is created anywhere.
    When enabled, records are written to a size-capped rotating file beneath *log_dir*, filtered
    and formatted by the redaction layers in this module.

    Args:
        enabled: Whether to write diagnostics to disk. Defaults to False.
        log_dir: Directory for the diagnostics file. Required when *enabled* is True.
        level: Minimum level recorded when enabled.

    Raises:
        ValueError: If *enabled* is True and *log_dir* is not supplied.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    if not enabled:
        root.addHandler(logging.NullHandler())
        root.setLevel(logging.CRITICAL + 1)
        _logging_state.configured = True
        return

    if log_dir is None:
        message = "log_dir is required when logging is enabled"
        raise ValueError(message)
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    handler = logging.handlers.RotatingFileHandler(
        log_dir / "diagnostics.log",
        maxBytes=_MAX_LOG_BYTES,
        backupCount=_LOG_BACKUP_COUNT,
        encoding="utf-8",
        delay=True,
    )
    # The format string carries no %(pathname)s, %(filename)s or equivalent field, so it cannot
    # itself introduce a path into the record.
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())

    root.addHandler(handler)
    root.setLevel(level)
    _silence_document_parsers()
    _logging_state.configured = True


def _silence_document_parsers() -> None:
    """Hold the document-parsing libraries at INFO, whatever level was requested.

    See :data:`_NOISY_LIBRARIES` for why. Applied after the root level is set, so that raising
    the application's verbosity cannot raise theirs with it.
    """
    for name in _NOISY_LIBRARIES:
        logging.getLogger(name).setLevel(_LIBRARY_LEVEL)


def get_logger(name: str) -> logging.Logger:
    """Return a logger, configuring logging as disabled if not yet configured.

    Args:
        name: Logger name, conventionally the calling module's ``__name__``.

    Returns:
        The named logger.
    """
    if not _logging_state.configured:
        configure_logging(enabled=False)
    return logging.getLogger(name)
