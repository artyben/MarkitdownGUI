"""Persisted user preferences.

The settings file records preferences and the output folder the user chose. It records no input
file names, no input paths, no file history and no document content.

The absence of any input-file identity is asserted by
``tests/test_compliance_a2_retention.py``.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..engine.safelog import get_logger

_log = get_logger(__name__)

#: Folder name used beneath the user's application data directory.
APP_DIR_NAME = "MarkItDownGUI"

#: Default window size, used when no setting has been saved.
_DEFAULT_WIDTH = 1180
_DEFAULT_HEIGHT = 760


def settings_dir() -> Path:
    """Return the directory holding the settings file."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / APP_DIR_NAME


def settings_path() -> Path:
    """Return the path of the settings file."""
    return settings_dir() / "settings.json"


@dataclass
class Settings:
    """User preferences, persisted between sessions."""

    #: Whether text recognition is enabled.
    ocr_enabled: bool = True
    #: Recognition mode: ``auto`` or ``force``.
    ocr_mode: str = "auto"
    #: Whether recognised content is marked in the output.
    ocr_mark: bool = True
    #: Whether tabular structure is recovered from images.
    ocr_tables: bool = True
    #: Image handling: ``placeholder``, ``inline`` or ``export``.
    image_mode: str = "placeholder"
    #: Whether whole scanned pages are exported as images.
    export_pages: bool = False
    #: Whether vector diagrams are detected and exported.
    export_diagrams: bool = False
    #: Whether each page is marked with its number, so a passage can be traced back to a page.
    page_anchors: bool = False
    #: Whether numbered section lines are promoted to headings.
    infer_headings: bool = False
    #: Whether the output opens with a block recording its source and settings.
    front_matter: bool = False
    #: Pages per part when a long document is split for upload. Zero writes a single file.
    split_pages: int = 0
    #: Policy for an output file that already exists.
    collision: str = "rename"
    #: Whether folders are searched recursively.
    recursive: bool = True
    #: Output folder the user chose. A directory they selected deliberately, not a file history.
    output_dir: str = ""
    #: Window width in pixels.
    window_width: int = _DEFAULT_WIDTH
    #: Window height in pixels.
    window_height: int = _DEFAULT_HEIGHT
    #: Whether diagnostics are written. Disabled by default.
    diagnostics: bool = False
    #: How much slower this machine is than the one the estimator's rates were measured on, for
    #: text extraction and for recognition. Learned from completed conversions; see
    #: :mod:`markitdown_gui.engine.calibration`. A speed, not a document: no file identity.
    speed_text: float = 1.0
    speed_recognition: float = 1.0

    @classmethod
    def load(cls) -> Settings:
        """Read the settings file.

        Returns:
            The saved settings, or defaults if no readable file exists. Unknown keys are
            ignored, so a file written by a newer version does not prevent start-up.
        """
        path = settings_path()
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _log.warning("Settings file unreadable; using defaults")
            return cls()
        if not isinstance(data, dict):
            _log.warning("Settings file malformed; using defaults")
            return cls()

        known = {field.name for field in fields(cls)}
        return cls(**{key: value for key, value in data.items() if key in known})

    def save(self) -> None:
        """Write the settings file.

        A failure to save is logged and otherwise ignored: losing preferences must not interrupt
        the user's work.
        """
        try:
            settings_dir().mkdir(parents=True, exist_ok=True)
            settings_path().write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        except (OSError, TypeError, ValueError):
            _log.warning("Settings could not be saved")
