"""Rendering of PDF pages and decoding of image data for recognition and export.

PDF rendering uses pypdfium2, which is licensed BSD-3-Clause and Apache-2.0. PyMuPDF is not used:
it is licensed AGPL-3.0, which is incompatible with distributing this application. See
``compliance/LICENCE_INVENTORY.md``.

Pages are rendered one at a time and the underlying buffer is released immediately, so peak
memory does not grow with document length.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from ..errors import CorruptFileError, PasswordProtectedError

if TYPE_CHECKING:
    from PIL.Image import Image as PilImage
    from pypdfium2 import PdfDocument

#: Rendering resolution in dots per inch. PDF user space is 72 dpi. Recognition accuracy for
#: ordinary business documents does not improve measurably above 300 dpi.
OCR_DPI = 300.0

_SCALE = OCR_DPI / 72.0

#: Upper bound on rendered pixels per page. Pages exceeding it are rendered at reduced scale
#: rather than rejected, so an unusually large page degrades in quality rather than failing.
MAX_PIXELS = 40_000_000

#: Bytes inspected at each end of a file when detecting encryption.
_SNIFF_BYTES = 16384


@dataclass(frozen=True)
class PageImage:
    """A rendered PDF page."""

    #: 1-based page number.
    page_number: int
    #: Rendered pixels as an RGB array.
    array: np.ndarray
    #: Rendered width in pixels.
    width_px: int
    #: Rendered height in pixels.
    height_px: int
    #: Scale applied to PDF user space, for converting point coordinates to pixels.
    scale: float


def is_encrypted(path: Path) -> bool:
    """Detect PDF encryption without parsing the document.

    pdfplumber reports encryption as an exception with an empty message, which is
    indistinguishable from a parse failure. Inspecting the file directly allows an encrypted
    document to be reported as password-protected rather than as damaged.

    The encryption dictionary is referenced from the trailer, so the tail is inspected first; the
    head is also inspected because linearised documents place a copy near the start.

    Args:
        path: File to inspect.

    Returns:
        True if an encryption dictionary is present.
    """
    try:
        with path.open("rb") as handle:
            handle.seek(0, io.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - _SNIFF_BYTES))
            if b"/Encrypt" in handle.read():
                return True
            handle.seek(0)
            return b"/Encrypt" in handle.read(_SNIFF_BYTES)
    except OSError:
        return False


def open_pdf(path: Path) -> PdfDocument:
    """Open a PDF for rendering.

    Args:
        path: File to open.

    Returns:
        The opened document. The caller is responsible for closing it.

    Raises:
        PasswordProtectedError: If the document is encrypted.
        CorruptFileError: If the document cannot be parsed.
    """
    import pypdfium2 as pdfium  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        message = str(exc).lower()
        if "password" in message or "encrypt" in message or is_encrypted(path):
            raise PasswordProtectedError(filename=path.name) from exc
        raise CorruptFileError(filename=path.name) from exc


def page_count(path: Path) -> int:
    """Return the number of pages in a PDF.

    Opening the document reads only its cross-reference table, so this is inexpensive relative
    to text extraction and serves as a validity check.

    Args:
        path: File to inspect.

    Returns:
        The page count.

    Raises:
        PasswordProtectedError: If the document is encrypted.
        CorruptFileError: If the document cannot be parsed.
    """
    document = open_pdf(path)
    try:
        return len(document)
    finally:
        document.close()


def render_page(document: PdfDocument, page_index: int, scale: float = _SCALE) -> PageImage:
    """Render one page of an open document to an RGB array.

    Args:
        document: Open document, as returned by :func:`open_pdf`.
        page_index: 0-based index of the page to render.
        scale: Scale applied to PDF user space. Reduced automatically if the result would
            exceed :data:`MAX_PIXELS`.

    Returns:
        The rendered page.
    """
    page = document[page_index]
    try:
        width = page.get_width() * scale
        height = page.get_height() * scale
        if width * height > MAX_PIXELS:
            scale *= (MAX_PIXELS / (width * height)) ** 0.5

        bitmap = page.render(scale=scale)
        try:
            rendered = bitmap.to_numpy()
            if rendered.ndim == 3 and rendered.shape[2] == 4:
                rendered = rendered[:, :, :3]
            # to_numpy returns a view onto memory owned by the renderer, so the array must be
            # copied before the bitmap is closed.
            array = np.ascontiguousarray(rendered)
        finally:
            # Released immediately: without this, buffers accumulate until garbage collection
            # and peak memory grows with the number of pages rendered.
            bitmap.close()

        return PageImage(
            page_number=page_index + 1,
            array=array,
            width_px=array.shape[1],
            height_px=array.shape[0],
            scale=scale,
        )
    finally:
        page.close()


def crop(page_image: PageImage, box_points: tuple[float, float, float, float]) -> np.ndarray:
    """Crop a region of a rendered page.

    Args:
        page_image: Rendered page to crop from.
        box_points: Region as ``(x0, top, x1, bottom)`` in PDF points.

    Returns:
        The cropped region as an RGB array. Empty if the region falls outside the page or has
        zero area.
    """
    x0, top, x1, bottom = box_points
    scale = page_image.scale
    left = max(0, int(x0 * scale))
    upper = max(0, int(top * scale))
    right = min(page_image.width_px, int(x1 * scale))
    lower = min(page_image.height_px, int(bottom * scale))
    if right <= left or lower <= upper:
        return np.empty((0, 0, 3), dtype=np.uint8)
    return np.ascontiguousarray(page_image.array[upper:lower, left:right])


def _to_rgb_array(image: PilImage) -> np.ndarray:
    """Convert a PIL image to an RGB array, reducing it if it exceeds :data:`MAX_PIXELS`.

    Args:
        image: Opened PIL image in any mode.

    Returns:
        The image as an RGB array, scaled down if necessary to respect :data:`MAX_PIXELS`.
    """
    rgb = image.convert("RGB")
    if rgb.width * rgb.height > MAX_PIXELS:
        ratio = (MAX_PIXELS / (rgb.width * rgb.height)) ** 0.5
        rgb = rgb.resize((int(rgb.width * ratio), int(rgb.height * ratio)))
    return np.asarray(rgb)


def load_image_file(path: Path) -> np.ndarray:
    """Load an image file as an RGB array.

    Args:
        path: Image file to load.

    Returns:
        The image as an RGB array.

    Raises:
        CorruptFileError: If the file cannot be decoded as an image.
    """
    from PIL import Image  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        with Image.open(path) as opened:
            return _to_rgb_array(opened)
    except Exception as exc:
        raise CorruptFileError(filename=path.name) from exc


def decode_image_bytes(data: bytes) -> np.ndarray:
    """Decode embedded image data.

    Args:
        data: Encoded image bytes, such as those lifted from a document's embedded media.

    Returns:
        The image as an RGB array. Empty if the data cannot be decoded: a decorative or
        malformed embedded image is not a document-level failure.
    """
    from PIL import Image  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        with Image.open(io.BytesIO(data)) as opened:
            return _to_rgb_array(opened)
    except Exception:  # noqa: BLE001  (contained: one bad image must not fail the document)
        return np.empty((0, 0, 3), dtype=np.uint8)
