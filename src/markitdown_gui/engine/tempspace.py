"""Temporary working directories for conversions that cannot run entirely in memory.

Three operations require a scratch directory: recursion into ZIP archives, some Outlook message
extraction paths, and rasterising very large PDFs for OCR. All other conversion happens in
memory.

Guarantees provided by this module:

* One directory per conversion run, created beneath the user's own temporary directory with an
  unpredictable name.
* Removal in a ``finally`` block, so teardown occurs on success, on handled error and on
  unhandled exception alike.
* An ``atexit`` hook removes any directory still open at interpreter shutdown.
* :func:`sweep_orphans` removes directories left by a process that was killed, which no
  in-process handler can catch.
* No temporary file is created outside these directories.

Verified by ``tests/test_compliance_a2_retention.py``.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from .safelog import get_logger

_log = get_logger(__name__)

#: Prefix identifying directories created by this application, so the sweep touches no others.
PREFIX = "mdgui-run-"

#: Age beyond which an orphaned run directory is removed by the startup sweep, in seconds.
ORPHAN_AGE_SECONDS = 6 * 3600

#: Run directories currently open, for the shutdown hook.
_live: set[Path] = set()


def _destroy(path: Path) -> None:
    """Remove *path* and its contents as completely as the platform permits.

    Never raises: a teardown failure must not mask the error that triggered it.

    Args:
        path: Directory to remove.
    """
    if not path.exists():
        return
    try:
        # Clear read-only attributes, which would otherwise defeat removal on Windows.
        for child in path.rglob("*"):
            with suppress(OSError):
                if child.is_file():
                    child.chmod(0o600)
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        _log.warning("Temporary directory could not be fully removed")
    finally:
        _live.discard(path)


@atexit.register
def _cleanup_at_exit() -> None:
    """Remove every run directory still open at interpreter shutdown."""
    for path in list(_live):
        _destroy(path)


def sweep_orphans() -> int:
    """Remove run directories left behind by a process that did not shut down cleanly.

    Only directories carrying :data:`PREFIX` and older than :data:`ORPHAN_AGE_SECONDS` are
    removed, so a concurrently running second instance is never disturbed.

    Returns:
        The number of directories removed.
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
            if now - path.stat().st_mtime < ORPHAN_AGE_SECONDS:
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
    """Create a temporary directory for one conversion run and remove it on exit.

    The yielded directory is the only permitted location for temporary files during the run.

    Yields:
        The created directory, which exists for the duration of the context.
    """
    root = Path(tempfile.gettempdir())
    path = root / f"{PREFIX}{uuid.uuid4().hex}"
    # Mode 0o700 is owner-only. On Windows the directory inherits the user profile's
    # restricted ACLs, which are already confined to the current user.
    path.mkdir(mode=0o700, parents=True, exist_ok=False)
    _live.add(path)
    try:
        yield path
    finally:
        _destroy(path)


def live_count() -> int:
    """Return the number of run directories currently open."""
    return len(_live)
