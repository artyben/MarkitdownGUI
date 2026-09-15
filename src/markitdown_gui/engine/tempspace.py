"""Temporary file lifecycle — Requirement A2.

Three operations cannot be performed purely in memory: ZIP recursion, some ``.msg`` extraction
paths, and rasterising very large PDFs for OCR. For those, and only those, a single temp
directory is created per conversion run.

Guarantees:

* One directory per run, beneath the user's own ``%TEMP%``, with an unpredictable name.
* Removed in a ``finally`` block — so teardown happens on success, on handled error, and on
  unhandled exception alike.
* An ``atexit`` hook removes any run directory still live at interpreter shutdown.
* A startup sweep removes directories orphaned by a hard kill (task-manager termination, power
  loss), which no in-process handler can catch.
* **No temporary file is created outside this directory**, and none is created in the
  installation directory or the output directory.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .safelog import get_logger

_log = get_logger(__name__)

#: Distinctive prefix so the sweep can recognise our own directories and nothing else.
PREFIX = "mdgui-run-"

#: Orphans older than this are removed by the startup sweep.
_ORPHAN_AGE_SECONDS = 6 * 3600

#: Live run directories, for the atexit hook.
_live: set[Path] = set()


def _destroy(path: Path) -> None:
    """Remove *path* as completely as the platform permits. Never raises."""
    if not path.exists():
        return
    try:
        # Clear read-only attributes that would otherwise defeat rmtree on Windows.
        for child in path.rglob("*"):
            try:
                if child.is_file():
                    os.chmod(child, 0o600)
            except OSError:
                pass
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        # Never propagate: teardown failure must not mask the original error.
        _log.warning("Temporary directory could not be fully removed")
    finally:
        _live.discard(path)


@atexit.register
def _cleanup_at_exit() -> None:
    for path in list(_live):
        _destroy(path)


def sweep_orphans() -> int:
    """Remove run directories left behind by a previous hard kill.

    Called once at application startup. Returns the number removed. Only touches directories
    matching our own prefix that are older than the orphan threshold, so a concurrently running
    second instance is never disturbed.
    """
    removed = 0
    root = Path(tempfile.gettempdir())
    now = time.time()
    try:
        candidates = list(root.glob(f"{PREFIX}*"))
    except OSError:
        return 0

    for path in candidates:
        if not path.is_dir() or path in _live:
            continue
        try:
            if now - path.stat().st_mtime < _ORPHAN_AGE_SECONDS:
                continue
        except OSError:
            continue
        _destroy(path)
        removed += 1

    if removed:
        _log.info("Startup sweep removed %d orphaned temporary directories", removed)
    return removed


@contextmanager
def run_space() -> Iterator[Path]:
    """Create a per-run temporary directory, guaranteed to be removed on exit.

    Usage::

        with run_space() as tmp:
            ...            # tmp is the ONLY permitted location for temporary files
        # tmp no longer exists, whatever happened inside
    """
    root = Path(tempfile.gettempdir())
    path = root / f"{PREFIX}{uuid.uuid4().hex}"
    # mode=0o700: owner-only. On Windows this inherits default per-user ACLs, which are
    # already restricted to the user's own profile.
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    _live.add(path)
    try:
        yield path
    finally:
        _destroy(path)


def live_count() -> int:
    """Number of run directories currently open. Used by tests to assert teardown."""
    return len(_live)
