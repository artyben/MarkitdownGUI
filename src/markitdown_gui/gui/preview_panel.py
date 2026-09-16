"""Right pane: the converted Markdown.

Content is rendered from memory. Nothing is written to disk to support the preview.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk


class PreviewPanel(ttk.LabelFrame):
    """Displays the Markdown produced for the selected file."""

    def __init__(self, parent: tk.Misc, *, on_open_output: Callable[[], None]) -> None:
        """Construct the panel.

        Args:
            parent: Containing widget.
            on_open_output: Called when the user asks to open the output folder.
        """
        super().__init__(parent, text="Markdown preview", padding=8)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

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
        self.open_output_button = ttk.Button(bar, text="Open output folder", command=on_open_output)
        self.open_output_button.grid(row=0, column=0)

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
        """Enable or disable the button that opens the output folder."""
        self.open_output_button.configure(state="normal" if available else "disabled")
