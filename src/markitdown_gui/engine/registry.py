"""Construction of the MarkItDown converter set used by this application.

MarkItDown registers all of its converters by default, six of which retrieve or transmit data
over the network. This module never invokes that default path. It constructs an instance with
built-in registration disabled and then registers, explicitly and by name, only the converters
listed in :data:`ALLOWED_CONVERTERS`.

Registration order and priorities match the upstream defaults, so conversion behaviour for the
permitted formats is unchanged from the stock library.

This is one of four independent controls that together prevent network access. The others are:
exclusion of the corresponding modules from the packaged application (see
``packaging/markitdown_gui.spec``), the runtime block in :mod:`.egress_guard`, and the bundling
of OCR models at build time (see ``tools/fetch_models.py``).

Verified by ``tests/test_compliance_a1_network.py``.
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

#: Converters permitted in this application. Each operates only on local file content.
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

#: Upstream converters excluded from this application, with the reason for exclusion. The test
#: suite asserts that no converter outside these two sets exists upstream, so a dependency
#: upgrade that adds one fails the build until it has been assessed.
EXCLUDED_CONVERTERS: dict[str, str] = {
    "YouTubeConverter": "Retrieves content from youtube.com",
    "WikipediaConverter": "Retrieves content from wikipedia.org",
    "BingSerpConverter": "Retrieves content from bing.com",
    "DocumentIntelligenceConverter": "Uploads the document to Microsoft Azure",
    "ContentUnderstandingConverter": "Uploads the document to Microsoft Azure",
    "AudioConverter": (
        "Speech-to-text transmits audio to a web API and requires an external ffmpeg binary"
    ),
}


def build_markitdown() -> MarkItDown:
    """Construct a MarkItDown instance carrying only the permitted converters.

    The egress guard is installed first, so it is active before any converter object exists
    rather than merely before one is used.

    Returns:
        A MarkItDown instance with built-in and plugin registration disabled and the converters
        in :data:`ALLOWED_CONVERTERS` registered explicitly.
    """
    egress_guard.install()

    markitdown = MarkItDown(enable_builtins=False, enable_plugins=False)

    # Generic fallback formats, registered at the lower priority used upstream.
    markitdown.register_converter(PlainTextConverter(), priority=PRIORITY_GENERIC_FILE_FORMAT)
    markitdown.register_converter(
        ZipConverter(markitdown=markitdown), priority=PRIORITY_GENERIC_FILE_FORMAT
    )
    markitdown.register_converter(HtmlConverter(), priority=PRIORITY_GENERIC_FILE_FORMAT)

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
        markitdown.register_converter(converter, priority=PRIORITY_SPECIFIC_FILE_FORMAT)

    return markitdown


def registered_converter_names(markitdown: MarkItDown) -> list[str]:
    """Return the class names of the converters registered on *markitdown*.

    Args:
        markitdown: Instance to inspect.

    Returns:
        Class names in registration order, which may contain duplicates if a converter was
        registered more than once.
    """
    names: list[str] = []
    # MarkItDown exposes no public accessor for its registrations; this inspection exists so the
    # compliance tests can assert the registered set against the allow-list.
    for registration in markitdown._converters:  # noqa: SLF001
        converter = getattr(registration, "converter", registration)
        names.append(type(converter).__name__)
    return names
