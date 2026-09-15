"""Directory scanning and conversion-time estimation.

Two jobs, both in service of telling the user what will happen *before* they commit:

* :func:`scan` sorts a selection into files that will convert and files that will not, with a
  reason for each exclusion — so a folder containing unsupported types holds no surprises.
* :func:`estimate_batch` predicts how long the job will take.

**On estimation accuracy.** OCR dominates the runtime and whether a PDF page needs OCR is only
knowable by looking at it. Rather than guess, we *sample* a few pages of each PDF and extrapolate.
Sampling costs a fraction of a second and turns a wild guess into a reasonable one. Estimates are
still presented as approximate, and the GUI replaces them with measured progress once a run
starts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .converter import IMAGE_EXTENSIONS, UNSUPPORTED_EXTENSIONS
from .safelog import get_logger

_log = get_logger(__name__)

#: Everything the engine can convert (specification §2.1).
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pdf",
        ".docx",
        ".pptx",
        ".xlsx",
        ".xls",
        ".msg",
        ".epub",
        ".html",
        ".htm",
        ".xml",
        ".rss",
        ".ipynb",
        ".csv",
        ".tsv",
        ".json",
        ".txt",
        ".md",
        ".markdown",
        ".zip",
    }
    | IMAGE_EXTENSIONS
)

# --- timing constants ------------------------------------------------------------------------
# Calibrated from measured runs on the Phase 2 test corpus (4 August 2026, CPU only). These are
# deliberately conservative: over-promising speed is worse than under-promising.

STARTUP_SECONDS = 0.6  # one-off OCR model load per session
PDF_ANALYSIS_PER_PAGE = 0.05  # text-layer coverage analysis
PDF_TEXT_PER_PAGE = 0.05  # text-layer extraction
OCR_PER_PAGE = 1.20  # full-page OCR at 300 dpi
OCR_PER_FIGURE = 0.70  # OCR of one embedded image or page region
TABLE_EXTRA_PER_FIGURE = 0.45  # additional cost when table recognition runs
CONTAINER_BASE = 0.15  # DOCX/PPTX/XLSX parse
PLAIN_BASE = 0.02  # CSV/JSON/TXT/HTML
EXPORT_PER_IMAGE = 0.06  # encode and write one exported figure
EXPORT_PER_PAGE_IMAGE = 0.20  # encode and write a full-page image (much larger)

#: Pages sampled per PDF when predicting how much of it needs OCR.
PDF_SAMPLE_PAGES = 5

#: Above this many files, per-file sampling is skipped and averages are used instead, so that
#: scanning a large folder stays responsive.
SAMPLING_FILE_LIMIT = 40


@dataclass
class SkippedFile:
    path: Path
    reason: str


@dataclass
class ScanResult:
    """What a selection contains, from the user's point of view."""

    files: list[Path] = field(default_factory=list)
    skipped: list[SkippedFile] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.files) + len(self.skipped)


def _skip_reason(path: Path) -> str | None:
    """Why *path* will not be converted, or ``None`` if it will be."""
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
    """Sort a file, folder, or list of both into convertible and skipped files."""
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

    result.files.sort(key=lambda p: str(p).lower())
    result.skipped.sort(key=lambda s: str(s.path).lower())
    return result


# --- estimation --------------------------------------------------------------------------------


@dataclass
class Estimate:
    seconds: float
    pages: int = 0
    ocr_pages: int = 0
    figures: int = 0

    def __add__(self, other: Estimate) -> Estimate:
        return Estimate(
            seconds=self.seconds + other.seconds,
            pages=self.pages + other.pages,
            ocr_pages=self.ocr_pages + other.ocr_pages,
            figures=self.figures + other.figures,
        )


def _pdf_page_count(path: Path) -> int:
    from .ocr import raster

    try:
        return raster.page_count(path)
    except Exception:
        return 0


def _sample_ocr_fraction(path: Path, page_count: int) -> tuple[float, float]:
    """Sample a PDF to predict what fraction of pages need OCR.

    Returns ``(ocr_page_fraction, figures_per_page)``. Falls back to a pessimistic assumption if
    the file cannot be sampled, since under-estimating time is the more annoying failure.
    """
    import pdfplumber

    from .coverage import HIGH_CHAR_THRESHOLD, MIN_IMAGE_DIMENSION

    sample_size = min(PDF_SAMPLE_PAGES, page_count)
    if sample_size <= 0:
        return 1.0, 0.0

    # Spread the sample across the document; front matter is often unrepresentative.
    step = max(1, page_count // sample_size)
    indices = [min(i * step, page_count - 1) for i in range(sample_size)]

    needs_ocr = 0
    figures = 0
    sampled = 0
    try:
        with pdfplumber.open(str(path)) as pdf:
            for index in indices:
                try:
                    page = pdf.pages[index]
                    text = page.extract_text() or ""
                    page_needs_ocr = len(text.strip()) < HIGH_CHAR_THRESHOLD
                    if page_needs_ocr:
                        needs_ocr += 1
                    else:
                        # Only count figures on pages that will NOT get full-page OCR. A scanned
                        # page is itself one big image; counting it as a figure too would
                        # charge for the same work twice.
                        for image in page.images or []:
                            width = float(image.get("x1", 0)) - float(image.get("x0", 0))
                            height = float(image.get("bottom", 0)) - float(image.get("top", 0))
                            if width >= MIN_IMAGE_DIMENSION and height >= MIN_IMAGE_DIMENSION:
                                figures += 1
                    sampled += 1
                except Exception:
                    needs_ocr += 1
                    sampled += 1
                finally:
                    try:
                        pdf.pages[index].close()
                    except Exception:
                        pass
    except Exception:
        return 1.0, 0.0

    if sampled == 0:
        return 1.0, 0.0
    return needs_ocr / sampled, figures / sampled


def estimate_file(path: Path, options, images=None, *, sample: bool = True) -> Estimate:
    """Estimate conversion time for one file.

    *options* is an :class:`~.converter.OcrOptions`; *images* an
    :class:`~.images.ImageOptions`.
    """
    from .images import ImageOptions

    images = images or ImageOptions()
    suffix = path.suffix.lower()

    if suffix == ".pdf":
        pages = _pdf_page_count(path)
        if pages == 0:
            return Estimate(seconds=1.0)

        base = pages * (PDF_ANALYSIS_PER_PAGE + PDF_TEXT_PER_PAGE)
        if not options.enabled and not images.export:
            # Fast path: no analysis pass at all (see Converter._convert_pdf_text_only).
            return Estimate(seconds=pages * PDF_TEXT_PER_PAGE, pages=pages)

        if not options.enabled:
            # Export without OCR still needs the analysis pass to locate figure regions.
            fraction, figures_per_page = (
                _sample_ocr_fraction(path, pages) if sample else (0.25, 0.3)
            )
            figures = round(pages * figures_per_page)
            seconds = base + figures * EXPORT_PER_IMAGE
            if images.export_pages:
                seconds += round(pages * fraction) * EXPORT_PER_PAGE_IMAGE
            return Estimate(seconds=seconds, pages=pages, figures=figures)

        if options.mode == "force":
            ocr_pages, figures = pages, 0
        elif sample:
            fraction, figures_per_page = _sample_ocr_fraction(path, pages)
            ocr_pages = round(pages * fraction)
            figures = round(pages * figures_per_page)
        else:
            # Unsampled fallback: assume a quarter of pages need OCR.
            ocr_pages, figures = round(pages * 0.25), 0

        seconds = base + ocr_pages * OCR_PER_PAGE + figures * OCR_PER_FIGURE
        if options.tables:
            seconds += figures * TABLE_EXTRA_PER_FIGURE
        if images.export:
            seconds += figures * EXPORT_PER_IMAGE
            if images.export_pages:
                seconds += ocr_pages * EXPORT_PER_PAGE_IMAGE
        return Estimate(seconds=seconds, pages=pages, ocr_pages=ocr_pages, figures=figures)

    if suffix in IMAGE_EXTENSIONS:
        if not options.enabled:
            return Estimate(seconds=PLAIN_BASE + (EXPORT_PER_IMAGE if images.export else 0.0))
        seconds = OCR_PER_FIGURE + (TABLE_EXTRA_PER_FIGURE if options.tables else 0.0)
        if images.export:
            seconds += EXPORT_PER_IMAGE
        return Estimate(seconds=seconds, figures=1)

    if suffix in {".docx", ".pptx", ".xlsx", ".xls", ".epub", ".msg", ".zip"}:
        seconds = CONTAINER_BASE
        figures = 0
        if options.enabled or images.export:
            # Embedded images are only countable by parsing the file, which costs as much as
            # converting it. Scale a guess by file size instead: roughly one image per 400 KB.
            try:
                figures = min(40, int(path.stat().st_size / 400_000))
            except OSError:
                figures = 0
            if options.enabled:
                seconds += figures * OCR_PER_FIGURE
                if options.tables:
                    seconds += figures * TABLE_EXTRA_PER_FIGURE
            if images.export:
                seconds += figures * EXPORT_PER_IMAGE
        return Estimate(seconds=seconds, figures=figures)

    return Estimate(seconds=PLAIN_BASE)


def estimate_batch(paths: list[Path], options, images=None) -> Estimate:
    """Estimate a whole job, including one-off OCR startup."""
    sample = len(paths) <= SAMPLING_FILE_LIMIT
    total = Estimate(seconds=0.0)
    for path in paths:
        try:
            total = total + estimate_file(path, options, images, sample=sample)
        except Exception:
            total = total + Estimate(seconds=1.0)

    if options.enabled and (total.ocr_pages or total.figures):
        total.seconds += STARTUP_SECONDS
    return total


def format_duration(seconds: float) -> str:
    """Human phrasing for an estimate. Deliberately vague — it is a prediction, not a promise."""
    if seconds < 3:
        return "a moment"
    if seconds < 55:
        # Round to the nearest 5, but never down to zero for a non-trivial job.
        return f"about {max(5, int(round(seconds / 5.0) * 5))} seconds"
    if seconds < 90:
        return "about a minute"
    if seconds < 3600:
        minutes = seconds / 60.0
        if minutes < 10:
            halves = round(minutes * 2) / 2
            return f"about {halves:g} minutes"
        return f"about {int(round(minutes))} minutes"
    hours = seconds / 3600.0
    if hours < 2:
        return "about an hour" if hours < 1.25 else "about 1.5 hours"
    return f"about {hours:.0f} hours"
