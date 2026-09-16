"""Text recognition using locally bundled OCR models.

RapidOCR resolves its models by downloading them on first use unless given explicit paths. This
module pins all three model paths to files shipped inside the application, so no download is
attempted. A missing model raises at construction rather than degrading to a download attempt.

Model provenance and hashes are recorded in ``resources/models/MANIFEST.json`` and are verified
during the release build by ``tools/fetch_models.py --verify``.

Verified by ``tests/test_compliance_a1_network.py``.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from ..safelog import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

_log = get_logger(__name__)

#: Model filenames keyed by the RapidOCR configuration parameter that must point at them.
MODEL_FILES: dict[str, str] = {
    "Det.model_path": "PP-OCRv6_det_small.onnx",
    "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
    "Rec.model_path": "PP-OCRv6_rec_small.onnx",
}

#: Recognitions below this confidence are discarded.
DEFAULT_MIN_CONFIDENCE = 0.5

#: Vertical distance, in pixels, within which two recognitions are treated as the same visual row.
DEFAULT_LINE_TOLERANCE = 10.0

#: Number of parent directories between this module and the project root.
_PROJECT_ROOT_DEPTH = 4


def model_dir() -> Path:
    """Locate the directory holding the bundled OCR models.

    Resolution order, first match winning:

    1. ``_MEIPASS/models`` in a packaged application.
    2. ``resources/models`` in a development checkout, populated by ``tools/fetch_models.py``.
    3. The ``rapidocr`` package directory, which is the only location the library itself would
       populate by downloading.

    Returns:
        The directory expected to contain the model files. The directory is not guaranteed to
        exist; use :func:`verify_models` to confirm its contents.
    """
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        for candidate in (base / "models", base / "rapidocr" / "models"):
            if candidate.is_dir():
                return candidate
        return base / "models"

    project_models = Path(__file__).resolve().parents[_PROJECT_ROOT_DEPTH] / "resources" / "models"
    if project_models.is_dir() and any(project_models.glob("*.onnx")):
        return project_models

    import rapidocr  # noqa: PLC0415  (deferred: heavy optional dependency)

    return Path(rapidocr.__file__).parent / "models"


def verify_models() -> dict[str, Path]:
    """Resolve every required model file and confirm it is present.

    Returns:
        A mapping of RapidOCR configuration parameter to the resolved model path.

    Raises:
        FileNotFoundError: If any model file is absent. The application does not download
            models, so a missing file is a packaging defect and reinstallation is required.
    """
    directory = model_dir()
    resolved: dict[str, Path] = {}
    missing: list[str] = []
    for param, filename in MODEL_FILES.items():
        path = directory / filename
        if path.is_file():
            resolved[param] = path
        else:
            missing.append(filename)
    if missing:
        message = (
            "Bundled OCR models are missing from this installation: "
            + ", ".join(missing)
            + ". The application will not download them; reinstall is required."
        )
        raise FileNotFoundError(message)
    return resolved


@dataclass(frozen=True)
class OcrLine:
    """One recognised line of text and its position."""

    #: Recognised text, stripped of surrounding whitespace.
    text: str
    #: Recognition confidence in the range 0.0 to 1.0.
    confidence: float
    #: Bounding box as ``(x0, top, x1, bottom)`` in pixels of the recognised image.
    box: tuple[float, float, float, float]

    @property
    def centre_y(self) -> float:
        """Return the vertical centre of the bounding box, in pixels."""
        return (self.box[1] + self.box[3]) / 2.0


class OcrEngine:
    """Text recogniser backed by RapidOCR and the bundled models."""

    def __init__(self, min_confidence: float = DEFAULT_MIN_CONFIDENCE) -> None:
        """Construct the engine and load the bundled models.

        Args:
            min_confidence: Recognitions below this confidence are discarded.

        Raises:
            FileNotFoundError: If any bundled model file is absent.
        """
        self.min_confidence = min_confidence
        models = verify_models()

        from rapidocr import RapidOCR  # noqa: PLC0415  (deferred: heavy optional dependency)

        # Values are supplied in RapidOCR's dotted override form, matching the key paths in its
        # packaged config.yaml. Accelerator backends are disabled explicitly: the application
        # ships only the CPU runtime.
        params: dict[str, str | bool] = {param: str(path) for param, path in models.items()}
        params["Global.log_level"] = "error"
        params["EngineConfig.onnxruntime.use_cuda"] = False
        params["EngineConfig.onnxruntime.use_dml"] = False

        self._ocr = RapidOCR(params=params)
        _log.info("OCR engine initialised from bundled models")

    def recognise(self, image: np.ndarray) -> list[OcrLine]:
        """Recognise text in an image.

        Args:
            image: RGB or greyscale image array.

        Returns:
            The recognised lines, in the order the model produced them. An empty list means no
            text was detected, which is the normal outcome for a decorative image and is not an
            error.
        """
        if image.size == 0:
            return []

        result = self._ocr(image)
        texts: Sequence[str] | None = getattr(result, "txts", None)
        if not texts:
            return []

        scores: Sequence[float] = getattr(result, "scores", None) or [1.0] * len(texts)
        boxes: Any = getattr(result, "boxes", None)

        lines: list[OcrLine] = []
        for index, raw_text in enumerate(texts):
            score = float(scores[index]) if index < len(scores) else 1.0
            if score < self.min_confidence:
                continue
            text = (raw_text or "").strip()
            if not text:
                continue
            quad = boxes[index] if boxes is not None else None
            lines.append(OcrLine(text=text, confidence=score, box=_bounding_box(quad)))
        return lines


def _bounding_box(quad: object) -> tuple[float, float, float, float]:
    """Convert a RapidOCR quadrilateral to an axis-aligned bounding box.

    Args:
        quad: One quadrilateral as returned by RapidOCR, or None.

    Returns:
        The bounding box as ``(x0, top, x1, bottom)``, or an all-zero box if the quadrilateral
        is absent or malformed. Position is advisory, so a malformed box degrades ordering
        rather than failing recognition.
    """
    try:
        points = np.asarray(quad, dtype=float).reshape(-1, 2)
    except (TypeError, ValueError, IndexError):
        return (0.0, 0.0, 0.0, 0.0)
    return (
        float(points[:, 0].min()),
        float(points[:, 1].min()),
        float(points[:, 0].max()),
        float(points[:, 1].max()),
    )


def lines_to_text(lines: list[OcrLine], line_tolerance: float = DEFAULT_LINE_TOLERANCE) -> str:
    """Assemble recognised lines into text that preserves the visual reading order.

    Lines whose vertical centres fall within *line_tolerance* are treated as one visual row and
    joined left to right. This recovers reading order for content such as diagram labels, where
    detection order is arbitrary.

    Args:
        lines: Recognised lines to assemble.
        line_tolerance: Vertical distance, in pixels, within which lines share a row.

    Returns:
        The assembled text, with one row per line. Empty if *lines* is empty.
    """
    if not lines:
        return ""

    ordered = sorted(lines, key=lambda line: (line.centre_y, line.box[0]))
    rows: list[list[OcrLine]] = []
    for line in ordered:
        if rows and abs(line.centre_y - rows[-1][-1].centre_y) <= line_tolerance:
            rows[-1].append(line)
        else:
            rows.append([line])

    return "\n".join(
        " ".join(item.text for item in sorted(row, key=lambda line: line.box[0])) for row in rows
    )


@lru_cache(maxsize=1)
def shared_engine() -> OcrEngine:
    """Return the process-wide OCR engine, constructing it on first use.

    Model loading takes approximately 0.4 seconds and must not be repeated per page.

    Returns:
        The shared engine.

    Raises:
        FileNotFoundError: If any bundled model file is absent.
    """
    return OcrEngine()
