"""Conversion engine.

This package is headless and imports nothing from :mod:`markitdown_gui.gui`. The dependency
direction is one-way, so that all behaviour subject to the application's operating requirements
resides in one place.

:func:`bootstrap` must be called once at process start, before any other engine call.
"""

from __future__ import annotations

import os
from pathlib import Path

# RapidOCR and RapidTable emit tqdm progress bars on stdout and stderr. In the packaged
# application those streams may not exist. The variable is set before either library is imported
# anywhere in the process.
os.environ.setdefault("TQDM_DISABLE", "1")

from . import egress_guard, tempspace
from .errors import (
    CancelledError,
    ConversionError,
    CorruptFileError,
    EmptyDocumentError,
    FileTooLargeError,
    NetworkAccessBlockedError,
    NoTextLayerError,
    OutputWriteError,
    PasswordProtectedError,
    UnsupportedFormatError,
)
from .safelog import configure_logging

__all__ = [
    "CancelledError",
    "ConversionError",
    "CorruptFileError",
    "EmptyDocumentError",
    "FileTooLargeError",
    "NetworkAccessBlockedError",
    "NoTextLayerError",
    "OutputWriteError",
    "PasswordProtectedError",
    "UnsupportedFormatError",
    "bootstrap",
]


def bootstrap(diagnostics: bool = False, log_dir: Path | None = None) -> None:
    """Initialise the engine. Idempotent.

    The egress guard is installed before logging is configured and before any converter is
    constructed, so no component can reach the network at any point during start-up.

    Args:
        diagnostics: Whether to write a diagnostics log. Defaults to False.
        log_dir: Directory for the diagnostics log. Required when *diagnostics* is True.
    """
    egress_guard.install()
    configure_logging(enabled=diagnostics, log_dir=log_dir)
    tempspace.sweep_orphans()
