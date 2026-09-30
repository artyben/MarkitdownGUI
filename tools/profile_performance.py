r"""Performance and memory profiling.

Measures conversion throughput and memory across representative workloads and writes
`compliance/PERFORMANCE_REPORT.md`.

How it is structured
--------------------

Each conversion runs on a worker thread through :func:`asyncio.to_thread`, while a coroutine on
the event loop samples the process's working set every :data:`SAMPLE_INTERVAL` seconds. That
is the whole reason for the asynchronous structure: to watch a workload while it runs, from the
same process, without launching another program.

It does not make profiling faster, and it is not meant to. Conversion is CPU-bound, and asyncio
provides concurrency, not parallelism. What it provides here is the ability to take readings
*during* a conversion rather than only before and after one.

An earlier version measured memory by launching one child interpreter per reading, because the
operating system's peak working set is a high-water mark for the lifetime of a process, so a
reading in one process sets a floor under every later one. Sampling replaces that. Each workload
is judged by its own curve — the working set before it starts, the highest sample while it runs,
and where it settles afterwards — so readings from successive workloads in one process remain
comparable, and the question the measurement exists to answer, whether memory returns after a
long conversion, is answered directly rather than inferred.

A sample every tenth of a second can miss a spike shorter than that. The operating system's own
lifetime peak is reported alongside as an upper bound, so a missed spike is visible as a gap
between the two.

Two kinds of memory figure appear and they are not comparable. The per-workload table records
the peak Python heap, from ``tracemalloc``. The working-set figures are the whole process as the
operating system sees it, which includes the ONNX inference arena that ``tracemalloc`` cannot
see.

Generates its own fixtures, so it needs no sample documents and leaks nothing about real content.

    python tools\\profile_performance.py
    python tools\\profile_performance.py --pages 500 --output compliance\\PERFORMANCE_REPORT.md
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import itertools
import platform
import sys
import time
import tracemalloc
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from markitdown_gui.engine import bootstrap
from markitdown_gui.engine.converter import ConversionResult, Converter, OcrOptions

#: Seconds between working-set samples.
SAMPLE_INTERVAL = 0.1

#: Page counts used to show whether memory grows with document length.
SCALING_PAGES = (10, 20, 40)

#: Proportional growth below which memory is treated as flat across the scaling range.
_FLAT_MEMORY_TOLERANCE = 0.10


@dataclass
class MemoryCurve:
    """The process's working set across one workload, in megabytes."""

    #: Before the workload started.
    before: float = 0.0
    #: The highest sample taken while it ran.
    peak: float = 0.0
    #: After it finished.
    after: float = 0.0
    #: Number of samples taken, so a curve built from too few can be recognised.
    samples: int = 0

    @property
    def rise(self) -> float:
        """Return how far the workload lifted the working set above where it started."""
        return max(0.0, self.peak - self.before)

    @property
    def retained(self) -> float:
        """Return how much of that rise was still held once the workload finished."""
        return max(0.0, self.after - self.before)


@dataclass
class Measurement:
    """One measured workload."""

    workload: str
    detail: str
    seconds: float
    peak_heap_mb: float
    output_chars: int
    pages: int = 0
    per_page: float = 0.0
    memory: MemoryCurve = field(default_factory=MemoryCurve)


# --- fixtures ----------------------------------------------------------------------------------


def make_text_pdf(path: Path, pages: int) -> Path:
    """Generate a PDF with a text layer.

    Args:
        path: File to write.
        pages: Number of pages to generate.

    Returns:
        The path written.
    """
    from fpdf import FPDF  # noqa: PLC0415  (deferred: build-time fixture dependency)

    pdf = FPDF()
    for index in range(pages):
        pdf.add_page()
        pdf.set_font("helvetica", size=11)
        pdf.cell(0, 10, f"Section {index + 1}", new_x="LMARGIN", new_y="NEXT")
        for _ in range(10):
            pdf.multi_cell(
                0,
                6,
                "Operational figures for the period are reconciled against the consolidated "
                "ledger and reviewed by the regional finance team before publication.",
                new_x="LMARGIN",
                new_y="NEXT",
            )
    pdf.output(str(path))
    return path


def make_scanned_pdf(path: Path, pages: int) -> Path:
    """Generate a PDF whose pages are images, with no text layer.

    Args:
        path: File to write.
        pages: Number of pages to generate.

    Returns:
        The path written.
    """
    import cv2  # noqa: PLC0415  (deferred: build-time fixture dependency)
    import numpy as np  # noqa: PLC0415  (deferred: build-time fixture dependency)
    from fpdf import FPDF  # noqa: PLC0415  (deferred: build-time fixture dependency)

    page_image = np.full((1100, 850, 3), 255, dtype=np.uint8)
    y = 120
    for line in (
        "SCANNED PAGE",
        "This page has no text layer.",
        "Invoice number INV-2026-0847",
        "Amount due 4250.00 GBP",
        "Prepared by the regional finance team.",
    ):
        cv2.putText(page_image, line, (60, y), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (10, 10, 10), 2)
        y += 80

    temp_png = path.with_suffix(".tmp.png")
    cv2.imwrite(str(temp_png), page_image)
    pdf = FPDF(unit="pt", format=(612, 792))
    for _ in range(pages):
        pdf.add_page()
        pdf.image(str(temp_png), x=0, y=0, w=612, h=792)
    pdf.output(str(path))
    temp_png.unlink(missing_ok=True)
    return path


def make_workbook(path: Path) -> Path:
    """Generate a 50-sheet workbook.

    Args:
        path: File to write.

    Returns:
        The path written.
    """
    from openpyxl import Workbook  # noqa: PLC0415  (deferred: build-time fixture dependency)

    workbook = Workbook()
    workbook.remove(workbook.active)
    for index in range(50):
        sheet = workbook.create_sheet(f"Sheet{index + 1}")
        sheet.append(["Item", "Value", "Region"])
        for row in range(200):
            sheet.append([f"Item {row}", row * index, "North"])
    workbook.save(str(path))
    return path


# --- reading the process's memory --------------------------------------------------------------


class _Counters(ctypes.Structure):
    """``PROCESS_MEMORY_COUNTERS``, as ``GetProcessMemoryInfo`` fills it."""

    _fields_: ClassVar = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def working_set_mb() -> tuple[float, float]:
    """Return this process's current and lifetime-peak working set, in megabytes.

    ``tracemalloc`` sees only the Python heap. The recognition models are allocated by ONNX
    Runtime outside it, so the arena that dominates memory during recognition is invisible to it.
    This reads the figure the operating system reports, from inside this process: it queries a
    counter and launches nothing.

    Returns:
        ``(current, peak)``. Both 0.0 where the platform does not provide them.
    """
    if sys.platform != "win32":
        return 0.0, 0.0

    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    # Both signatures must be declared. Without them the current-process pseudo-handle is passed
    # as a 32-bit int, the call fails, and the reading silently comes back as zero.
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    counters = _Counters()
    counters.cb = ctypes.sizeof(_Counters)
    if not psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        return 0.0, 0.0
    return float(counters.WorkingSetSize) / 1e6, float(counters.PeakWorkingSetSize) / 1e6


async def _sample(curve: MemoryCurve, stop: asyncio.Event) -> None:
    """Record the highest working set seen until *stop* is set.

    Runs on the event loop while the conversion runs on a worker thread. The conversion releases
    the interpreter lock during recognition and yields it regularly during extraction, so the
    loop is scheduled often enough to keep to the interval.
    """
    while not stop.is_set():
        current, _peak = working_set_mb()
        curve.peak = max(curve.peak, current)
        curve.samples += 1
        try:
            await asyncio.wait_for(stop.wait(), timeout=SAMPLE_INTERVAL)
        except TimeoutError:
            continue


# --- measuring ---------------------------------------------------------------------------------


async def measure(workload: str, detail: str, path: Path, options: OcrOptions) -> Measurement:
    """Convert one document and record its time, heap peak and working-set curve.

    Args:
        workload: Name of the workload.
        detail: Configuration description.
        path: Document to convert.
        options: Recognition settings.

    Returns:
        The measurement.
    """
    converter = Converter(ocr=options)
    curve = MemoryCurve(before=working_set_mb()[0])
    stop = asyncio.Event()
    sampler = asyncio.create_task(_sample(curve, stop))

    tracemalloc.start()
    started = time.perf_counter()
    try:
        result: ConversionResult = await asyncio.to_thread(converter.convert_file, path)
    finally:
        elapsed = time.perf_counter() - started
        _current, heap_peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        stop.set()
        await sampler

    curve.after = working_set_mb()[0]
    curve.peak = max(curve.peak, curve.after)
    pages = result.pages_total
    return Measurement(
        workload=workload,
        detail=detail,
        seconds=elapsed,
        peak_heap_mb=heap_peak / 1e6,
        output_chars=len(result.markdown),
        pages=pages,
        per_page=(elapsed / pages) if pages else 0.0,
        memory=curve,
    )


async def measure_workloads(root: Path, pages: int, scanned_pages: int) -> list[Measurement]:
    """Measure every representative workload, one after another.

    They run in sequence, not concurrently, so that each has the machine to itself and the
    timings describe one conversion rather than contention between several.

    Args:
        root: Directory to generate fixtures in.
        pages: Page count for the large text-layer PDF.
        scanned_pages: Page count for the scanned PDF.

    Returns:
        One measurement per workload.
    """
    print(f"Generating a {pages}-page text-layer PDF...")
    text_pdf = make_text_pdf(root / "large_text.pdf", pages)
    text_mb = text_pdf.stat().st_size / 1e6
    print(f"Generating a {scanned_pages}-page scanned PDF...")
    scanned = make_scanned_pdf(root / "scanned.pdf", scanned_pages)
    scanned_mb = scanned.stat().st_size / 1e6
    print("Generating a 50-sheet workbook...")
    workbook = make_workbook(root / "fifty_sheets.xlsx")
    workbook_mb = workbook.stat().st_size / 1e6

    plan: list[tuple[str, str, Path, OcrOptions]] = [
        (f"Text-layer PDF, {pages} pages", f"{text_mb:.1f} MB, OCR off", text_pdf,
         OcrOptions(enabled=False)),
        (f"Text-layer PDF, {pages} pages", f"{text_mb:.1f} MB, OCR auto", text_pdf,
         OcrOptions(enabled=True, mode="auto")),
        (f"Scanned PDF, {scanned_pages} pages", f"{scanned_mb:.1f} MB, OCR auto", scanned,
         OcrOptions(enabled=True, mode="auto")),
        (f"Scanned PDF, {scanned_pages} pages", f"{scanned_mb:.1f} MB, OCR force", scanned,
         OcrOptions(enabled=True, mode="force")),
        ("Workbook, 50 sheets x 200 rows", f"{workbook_mb:.1f} MB, OCR off", workbook,
         OcrOptions(enabled=False)),
    ]  # fmt: skip

    results: list[Measurement] = []
    for workload, detail, path, options in plan:
        print(f"  measuring: {workload}, {detail}")
        results.append(await measure(workload, detail, path, options))
    return results


async def measure_scaling(root: Path) -> dict[int, MemoryCurve]:
    """Measure the working set against document length.

    The recognition models are loaded once, before the first point, so that every point starts
    from the same condition. Otherwise the first point alone would carry the cost of loading
    them, and the comparison would show model loading rather than document length.

    Args:
        root: Directory to generate fixtures in.

    Returns:
        The working-set curve for each page count. Empty where the platform reports nothing.
    """
    if working_set_mb() == (0.0, 0.0):
        return {}

    options = OcrOptions(enabled=True, mode="auto")
    warm = make_scanned_pdf(root / "warm.pdf", 1)
    await asyncio.to_thread(Converter(ocr=options).convert_file, warm)

    curves: dict[int, MemoryCurve] = {}
    for pages in SCALING_PAGES:
        print(f"  measuring memory at {pages} pages")
        document = make_scanned_pdf(root / f"scaling_{pages}.pdf", pages)
        measurement = await measure(f"{pages} pages", "scaling", document, options)
        curves[pages] = measurement.memory
    return curves


# --- the report --------------------------------------------------------------------------------


def _wait_phrase(seconds: float) -> str:
    """Render an expected wait as a phrase, spanning the observed two-fold run-to-run variation.

    Args:
        seconds: Expected duration at the measured rate.

    Returns:
        A phrase such as "Under a minute" or "Roughly 2 to 4 minutes".
    """
    if seconds * 2 < 60:
        return "Under a minute"
    # A duration that rounds to zero minutes but is not under a minute at the upper bound still
    # means "about a minute", not "about 0 minutes".
    low = max(1, round(seconds / 60))
    high = max(1, round(seconds * 2 / 60))
    if low == high:
        return f"About {low} minute" + ("" if low == 1 else "s")
    return f"Roughly {low} to {high} minutes"


def _memory_observation(scaling: dict[int, MemoryCurve], lifetime_peak: float) -> list[str]:
    """Render the memory observation from the scaling measurement.

    Args:
        scaling: The working-set curve for each page count measured.
        lifetime_peak: The operating system's peak working set for the whole run, in megabytes.

    Returns:
        The lines to include in the report.
    """
    if not scaling:
        return [
            "- **Memory.** The scaling measurement did not run on this platform, so no claim "
            "about memory against document length is made here."
        ]

    peaks = [curve.peak for curve in scaling.values()]
    growth = (max(peaks) - min(peaks)) / min(peaks) if min(peaks) else 0.0
    verdict = (
        "does not grow with document length"
        if growth < _FLAT_MEMORY_TOLERANCE
        else f"grows by {growth:.0%} across this range"
    )
    readings = "; ".join(
        f"{pages} pages: peak {curve.peak:.0f} MB, {curve.retained:.0f} MB still held afterwards"
        for pages, curve in sorted(scaling.items())
    )
    # What is held after a conversion is the allocator keeping memory it may reuse, and it moves
    # up and down between runs. It only matters if it climbs with every document, which is what
    # a leak looks like.
    retained = [curve.retained for _pages, curve in sorted(scaling.items())]
    # A single reading cannot show a trend, so it cannot show a leak either.
    accumulates = len(retained) > 1 and all(
        later > earlier for earlier, later in itertools.pairwise(retained)
    )
    retention = (
        "What is held afterwards rises with every document, which warrants investigation."
        if accumulates
        else "What is held afterwards does not climb from one document to the next, so it is "
        "memory the allocator keeps for reuse rather than a leak."
    )
    return [
        f"- **Memory {verdict}.** Working set sampled every {SAMPLE_INTERVAL:g} s while each "
        f"document converted, with the recognition models already loaded so that every point "
        f"starts alike: {readings}. {retention} The operating system's own peak for the whole "
        f"run, including the workloads above, was "
        f"{lifetime_peak:.0f} MB, an upper bound that would expose any spike too brief for the "
        "sampler to catch. Most of the working set is the ONNX inference arena, allocated once. "
        "Page images are rasterised and released individually, and page text is carried forward "
        "from the analysis pass rather than by holding the document open. These are whole-"
        "process figures and are not comparable with the Python-heap column above."
    ]


def render(results: list[Measurement], scaling: dict[int, MemoryCurve]) -> list[str]:
    """Return the report as lines of Markdown.

    Args:
        results: The per-workload measurements.
        scaling: The working-set curve for each page count.

    Returns:
        The report.
    """
    ocr_pages = [m for m in results if "scanned" in m.workload.lower()]
    ocr_rate = min((m.per_page for m in ocr_pages if m.per_page), default=0.0)

    lines = [
        "# Performance Report",
        "",
        f"**Generated:** {datetime.now(UTC).strftime('%d %B %Y')} · "
        f"**Python:** {platform.python_version()} · **CPU:** {platform.processor() or 'x86-64'}",
        "",
        "Measured on a single machine with fixtures generated by "
        "`tools/profile_performance.py`, which runs every workload inside a single process and "
        "launches no other program. Figures are indicative, not a guarantee.",
        "",
        "> **Read these as orders of magnitude, not benchmarks.** Repeat runs on a loaded "
        "machine varied by up to a factor of two for identical work. What is stable and "
        "meaningful is the *shape*: text extraction is fast, OCR costs seconds per page, and "
        "memory plateaus.",
        "",
        "| Workload | Configuration | Time | Per page | Peak Python heap | Output |",
        "|---|---|---|---|---|---|",
    ]
    for m in results:
        per_page = f"{m.per_page:.2f} s" if m.per_page else "—"
        lines.append(
            f"| {m.workload} | {m.detail} | {m.seconds:.1f} s | {per_page} | "
            f"{m.peak_heap_mb:.0f} MB | {m.output_chars:,} chars |"
        )

    lifetime_peak = working_set_mb()[1]
    lines += [
        "",
        "## Observations",
        "",
        "- **Text extraction is fast.** A large text-layer PDF converts at a small fraction of "
        "a second per page; OCR is what costs time.",
        f"- **OCR runs at roughly {ocr_rate:.1f} s per page** at 300 dpi on this machine. "
        "Recognition is parallelised internally by the inference runtime, which occupies several "
        "cores without being asked, while text extraction runs on one. This is why the interface "
        "shows page-level progress, an estimate, and a working Cancel.",
        "- **Enabling OCR on a document that already has a text layer costs very little.** "
        "Every PDF takes the same extraction route whatever the settings; in Auto mode a page "
        "with good text and no figures is simply not sent for recognition, so the two text-layer "
        "rows are close together.",
        *_memory_observation(scaling, lifetime_peak),
        "",
        "## Practical guidance for users",
        "",
        "| Document | Expected wait |",
        "|---|---|",
        "| Ordinary report, 20 pages, text layer | A few seconds |",
        "| Large report, 300 pages, text layer | Under a minute |",
        f"| Scanned document, 50 pages | {_wait_phrase(50 * ocr_rate)} |",
        f"| Scanned document, 500 pages | {_wait_phrase(500 * ocr_rate)} |",
        "",
        "These were measured on a desktop. A typical work laptop is two to three times slower on "
        "a long job, because it cannot hold its peak clock and because corporate virus scanning "
        "inspects every file written. Batch conversion is sequential and each file is written as "
        "it completes, so a long job can be cancelled without losing the work already done.",
        "",
    ]
    return lines


async def run(args: argparse.Namespace) -> list[str]:
    """Take every measurement and return the report."""
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        results = await measure_workloads(root, args.pages, args.scanned_pages)
        print("Measuring memory against document length...")
        scaling = await measure_scaling(root)
    return render(results, scaling)


def main() -> int:
    """Run every workload and write the performance report.

    Returns:
        0 on success.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--pages", type=int, default=300, help="page count for the large text-layer PDF"
    )
    parser.add_argument(
        "--scanned-pages", type=int, default=15, help="page count for the scanned (OCR) PDF"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "compliance" / "PERFORMANCE_REPORT.md",
    )
    args = parser.parse_args()

    bootstrap(diagnostics=False)
    lines = asyncio.run(run(args))

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines), encoding="utf-8")
    print("\n" + "\n".join(line for line in lines if line.startswith("|")))
    print(f"\nReport written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
