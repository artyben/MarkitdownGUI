"""Keeping the machine awake while a long conversion runs.

A corporate laptop suspends on its lid closing or after an idle timeout, and corporate policy
usually enforces both. A conversion of a large library takes hours, and the user is not sitting
at the machine for them; a run started at the end of the day will otherwise be interrupted by
the machine going to sleep. The process survives suspension, but the run does not finish when
it was expected to, which for an overnight job is the same as failing.

Windows provides for exactly this: a thread may declare that work is in progress, which holds
off the idle timers. The declaration is per-thread and is released by the same thread, so this
is used from the worker thread that runs the conversion.

What this does not do
---------------------

It holds off the *idle* timeout only. It does not prevent the user closing the lid, does not
prevent a policy-enforced or administrator-initiated sleep, and does not keep the display on:
the request is for the system to stay up, not the screen. So the guide still tells the user
that the machine must stay awake for a long run. This removes the commonest cause of an
interrupted conversion rather than guaranteeing that none can occur.

No permissions are involved. The call affects only the calling process's own thread and needs
no elevation, which is why it is acceptable under constraint A4.
"""

from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import TYPE_CHECKING

from .safelog import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

_log = get_logger(__name__)

#: Flags for ``SetThreadExecutionState``. CONTINUOUS makes the state persist until it is
#: cleared rather than resetting the idle timers once; SYSTEM_REQUIRED keeps the machine from
#: sleeping. ES_DISPLAY_REQUIRED is deliberately not used: there is nothing to look at.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001

#: Returned by ``SetThreadExecutionState`` when the request was refused.
_FAILED = 0


def _set_state(flags: int) -> bool:
    """Ask Windows for an execution state on the calling thread.

    Args:
        flags: The ``ES_`` flags to request.

    Returns:
        Whether the request was accepted. False on any platform that is not Windows, and on
        any failure: this is a convenience, and nothing here may stop a conversion.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes  # noqa: PLC0415  (deferred: platform-specific)

        kernel32 = ctypes.windll.kernel32
        # Declared explicitly. Without argtypes a flag word with the high bit set is passed as
        # a signed int and truncated, which is the defect this project already met once in
        # tools/profile_performance.py.
        kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
        kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
        previous: int = kernel32.SetThreadExecutionState(flags)
    except Exception:  # noqa: BLE001  (contained: sleep prevention is not worth a failed run)
        _log.debug("The system could not be asked to stay awake")
        return False
    return previous != _FAILED


@contextmanager
def keep_awake() -> Iterator[bool]:
    """Ask the machine not to sleep for the duration of the block.

    Must be entered and left on the same thread, because the execution state belongs to the
    thread that set it.

    Yields:
        Whether the request was accepted, so a caller may tell the user it was not.
    """
    granted = _set_state(_ES_CONTINUOUS | _ES_SYSTEM_REQUIRED)
    try:
        yield granted
    finally:
        if granted:
            # Clearing the flags releases the request; the idle timers resume from now.
            _set_state(_ES_CONTINUOUS)
