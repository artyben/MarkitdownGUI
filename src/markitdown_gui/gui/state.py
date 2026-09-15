"""UI lock state machine — specification §8.3.

Locking is centralised here rather than expressed as enable/disable calls scattered through the
interface. Scattered calls are how a control gets missed, and how an error path leaves the window
permanently stuck in a disabled state. One object owns the transitions, and every lockable widget
is registered with it once.

States::

    IDLE -> RUNNING -> IDLE
                    -> CANCELLING -> IDLE
"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from enum import Enum, auto


class UiState(Enum):
    IDLE = auto()
    RUNNING = auto()
    CANCELLING = auto()


class StateMachine:
    """Owns the interface's locked/unlocked state.

    Widgets registered as *lockable* are disabled for the whole of RUNNING and CANCELLING.
    The cancel button is handled separately: it is the one control that becomes active when a
    run starts, and inactive again once cancellation is under way.
    """

    def __init__(self, on_change: Callable[[UiState], None] | None = None):
        self._state = UiState.IDLE
        self._lockable: list[tk.Widget] = []
        self._cancel_widgets: list[tk.Widget] = []
        self._on_change = on_change

    # -- registration ------------------------------------------------------------------

    def register_lockable(self, *widgets: tk.Widget) -> None:
        """Widgets disabled while a conversion runs."""
        self._lockable.extend(widgets)

    def register_cancel(self, *widgets: tk.Widget) -> None:
        """Widgets active only while a conversion runs."""
        self._cancel_widgets.extend(widgets)

    # -- state -------------------------------------------------------------------------

    @property
    def state(self) -> UiState:
        return self._state

    @property
    def is_busy(self) -> bool:
        return self._state in (UiState.RUNNING, UiState.CANCELLING)

    def to_running(self) -> None:
        self._set(UiState.RUNNING)

    def to_cancelling(self) -> None:
        # Only meaningful from RUNNING; ignore stray calls rather than raise, since this can be
        # driven by a double-click on Cancel.
        if self._state is UiState.RUNNING:
            self._set(UiState.CANCELLING)

    def to_idle(self) -> None:
        self._set(UiState.IDLE)

    # -- application -------------------------------------------------------------------

    def _set(self, state: UiState) -> None:
        self._state = state
        locked = self.is_busy

        for widget in self._lockable:
            _set_enabled(widget, not locked)

        # Cancel is available while running, but not once cancellation is already requested.
        for widget in self._cancel_widgets:
            _set_enabled(widget, state is UiState.RUNNING)

        if self._on_change:
            self._on_change(state)


def _set_enabled(widget: tk.Widget, enabled: bool) -> None:
    """Enable or disable a widget, tolerating those that do not support ``state``."""
    try:
        widget.configure(state=("normal" if enabled else "disabled"))
    except tk.TclError:
        pass
