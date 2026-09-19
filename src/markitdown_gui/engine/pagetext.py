"""Extraction of one PDF page as Markdown, with its tables preserved as tables.

Plain text extraction flattens a table: the cells arrive in reading order with nothing to say
which column a value belonged to, so ``90%`` and ``97%`` become adjacent words in a sentence.
For a document destined for an AI system that is the most damaging thing a converter can do,
because the reader cannot tell the loss has occurred.

This module locates the tables on a page, converts each to a Markdown table, and returns them
interleaved with the surrounding prose in reading order. It is used for every PDF page whatever
the recognition settings, so that a document's tables do not change shape when an unrelated
option is toggled.

Only ruled tables are detected. The extraction library also offers detection by column
alignment, which finds tables in documents that draw none of their rules, but it was measured
against real technical manuals and rejected: it shreds ordinary prose into columns, splitting
words across cells ("of a rope | has a t | endency to"). Flattened text loses a table's
structure, which is bad; text that has been given a false structure is worse, because a reader
cannot see that anything went wrong. A document whose tables are unruled is therefore converted
to prose, and its tables are recovered instead from the rendered page by recognition, where the
result carries a confidence and is marked as recognised.

A detected region that does not convert to a usable table is emitted as ordinary text rather
than discarded: a false detection must cost nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .ocr.tables import rows_to_markdown
from .safelog import get_logger

if TYPE_CHECKING:
    from pdfplumber.page import Page
    from pdfplumber.table import Table

_log = get_logger(__name__)


@dataclass(frozen=True)
class PageContent:
    """A page's text, and where its tables were found."""

    #: The page as Markdown, with any tables rendered as Markdown tables in reading order.
    text: str = ""
    #: Bounds of the tables converted, as ``(x0, top, x1, bottom)`` in PDF points. Used to keep
    #: figure detection from offering a table that has already been extracted as a table.
    table_boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    #: Regions offered as tables by detection, including those rejected. A page where many were
    #: offered and none held up is a page whose rules are drawn but whose text layer does not
    #: place its words in them; :mod:`markitdown_gui.engine.advisor` reads this to say so.
    tables_detected: int = 0


#: Most tables a page may contribute. A page reporting more than this has almost certainly had
#: its rules or its column gaps misread, and the cost of converting each one is not repaid.
MAX_TABLES_PER_PAGE = 12

#: Vertical slack, in PDF points, applied when taking the text above and below a table. Without
#: it a line whose glyphs straddle the table's bound by a fraction of a point is lost.
_BAND_SLACK = 0.5


def _crop_text(page: Page, top: float, bottom: float) -> str:
    """Return the text of a horizontal band of a page.

    Args:
        page: Page to read.
        top: Upper bound in PDF points.
        bottom: Lower bound in PDF points.

    Returns:
        The band's text, stripped. Empty if the band is empty or degenerate.
    """
    upper = max(0.0, min(top, float(page.height)))
    lower = max(0.0, min(bottom, float(page.height)))
    if lower - upper <= _BAND_SLACK:
        return ""
    try:
        band = page.crop((0, upper, page.width, lower))
        return (band.extract_text() or "").strip()
    except (ValueError, TypeError):
        # A crop can be rejected when a table's bounds fall marginally outside the page.
        return ""


def _table_markdown(table: Table) -> str | None:
    """Convert one detected table to Markdown.

    Args:
        table: Table detected on the page.

    Returns:
        A Markdown table, or None if the detection does not hold up as one.
    """
    try:
        raw = table.extract()
    except (ValueError, TypeError, IndexError):
        return None
    rows = [[(cell or "").replace("\n", " ").strip() for cell in row] for row in raw or []]
    return rows_to_markdown(rows)


def _find_tables(page: Page) -> list[Table]:
    """Return the page's tables in reading order.

    Args:
        page: Page to search.

    Returns:
        Tables sorted top to bottom. Empty if detection fails or finds an implausible number.
    """
    try:
        tables = page.find_tables()
    except Exception:  # noqa: BLE001  (contained: a page must not fail over table detection)
        _log.debug("Table detection failed on a page; using plain text")
        return []
    if len(tables) > MAX_TABLES_PER_PAGE:
        _log.debug("Implausible table count on a page; using plain text")
        return []
    return sorted(tables, key=lambda table: table.bbox[1])


def extract(page: Page) -> PageContent:
    """Return a page as Markdown, with its tables preserved.

    Args:
        page: Page to extract.

    Returns:
        The page's content. Falls back to plain text extraction, and no table bounds, if no
        table is detected or none converts; the number of regions offered as tables is reported
        either way.
    """
    tables = _find_tables(page)
    if not tables:
        return PageContent(text=(page.extract_text() or "").strip())
    detected = len(tables)

    parts: list[str] = []
    converted: list[tuple[float, float, float, float]] = []
    cursor = 0.0
    for table in tables:
        _x0, top, _x1, bottom = table.bbox
        if bottom <= cursor:
            # Nested or overlapping detections; the enclosing one has already been emitted.
            continue

        markdown = _table_markdown(table)
        above = _crop_text(page, cursor, top)
        if above:
            parts.append(above)

        if markdown is None:
            # Not a table after all. Its text still belongs to the document.
            body = _crop_text(page, top, bottom)
            if body:
                parts.append(body)
        else:
            parts.append(markdown)
            converted.append(table.bbox)
        cursor = bottom

    below = _crop_text(page, cursor, float(page.height))
    if below:
        parts.append(below)

    if not converted:
        # Every detection was rejected. Plain extraction of the whole page is more faithful
        # than a page reassembled from bands.
        return PageContent(text=(page.extract_text() or "").strip(), tables_detected=detected)

    return PageContent(
        text="\n\n".join(parts).strip(), table_boxes=converted, tables_detected=detected
    )
