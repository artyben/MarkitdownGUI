"""Analysis of how much usable text each page of a PDF already contains.

The result determines whether recognition runs over a whole page, over its image regions only, or
not at all, so that recognition adds content rather than duplicating it.

The decision is taken per page rather than per document. A report of typeset pages with a small
number of scanned appendix pages is common, and a document-level decision handles it poorly in
either direction.

Page text is retained on the result so the conversion pass does not parse the document a second
time.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from . import pagetext
from .errors import CorruptFileError, PasswordProtectedError
from .safelog import get_logger

if TYPE_CHECKING:
    from pdfplumber.page import Page

_log = get_logger(__name__)

#: A typeset A4 page holds roughly 2,000 to 3,000 characters. These thresholds are deliberately
#: generous: treating a sparse page as MIXED costs a little time, whereas treating a scan as HIGH
#: loses its content entirely.
HIGH_CHAR_THRESHOLD = 200
NONE_CHAR_THRESHOLD = 20

#: Image regions smaller than this on either side, in PDF points, are excluded. Below it, regions
#: are bullets, rules, logos and separators rather than content.
MIN_IMAGE_DIMENSION = 40.0

#: A primitive spanning this proportion of the page is a border or a rule, not part of a diagram.
_FURNITURE_SPAN = 0.9

#: Vector primitives within this distance, in PDF points, are treated as one diagram.
_CLUSTER_GAP = 24.0

#: Minimum number of primitives in a cluster for it to be considered a diagram. Fewer than this
#: is a rule or a box drawn around a paragraph.
_MIN_PRIMITIVES = 4

#: Minimum size, in PDF points, of a cluster on either side for it to be considered a diagram.
_MIN_DIAGRAM_SIDE = 72.0

#: Maximum thickness, in PDF points, at which a full-width primitive is treated as a rule.
_RULE_THICKNESS = 2.0

#: Bounding box as ``(x0, top, x1, bottom)`` in PDF points.
type Box = tuple[float, float, float, float]

#: Where a region came from.
type RegionKind = Literal["fig", "diagram"]

#: Proportion of the smaller region that must be covered for two regions to be treated as the
#: same figure. Set well below 1.0 because the raster and vector bounds of one figure rarely
#: coincide exactly: the vector bound usually also encloses the caption and surrounding rules.
REGION_OVERLAP = 0.7

#: Proportion of a candidate figure's area that may be covered by the page's own words before it
#: is judged to be prose rather than a figure. Measured against real engineering documents:
#: flowcharts and line drawings sit between 0.0 and 0.16, tables between 0.15 and 0.41, and a
#: two-column block of body text reached 0.53.
MAX_DIAGRAM_TEXT_DENSITY = 0.45


class Coverage(Enum):
    """How much usable text a page's own text layer provides."""

    #: Text layer is authoritative. Recognition is confined to image regions.
    HIGH = "high"
    #: Some text, but sparse. Recognition covers the page, with duplicates suppressed.
    MIXED = "mixed"
    #: No usable text. The page is a scan and recognition covers the whole page.
    NONE = "none"


@dataclass
class PageAnalysis:
    """The outcome of analysing one page."""

    #: 1-based page number.
    page_number: int
    #: Number of characters extracted from the page.
    char_count: int
    #: Classification derived from :attr:`char_count`.
    coverage: Coverage
    #: Image bounding boxes as ``(x0, top, x1, bottom)`` in PDF points.
    image_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    #: Text extracted from the page, retained so the conversion pass need not parse the document
    #: again. A few kilobytes per page, against several megabytes per page for holding an open
    #: document across a long conversion.
    text: str = ""
    #: Regions that appear to be vector diagrams. Populated only when requested.
    diagram_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    #: Bounds of tables extracted from the page's own text layer.
    table_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def needs_full_page_ocr(self) -> bool:
        """Return whether recognition should cover the whole page rather than its regions."""
        return self.coverage in (Coverage.NONE, Coverage.MIXED)


@dataclass(frozen=True)
class Region:
    """An area of a page to be recognised, exported, or both."""

    #: Bounding box as ``(x0, top, x1, bottom)`` in PDF points.
    box: tuple[float, float, float, float]
    #: Where the region came from: a raster image, or a cluster of vector primitives.
    kind: RegionKind
    #: 1-based position among regions of the same kind on the page, used for naming.
    index: int


def _area(box: tuple[float, float, float, float]) -> float:
    """Return the area of a box in square points."""
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _overlap_ratio(first: Box, second: Box) -> float:
    """Return how much two boxes overlap, as a proportion of the smaller one.

    Measuring against the smaller box rather than against their union detects the case that
    matters here, where one region wholly contains another. Intersection over union would score
    that case low whenever the sizes differ.

    Args:
        first: One box.
        second: The other.

    Returns:
        A value from 0.0 to 1.0. Zero when either box is degenerate.
    """
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    if width <= 0 or height <= 0:
        return 0.0
    smaller = min(_area(first), _area(second))
    return (width * height) / smaller if smaller > 0 else 0.0


def plan_regions(image_boxes: list[Box], diagram_boxes: list[Box]) -> list[Region]:
    """Return the regions to process for a page, with overlapping duplicates removed.

    A figure drawn partly as a raster image and partly as vector rules is found twice: once as
    an image region and once as a diagram region, the second usually a superset of the first
    because it also encloses the caption. Exporting both writes the same figure twice and
    recognises its labels twice, which reaches the output as duplicated text. Content hashing
    cannot detect this, because the two crops differ.

    Where two regions overlap substantially the larger is kept, since it is the one that
    includes the caption.

    Args:
        image_boxes: Raster image regions.
        diagram_boxes: Vector diagram regions. Empty unless diagram detection is enabled.

    Returns:
        The regions to process, ordered image regions first, each numbered within its kind.
    """
    candidates: list[tuple[Box, RegionKind]] = [(box, "fig") for box in image_boxes]
    candidates += [(box, "diagram") for box in diagram_boxes]

    # Largest first, so that the region kept from an overlapping pair is the one enclosing the
    # other. Ties keep image regions ahead of diagram regions, which are the less reliable signal.
    order = sorted(
        range(len(candidates)),
        key=lambda i: (-_area(candidates[i][0]), candidates[i][1] != "fig", i),
    )

    kept: list[int] = []
    for position in order:
        box = candidates[position][0]
        if any(_overlap_ratio(box, candidates[other][0]) >= REGION_OVERLAP for other in kept):
            continue
        kept.append(position)

    counts: dict[RegionKind, int] = {"fig": 0, "diagram": 0}
    regions: list[Region] = []
    for position in sorted(kept):
        box, kind = candidates[position]
        counts[kind] += 1
        regions.append(Region(box=box, kind=kind, index=counts[kind]))
    return regions


def _classify(char_count: int) -> Coverage:
    """Classify a page by the number of characters extracted from it."""
    if char_count >= HIGH_CHAR_THRESHOLD:
        return Coverage.HIGH
    if char_count <= NONE_CHAR_THRESHOLD:
        return Coverage.NONE
    return Coverage.MIXED


def _image_boxes(page: Page) -> list[tuple[float, float, float, float]]:
    """Return the bounding boxes of image objects on *page*, excluding small decorations."""
    boxes: list[tuple[float, float, float, float]] = []
    for image in page.images or []:
        x0 = float(image.get("x0", 0))
        x1 = float(image.get("x1", 0))
        top = float(image.get("top", 0))
        bottom = float(image.get("bottom", 0))
        if (x1 - x0) >= MIN_IMAGE_DIMENSION and (bottom - top) >= MIN_IMAGE_DIMENSION:
            boxes.append((x0, top, x1, bottom))
    return boxes


def _primitive_boxes(page: Page) -> list[tuple[float, float, float, float]]:
    """Return bounding boxes of vector primitives on *page*, excluding page furniture."""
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
            spans_width = width >= page_width * _FURNITURE_SPAN
            spans_height = height >= page_height * _FURNITURE_SPAN
            if spans_width and height <= _RULE_THICKNESS:
                continue
            if spans_height and width <= _RULE_THICKNESS:
                continue
            if spans_width and spans_height:
                continue
            boxes.append((x0, top, x1, bottom))
    return boxes


def _merge_clusters(
    boxes: list[tuple[float, float, float, float]], gap: float
) -> list[tuple[tuple[float, float, float, float], int]]:
    """Merge boxes that overlap or lie within *gap* of one another.

    Repeats until stable, so a chain of adjacent shapes collapses into one region rather than
    several.

    Args:
        boxes: Bounding boxes to merge.
        gap: Maximum separation, in PDF points, at which boxes are merged.

    Returns:
        Tuples of ``(bounding_box, primitive_count)``, one per cluster.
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


def diagram_boxes(page: Page) -> list[tuple[float, float, float, float]]:
    """Return regions of *page* that appear to be vector diagrams.

    Image objects account only for raster content. A diagram exported from presentation software
    is drawn with vector primitives and has no image object, so its regions are inferred by
    clustering the page's rectangles, lines and curves.

    This is a heuristic. Table rules, header underlines and decorative borders can produce false
    positives on some layouts, so the feature is presented as experimental and is disabled by
    default.

    Args:
        page: Page to examine.

    Returns:
        Bounding boxes as ``(x0, top, x1, bottom)`` in PDF points. Empty if no region qualifies.
    """
    try:
        boxes = _primitive_boxes(page)
    except (AttributeError, TypeError, ValueError):
        return []
    if len(boxes) < _MIN_PRIMITIVES:
        return []

    regions: list[tuple[float, float, float, float]] = []
    for box, count in _merge_clusters(boxes, _CLUSTER_GAP):
        if count < _MIN_PRIMITIVES:
            continue
        if (box[2] - box[0]) < _MIN_DIAGRAM_SIDE or (box[3] - box[1]) < _MIN_DIAGRAM_SIDE:
            continue
        regions.append(box)
    return regions


def text_density(page: Page, box: Box) -> float:
    """Return the proportion of a region's area covered by the page's own words.

    Args:
        page: Page the region belongs to.
        box: Region as ``(x0, top, x1, bottom)`` in PDF points.

    Returns:
        A value from 0.0 to 1.0. Zero if the region is degenerate or the words cannot be read.
    """
    x0, top, x1, bottom = box
    area = _area(box)
    if area <= 0:
        return 0.0
    try:
        words = page.extract_words()
    except (AttributeError, TypeError, ValueError):
        return 0.0

    covered = 0.0
    for word in words:
        left = max(x0, float(word["x0"]))
        right = min(x1, float(word["x1"]))
        upper = max(top, float(word["top"]))
        lower = min(bottom, float(word["bottom"]))
        if right > left and lower > upper:
            covered += (right - left) * (lower - upper)
    return min(1.0, covered / area)


def _keep_diagram(page: Page, box: Box, table_boxes: list[Box]) -> bool:
    """Return whether a detected diagram region is worth keeping.

    Vector clustering finds shapes, and a page's prose and its tables are surrounded by shapes
    too: column rules, cell borders, the box drawn round a warning. Two filters remove what is
    not a figure.

    Args:
        page: Page the region belongs to.
        box: Candidate region.
        table_boxes: Bounds of tables already extracted from the page's text layer.

    Returns:
        True if the region should be treated as a figure.
    """
    if any(_overlap_ratio(box, table) >= REGION_OVERLAP for table in table_boxes):
        # Already extracted as a table, where the text is exact rather than recognised.
        return False
    return text_density(page, box) < MAX_DIAGRAM_TEXT_DENSITY


def analyse_pdf(
    path: Path, *, detect_diagrams: bool = False, extract_tables: bool = True
) -> list[PageAnalysis]:
    """Analyse every page of a PDF.

    A page that cannot be analysed is reported as :attr:`Coverage.NONE`, which routes it to
    full-page recognition. That is the safe default: the outcome to avoid is silently producing
    an empty document.

    Args:
        path: PDF to analyse.
        detect_diagrams: Whether to search for vector diagram regions.
        extract_tables: Whether page text preserves tables as Markdown tables. Disabled where
            only the amount of text matters, such as when sampling pages to estimate a run.

    Returns:
        One analysis per page, in page order.

    Raises:
        PasswordProtectedError: If the document is encrypted.
        CorruptFileError: If the document cannot be opened.
    """
    import pdfplumber  # noqa: PLC0415  (deferred: heavy optional dependency)

    from .ocr.raster import is_encrypted  # noqa: PLC0415  (avoids an import cycle)

    try:
        pdf_context = pdfplumber.open(str(path))
    except Exception as exc:
        # pdfplumber reports encryption as an exception with an empty message, so the message
        # alone cannot distinguish an encrypted document from a damaged one.
        message = str(exc).lower()
        if "password" in message or "encrypt" in message or is_encrypted(path):
            raise PasswordProtectedError(filename=path.name) from exc
        raise CorruptFileError(filename=path.name) from exc

    analyses: list[PageAnalysis] = []
    with pdf_context as pdf:
        for index, page in enumerate(pdf.pages):
            try:
                if extract_tables:
                    content = pagetext.extract(page)
                else:
                    content = pagetext.PageContent(text=(page.extract_text() or ""))
                char_count = len(content.text.strip())
                diagrams = (
                    [
                        box
                        for box in diagram_boxes(page)
                        if _keep_diagram(page, box, content.table_boxes)
                    ]
                    if detect_diagrams
                    else []
                )
                analyses.append(
                    PageAnalysis(
                        page_number=index + 1,
                        char_count=char_count,
                        coverage=_classify(char_count),
                        image_boxes=_image_boxes(page),
                        text=content.text.strip(),
                        diagram_boxes=diagrams,
                        table_boxes=content.table_boxes,
                    )
                )
            except Exception:  # noqa: BLE001  (contained: one page must not fail the document)
                _log.warning("Page analysis failed; defaulting to full-page recognition")
                analyses.append(
                    PageAnalysis(page_number=index + 1, char_count=0, coverage=Coverage.NONE)
                )
            finally:
                page.close()

    return analyses


def summarise(analyses: list[PageAnalysis]) -> dict[str, int]:
    """Summarise a document's analyses by coverage class.

    Args:
        analyses: Per-page analyses.

    Returns:
        Counts keyed by ``pages``, ``high``, ``mixed``, ``none`` and ``image_regions``.
    """
    return {
        "pages": len(analyses),
        "high": sum(1 for analysis in analyses if analysis.coverage is Coverage.HIGH),
        "mixed": sum(1 for analysis in analyses if analysis.coverage is Coverage.MIXED),
        "none": sum(1 for analysis in analyses if analysis.coverage is Coverage.NONE),
        "image_regions": sum(len(analysis.image_boxes) for analysis in analyses),
    }


def document_has_no_text_layer(analyses: list[PageAnalysis]) -> bool:
    """Return whether a document is effectively a pure scan.

    Used to distinguish a document that needs recognition from one that is genuinely empty, so
    the user is told why the output would otherwise be empty.

    Args:
        analyses: Per-page analyses.

    Returns:
        True if every page has no usable text. False for an empty list.
    """
    if not analyses:
        return False
    return all(analysis.coverage is Coverage.NONE for analysis in analyses)
