r"""Collect third-party licence texts for redistribution.

Every bundled component is under a permissive or weak-copyleft licence whose sole obligation is
notice retention (see `compliance/LICENCE_INVENTORY.md`). This script gathers those notices from
the installed distributions into ``resources/licences/`` so they ship with the product and can be
surfaced in the application.

Run from the project root in the build environment:

    python tools\\collect_licences.py
"""

from __future__ import annotations

import shutil
from importlib import metadata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGET = PROJECT_ROOT / "resources" / "licences"

LICENCE_FILE_HINTS = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")


def looks_like_licence(name: str) -> bool:
    """Return whether a filename looks like a licence or notice file."""
    upper = name.upper()
    return any(upper.startswith(hint) for hint in LICENCE_FILE_HINTS)


def main() -> int:
    """Collect every bundled component's licence text and write the index.

    Returns:
        0 on success.
    """
    TARGET.mkdir(parents=True, exist_ok=True)
    for stale in TARGET.glob("*"):
        if stale.is_file():
            stale.unlink()

    index: list[str] = [
        "# Third-Party Licences",
        "",
        "This product bundles the components below. Each licence text is included in this",
        "folder. Every licence is permissive or weak (file-level) copyleft; none imposes any",
        "obligation on this application beyond retention of these notices.",
        "",
        "| Component | Version | Licence | Notice file |",
        "|---|---|---|---|",
    ]

    collected = 0
    missing: list[str] = []

    for dist in sorted(metadata.distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = dist.metadata["Name"]
        if not name:
            continue
        version = dist.version
        licence = (
            dist.metadata.get("License-Expression")
            or dist.metadata.get("License")
            or "; ".join(
                c.split("::")[-1].strip()
                for c in dist.metadata.get_all("Classifier", [])
                if c.startswith("License ::")
            )
            or "see notice"
        )
        licence = licence.splitlines()[0][:60]

        written = None
        for file in dist.files or []:
            if looks_like_licence(Path(file.name).name) and Path(file.name).suffix in (
                "",
                ".txt",
                ".md",
                ".rst",
                ".APACHE",
                ".BSD",
            ):
                try:
                    # locate_file returns the importlib SimplePath protocol, which Path does
                    # not accept directly; its string form is a filesystem path.
                    source = Path(str(dist.locate_file(file)))
                    if not source.is_file():
                        continue
                    destination = TARGET / f"{name}-{Path(file.name).name}"
                    shutil.copyfile(source, destination)
                    written = destination.name
                    collected += 1
                    break
                except OSError:
                    continue

        if written is None:
            missing.append(f"{name} {version} ({licence})")
        index.append(f"| {name} | {version} | {licence} | {written or '—'} |")

    index += [
        "",
        "## Components whose distributions carry no separate notice file",
        "",
        "Their licence is declared in package metadata, reproduced in the table above and in",
        "`compliance/LICENCE_INVENTORY.md`.",
        "",
    ]
    index += [f"- {item}" for item in missing]

    (TARGET / "THIRD-PARTY-NOTICES.md").write_text("\n".join(index) + "\n", encoding="utf-8")

    print(f"Collected {collected} licence file(s) into {TARGET}")
    print(f"{len(missing)} distribution(s) had no separate notice file (recorded in the index)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
