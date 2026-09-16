"""Left pane: the list of files to convert.

Every file in a selection is listed, including those that will not be converted, each with the
reason. Unsupported files are shown rather than silently omitted, so a partially convertible
folder holds no surprises.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk

from .models import ItemStatus, QueueItem

#: Foreground colours by status. The status text is the primary signal; colour reinforces it.
_STATUS_TAGS: dict[ItemStatus, str] = {
    ItemStatus.SKIPPED: "skipped",
    ItemStatus.FAILED: "failed",
    ItemStatus.DONE: "done",
}

_TAG_COLOURS: dict[str, str] = {
    "skipped": "#8a8a8a",
    "failed": "#b00020",
    "done": "#1b6e2e",
}


@dataclass(frozen=True)
class QueueCallbacks:
    """Actions the queue panel reports back to its owner."""

    #: Called when the user asks to add individual files.
    on_add_files: Callable[[], None]
    #: Called when the user asks to add a folder.
    on_add_folder: Callable[[], None]
    #: Called when the user removes the selected rows.
    on_remove: Callable[[], None]
    #: Called when the user clears the queue.
    on_clear: Callable[[], None]
    #: Called with the index of the row the user selected.
    on_select: Callable[[int], None]


class QueuePanel(ttk.LabelFrame):
    """Displays the conversion queue and the controls that populate it."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        recursive_var: tk.BooleanVar,
        callbacks: QueueCallbacks,
    ) -> None:
        """Construct the panel.

        Args:
            parent: Containing widget.
            recursive_var: Variable backing the sub-folder checkbox.
            callbacks: Actions reported back to the owner.
        """
        super().__init__(parent, text="Input files", padding=8)
        self._on_select = callbacks.on_select
        self.summary_var = tk.StringVar(value="No files selected.")

        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)

        ttk.Label(self, textvariable=self.summary_var, foreground="#444").grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )

        holder = ttk.Frame(self)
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
        self.tree.bind("<<TreeviewSelect>>", self._handle_select)

        for tag, colour in _TAG_COLOURS.items():
            self.tree.tag_configure(tag, foreground=colour)

        buttons = ttk.Frame(self)
        buttons.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        self.add_files_button = ttk.Button(
            buttons, text="Add files…", command=callbacks.on_add_files
        )
        self.add_folder_button = ttk.Button(
            buttons, text="Add folder…", command=callbacks.on_add_folder
        )
        self.remove_button = ttk.Button(buttons, text="Remove", command=callbacks.on_remove)
        self.clear_button = ttk.Button(buttons, text="Clear", command=callbacks.on_clear)
        for column, button in enumerate(
            (self.add_files_button, self.add_folder_button, self.remove_button, self.clear_button)
        ):
            button.grid(row=0, column=column, padx=(0, 6))

        self.recursive_check = ttk.Checkbutton(
            self, text="Include sub-folders", variable=recursive_var
        )
        self.recursive_check.grid(row=3, column=0, sticky="w", pady=(6, 0))

    def lockable_widgets(self) -> tuple[tk.Widget, ...]:
        """Return the widgets disabled while a conversion is running."""
        return (
            self.add_files_button,
            self.add_folder_button,
            self.remove_button,
            self.clear_button,
            self.recursive_check,
        )

    def selected_indices(self) -> list[int]:
        """Return the indices of the currently selected rows."""
        return [int(iid) for iid in self.tree.selection()]

    def refresh(self, items: list[QueueItem]) -> None:
        """Rebuild the whole list from *items*."""
        self.tree.delete(*self.tree.get_children())
        for index, item in enumerate(items):
            tag = _STATUS_TAGS.get(item.status)
            self.tree.insert(
                "",
                "end",
                iid=str(index),
                text=item.path.name,
                values=(_status_text(item),),
                tags=(tag,) if tag else (),
            )
        self._refresh_summary(items)

    def update_row(self, index: int, item: QueueItem) -> None:
        """Update one row in place and scroll it into view."""
        tag = _STATUS_TAGS.get(item.status)
        try:
            self.tree.item(str(index), values=(_status_text(item),), tags=(tag,) if tag else ())
            self.tree.see(str(index))
        except tk.TclError:
            # The row has been removed since the event was queued.
            return

    def _refresh_summary(self, items: list[QueueItem]) -> None:
        """Update the line describing what the selection contains."""
        if not items:
            self.summary_var.set("No files selected.")
            return
        convertible = sum(1 for item in items if item.convertible)
        skipped = len(items) - convertible
        parts = [f"{convertible} file{'s' if convertible != 1 else ''} will be converted"]
        if skipped:
            parts.append(f"{skipped} will be skipped (unsupported)")
        self.summary_var.set(" · ".join(parts))

    def _handle_select(self, _event: tk.Event[tk.Misc]) -> None:
        """Forward the selected row's index to the owner."""
        selection = self.tree.selection()
        if selection:
            self._on_select(int(selection[0]))


def _status_text(item: QueueItem) -> str:
    """Return the status column text for *item*.

    Detail is shown whenever present, for every status. A converted file's detail carries its
    conversion notes, which are as useful to the user as a failure reason.
    """
    if item.detail:
        return f"{item.status.value} — {item.detail}"
    return item.status.value
