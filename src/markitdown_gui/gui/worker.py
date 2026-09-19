"""Background conversion of a queue of files, and background analysis of them.

Tk is not thread-safe, so the worker touches no widget. It posts events to a queue that the
interface drains on its own thread.

Each file is converted and written independently, in queue order. A cancellation therefore
discards only the file in progress and those not yet started: every completed output is already
on disk and is kept.
"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from ..engine import advisor
from ..engine import estimate as estimate_mod
from ..engine.converter import (
    CollisionPolicy,
    Converter,
    OcrOptions,
    OutputOptions,
    write_output,
)
from ..engine.errors import CancelledError, ConversionError
from ..engine.images import ImageOptions
from ..engine.wakefulness import keep_awake
from .models import (
    AnalysisFinished,
    AnalysisProgress,
    BatchFinished,
    ConversionEvent,
    FileCancelled,
    FileConverted,
    FileFailed,
    FileProgress,
    FileStarted,
    QueueItem,
)


@dataclass(frozen=True)
class _Assignment:
    """One file's place in the batch."""

    item: QueueItem
    #: Index of the file in the full queue, including files that will not be converted.
    index: int
    #: Zero-based position among the files that will be converted.
    position: int
    #: Number of files that will be converted.
    total: int


@dataclass(frozen=True)
class ConversionJob:
    """Where a batch writes, and every setting it runs under.

    Gathered into one value so that adding a setting does not widen the signature of every
    method that carries it from the interface to the engine.
    """

    #: Folder the output is written to.
    output_dir: Path
    #: Recognition settings.
    ocr: OcrOptions
    #: Image handling settings.
    images: ImageOptions
    #: Settings shaping the Markdown produced.
    output: OutputOptions
    #: Policy for an output file that already exists.
    collision: CollisionPolicy


class ConversionWorker:
    """Runs a batch conversion on a background thread."""

    def __init__(self, events: queue.Queue[ConversionEvent]) -> None:
        """Construct the worker.

        Args:
            events: Queue the worker posts progress and results to.
        """
        self._events = events
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """Return whether a conversion is currently in progress."""
        return self._thread is not None and self._thread.is_alive()

    @property
    def cancel_event(self) -> threading.Event:
        """Return the event that stops the conversion when set."""
        return self._cancel

    def start(self, items: list[QueueItem], job: ConversionJob) -> None:
        """Begin converting *items* on a background thread.

        Args:
            items: The whole queue. Items that are not convertible are skipped.
            job: Where to write, and every setting the conversion runs under.
        """
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, args=(list(items), job), daemon=True)
        self._thread.start()

    def request_cancel(self) -> None:
        """Ask the conversion to stop at the next opportunity."""
        self._cancel.set()

    def join(self, timeout: float) -> None:
        """Wait for the conversion to finish.

        Args:
            timeout: Longest time to wait, in seconds.
        """
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _run(self, items: list[QueueItem], job: ConversionJob) -> None:
        """Convert every convertible item, posting one event per state change.

        Held inside :func:`keep_awake` because a batch may run for hours unattended, and a
        machine that suspends halfway through finishes the run whenever it is next woken.
        """
        with keep_awake():
            self._run_batch(items, job)

    def _run_batch(self, items: list[QueueItem], job: ConversionJob) -> None:
        """Convert every convertible item."""
        converter = Converter(ocr=job.ocr, images=job.images, output=job.output)
        completed = 0
        failed = 0
        indices = [index for index, item in enumerate(items) if item.convertible]
        total = len(indices)

        for position, index in enumerate(indices):
            if self._cancel.is_set():
                self._events.put(FileCancelled(index=index))
                continue

            self._events.put(FileStarted(index=index, position=position, total=total))
            assignment = _Assignment(item=items[index], index=index, position=position, total=total)
            outcome = self._convert_one(converter, assignment, job)
            if isinstance(outcome, FileConverted):
                completed += 1
            elif isinstance(outcome, FileFailed):
                failed += 1
            self._events.put(outcome)

        self._events.put(
            BatchFinished(
                completed=completed,
                failed=failed,
                total=total,
                cancelled=self._cancel.is_set(),
            )
        )

    def _convert_one(
        self,
        converter: Converter,
        assignment: _Assignment,
        job: ConversionJob,
    ) -> FileConverted | FileFailed | FileCancelled:
        """Convert a single file and return the event describing the outcome.

        Args:
            converter: Converter to use, shared across the batch.
            assignment: The file and its position in the batch.
            job: Where to write, and the settings the conversion runs under.

        Returns:
            The event describing what happened to this file.
        """
        index = assignment.index

        # Predicted at the reference rates, not the calibrated ones, so that comparing it with
        # the real duration measures the machine rather than the correction already applied.
        try:
            predicted = estimate_mod.estimate_file(
                assignment.item.path, job.ocr, job.images
            ).seconds
        except Exception:  # noqa: BLE001  (contained: a failed estimate must not stop a file)
            predicted = 0.0
        started = time.perf_counter()

        def report(stage: str, current: int, page_total: int) -> None:
            self._events.put(
                FileProgress(index=index, stage=stage, current=current, total=page_total)
            )

        try:
            result = converter.convert_file(
                assignment.item.path,
                progress=report,
                cancel=self._cancel,
                output_dir=job.output_dir,
            )
            written = write_output(
                result.markdown,
                assignment.item.path,
                job.output_dir,
                collision=job.collision,
            )
        except CancelledError:
            return FileCancelled(index=index)
        except ConversionError as exc:
            return FileFailed(
                index=index,
                message=exc.user_message(),
                position=assignment.position + 1,
                total=assignment.total,
            )
        except Exception:  # noqa: BLE001  (contained: one file must not stop the batch)
            return FileFailed(
                index=index,
                message="An unexpected error occurred while converting this file.",
                position=assignment.position + 1,
                total=assignment.total,
            )

        return FileConverted(
            index=index,
            markdown=result.markdown,
            output=written,
            notes=list(result.notes),
            position=assignment.position + 1,
            total=assignment.total,
            seconds=time.perf_counter() - started,
            predicted_seconds=predicted,
            used_ocr=result.used_ocr,
        )


class AnalysisWorker:
    """Runs a document analysis on a background thread.

    Analysis is a separate worker from conversion rather than a mode of it, because the two
    never run together — the interface's state machine forbids it — and merging them would put
    two unrelated jobs behind one set of flags. It posts to the same event queue and is
    cancelled the same way, so the interface treats both alike.
    """

    def __init__(self, events: queue.Queue[ConversionEvent]) -> None:
        """Construct the worker.

        Args:
            events: Queue the worker posts progress and results to.
        """
        self._events = events
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """Return whether an analysis is currently in progress."""
        return self._thread is not None and self._thread.is_alive()

    def start(self, paths: list[Path], options: advisor.AnalysisOptions) -> None:
        """Begin examining *paths* on a background thread.

        Args:
            paths: Documents to examine, in order.
            options: How to run the analysis.
        """
        self._cancel.clear()
        self._thread = threading.Thread(target=self._run, args=(list(paths), options), daemon=True)
        self._thread.start()

    def request_cancel(self) -> None:
        """Ask the analysis to stop at the next document boundary."""
        self._cancel.set()

    def join(self, timeout: float) -> None:
        """Wait for the analysis to finish.

        Args:
            timeout: Longest time to wait, in seconds.
        """
        if self._thread is not None:
            self._thread.join(timeout=timeout)

    def _run(self, paths: list[Path], options: advisor.AnalysisOptions) -> None:
        """Examine every document, posting progress and then the result."""

        def report(completed: int, total: int) -> None:
            name = paths[completed - 1].name if completed <= len(paths) else ""
            self._events.put(AnalysisProgress(completed=completed, total=total, name=name))

        try:
            advices = advisor.advise_all(
                paths,
                options,
                should_continue=lambda: not self._cancel.is_set(),
                on_progress=report,
            )
        except Exception:  # noqa: BLE001  (contained: a failed analysis must not kill the thread)
            self._events.put(AnalysisFinished(advices=[], combined=None, cancelled=False))
            return

        self._events.put(
            AnalysisFinished(
                advices=advices,
                combined=advisor.combine(advices),
                cancelled=self._cancel.is_set(),
            )
        )
