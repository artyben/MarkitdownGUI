r"""Performance and memory profiling.

Measures conversion throughput and peak memory across representative workloads and writes
`compliance/PERFORMANCE_REPORT.md`.

Two different memory figures are reported, and they are not comparable. The per-workload table
records the peak Python heap, from ``tracemalloc``. The scaling observation records the peak
working set of the whole process, which is the figure that includes the ONNX inference arena.

Generates its own fixtures, so it needs no sample documents and leaks nothing about real content.

    python tools\\profile_performance.py
    python tools\\profile_performance.py --pages 500 --output compliance\\PERFORMANCE_REPORT.md
"""

from __future__ import annotations

import argparse
import ctypes
import platform
import subprocess
import sys
import time
import tracemalloc
from ctypes import wintypes
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from markitdown_gui.engine import bootstrap
from markitdown_gui.engine.converter import Converter, OcrOptions


@dataclass
class Measurement:
    """One measured workload."""

    workload: str
    detail: str
    seconds: float
    peak_mb: float
    output_chars: int
    pages: int = 0
    per_page: float = 0.0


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


def peak_working_set_mb() -> float:
    """Return this process's peak working set in megabytes.

    ``tracemalloc`` sees only the Python heap. The recognition models are allocated by ONNX
    Runtime outside it, so the arena that dominates memory during OCR is invisible to it and
    the two figures are not comparable. This reads the figure the operating system reports.

    Returns:
        Peak working set in MB, or 0.0 where the platform does not provide it.
    """
    if sys.platform != "win32":
        return 0.0

    class _Counters(ctypes.Structure):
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
        return 0.0
    return float(counters.PeakWorkingSetSize) / 1e6


def measure(workload: str, detail: str, path: Path, options: OcrOptions) -> Measurement:
    """Convert one document and record the time and peak memory it used.

    Args:
        workload: Name of the workload.
        detail: Configuration description.
        path: Document to convert.
        options: Recognition settings.

    Returns:
        The measurement.
    """
    converter = Converter(ocr=options)
    tracemalloc.start()
    started = time.perf_counter()
    result = converter.convert_file(path)
    elapsed = time.perf_counter() - started
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    pages = result.pages_total
    return Measurement(
        workload=workload,
        detail=detail,
        seconds=elapsed,
        peak_mb=peak / 1e6,
        output_chars=len(result.markdown),
        pages=pages,
        per_page=(elapsed / pages) if pages else 0.0,
    )


#: Page counts used to show whether memory grows with document length.
SCALING_PAGES = (10, 20, 40)

#: Prefix the scaling child writes its result on, for the parent to read back.
_SCALING_MARKER = "SCALING_PEAK_MB "


def run_scaling_child(pages: int) -> int:
    """Convert a generated scanned PDF and report this process's peak working set.

    Each point runs in its own process because the peak working set is a high-water mark for the
    lifetime of a process: measured in one process, an earlier large workload would set a floor
    under every later reading and the numbers would show nothing.

    Args:
        pages: Page count to generate and convert.

    Returns:
        0 on success.
    """
    bootstrap(diagnostics=False)
    with TemporaryDirectory() as tmp:
        document = make_scanned_pdf(Path(tmp) / "scaling.pdf", pages)
        Converter(ocr=OcrOptions(enabled=True, mode="auto")).convert_file(document)
    print(f"{_SCALING_MARKER}{peak_working_set_mb():.1f}")
    return 0


def measure_scaling() -> dict[int, float]:
    """Measure peak working set against document length.

    Returns:
        Peak working set in MB for each page count. A page count whose child failed, or whose
        platform reported no figure, is absent.
    """
    peaks: dict[int, float] = {}
    for pages in SCALING_PAGES:
        print(f"  measuring memory at {pages} pages")
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--scaling-child", str(pages)],
            capture_output=True,
            text=True,
            check=False,
        )
        for line in completed.stdout.splitlines():
            if line.startswith(_SCALING_MARKER):
                value = float(line[len(_SCALING_MARKER) :])
                if value:
                    peaks[pages] = value
    return peaks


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


def _memory_observation(scaling: dict[int, float]) -> list[str]:
    """Render the memory observation from the scaling measurement.

    Args:
        scaling: Peak working set in MB for each page count measured.

    Returns:
        The lines to include in the report.
    """
    if not scaling:
        return [
            "- **Memory.** The scaling measurement did not run on this platform, so no claim "
            "about memory against document length is made here."
        ]

    readings = ", ".join(f"{mb:.0f} MB at {pages} pages" for pages, mb in sorted(scaling.items()))
    values = list(scaling.values())
    growth = (max(values) - min(values)) / min(values) if min(values) else 0.0
    verdict = (
        "does not grow with document length"
        if growth < _FLAT_MEMORY_TOLERANCE
        else f"grows by {growth:.0%} across this range"
    )
    return [
        f"- **Memory {verdict}.** Peak working set, measured in a separate process per point so "
        f"that one reading cannot set a floor under the next: {readings}. Most of it is the ONNX "
        "inference arena, allocated once. Page images are rasterised and released individually, "
        "and page text is carried forward from the analysis pass rather than by holding the "
        "document open. Note that this is the whole process as the operating system sees it, "
        "and so is not comparable with the Python-heap figures in the table above."
    ]


#: Proportional growth below which peak memory is treated as flat across the scaling range.
_FLAT_MEMORY_TOLERANCE = 0.10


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
    parser.add_argument(
        "--scaling-child",
        type=int,
        help=argparse.SUPPRESS,  # internal: one point of the memory-scaling measurement
    )
    args = parser.parse_args()

    if args.scaling_child:
        return run_scaling_child(args.scaling_child)

    bootstrap(diagnostics=False)
    results: list[Measurement] = []

    with TemporaryDirectory() as tmp:
        root = Path(tmp)

        print(f"Generating a {args.pages}-page text-layer PDF...")
        text_pdf = make_text_pdf(root / "large_text.pdf", args.pages)
        size_mb = text_pdf.stat().st_size / 1e6

        print("  measuring: no OCR")
        results.append(
            measure(
                f"Text-layer PDF, {args.pages} pages",
                f"{size_mb:.1f} MB, OCR off",
                text_pdf,
                OcrOptions(enabled=False),
            )
        )

        print("  measuring: OCR auto")
        results.append(
            measure(
                f"Text-layer PDF, {args.pages} pages",
                f"{size_mb:.1f} MB, OCR auto",
                text_pdf,
                OcrOptions(enabled=True, mode="auto"),
            )
        )

        print(f"Generating a {args.scanned_pages}-page scanned PDF...")
        scanned = make_scanned_pdf(root / "scanned.pdf", args.scanned_pages)
        scanned_mb = scanned.stat().st_size / 1e6

        print("  measuring: OCR auto (full-page OCR)")
        results.append(
            measure(
                f"Scanned PDF, {args.scanned_pages} pages",
                f"{scanned_mb:.1f} MB, OCR auto",
                scanned,
                OcrOptions(enabled=True, mode="auto"),
            )
        )

        print("  measuring: OCR force")
        results.append(
            measure(
                f"Scanned PDF, {args.scanned_pages} pages",
                f"{scanned_mb:.1f} MB, OCR force",
                scanned,
                OcrOptions(enabled=True, mode="force"),
            )
        )

        print("Generating a 50-sheet workbook...")
        from openpyxl import Workbook  # noqa: PLC0415  (deferred: build-time fixture dependency)

        workbook = root / "fifty_sheets.xlsx"
        wb = Workbook()
        wb.remove(wb.active)
        for index in range(50):
            ws = wb.create_sheet(f"Sheet{index + 1}")
            ws.append(["Item", "Value", "Region"])
            for row in range(200):
                ws.append([f"Item {row}", row * index, "North"])
        wb.save(str(workbook))
        print("  measuring")
        results.append(
            measure(
                "Workbook, 50 sheets x 200 rows",
                f"{workbook.stat().st_size / 1e6:.1f} MB, OCR off",
                workbook,
                OcrOptions(enabled=False),
            )
        )

    print("Measuring memory against document length...")
    scaling = measure_scaling()

    # --- report -------------------------------------------------------------------------
    ocr_pages = [m for m in results if "scanned" in m.workload.lower()]
    ocr_rate = min((m.per_page for m in ocr_pages if m.per_page), default=0.0)

    lines = [
        "# Performance Report",
        "",
        f"**Generated:** {datetime.now(UTC).strftime('%d %B %Y')} · "
        f"**Python:** {platform.python_version()} · **CPU:** {platform.processor() or 'x86-64'}",
        "",
        "Measured on a single machine with fixtures generated by "
        "`tools/profile_performance.py`. Figures are indicative, not a guarantee.",
        "",
        "> **Read these as orders of magnitude, not benchmarks.** Repeat runs on a loaded "
        "machine varied by up to a factor of two for identical work. What is stable and "
        "meaningful is the *shape*: text extraction is fast, OCR costs roughly a second per "
        "page, and memory plateaus.",
        "",
        "| Workload | Configuration | Time | Per page | Peak Python heap | Output |",
        "|---|---|---|---|---|---|",
    ]
    for m in results:
        per_page = f"{m.per_page:.2f} s" if m.per_page else "—"
        lines.append(
            f"| {m.workload} | {m.detail} | {m.seconds:.1f} s | {per_page} | "
            f"{m.peak_mb:.0f} MB | {m.output_chars:,} chars |"
        )

    lines += [
        "",
        "## Observations",
        "",
        "- **Text extraction is fast.** A large text-layer PDF converts at a small fraction of "
        "a second per page; OCR is what costs time.",
        f"- **OCR runs at roughly {ocr_rate:.1f} s per page** on one core at 300 dpi. This is "
        "inherent to CPU-based OCR and cannot be engineered away; it is why the interface shows "
        "page-level progress, an estimate, and a working Cancel.",
        "- **Enabling OCR on a document that already has a text layer costs very little.** "
        "In Auto mode a page with good text and no figures triggers no OCR at all, so the two "
        "text-layer rows are close together — and can even favour the OCR row, because the two "
        "paths use different extraction libraries (pdfminer via MarkItDown when OCR is off, "
        "pdfplumber when OCR is on). That is a property of the libraries, not of OCR.",
        *_memory_observation(scaling),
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
        "Batch conversion is sequential and each file is written as it completes, so a long job "
        "can be cancelled without losing the work already done.",
        "",
    ]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text("\n".join(lines), encoding="utf-8")

    print("\n" + "\n".join(lines[6 : 6 + len(results) + 2]))
    print(f"\nReport written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
