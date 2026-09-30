"""Right pane: the converted Markdown.

Content is rendered from memory. Nothing is written to disk to support the preview.

The button beneath the preview copies the output folder's path to the clipboard rather than
opening the folder. Opening it would mean launching Windows Explorer, and the application
launches no other program: every route to Explorer from Python goes through the Windows shell,
and a process launch in the shipped product is a capability a reviewer has to account for. The
user pastes the path into Explorer's address bar instead, which costs them one keystroke.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

#: How long the confirmation beside the button stays visible, in milliseconds.
_CONFIRMATION_MS = 2500


class PreviewPanel(ttk.LabelFrame):
    """Displays the Markdown produced for the selected file."""

    def __init__(self, parent: tk.Misc, *, on_copy_output_path: Callable[[], bool]) -> None:
        """Construct the panel.

        Args:
            parent: Containing widget.
            on_copy_output_path: Called when the user asks to copy the output folder's path.
                Returns whether a path was copied, so the panel can confirm it.
        """
        super().__init__(parent, text="Markdown preview", padding=8)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self._on_copy_output_path = on_copy_output_path
        self._clear_job: str | None = None

        self._text = tk.Text(
            self,
            wrap="word",
            font=("Consolas", 10),
            undo=False,
            background="#fcfcfc",
            relief="flat",
            borderwidth=1,
        )
        self._text.grid(row=0, column=0, sticky="nsew")

        scroll = ttk.Scrollbar(self, orient="vertical", command=self._text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self._text.configure(yscrollcommand=scroll.set, state="disabled")

        bar = ttk.Frame(self)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.copy_output_button = ttk.Button(
            bar, text="Copy output folder path", command=self._copy_output_path
        )
        self.copy_output_button.grid(row=0, column=0)
        self.confirmation_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.confirmation_var).grid(row=0, column=1, padx=(10, 0))

    def show(self, text: str) -> None:
        """Replace the displayed content.

        Args:
            text: Content to display. An empty string clears the pane.
        """
        self._text.configure(state="normal")
        self._text.delete("1.0", "end")
        if text:
            self._text.insert("1.0", text)
        self._text.configure(state="disabled")

    def set_output_available(self, available: bool) -> None:
        """Enable or disable the button that copies the output folder's path."""
        self.copy_output_button.configure(state="normal" if available else "disabled")

    def _copy_output_path(self) -> None:
        """Copy the path and say so, because nothing else on screen changes."""
        if not self._on_copy_output_path():
            return
        self.confirmation_var.set("Copied. Paste it into File Explorer's address bar.")
        if self._clear_job is not None:
            self.after_cancel(self._clear_job)
        self._clear_job = self.after(_CONFIRMATION_MS, self._clear_confirmation)

    def _clear_confirmation(self) -> None:
        """Remove the confirmation."""
        self.confirmation_var.set("")
        self._clear_job = None
