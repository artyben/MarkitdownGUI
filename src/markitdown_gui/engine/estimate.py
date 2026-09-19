"""Directory scanning and prediction of conversion time.

Both exist so the user is told what will happen before committing to a conversion:

* :func:`scan` sorts a selection into files that will convert and files that will not, with a
  reason for each exclusion, so a folder containing unsupported types holds no surprises.
* :func:`estimate_batch` predicts how long the work will take.

Recognition dominates runtime, and whether a PDF page needs recognition is knowable only by
inspecting it. PDFs are therefore sampled and the result extrapolated, which costs a fraction of
a second and produces a usable prediction. Estimates are approximate by design and are superseded
by measured progress once a conversion starts.
"""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from . import calibration
from .calibration import Calibration
from .converter import IMAGE_EXTENSIONS, UNSUPPORTED_EXTENSIONS, OcrOptions
from .images import ImageOptions
from .safelog import get_logger

_log = get_logger(__name__)

#: Every extension the engine converts.
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".msg", ".epub",
        ".html", ".htm", ".xml", ".rss", ".ipynb", ".csv", ".tsv",
        ".json", ".txt", ".md", ".markdown", ".zip",
    }
    | IMAGE_EXTENSIONS
)  # fmt: skip

# Timing constants, in seconds, measured on the reference corpus with CPU-only inference. They
# are deliberately conservative: under-predicting the time a conversion takes is the more
# disruptive error. See compliance/PERFORMANCE_REPORT.md for the measurements.
STARTUP_SECONDS = 0.6
PDF_ANALYSIS_PER_PAGE = 0.05
PDF_TEXT_PER_PAGE = 0.05
OCR_PER_PAGE = 1.20
OCR_PER_FIGURE = 0.70
TABLE_EXTRA_PER_FIGURE = 0.45
CONTAINER_BASE = 0.15
PLAIN_BASE = 0.02
EXPORT_PER_IMAGE = 0.06
EXPORT_PER_PAGE_IMAGE = 0.20

#: Pages sampled per PDF when predicting how much of it needs recognition.
PDF_SAMPLE_PAGES = 5

#: Above this many files, per-file sampling is skipped and averages are used, so that scanning a
#: large folder remains responsive.
SAMPLING_FILE_LIMIT = 40

#: Assumed proportion of pages needing recognition when a PDF is not sampled.
_UNSAMPLED_OCR_FRACTION = 0.25

#: Assumed figures per page when a PDF is not sampled.
_UNSAMPLED_FIGURES_PER_PAGE = 0.3

#: Assumed bytes per embedded image, used to predict image count in container formats without
#: parsing them, which would cost as much as converting them.
_BYTES_PER_EMBEDDED_IMAGE = 400_000

#: Upper bound on predicted embedded images in a container format.
_MAX_PREDICTED_IMAGES = 40

#: Container formats whose embedded images are predicted from file size.
_CONTAINER_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx", ".xls", ".epub", ".msg", ".zip"})


@dataclass(frozen=True)
class SkippedFile:
    """A file that will not be converted, and why."""

    path: Path
    reason: str


@dataclass
class ScanResult:
    """The contents of a selection, from the user's point of view."""

    #: Files that will be converted.
    files: list[Path] = field(default_factory=list)
    #: Files that will not be converted, each with a reason.
    skipped: list[SkippedFile] = field(default_factory=list)

    @property
    def total(self) -> int:
        """Return the total number of files considered."""
        return len(self.files) + len(self.skipped)


@dataclass
class Estimate:
    """A predicted amount of work."""

    #: Predicted duration in seconds.
    seconds: float
    #: Total pages across the estimated documents.
    pages: int = 0
    #: Pages predicted to need full-page recognition.
    ocr_pages: int = 0
    #: Figures predicted to need recognition or export.
    figures: int = 0

    def __add__(self, other: Estimate) -> Estimate:
        """Return the sum of two estimates."""
        return Estimate(
            seconds=self.seconds + other.seconds,
            pages=self.pages + other.pages,
            ocr_pages=self.ocr_pages + other.ocr_pages,
            figures=self.figures + other.figures,
        )


def _skip_reason(path: Path) -> str | None:
    """Return why *path* will not be converted.

    Args:
        path: File to assess.

    Returns:
        The reason, or None if the file will be converted. None therefore means "convertible",
        not "unknown".
    """
    suffix = path.suffix.lower()
    if suffix in UNSUPPORTED_EXTENSIONS:
        return UNSUPPORTED_EXTENSIONS[suffix]
    if suffix not in SUPPORTED_EXTENSIONS:
        return f"{suffix or 'No extension'} is not a supported file type."
    try:
        if path.stat().st_size == 0:
            return "The file is empty."
    except OSError:
        return "The file could not be read."
    return None


def scan(targets: list[Path] | Path, *, recursive: bool = True) -> ScanResult:
    """Sort a selection into convertible and skipped files.

    Args:
        targets: A file, a folder, or a list of either.
        recursive: Whether folders are searched recursively.

    Returns:
        The convertible and skipped files, each list sorted by path and free of duplicates.
    """
    if isinstance(targets, Path):
        targets = [targets]

    result = ScanResult()
    seen: set[Path] = set()

    def consider(path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        reason = _skip_reason(path)
        if reason:
            result.skipped.append(SkippedFile(path=path, reason=reason))
        else:
            result.files.append(path)

    for target in targets:
        if target.is_dir():
            pattern = "**/*" if recursive else "*"
            for child in sorted(target.glob(pattern)):
                if child.is_file():
                    consider(child)
        elif target.is_file():
            consider(target)

    result.files.sort(key=lambda path: str(path).lower())
    result.skipped.sort(key=lambda skipped: str(skipped.path).lower())
    return result


def _pdf_page_count(path: Path) -> int:
    """Return a PDF's page count, or 0 if it cannot be read."""
    from .ocr import raster  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        return raster.page_count(path)
    except Exception:  # noqa: BLE001  (contained: estimation must not fail a scan)
        return 0


def _sample_ocr_fraction(path: Path, page_count: int) -> tuple[float, float]:
    """Sample a PDF to predict how much of it needs recognition.

    Args:
        path: PDF to sample.
        page_count: Total pages in the document.

    Returns:
        ``(fraction_of_pages_needing_recognition, figures_per_page)``. If the document cannot be
        sampled, a pessimistic result is returned, because under-predicting time is the more
        disruptive error.
    """
    import pdfplumber  # noqa: PLC0415  (deferred: heavy optional dependency)

    from .coverage import HIGH_CHAR_THRESHOLD, MIN_IMAGE_DIMENSION  # noqa: PLC0415

    sample_size = min(PDF_SAMPLE_PAGES, page_count)
    if sample_size <= 0:
        return 1.0, 0.0

    # The sample is spread across the document because front matter is often unrepresentative.
    step = max(1, page_count // sample_size)
    indices = [min(index * step, page_count - 1) for index in range(sample_size)]

    needs_ocr = 0
    figures = 0
    sampled = 0
    try:
        with pdfplumber.open(str(path)) as pdf:
            for index in indices:
                try:
                    page = pdf.pages[index]
                    text = page.extract_text() or ""
                    if len(text.strip()) < HIGH_CHAR_THRESHOLD:
                        needs_ocr += 1
                    else:
                        # Figures are counted only on pages that will not receive full-page
                        # recognition. A scanned page is itself one large image, and counting it
                        # as a figure as well would charge twice for the same work.
                        for image in page.images or []:
                            width = float(image.get("x1", 0)) - float(image.get("x0", 0))
                            height = float(image.get("bottom", 0)) - float(image.get("top", 0))
                            if width >= MIN_IMAGE_DIMENSION and height >= MIN_IMAGE_DIMENSION:
                                figures += 1
                    sampled += 1
                except Exception:  # noqa: BLE001  (contained: one page must not fail the sample)
                    needs_ocr += 1
                    sampled += 1
                finally:
                    with suppress(Exception):
                        pdf.pages[index].close()
    except Exception:  # noqa: BLE001  (contained: estimation must not fail a scan)
        return 1.0, 0.0

    if sampled == 0:
        return 1.0, 0.0
    return needs_ocr / sampled, figures / sampled


def _estimate_pdf(
    path: Path, options: OcrOptions, images: ImageOptions, *, sample: bool
) -> Estimate:
    """Estimate conversion time for a PDF."""
    pages = _pdf_page_count(path)
    if pages == 0:
        return Estimate(seconds=1.0)

    # Without recognition or export, no analysis pass runs at all.
    if not options.enabled and not images.export:
        return Estimate(seconds=pages * PDF_TEXT_PER_PAGE, pages=pages)

    base = pages * (PDF_ANALYSIS_PER_PAGE + PDF_TEXT_PER_PAGE)
    if sample:
        fraction, figures_per_page = _sample_ocr_fraction(path, pages)
    else:
        fraction, figures_per_page = _UNSAMPLED_OCR_FRACTION, _UNSAMPLED_FIGURES_PER_PAGE

    if not options.enabled:
        # Export without recognition still requires the analysis pass to locate regions.
        figures = round(pages * figures_per_page)
        seconds = base + figures * EXPORT_PER_IMAGE
        if images.export_pages:
            seconds += round(pages * fraction) * EXPORT_PER_PAGE_IMAGE
        return Estimate(seconds=seconds, pages=pages, figures=figures)

    if options.mode == "force":
        ocr_pages, figures = pages, 0
    else:
        ocr_pages = round(pages * fraction)
        figures = round(pages * figures_per_page)

    seconds = base + ocr_pages * OCR_PER_PAGE + figures * OCR_PER_FIGURE
    if options.tables:
        seconds += figures * TABLE_EXTRA_PER_FIGURE
    if images.export:
        seconds += figures * EXPORT_PER_IMAGE
        if images.export_pages:
            seconds += ocr_pages * EXPORT_PER_PAGE_IMAGE
    return Estimate(seconds=seconds, pages=pages, ocr_pages=ocr_pages, figures=figures)


def _estimate_image(options: OcrOptions, images: ImageOptions) -> Estimate:
    """Estimate conversion time for a standalone image."""
    if not options.enabled:
        return Estimate(seconds=PLAIN_BASE + (EXPORT_PER_IMAGE if images.export else 0.0))
    seconds = OCR_PER_FIGURE + (TABLE_EXTRA_PER_FIGURE if options.tables else 0.0)
    if images.export:
        seconds += EXPORT_PER_IMAGE
    return Estimate(seconds=seconds, figures=1)


def _estimate_container(path: Path, options: OcrOptions, images: ImageOptions) -> Estimate:
    """Estimate conversion time for a container format."""
    seconds = CONTAINER_BASE
    figures = 0
    if options.enabled or images.export:
        try:
            figures = min(
                _MAX_PREDICTED_IMAGES, int(path.stat().st_size / _BYTES_PER_EMBEDDED_IMAGE)
            )
        except OSError:
            figures = 0
        if options.enabled:
            seconds += figures * OCR_PER_FIGURE
            if options.tables:
                seconds += figures * TABLE_EXTRA_PER_FIGURE
        if images.export:
            seconds += figures * EXPORT_PER_IMAGE
    return Estimate(seconds=seconds, figures=figures)


def estimate_file(
    path: Path,
    options: OcrOptions,
    images: ImageOptions | None = None,
    *,
    sample: bool = True,
) -> Estimate:
    """Estimate conversion time for one file.

    Args:
        path: File to estimate.
        options: Recognition settings.
        images: Image handling settings. Defaults to placeholder handling.
        sample: Whether PDFs may be sampled to improve the prediction.

    Returns:
        The predicted work. Never negative.
    """
    images = images or ImageOptions()
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        return _estimate_pdf(path, options, images, sample=sample)
    if suffix in IMAGE_EXTENSIONS:
        return _estimate_image(options, images)
    if suffix in _CONTAINER_EXTENSIONS:
        return _estimate_container(path, options, images)
    return Estimate(seconds=PLAIN_BASE)


def estimate_batch(
    paths: list[Path],
    options: OcrOptions,
    images: ImageOptions | None = None,
    *,
    machine: Calibration | None = None,
) -> Estimate:
    """Estimate conversion time for a set of files, including one-off model loading.

    Args:
        paths: Files to estimate.
        options: Recognition settings.
        images: Image handling settings. Defaults to placeholder handling.
        machine: What has been learned about this machine's speed. The reference rates were
            measured on one desktop, and a laptop is slower by a margin its specification does
            not reveal. Defaults to the reference machine.

    Returns:
        The predicted work for the whole set, scaled to this machine.
    """
    sample = len(paths) <= SAMPLING_FILE_LIMIT
    total = Estimate(seconds=0.0)
    for path in paths:
        try:
            total = total + estimate_file(path, options, images, sample=sample)
        except Exception:  # noqa: BLE001  (contained: one file must not fail the estimate)
            total = total + Estimate(seconds=1.0)

    if options.enabled and (total.ocr_pages or total.figures):
        total.seconds += STARTUP_SECONDS

    used_ocr = bool(options.enabled and (total.ocr_pages or total.figures))
    total.seconds = calibration.apply(total.seconds, machine or Calibration(), used_ocr=used_ocr)
    return total


def format_duration(seconds: float) -> str:
    """Express a duration in approximate, readable terms.

    Deliberately vague: the value is a prediction, not a commitment.

    Args:
        seconds: Duration to express.

    Returns:
        A phrase such as ``about 4 minutes``.
    """
    if seconds < 3:
        return "a moment"
    if seconds < 55:
        # Rounded to the nearest five, but never down to zero for a non-trivial job.
        return f"about {max(5, round(seconds / 5) * 5)} seconds"
    if seconds < 90:
        return "about a minute"
    if seconds < 3600:
        return _format_minutes(seconds / 60.0)
    return _format_hours(seconds / 3600.0)


def _format_minutes(minutes: float) -> str:
    """Express a duration under an hour, to the nearest half minute below ten."""
    if minutes < 10:
        return f"about {round(minutes * 2) / 2:g} minutes"
    return f"about {round(minutes)} minutes"


def _format_hours(hours: float) -> str:
    """Express a duration of an hour or more."""
    if hours < 1.25:
        return "about an hour"
    if hours < 2:
        return "about 1.5 hours"
    return f"about {hours:.0f} hours"
