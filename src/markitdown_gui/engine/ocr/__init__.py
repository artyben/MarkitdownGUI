"""Text recognition, page rasterisation, table recognition and merge logic.

All models used by this package are bundled at build time and resolved from local paths. Nothing
in this package downloads anything.
"""

from __future__ import annotations

from .engine import (
    OcrEngine,
    OcrLine,
    lines_to_text,
    model_dir,
    shared_engine,
    verify_models,
)
from .tables import TableRecogniser, html_table_to_markdown, shared_recogniser

__all__ = [
    "OcrEngine",
    "OcrLine",
    "TableRecogniser",
    "html_table_to_markdown",
    "lines_to_text",
    "model_dir",
    "shared_engine",
    "shared_recogniser",
    "verify_models",
]
