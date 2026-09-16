r"""Headless engine checker — Phase 2 validation tool.

Runs the conversion engine over a file or folder so conversion quality can be judged on real
documents before the GUI and installer exist. This is a development tool, not the product.

Usage (from the project root):

    python tools\\convert_folder.py <input> <output_folder> [options]

    <input>          a file, or a folder (searched recursively)
    <output_folder>  where the .md files are written

Options:
    --no-ocr         disable OCR entirely
    --force-ocr      OCR every page, ignoring the text layer
    --no-tables      disable table-structure recognition
    --no-mark        do not label OCR-extracted content
    --quiet          summary only

Examples:
    python tools\\convert_folder.py "C:\\Docs" "C:\\Converted"
    python tools\\convert_folder.py report.pdf out --force-ocr
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from markitdown_gui.engine import bootstrap
from markitdown_gui.engine.converter import (
    IMAGE_EXTENSIONS,
    ConversionResult,
    Converter,
    OcrOptions,
    write_output,
)
from markitdown_gui.engine.errors import ConversionError

KNOWN_EXTENSIONS = {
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
    ".json",
    ".txt",
    ".md",
    ".zip",
} | IMAGE_EXTENSIONS


def collect(target: Path) -> list[Path]:
    """Return the convertible files in *target*, which may be a file or a folder."""
    if target.is_file():
        return [target]
    return sorted(
        p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in KNOWN_EXTENSIONS
    )


def _summarise(result: ConversionResult, elapsed: float) -> str:
    """Describe one conversion outcome in a single line.

    Args:
        result: The conversion outcome.
        elapsed: Time the conversion took, in seconds.

    Returns:
        A pipe-separated summary of size, duration and what recognition contributed.
    """
    parts = [f"{len(result.markdown):,} chars", f"{elapsed:.1f}s"]
    if result.pages_total:
        parts.append(f"{result.pages_total}p")
    if result.pages_ocred:
        parts.append(f"OCR {result.pages_ocred}p")
    if result.figures_ocred:
        parts.append(f"OCR {result.figures_ocred} fig")
    if result.tables_recognised:
        parts.append(f"{result.tables_recognised} table")
    if result.images_exported:
        parts.append(f"{result.images_exported} image(s) exported")
    return " | ".join(parts)


def main() -> int:
    """Convert the requested files and report the outcome.

    Returns:
        0 if every file converted, 1 if any failed, 2 if the input does not exist.
    """
    parser = argparse.ArgumentParser(description="MarkItDown GUI engine checker")
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--no-ocr", action="store_true")
    parser.add_argument("--force-ocr", action="store_true")
    parser.add_argument("--no-tables", action="store_true")
    parser.add_argument("--no-mark", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    if not args.input.exists():
        print(f"Input not found: {args.input}")
        return 2

    # Diagnostics off, exactly as in the product (Requirement A3).
    bootstrap(diagnostics=False)

    options = OcrOptions(
        enabled=not args.no_ocr,
        mode="force" if args.force_ocr else "auto",
        mark=not args.no_mark,
        tables=not args.no_tables,
    )

    files = collect(args.input)
    if not files:
        print("No convertible files found.")
        return 1

    print(f"Engine check — {len(files)} file(s)")
    print(
        f"OCR: {'off' if args.no_ocr else options.mode} | "
        f"tables: {'off' if args.no_tables else 'on'} | "
        f"marking: {'off' if args.no_mark else 'on'}"
    )
    print("-" * 72)

    converter = Converter(ocr=options)
    succeeded = failed = 0
    started = time.time()

    for path in files:
        t0 = time.time()
        try:
            result = converter.convert_file(path)
            written = write_output(result.markdown, path, args.output)
            succeeded += 1
            if not args.quiet:
                print(f"  OK    {path.name}")
                summary = _summarise(result, time.time() - t0)
                print(f"        {summary} -> {written.name if written else 'skipped'}")
        except ConversionError as exc:
            failed += 1
            print(f"  FAIL  {path.name}")
            print(f"        {exc.user_message()}")
        except Exception as exc:  # noqa: BLE001  (a development tool reports anything)
            failed += 1
            print(f"  ERROR {path.name}")
            print(f"        {type(exc).__name__}: {exc}")

    print("-" * 72)
    print(f"{succeeded} succeeded, {failed} failed in {time.time() - started:.1f}s")
    print(f"Output: {args.output.resolve()}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
