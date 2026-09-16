"""Interface behaviour, driven without a user.

The window is constructed and operated programmatically. Tk's event loop is advanced by calling
``update`` rather than ``mainloop``, so the tests remain deterministic.

These tests require a display. They are skipped where none is available.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from markitdown_gui.gui import settings as settings_module
from markitdown_gui.gui.models import IMAGE_MODE_LABELS, ItemStatus
from markitdown_gui.gui.settings import Settings

if TYPE_CHECKING:
    from markitdown_gui.gui.app import App

# The interface requires Tk. Where it is unavailable the whole module is skipped. The application
# window is imported only after this check, because importing it requires Tk.
tkinter = pytest.importorskip("tkinter")


@pytest.fixture(scope="module")
def tk_root() -> Iterator[tkinter.Tk]:
    """Provide one Tk root for the whole module.

    Creating and destroying a root per test is unreliable, so a single root is shared and each
    test builds its own window on it.
    """
    root = tkinter.Tk()
    root.geometry("1180x820")
    try:
        yield root
    finally:
        root.destroy()


@pytest.fixture
def app(tk_root: tkinter.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[App]:
    """Construct the window with settings redirected to a temporary location.

    Redirecting the settings path keeps the test from reading or writing the real user profile.
    """
    from markitdown_gui.gui.app import App  # noqa: PLC0415  (deferred: requires Tk)

    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_module, "settings_dir", lambda: tmp_path)
    monkeypatch.setattr(settings_module, "settings_path", lambda: settings_file)

    window = App(tk_root)
    try:
        yield window
    finally:
        window.shutdown()
        window.destroy()


def pump(window: App, seconds: float) -> None:
    """Advance Tk's event loop for *seconds*."""
    end = time.time() + seconds
    while time.time() < end:
        window.root.update()
        time.sleep(0.02)


def run_to_completion(window: App, timeout: float = 300.0) -> None:
    """Advance the event loop until the conversion finishes or *timeout* elapses."""
    deadline = time.time() + timeout
    while window.ui_state.is_busy and time.time() < deadline:
        window.root.update()
        time.sleep(0.05)


# --- queue ---------------------------------------------------------------------------------


def test_scanning_lists_convertible_and_skipped_files(app: App, corpus: Path) -> None:
    app._ingest([corpus])
    pump(app, 0.2)

    skipped = [item for item in app.items if item.status is ItemStatus.SKIPPED]
    assert app.items, "the queue should be populated"
    assert skipped, "unsupported files must be listed, not silently omitted"
    assert all(item.detail for item in skipped), "every skipped file needs a reason"
    assert "will be converted" in app.queue_panel.summary_var.get()


def test_batch_bar_appears_only_for_multiple_files(app: App, corpus: Path) -> None:
    app._ingest([corpus / "readme.txt"])
    pump(app, 0.1)
    assert not app.progress._batch_row.winfo_ismapped()

    app._ingest([corpus])
    pump(app, 0.1)
    assert app.progress._batch_row.winfo_ismapped()


def test_clearing_empties_the_queue(app: App, corpus: Path) -> None:
    app._ingest([corpus])
    pump(app, 0.1)
    app._clear()
    pump(app, 0.1)
    assert app.items == []
    assert app.queue_panel.summary_var.get() == "No files selected."


# --- options -------------------------------------------------------------------------------


def test_recognition_sub_options_follow_the_parent_option(app: App) -> None:
    app.controls.ocr_var.set(False)
    pump(app, 0.1)
    assert str(app.controls.auto_radio.cget("state")) == "disabled"

    app.controls.ocr_var.set(True)
    pump(app, 0.1)
    assert str(app.controls.auto_radio.cget("state")) == "normal"


def test_export_sub_options_follow_the_image_mode(app: App) -> None:
    app.controls.image_mode_var.set(IMAGE_MODE_LABELS["placeholder"])
    pump(app, 0.1)
    assert str(app.controls.export_pages_check.cget("state")) == "disabled"

    app.controls.image_mode_var.set(IMAGE_MODE_LABELS["export"])
    pump(app, 0.1)
    assert str(app.controls.export_pages_check.cget("state")) == "normal"
    assert app.controls.image_options().export


def test_options_are_persisted(app: App) -> None:
    app.controls.image_mode_var.set(IMAGE_MODE_LABELS["export"])
    app.controls.export_pages_var.set(True)
    pump(app, 0.2)
    app._persist()

    assert Settings.load().image_mode == "export"
    assert Settings.load().export_pages is True


# --- conversion ----------------------------------------------------------------------------


def test_conversion_locks_the_interface_then_releases_it(
    app: App, corpus: Path, tmp_path: Path
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    app._ingest([corpus])
    app.controls.set_output_dir(str(output))
    pump(app, 0.2)

    app._start_conversion()
    assert str(app.controls.convert_button.cget("state")) == "disabled"
    assert str(app.queue_panel.add_files_button.cget("state")) == "disabled"
    assert str(app.progress.cancel_button.cget("state")) == "normal"

    run_to_completion(app)

    assert str(app.controls.convert_button.cget("state")) == "normal"
    assert str(app.progress.cancel_button.cget("state")) == "disabled"
    assert sorted(path.suffix for path in output.glob("*.md"))


def test_conversion_reports_failures_without_stopping_the_batch(
    app: App, corpus: Path, tmp_path: Path
) -> None:
    output = tmp_path / "out"
    output.mkdir()
    app._ingest([corpus])
    app.controls.set_output_dir(str(output))
    pump(app, 0.2)

    app._start_conversion()
    run_to_completion(app)

    converted = [item for item in app.items if item.status is ItemStatus.DONE]
    failed = [item for item in app.items if item.status is ItemStatus.FAILED]
    assert converted, "the corpus contains convertible files"
    assert failed, "the corpus contains a deliberately corrupt file"
    assert all(item.detail for item in failed), "a failure must carry a reason"
    assert "Finished" in app.progress.file_status_var.get()


def test_cancelling_keeps_already_converted_files(app: App, corpus: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    app._ingest([corpus])
    app.controls.set_output_dir(str(output))
    pump(app, 0.2)

    app._start_conversion()
    pump(app, 1.0)
    app._request_cancel()
    run_to_completion(app, timeout=60.0)

    cancelled = [item for item in app.items if item.status is ItemStatus.CANCELLED]
    assert cancelled, "files not reached should be marked cancelled"
    assert list(output.glob("*.md")), "work already completed must be kept"
    assert "Cancelled" in app.progress.file_status_var.get()
    assert str(app.controls.convert_button.cget("state")) == "normal"


def test_preview_shows_the_converted_content(app: App, corpus: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    output.mkdir()
    app._ingest([corpus / "readme.txt"])
    app.controls.set_output_dir(str(output))
    pump(app, 0.2)

    app._start_conversion()
    run_to_completion(app)

    assert "Plain text file" in app.preview._text.get("1.0", "end")
