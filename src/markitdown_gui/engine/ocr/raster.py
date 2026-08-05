"""PDF and image rasterisation for OCR.

Uses **pypdfium2** (BSD-3-Clause / Apache-2.0). PyMuPDF/``fitz`` is the more common choice for
this job and is deliberately **not** used: it is AGPL-3.0, which is incompatible with
distributing this application. See `compliance/LICENCE_INVENTORY.md` §4.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

import numpy as np

from ..errors import CorruptFileError, PasswordProtectedError

#: Rendering scale. PDF user-space is 72 dpi, so 300/72 ≈ 4.17 gives ~300 dpi, the point at
#: which OCR accuracy plateaus for ordinary business documents. Higher costs time and memory
#: for no measurable gain.
OCR_DPI = 300.0
_SCALE = OCR_DPI / 72.0

#: Guard against pathological pages exhausting memory (Requirement: §11 resource exhaustion).
MAX_PIXELS = 40_000_000


@dataclass(frozen=True)
class PageImage:
    page_number: int  # 1-based
    array: np.ndarray
    width_px: int
    height_px: int
    scale: float


#: How much of each end of the file to inspect when looking for the encryption dictionary.
_SNIFF_BYTES = 16384


def is_encrypted(path) -> bool:
    """Detect PDF encryption cheaply, without parsing the document.

    Needed because pdfplumber wraps the underlying failure in a ``PdfminerException`` with an
    **empty message**, so an encrypted file is otherwise indistinguishable from a corrupt one —
    and telling a user their file is "damaged" when it is merely password-protected sends them
    looking for the wrong problem.

    The ``/Encrypt`` entry lives in the trailer, so the tail is checked first; the head is also
    checked because linearised PDFs place a copy near the start.
    """
    import os as _os

    try:
        with open(path, "rb") as handle:
            handle.seek(0, _os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - _SNIFF_BYTES))
            if b"/Encrypt" in handle.read():
                return True
            handle.seek(0)
            return b"/Encrypt" in handle.read(_SNIFF_BYTES)
    except OSError:
        return False


def open_pdf(path):
    """Open a PDF, translating library errors into our typed errors."""
    import pypdfium2 as pdfium

    try:
        return pdfium.PdfDocument(str(path))
    except Exception as exc:
        message = str(exc).lower()
        if "password" in message or "encrypt" in message or is_encrypted(path):
            raise PasswordProtectedError() from exc
        raise CorruptFileError() from exc


def page_count(path) -> int:
    doc = open_pdf(path)
    try:
        return len(doc)
    finally:
        doc.close()


def render_page(doc, page_index: int, scale: float = _SCALE) -> PageImage:
    """Render a single page to an RGB array."""
    page = doc[page_index]
    try:
        width = page.get_width() * scale
        height = page.get_height() * scale
        if width * height > MAX_PIXELS:
            # Scale down rather than fail: a very large page still OCRs usefully at lower dpi.
            scale *= (MAX_PIXELS / (width * height)) ** 0.5

        bitmap = page.render(scale=scale)
        try:
            array = bitmap.to_numpy()
            if array.ndim == 3 and array.shape[2] == 4:  # drop alpha
                array = array[:, :, :3]
            # Copy before the bitmap is closed: to_numpy() returns a view onto PDFium-owned
            # memory, which would otherwise be freed underneath us.
            array = np.ascontiguousarray(array)
        finally:
            # Release the PDFium buffer immediately. Without this the bitmaps accumulate until
            # garbage collection, and peak memory grows with the number of pages rendered
            # rather than staying flat.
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
    """Crop a region given in PDF points (x0, top, x1, bottom) from a rendered page.

    Used in Auto mode to OCR only the *image regions* of a page whose text layer is already
    good — the mechanism that makes OCR purely additive with nothing to deduplicate.
    """
    x0, top, x1, bottom = box_points
    s = page_image.scale
    left = max(0, int(x0 * s))
    upper = max(0, int(top * s))
    right = min(page_image.width_px, int(x1 * s))
    lower = min(page_image.height_px, int(bottom * s))
    if right <= left or lower <= upper:
        return np.empty((0, 0, 3), dtype=np.uint8)
    return np.ascontiguousarray(page_image.array[upper:lower, left:right])


def load_image_file(path) -> np.ndarray:
    """Load a standalone image file as an RGB array."""
    from PIL import Image

    try:
        with Image.open(path) as img:
            img = img.convert("RGB")
            if img.width * img.height > MAX_PIXELS:
                ratio = (MAX_PIXELS / (img.width * img.height)) ** 0.5
                img = img.resize((int(img.width * ratio), int(img.height * ratio)))
            return np.asarray(img)
    except Exception as exc:
        raise CorruptFileError() from exc


def decode_image_bytes(data: bytes) -> np.ndarray:
    """Decode embedded image bytes (e.g. a base64 image lifted out of DOCX/PPTX Markdown)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            img = img.convert("RGB")
            if img.width * img.height > MAX_PIXELS:
                ratio = (MAX_PIXELS / (img.width * img.height)) ** 0.5
                img = img.resize((int(img.width * ratio), int(img.height * ratio)))
            return np.asarray(img)
    except Exception:
        # A decorative or malformed embedded image is not a document-level failure.
        return np.empty((0, 0, 3), dtype=np.uint8)
