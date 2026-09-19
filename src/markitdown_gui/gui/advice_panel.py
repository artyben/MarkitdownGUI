"""The panel that shows what analysis found, and offers to act on it.

The panel appears only after an analysis and is dismissible, because advice the user has read
and decided against should not go on occupying the window. It states what was observed before
it states what it recommends, so the recommendation can be judged rather than merely obeyed,
and it shows the estimated duration both with the advice taken and with it ignored, so the
cost of following it is visible before it is paid.

Applying a recommendation sets the controls; it does not start a conversion. See
:meth:`markitdown_gui.gui.controls.ControlsPanel.apply_recommendation`.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk

from ..engine.advisor import Advice, Recommendation, summarise
from ..engine.estimate import format_duration

#: How each severity is shown. A word rather than a coloured icon, because the interface uses
#: the platform theme and a colour that reads as a warning in one theme reads as decoration in
#: another.
_MARKS: dict[str, str] = {"information": "·", "caution": "!", "warning": "!!"}

#: Height of the findings area, in text lines. Enough for a batch's worth of findings without
#: the panel taking the window over; longer analyses scroll.
_FINDINGS_HEIGHT = 9


class AdvicePanel(ttk.LabelFrame):
    """Displays the result of an analysis."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        on_apply: Callable[[Recommendation], None],
        on_dismiss: Callable[[], None],
    ) -> None:
        """Construct the panel, hidden until an analysis completes.

        Args:
            parent: Containing widget.
            on_apply: Called with the recommendation when the user accepts it.
            on_dismiss: Called when the user dismisses the panel.
        """
        super().__init__(parent, text="Analysis", padding=8)
        self._on_apply = on_apply
        self._on_dismiss = on_dismiss
        self._recommendation: Recommendation | None = None

        self.columnconfigure(0, weight=1)

        self.summary_var = tk.StringVar()
        ttk.Label(self, textvariable=self.summary_var).grid(row=0, column=0, sticky="w")

        self.findings = tk.Text(
            self, height=_FINDINGS_HEIGHT, wrap="word", relief="flat", state="disabled"
        )
        self.findings.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.findings.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=(6, 0))
        self.findings.configure(yscrollcommand=scroll.set)

        self.recommended_var = tk.StringVar()
        ttk.Label(self, textvariable=self.recommended_var, wraplength=760, justify="left").grid(
            row=2, column=0, sticky="w", pady=(6, 0)
        )
        self.timing_var = tk.StringVar()
        ttk.Label(self, textvariable=self.timing_var).grid(row=3, column=0, sticky="w")

        buttons = ttk.Frame(self)
        buttons.grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.apply_button = ttk.Button(
            buttons, text="Apply recommendation", command=self._apply, padding=(10, 4)
        )
        self.apply_button.grid(row=0, column=0)
        ttk.Button(buttons, text="Dismiss", command=self._dismiss, padding=(10, 4)).grid(
            row=0, column=1, padx=(8, 0)
        )

    def show(self, advices: list[Advice], combined: Recommendation) -> None:
        """Display the result of an analysis.

        Args:
            advices: What was found, one entry per document examined.
            combined: The single recommendation covering them all, which Apply would set.
        """
        self._recommendation = combined
        usable = [advice for advice in advices if advice.ok]
        sampled = sum(advice.pages_sampled for advice in usable)
        total = sum(advice.pages_total for advice in usable)

        self.summary_var.set(_summary_line(len(advices), sampled, total))
        self._write_findings(advices)
        self.recommended_var.set(f"Recommended:  {summarise(combined)}")
        self.timing_var.set(_timing_line(usable))
        self.apply_button.state(["!disabled"] if usable else ["disabled"])

    def _write_findings(self, advices: list[Advice]) -> None:
        """Fill the findings area."""
        self.findings.configure(state="normal")
        self.findings.delete("1.0", "end")
        for advice in advices:
            if not advice.ok:
                self.findings.insert("end", f"{advice.path.name}: {advice.error}\n")
                continue
            if len(advices) > 1:
                self.findings.insert("end", f"{advice.path.name} — {advice.profile_name}\n")
            for finding in advice.findings:
                mark = _MARKS.get(finding.severity, "·")
                self.findings.insert("end", f"  {mark}  {finding.message}\n")
            self.findings.insert("end", "\n")
        self.findings.configure(state="disabled")

    def _apply(self) -> None:
        """Adopt the recommendation and close the panel."""
        if self._recommendation is not None:
            self._on_apply(self._recommendation)
        self._dismiss()

    def _dismiss(self) -> None:
        """Close the panel without changing anything."""
        self._recommendation = None
        self._on_dismiss()


def _summary_line(documents: int, sampled: int, total: int) -> str:
    """Return the heading, which says how much of the document the advice rests on."""
    subject = "1 document" if documents == 1 else f"{documents} documents"
    if not total:
        return f"Analysis of {subject}"
    if sampled >= total:
        return f"Analysis of {subject} · all {total:,} pages examined"
    return f"Analysis of {subject} · {sampled:,} of {total:,} pages examined"


def _timing_line(advices: list[Advice]) -> str:
    """Return the line comparing the two predicted durations.

    The comparison is the point: a recommendation that doubles the conversion time is worth
    knowing about before it is accepted.
    """
    if not advices:
        return ""
    recommended = sum(advice.estimate_seconds for advice in advices)
    current = sum(advice.estimate_seconds_current for advice in advices)
    return (
        f"Estimated:    {format_duration(recommended)} as recommended, "
        f"{format_duration(current)} as currently set"
    )
