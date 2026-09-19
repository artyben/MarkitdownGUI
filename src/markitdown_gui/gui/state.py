"""Locking of the interface while a conversion runs.

Locking is centralised here rather than expressed as enable and disable calls spread through the
interface. Scattered calls are how a control comes to be missed, and how an error path leaves the
window permanently disabled. One object owns the transitions, and every lockable widget is
registered with it once.

States::

    IDLE -> RUNNING   -> IDLE
                      -> CANCELLING -> IDLE
         -> ANALYSING -> IDLE
                      -> CANCELLING -> IDLE

Analysis locks the interface exactly as conversion does, and is cancelled the same way. It is a
distinct state only because the interface says something different while it is running.
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from contextlib import suppress
from enum import Enum, auto


class UiState(Enum):
    """Whether the interface is accepting input."""

    #: No conversion running; all controls available.
    IDLE = auto()
    #: Conversion running; controls locked and Cancel available.
    RUNNING = auto()
    #: Analysis running; controls locked and Cancel available.
    ANALYSING = auto()
    #: Cancellation requested; controls locked and Cancel no longer available.
    CANCELLING = auto()


class StateMachine:
    """Owns the locked state of the interface."""

    def __init__(self, on_change: Callable[[UiState], None] | None = None) -> None:
        """Construct the state machine in the idle state.

        Args:
            on_change: Called after every transition with the new state.
        """
        self._state = UiState.IDLE
        self._lockable: list[tk.Widget] = []
        self._cancel_widgets: list[tk.Widget] = []
        self._on_change = on_change

    def register_lockable(self, *widgets: tk.Widget) -> None:
        """Register widgets to be disabled while a conversion runs."""
        self._lockable.extend(widgets)

    def register_cancel(self, *widgets: tk.Widget) -> None:
        """Register widgets to be enabled only while a conversion runs."""
        self._cancel_widgets.extend(widgets)

    @property
    def state(self) -> UiState:
        """Return the current state."""
        return self._state

    @property
    def is_busy(self) -> bool:
        """Return whether work is running or being cancelled."""
        return self._state in (UiState.RUNNING, UiState.ANALYSING, UiState.CANCELLING)

    def to_running(self) -> None:
        """Enter the running state, locking the interface."""
        self._set(UiState.RUNNING)

    def to_analysing(self) -> None:
        """Enter the analysing state, locking the interface."""
        self._set(UiState.ANALYSING)

    def to_cancelling(self) -> None:
        """Enter the cancelling state.

        Ignored unless work is under way, so a repeated Cancel is harmless.
        """
        if self._state in (UiState.RUNNING, UiState.ANALYSING):
            self._set(UiState.CANCELLING)

    def to_idle(self) -> None:
        """Return to the idle state, unlocking the interface."""
        self._set(UiState.IDLE)

    def _set(self, state: UiState) -> None:
        """Apply *state* to every registered widget and notify the owner."""
        self._state = state
        locked = self.is_busy

        for widget in self._lockable:
            _set_enabled(widget, enabled=not locked)

        # Cancel is available while work runs, but not once cancellation is already under way.
        for widget in self._cancel_widgets:
            _set_enabled(widget, enabled=state in (UiState.RUNNING, UiState.ANALYSING))

        if self._on_change:
            self._on_change(state)


def _set_enabled(widget: tk.Widget, *, enabled: bool) -> None:
    """Enable or disable *widget*, tolerating widgets that have no state option."""
    with suppress(tk.TclError):
        widget["state"] = "normal" if enabled else "disabled"
