"""Persisted user preferences — Requirement A2.

Stores **only** window geometry, conversion options, and the output folder the user chose.

It deliberately does **not** store input file names, input paths, a recent-files list, or any
document content (specification §6.4). The output folder is a directory the user picked on
purpose; it is remembered so they need not re-select it every session, and it can be cleared
from the interface.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from ..engine.safelog import get_logger

_log = get_logger(__name__)

APP_DIR_NAME = "MarkItDownGUI"


def settings_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / APP_DIR_NAME


def settings_path() -> Path:
    return settings_dir() / "settings.json"


@dataclass
class Settings:
    # Conversion options
    ocr_enabled: bool = True
    ocr_mode: str = "auto"          # "auto" | "force"
    ocr_mark: bool = True
    ocr_tables: bool = True
    # Image handling: "placeholder" | "inline" | "export"
    image_mode: str = "placeholder"
    export_pages: bool = False
    export_diagrams: bool = False
    collision: str = "rename"       # "rename" | "overwrite" | "skip"
    recursive: bool = True

    # Interface
    output_dir: str = ""
    window_width: int = 1180
    window_height: int = 760

    # Diagnostics — off by default (Requirement A3)
    diagnostics: bool = False

    @classmethod
    def load(cls) -> "Settings":
        path = settings_path()
        if not path.is_file():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            _log.warning("Settings file unreadable; using defaults")
            return cls()

        known = {f.name for f in fields(cls)}
        # Ignore unknown keys so an older build cannot be broken by a newer settings file.
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self) -> None:
        try:
            settings_dir().mkdir(parents=True, exist_ok=True)
            settings_path().write_text(
                json.dumps(asdict(self), indent=2), encoding="utf-8"
            )
        except Exception:
            # Never let a settings write failure interrupt the user's work.
            _log.warning("Settings could not be saved")
