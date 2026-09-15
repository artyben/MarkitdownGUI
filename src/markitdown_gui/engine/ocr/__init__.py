"""Offline OCR subsystem.

All models are bundled at build time and resolved from local paths (Requirement A1, control 4).
Nothing here downloads anything.
"""

from .engine import OcrEngine, OcrLine, lines_to_text, shared_engine, verify_models
from .tables import TableRecogniser, shared_recogniser

__all__ = [
    "OcrEngine",
    "OcrLine",
    "TableRecogniser",
    "lines_to_text",
    "shared_engine",
    "shared_recogniser",
    "verify_models",
]
