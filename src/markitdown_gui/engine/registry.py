"""Converter registry — Requirement A1, control 1.

MarkItDown normally auto-registers all of its converters, six of which reach out to the network.
This module **never calls that path**. It constructs ``MarkItDown(enable_builtins=False,
enable_plugins=False)`` and then registers, explicitly and by name, only the converters on the
offline allow-list below.

Consequence: even if a network-capable converter's code were present in the package, it could
never be selected to handle a file.

The registration order and priorities mirror upstream exactly, so conversion behaviour for the
permitted formats is identical to the stock library.

Also see:
  * control 2 — the excluded modules are omitted from the PyInstaller build (packaging/)
  * control 3 — :mod:`.egress_guard` blocks connections at runtime
  * control 4 — OCR models are bundled at build time, never fetched
"""

from __future__ import annotations

from markitdown import MarkItDown
from markitdown._markitdown import (
    PRIORITY_GENERIC_FILE_FORMAT,
    PRIORITY_SPECIFIC_FILE_FORMAT,
)
from markitdown.converters import (
    CsvConverter,
    DocxConverter,
    EpubConverter,
    HtmlConverter,
    ImageConverter,
    IpynbConverter,
    OutlookMsgConverter,
    PdfConverter,
    PlainTextConverter,
    PptxConverter,
    RssConverter,
    XlsConverter,
    XlsxConverter,
    ZipConverter,
)

from . import egress_guard

#: Converters permitted in this application. Every one operates purely on local file content.
ALLOWED_CONVERTERS: tuple[str, ...] = (
    "PlainTextConverter",
    "ZipConverter",
    "HtmlConverter",
    "RssConverter",
    "DocxConverter",
    "XlsxConverter",
    "XlsConverter",
    "PptxConverter",
    "ImageConverter",
    "IpynbConverter",
    "PdfConverter",
    "OutlookMsgConverter",
    "EpubConverter",
    "CsvConverter",
)

#: Upstream converters deliberately excluded, with the reason. Asserted by the test suite so
#: that a future dependency upgrade adding a network converter fails the build loudly.
EXCLUDED_CONVERTERS: dict[str, str] = {
    "YouTubeConverter": "Retrieves content from youtube.com",
    "WikipediaConverter": "Retrieves content from wikipedia.org",
    "BingSerpConverter": "Retrieves content from bing.com",
    "DocumentIntelligenceConverter": "Uploads the user's document to Microsoft Azure",
    "ContentUnderstandingConverter": "Uploads the user's document to Microsoft Azure",
    "AudioConverter": (
        "Speech-to-text routes audio to Google's web API and requires an external ffmpeg "
        "binary; audio metadata is handled by ExifTool-free local parsing instead"
    ),
}


def build_markitdown() -> MarkItDown:
    """Construct a MarkItDown instance carrying only offline-safe converters.

    The egress guard is installed first, so that it is active before any converter object
    exists — not merely before one is used.
    """
    egress_guard.install()

    md = MarkItDown(enable_builtins=False, enable_plugins=False)

    # Generic (fallback) formats — lower priority, matching upstream.
    md.register_converter(PlainTextConverter(), priority=PRIORITY_GENERIC_FILE_FORMAT)
    md.register_converter(ZipConverter(markitdown=md), priority=PRIORITY_GENERIC_FILE_FORMAT)
    md.register_converter(HtmlConverter(), priority=PRIORITY_GENERIC_FILE_FORMAT)

    # Specific formats — default priority, matching upstream.
    for converter in (
        RssConverter(),
        DocxConverter(),
        XlsxConverter(),
        XlsConverter(),
        PptxConverter(),
        ImageConverter(),
        IpynbConverter(),
        PdfConverter(),
        OutlookMsgConverter(),
        EpubConverter(),
        CsvConverter(),
    ):
        md.register_converter(converter, priority=PRIORITY_SPECIFIC_FILE_FORMAT)

    return md


def registered_converter_names(md: MarkItDown) -> list[str]:
    """Names of the converters actually registered on *md*. Used by the compliance tests."""
    names = []
    for registration in md._converters:  # noqa: SLF001 - inspection for verification
        converter = getattr(registration, "converter", registration)
        names.append(type(converter).__name__)
    return names
