"""Main application window.

The window is a split screen: the file queue on the left, the Markdown preview on the right,
conversion options between them and progress reporting along the bottom. Each region is a panel
in its own module; this module wires them together and applies the events the conversion worker
produces.

Threading: conversion runs on a worker thread that touches no widget. It posts events to a queue
which this module drains on the interface thread.
"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from contextlib import suppress
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..engine import advisor, bootstrap, calibration
from ..engine import estimate as estimate_mod
from ..engine.estimate import format_duration
from .advice_panel import AdvicePanel
from .controls import ControlCallbacks, ControlsPanel
from .models import (
    APP_TITLE,
    AnalysisFinished,
    AnalysisProgress,
    BatchFinished,
    ConversionEvent,
    EstimateReady,
    FileCancelled,
    FileConverted,
    FileFailed,
    FileProgress,
    FileStarted,
    ItemStatus,
    QueueItem,
)
from .preview_panel import PreviewPanel
from .progress import ProgressPanel
from .queue_panel import QueueCallbacks, QueuePanel
from .settings import Settings
from .state import StateMachine, UiState
from .worker import AnalysisWorker, ConversionJob, ConversionWorker

#: Interval, in milliseconds, at which the interface drains the worker's event queue.
_POLL_INTERVAL_MS = 80

#: Longest time, in seconds, to wait for the worker to stop when the window is closed.
_SHUTDOWN_TIMEOUT_SECONDS = 5.0

#: Minimum window size, below which the panels cannot be laid out legibly.
_MIN_WIDTH = 980
_MIN_HEIGHT = 640


class App(ttk.Frame):
    """The application window."""

    def __init__(self, root: tk.Tk) -> None:
        """Construct the window and its panels.

        Args:
            root: The Tk root window.
        """
        super().__init__(root, padding=10)
        self.root = root
        self.settings = Settings.load()
        self.items: list[QueueItem] = []
        self.events: queue.Queue[ConversionEvent] = queue.Queue()
        self.worker = ConversionWorker(self.events)
        self.analyser = AnalysisWorker(self.events)

        self._estimate_sequence = 0
        self._poll_job: str | None = None

        self.pack(fill="both", expand=True)
        self._build_layout()
        self.ui_state = StateMachine(on_change=self._on_state_change)
        self.ui_state.register_lockable(
            *self.controls.lockable_widgets(), *self.queue_panel.lockable_widgets()
        )
        self.ui_state.register_cancel(self.progress.cancel_button)
        self._refresh_output_availability()
        self._poll_events()

    def _build_layout(self) -> None:
        """Create the panels and arrange them."""
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.grid(row=0, column=0, sticky="nsew")

        self.controls = ControlsPanel(
            self,
            self.settings,
            ControlCallbacks(
                on_change=self._on_option_changed,
                on_choose_output=self._choose_output,
                on_convert=self._start_conversion,
                on_analyse=self._start_analysis,
            ),
        )
        self.advice = AdvicePanel(
            self, on_apply=self._apply_recommendation, on_dismiss=self._hide_advice
        )
        self.queue_panel = QueuePanel(
            paned,
            recursive_var=self.controls.recursive_var,
            callbacks=QueueCallbacks(
                on_add_files=self._add_files,
                on_add_folder=self._add_folder,
                on_remove=self._remove_selected,
                on_clear=self._clear,
                on_select=self._on_row_selected,
            ),
        )
        self.preview = PreviewPanel(paned, on_copy_output_path=self._copy_output_path)
        paned.add(self.queue_panel, weight=1)
        paned.add(self.preview, weight=1)

        self.controls.grid(row=1, column=0, sticky="ew", pady=(10, 0))

        self.progress = ProgressPanel(self, on_cancel=self._request_cancel)
        self.progress.grid(row=3, column=0, sticky="ew", pady=(8, 0))

    def _convertible_items(self) -> list[QueueItem]:
        """Return the queued files that will be converted."""
        return [item for item in self.items if item.convertible]

    def _on_option_changed(self) -> None:
        """Apply, save and re-estimate after any option changes."""
        self.controls.sync_dependent_controls(locked=self.ui_state.is_busy)
        self._persist()
        self._recompute_estimate()

    def _persist(self) -> None:
        """Save the current options."""
        self.controls.apply_to(self.settings)
        self.settings.save()

    def _add_files(self) -> None:
        """Prompt for individual files and add them to the queue."""
        paths = filedialog.askopenfilenames(title="Select files to convert")
        if paths:
            self._ingest([Path(path) for path in paths])

    def _add_folder(self) -> None:
        """Prompt for a folder and add its contents to the queue."""
        folder = filedialog.askdirectory(title="Select a folder to convert")
        if folder:
            self._ingest([Path(folder)])

    def _ingest(self, targets: list[Path]) -> None:
        """Scan *targets* and add every file found, convertible or not."""
        result = estimate_mod.scan(targets, recursive=self.controls.recursive_var.get())
        existing = {item.path.resolve() for item in self.items}
        added = 0

        for path in result.files:
            if path.resolve() not in existing:
                self.items.append(QueueItem(path=path))
                added += 1
        for skipped in result.skipped:
            if skipped.path.resolve() not in existing:
                self.items.append(
                    QueueItem(
                        path=skipped.path,
                        status=ItemStatus.SKIPPED,
                        detail=skipped.reason,
                        convertible=False,
                    )
                )
                added += 1

        if added == 0 and result.total:
            messagebox.showinfo(APP_TITLE, "Those files are already in the list.")
        self._refresh_queue()
        self._recompute_estimate()

    def _remove_selected(self) -> None:
        """Remove the selected rows from the queue."""
        selected = set(self.queue_panel.selected_indices())
        self.items = [item for index, item in enumerate(self.items) if index not in selected]
        self._refresh_queue()
        self._recompute_estimate()

    def _clear(self) -> None:
        """Empty the queue and the preview."""
        self.items.clear()
        self.preview.show("")
        self._refresh_queue()
        self._recompute_estimate()

    def _refresh_queue(self) -> None:
        """Rebuild the queue display and the batch bar's visibility."""
        self.queue_panel.refresh(self.items)
        self.progress.set_batch_bar_visible(len(self._convertible_items()) > 1)

    def _on_row_selected(self, index: int) -> None:
        """Show the content, or the reason, for the selected row."""
        if not 0 <= index < len(self.items):
            return
        item = self.items[index]
        if item.markdown:
            self.preview.show(item.markdown)
        elif item.status is ItemStatus.SKIPPED:
            self.preview.show(f"{item.path.name}\n\nThis file will be skipped.\n{item.detail}")
        elif item.status is ItemStatus.FAILED:
            self.preview.show(f"{item.path.name}\n\nConversion failed.\n{item.detail}")

    def _recompute_estimate(self) -> None:
        """Estimate the queued work on a background thread.

        Sampling PDFs takes a moment on a large folder, so the estimate is computed off the
        interface thread and the result discarded if a newer request has been made since.
        """
        files = [item.path for item in self._convertible_items()]
        if not files:
            self.progress.set_estimate("")
            return

        self._estimate_sequence += 1
        sequence = self._estimate_sequence
        ocr = self.controls.ocr_options()
        images = self.controls.image_options()
        self.progress.set_estimate("Estimating…")

        machine = self._calibration()

        def work() -> None:
            try:
                estimate = estimate_mod.estimate_batch(files, ocr, images, machine=machine)
            except Exception:  # noqa: BLE001  (contained: a failed estimate must not crash)
                self.events.put(EstimateReady(sequence=sequence, text=""))
                return
            self.events.put(EstimateReady(sequence=sequence, text=_estimate_text(estimate, files)))

        threading.Thread(target=work, daemon=True).start()

    def _choose_output(self) -> None:
        """Prompt for the output folder."""
        folder = filedialog.askdirectory(title="Select an output folder")
        if folder:
            self.controls.set_output_dir(folder)
            self._persist()
            self._refresh_output_availability()

    def _refresh_output_availability(self) -> None:
        """Enable the copy-path button only when the folder exists."""
        folder = self.controls.output_dir()
        self.preview.set_output_available(bool(folder) and Path(folder).is_dir())

    def _copy_output_path(self) -> bool:
        """Put the output folder's path on the clipboard.

        The clipboard is Tk's own, so this launches nothing. See
        :mod:`markitdown_gui.gui.preview_panel` for why the folder is not opened directly.

        Returns:
            Whether a path was copied. False when no folder is chosen or it no longer exists.
        """
        folder = self.controls.output_dir()
        if not folder or not Path(folder).is_dir():
            return False
        self.root.clipboard_clear()
        self.root.clipboard_append(str(Path(folder)))
        return True

    def _start_conversion(self) -> None:
        """Validate the selection and begin converting."""
        files = self._convertible_items()
        if not files:
            messagebox.showwarning(APP_TITLE, "Add at least one supported file first.")
            return

        output_dir = self.controls.output_dir()
        if not output_dir:
            messagebox.showwarning(APP_TITLE, "Choose an output folder before converting.")
            return
        if not Path(output_dir).is_dir():
            messagebox.showerror(APP_TITLE, "The output folder no longer exists.")
            return

        for item in self.items:
            if item.convertible:
                item.status = ItemStatus.PENDING
                item.detail = ""
                item.output = None
        self._refresh_queue()

        self.ui_state.to_running()
        self.progress.begin_batch(len(files))
        self.worker.start(
            self.items,
            ConversionJob(
                output_dir=Path(output_dir),
                ocr=self.controls.ocr_options(),
                images=self.controls.image_options(),
                output=self.controls.output_options(),
                collision=self.controls.collision_policy(),
            ),
        )

    def _start_analysis(self) -> None:
        """Examine the queued documents and offer the settings they suggest."""
        files = self._convertible_items()
        if not files:
            messagebox.showwarning(APP_TITLE, "Add at least one supported file first.")
            return

        self._hide_advice()
        self.ui_state.to_analysing()
        self.progress.begin_batch(len(files))
        self.progress.set_status("Analysing…")
        self.analyser.start(
            [item.path for item in files],
            advisor.AnalysisOptions(
                current=self.controls.recommendation(), machine=self._calibration()
            ),
        )

    def _apply_recommendation(self, recommendation: advisor.Recommendation) -> None:
        """Adopt what analysis recommended, without starting a conversion."""
        self.controls.apply_recommendation(recommendation)
        self._on_option_changed()

    def _show_advice(self, event: AnalysisFinished) -> None:
        """Display the result of an analysis."""
        if not event.advices or event.combined is None:
            return
        self.advice.show(event.advices, event.combined)
        self.advice.grid(row=2, column=0, sticky="ew", pady=(10, 0))

    def _hide_advice(self) -> None:
        """Remove the advice panel from the window."""
        self.advice.grid_remove()

    def _request_cancel(self) -> None:
        """Ask whatever is running to stop."""
        self.worker.request_cancel()
        self.analyser.request_cancel()
        self.ui_state.to_cancelling()
        self.progress.set_status("Cancelling…")

    def _poll_events(self) -> None:
        """Drain the worker's event queue and reschedule."""
        try:
            while True:
                self._apply_event(self.events.get_nowait())
        except queue.Empty:
            pass
        self._poll_job = self.root.after(_POLL_INTERVAL_MS, self._poll_events)

    def shutdown(self) -> None:
        """Stop the polling loop and any running conversion.

        Called before the window is destroyed. Without cancelling the scheduled callback, the
        loop continues to fire against destroyed widgets.
        """
        if self._poll_job is not None:
            with suppress(tk.TclError):
                self.root.after_cancel(self._poll_job)
            self._poll_job = None
        if self.worker.is_running:
            self.worker.request_cancel()
            self.worker.join(timeout=_SHUTDOWN_TIMEOUT_SECONDS)
        if self.analyser.is_running:
            self.analyser.request_cancel()
            self.analyser.join(timeout=_SHUTDOWN_TIMEOUT_SECONDS)

    def _apply_event(self, event: ConversionEvent) -> None:
        """Apply one worker event to the interface."""
        match event:
            case EstimateReady():
                if event.sequence == self._estimate_sequence:
                    self.progress.set_estimate(event.text)
            case FileStarted():
                self._apply_file_started(event)
            case FileProgress():
                self._apply_file_progress(event)
            case FileConverted():
                self._apply_file_converted(event)
            case FileFailed():
                self._apply_file_failed(event)
            case FileCancelled():
                self._set_item_status(
                    event.index, ItemStatus.CANCELLED, "Not converted — cancelled"
                )
            case AnalysisProgress():
                self._apply_analysis_progress(event)
            case AnalysisFinished():
                self._apply_analysis_finished(event)
            case BatchFinished():
                self._apply_batch_finished(event)

    def _apply_analysis_progress(self, event: AnalysisProgress) -> None:
        """Report progress through an analysis."""
        self.progress.set_file_progress(1.0, f"Examined {event.name}")
        self.progress.set_batch_progress(event.completed, event.total)

    def _apply_analysis_finished(self, event: AnalysisFinished) -> None:
        """Show what analysis found and unlock the interface."""
        self.ui_state.to_idle()
        if event.cancelled:
            self.progress.finish("Analysis cancelled.", completed=False)
        elif not event.advices:
            self.progress.finish("Nothing could be analysed.", completed=False)
        else:
            examined = len(event.advices)
            self.progress.finish(
                f"Analysed {examined} file{'s' if examined != 1 else ''}.", completed=True
            )
        self._show_advice(event)

    def _apply_file_started(self, event: FileStarted) -> None:
        """Mark a file as in progress."""
        item = self.items[event.index]
        item.status = ItemStatus.RUNNING
        self.queue_panel.update_row(event.index, item)
        self.progress.set_file_progress(0.0, f"Converting {item.path.name}")
        if event.total > 1:
            self.progress.set_batch_progress(event.position, event.total)

    def _apply_file_progress(self, event: FileProgress) -> None:
        """Update progress within the current file."""
        name = self.items[event.index].path.name
        if event.total > 0:
            self.progress.set_file_progress(
                event.current / event.total, f"{name} — page {event.current} of {event.total}"
            )
        else:
            self.progress.set_file_progress(0.0, f"{event.stage} {name}")

    def _apply_file_converted(self, event: FileConverted) -> None:
        """Record a successful conversion and show its output."""
        item = self.items[event.index]
        item.status = ItemStatus.DONE
        item.markdown = event.markdown
        item.output = event.output
        item.detail = "; ".join(event.notes)
        self.queue_panel.update_row(event.index, item)
        self.preview.show(item.markdown)
        self.progress.set_file_progress(1.0, self.progress.file_status_var.get())
        self.progress.set_batch_progress(event.position, event.total)
        self._learn_speed(event)

    def _learn_speed(self, event: FileConverted) -> None:
        """Fold a completed conversion into this machine's speed calibration.

        The estimator's rates were measured on one machine. Comparing what it predicted with
        what the conversion actually took is the only reliable way to know how much slower this
        one is, since the difference comes as much from thermal limits, virus scanning and a
        synchronising output folder as from the processor.
        """
        learned = calibration.observe(
            self._calibration(),
            predicted=event.predicted_seconds,
            actual=event.seconds,
            used_ocr=event.used_ocr,
        )
        self.settings.speed_text = learned.text
        self.settings.speed_recognition = learned.recognition
        self.settings.save()

    def _calibration(self) -> calibration.Calibration:
        """Return what has been learned about this machine's speed."""
        return calibration.Calibration(
            text=self.settings.speed_text, recognition=self.settings.speed_recognition
        )

    def _apply_file_failed(self, event: FileFailed) -> None:
        """Record a failed conversion."""
        self._set_item_status(event.index, ItemStatus.FAILED, event.message)
        self.progress.set_batch_progress(event.position, event.total)

    def _set_item_status(self, index: int, status: ItemStatus, detail: str) -> None:
        """Set one item's status and refresh its row."""
        item = self.items[index]
        item.status = status
        item.detail = detail
        self.queue_panel.update_row(index, item)

    def _apply_batch_finished(self, event: BatchFinished) -> None:
        """Report the end of the batch and unlock the interface."""
        self.ui_state.to_idle()
        if event.cancelled:
            message = f"Cancelled. {event.completed} file(s) were converted and saved."
        elif event.failed:
            message = f"Finished. {event.completed} converted, {event.failed} failed."
        else:
            message = f"Finished. {event.completed} file(s) converted."
        self.progress.finish(message, completed=not event.cancelled)
        self._refresh_output_availability()

    def _on_state_change(self, state: UiState) -> None:
        """React to the interface being locked or unlocked."""
        if state is UiState.IDLE:
            self.controls.sync_dependent_controls()

    def on_close(self) -> None:
        """Confirm, stop any running conversion, save settings and close."""
        if self.ui_state.is_busy:
            confirmed = messagebox.askyesno(
                APP_TITLE,
                "A conversion is still running.\n\n"
                "Cancel it and close? Files already converted will be kept.",
            )
            if not confirmed:
                return

        self.shutdown()
        self.settings.window_width = self.root.winfo_width()
        self.settings.window_height = self.root.winfo_height()
        self._persist()
        self.root.destroy()


def _estimate_text(estimate: estimate_mod.Estimate, files: list[Path]) -> str:
    """Build the estimated-time line.

    Args:
        estimate: Predicted work.
        files: Files the estimate covers.

    Returns:
        A sentence describing the predicted time and what drives it.
    """
    text = (
        f"Estimated conversion time: {format_duration(estimate.seconds)}"
        f" for {len(files)} file{'s' if len(files) != 1 else ''}"
    )
    details: list[str] = []
    if estimate.pages:
        details.append(f"{estimate.pages} page{'s' if estimate.pages != 1 else ''}")
    if estimate.ocr_pages:
        details.append(f"{estimate.ocr_pages} needing OCR")
    if details:
        text += f" ({', '.join(details)})"
    return text


def main() -> int:
    """Start the application.

    Returns:
        The process exit code.
    """
    bootstrap(diagnostics=False)

    root = tk.Tk()
    root.title(APP_TITLE)
    settings = Settings.load()
    root.geometry(f"{settings.window_width}x{settings.window_height}")
    root.minsize(_MIN_WIDTH, _MIN_HEIGHT)

    # The platform theme is unavailable on some systems; the default theme is used instead.
    with suppress(tk.TclError):
        ttk.Style().theme_use("vista")

    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
