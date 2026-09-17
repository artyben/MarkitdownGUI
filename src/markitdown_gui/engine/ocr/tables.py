"""Recognition of tabular structure in images.

A table that exists only as an image is invisible to text extraction, and plain recognition
returns its cell values as an unstructured run of words. This module recovers the grid and emits
a Markdown table.

Uses RapidTable with the SLANet+ model. Like the recognition models, the table model is bundled
at build time and is never fetched at runtime.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

import numpy as np

from ..safelog import get_logger
from .engine import MODEL_FILES, model_dir

_log = get_logger(__name__)

#: Minimum proportion of cells that must contain text for a result to be accepted as a table.
#: The model imposes a grid on any image containing rectangular shapes, so a diagram is otherwise
#: reported as a sparse table, which conveys less than the plain recognised text would.
MIN_CELL_FILL_RATIO = 0.6

#: Minimum rows and columns for a result to be considered tabular.
_MIN_ROWS = 2
_MIN_COLUMNS = 2

_TAG = re.compile(r"<[^>]+>")
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.DOTALL | re.IGNORECASE)
_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.DOTALL | re.IGNORECASE)


class TableRecogniser:
    """Recogniser that converts images of tables into Markdown tables."""

    #: Filename of the bundled table-structure model.
    MODEL_FILE = "slanet-plus.onnx"

    def __init__(self) -> None:
        """Construct the recogniser and load the bundled model.

        Raises:
            FileNotFoundError: If the bundled table model is absent. The default path is not
                used as a fallback, because it would attempt a download.
        """
        from rapid_table import (  # noqa: PLC0415  (deferred: heavy optional dependency)
            ModelType,
            RapidTable,
            RapidTableInput,
        )

        model_path = model_dir() / self.MODEL_FILE
        if not model_path.is_file():
            message = f"Bundled table model missing: {self.MODEL_FILE}"
            raise FileNotFoundError(message)

        # RapidTable 3.0.2 ignores externally supplied recognition results, returning cell
        # geometry with an empty HTML prediction, so it must run its own recognition pass. Its
        # internal recogniser is pinned to the same bundled models; without this it would
        # attempt a download.
        ocr_params: dict[str, str] = {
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

    def to_markdown(self, image: np.ndarray) -> str | None:
        """Recognise *image* as a table.

        Args:
            image: RGB image array of the region to examine.

        Returns:
            A Markdown table, or None if the region is not tabular. None is an expected outcome
            for ordinary images and is not an error; the caller falls back to plain recognised
            text.
        """
        if image.size == 0:
            return None

        try:
            result = self._table(image)
        except Exception:  # noqa: BLE001  (contained: table recognition is an enhancement)
            _log.warning("Table recognition failed; falling back to recognised text")
            return None

        html = _first_html(result)
        if html is None:
            return None
        return html_table_to_markdown(html)


def _first_html(result: Any) -> str | None:  # noqa: ANN401  (untyped third-party result object)
    """Extract the first HTML prediction from a RapidTable result.

    Args:
        result: Result object returned by RapidTable.

    Returns:
        The HTML string, or None if the result contains no table markup.
    """
    html = getattr(result, "pred_htmls", None) or getattr(result, "pred_html", None)
    if isinstance(html, list | tuple):
        html = html[0] if html else None
    if isinstance(html, str) and "<td" in html.lower():
        return html
    return None


def html_table_to_markdown(html: str) -> str | None:
    """Convert machine-generated HTML table markup to a Markdown table.

    This handles the narrow, known shape produced by the table model and is not a general HTML
    converter.

    Args:
        html: HTML fragment containing a table.

    Returns:
        A Markdown table, or None if the markup does not describe a plausible table. None is
        returned when there are too few rows or columns, or when fewer than
        :data:`MIN_CELL_FILL_RATIO` of cells contain text.
    """
    rows: list[list[str]] = []
    for row_html in _ROW.findall(html):
        cells = [_TAG.sub("", cell).replace("\n", " ").strip() for cell in _CELL.findall(row_html)]
        if cells:
            rows.append(cells)
    return rows_to_markdown(rows)


def rows_to_markdown(rows: list[list[str]]) -> str | None:
    """Convert a grid of cells to a Markdown table.

    Shared by both routes that produce tables — recognition of an image, and extraction from a
    PDF's own text layer — so that a table reads the same however it was obtained.

    Args:
        rows: Cells by row. Rows may be ragged and cells may be empty.

    Returns:
        A Markdown table, or None if the grid is not tabular enough to be worth emitting: fewer
        than two rows or two columns, or fewer than :data:`MIN_CELL_FILL_RATIO` of cells filled.
        A sparse grid is usually a diagram or a ruled form rather than a table.
    """
    if len(rows) < _MIN_ROWS:
        return None

    width = max((len(row) for row in rows), default=0)
    if width < _MIN_COLUMNS:
        return None
    rows = [row + [""] * (width - len(row)) for row in rows]

    filled = sum(1 for row in rows for cell in row if cell.strip())
    if filled / (len(rows) * width) < MIN_CELL_FILL_RATIO:
        return None

    # Pipes inside a cell would otherwise terminate the column.
    rows = [[cell.replace("|", r"\|") for cell in row] for row in rows]

    header, *body = rows
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    lines += ["| " + " | ".join(row) + " |" for row in body]
    return "\n".join(lines)


@lru_cache(maxsize=1)
def shared_recogniser() -> TableRecogniser:
    """Return the process-wide table recogniser, constructing it on first use.

    Returns:
        The shared recogniser.

    Raises:
        FileNotFoundError: If the bundled table model is absent. Callers that treat table
            recognition as optional handle this and continue without it, recording the fact on
            the conversion result rather than failing silently.
    """
    return TableRecogniser()
