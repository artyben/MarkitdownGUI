"""Sanitising logging — Requirement A3.

Policy: **no file name, file path, or document content is ever written to a log**, regardless of
log level, and regardless of whether logging is enabled at all.

Two enforcement layers, because either alone has a gap:

1. :class:`RedactingFilter` rewrites ``record.msg`` and ``record.args`` before a handler sees them.
2. :class:`RedactingFormatter` redacts the *final formatted string*. This is the catch-all — it is
   the only layer that can scrub exception tracebacks, which embed file paths in frame headers and
   in the arguments of the raising call.

Redaction combines pattern matching (anything path-shaped) with an explicitly registered set of
the values currently being processed, so the exact filename in play is removed even when it does
not look like a path.

Logging is **disabled by default**. ``configure_logging()`` must be called with ``enabled=True``
by explicit user action for any log file to exist.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import threading
from pathlib import Path

REDACTED = "[redacted]"

# --- pattern-based redaction -------------------------------------------------------------

_DOC_EXTENSIONS = (
    "pdf|docx|doc|pptx|ppt|xlsx|xls|xlsm|csv|tsv|json|xml|rss|html?|htm|txt|md|markdown"
    "|epub|msg|eml|zip|ipynb|png|jpe?g|tiff?|bmp|gif|webp|wav|mp3|m4a|onnx"
)

# Order is significant: more specific forms must match before more general ones. In
# particular file:// must precede the drive-letter pattern, which would otherwise match
# "e:///D:/..." starting inside the word "file".
_PATTERNS: tuple[re.Pattern[str], ...] = (
    # file:// URIs
    re.compile(r"file://[^\s\"'<>|)\]]*", re.IGNORECASE),
    # UNC paths: \\server\share\...
    re.compile(r"\\\\[^\s\"'<>|)\]]+"),
    # Windows absolute paths: C:\... or C:/...
    re.compile(r"[A-Za-z]:[\\/][^\s\"'<>|)\]]*"),
    # POSIX-style absolute paths with at least two segments
    re.compile(r"(?<![\w.])/(?:[\w.\-+ ]+/)+[\w.\-+]+"),
    # Any bare filename carrying a document-ish extension
    re.compile(rf"[\w.\-+()\[\]{{}}~!@#$%^&' ]+\.(?:{_DOC_EXTENSIONS})\b", re.IGNORECASE),
)

# --- explicitly registered sensitive values ----------------------------------------------

_lock = threading.Lock()
_sensitive: set[str] = set()


def register_sensitive(*values: str | Path | None) -> None:
    """Register values (a path, its basename, its stem) to be scrubbed from all log output.

    Called by the converter for each file it processes, so the exact name in play is removed
    even if it is not path-shaped (e.g. a file literally named ``notes``).
    """
    new: set[str] = set()
    for value in values:
        if not value:
            continue
        p = Path(str(value))
        for candidate in (str(p), p.name, p.stem):
            # Single characters and very short strings would redact ordinary prose.
            if candidate and len(candidate) >= 3:
                new.add(candidate)
    if new:
        with _lock:
            _sensitive.update(new)


def clear_sensitive() -> None:
    with _lock:
        _sensitive.clear()


def redact(text: str) -> str:
    """Remove path-like content and registered sensitive values from *text*."""
    if not text:
        return text

    with _lock:
        # Longest first, so a full path is replaced before its own basename.
        secrets = sorted(_sensitive, key=len, reverse=True)

    for secret in secrets:
        if secret in text:
            text = text.replace(secret, REDACTED)

    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)

    return text


# --- logging integration ------------------------------------------------------------------


class RedactingFilter(logging.Filter):
    """Scrubs the message and its arguments before any handler formats them."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: _redact_value(v) for k, v in record.args.items()}
            else:
                record.args = tuple(_redact_value(a) for a in record.args)
        return True


def _redact_value(value: object) -> object:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, Path):
        return REDACTED
    return value


class RedactingFormatter(logging.Formatter):
    """Redacts the fully formatted record — including exception tracebacks.

    This is the layer that actually guarantees the policy. A traceback is rendered by the
    formatter, after every filter has run, and it contains the absolute path of every source
    file in the stack plus, frequently, the offending document path in a frame's locals.
    """

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


_configured = False


def configure_logging(
    enabled: bool = False,
    log_dir: Path | None = None,
    level: int = logging.WARNING,
) -> None:
    """Configure application logging.

    Diagnostics are **off by default**. When disabled, all logging is routed to a null handler
    and no file is created anywhere. When enabled by explicit user action, records are written to
    a size-capped rotating file beneath ``log_dir`` — sanitised by both layers above.
    """
    global _configured

    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
        handler.close()

    if not enabled:
        root.addHandler(logging.NullHandler())
        root.setLevel(logging.CRITICAL + 1)
        _configured = True
        return

    if log_dir is None:
        raise ValueError("log_dir is required when logging is enabled")
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    handler = logging.handlers.RotatingFileHandler(
        log_dir / "diagnostics.log",
        maxBytes=1_000_000,
        backupCount=2,
        encoding="utf-8",
        delay=True,
    )
    # Note: no %(pathname)s / %(filename)s / %(module)s-with-path fields. Level and logger
    # name only, so the format string itself cannot leak a path.
    handler.setFormatter(
        RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    handler.addFilter(RedactingFilter())

    # Attached to the ROOT logger so that third-party libraries (RapidOCR, pdfminer, urllib3)
    # are captured by the same policy and cannot bypass it with their own logger.
    root.addHandler(handler)
    root.setLevel(level)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    """Obtain a logger. Safe to call before configure_logging()."""
    if not _configured:
        configure_logging(enabled=False)
    return logging.getLogger(name)
