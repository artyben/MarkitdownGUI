"""Export of document figures as image files alongside the Markdown.

This is the only module in the application that writes image data, so the set of locations where
document content can be written is established by reading one file.

Properties of the export:

* Output filenames are generated here and are never derived from names inside the document. A
  document may contain an image part named ``../../../evil.png``; generating names removes that
  class of defect rather than attempting to sanitise it. The sidecar folder name does derive from
  the document's filename and is sanitised.
* Identical images are written once and referenced many times.
* The sidecar folder is created on first write, so a document without figures leaves no empty
  directory.
* Everything is written beneath the sidecar folder and nowhere else.

Verified by ``tests/test_image_export.py``.
"""

from __future__ import annotations

import base64
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import numpy as np

from .safelog import get_logger

_log = get_logger(__name__)

ImageMode = Literal["placeholder", "inline", "export"]

#: Minimum length of either side, in pixels, for an image to be exported. Below this, images are
#: bullets, rules and spacers rather than content.
MIN_PIXELS_PER_SIDE = 64

#: Minimum pixel standard deviation for an image to be exported. Below this, the image is
#: effectively a single flat colour and carries no information.
MIN_STANDARD_DEVIATION = 3.0

#: Upper bound on images exported from one document, as a guard against pathological input.
MAX_IMAGES_PER_DOCUMENT = 500

#: Number of samples taken along each axis when measuring an image's variation.
_SAMPLE_POINTS = 64

_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]")

#: Magic numbers used to determine a file extension from image content rather than from the
#: type a document declares, which may not match.
_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tiff"),
    (b"MM\x00*", ".tiff"),
)

_MIME_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/webp": ".webp",
}


@dataclass(frozen=True)
class ImageOptions:
    """Settings controlling how images found in a document are handled."""

    #: ``placeholder`` drops payloads after use, ``inline`` keeps base64 in the Markdown, and
    #: ``export`` writes files into a sidecar folder and references them.
    mode: ImageMode = "placeholder"
    #: Whether to export a full-page image for each scanned page. Disabled by default: a
    #: 500-page scan produces approximately 1.5 GB.
    export_pages: bool = False
    #: Whether to detect and export vector diagrams. Experimental; see
    #: :func:`markitdown_gui.engine.coverage.diagram_boxes`.
    export_diagrams: bool = False

    @property
    def export(self) -> bool:
        """Return whether images are written to a sidecar folder."""
        return self.mode == "export"

    @property
    def inline(self) -> bool:
        """Return whether image payloads are retained in the Markdown."""
        return self.mode == "inline"


@dataclass(frozen=True)
class ImageOrigin:
    """Where an image came from, used to generate its filename and caption."""

    #: Short discriminator used in the generated filename: ``fig``, ``page``, ``diagram``
    #: or ``img``.
    kind: str = "fig"
    #: 1-based page number, if the image came from a page.
    page: int | None = None
    #: 1-based index of the image within its page, or within the document.
    index: int = 1
    #: Caption for the Markdown reference. Generated from the other fields if omitted.
    caption: str | None = None
    #: Text found on the figure itself, appended to the generated filename so that a folder of
    #: figures can be browsed and a figure can be named in a request to another tool. Document
    #: content, and therefore sanitised; it never replaces the generated part of the name.
    label: str | None = None


@dataclass(frozen=True)
class ExportedImage:
    """An image written to the sidecar folder."""

    #: Absolute path of the written file.
    path: Path
    #: Relative, URL-encoded reference from the Markdown file's own location.
    reference: str
    #: Caption used as the image's alt text.
    caption: str

    def markdown(self) -> str:
        """Return the Markdown image reference for this image."""
        return f"![{self.caption}]({self.reference})"


@dataclass
class ExportStats:
    """Counts describing what an :class:`ImageExporter` did."""

    #: Number of files written.
    written: int = 0
    #: Number of images that matched an already-written file and were referenced instead.
    deduplicated: int = 0
    #: Number of images not exported, whether filtered, capped or unwritable.
    skipped: int = 0
    #: Total bytes written.
    bytes_written: int = 0
    #: Whether :data:`MAX_IMAGES_PER_DOCUMENT` was reached.
    capped: bool = False
    #: The sidecar folder, if one was created.
    folder: Path | None = None
    #: Names of the files written, for display. Never logged.
    files: list[str] = field(default_factory=list)


def is_worth_exporting(array: np.ndarray) -> bool:
    """Return whether an image carries enough content to be worth exporting.

    Args:
        array: Image to assess.

    Returns:
        False for empty, undersized and near-uniform images; True otherwise.
    """
    if array.size == 0 or array.ndim < 2:
        return False
    height, width = array.shape[0], array.shape[1]
    if height < MIN_PIXELS_PER_SIDE or width < MIN_PIXELS_PER_SIDE:
        return False
    # Sampled rather than measured in full: this runs once per figure.
    sample = array[:: max(1, height // _SAMPLE_POINTS), :: max(1, width // _SAMPLE_POINTS)]
    return float(np.std(sample)) >= MIN_STANDARD_DEVIATION


def sidecar_name(document_stem: str) -> str:
    """Return the sidecar folder name for a document.

    The document's own stem is used so the folder is recognisable, but it originates from a
    filename and may contain path separators or reserved characters, so it is sanitised.

    Args:
        document_stem: Filename stem of the source document.

    Returns:
        A single path component ending in ``_images``.
    """
    cleaned = _UNSAFE_NAME.sub("_", document_stem).strip(". ")
    return f"{cleaned or 'document'}_images"


def _extension_for(mime: str | None, data: bytes) -> str:
    """Determine a file extension from image content, falling back to the declared type.

    Args:
        mime: MIME type declared by the document, if any.
        data: Encoded image bytes.

    Returns:
        A file extension including the leading dot, or ``.bin`` if the type is unrecognised.
    """
    for signature, extension in _SIGNATURES:
        if data.startswith(signature):
            return extension
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if mime:
        return _MIME_EXTENSIONS.get(mime.lower(), ".bin")
    return ".bin"


def _caption(kind: str, page: int | None, index: int) -> str:
    """Build a default caption for an exported image."""
    if kind == "page" and page is not None:
        return f"Page {page}"
    if kind == "diagram":
        return f"Diagram {index}" + (f" (page {page})" if page else "")
    if page is not None:
        return f"Figure {index} (page {page})"
    return f"Image {index}"


class ImageExporter:
    """Writes a document's images into a sidecar folder beside its Markdown file."""

    def __init__(self, output_dir: Path, document_stem: str, options: ImageOptions) -> None:
        """Construct an exporter for one document.

        No directory is created until the first image is written.

        Args:
            output_dir: Folder the user selected for output.
            document_stem: Filename stem of the source document.
            options: Image handling settings.
        """
        self.options = options
        self.stats = ExportStats()
        self._root = Path(output_dir)
        self._folder_name = sidecar_name(document_stem)
        self._folder = self._root / self._folder_name
        self._created = False
        self._by_digest: dict[str, ExportedImage] = {}

    @property
    def folder(self) -> Path:
        """Return the sidecar folder path, whether or not it has been created."""
        return self._folder

    def _ensure_folder(self) -> None:
        """Create the sidecar folder if it does not yet exist."""
        if not self._created:
            self._folder.mkdir(parents=True, exist_ok=True)
            self._created = True
            self.stats.folder = self._folder

    @staticmethod
    def _name(
        kind: str, page: int | None, index: int, extension: str, label: str | None = None
    ) -> str:
        """Build a filename.

        The generated part carries the identity: it is unique within the document and owes
        nothing to the document's content. A label read from the figure may be appended to make
        the name meaningful, but it is slugified first and can only ever be a suffix, so a
        crafted caption cannot change where the file is written.
        """
        if kind == "page" and page is not None:
            stem = f"p{page:03d}-page"
        elif page is not None:
            stem = f"p{page:03d}-{kind}{index:02d}"
        else:
            stem = f"{kind}{index:03d}"
        suffix = slugify(label) if label else ""
        if suffix:
            stem = f"{stem}-{suffix}"
        return f"{stem}{extension}"

    def _reference(self, filename: str) -> str:
        """Build the relative, URL-encoded reference used in the Markdown."""
        return f"{quote(self._folder_name)}/{quote(filename)}"

    def _store(self, data: bytes, filename: str, caption: str) -> ExportedImage | None:
        """Write *data* to the sidecar folder, or reference an identical existing file.

        Args:
            data: Encoded image bytes.
            filename: Generated filename.
            caption: Caption for the Markdown reference.

        Returns:
            The exported image, or None if it was not written because the per-document cap was
            reached or the file could not be written. Either outcome is recorded in
            :attr:`stats`.
        """
        digest = hashlib.sha256(data).hexdigest()
        existing = self._by_digest.get(digest)
        if existing is not None:
            self.stats.deduplicated += 1
            return ExportedImage(path=existing.path, reference=existing.reference, caption=caption)

        if self.stats.written >= MAX_IMAGES_PER_DOCUMENT:
            if not self.stats.capped:
                self.stats.capped = True
                _log.warning("Image export cap reached; further images skipped")
            self.stats.skipped += 1
            return None

        self._ensure_folder()
        target = self._folder / filename
        try:
            target.write_bytes(data)
        except OSError:
            _log.warning("An image could not be written to the output folder")
            self.stats.skipped += 1
            return None

        exported = ExportedImage(path=target, reference=self._reference(filename), caption=caption)
        self._by_digest[digest] = exported
        self.stats.written += 1
        self.stats.bytes_written += len(data)
        self.stats.files.append(filename)
        return exported

    def export_array(
        self, array: np.ndarray, origin: ImageOrigin | None = None
    ) -> ExportedImage | None:
        """Export a rendered region, such as a PDF figure or a whole page.

        Args:
            array: RGB image array to export.
            origin: Where the region came from. Defaults to a figure with no page.

        Returns:
            The exported image, or None if it was not exported. The reason is recorded in
            :attr:`stats`; the common case is that the image was filtered as too small or
            near-uniform.
        """
        origin = origin or ImageOrigin()
        if not is_worth_exporting(array):
            self.stats.skipped += 1
            return None

        from PIL import Image  # noqa: PLC0415  (deferred: heavy optional dependency)

        try:
            buffer = io.BytesIO()
            Image.fromarray(array).save(buffer, format="PNG", optimize=True)
            data = buffer.getvalue()
        except (OSError, ValueError):
            _log.warning("An image region could not be encoded")
            self.stats.skipped += 1
            return None

        filename = self._name(origin.kind, origin.page, origin.index, ".png", origin.label)
        return self._store(data, filename, self._caption_for(origin))

    def export_bytes(
        self,
        data: bytes,
        origin: ImageOrigin | None = None,
        *,
        mime: str | None = None,
        decoded: np.ndarray | None = None,
    ) -> ExportedImage | None:
        """Export an embedded image, preserving its original bytes and format.

        Re-encoding a JPEG as PNG would be both lossy and larger, so the payload is written
        unchanged.

        Args:
            data: Original encoded image bytes.
            origin: Where the image came from. Defaults to an image with no page.
            mime: MIME type declared by the document, used only if the content is unrecognised.
            decoded: Already-decoded array, supplied so the size and uniformity filters can run
                without decoding a second time. Filters are skipped if omitted.

        Returns:
            The exported image, or None if it was not exported. The reason is recorded in
            :attr:`stats`.
        """
        origin = origin or ImageOrigin(kind="img")
        if decoded is not None and not is_worth_exporting(decoded):
            self.stats.skipped += 1
            return None

        filename = self._name(
            origin.kind, origin.page, origin.index, _extension_for(mime, data), origin.label
        )
        return self._store(data, filename, self._caption_for(origin))

    @staticmethod
    def _caption_for(origin: ImageOrigin) -> str:
        """Return the caption for *origin*, generating one if none was supplied."""
        return origin.caption or _caption(origin.kind, origin.page, origin.index)

    def discard_if_empty(self) -> None:
        """Remove the sidecar folder if it was created but nothing was written into it."""
        if self._created and self.stats.written == 0:
            try:
                self._folder.rmdir()
            except OSError:
                return
            self._created = False
            self.stats.folder = None

    def summary(self) -> str:
        """Return a one-line summary of the export for the conversion result.

        Returns:
            A description of what was exported, or an empty string if nothing was written.
        """
        if not self.stats.written:
            return ""
        size = self.stats.bytes_written
        readable = f"{size / 1e6:.1f} MB" if size >= 1e6 else f"{size / 1e3:.0f} KB"
        text = f"{self.stats.written} image(s) exported ({readable})"
        if self.stats.deduplicated:
            text += f", {self.stats.deduplicated} duplicate(s) reused"
        if self.stats.capped:
            text += f", capped at {MAX_IMAGES_PER_DOCUMENT}"
        return text


#: Longest slug appended to a generated filename. Long enough to be recognisable, short enough
#: that the full path stays well inside the platform's limit.
MAX_SLUG_LENGTH = 40

_SLUG_STRIP = re.compile(r"[^a-z0-9]+")


def slugify(text: str) -> str:
    """Reduce document text to a short, safe filename fragment.

    Everything that is not a lowercase letter or digit becomes a hyphen, which removes path
    separators, drive letters, reserved characters and leading dots in one step rather than
    enumerating them. The result can only ever be a single path component.

    Args:
        text: Text read from the document.

    Returns:
        A slug of at most :data:`MAX_SLUG_LENGTH` characters, or an empty string if nothing
        usable remains.
    """
    slug = _SLUG_STRIP.sub("-", text.lower()).strip("-")
    if len(slug) > MAX_SLUG_LENGTH:
        slug = slug[:MAX_SLUG_LENGTH].rstrip("-")
    return slug


def inline_reference(array: np.ndarray, origin: ImageOrigin) -> str | None:
    """Encode a rendered region as a Markdown image reference carrying its own data.

    Used for the inline image mode on PDFs, whose figures are not embedded as data in the
    document and so have nothing to leave in place: they are areas of a page, and reach the
    output only if the converter puts them there.

    Args:
        array: RGB image array of the region.
        origin: Where the region came from, used for the alt text.

    Returns:
        A Markdown image reference with an embedded data URI, or None if the region is not
        worth carrying or cannot be encoded.
    """
    if not is_worth_exporting(array):
        return None

    from PIL import Image  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        buffer = io.BytesIO()
        Image.fromarray(array).save(buffer, format="PNG", optimize=True)
        payload = base64.b64encode(buffer.getvalue()).decode("ascii")
    except (OSError, ValueError):
        _log.warning("An image region could not be encoded")
        return None

    caption = origin.caption or _caption(origin.kind, origin.page, origin.index)
    return f"![{caption}](data:image/png;base64,{payload})"
