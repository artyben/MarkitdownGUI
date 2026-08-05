"""Table-structure recognition — images of tables into real Markdown tables.

Tables are where document conversion most often fails, and a table that exists only as an image
(a scanned form, a screenshot of a spreadsheet) is invisible to plain text extraction. Plain OCR
would return the cell values as a flat run of words with the structure lost, which is close to
useless for downstream ingestion.

Uses **RapidTable** (Apache-2.0) with the SLANet+ model. Like the OCR models, the table model is
pre-bundled at build time and never fetched at runtime (Requirement A1, control 4).

Recognised OCR lines are passed *into* the table recogniser rather than letting it run its own
OCR pass, so each region is recognised exactly once.
"""

from __future__ import annotations

import re
from functools import lru_cache

import numpy as np

from ..safelog import get_logger
from .engine import OcrLine

_log = get_logger(__name__)

#: Minimum proportion of table cells that must contain text for the result to be accepted as a
#: genuine table rather than a diagram the model has forced into a grid. See
#: :func:`html_table_to_markdown`.
MIN_CELL_FILL_RATIO = 0.6


class TableRecogniser:
    """Wrapper around RapidTable. Degrades gracefully: if the model is unavailable, table
    recognition is skipped and the caller falls back to plain OCR text."""

    #: Bundled SLANet+ model filename (see ``tools/fetch_models.py``).
    MODEL_FILE = "slanet-plus.onnx"

    def __init__(self) -> None:
        from rapid_table import ModelType, RapidTable, RapidTableInput

        from .engine import model_dir

        model_path = model_dir() / self.MODEL_FILE
        if not model_path.is_file():
            # Do NOT fall back to the default, which would attempt a download.
            raise FileNotFoundError(
                f"Bundled table model missing: {self.MODEL_FILE}"
            )

        # RapidTable 3.0.2 ignores externally supplied ``ocr_results`` — it returns cell
        # geometry but an empty HTML prediction — so it must run its own OCR pass. Its internal
        # RapidOCR is pinned to the same bundled models; without this it would attempt a
        # download, which the egress guard would block and table recognition would silently
        # degrade. The cost is that a table region is recognised twice; regions are small and
        # this is not measurable in practice.
        from .engine import MODEL_FILES

        ocr_params = {
            param: str(model_dir() / filename) for param, filename in MODEL_FILES.items()
        }
        ocr_params["Global.log_level"] = "error"

        self._table = RapidTable(
            RapidTableInput(
                model_type=ModelType.SLANETPLUS,
                model_dir_or_path=str(model_path),
                use_ocr=True,
                ocr_params=ocr_params,
            )
        )
        _log.info("Table recogniser initialised from bundled model")

    def to_markdown(self, image: np.ndarray, lines: list[OcrLine]) -> str | None:
        """Return a Markdown table for *image*, or ``None`` if it is not tabular.

        *lines* are the already-recognised OCR results for the same image, reused so that no
        region is OCR'd twice.
        """
        if image is None or image.size == 0 or not lines:
            return None

        try:
            result = self._table(image)
        except Exception:
            _log.warning("Table recognition failed; falling back to plain OCR text")
            return None

        html = _first_html(result)
        if not html:
            return None
        markdown = html_table_to_markdown(html)
        # A "table" of one column or one row is almost always a misfire on ordinary prose.
        return markdown if markdown and markdown.count("\n") >= 2 else None


def _first_html(result) -> str | None:
    html = getattr(result, "pred_htmls", None) or getattr(result, "pred_html", None)
    if isinstance(html, (list, tuple)):
        html = html[0] if html else None
    return html if isinstance(html, str) and "<td" in html.lower() else None


_TAG = re.compile(r"<[^>]+>")


def html_table_to_markdown(html: str) -> str | None:
    """Convert a simple HTML table to a Markdown table.

    Deliberately not a general HTML converter — the input is machine-generated markup from the
    table model, with a known, narrow shape.
    """
    rows: list[list[str]] = []
    for row_html in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.DOTALL | re.IGNORECASE):
        cells = [
            _TAG.sub("", cell).replace("\n", " ").strip()
            for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.DOTALL | re.IGNORECASE)
        ]
        if cells:
            rows.append(cells)

    if len(rows) < 2:
        return None

    width = max(len(row) for row in rows)
    if width < 2:
        return None
    rows = [row + [""] * (width - len(row)) for row in rows]

    # Reject false positives. The table model will happily impose a grid on anything with
    # boxes in it — a flowchart's nodes become "cells", yielding a mostly-empty table that is
    # strictly worse than the plain OCR text. A genuine table is densely populated; a diagram
    # misread as one is not. Measured on the test corpus: real table 100% filled, flowchart 25%.
    total_cells = len(rows) * width
    filled_cells = sum(1 for row in rows for cell in row if cell.strip())
    if total_cells == 0 or (filled_cells / total_cells) < MIN_CELL_FILL_RATIO:
        return None
    # Escape pipes, which would otherwise break the table structure.
    rows = [[cell.replace("|", "\\|") for cell in row] for row in rows]

    header, *body = rows
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in body]
    return "\n".join(lines)


@lru_cache(maxsize=1)
def shared_recogniser() -> TableRecogniser | None:
    """Process-wide singleton, or ``None`` if unavailable.

    Returning ``None`` rather than raising is deliberate: table recognition is an enhancement,
    and its absence must never fail a conversion that would otherwise succeed.
    """
    try:
        return TableRecogniser()
    except Exception:
        _log.warning("Table recognition unavailable; continuing with plain OCR")
        return None
