"""Main application window — specification §8.

Layout: a split screen with the file queue on the left and a Markdown preview on the right,
conversion options and the Convert button between them, and progress reporting along the bottom.

Threading model: conversion runs on a single worker thread and reports back through a queue that
the Tk main loop polls. Tk is not thread-safe, so **no worker thread ever touches a widget** —
they post events and the UI thread applies them.
"""

from __future__ import annotations

import queue
import subprocess
import threading
import tkinter as tk
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..engine import bootstrap
from ..engine import estimate as estimate_mod
from ..engine.converter import Converter, OcrOptions, write_output
from ..engine.errors import CancelledError, ConversionError
from ..engine.estimate import ScanResult, format_duration
from ..engine.images import ImageOptions
from .settings import Settings
from .state import StateMachine, UiState

APP_TITLE = "MarkItDown GUI"

#: Human wording for the image-handling modes. The stored value stays machine-readable so a
#: settings file survives any rewording of the interface.
IMAGE_MODE_LABELS = {
    "placeholder": "Replace with a placeholder",
    "inline": "Keep inline in the Markdown (large files)",
    "export": "Export to a folder alongside the Markdown",
}
IMAGE_MODE_VALUES = {label: value for value, label in IMAGE_MODE_LABELS.items()}


class ItemStatus(Enum):
    PENDING = "Pending"
    RUNNING = "Converting…"
    DONE = "Converted"
    FAILED = "Failed"
    SKIPPED = "Skipped"
    CANCELLED = "Cancelled"


@dataclass
class QueueItem:
    path: Path
    status: ItemStatus = ItemStatus.PENDING
    detail: str = ""
    output: Path | None = None
    #: Held in memory only, for the preview pane. Never written anywhere but the output file.
    markdown: str = ""
    convertible: bool = True


@dataclass
class _Event:
    kind: str
    index: int = -1
    payload: dict = field(default_factory=dict)


class App(ttk.Frame):
    def __init__(self, root: tk.Tk):
        super().__init__(root, padding=10)
        self.root = root
        self.settings = Settings.load()
        self.items: list[QueueItem] = []
        self.events: queue.Queue[_Event] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self._estimate_seq = 0
        self._batch_started = 0.0

        self.pack(fill="both", expand=True)
        self._build_variables()
        self._build_layout()
        self.ui_state = StateMachine(on_change=self._on_state_change)
        self._register_lockables()
        self._refresh_output_display()
        self._poll_events()

    # ---------------------------------------------------------------- variables

    def _build_variables(self) -> None:
        s = self.settings
        self.var_ocr = tk.BooleanVar(value=s.ocr_enabled)
        self.var_mode = tk.StringVar(value=s.ocr_mode)
        self.var_tables = tk.BooleanVar(value=s.ocr_tables)
        self.var_mark = tk.BooleanVar(value=s.ocr_mark)
        self.var_image_mode = tk.StringVar(
            value=IMAGE_MODE_LABELS.get(s.image_mode, IMAGE_MODE_LABELS["placeholder"])
        )
        self.var_export_pages = tk.BooleanVar(value=s.export_pages)
        self.var_export_diagrams = tk.BooleanVar(value=s.export_diagrams)
        self.var_collision = tk.StringVar(value=s.collision)
        self.var_recursive = tk.BooleanVar(value=s.recursive)
        self.var_output = tk.StringVar(value=s.output_dir)
        self.var_summary = tk.StringVar(value="No files selected.")
        self.var_estimate = tk.StringVar(value="")
        self.var_file_status = tk.StringVar(value="Ready.")
        self.var_batch_status = tk.StringVar(value="")

        for var in (
            self.var_ocr,
            self.var_mode,
            self.var_tables,
            self.var_mark,
            self.var_image_mode,
            self.var_export_pages,
            self.var_export_diagrams,
            self.var_collision,
            self.var_recursive,
        ):
            var.trace_add("write", lambda *_: self._on_option_changed())

    # ------------------------------------------------------------------ layout

    def _build_layout(self) -> None:
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.grid(row=0, column=0, sticky="nsew")
        paned.add(self._build_input_pane(paned), weight=1)
        paned.add(self._build_preview_pane(paned), weight=1)

        self._build_controls().grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self._build_progress().grid(row=2, column=0, sticky="ew", pady=(8, 0))

    def _build_input_pane(self, parent) -> ttk.Widget:
        frame = ttk.LabelFrame(parent, text="Input files", padding=8)
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)

        ttk.Label(frame, textvariable=self.var_summary, foreground="#444").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )

        holder = ttk.Frame(frame)
        holder.grid(row=1, column=0, sticky="nsew")
        holder.rowconfigure(0, weight=1)
        holder.columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(holder, columns=("status",), selectmode="extended", height=14)
        self.tree.heading("#0", text="File")
        self.tree.heading("status", text="Status")
        self.tree.column("#0", width=280, stretch=True)
        self.tree.column("status", width=190, stretch=False, anchor="w")
        self.tree.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(holder, orient="vertical", command=self.tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select)

        # Colour-coded status. Kept subtle; the text is the primary signal.
        self.tree.tag_configure("skipped", foreground="#8a8a8a")
        self.tree.tag_configure("failed", foreground="#b00020")
        self.tree.tag_configure("done", foreground="#1b6e2e")

        buttons = ttk.Frame(frame)
        buttons.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.btn_add_files = ttk.Button(buttons, text="Add files…", command=self._add_files)
        self.btn_add_folder = ttk.Button(buttons, text="Add folder…", command=self._add_folder)
        self.btn_remove = ttk.Button(buttons, text="Remove", command=self._remove_selected)
        self.btn_clear = ttk.Button(buttons, text="Clear", command=self._clear)
        for i, b in enumerate(
            (self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear)
        ):
            b.grid(row=0, column=i, padx=(0, 6))

        self.chk_recursive = ttk.Checkbutton(
            frame, text="Include sub-folders", variable=self.var_recursive
        )
        self.chk_recursive.grid(row=3, column=0, sticky="w", pady=(6, 0))
        return frame

    def _build_preview_pane(self, parent) -> ttk.Widget:
        frame = ttk.LabelFrame(parent, text="Markdown preview", padding=8)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        self.preview = tk.Text(
            frame,
            wrap="word",
            font=("Consolas", 10),
            undo=False,
            background="#fcfcfc",
            relief="flat",
            borderwidth=1,
        )
        self.preview.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.preview.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.preview.configure(yscrollcommand=scroll.set, state="disabled")

        bar = ttk.Frame(frame)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.btn_open_output = ttk.Button(
            bar, text="Open output folder", command=self._open_output_folder
        )
        self.btn_open_output.grid(row=0, column=0)
        return frame

    def _build_controls(self) -> ttk.Widget:
        frame = ttk.LabelFrame(self, text="Conversion options", padding=8)
        frame.columnconfigure(1, weight=1)

        # --- output folder ---
        ttk.Label(frame, text="Output folder:").grid(row=0, column=0, sticky="w")
        self.entry_output = ttk.Entry(frame, textvariable=self.var_output, state="readonly")
        self.entry_output.grid(row=0, column=1, sticky="ew", padx=8)
        self.btn_output = ttk.Button(frame, text="Change…", command=self._choose_output)
        self.btn_output.grid(row=0, column=2)

        # --- OCR options ---
        options = ttk.Frame(frame)
        options.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))

        self.chk_ocr = ttk.Checkbutton(
            options,
            text="Enable OCR (for scanned documents and images)",
            variable=self.var_ocr,
            command=self._sync_ocr_dependants,
        )
        self.chk_ocr.grid(row=0, column=0, columnspan=4, sticky="w")

        ttk.Label(options, text="Mode:").grid(
            row=1, column=0, sticky="w", padx=(20, 4), pady=(4, 0)
        )
        self.radio_auto = ttk.Radiobutton(
            options,
            text="Auto — OCR only what has no text layer (recommended)",
            variable=self.var_mode,
            value="auto",
        )
        self.radio_auto.grid(row=1, column=1, columnspan=3, sticky="w", pady=(4, 0))
        self.radio_force = ttk.Radiobutton(
            options,
            text="Force — OCR every page, ignoring the text layer",
            variable=self.var_mode,
            value="force",
        )
        self.radio_force.grid(row=2, column=1, columnspan=3, sticky="w")

        self.chk_tables = ttk.Checkbutton(
            options, text="Recognise tables in images", variable=self.var_tables
        )
        self.chk_tables.grid(row=3, column=1, sticky="w", pady=(4, 0))
        self.chk_mark = ttk.Checkbutton(
            options, text="Mark OCR-extracted content", variable=self.var_mark
        )
        self.chk_mark.grid(row=3, column=2, sticky="w", padx=(16, 0), pady=(4, 0))
        # --- images ---
        ttk.Separator(options, orient="horizontal").grid(
            row=4, column=0, columnspan=4, sticky="ew", pady=(10, 6)
        )
        ttk.Label(options, text="Images:").grid(row=5, column=0, sticky="w")
        self.combo_images = ttk.Combobox(
            options,
            textvariable=self.var_image_mode,
            state="readonly",
            width=42,
            values=tuple(IMAGE_MODE_LABELS.values()),
        )
        self.combo_images.grid(row=5, column=1, columnspan=3, sticky="w")

        self.chk_export_pages = ttk.Checkbutton(
            options,
            text="Also export whole scanned pages as images",
            variable=self.var_export_pages,
        )
        self.chk_export_pages.grid(
            row=6, column=1, columnspan=3, sticky="w", padx=(20, 0), pady=(4, 0)
        )
        self.chk_export_diagrams = ttk.Checkbutton(
            options,
            text="Also detect and export vector diagrams (experimental)",
            variable=self.var_export_diagrams,
        )
        self.chk_export_diagrams.grid(row=7, column=1, columnspan=3, sticky="w", padx=(20, 0))

        ttk.Separator(options, orient="horizontal").grid(
            row=8, column=0, columnspan=4, sticky="ew", pady=(10, 6)
        )
        ttk.Label(options, text="If a file already exists:").grid(
            row=9, column=0, columnspan=2, sticky="w"
        )
        self.combo_collision = ttk.Combobox(
            options,
            textvariable=self.var_collision,
            state="readonly",
            width=14,
            values=("rename", "overwrite", "skip"),
        )
        self.combo_collision.grid(row=9, column=2, sticky="w")

        # --- convert ---
        self.btn_convert = ttk.Button(
            frame, text="CONVERT  →", command=self._start_conversion, padding=(20, 8)
        )
        self.btn_convert.grid(row=2, column=0, columnspan=3, pady=(12, 2))

        self._sync_ocr_dependants()
        return frame

    def _build_progress(self) -> ttk.Widget:
        frame = ttk.Frame(self)
        frame.columnconfigure(0, weight=1)

        ttk.Label(frame, textvariable=self.var_estimate, foreground="#333").grid(
            row=0, column=0, sticky="w"
        )

        # Bar 1 — progress through the current document, by page.
        row1 = ttk.Frame(frame)
        row1.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        row1.columnconfigure(0, weight=1)
        self.bar_file = ttk.Progressbar(row1, mode="determinate", maximum=100)
        self.bar_file.grid(row=0, column=0, sticky="ew")
        ttk.Label(row1, textvariable=self.var_file_status, width=42, anchor="w").grid(
            row=0, column=1, padx=(10, 0)
        )

        # Bar 2 — progress through the batch. Shown only when more than one file is queued.
        self.row_batch = ttk.Frame(frame)
        self.row_batch.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self.row_batch.columnconfigure(0, weight=1)
        self.bar_batch = ttk.Progressbar(self.row_batch, mode="determinate", maximum=100)
        self.bar_batch.grid(row=0, column=0, sticky="ew")
        ttk.Label(self.row_batch, textvariable=self.var_batch_status, width=42, anchor="w").grid(
            row=0, column=1, padx=(10, 0)
        )
        self.row_batch.grid_remove()

        self.btn_cancel = ttk.Button(
            frame, text="Cancel", command=self._request_cancel, state="disabled"
        )
        self.btn_cancel.grid(row=3, column=0, sticky="e", pady=(6, 0))
        return frame

    def _register_lockables(self) -> None:
        self.ui_state.register_lockable(
            self.btn_convert,
            self.btn_add_files,
            self.btn_add_folder,
            self.btn_remove,
            self.btn_clear,
            self.btn_output,
            self.chk_ocr,
            self.radio_auto,
            self.radio_force,
            self.chk_tables,
            self.chk_mark,
            self.combo_images,
            self.chk_export_pages,
            self.chk_export_diagrams,
            self.combo_collision,
            self.chk_recursive,
        )
        self.ui_state.register_cancel(self.btn_cancel)

    # ----------------------------------------------------------------- options

    def _current_options(self) -> OcrOptions:
        return OcrOptions(
            enabled=self.var_ocr.get(),
            mode=self.var_mode.get(),  # type: ignore[arg-type]
            mark=self.var_mark.get(),
            tables=self.var_tables.get(),
        )

    def _current_image_options(self) -> ImageOptions:
        return ImageOptions(
            mode=IMAGE_MODE_VALUES.get(self.var_image_mode.get(), "placeholder"),  # type: ignore[arg-type]
            export_pages=self.var_export_pages.get(),
            export_diagrams=self.var_export_diagrams.get(),
        )

    def _sync_ocr_dependants(self) -> None:
        """Grey out sub-options that cannot apply, so the UI reflects what will happen."""
        # Called during construction, before the state machine exists, and again afterwards.
        if getattr(self, "ui_state", None) is not None and self.ui_state.is_busy:
            return
        enabled = self.var_ocr.get()
        for widget in (self.radio_auto, self.radio_force, self.chk_tables, self.chk_mark):
            widget.configure(state="normal" if enabled else "disabled")

        exporting = self._current_image_options().export
        for widget in (self.chk_export_pages, self.chk_export_diagrams):
            widget.configure(state="normal" if exporting else "disabled")

    def _on_option_changed(self) -> None:
        # Driven by the variable rather than the widget's command, so the dependent controls
        # stay correct however the value changes — clicking, keyboard, or restored settings.
        self._sync_ocr_dependants()
        self._persist()
        self._recompute_estimate()

    def _persist(self) -> None:
        s = self.settings
        s.ocr_enabled = self.var_ocr.get()
        s.ocr_mode = self.var_mode.get()
        s.ocr_tables = self.var_tables.get()
        s.ocr_mark = self.var_mark.get()
        s.image_mode = self._current_image_options().mode
        s.export_pages = self.var_export_pages.get()
        s.export_diagrams = self.var_export_diagrams.get()
        s.collision = self.var_collision.get()
        s.recursive = self.var_recursive.get()
        s.output_dir = self.var_output.get()
        s.save()

    # ------------------------------------------------------------- file input

    def _add_files(self) -> None:
        paths = filedialog.askopenfilenames(title="Select files to convert")
        if paths:
            self._ingest([Path(p) for p in paths])

    def _add_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select a folder to convert")
        if folder:
            self._ingest([Path(folder)])

    def _ingest(self, targets: list[Path]) -> None:
        result: ScanResult = estimate_mod.scan(targets, recursive=self.var_recursive.get())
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
        self._refresh_tree()
        self._recompute_estimate()

    def _remove_selected(self) -> None:
        for iid in self.tree.selection():
            index = int(iid)
            if 0 <= index < len(self.items):
                self.items[index] = None  # type: ignore[call-overload]
        self.items = [item for item in self.items if item is not None]
        self._refresh_tree()
        self._recompute_estimate()

    def _clear(self) -> None:
        self.items.clear()
        self._set_preview("")
        self._refresh_tree()
        self._recompute_estimate()

    # ------------------------------------------------------------------ views

    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for index, item in enumerate(self.items):
            tags = []
            if item.status is ItemStatus.SKIPPED:
                tags.append("skipped")
            elif item.status is ItemStatus.FAILED:
                tags.append("failed")
            elif item.status is ItemStatus.DONE:
                tags.append("done")
            status = item.status.value
            if item.detail:
                status = (
                    f"{status} — {item.detail}" if item.status is not ItemStatus.DONE else status
                )
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                text=item.path.name,
                values=(status,),
                tags=tuple(tags),
            )
        self._refresh_summary()
        # The batch bar is only meaningful with more than one convertible file.
        if len(self._convertible()) > 1:
            self.row_batch.grid()
        else:
            self.row_batch.grid_remove()

    def _convertible(self) -> list[QueueItem]:
        return [i for i in self.items if i.convertible]

    def _refresh_summary(self) -> None:
        convertible = len(self._convertible())
        skipped = len(self.items) - convertible
        if not self.items:
            self.var_summary.set("No files selected.")
            return
        parts = [f"{convertible} file{'s' if convertible != 1 else ''} will be converted"]
        if skipped:
            parts.append(f"{skipped} will be skipped (unsupported)")
        self.var_summary.set(" · ".join(parts))

    def _set_preview(self, text: str) -> None:
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        if text:
            self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")

    def _on_tree_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        index = int(selection[0])
        if 0 <= index < len(self.items):
            item = self.items[index]
            if item.markdown:
                self._set_preview(item.markdown)
            elif item.status is ItemStatus.SKIPPED:
                self._set_preview(f"{item.path.name}\n\nThis file will be skipped.\n{item.detail}")
            elif item.status is ItemStatus.FAILED:
                self._set_preview(f"{item.path.name}\n\nConversion failed.\n{item.detail}")

    # ------------------------------------------------------------- estimation

    def _recompute_estimate(self) -> None:
        """Estimate in the background — sampling PDFs can take a moment on a large folder."""
        files = [item.path for item in self._convertible()]
        if not files:
            self.var_estimate.set("")
            return

        self._estimate_seq += 1
        sequence = self._estimate_seq
        options = self._current_options()
        image_options = self._current_image_options()
        self.var_estimate.set("Estimating…")

        def work() -> None:
            try:
                estimate = estimate_mod.estimate_batch(files, options, image_options)
            except Exception:
                self.events.put(_Event("estimate", payload={"seq": sequence, "text": ""}))
                return
            text = (
                f"Estimated conversion time: {format_duration(estimate.seconds)}"
                f" for {len(files)} file{'s' if len(files) != 1 else ''}"
            )
            details = []
            if estimate.pages:
                details.append(f"{estimate.pages} page{'s' if estimate.pages != 1 else ''}")
            if estimate.ocr_pages:
                details.append(f"{estimate.ocr_pages} needing OCR")
            if details:
                text += f" ({', '.join(details)})"
            self.events.put(_Event("estimate", payload={"seq": sequence, "text": text}))

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ output folder

    def _choose_output(self) -> None:
        folder = filedialog.askdirectory(title="Select an output folder")
        if folder:
            self.var_output.set(folder)
            self._persist()
            self._refresh_output_display()

    def _refresh_output_display(self) -> None:
        self.btn_open_output.configure(
            state="normal" if Path(self.var_output.get() or "x").is_dir() else "disabled"
        )

    def _open_output_folder(self) -> None:
        folder = self.var_output.get()
        if folder and Path(folder).is_dir():
            # Explorer is the shell's own file browser; no user data leaves the machine.
            subprocess.Popen(["explorer", str(Path(folder))])

    # -------------------------------------------------------------- conversion

    def _start_conversion(self) -> None:
        files = self._convertible()
        if not files:
            messagebox.showwarning(APP_TITLE, "Add at least one supported file first.")
            return

        output_dir = self.var_output.get()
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
        self._refresh_tree()

        self.cancel_event.clear()
        self.ui_state.to_running()
        self.bar_file["value"] = 0
        self.bar_batch["value"] = 0
        self.var_batch_status.set(f"0 of {len(files)} files")

        options = self._current_options()
        image_options = self._current_image_options()
        collision = self.var_collision.get()
        self.worker = threading.Thread(
            target=self._run_batch,
            args=(list(self.items), Path(output_dir), options, image_options, collision),
            daemon=True,
        )
        self.worker.start()

    def _run_batch(
        self,
        items,
        output_dir: Path,
        options: OcrOptions,
        image_options: ImageOptions,
        collision: str,
    ) -> None:
        """Worker thread. Posts events; never touches a widget.

        Each file is converted and **written independently, in queue order**. A cancellation
        therefore leaves every already-completed output in place — that work is not discarded.
        """
        converter = Converter(ocr=options, images=image_options)
        completed = failed = 0
        convertible_indices = [i for i, item in enumerate(items) if item.convertible]
        total = len(convertible_indices)

        for position, index in enumerate(convertible_indices):
            if self.cancel_event.is_set():
                self.events.put(_Event("cancelled_remaining", index=index))
                continue

            item = items[index]
            self.events.put(
                _Event("file_start", index=index, payload={"position": position, "total": total})
            )

            def progress(stage: str, current: int, page_total: int, _index=index) -> None:
                self.events.put(
                    _Event(
                        "progress",
                        index=_index,
                        payload={"stage": stage, "current": current, "total": page_total},
                    )
                )

            try:
                result = converter.convert_file(
                    item.path,
                    progress=progress,
                    cancel=self.cancel_event,
                    output_dir=output_dir,
                )
                output = write_output(
                    result.markdown,
                    item.path,
                    output_dir,
                    collision=collision,  # type: ignore[arg-type]
                )
                completed += 1
                self.events.put(
                    _Event(
                        "file_done",
                        index=index,
                        payload={
                            "markdown": result.markdown,
                            "output": str(output) if output else "",
                            "notes": result.notes,
                            "position": position + 1,
                            "total": total,
                        },
                    )
                )
            except CancelledError:
                self.events.put(_Event("file_cancelled", index=index))
            except ConversionError as exc:
                failed += 1
                self.events.put(
                    _Event(
                        "file_failed",
                        index=index,
                        payload={
                            "message": exc.user_message(),
                            "position": position + 1,
                            "total": total,
                        },
                    )
                )
            except Exception:
                failed += 1
                self.events.put(
                    _Event(
                        "file_failed",
                        index=index,
                        payload={
                            "message": "An unexpected error occurred while converting this file.",
                            "position": position + 1,
                            "total": total,
                        },
                    )
                )

        self.events.put(
            _Event(
                "batch_done",
                payload={
                    "completed": completed,
                    "failed": failed,
                    "total": total,
                    "cancelled": self.cancel_event.is_set(),
                },
            )
        )

    def _request_cancel(self) -> None:
        self.cancel_event.set()
        self.ui_state.to_cancelling()
        self.var_file_status.set("Cancelling…")

    # ------------------------------------------------------------- event pump

    def _poll_events(self) -> None:
        try:
            while True:
                event = self.events.get_nowait()
                self._apply_event(event)
        except queue.Empty:
            pass
        self.root.after(80, self._poll_events)

    def _apply_event(self, event: _Event) -> None:
        kind = event.kind

        if kind == "estimate":
            if event.payload.get("seq") == self._estimate_seq:
                self.var_estimate.set(event.payload.get("text", ""))
            return

        if kind == "file_start":
            item = self.items[event.index]
            item.status = ItemStatus.RUNNING
            self._update_row(event.index)
            self.bar_file["value"] = 0
            position, total = event.payload["position"], event.payload["total"]
            self.var_file_status.set(f"Converting {item.path.name}")
            if total > 1:
                self.var_batch_status.set(f"{position} of {total} files")
            return

        if kind == "progress":
            current, total = event.payload["current"], event.payload["total"]
            name = self.items[event.index].path.name
            if total > 0:
                self.bar_file["value"] = (current / total) * 100
                self.var_file_status.set(f"{name} — page {current} of {total}")
            else:
                self.bar_file["value"] = 0
                self.var_file_status.set(f"{event.payload['stage']} {name}")
            return

        if kind == "file_done":
            item = self.items[event.index]
            item.status = ItemStatus.DONE
            item.markdown = event.payload["markdown"]
            item.output = Path(event.payload["output"]) if event.payload["output"] else None
            notes = event.payload.get("notes") or []
            item.detail = "; ".join(notes)
            self._update_row(event.index)
            self._set_preview(item.markdown)
            self.bar_file["value"] = 100
            self._advance_batch(event.payload["position"], event.payload["total"])
            return

        if kind == "file_failed":
            item = self.items[event.index]
            item.status = ItemStatus.FAILED
            item.detail = event.payload["message"]
            self._update_row(event.index)
            self._advance_batch(event.payload["position"], event.payload["total"])
            return

        if kind in ("file_cancelled", "cancelled_remaining"):
            item = self.items[event.index]
            item.status = ItemStatus.CANCELLED
            item.detail = "Not converted — cancelled"
            self._update_row(event.index)
            return

        if kind == "batch_done":
            self._finish_batch(event.payload)
            return

    def _advance_batch(self, position: int, total: int) -> None:
        if total > 0:
            self.bar_batch["value"] = (position / total) * 100
            self.var_batch_status.set(f"{position} of {total} files")

    def _update_row(self, index: int) -> None:
        item = self.items[index]
        tags = []
        if item.status is ItemStatus.SKIPPED:
            tags.append("skipped")
        elif item.status is ItemStatus.FAILED:
            tags.append("failed")
        elif item.status is ItemStatus.DONE:
            tags.append("done")
        status = item.status.value
        if item.detail:
            status = f"{status} — {item.detail}"
        try:
            self.tree.item(str(index), values=(status,), tags=tuple(tags))
            self.tree.see(str(index))
        except tk.TclError:
            pass

    def _finish_batch(self, payload: dict) -> None:
        self.ui_state.to_idle()
        completed = payload["completed"]
        failed = payload["failed"]
        cancelled = payload["cancelled"]

        if cancelled:
            message = f"Cancelled. {completed} file(s) were converted and saved."
        elif failed:
            message = f"Finished. {completed} converted, {failed} failed."
        else:
            message = f"Finished. {completed} file(s) converted."
        self.var_file_status.set(message)
        if not cancelled:
            self.bar_batch["value"] = 100
        self._refresh_output_display()

    # ------------------------------------------------------------- state hook

    def _on_state_change(self, state: UiState) -> None:
        if state is UiState.IDLE:
            self._sync_ocr_dependants()
            self.btn_cancel.configure(state="disabled")

    # ------------------------------------------------------------------ close

    def on_close(self) -> None:
        if self.ui_state.is_busy:
            if not messagebox.askyesno(
                APP_TITLE,
                "A conversion is still running.\n\n"
                "Cancel it and close? Files already converted will be kept.",
            ):
                return
            self.cancel_event.set()
            if self.worker is not None:
                self.worker.join(timeout=5)

        self.settings.window_width = self.root.winfo_width()
        self.settings.window_height = self.root.winfo_height()
        self._persist()
        self.root.destroy()


def main() -> int:
    bootstrap(diagnostics=False)

    root = tk.Tk()
    root.title(APP_TITLE)
    settings = Settings.load()
    root.geometry(f"{settings.window_width}x{settings.window_height}")
    root.minsize(980, 640)

    try:
        ttk.Style().theme_use("vista")
    except tk.TclError:
        pass

    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
