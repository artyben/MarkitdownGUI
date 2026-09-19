"""Centre pane: output folder, conversion options and the Convert button.

This panel owns the interface variables backing every option, and converts them into the
engine's option objects. Sub-options are enabled only when the option they depend on is
selected, so the interface always reflects what a conversion would actually do.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk
from typing import Literal, cast

from ..engine.advisor import Recommendation
from ..engine.converter import CollisionPolicy, OcrOptions, OutputOptions
from ..engine.images import ImageMode, ImageOptions
from .models import IMAGE_MODE_LABELS, IMAGE_MODE_VALUES
from .settings import Settings


@dataclass(frozen=True)
class ControlCallbacks:
    """Actions the controls panel reports back to its owner."""

    #: Called whenever any option changes.
    on_change: Callable[[], None]
    #: Called when the user asks to choose an output folder.
    on_choose_output: Callable[[], None]
    #: Called when the user starts a conversion.
    on_convert: Callable[[], None]
    #: Called when the user asks for the queued documents to be examined.
    on_analyse: Callable[[], None]


class ControlsPanel(ttk.LabelFrame):
    """Presents the conversion options and starts a conversion."""

    def __init__(self, parent: tk.Misc, settings: Settings, callbacks: ControlCallbacks) -> None:
        """Construct the panel and its variables.

        Args:
            parent: Containing widget.
            settings: Saved settings used as the initial values.
            callbacks: What the panel reports back to its owner.
        """
        super().__init__(parent, text="Conversion options", padding=8)
        self._on_change = callbacks.on_change

        self.ocr_var = tk.BooleanVar(value=settings.ocr_enabled)
        self.mode_var = tk.StringVar(value=settings.ocr_mode)
        self.tables_var = tk.BooleanVar(value=settings.ocr_tables)
        self.mark_var = tk.BooleanVar(value=settings.ocr_mark)
        self.image_mode_var = tk.StringVar(
            value=IMAGE_MODE_LABELS.get(settings.image_mode, IMAGE_MODE_LABELS["placeholder"])
        )
        self.export_pages_var = tk.BooleanVar(value=settings.export_pages)
        self.export_diagrams_var = tk.BooleanVar(value=settings.export_diagrams)
        self.page_anchors_var = tk.BooleanVar(value=settings.page_anchors)
        self.infer_headings_var = tk.BooleanVar(value=settings.infer_headings)
        self.front_matter_var = tk.BooleanVar(value=settings.front_matter)
        self.collision_var = tk.StringVar(value=settings.collision)
        self.recursive_var = tk.BooleanVar(value=settings.recursive)
        self.output_var = tk.StringVar(value=settings.output_dir)

        self._build(callbacks)

        # Traced on the variable rather than the widget command, so dependent controls stay
        # correct however a value changes: pointer, keyboard, or restored settings.
        for variable in (
            self.ocr_var,
            self.mode_var,
            self.tables_var,
            self.mark_var,
            self.image_mode_var,
            self.export_pages_var,
            self.export_diagrams_var,
            self.collision_var,
            self.recursive_var,
        ):
            variable.trace_add("write", self._handle_change)

        self.sync_dependent_controls()

    def _build(self, callbacks: ControlCallbacks) -> None:
        """Create and lay out the widgets."""
        self.columnconfigure(1, weight=1)

        ttk.Label(self, text="Output folder:").grid(row=0, column=0, sticky="w")
        self.output_entry = ttk.Entry(self, textvariable=self.output_var, state="readonly")
        self.output_entry.grid(row=0, column=1, sticky="ew", padx=8)
        self.output_button = ttk.Button(self, text="Change…", command=callbacks.on_choose_output)
        self.output_button.grid(row=0, column=2)

        options = ttk.Frame(self)
        options.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))

        self.ocr_check = ttk.Checkbutton(
            options,
            text="Enable OCR (for scanned documents and images)",
            variable=self.ocr_var,
        )
        self.ocr_check.grid(row=0, column=0, columnspan=4, sticky="w")

        ttk.Label(options, text="Mode:").grid(
            row=1, column=0, sticky="w", padx=(20, 4), pady=(4, 0)
        )
        self.auto_radio = ttk.Radiobutton(
            options,
            text="Auto — OCR only what has no text layer (recommended)",
            variable=self.mode_var,
            value="auto",
        )
        self.auto_radio.grid(row=1, column=1, columnspan=3, sticky="w", pady=(4, 0))
        self.force_radio = ttk.Radiobutton(
            options,
            text="Force — OCR every page, ignoring the text layer",
            variable=self.mode_var,
            value="force",
        )
        self.force_radio.grid(row=2, column=1, columnspan=3, sticky="w")

        self.tables_check = ttk.Checkbutton(
            options, text="Recognise tables in images", variable=self.tables_var
        )
        self.tables_check.grid(row=3, column=1, sticky="w", pady=(4, 0))
        self.mark_check = ttk.Checkbutton(
            options, text="Mark OCR-extracted content", variable=self.mark_var
        )
        self.mark_check.grid(row=3, column=2, sticky="w", padx=(16, 0), pady=(4, 0))

        ttk.Separator(options, orient="horizontal").grid(
            row=4, column=0, columnspan=4, sticky="ew", pady=(10, 6)
        )
        ttk.Label(options, text="Images:").grid(row=5, column=0, sticky="w")
        self.image_mode_combo = ttk.Combobox(
            options,
            textvariable=self.image_mode_var,
            state="readonly",
            width=42,
            values=tuple(IMAGE_MODE_LABELS.values()),
        )
        self.image_mode_combo.grid(row=5, column=1, columnspan=3, sticky="w")

        self.export_pages_check = ttk.Checkbutton(
            options,
            text="Also export whole scanned pages as images",
            variable=self.export_pages_var,
        )
        self.export_pages_check.grid(
            row=6, column=1, columnspan=3, sticky="w", padx=(20, 0), pady=(4, 0)
        )
        self.export_diagrams_check = ttk.Checkbutton(
            options,
            text="Also detect and export vector diagrams (experimental)",
            variable=self.export_diagrams_var,
        )
        self.export_diagrams_check.grid(row=7, column=1, columnspan=3, sticky="w", padx=(20, 0))

        ttk.Separator(options, orient="horizontal").grid(
            row=8, column=0, columnspan=4, sticky="ew", pady=(10, 6)
        )
        ttk.Label(options, text="For AI ingestion:").grid(row=9, column=0, sticky="w")
        self.page_anchors_check = ttk.Checkbutton(
            options,
            text="Mark page numbers",
            variable=self.page_anchors_var,
        )
        self.page_anchors_check.grid(row=9, column=1, sticky="w")
        self.front_matter_check = ttk.Checkbutton(
            options,
            text="Record source and settings at the top",
            variable=self.front_matter_var,
        )
        self.front_matter_check.grid(row=9, column=2, columnspan=2, sticky="w")
        self.infer_headings_check = ttk.Checkbutton(
            options,
            text="Infer headings from numbered sections",
            variable=self.infer_headings_var,
        )
        self.infer_headings_check.grid(row=10, column=1, columnspan=3, sticky="w")

        ttk.Separator(options, orient="horizontal").grid(
            row=11, column=0, columnspan=4, sticky="ew", pady=(10, 6)
        )
        ttk.Label(options, text="If a file already exists:").grid(
            row=12, column=0, columnspan=2, sticky="w"
        )
        self.collision_combo = ttk.Combobox(
            options,
            textvariable=self.collision_var,
            state="readonly",
            width=14,
            values=("rename", "overwrite", "skip"),
        )
        self.collision_combo.grid(row=12, column=2, sticky="w")

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, columnspan=3, pady=(12, 2))
        self.analyse_button = ttk.Button(
            buttons, text="Analyse first", command=callbacks.on_analyse, padding=(12, 8)
        )
        self.analyse_button.grid(row=0, column=0, padx=(0, 10))
        self.convert_button = ttk.Button(
            buttons, text="CONVERT  →", command=callbacks.on_convert, padding=(20, 8)
        )
        self.convert_button.grid(row=0, column=1)

    def lockable_widgets(self) -> tuple[tk.Widget, ...]:
        """Return the widgets disabled while a conversion is running."""
        return (
            self.convert_button,
            self.analyse_button,
            self.output_button,
            self.ocr_check,
            self.auto_radio,
            self.force_radio,
            self.tables_check,
            self.mark_check,
            self.image_mode_combo,
            self.export_pages_check,
            self.export_diagrams_check,
            self.page_anchors_check,
            self.infer_headings_check,
            self.front_matter_check,
            self.collision_combo,
        )

    def ocr_options(self) -> OcrOptions:
        """Return the recognition settings currently selected."""
        return OcrOptions(
            enabled=self.ocr_var.get(),
            mode=cast("Literal['auto', 'force']", self.mode_var.get()),
            mark=self.mark_var.get(),
            tables=self.tables_var.get(),
        )

    def image_options(self) -> ImageOptions:
        """Return the image handling settings currently selected."""
        return ImageOptions(
            mode=cast("ImageMode", IMAGE_MODE_VALUES.get(self.image_mode_var.get(), "placeholder")),
            export_pages=self.export_pages_var.get(),
            export_diagrams=self.export_diagrams_var.get(),
        )

    def output_options(self) -> OutputOptions:
        """Return the output shaping settings currently selected."""
        return OutputOptions(
            page_anchors=self.page_anchors_var.get(),
            infer_headings=self.infer_headings_var.get(),
            front_matter=self.front_matter_var.get(),
        )

    def collision_policy(self) -> CollisionPolicy:
        """Return the policy for an output file that already exists."""
        return cast("CollisionPolicy", self.collision_var.get())

    def output_dir(self) -> str:
        """Return the selected output folder, which may be empty."""
        return self.output_var.get()

    def set_output_dir(self, folder: str) -> None:
        """Set the selected output folder."""
        self.output_var.set(folder)

    def apply_recommendation(self, recommendation: Recommendation) -> None:
        """Set every control to what analysis recommends.

        Called only when the user presses Apply. The conversion is not started: the point of
        setting the controls rather than converting directly is that the user sees what changed
        and can undo any of it before committing.

        Args:
            recommendation: The settings to adopt.
        """
        self.ocr_var.set(recommendation.ocr.enabled)
        self.mode_var.set(recommendation.ocr.mode)
        self.tables_var.set(recommendation.ocr.tables)
        self.mark_var.set(recommendation.ocr.mark)
        self.image_mode_var.set(
            IMAGE_MODE_LABELS.get(recommendation.images.mode, IMAGE_MODE_LABELS["placeholder"])
        )
        self.export_pages_var.set(recommendation.images.export_pages)
        self.export_diagrams_var.set(recommendation.images.export_diagrams)
        self.page_anchors_var.set(recommendation.output.page_anchors)
        self.infer_headings_var.set(recommendation.output.infer_headings)
        self.front_matter_var.set(recommendation.output.front_matter)

    def recommendation(self) -> Recommendation:
        """Return the settings currently selected, in the advisor's shape."""
        return Recommendation(
            ocr=self.ocr_options(), images=self.image_options(), output=self.output_options()
        )

    def apply_to(self, settings: Settings) -> None:
        """Copy the current selections into *settings*."""
        settings.ocr_enabled = self.ocr_var.get()
        settings.ocr_mode = self.mode_var.get()
        settings.ocr_tables = self.tables_var.get()
        settings.ocr_mark = self.mark_var.get()
        settings.image_mode = self.image_options().mode
        settings.export_pages = self.export_pages_var.get()
        settings.export_diagrams = self.export_diagrams_var.get()
        settings.page_anchors = self.page_anchors_var.get()
        settings.infer_headings = self.infer_headings_var.get()
        settings.front_matter = self.front_matter_var.get()
        settings.collision = self.collision_var.get()
        settings.recursive = self.recursive_var.get()
        settings.output_dir = self.output_var.get()

    def sync_dependent_controls(self, *, locked: bool = False) -> None:
        """Enable or disable options whose parent option is not selected.

        Args:
            locked: When True, leave every control as it is, because a conversion is running and
                the state machine owns the enabled state.
        """
        if locked:
            return
        recognising = self.ocr_var.get()
        for widget in (self.auto_radio, self.force_radio, self.tables_check, self.mark_check):
            widget.configure(state="normal" if recognising else "disabled")

        exporting = self.image_options().export
        for widget in (self.export_pages_check, self.export_diagrams_check):
            widget.configure(state="normal" if exporting else "disabled")

    def _handle_change(self, *_args: object) -> None:
        """Forward a variable change to the owner."""
        self._on_change()
