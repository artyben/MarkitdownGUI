"""MarkItDown GUI conversion engine.

Headless and GUI-agnostic by design: this package imports nothing from ``markitdown_gui.gui``.
The security-relevant behaviour (Requirements A1–A3) lives here so that it sits in one auditable
place rather than being spread through the interface code.

Call :func:`bootstrap` once at process start, before anything else.
"""

from __future__ import annotations

import os
from pathlib import Path

# Suppress third-party tqdm progress bars. RapidOCR and RapidTable write them to stdout/stderr,
# which corrupts console output and, in the packaged GUI build, writes to a stream that may not
# exist. Set before those libraries are imported anywhere.
os.environ.setdefault("TQDM_DISABLE", "1")

from . import egress_guard, tempspace  # noqa: E402
from .errors import (
    CancelledError,
    ConversionError,
    CorruptFileError,
    EmptyDocumentError,
    FileTooLargeError,
    NetworkAccessBlocked,
    NoTextLayerError,
    OutputWriteError,
    PasswordProtectedError,
    UnsupportedFormatError,
)
from .safelog import configure_logging

__all__ = [
    "bootstrap",
    "ConversionError",
    "UnsupportedFormatError",
    "PasswordProtectedError",
    "CorruptFileError",
    "EmptyDocumentError",
    "NoTextLayerError",
    "FileTooLargeError",
    "OutputWriteError",
    "CancelledError",
    "NetworkAccessBlocked",
]


def bootstrap(diagnostics: bool = False, log_dir: Path | None = None) -> None:
    """Initialise the engine. Idempotent.

    Order matters: the egress guard is installed **first**, before logging is configured and
    long before any converter is constructed, so there is no window in which a component could
    reach the network.
    """
    egress_guard.install()
    configure_logging(enabled=diagnostics, log_dir=log_dir)
    tempspace.sweep_orphans()
