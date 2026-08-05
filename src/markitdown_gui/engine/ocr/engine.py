"""OCR engine wrapper — Requirement A1, control 4.

RapidOCR resolves its models by *downloading them on first use* unless told otherwise. That is
incompatible with an offline product, so this module pins all three model paths to files shipped
inside the package. The download code path is never reached; the egress guard would block it if
it were.

If a model file is missing, we fail loudly at construction rather than silently falling back to
a download attempt — a missing model is a packaging defect and must not degrade into network use.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from ..safelog import get_logger

_log = get_logger(__name__)

#: Model filenames, keyed by the RapidOCR config parameter that must point at them.
MODEL_FILES: dict[str, str] = {
    "Det.model_path": "PP-OCRv6_det_small.onnx",   # text detection
    "Cls.model_path": "ch_ppocr_mobile_v2.0_cls_mobile.onnx",  # orientation
    "Rec.model_path": "PP-OCRv6_rec_small.onnx",   # text recognition
}


def model_dir() -> Path:
    """Locate the bundled model directory, frozen or not.

    Resolution order, first hit wins:

    1. ``_MEIPASS/models`` — the packaged application.
    2. ``resources/models`` — a development checkout, populated by ``tools/fetch_models.py``.
    3. The ``rapidocr`` package's own directory — last resort for a bare dev environment.

    Note that (3) is the only location RapidOCR would populate by *downloading*. Preferring the
    bundled copies is what makes the packaged application independent of that path.
    """
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        for candidate in (base / "models", base / "rapidocr" / "models"):
            if candidate.is_dir():
                return candidate
        return base / "models"

    # engine.py -> ocr -> engine -> markitdown_gui -> src -> <project root>
    project_models = Path(__file__).resolve().parents[4] / "resources" / "models"
    if project_models.is_dir() and any(project_models.glob("*.onnx")):
        return project_models

    import rapidocr

    return Path(rapidocr.__file__).parent / "models"


def verify_models() -> dict[str, Path]:
    """Resolve and check every model file. Raises if any is missing."""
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
        raise FileNotFoundError(
            "Bundled OCR models are missing from this installation: "
            + ", ".join(missing)
            + ". The application will not download them; reinstall is required."
        )
    return resolved


@dataclass(frozen=True)
class OcrLine:
    """One recognised line of text."""

    text: str
    confidence: float
    #: (x0, top, x1, bottom) in pixels of the image passed to :meth:`OcrEngine.recognise`.
    box: tuple[float, float, float, float]

    @property
    def centre_y(self) -> float:
        return (self.box[1] + self.box[3]) / 2.0


class OcrEngine:
    """Thin, offline-pinned wrapper around RapidOCR."""

    def __init__(self, min_confidence: float = 0.5):
        self.min_confidence = min_confidence
        models = verify_models()

        from rapidocr import RapidOCR

        params = {param: str(path) for param, path in models.items()}
        # Explicitly disable every remote/accelerator path we do not use.
        params["Global.log_level"] = "error"
        params["EngineConfig.onnxruntime.use_cuda"] = False
        params["EngineConfig.onnxruntime.use_dml"] = False

        self._ocr = RapidOCR(params=params)
        _log.info("OCR engine initialised from bundled models")

    def recognise(self, image: np.ndarray) -> list[OcrLine]:
        """Recognise text in an RGB or greyscale image array.

        Returns an empty list when the image contains no detectable text, which is the normal
        outcome for a decorative image and is not an error.
        """
        if image is None or image.size == 0:
            return []

        result = self._ocr(image)
        texts = getattr(result, "txts", None)
        if not texts:
            return []

        scores = getattr(result, "scores", None) or [1.0] * len(texts)
        boxes = getattr(result, "boxes", None)

        lines: list[OcrLine] = []
        for index, text in enumerate(texts):
            score = float(scores[index]) if index < len(scores) else 1.0
            if score < self.min_confidence:
                continue
            text = (text or "").strip()
            if not text:
                continue
            lines.append(OcrLine(text=text, confidence=score, box=_box_of(boxes, index)))
        return lines


def _box_of(boxes, index: int) -> tuple[float, float, float, float]:
    """Convert a RapidOCR quadrilateral to an axis-aligned bounding box."""
    try:
        quad = np.asarray(boxes[index], dtype=float).reshape(-1, 2)
        return (
            float(quad[:, 0].min()),
            float(quad[:, 1].min()),
            float(quad[:, 0].max()),
            float(quad[:, 1].max()),
        )
    except Exception:
        return (0.0, 0.0, 0.0, 0.0)


def lines_to_text(lines: list[OcrLine], line_tolerance: float = 10.0) -> str:
    """Assemble recognised lines into readable text.

    Lines whose vertical centres fall within *line_tolerance* pixels are treated as the same
    visual row and joined left-to-right. This is what preserves the reading order of labels in a
    diagram, where detection order is arbitrary.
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
        " ".join(item.text for item in sorted(row, key=lambda l: l.box[0])) for row in rows
    )


@lru_cache(maxsize=1)
def shared_engine() -> OcrEngine:
    """Process-wide singleton. Model loading costs ~0.4 s and must not repeat per page."""
    return OcrEngine()
