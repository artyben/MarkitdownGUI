"""Bottom pane: the time estimate, progress bars and Cancel.

Two bars are shown. The first reports progress through the document currently being converted,
by page where the format has pages. The second reports progress through the batch and appears
only when more than one file is queued, since a bar that can read only 0% or 100% conveys
nothing.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

#: Width, in characters, of the status labels beside each bar. Fixed so the bars do not resize
#: as the text changes.
_STATUS_WIDTH = 42


class ProgressPanel(ttk.Frame):
    """Displays conversion progress and the control that stops it."""

    def __init__(self, parent: tk.Misc, *, on_cancel: Callable[[], None]) -> None:
        """Construct the panel.

        Args:
            parent: Containing widget.
            on_cancel: Called when the user asks to stop the conversion.
        """
        super().__init__(parent)
        self.estimate_var = tk.StringVar(value="")
        self.file_status_var = tk.StringVar(value="Ready.")
        self.batch_status_var = tk.StringVar(value="")

        self.columnconfigure(0, weight=1)

        ttk.Label(self, textvariable=self.estimate_var, foreground="#333").grid(
            row=0, column=0, sticky="w"
        )

        file_row = ttk.Frame(self)
        file_row.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        file_row.columnconfigure(0, weight=1)
        self.file_bar = ttk.Progressbar(file_row, mode="determinate", maximum=100)
        self.file_bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            file_row, textvariable=self.file_status_var, width=_STATUS_WIDTH, anchor="w"
        ).grid(row=0, column=1, padx=(10, 0))

        self._batch_row = ttk.Frame(self)
        self._batch_row.grid(row=2, column=0, sticky="ew", pady=(4, 0))
        self._batch_row.columnconfigure(0, weight=1)
        self.batch_bar = ttk.Progressbar(self._batch_row, mode="determinate", maximum=100)
        self.batch_bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(
            self._batch_row, textvariable=self.batch_status_var, width=_STATUS_WIDTH, anchor="w"
        ).grid(row=0, column=1, padx=(10, 0))
        self._batch_row.grid_remove()

        self.cancel_button = ttk.Button(self, text="Cancel", command=on_cancel, state="disabled")
        self.cancel_button.grid(row=3, column=0, sticky="e", pady=(6, 0))

    def set_batch_bar_visible(self, visible: bool) -> None:
        """Show or hide the batch progress bar."""
        if visible:
            self._batch_row.grid()
        else:
            self._batch_row.grid_remove()

    def set_estimate(self, text: str) -> None:
        """Set the estimated-time line. An empty string clears it."""
        self.estimate_var.set(text)

    def begin_batch(self, total: int) -> None:
        """Reset both bars at the start of a conversion.

        Args:
            total: Number of files to be converted.
        """
        self.file_bar["value"] = 0
        self.batch_bar["value"] = 0
        self.batch_status_var.set(f"0 of {total} files")

    def set_file_progress(self, fraction: float, status: str) -> None:
        """Update the current-document bar.

        Args:
            fraction: Completion between 0.0 and 1.0.
            status: Text describing what is happening.
        """
        self.file_bar["value"] = max(0.0, min(1.0, fraction)) * 100
        self.file_status_var.set(status)

    def set_batch_progress(self, position: int, total: int) -> None:
        """Update the batch bar.

        Args:
            position: Number of files finished.
            total: Number of files in the batch.
        """
        if total <= 0:
            return
        self.batch_bar["value"] = (position / total) * 100
        self.batch_status_var.set(f"{position} of {total} files")

    def set_status(self, text: str) -> None:
        """Set the text beside the current-document bar."""
        self.file_status_var.set(text)

    def finish(self, message: str, *, completed: bool) -> None:
        """Report the end of a conversion.

        Args:
            message: Summary to display.
            completed: Whether the batch ran to completion, in which case the batch bar is
                filled. After a cancellation it is left where it stopped.
        """
        self.file_status_var.set(message)
        if completed:
            self.batch_bar["value"] = 100
