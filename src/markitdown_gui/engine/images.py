"""Image export — writing document figures alongside the Markdown.

This module is the **only** place in the application that writes image data to disk. Keeping it
in one file makes the data-retention question ("where can document content be written?") a
single-file audit rather than a hunt.

Behaviour, and why:

* **Filenames are generated here, never derived from names inside the document.** A crafted DOCX
  can contain an image part called ``../../../evil.png``; deriving output names from
  document-supplied strings would be a path-traversal vulnerability. Generated names remove the
  bug class rather than trying to sanitise it.
* **Identical images are written once.** A logo on fifty slides produces one file and fifty
  references. Without this the feature bloats output badly on exactly the documents people
  convert most.
* **The folder is created lazily**, so a document with no figures leaves no empty directory.
* Everything is written **beneath the sidecar folder and nowhere else** (Requirement A2).
"""

from __future__ import annotations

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


@dataclass(frozen=True)
class ImageOptions:
    """User-facing image handling settings."""

    #: What to do with images found in a document.
    #:   placeholder - drop the payload, leave a short marker (default; smallest output)
    #:   inline      - keep base64 in the Markdown (large files)
    #:   export      - write files into a sidecar folder and reference them
    mode: ImageMode = "placeholder"

    #: Export a full-page image for pages that are scans. Off by default: a 500-page scan would
    #: produce roughly 1.5 GB.
    export_pages: bool = False

    #: Detect and export vector diagrams (experimental — see coverage.diagram_boxes).
    export_diagrams: bool = False

    @property
    def export(self) -> bool:
        return self.mode == "export"

    @property
    def inline(self) -> bool:
        return self.mode == "inline"


# --- filtering ------------------------------------------------------------------------------

#: Below this, an image is furniture rather than content — bullets, rules, spacer GIFs.
MIN_PIXELS_PER_SIDE = 64

#: Near-uniform images (solid blocks, blank rules) carry no information.
MIN_STANDARD_DEVIATION = 3.0

#: Safety valve against pathological documents.
MAX_IMAGES_PER_DOCUMENT = 500


def is_worth_exporting(array: np.ndarray) -> bool:
    """Reject visual noise: too small, or effectively a single flat colour."""
    if array is None or array.size == 0:
        return False
    if array.ndim < 2:
        return False
    height, width = array.shape[0], array.shape[1]
    if height < MIN_PIXELS_PER_SIDE or width < MIN_PIXELS_PER_SIDE:
        return False
    # Sample rather than measure the whole image; this runs per figure.
    sample = array[:: max(1, height // 64), :: max(1, width // 64)]
    return float(np.std(sample)) >= MIN_STANDARD_DEVIATION


# --- results --------------------------------------------------------------------------------


@dataclass(frozen=True)
class ExportedImage:
    path: Path
    #: Relative, URL-encoded reference from the Markdown file's own location.
    reference: str
    caption: str

    def markdown(self) -> str:
        return f"![{self.caption}]({self.reference})"


@dataclass
class ExportStats:
    written: int = 0
    deduplicated: int = 0
    skipped: int = 0
    bytes_written: int = 0
    capped: bool = False
    folder: Path | None = None
    #: Names only, for the GUI summary. Never logged.
    files: list[str] = field(default_factory=list)


_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]")


def sidecar_name(document_stem: str) -> str:
    """Folder name for a document's images.

    The document's own stem is used for recognisability, but it is sanitised: it originates from
    a filename and could contain separators or reserved characters.
    """
    cleaned = _UNSAFE.sub("_", document_stem).strip(". ")
    return f"{cleaned or 'document'}_images"


class ImageExporter:
    """Writes a document's images into a sidecar folder next to its Markdown file."""

    def __init__(self, output_dir: Path, document_stem: str, options: ImageOptions):
        self.options = options
        self._root = Path(output_dir)
        self._folder_name = sidecar_name(document_stem)
        self._folder = self._root / self._folder_name
        self._created = False
        self._by_digest: dict[str, ExportedImage] = {}
        self.stats = ExportStats()

    # -- folder ------------------------------------------------------------------------

    @property
    def folder(self) -> Path:
        return self._folder

    def _ensure_folder(self) -> None:
        if not self._created:
            self._folder.mkdir(parents=True, exist_ok=True)
            self._created = True
            self.stats.folder = self._folder

    # -- naming ------------------------------------------------------------------------

    @staticmethod
    def _name(kind: str, page: int | None, index: int, extension: str) -> str:
        """Generated, deterministic, and never influenced by document content."""
        if kind == "page" and page is not None:
            stem = f"p{page:03d}-page"
        elif page is not None:
            stem = f"p{page:03d}-{kind}{index:02d}"
        else:
            stem = f"{kind}{index:03d}"
        return f"{stem}{extension}"

    def _reference(self, filename: str) -> str:
        # Relative so the pair can be moved together; URL-encoded so spaces in the document
        # name do not break the link.
        return f"{quote(self._folder_name)}/{quote(filename)}"

    # -- writing -----------------------------------------------------------------------

    def _store(self, data: bytes, filename: str, caption: str) -> ExportedImage | None:
        digest = hashlib.sha256(data).hexdigest()
        existing = self._by_digest.get(digest)
        if existing is not None:
            # Same bytes already written — reference the existing file.
            self.stats.deduplicated += 1
            return ExportedImage(
                path=existing.path, reference=existing.reference, caption=caption
            )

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

        exported = ExportedImage(
            path=target, reference=self._reference(filename), caption=caption
        )
        self._by_digest[digest] = exported
        self.stats.written += 1
        self.stats.bytes_written += len(data)
        self.stats.files.append(filename)
        return exported

    def export_array(
        self,
        array: np.ndarray,
        *,
        kind: str = "fig",
        page: int | None = None,
        index: int = 1,
        caption: str | None = None,
    ) -> ExportedImage | None:
        """Export a rendered region (a PDF figure snip, or a whole page)."""
        if not is_worth_exporting(array):
            self.stats.skipped += 1
            return None

        from PIL import Image

        try:
            buffer = io.BytesIO()
            Image.fromarray(array).save(buffer, format="PNG", optimize=True)
            data = buffer.getvalue()
        except Exception:
            _log.warning("An image region could not be encoded")
            self.stats.skipped += 1
            return None

        filename = self._name(kind, page, index, ".png")
        return self._store(data, filename, caption or _caption(kind, page, index))

    def export_bytes(
        self,
        data: bytes,
        *,
        mime: str | None = None,
        decoded: np.ndarray | None = None,
        kind: str = "img",
        page: int | None = None,
        index: int = 1,
        caption: str | None = None,
    ) -> ExportedImage | None:
        """Export an embedded image, preserving its original bytes and format.

        Re-encoding a JPEG as PNG would be both lossy and larger, so the original payload is
        written unchanged. *decoded* is the already-decoded array, if the caller has one, so the
        size and uniformity filters can run without decoding a second time.
        """
        if decoded is not None and not is_worth_exporting(decoded):
            self.stats.skipped += 1
            return None

        extension = _extension_for(mime, data)
        filename = self._name(kind, page, index, extension)
        return self._store(data, filename, caption or _caption(kind, page, index))

    # -- teardown ----------------------------------------------------------------------

    def discard_if_empty(self) -> None:
        """Remove the sidecar folder if nothing was written into it."""
        if self._created and self.stats.written == 0:
            try:
                self._folder.rmdir()
                self._created = False
                self.stats.folder = None
            except OSError:
                pass

    def summary(self) -> str:
        """One line for the conversion result notes."""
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


def _caption(kind: str, page: int | None, index: int) -> str:
    if kind == "page" and page is not None:
        return f"Page {page}"
    if kind == "diagram":
        return f"Diagram {index}" + (f" (page {page})" if page else "")
    if page is not None:
        return f"Figure {index} (page {page})"
    return f"Image {index}"


#: Magic-number sniffing, so the extension reflects the actual bytes rather than a declared type.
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


def _extension_for(mime: str | None, data: bytes) -> str:
    for signature, extension in _SIGNATURES:
        if data.startswith(signature):
            return extension
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if mime:
        return _MIME_EXTENSIONS.get(mime.lower(), ".bin")
    return ".bin"
