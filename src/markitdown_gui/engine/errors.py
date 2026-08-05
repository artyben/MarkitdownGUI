"""Typed, user-presentable conversion failures.

Design note (Requirement A3): error objects carry a `filename` for display in the GUI, but
`__str__` deliberately returns only the generic message. Anything that logs an exception
therefore records the *category* of failure, never the file it happened to. The filename is
reachable only by the GUI, which explicitly asks for it.
"""

from __future__ import annotations


class ConversionError(Exception):
    """Base class for all conversion failures presentable to a user."""

    #: Shown to the user. Subclasses override.
    message = "The file could not be converted."

    def __init__(self, filename: str | None = None, detail: str | None = None):
        # Held for GUI display only. Never included in __str__ (see module docstring).
        self.filename = filename
        self.detail = detail
        super().__init__(self.message)

    def __str__(self) -> str:  # log-safe
        return self.message

    def user_message(self) -> str:
        """Full message for on-screen display. May name the file."""
        if self.detail:
            return f"{self.message} ({self.detail})"
        return self.message


class UnsupportedFormatError(ConversionError):
    message = "This file type is not supported."


class PasswordProtectedError(ConversionError):
    message = "The file is password-protected and cannot be opened."


class CorruptFileError(ConversionError):
    message = "The file is damaged or could not be read."


class EmptyDocumentError(ConversionError):
    message = "No text could be extracted from this file."


class NoTextLayerError(ConversionError):
    message = (
        "This PDF appears to be a scan with no text layer. "
        "Enable OCR to extract its content."
    )


class FileTooLargeError(ConversionError):
    message = "The file is too large to process safely."


class OutputWriteError(ConversionError):
    message = "The converted file could not be written to the output folder."


class CancelledError(ConversionError):
    message = "Conversion was cancelled."


class NetworkAccessBlocked(RuntimeError):
    """Raised by the egress guard when any component attempts a network connection.

    This is a security control, not a user-facing error (Requirement A1). Reaching it means
    a component tried to do something this application forbids.
    """

    def __init__(self, detail: str = ""):
        super().__init__(
            "Network access is disabled in this application. "
            "All processing is performed locally. " + detail
        )
