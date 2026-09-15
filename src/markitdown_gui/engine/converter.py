"""Conversion orchestration — the engine's public entry point.

Takes a path, returns Markdown. Knows nothing about the GUI: progress is reported through a
callback and cancellation through an :class:`threading.Event`, so the same code serves the GUI,
the test suite and the headless checker.

**A note on PDF text extraction.** With OCR disabled, MarkItDown's own output is used verbatim,
so behaviour is identical to the stock library. With OCR enabled, PDF text is instead extracted
per page with ``pdfplumber`` so that OCR blocks can be interleaved at the correct point in the
document. Both routes are plain text-layer extraction (``pdfminer`` underlies both, and
pdfplumber is the more layout-aware of the two); the change exists solely to obtain page
boundaries, which whole-document extraction does not provide.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from . import coverage as coverage_mod
from .coverage import Coverage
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
from .images import ImageExporter, ImageOptions
from .ocr import merge as merge_mod
from .ocr import raster
from .registry import build_markitdown
from .safelog import get_logger, register_sensitive

_log = get_logger(__name__)

#: Progress callback: (stage, current, total). ``total`` is 0 when indeterminate.
ProgressCallback = Callable[[str, int, int], None]

#: Formats explicitly reported as unsupported, with the reason (specification §2.3, §2.4).
UNSUPPORTED_EXTENSIONS: dict[str, str] = {
    ".wav": "Audio files are not supported.",
    ".mp3": "Audio files are not supported.",
    ".m4a": "Audio files are not supported.",
    ".flac": "Audio files are not supported.",
    ".ogg": "Audio files are not supported.",
    ".vsdx": "Visio drawings are not supported.",
    ".vsd": "Visio drawings are not supported.",
}

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp"}

#: Refuse absurdly large inputs rather than exhaust memory (specification §11).
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024


@dataclass(frozen=True)
class OcrOptions:
    enabled: bool = True
    mode: Literal["auto", "force"] = "auto"
    mark: bool = True
    tables: bool = True


@dataclass
class ConversionResult:
    #: Defaults to empty so the result can be built up incrementally during a paged conversion
    #: and assigned once the document is assembled.
    markdown: str = ""
    pages_total: int = 0
    pages_ocred: int = 0
    figures_ocred: int = 0
    tables_recognised: int = 0
    used_ocr: bool = False
    images_exported: int = 0
    #: Sidecar folder written to, if any. Always inside the user's chosen output folder.
    images_folder: Path | None = None
    notes: list[str] = field(default_factory=list)


class _Cancellation:
    """Wraps an optional cancel event so call sites stay uncluttered."""

    def __init__(self, event: threading.Event | None):
        self._event = event

    def check(self) -> None:
        if self._event is not None and self._event.is_set():
            raise CancelledError()


class Converter:
    """Converts documents to Markdown. Reusable across many files."""

    def __init__(self, ocr: OcrOptions | None = None, images: ImageOptions | None = None):
        self.ocr = ocr or OcrOptions()
        self.images = images or ImageOptions()
        self._md = build_markitdown()
        self._ocr_engine = None
        self._table_recogniser = None

    # -- shared predicates --------------------------------------------------------------

    @property
    def _needs_image_regions(self) -> bool:
        """Whether figure regions must be located at all.

        Both OCR and image export consume the same regions, so either feature switches on the
        analysis that finds them.
        """
        return self.ocr.enabled or self.images.export

    # -- lazily constructed OCR components (model load costs ~0.4s; skip it when unused) --

    def _engine(self):
        if self._ocr_engine is None:
            from .ocr.engine import shared_engine

            self._ocr_engine = shared_engine()
        return self._ocr_engine

    def _tables(self):
        if not self.ocr.tables:
            return None
        if self._table_recogniser is None:
            from .ocr.tables import shared_recogniser

            self._table_recogniser = shared_recogniser()
        return self._table_recogniser

    # -- public API --------------------------------------------------------------------

    def convert_file(
        self,
        path: str | Path,
        *,
        progress: ProgressCallback | None = None,
        cancel: threading.Event | None = None,
        output_dir: str | Path | None = None,
    ) -> ConversionResult:
        """Convert *path* to Markdown.

        *output_dir* is required only when image export is enabled: exported images are written
        into a sidecar folder there, beside where the Markdown will be written. Nothing is
        written anywhere else.
        """
        path = Path(path)
        self._exporter = None
        if self.images.export:
            if output_dir is None:
                raise OutputWriteError(
                    filename=path.name,
                    detail="an output folder is required when exporting images",
                )
            self._exporter = ImageExporter(Path(output_dir), path.stem, self.images)
        cancellation = _Cancellation(cancel)
        report = progress or (lambda stage, current, total: None)

        # Register the name so that if anything about this file reaches a log, it is scrubbed
        # (Requirement A3).
        register_sensitive(path)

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

        report("Reading", 0, 0)
        cancellation.check()

        if suffix == ".pdf":
            return self._convert_pdf(path, report, cancellation)
        if suffix in IMAGE_EXTENSIONS:
            return self._convert_image(path, report, cancellation)
        return self._convert_container(path, report, cancellation)

    # -- PDF ---------------------------------------------------------------------------

    def _convert_pdf(self, path: Path, report, cancellation) -> ConversionResult:
        # The fast path applies only when neither OCR nor image export needs figure regions.
        # Image export deliberately reinstates the analysis pass that the text-only path skips
        # (see _convert_pdf_text_only); the estimate accounts for it.
        if not self._needs_image_regions:
            return self._convert_pdf_text_only(path, report, cancellation)

        analyses = coverage_mod.analyse_pdf(
            path, detect_diagrams=self.images.export and self.images.export_diagrams
        )
        cancellation.check()
        return self._convert_pdf_pages(path, analyses, report, cancellation)

    def _convert_pdf_text_only(self, path: Path, report, cancellation) -> ConversionResult:
        """OCR disabled: extract once and stop.

        Coverage analysis is a full parse of the document, and with OCR off its only use is to
        decide whether an empty result should be reported as "no text layer". Running it up
        front therefore parsed every PDF twice — measured at roughly 30% of total runtime on a
        300-page document. It is now deferred until we actually have an empty result to explain.
        """
        # Validate the file up front. This opens the cross-reference table only — cheap
        # compared with a full text pass — and raises PasswordProtectedError or
        # CorruptFileError as appropriate. Without it a damaged PDF falls through to the
        # plain-text converter and "succeeds", emitting garbage instead of reporting a problem.
        pages = raster.page_count(path)

        report("Converting", 0, 0)
        markdown = self._markitdown_text(path)
        cancellation.check()

        if not markdown.strip():
            # Only now is a second full parse worth paying for, and only to explain why the
            # result is empty.
            analyses = coverage_mod.analyse_pdf(path)
            if coverage_mod.document_has_no_text_layer(analyses):
                raise NoTextLayerError(filename=path.name)
            raise EmptyDocumentError(filename=path.name)

        return ConversionResult(markdown=markdown, pages_total=pages)

    def _convert_pdf_pages(self, path, analyses, report, cancellation) -> ConversionResult:
        """Page-oriented conversion, used whenever OCR or image export is active."""
        engine = self._engine() if self.ocr.enabled else None
        tables = self._tables() if self.ocr.enabled else None
        force = self.ocr.enabled and self.ocr.mode == "force"
        exporter = self._exporter

        result = ConversionResult(pages_total=len(analyses), used_ocr=self.ocr.enabled)
        parts: list[tuple[int, str, str]] = []

        # Page text comes from the analysis pass, which already extracted it. Re-opening the
        # document here would both parse it a second time and hold a pdfplumber document open
        # for the whole conversion, which accumulates several MB per page — roughly 3 GB on a
        # 500-page scan.
        doc = raster.open_pdf(path)
        try:
            for analysis in analyses:
                cancellation.check()
                report("Converting", analysis.page_number, len(analyses))
                index = analysis.page_number - 1
                extracted = analysis.text

                blocks: list[str] = []
                needs_full_page_ocr = self.ocr.enabled and (
                    force or analysis.coverage in (Coverage.NONE, Coverage.MIXED)
                )
                regions = list(analysis.image_boxes)
                if exporter is not None and self.images.export_diagrams:
                    regions += analysis.diagram_boxes
                # The page is rendered once and reused by every consumer on it.
                needs_render = (
                    needs_full_page_ocr
                    or bool(regions)
                    or (
                        exporter is not None
                        and self.images.export_pages
                        and analysis.coverage is Coverage.NONE
                    )
                )
                image = raster.render_page(doc, index) if needs_render else None

                if needs_full_page_ocr and image is not None:
                    lines = engine.recognise(image.array)
                    if extracted:
                        lines = merge_mod.suppress_duplicates(lines, extracted)
                    text = merge_mod.ocr_text_of(lines)
                    if text:
                        blocks.append(
                            merge_mod.format_block(
                                text, mark=self.ocr.mark, page=analysis.page_number
                            )
                        )
                        result.pages_ocred += 1

                # A scanned page is itself the figure, so export the whole page rather than
                # hunting for regions within it. When the page is exported, its regions are
                # skipped: the page image already contains them, and the two renders differ by
                # a pixel or two so deduplication would not catch the overlap.
                if (
                    exporter is not None
                    and self.images.export_pages
                    and analysis.coverage is Coverage.NONE
                    and image is not None
                ):
                    exported = exporter.export_array(
                        image.array, kind="page", page=analysis.page_number
                    )
                    if exported:
                        blocks.insert(0, exported.markdown())
                        regions = []

                if image is not None and regions:
                    diagram_start = len(analysis.image_boxes)
                    for position, box in enumerate(regions):
                        cancellation.check()
                        region = raster.crop(image, box)
                        if region.size == 0:
                            continue
                        is_diagram = position >= diagram_start
                        figure_index = position - diagram_start + 1 if is_diagram else position + 1
                        piece: list[str] = []

                        if exporter is not None:
                            exported = exporter.export_array(
                                region,
                                kind="diagram" if is_diagram else "fig",
                                page=analysis.page_number,
                                index=figure_index,
                            )
                            if exported:
                                piece.append(exported.markdown())

                        # OCR of regions only applies where the page text is authoritative;
                        # on a full-page-OCR page the region text has already been captured.
                        if engine is not None and not needs_full_page_ocr:
                            lines = engine.recognise(region)
                            if lines:
                                block = self._region_block(
                                    region,
                                    lines,
                                    tables,
                                    analysis.page_number,
                                    figure_index,
                                    result,
                                )
                                if block:
                                    piece.append(block)
                                    result.figures_ocred += 1

                        if piece:
                            blocks.append("\n\n".join(piece))

                parts.append((analysis.page_number, extracted, "\n\n".join(blocks)))
        finally:
            doc.close()

        markdown = merge_mod.assemble_pdf(parts)
        if not markdown.strip():
            raise EmptyDocumentError(filename=path.name)

        if result.pages_ocred:
            result.notes.append(f"OCR applied to {result.pages_ocred} page(s)")
        if result.figures_ocred:
            result.notes.append(f"OCR applied to {result.figures_ocred} embedded image(s)")
        self._finish_export(result)
        result.markdown = markdown
        return result

    def _finish_export(self, result: ConversionResult) -> None:
        """Record export outcome and remove the sidecar folder if nothing was written."""
        exporter = getattr(self, "_exporter", None)
        if exporter is None:
            return
        exporter.discard_if_empty()
        result.images_exported = exporter.stats.written
        result.images_folder = exporter.stats.folder
        summary = exporter.summary()
        if summary:
            result.notes.append(summary)

    def _region_block(self, region, lines, tables, page, figure, result) -> str:
        """Render one OCR'd region, as a table where the model recognises one."""
        if tables is not None:
            table_markdown = tables.to_markdown(region, lines)
            if table_markdown:
                result.tables_recognised += 1
                return merge_mod.format_block(
                    table_markdown, mark=self.ocr.mark, page=page, figure=figure, is_table=True
                )
        text = merge_mod.ocr_text_of(lines)
        if not text:
            return ""
        return merge_mod.format_block(text, mark=self.ocr.mark, page=page, figure=figure)

    # -- standalone images ---------------------------------------------------------------

    def _convert_image(self, path: Path, report, cancellation) -> ConversionResult:
        if not self.ocr.enabled and not self.images.export:
            raise EmptyDocumentError(
                filename=path.name,
                detail="enable OCR to extract text from images",
            )
        report("Converting", 0, 0)
        cancellation.check()

        image = raster.load_image_file(path)
        result = ConversionResult(pages_total=1, used_ocr=self.ocr.enabled)
        sections: list[str] = []

        if self._exporter is not None:
            # Copy the original file's bytes rather than re-encoding the decoded array: the
            # source is already an image, and re-encoding would be lossy and larger.
            try:
                exported = self._exporter.export_bytes(
                    path.read_bytes(), decoded=image, kind="img", index=1, caption=path.stem
                )
            except OSError:
                exported = None
            if exported:
                sections.append(exported.markdown())

        if self.ocr.enabled:
            lines = self._engine().recognise(image)
            if lines:
                result.figures_ocred = 1
                block = self._region_block(image, lines, self._tables(), None, None, result)
                if block:
                    sections.append(block)

        if not sections:
            raise EmptyDocumentError(filename=path.name, detail="no text found in the image")

        self._finish_export(result)
        result.markdown = f"# {path.stem}\n\n" + "\n\n".join(sections)
        return result

    # -- DOCX / PPTX / XLSX / EPub / HTML / ZIP / text ------------------------------------

    def _convert_container(self, path: Path, report, cancellation) -> ConversionResult:
        report("Converting", 0, 0)
        # Data URIs are the only way to reach embedded image bytes, so request them whenever
        # anything downstream needs them: OCR, export, or keeping them inline.
        wants_payloads = self.ocr.enabled or self.images.export or self.images.inline
        markdown = self._markitdown_text(path, keep_data_uris=wants_payloads)
        cancellation.check()

        result = ConversionResult(markdown=markdown)
        exporter = self._exporter

        if wants_payloads:
            images = merge_mod.embedded_images(markdown)
            if images:
                engine = self._engine() if self.ocr.enabled else None
                tables = self._tables() if self.ocr.enabled else None
                after: dict[int, str] = {}
                replacements: dict[tuple[int, int], str] = {}

                for figure_index, embedded in enumerate(images, start=1):
                    cancellation.check()
                    report("Converting", figure_index, len(images))

                    # Decoded once and shared: OCR needs pixels, and export needs the
                    # dimensions for its size and uniformity filters.
                    array = raster.decode_image_bytes(embedded.data)

                    if exporter is not None:
                        exported = exporter.export_bytes(
                            embedded.data,
                            mime=embedded.mime,
                            decoded=array if array.size else None,
                            kind="img",
                            index=figure_index,
                            caption=embedded.alt or None,
                        )
                        if exported:
                            # Point the existing reference at the exported file rather than
                            # adding a second one beside it.
                            replacements[(embedded.start, embedded.end)] = exported.markdown()

                    if engine is not None and array.size:
                        lines = engine.recognise(array)
                        if lines:
                            block = self._region_block(
                                array, lines, tables, None, figure_index, result
                            )
                            if block:
                                after[embedded.end] = block
                                result.figures_ocred += 1

                if after:
                    result.used_ocr = True
                    result.notes.append(f"OCR applied to {result.figures_ocred} embedded image(s)")
                # Order matters: replacing spans shifts later offsets, so insert the OCR blocks
                # first (right-to-left) and swap the references afterwards (also right-to-left).
                markdown = merge_mod.inject_after_images(markdown, after)
                if replacements:
                    markdown = merge_mod.replace_ranges(markdown, replacements)

            if not self.images.inline:
                # Any payload still inline has served its purpose — it was needed only so the
                # image could be read. Drop it (see merge.strip_data_uris).
                markdown = merge_mod.strip_data_uris(markdown)

        if not markdown.strip():
            raise EmptyDocumentError(filename=path.name)
        self._finish_export(result)
        result.markdown = markdown
        return result

    # -- MarkItDown invocation ------------------------------------------------------------

    def _markitdown_text(self, path: Path, keep_data_uris: bool = False) -> str:
        """Run MarkItDown.

        ``keep_data_uris`` makes embedded images available as base64 data URIs. By default
        MarkItDown emits only the image's *internal filename* (e.g. ``![chart](Picture2.jpg)``),
        which is unresolvable and, importantly, must never be fetched. Requesting data URIs is
        what allows embedded images to be OCR'd at all; the payloads are stripped again
        afterwards unless the caller wants them kept.
        """
        try:
            return (
                self._md.convert_local(str(path), keep_data_uris=keep_data_uris).text_content or ""
            )
        except ConversionError:
            raise
        except Exception as exc:
            raise _translate(exc, path) from exc


def _translate(exc: Exception, path: Path) -> ConversionError:
    """Map a library exception onto a typed, user-presentable error."""
    name = type(exc).__name__
    message = str(exc).lower()

    if "unsupportedformat" in name.lower() or "could not convert" in message:
        return UnsupportedFormatError(filename=path.name)
    if "password" in message or "encrypt" in message:
        return PasswordProtectedError(filename=path.name)
    if path.suffix.lower() == ".pdf" and raster.is_encrypted(path):
        # pdfminer reports encryption with an empty message, so sniff the file itself rather
        # than tell the user their password-protected document is "damaged".
        return PasswordProtectedError(filename=path.name)
    if "missingdependency" in name.lower():
        return UnsupportedFormatError(
            filename=path.name, detail="required component not included in this build"
        )
    if isinstance(exc, MemoryError):
        return FileTooLargeError(filename=path.name)
    _log.warning("Conversion failed with %s", name)
    return CorruptFileError(filename=path.name)


# -- output ---------------------------------------------------------------------------------


def write_output(
    markdown: str,
    source: Path,
    output_dir: Path,
    *,
    collision: Literal["overwrite", "rename", "skip"] = "rename",
) -> Path | None:
    """Write *markdown* as ``<sourcename>.md`` in *output_dir*.

    Returns the path written, or ``None`` when skipped by policy.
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
