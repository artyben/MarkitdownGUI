"""Typed failures raised by the conversion engine.

Every failure the user must act on is raised as a :class:`ConversionError` subclass. The engine
never signals such a failure by returning ``None``; see ``CONTRIBUTING.md`` for the return
contract this implements.

Each error carries two messages:

* ``str(error)`` is the generic class message and contains no file identity, so an error may be
  logged without breaching the logging policy in :mod:`markitdown_gui.engine.safelog`.
* :meth:`ConversionError.user_message` is for display and may name the file.
"""

from __future__ import annotations


class ConversionError(Exception):
    """Base class for conversion failures that are presentable to a user."""

    #: Generic, file-independent description. Subclasses override.
    message: str = "The file could not be converted."

    def __init__(self, filename: str | None = None, detail: str | None = None) -> None:
        """Initialise the error.

        Args:
            filename: Name of the file being converted, for display only. Never included in
                ``str(self)``.
            detail: Additional context appended to the displayed message.
        """
        self.filename = filename
        self.detail = detail
        super().__init__(self.message)

    def __str__(self) -> str:
        """Return the generic message, free of any file identity."""
        return self.message

    def user_message(self) -> str:
        """Return the message for on-screen display, including detail where present."""
        if self.detail:
            return f"{self.message} ({self.detail})"
        return self.message


class UnsupportedFormatError(ConversionError):
    """Raised when the file type is not one the application converts."""

    message = "This file type is not supported."


class PasswordProtectedError(ConversionError):
    """Raised when the file is encrypted and cannot be opened."""

    message = "The file is password-protected and cannot be opened."


class CorruptFileError(ConversionError):
    """Raised when the file cannot be parsed as its declared type."""

    message = "The file is damaged or could not be read."


class EmptyDocumentError(ConversionError):
    """Raised when conversion succeeds but yields no content."""

    message = "No text could be extracted from this file."


class NoTextLayerError(ConversionError):
    """Raised when a PDF has no extractable text and OCR is disabled."""

    message = (
        "This PDF appears to be a scan with no text layer. Enable OCR to extract its content."
    )


class FileTooLargeError(ConversionError):
    """Raised when the file exceeds the size the engine will process."""

    message = "The file is too large to process safely."


class OutputWriteError(ConversionError):
    """Raised when output cannot be written to the selected folder."""

    message = "The converted file could not be written to the output folder."


class CancelledError(ConversionError):
    """Raised when conversion stops because cancellation was requested."""

    message = "Conversion was cancelled."


class NetworkAccessBlockedError(RuntimeError):
    """Raised by the egress guard when a component attempts a network connection.

    This is a security control rather than a user-facing failure, so it does not derive from
    :class:`ConversionError`. Reaching it means a component attempted an action the application
    forbids.
    """

    def __init__(self, detail: str = "") -> None:
        """Initialise the error.

        Args:
            detail: Description of the blocked operation.
        """
        super().__init__(
            "Network access is disabled in this application. "
            "All processing is performed locally. " + detail
        )
