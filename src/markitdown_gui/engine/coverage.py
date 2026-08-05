"""Per-page text-layer coverage analysis.

This is what makes OCR *additive* rather than duplicative. For each PDF page we ask: does a
usable text layer already exist? The answer decides whether OCR runs on the whole page, on the
image regions only, or on the whole page with duplicate suppression.

Deciding per page rather than per document matters in practice: a report with 40 typeset pages
and 3 scanned appendix pages is extremely common, and a document-level decision handles it badly
either way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from .safelog import get_logger

_log = get_logger(__name__)


class Coverage(Enum):
    """How much usable text a page's own text layer provides."""

    HIGH = "high"      # Text layer is authoritative; OCR image regions only.
    MIXED = "mixed"    # Some text, but sparse; OCR the page and suppress duplicates.
    NONE = "none"      # A scan. Full-page OCR.


#: A typeset A4 page holds roughly 2,000-3,000 characters. These thresholds are deliberately
#: generous: misclassifying a sparse page as MIXED costs a little time, whereas misclassifying
#: a scan as HIGH loses its content entirely.
HIGH_CHAR_THRESHOLD = 200
NONE_CHAR_THRESHOLD = 20


@dataclass
class PageAnalysis:
    page_number: int  # 1-based
    char_count: int
    coverage: Coverage
    #: Image bounding boxes in PDF points (x0, top, x1, bottom).
    image_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    #: The page's extracted text, retained so the conversion pass does not have to parse the
    #: document a second time. A few kilobytes per page — far cheaper than keeping a pdfplumber
    #: document open across a long conversion, which accumulates several MB per page.
    text: str = ""
    #: Regions that look like vector diagrams (experimental — see :func:`diagram_boxes`).
    diagram_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def needs_full_page_ocr(self) -> bool:
        return self.coverage in (Coverage.NONE, Coverage.MIXED)


def _classify(char_count: int) -> Coverage:
    if char_count >= HIGH_CHAR_THRESHOLD:
        return Coverage.HIGH
    if char_count <= NONE_CHAR_THRESHOLD:
        return Coverage.NONE
    return Coverage.MIXED


#: Ignore image regions smaller than this (points). Filters out bullets, rules, logos and
#: separator graphics, which produce noise rather than content.
MIN_IMAGE_DIMENSION = 40.0


# --- vector diagram detection (experimental) ---------------------------------------------------
#
# page.images finds only *raster* image objects. A flowchart drawn with vector shapes — the
# common case when a diagram is exported from PowerPoint or Visio — contains no image object at
# all, so nothing would be found. Those are exactly the diagrams worth extracting.
#
# The approach: take the page's rectangles, lines and curves, discard the ones that are page
# furniture, and merge what remains into clusters. A cluster of several primitives in a compact
# area is very likely a diagram.
#
# This is a heuristic and is exposed as an experimental, off-by-default option. False positives
# (table rules, header underlines, decorative borders) are expected on some layouts.

#: A primitive spanning nearly the full page is a border or a rule, not part of a diagram.
_FURNITURE_SPAN = 0.9

#: Primitives closer than this (points) are treated as belonging to the same diagram.
_CLUSTER_GAP = 24.0

#: A diagram is made of several strokes; one or two is a rule or a box around a paragraph.
_MIN_PRIMITIVES = 4

#: Reject clusters smaller than this on either side (points).
_MIN_DIAGRAM_SIDE = 72.0


def _primitive_boxes(page) -> list[tuple[float, float, float, float]]:
    boxes: list[tuple[float, float, float, float]] = []
    page_width = float(page.width or 1)
    page_height = float(page.height or 1)

    for collection in (page.rects or [], page.lines or [], page.curves or []):
        for item in collection:
            try:
                x0 = float(item.get("x0", 0))
                x1 = float(item.get("x1", 0))
                top = float(item.get("top", 0))
                bottom = float(item.get("bottom", 0))
            except (TypeError, ValueError):
                continue
            width = x1 - x0
            height = bottom - top
            if width <= 0 and height <= 0:
                continue
            # Page furniture: full-width rules, full-page borders.
            if width >= page_width * _FURNITURE_SPAN and height <= 2:
                continue
            if height >= page_height * _FURNITURE_SPAN and width <= 2:
                continue
            if width >= page_width * _FURNITURE_SPAN and height >= page_height * _FURNITURE_SPAN:
                continue
            boxes.append((x0, top, x1, bottom))
    return boxes


def _merge_clusters(
    boxes: list[tuple[float, float, float, float]], gap: float
) -> list[tuple[tuple[float, float, float, float], int]]:
    """Merge boxes that overlap or lie within *gap* of each other.

    Returns ``(bounding_box, primitive_count)`` per cluster. Repeats until stable, so a chain of
    nearby shapes collapses into one region rather than several.
    """
    clusters = [(box, 1) for box in boxes]
    changed = True
    while changed and len(clusters) > 1:
        changed = False
        merged: list[tuple[tuple[float, float, float, float], int]] = []
        for box, count in clusters:
            for index, (other, other_count) in enumerate(merged):
                if (
                    box[0] <= other[2] + gap
                    and other[0] <= box[2] + gap
                    and box[1] <= other[3] + gap
                    and other[1] <= box[3] + gap
                ):
                    merged[index] = (
                        (
                            min(box[0], other[0]),
                            min(box[1], other[1]),
                            max(box[2], other[2]),
                            max(box[3], other[3]),
                        ),
                        count + other_count,
                    )
                    changed = True
                    break
            else:
                merged.append((box, count))
        clusters = merged
    return clusters


def diagram_boxes(page) -> list[tuple[float, float, float, float]]:
    """Regions on *page* that look like vector diagrams. Experimental."""
    try:
        boxes = _primitive_boxes(page)
    except Exception:
        return []
    if len(boxes) < _MIN_PRIMITIVES:
        return []

    regions = []
    for box, count in _merge_clusters(boxes, _CLUSTER_GAP):
        width = box[2] - box[0]
        height = box[3] - box[1]
        if count < _MIN_PRIMITIVES:
            continue
        if width < _MIN_DIAGRAM_SIDE or height < _MIN_DIAGRAM_SIDE:
            continue
        regions.append(box)
    return regions


def analyse_pdf(path, *, detect_diagrams: bool = False) -> list[PageAnalysis]:
    """Analyse every page of a PDF.

    Never raises for content reasons: a page that cannot be analysed is reported as
    ``Coverage.NONE``, which routes it to full-page OCR — the safe default, since the failure
    mode we must avoid is silently producing an empty document.
    """
    import pdfplumber

    from .errors import CorruptFileError, PasswordProtectedError

    analyses: list[PageAnalysis] = []
    try:
        pdf_context = pdfplumber.open(str(path))
    except Exception as exc:
        # A file that cannot be opened at all is a document-level failure, not a page one.
        # pdfplumber reports encryption as an empty-message PdfminerException, so the message
        # alone cannot distinguish "encrypted" from "corrupt" - sniff the file itself.
        from .ocr.raster import is_encrypted

        message = str(exc).lower()
        if "password" in message or "encrypt" in message or is_encrypted(path):
            raise PasswordProtectedError(filename=Path(path).name) from exc
        raise CorruptFileError(filename=Path(path).name) from exc

    with pdf_context as pdf:
        for index, page in enumerate(pdf.pages):
            try:
                text = page.extract_text() or ""
                char_count = len(text.strip())
                boxes = []
                for image in page.images or []:
                    x0 = float(image.get("x0", 0))
                    x1 = float(image.get("x1", 0))
                    top = float(image.get("top", 0))
                    bottom = float(image.get("bottom", 0))
                    if (x1 - x0) >= MIN_IMAGE_DIMENSION and (bottom - top) >= MIN_IMAGE_DIMENSION:
                        boxes.append((x0, top, x1, bottom))
                diagrams = diagram_boxes(page) if detect_diagrams else []
                analyses.append(
                    PageAnalysis(
                        page_number=index + 1,
                        char_count=char_count,
                        coverage=_classify(char_count),
                        image_boxes=boxes,
                        text=text.strip(),
                        diagram_boxes=diagrams,
                    )
                )
            except Exception:
                _log.warning("Page analysis failed; defaulting to full-page OCR")
                analyses.append(
                    PageAnalysis(page_number=index + 1, char_count=0, coverage=Coverage.NONE)
                )
            finally:
                page.close()

    return analyses


def summarise(analyses: list[PageAnalysis]) -> dict[str, int]:
    """Counts by coverage class. Used for progress estimation and the conversion summary."""
    return {
        "pages": len(analyses),
        "high": sum(1 for a in analyses if a.coverage is Coverage.HIGH),
        "mixed": sum(1 for a in analyses if a.coverage is Coverage.MIXED),
        "none": sum(1 for a in analyses if a.coverage is Coverage.NONE),
        "image_regions": sum(len(a.image_boxes) for a in analyses),
    }


def document_has_no_text_layer(analyses: list[PageAnalysis]) -> bool:
    """True if the document is effectively a pure scan.

    Used to raise :class:`~.errors.NoTextLayerError` when OCR is disabled, so the user is told
    why the output would be empty instead of receiving an empty file.
    """
    if not analyses:
        return False
    return all(a.coverage is Coverage.NONE for a in analyses)
