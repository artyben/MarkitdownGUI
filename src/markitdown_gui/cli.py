"""Headless conversion, for use from a script or a scheduled pipeline.

The application is a desktop program, and until now that was the only way to drive it: a person
selecting files and pressing Convert. That rules out the use it is otherwise well suited to —
a load step in a document pipeline, converting a library overnight — because nothing can invoke
it.

This adds an entry point, not a capability. Conversion runs through the same engine, under the
same converter allow-list, the same network egress guard and the same logging policy as the
interface. Nothing here can convert a document the interface could not, or write anywhere the
interface would not.

    MarkItDownGUI.exe --convert <input> --output <folder> [options]
    MarkItDownGUI.exe --analyse <input> [--report <file.json>]

On the distinction from logging: this prints filenames and progress to the console, as the
interface shows them on screen. Constraint A3 governs what is written to a log file, which is
unchanged. A caller redirecting console output to a file is making that choice for themselves,
as they would with any command-line program.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .engine import advisor, bootstrap
from .engine import estimate as estimate_mod
from .engine.assembly import merge_documents, write_parts
from .engine.converter import (
    CollisionPolicy,
    ConversionResult,
    Converter,
    OcrOptions,
    OutputOptions,
    write_output,
)
from .engine.errors import ConversionError
from .engine.images import ImageOptions
from .engine.wakefulness import keep_awake

#: Exit codes. A pipeline distinguishes "nothing converted" from "some failed".
EXIT_OK = 0
EXIT_SOME_FAILED = 1
EXIT_USAGE = 2
EXIT_NOTHING_TO_DO = 3


@dataclass
class FileOutcome:
    """What happened to one file, in a form a pipeline can read."""

    source: str
    ok: bool
    output: str = ""
    seconds: float = 0.0
    pages: int = 0
    pages_recognised: int = 0
    pages_without_text: int = 0
    tables_recognised: int = 0
    figures_exported: int = 0
    skipped: bool = False
    error: str = ""
    error_kind: str = ""
    notes: list[str] = field(default_factory=list)


@dataclass
class RunReport:
    """The result of one headless run."""

    settings: dict[str, object] = field(default_factory=dict)
    #: What analysis found, when ``--auto-settings`` was used. Recorded so that a run whose
    #: settings were chosen for it can still be reproduced and explained afterwards.
    analysis: list[dict[str, object]] = field(default_factory=list)
    files: list[FileOutcome] = field(default_factory=list)
    converted: int = 0
    failed: int = 0
    skipped: int = 0
    pages: int = 0
    pages_without_text: int = 0
    seconds: float = 0.0


def _build_parser() -> argparse.ArgumentParser:
    """Return the command line, which mirrors the interface's options exactly."""
    parser = argparse.ArgumentParser(
        prog="MarkItDownGUI",
        description="Convert documents to Markdown without the interface.",
    )
    parser.add_argument("--convert", metavar="PATH", help="file or folder to convert")
    parser.add_argument(
        "--analyse",
        metavar="PATH",
        help="examine a file or folder and report the settings it suggests, converting nothing",
    )
    parser.add_argument("--output", metavar="FOLDER", help="folder to write Markdown into")
    parser.add_argument("--no-recursive", action="store_true", help="do not search sub-folders")
    parser.add_argument(
        "--auto-settings",
        action="store_true",
        help="analyse before converting and use the settings suggested",
    )
    parser.add_argument(
        "--no-text-layer-check",
        action="store_true",
        help="skip the recognition check that judges whether an existing text layer is sound",
    )

    recognition = parser.add_argument_group("recognition")
    recognition.add_argument("--no-ocr", action="store_true", help="disable recognition")
    recognition.add_argument(
        "--force-ocr", action="store_true", help="recognise every page, ignoring the text layer"
    )
    recognition.add_argument("--no-tables", action="store_true", help="disable table recognition")
    recognition.add_argument("--no-mark", action="store_true", help="do not label recognised text")

    images = parser.add_argument_group("images")
    images.add_argument(
        "--images",
        choices=("placeholder", "inline", "export"),
        default="placeholder",
        help="how images are handled (default: placeholder)",
    )
    images.add_argument(
        "--export-pages", action="store_true", help="also export whole scanned pages"
    )
    images.add_argument(
        "--export-diagrams", action="store_true", help="also detect and export vector diagrams"
    )

    shaping = parser.add_argument_group("output shaping")
    shaping.add_argument("--page-markers", action="store_true", help="mark where each page begins")
    shaping.add_argument(
        "--infer-headings", action="store_true", help="promote numbered sections to headings"
    )
    shaping.add_argument(
        "--front-matter", action="store_true", help="record source and settings in the output"
    )
    shaping.add_argument(
        "--split-pages",
        type=int,
        default=0,
        metavar="N",
        help="write each document as parts of N pages, with an index",
    )
    shaping.add_argument(
        "--merge",
        metavar="NAME",
        help="combine every document into one file of this name",
    )

    run = parser.add_argument_group("run")
    run.add_argument(
        "--collision",
        choices=("rename", "overwrite", "skip"),
        default="rename",
        help="what to do when the output file exists (default: rename)",
    )
    run.add_argument(
        "--resume",
        action="store_true",
        help="skip files whose output already exists, to continue an interrupted run",
    )
    run.add_argument("--report", metavar="FILE", help="write a JSON report of the run")
    run.add_argument("--quiet", action="store_true", help="print only the summary")
    return parser


def _options_from(arguments: argparse.Namespace) -> tuple[OcrOptions, ImageOptions, OutputOptions]:
    """Translate the command line into engine settings."""
    ocr = OcrOptions(
        enabled=not arguments.no_ocr,
        mode="force" if arguments.force_ocr else "auto",
        tables=not arguments.no_tables,
        mark=not arguments.no_mark,
    )
    images = ImageOptions(
        mode=arguments.images,
        export_pages=arguments.export_pages,
        export_diagrams=arguments.export_diagrams,
    )
    output = OutputOptions(
        page_anchors=arguments.page_markers or arguments.split_pages > 0,
        infer_headings=arguments.infer_headings,
        front_matter=arguments.front_matter,
    )
    return ocr, images, output


def _settings_record(
    ocr: OcrOptions, images: ImageOptions, output: OutputOptions
) -> dict[str, object]:
    """Return the settings used, for the report.

    A run that cannot say what settings produced it cannot be reproduced.
    """
    return {
        "recognition": "off" if not ocr.enabled else ocr.mode,
        "tables": ocr.tables,
        "marking": ocr.mark,
        "images": images.mode,
        "export_pages": images.export_pages,
        "export_diagrams": images.export_diagrams,
        "page_markers": output.page_anchors,
        "infer_headings": output.infer_headings,
        "front_matter": output.front_matter,
    }


def _record(
    source: Path, result: ConversionResult, written: Path | None, seconds: float
) -> FileOutcome:
    """Build the outcome record for a converted file."""
    return FileOutcome(
        source=str(source),
        ok=True,
        output=str(written) if written else "",
        seconds=round(seconds, 2),
        pages=result.pages_total,
        pages_recognised=result.pages_ocred,
        pages_without_text=result.pages_without_text,
        tables_recognised=result.tables_recognised,
        figures_exported=result.images_exported,
        skipped=written is None,
        notes=list(result.notes),
    )


def _convert_one(
    converter: Converter,
    source: Path,
    destination: Path,
    collision: CollisionPolicy,
) -> FileOutcome:
    """Convert one file, returning its outcome rather than raising."""
    started = time.perf_counter()
    try:
        result = converter.convert_file(source, output_dir=destination)
        written = write_output(result.markdown, source, destination, collision=collision)
    except ConversionError as exc:
        return FileOutcome(
            source=str(source),
            ok=False,
            seconds=round(time.perf_counter() - started, 2),
            error=exc.user_message(),
            error_kind=type(exc).__name__,
        )
    except Exception as exc:  # noqa: BLE001  (one file must not stop the run)
        return FileOutcome(
            source=str(source),
            ok=False,
            seconds=round(time.perf_counter() - started, 2),
            error="An unexpected error occurred while converting this file.",
            error_kind=type(exc).__name__,
        )
    return _record(source, result, written, time.perf_counter() - started)


def _already_done(source: Path, destination: Path) -> bool:
    """Return whether this file's output is already present."""
    return (destination / f"{source.stem}.md").is_file()


@dataclass(frozen=True)
class _Run:
    """Everything one headless run needs, gathered so signatures stay narrow."""

    converter: Converter
    destination: Path
    collision: CollisionPolicy
    arguments: argparse.Namespace


def _convert_all(run_settings: _Run, files: list[Path], report: RunReport) -> list[tuple[str, str]]:
    """Convert every file, recording each outcome on *report*.

    Args:
        run_settings: Converter, destination and options for the run.
        files: Files to convert, in order.
        report: Report to accumulate into.

    Returns:
        The converted documents, for combining, when that was asked for. Empty otherwise.
    """
    converter = run_settings.converter
    destination = run_settings.destination
    collision = run_settings.collision
    arguments = run_settings.arguments
    merged: list[tuple[str, str]] = []
    for position, source in enumerate(files, start=1):
        if arguments.resume and _already_done(source, destination):
            if not arguments.quiet:
                print(f"[{position}/{len(files)}] {source.name}: already converted")
            report.files.append(
                FileOutcome(source=str(source), ok=True, skipped=True, notes=["resumed"])
            )
            continue

        if not arguments.quiet:
            print(f"[{position}/{len(files)}] {source.name}", flush=True)

        outcome = _convert_one(converter, source, destination, collision)
        report.files.append(outcome)

        if not outcome.ok:
            report.failed += 1
            print(f"    failed: {outcome.error}", file=sys.stderr)
            continue

        report.converted += 1
        report.pages += outcome.pages
        report.pages_without_text += outcome.pages_without_text
        if outcome.output:
            written = Path(outcome.output).read_text(encoding="utf-8")
            if arguments.merge:
                merged.append((source.name, written))
            if arguments.split_pages > 0:
                parts = write_parts(written, source, destination, arguments.split_pages)
                outcome.notes.append(f"written as {len(parts)} parts")
        if not arguments.quiet:
            _print_file_summary(outcome)
    return merged


# --- analysis ------------------------------------------------------------------------------


def _advice_record(advice: advisor.Advice) -> dict[str, object]:
    """Return one piece of advice in a form a pipeline can read.

    Names the document by its path, as every other entry in the report does, and carries no
    content from inside it.
    """
    return {
        "source": str(advice.path),
        "ok": advice.ok,
        "error": advice.error,
        "profile": advice.profile,
        "profile_name": advice.profile_name,
        "pages_total": advice.pages_total,
        "pages_sampled": advice.pages_sampled,
        "estimate_seconds": round(advice.estimate_seconds, 1),
        "estimate_seconds_current": round(advice.estimate_seconds_current, 1),
        "findings": [
            {"severity": finding.severity, "message": finding.message}
            for finding in advice.findings
        ],
        "recommended": _settings_record(
            advice.recommended.ocr, advice.recommended.images, advice.recommended.output
        ),
    }


def _analysis_options(arguments: argparse.Namespace) -> advisor.AnalysisOptions:
    """Return the analysis settings implied by the command line."""
    ocr, images, output = _options_from(arguments)
    return advisor.AnalysisOptions(
        current=advisor.Recommendation(ocr=ocr, images=images, output=output),
        check_text_layer=not arguments.no_text_layer_check,
    )


def _analyse(source_root: Path, arguments: argparse.Namespace) -> int:
    """Examine documents and report what settings they suggest, converting nothing.

    Args:
        source_root: File or folder to examine.
        arguments: The parsed command line.

    Returns:
        A process exit code. Analysis succeeding is exit zero whatever it found: the findings
        are the output, not the status.
    """
    scan = estimate_mod.scan(source_root, recursive=not arguments.no_recursive)
    if not scan.files:
        print("Nothing to analyse.", file=sys.stderr)
        for skipped in scan.skipped:
            print(f"  skipped: {skipped.path.name} — {skipped.reason}", file=sys.stderr)
        return EXIT_NOTHING_TO_DO

    bootstrap(diagnostics=False)
    advices = advisor.advise_all(list(scan.files), _analysis_options(arguments))

    for advice in advices:
        print(advisor.describe(advice))
        print()

    combined = advisor.combine(advices)
    if len(advices) > 1:
        print(f"For all {len(advices)} documents: {advisor.summarise(combined)}")
        print()

    if arguments.report:
        report = {
            "analysis": [_advice_record(advice) for advice in advices],
            "combined": _settings_record(combined.ocr, combined.images, combined.output),
        }
        Path(arguments.report).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"Report written to {arguments.report}")
    return EXIT_OK


def _apply_advice(
    files: list[Path], arguments: argparse.Namespace, report: RunReport
) -> tuple[OcrOptions, ImageOptions, OutputOptions]:
    """Analyse the files and return the settings to convert them with.

    Args:
        files: Files about to be converted.
        arguments: The parsed command line, which provides the settings being replaced.
        report: Report to record the advice on, so the run can be explained afterwards.

    Returns:
        The settings analysis recommends for the batch.
    """
    if not arguments.quiet:
        print(f"Analysing {len(files)} files ...", flush=True)

    advices = advisor.advise_all(files, _analysis_options(arguments))
    report.analysis = [_advice_record(advice) for advice in advices]

    combined = advisor.combine(advices)
    if not arguments.quiet:
        for advice in advices:
            print(advisor.describe(advice))
        print()
        print(f"Using: {advisor.summarise(combined)}")
        print()
    return combined.ocr, combined.images, combined.output


def run(argv: list[str] | None = None) -> int:
    """Run a headless conversion, or a headless analysis.

    Args:
        argv: Command-line arguments, excluding the program name. Defaults to ``sys.argv``.

    Returns:
        A process exit code. Zero when every file converted, 1 when any failed, 2 for a usage
        error, 3 when there was nothing to convert. An analysis that ran is always zero,
        whatever it found.
    """
    parser = _build_parser()
    arguments = parser.parse_args(argv)

    if arguments.analyse and arguments.convert:
        parser.error("--analyse and --convert cannot be used together")
    if not arguments.analyse and not arguments.convert:
        parser.error("one of --analyse or --convert is required")

    if arguments.analyse:
        source_root = Path(arguments.analyse)
        if not source_root.exists():
            print(f"No such file or folder: {source_root}", file=sys.stderr)
            return EXIT_USAGE
        return _analyse(source_root, arguments)

    if not arguments.output:
        parser.error("--output is required")

    source_root = Path(arguments.convert)
    destination = Path(arguments.output)
    if not source_root.exists():
        print(f"No such file or folder: {source_root}", file=sys.stderr)
        return EXIT_USAGE

    bootstrap(diagnostics=False)

    scan = estimate_mod.scan(source_root, recursive=not arguments.no_recursive)
    files = list(scan.files)
    if not files:
        print("Nothing to convert.", file=sys.stderr)
        for skipped in scan.skipped:
            print(f"  skipped: {skipped.path.name} — {skipped.reason}", file=sys.stderr)
        return EXIT_NOTHING_TO_DO

    report = RunReport()
    if arguments.auto_settings:
        ocr, images, output = _apply_advice(files, arguments, report)
    else:
        ocr, images, output = _options_from(arguments)
    report.settings = _settings_record(ocr, images, output)
    report.skipped = len(scan.skipped)
    converter = Converter(ocr=ocr, images=images, output=output)
    collision: CollisionPolicy = arguments.collision

    started = time.perf_counter()
    # A scheduled overnight run is the case this entry point exists for, and a machine that
    # suspends halfway through defeats it.
    with keep_awake():
        merged = _convert_all(_Run(converter, destination, collision, arguments), files, report)

    if arguments.merge and merged:
        combined = merge_documents(merged, title=arguments.merge)
        target = destination / f"{arguments.merge}.md"
        target.write_text(combined, encoding="utf-8")
        print(f"Combined {len(merged)} documents into {target.name}")

    report.seconds = round(time.perf_counter() - started, 2)
    _print_summary(report)

    if arguments.report:
        Path(arguments.report).write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
        print(f"Report written to {arguments.report}")

    return EXIT_SOME_FAILED if report.failed else EXIT_OK


def _print_file_summary(outcome: FileOutcome) -> None:
    """Print one file's result."""
    parts = [f"{outcome.pages} pages" if outcome.pages else "converted"]
    if outcome.pages_recognised:
        parts.append(f"{outcome.pages_recognised} recognised")
    if outcome.tables_recognised:
        parts.append(f"{outcome.tables_recognised} tables")
    if outcome.figures_exported:
        parts.append(f"{outcome.figures_exported} figures")
    if outcome.pages_without_text:
        parts.append(f"{outcome.pages_without_text} pages with no text")
    print(f"    {', '.join(parts)} in {outcome.seconds:.1f}s")


def _print_summary(report: RunReport) -> None:
    """Print the run summary, including anything the caller should act on."""
    print()
    print(
        f"Converted {report.converted} of {report.converted + report.failed} files, "
        f"{report.pages:,} pages, in {report.seconds:.0f}s"
    )
    if report.failed:
        print(f"{report.failed} failed")
    if report.skipped:
        print(f"{report.skipped} files skipped as unsupported")
    if report.pages_without_text:
        share = report.pages_without_text / report.pages if report.pages else 0
        remedy = (
            "Enable recognition to recover them."
            if report.settings.get("recognition") == "off"
            else "They appear blank in the source."
        )
        print(
            f"WARNING: {report.pages_without_text:,} pages ({share:.1%}) produced no text. {remedy}"
        )


def main() -> int:
    """Entry point for ``python -m markitdown_gui.cli``."""
    return run()


if __name__ == "__main__":
    sys.exit(main())
