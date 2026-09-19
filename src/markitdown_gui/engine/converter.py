"""Conversion of documents to Markdown.

This module is the engine's entry point. It accepts a path and returns Markdown. It holds no
reference to the interface: progress is reported through a callback and cancellation through a
:class:`threading.Event`, so the same code serves the interface, the test suite and the headless
checker.

Every other format is converted by the library and returned unchanged. PDFs take a page-oriented
route of their own, because a PDF must be read page by page for three reasons: recognised
content has to be interleaved at the point it belongs, figures have to be located, and tables
have to be extracted as tables rather than flattened into the surrounding prose.

That route is the same whatever the settings. Recognition and image export add to a page's text;
they do not replace it. A document's tables therefore do not change shape when an unrelated
option is toggled, which was not true while the two routes used different extraction libraries.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import numpy as np

from . import completeness, headings
from . import coverage as coverage_mod
from . import images as images_mod
from .coverage import Coverage, PageAnalysis
from .errors import (
    CancelledError,
    ConversionError,
    CorruptFileError,
    EmptyDocumentError,
    FileTooLargeError,
    NoTextLayerError,
    OutputWriteError,
    PasswordProtectedError,
    UnsupportedFormatError,
)
from .images import ImageExporter, ImageOptions, ImageOrigin
from .ocr import merge as merge_mod
from .ocr import raster
from .registry import build_markitdown
from .safelog import get_logger, register_sensitive

if TYPE_CHECKING:
    from pypdfium2 import PdfDocument

    from .ocr.engine import OcrEngine, OcrLine
    from .ocr.tables import TableRecogniser

_log = get_logger(__name__)

#: Progress callback receiving ``(stage, current, total)``. ``total`` is 0 when indeterminate.
ProgressCallback = Callable[[str, int, int], None]

#: Collision policy applied when the output file already exists.
CollisionPolicy = Literal["overwrite", "rename", "skip"]

#: Extensions reported as unsupported, with the reason shown to the user.
UNSUPPORTED_EXTENSIONS: dict[str, str] = {
    ".wav": "Audio files are not supported.",
    ".mp3": "Audio files are not supported.",
    ".m4a": "Audio files are not supported.",
    ".flac": "Audio files are not supported.",
    ".ogg": "Audio files are not supported.",
    ".vsdx": "Visio drawings are not supported.",
    ".vsd": "Visio drawings are not supported.",
}

#: Extensions treated as standalone images rather than documents.
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"})

#: Largest input accepted, in bytes. Larger files are refused rather than risking exhaustion.
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class OcrOptions:
    """Settings controlling text recognition."""

    #: Whether recognition runs at all.
    enabled: bool = True
    #: ``auto`` recognises only what has no text layer; ``force`` recognises every page.
    mode: Literal["auto", "force"] = "auto"
    #: Whether recognised content is delimited and labelled in the output.
    mark: bool = True
    #: Whether tabular structure is recovered from images.
    tables: bool = True


@dataclass(frozen=True)
class OutputOptions:
    """Settings controlling the shape of the Markdown produced.

    These exist for documents destined for a retrieval system rather than a reader. Each is off
    or neutral by default, so output is unchanged unless asked for.
    """

    #: Whether each page is marked with a comment giving its number, so that a passage can be
    #: traced back to a page. Invisible wherever the Markdown is rendered.
    page_anchors: bool = False
    #: Whether numbered section lines are promoted to Markdown headings. Inference: it adds
    #: heading markers and no words. See :mod:`markitdown_gui.engine.headings`.
    infer_headings: bool = False
    #: Whether the document opens with a YAML block recording its source and settings, so that
    #: a chunk lifted from it carries its provenance.
    front_matter: bool = False


@dataclass
class ConversionResult:
    """The outcome of converting one document."""

    #: The converted Markdown. Empty until the document has been assembled.
    markdown: str = ""
    #: Number of pages in the source document, where the format has pages.
    pages_total: int = 0
    #: Number of pages whose content was recovered by full-page recognition.
    pages_ocred: int = 0
    #: Number of embedded images or regions whose text was recovered by recognition.
    figures_ocred: int = 0
    #: Number of images recognised as tables.
    tables_recognised: int = 0
    #: Pages that produced no usable text. Where recognition was off these are pages whose
    #: content is an image, and their content is missing from the output without anything else
    #: saying so. See :mod:`markitdown_gui.engine.completeness`.
    pages_without_text: int = 0
    #: Whether recognition contributed any content.
    used_ocr: bool = False
    #: Number of image files written.
    images_exported: int = 0
    #: Sidecar folder written to, always inside the output folder the user selected.
    images_folder: Path | None = None
    #: Human-readable notes describing what happened, for display.
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Recognisers:
    """The recognition components in use for one conversion.

    Constructed only when recognition is enabled, so that code holding a non-None instance may
    rely on :attr:`engine` being present without a further check.
    """

    engine: OcrEngine
    #: Table recogniser, or None when table recognition is disabled or unavailable.
    tables: TableRecogniser | None


@dataclass(frozen=True)
class _RegionOutcome:
    """What one region of a page contributed to the output."""

    #: Exported reference and recognised block, ready to append. Empty if the region yielded
    #: neither.
    markdown: str = ""
    #: Whether a table was recovered from the region. The page's own recognised text is then
    #: suppressed over the region's area, so the table is not also repeated as loose prose.
    is_table: bool = False


@dataclass
class _PageContext:
    """State shared across the pages of one PDF conversion."""

    document: PdfDocument
    recognisers: _Recognisers | None
    exporter: ImageExporter | None
    force: bool
    result: ConversionResult


class _Cancellation:
    """Wrapper around an optional cancellation event."""

    def __init__(self, event: threading.Event | None) -> None:
        """Initialise the wrapper.

        Args:
            event: Event signalling cancellation, or None if cancellation is not supported.
        """
        self._event = event

    def check(self) -> None:
        """Stop the conversion if cancellation has been requested.

        Raises:
            CancelledError: If the event is set.
        """
        if self._event is not None and self._event.is_set():
            raise CancelledError


class Converter:
    """Converts documents to Markdown. Reusable across many files."""

    def __init__(
        self,
        ocr: OcrOptions | None = None,
        images: ImageOptions | None = None,
        output: OutputOptions | None = None,
    ) -> None:
        """Construct a converter.

        Args:
            ocr: Recognition settings. Defaults to recognition enabled in automatic mode.
            images: Image handling settings. Defaults to replacing images with placeholders.
            output: Settings shaping the Markdown produced. Defaults to plain output.
        """
        self.ocr = ocr or OcrOptions()
        self.images = images or ImageOptions()
        self.output = output or OutputOptions()
        self._markitdown = build_markitdown()
        self._recognisers: _Recognisers | None = None
        self._exporter: ImageExporter | None = None

    @property
    def _needs_image_regions(self) -> bool:
        """Return whether figure regions must be located.

        Recognition, image export and inline images all consume the same regions, so any of
        them requires the analysis pass that finds them.
        """
        return self.ocr.enabled or self.images.export or self.images.inline

    def _get_recognisers(self, result: ConversionResult) -> _Recognisers | None:
        """Return the recognition components, constructing them on first use.

        Model loading is deferred so that a conversion which does not need recognition does not
        pay for it.

        Args:
            result: Result to annotate if table recognition is unavailable.

        Returns:
            The components, or None when recognition is disabled.
        """
        if not self.ocr.enabled:
            return None
        if self._recognisers is None:
            from .ocr.engine import shared_engine  # noqa: PLC0415  (deferred: heavy dependency)

            self._recognisers = _Recognisers(
                engine=shared_engine(), tables=self._build_table_recogniser(result)
            )
        return self._recognisers

    def _build_table_recogniser(self, result: ConversionResult) -> TableRecogniser | None:
        """Construct the table recogniser if enabled and available.

        Table recognition is an enhancement, so its absence does not fail the conversion. The
        fact is recorded on *result* rather than passing silently.

        Args:
            result: Result to annotate if the recogniser cannot be constructed.

        Returns:
            The recogniser, or None when disabled or unavailable.
        """
        if not self.ocr.tables:
            return None

        from .ocr.tables import shared_recogniser  # noqa: PLC0415  (deferred: heavy dependency)

        try:
            return shared_recogniser()
        except (FileNotFoundError, OSError, ImportError):
            _log.warning("Table recognition unavailable; continuing without it")
            result.notes.append("Table recognition was unavailable for this conversion")
            return None

    def convert_file(
        self,
        path: str | Path,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
        output_dir: str | Path | None = None,
    ) -> ConversionResult:
        """Convert a document to Markdown.

        Args:
            path: Document to convert.
            progress: Called with ``(stage, current, total)`` as the conversion proceeds.
            cancel: Event that stops the conversion when set.
            output_dir: Folder images are exported to. Required only when image export is
                enabled; nothing is written outside it.

        Returns:
            The conversion outcome.

        Raises:
            OutputWriteError: If image export is enabled and *output_dir* is not supplied.
            CorruptFileError: If the file is absent or cannot be parsed.
            FileTooLargeError: If the file exceeds :data:`MAX_FILE_BYTES`.
            EmptyDocumentError: If the file is empty or yields no content.
            UnsupportedFormatError: If the file type is not supported.
            PasswordProtectedError: If the document is encrypted.
            NoTextLayerError: If a PDF has no text layer and recognition is disabled.
            CancelledError: If cancellation is requested during conversion.
        """
        path = Path(path)
        self._exporter = self._build_exporter(path, output_dir)
        cancellation = _Cancellation(cancel)
        report: ProgressCallback = progress or _ignore_progress

        # Registering the name ensures that if anything about this file reaches a log, it is
        # removed before the record is written.
        register_sensitive(path)

        self._validate(path)
        report("Reading", 0, 0)
        cancellation.check()

        suffix = path.suffix.lower()
        if suffix == ".pdf":
            result = self._convert_pdf(path, report, cancellation)
        elif suffix in IMAGE_EXTENSIONS:
            result = self._convert_image(path, report, cancellation)
        else:
            result = self._convert_container(path, report, cancellation)

        return self._shape_output(result, path)

    def _shape_output(self, result: ConversionResult, path: Path) -> ConversionResult:
        """Apply the output settings to a converted document.

        Args:
            result: The converted document.
            path: Source document, named in the front matter when it is requested.

        Returns:
            The result, with its Markdown shaped as the output settings direct.
        """
        if self.output.infer_headings:
            result.markdown = headings.promote(result.markdown)
        if self.output.front_matter:
            result.markdown = f"{self._front_matter(result, path)}\n{result.markdown}"
        return result

    def _front_matter(self, result: ConversionResult, path: Path) -> str:
        """Build the YAML block recording where a document came from and how it was converted.

        A chunk lifted out of a long document by a retrieval system arrives without context.
        Recording the source and the settings at the head of the file gives that chunk
        something to carry with it, and tells a reader which passages to treat as recognised.

        Args:
            result: The converted document.
            path: Source document.

        Returns:
            The YAML block, delimited.
        """
        recognition = "off"
        if self.ocr.enabled:
            recognition = f"{self.ocr.mode}, tables {'on' if self.ocr.tables else 'off'}"

        lines = [
            "---",
            f'source_document: "{path.name}"',
            f"pages: {result.pages_total}",
            f"recognition: {recognition}",
            f"images: {self.images.mode}",
        ]
        if result.pages_ocred:
            lines.append(f"pages_recognised: {result.pages_ocred}")
        if result.tables_recognised:
            lines.append(f"tables_recognised: {result.tables_recognised}")
        if result.pages_without_text:
            lines.append(f"pages_without_text: {result.pages_without_text}")
        if result.images_exported:
            lines.append(f"figures_exported: {result.images_exported}")
        lines.append("---")
        return "\n".join(lines)

    def _build_exporter(self, path: Path, output_dir: str | Path | None) -> ImageExporter | None:
        """Construct the image exporter for this conversion, if export is enabled.

        Raises:
            OutputWriteError: If export is enabled but no output folder was supplied.
        """
        if not self.images.export:
            return None
        if output_dir is None:
            raise OutputWriteError(
                filename=path.name,
                detail="an output folder is required when exporting images",
            )
        return ImageExporter(Path(output_dir), path.stem, self.images)

    @staticmethod
    def _validate(path: Path) -> None:
        """Reject inputs that cannot be converted before any parsing is attempted.

        Raises:
            CorruptFileError: If the file does not exist.
            FileTooLargeError: If the file exceeds :data:`MAX_FILE_BYTES`.
            EmptyDocumentError: If the file is empty.
            UnsupportedFormatError: If the extension is explicitly unsupported.
        """
        if not path.is_file():
            raise CorruptFileError(filename=path.name, detail="file not found")

        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise FileTooLargeError(filename=path.name)
        if size == 0:
            raise EmptyDocumentError(filename=path.name, detail="the file is empty")

        suffix = path.suffix.lower()
        if suffix in UNSUPPORTED_EXTENSIONS:
            raise UnsupportedFormatError(filename=path.name, detail=UNSUPPORTED_EXTENSIONS[suffix])

    def _convert_pdf(
        self, path: Path, report: ProgressCallback, cancellation: _Cancellation
    ) -> ConversionResult:
        """Convert a PDF.

        Every PDF takes the same route to its text, whether or not recognition and image export
        are active, so that a document's tables do not change shape when an unrelated option is
        toggled. Recognition and export add to that text; they do not replace it.
        """
        # Opening the document reads only its cross-reference table and raises the appropriate
        # typed error. Without this check a damaged PDF falls through to the plain-text
        # converter and produces unusable output instead of reporting a failure.
        raster.page_count(path)

        report("Analysing", 0, 0)
        analyses = coverage_mod.analyse_pdf(
            path, detect_diagrams=self.images.export and self.images.export_diagrams
        )
        cancellation.check()

        if not self._needs_image_regions:
            return self._assemble_text_only(path, analyses)

        return self._convert_pdf_pages(path, analyses, report, cancellation)

    def _assemble_text_only(self, path: Path, analyses: list[PageAnalysis]) -> ConversionResult:
        """Assemble a PDF from its page text alone, without recognition or export.

        Args:
            path: Document being converted, for error reporting.
            analyses: Per-page analyses, whose text already carries any tables.

        Returns:
            The converted document.

        Raises:
            NoTextLayerError: If the document has no text layer.
            EmptyDocumentError: If the document yields no content for another reason.
        """
        parts = [(analysis.page_number, analysis.text, "") for analysis in analyses]
        markdown = merge_mod.assemble_pdf(parts, anchors=self.output.page_anchors)

        if not markdown.strip():
            if coverage_mod.document_has_no_text_layer(analyses):
                raise NoTextLayerError(filename=path.name)
            raise EmptyDocumentError(filename=path.name)

        # This route is the silent-loss case itself. A document that is wholly scan raises
        # above and is impossible to miss; a document of typeset pages with a scanned appendix
        # converts, looks complete, and is missing the appendix. So the count belongs here at
        # least as much as on the recognition route.
        result = ConversionResult(markdown=markdown, pages_total=len(analyses))
        result.pages_without_text = sum(
            1 for analysis in analyses if completeness.is_thin(analysis.text)
        )
        shortfall = completeness.describe(
            result.pages_without_text, result.pages_total, recognition=self.ocr.enabled
        )
        if shortfall:
            result.notes.append(shortfall)
        return result

    def _convert_pdf_pages(
        self,
        path: Path,
        analyses: list[PageAnalysis],
        report: ProgressCallback,
        cancellation: _Cancellation,
    ) -> ConversionResult:
        """Convert a PDF page by page, used whenever recognition or image export is active.

        Raises:
            EmptyDocumentError: If the document yields no content.
        """
        result = ConversionResult(pages_total=len(analyses), used_ocr=self.ocr.enabled)
        parts: list[tuple[int, str, str]] = []

        # Page text comes from the analysis pass, which already extracted it. Re-opening the
        # document here would parse it a second time and hold it open for the whole conversion,
        # which accumulates memory in proportion to page count.
        document = raster.open_pdf(path)
        try:
            context = _PageContext(
                document=document,
                recognisers=self._get_recognisers(result),
                exporter=self._exporter,
                force=self.ocr.enabled and self.ocr.mode == "force",
                result=result,
            )
            for analysis in analyses:
                cancellation.check()
                report("Converting", analysis.page_number, len(analyses))
                blocks = self._convert_pdf_page(analysis, context, cancellation)
                parts.append((analysis.page_number, analysis.text, blocks))
                if completeness.is_thin(analysis.text + " " + blocks):
                    result.pages_without_text += 1
        finally:
            document.close()

        markdown = merge_mod.assemble_pdf(parts, anchors=self.output.page_anchors)
        if not markdown.strip():
            raise EmptyDocumentError(filename=path.name)

        if result.pages_ocred:
            result.notes.append(f"OCR applied to {result.pages_ocred} page(s)")
        if result.figures_ocred:
            result.notes.append(f"OCR applied to {result.figures_ocred} embedded image(s)")
        shortfall = completeness.describe(
            result.pages_without_text, result.pages_total, recognition=self.ocr.enabled
        )
        if shortfall:
            result.notes.append(shortfall)
        self._finish_export(result)
        result.markdown = markdown
        return result

    def _convert_pdf_page(
        self, analysis: PageAnalysis, context: _PageContext, cancellation: _Cancellation
    ) -> str:
        """Produce the recognised and exported content for one page.

        Args:
            analysis: Coverage analysis for the page.
            context: State shared across the document.
            cancellation: Cancellation check.

        Returns:
            The blocks to append after the page's extracted text. Empty if the page contributes
            nothing beyond its text.
        """
        recognisers = context.recognisers
        full_page = recognisers is not None and (context.force or analysis.needs_full_page_ocr)
        export_page = (
            context.exporter is not None
            and self.images.export_pages
            and analysis.coverage is Coverage.NONE
        )

        wanted_diagrams = context.exporter is not None and self.images.export_diagrams
        regions = coverage_mod.plan_regions(
            analysis.image_boxes,
            analysis.diagram_boxes if wanted_diagrams else [],
        )

        if not (full_page or export_page or regions):
            return ""

        page_image = raster.render_page(context.document, analysis.page_number - 1)

        # A scanned page is itself the figure. When the page is exported, its regions are
        # skipped: the page image already contains them, and the two renders differ slightly so
        # deduplication would not detect the overlap.
        page_export = ""
        if export_page and context.exporter is not None:
            exported = context.exporter.export_array(
                page_image.array, ImageOrigin(kind="page", page=analysis.page_number)
            )
            if exported is not None:
                page_export = exported.markdown()
                regions = []

        # Regions are processed before the page block so that any table recovered from a region
        # can be suppressed from the page's own recognised text. Output order is unchanged.
        region_pieces: list[str] = []
        table_boxes: list[coverage_mod.Box] = []
        for region in regions:
            cancellation.check()
            origin = ImageOrigin(kind=region.kind, page=analysis.page_number, index=region.index)
            outcome = self._region_piece(
                page_image, region.box, origin, context, full_page=full_page
            )
            if outcome.markdown:
                region_pieces.append(outcome.markdown)
            if outcome.is_table:
                # Recognised line positions are in pixels of the rendered page; region bounds
                # are in PDF points.
                scale = page_image.scale
                x0, top, x1, bottom = region.box
                table_boxes.append((x0 * scale, top * scale, x1 * scale, bottom * scale))

        blocks: list[str] = []
        if full_page and recognisers is not None:
            block = self._full_page_block(
                page_image.array, analysis, recognisers, context.result, table_boxes
            )
            if block:
                blocks.append(block)
        if page_export:
            blocks.insert(0, page_export)
        blocks += region_pieces

        return "\n\n".join(blocks)

    def _full_page_block(
        self,
        array: np.ndarray,
        analysis: PageAnalysis,
        recognisers: _Recognisers,
        result: ConversionResult,
        table_boxes: list[coverage_mod.Box] | None = None,
    ) -> str:
        """Recognise a whole page and format the result.

        Args:
            array: Rendered page.
            analysis: Coverage analysis for the page.
            recognisers: Recognition components.
            result: Result to annotate.
            table_boxes: Areas of the page, in pixels, already recovered as tables from their
                regions. Lines falling inside them are dropped, so that a table is not also
                repeated as loose prose in the page block.

        Returns:
            The formatted block, or an empty string if nothing new was recognised.
        """
        lines = recognisers.engine.recognise(array)
        if table_boxes:
            lines = merge_mod.suppress_inside(lines, table_boxes)
        if analysis.text:
            lines = merge_mod.suppress_duplicates(lines, analysis.text)
        text = merge_mod.ocr_text_of(lines)
        if not text:
            return ""
        result.pages_ocred += 1
        return merge_mod.format_block(text, mark=self.ocr.mark, page=analysis.page_number)

    def _region_piece(
        self,
        page_image: raster.PageImage,
        box: tuple[float, float, float, float],
        origin: ImageOrigin,
        context: _PageContext,
        *,
        full_page: bool,
    ) -> _RegionOutcome:
        """Export and recognise one region of a page.

        Args:
            page_image: Rendered page the region is cropped from.
            box: Region as ``(x0, top, x1, bottom)`` in PDF points.
            origin: Identity of the region, used for naming and captioning.
            context: State shared across the document.
            full_page: Whether the page is already covered by full-page recognition. The
                region's prose is then already captured and is not recognised again, but a
                table is still recovered: full-page recognition returns a table's contents as
                loose text, which loses the column structure that makes it useful.

        Returns:
            What the region contributed.
        """
        region = raster.crop(page_image, box)
        if region.size == 0:
            return _RegionOutcome()

        # Recognition runs before export so that a caption found on the figure can name the
        # file it is written to.
        lines: list[OcrLine] = []
        if context.recognisers is not None:
            lines = context.recognisers.engine.recognise(region)
            caption = merge_mod.caption_of(lines)
            if caption:
                origin = replace(origin, label=caption)

        piece: list[str] = []

        if context.exporter is not None:
            exported = context.exporter.export_array(region, origin)
            if exported is not None:
                piece.append(exported.markdown())
        elif self.images.inline:
            # A PDF's figures are areas of a page rather than embedded data, so inline mode has
            # nothing to leave in place and must carry the region itself.
            inline = images_mod.inline_reference(region, origin)
            if inline:
                piece.append(inline)

        is_table = False
        if context.recognisers is not None and lines:
            block = self._region_table(region, context.recognisers, origin, context.result)
            is_table = bool(block)
            if not block and not full_page:
                block = self._region_prose(lines, origin)
            if block:
                piece.append(block)
                context.result.figures_ocred += 1

        return _RegionOutcome(markdown="\n\n".join(piece), is_table=is_table)

    def _region_table(
        self,
        region: np.ndarray,
        recognisers: _Recognisers,
        origin: ImageOrigin,
        result: ConversionResult,
    ) -> str:
        """Recover a table from a region, if it holds one.

        Args:
            region: The cropped region.
            recognisers: Recognition components.
            origin: Identity of the region.
            result: Result to annotate.

        Returns:
            The formatted table block, or an empty string when the region is not a table.
        """
        if recognisers.tables is None:
            return ""
        table_markdown = recognisers.tables.to_markdown(region)
        if table_markdown is None:
            return ""
        result.tables_recognised += 1
        return merge_mod.format_block(
            table_markdown,
            mark=self.ocr.mark,
            page=origin.page,
            figure=origin.index if origin.page is not None else None,
            is_table=True,
        )

    def _region_prose(self, lines: list[OcrLine], origin: ImageOrigin) -> str:
        """Format a region's recognised text.

        Args:
            lines: Lines recognised within the region.
            origin: Identity of the region.

        Returns:
            The formatted block, or an empty string if the region yields no text.
        """
        text = merge_mod.ocr_text_of(lines)
        if not text:
            return ""
        return merge_mod.format_block(
            text,
            mark=self.ocr.mark,
            page=origin.page,
            figure=origin.index if origin.page is not None else None,
        )

    def _convert_image(
        self, path: Path, report: ProgressCallback, cancellation: _Cancellation
    ) -> ConversionResult:
        """Convert a standalone image file.

        Raises:
            EmptyDocumentError: If neither recognition nor export is enabled, or if the image
                yields no content.
        """
        if not self.ocr.enabled and not self.images.export:
            raise EmptyDocumentError(
                filename=path.name, detail="enable OCR to extract text from images"
            )
        report("Converting", 0, 0)
        cancellation.check()

        image = raster.load_image_file(path)
        result = ConversionResult(pages_total=1, used_ocr=self.ocr.enabled)
        sections: list[str] = []

        if self._exporter is not None:
            sections.extend(self._export_source_image(path, image))

        recognisers = self._get_recognisers(result)
        if recognisers is not None:
            lines = recognisers.engine.recognise(image)
            if lines:
                result.figures_ocred = 1
                origin = ImageOrigin()
                block = self._region_table(image, recognisers, origin, result)
                if not block:
                    block = self._region_prose(lines, origin)
                if block:
                    sections.append(block)

        if not sections:
            raise EmptyDocumentError(filename=path.name, detail="no text found in the image")

        self._finish_export(result)
        result.markdown = f"# {path.stem}\n\n" + "\n\n".join(sections)
        return result

    def _export_source_image(self, path: Path, decoded: np.ndarray) -> list[str]:
        """Export a standalone image file, preserving its original bytes.

        Returns:
            A single-element list holding the Markdown reference, or an empty list if the image
            was not exported.
        """
        if self._exporter is None:
            return []
        try:
            data = path.read_bytes()
        except OSError:
            return []
        exported = self._exporter.export_bytes(
            data, ImageOrigin(kind="img", caption=path.stem), decoded=decoded
        )
        return [exported.markdown()] if exported is not None else []

    def _convert_container(
        self, path: Path, report: ProgressCallback, cancellation: _Cancellation
    ) -> ConversionResult:
        """Convert a container format such as DOCX, PPTX, XLSX, EPub, HTML or ZIP.

        Raises:
            EmptyDocumentError: If the document yields no content.
        """
        report("Converting", 0, 0)
        # Data URIs are the only route to embedded image bytes, so they are requested whenever
        # anything downstream needs them: recognition, export, or retention in the output.
        wants_payloads = self.ocr.enabled or self.images.export or self.images.inline
        markdown = self._markitdown_text(path, keep_data_uris=wants_payloads)
        cancellation.check()

        result = ConversionResult(markdown=markdown)

        if wants_payloads:
            markdown = self._process_embedded_images(markdown, result, report, cancellation)
            if not self.images.inline:
                markdown = merge_mod.strip_data_uris(markdown)

        if not markdown.strip():
            raise EmptyDocumentError(filename=path.name)
        self._finish_export(result)
        result.markdown = markdown
        return result

    def _process_embedded_images(
        self,
        markdown: str,
        result: ConversionResult,
        report: ProgressCallback,
        cancellation: _Cancellation,
    ) -> str:
        """Export and recognise each image embedded in *markdown*.

        Returns:
            The Markdown with recognised blocks inserted and exported references substituted.
            Returns *markdown* unchanged if it embeds no images.
        """
        images = merge_mod.embedded_images(markdown)
        if not images:
            return markdown

        recognisers = self._get_recognisers(result)
        after: dict[int, str] = {}
        replacements: dict[tuple[int, int], str] = {}

        for index, embedded in enumerate(images, start=1):
            cancellation.check()
            report("Converting", index, len(images))

            # Decoded once and shared: recognition needs pixels, and export needs the dimensions
            # for its size and uniformity filters.
            array = raster.decode_image_bytes(embedded.data)
            origin = ImageOrigin(kind="img", index=index, caption=embedded.alt or None)

            if self._exporter is not None:
                exported = self._exporter.export_bytes(
                    embedded.data,
                    origin,
                    mime=embedded.mime,
                    decoded=array if array.size else None,
                )
                if exported is not None:
                    # The existing reference is redirected to the exported file rather than a
                    # second reference being added beside it.
                    replacements[(embedded.start, embedded.end)] = exported.markdown()

            if recognisers is not None and array.size:
                lines = recognisers.engine.recognise(array)
                if lines:
                    block = self._region_table(array, recognisers, origin, result)
                    if not block:
                        block = self._region_prose(lines, origin)
                    if block:
                        after[embedded.end] = block
                        result.figures_ocred += 1

        if after:
            result.used_ocr = True
            result.notes.append(f"OCR applied to {result.figures_ocred} embedded image(s)")

        # Order matters: inserting blocks shifts later offsets, so blocks are inserted first and
        # references substituted afterwards, each from the end of the document backwards.
        markdown = merge_mod.inject_after_images(markdown, after)
        if replacements:
            markdown = merge_mod.replace_ranges(markdown, replacements)
        return markdown

    def _finish_export(self, result: ConversionResult) -> None:
        """Record the export outcome and remove the sidecar folder if nothing was written."""
        if self._exporter is None:
            return
        self._exporter.discard_if_empty()
        result.images_exported = self._exporter.stats.written
        result.images_folder = self._exporter.stats.folder
        summary = self._exporter.summary()
        if summary:
            result.notes.append(summary)

    def _markitdown_text(self, path: Path, keep_data_uris: bool = False) -> str:
        """Convert *path* using the underlying converter library.

        Args:
            path: Document to convert.
            keep_data_uris: Whether to request embedded images as base64 data URIs. Without
                this the library emits only the image's internal name, which is unresolvable
                and must never be fetched.

        Returns:
            The converted Markdown, which may be empty.

        Raises:
            ConversionError: Translated from whatever the library raised.
        """
        try:
            converted = self._markitdown.convert_local(str(path), keep_data_uris=keep_data_uris)
        except ConversionError:
            raise
        except Exception as exc:
            raise _translate(exc, path) from exc
        text: str = converted.text_content or ""
        return text


def _ignore_progress(stage: str, current: int, total: int) -> None:
    """Discard progress reports. Used when no callback is supplied."""


def _translate(exc: Exception, path: Path) -> ConversionError:
    """Map a third-party exception onto a typed, presentable error.

    Args:
        exc: Exception raised by the converter library.
        path: Document being converted.

    Returns:
        The error to raise in its place.
    """
    if isinstance(exc, MemoryError):
        return FileTooLargeError(filename=path.name)

    name = type(exc).__name__.lower()
    message = str(exc).lower()

    if "unsupportedformat" in name or "could not convert" in message:
        return UnsupportedFormatError(filename=path.name)
    if "password" in message or "encrypt" in message:
        return PasswordProtectedError(filename=path.name)
    if path.suffix.lower() == ".pdf" and raster.is_encrypted(path):
        # The PDF library reports encryption with an empty message, so the file is inspected
        # directly rather than reporting an encrypted document as damaged.
        return PasswordProtectedError(filename=path.name)
    if "missingdependency" in name:
        return UnsupportedFormatError(
            filename=path.name, detail="required component not included in this build"
        )
    _log.warning("Conversion failed with %s", type(exc).__name__)
    return CorruptFileError(filename=path.name)


def write_output(
    markdown: str,
    source: Path,
    output_dir: Path,
    *,
    collision: CollisionPolicy = "rename",
) -> Path | None:
    """Write converted Markdown to the output folder.

    Args:
        markdown: Content to write.
        source: Source document, used to derive the output filename.
        output_dir: Folder to write into, created if absent.
        collision: What to do when a file of that name already exists.

    Returns:
        The path written, or None when an existing file was left in place because *collision*
        is ``skip``. None therefore means "deliberately not written", never a failure.

    Raises:
        OutputWriteError: If the folder cannot be created or the file cannot be written.
    """
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputWriteError(filename=source.name) from exc

    target = output_dir / f"{source.stem}.md"
    if target.exists():
        if collision == "skip":
            return None
        if collision == "rename":
            index = 2
            while target.exists():
                target = output_dir / f"{source.stem} ({index}).md"
                index += 1

    try:
        target.write_text(markdown, encoding="utf-8")
    except OSError as exc:
        raise OutputWriteError(filename=source.name) from exc
    return target
