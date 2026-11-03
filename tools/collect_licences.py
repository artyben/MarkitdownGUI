r"""Collect third-party licence texts for redistribution.

Every bundled component is under a permissive or weak-copyleft licence whose sole obligation is
notice retention (see `compliance/LICENCE_INVENTORY.md`). This script gathers those notices from
the installed distributions into ``resources/licences/``, which the packaging specification copies
into the installed application's ``_internal\licences`` folder.

What counts as shipped
----------------------

The notices describe what ships, and nothing else: the runtime packages pinned in
``build/requirements.lock``, which is also the set the SBOM itemises, plus PyInstaller, which is a
build tool but whose bootloader is compiled into the application's executable.

Until 0.4.2 this script collected a notice for every distribution installed in the build
environment, so the shipped index also listed the build and test tooling — ruff, mypy, pytest and
the rest — as bundled components, and its contents depended on whatever else happened to be
installed. 0.4.1 listed 100 components where 57 ship.

A shipped package that is not installed, or is installed at a version other than the one pinned,
fails the collection rather than producing notices for something else.

Run from the project root in the build environment:

    python tools\\collect_licences.py
"""

from __future__ import annotations

import re
import shutil
from importlib import metadata
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGET = PROJECT_ROOT / "resources" / "licences"
LOCKFILE = PROJECT_ROOT / "build" / "requirements.lock"

#: Build tools whose code is compiled into the shipped executable, so whose notice ships with it.
#: Not in the lockfile, which lists runtime dependencies only.
EMBEDDED_BUILD_TOOLS: tuple[str, ...] = ("pyinstaller",)

LICENCE_FILE_HINTS = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")

#: File extensions accepted as a notice. A binary or source file whose name merely starts with
#: one of the hints is not a notice.
_NOTICE_SUFFIXES = ("", ".txt", ".md", ".rst", ".APACHE", ".BSD")


class LicenceCollectionError(RuntimeError):
    """A shipped component cannot be accounted for in the build environment."""


def looks_like_licence(name: str) -> bool:
    """Return whether a filename looks like a licence or notice file."""
    upper = name.upper()
    return any(upper.startswith(hint) for hint in LICENCE_FILE_HINTS)


def normalise(name: str) -> str:
    """Return a distribution name in the canonical form PEP 503 uses for comparison."""
    return re.sub(r"[-_.]+", "-", name).lower()


def shipped_components(lockfile: Path = LOCKFILE) -> dict[str, str | None]:
    """Return what ships, as canonical name to pinned version.

    Args:
        lockfile: The runtime lockfile.

    Returns:
        Every package the lockfile pins, with its version, and each embedded build tool with no
        version, since the build environment's own pin applies to it.
    """
    pinned: dict[str, str | None] = {}
    for line in lockfile.read_text(encoding="utf-8-sig").splitlines():
        requirement = line.split("#", 1)[0].strip()
        if "==" in requirement:
            name, version = requirement.split("==", 1)
            pinned[normalise(name)] = version.strip()
    for tool in EMBEDDED_BUILD_TOOLS:
        pinned.setdefault(normalise(tool), None)
    return pinned


def _licence_of(dist: metadata.Distribution) -> str:
    """Return a distribution's declared licence, shortened for the index."""
    licence = (
        dist.metadata.get("License-Expression")
        or dist.metadata.get("License")
        or "; ".join(
            classifier.split("::")[-1].strip()
            for classifier in dist.metadata.get_all("Classifier", [])
            if classifier.startswith("License ::")
        )
        or "see notice"
    )
    return licence.splitlines()[0][:60]


def _copy_notice(dist: metadata.Distribution, name: str, target: Path) -> str | None:
    """Copy a distribution's notice file into *target*.

    Returns:
        The name written, or None when the distribution carries no separate notice file, which
        is normal: its licence is then recorded from its metadata instead.
    """
    for file in dist.files or []:
        file_name = Path(file.name).name
        if not looks_like_licence(file_name) or Path(file_name).suffix not in _NOTICE_SUFFIXES:
            continue
        # locate_file returns the importlib SimplePath protocol, which Path does not accept
        # directly; its string form is a filesystem path.
        source = Path(str(dist.locate_file(file)))
        if not source.is_file():
            continue
        destination = target / f"{name}-{file_name}"
        try:
            shutil.copyfile(source, destination)
        except OSError:
            continue
        return destination.name
    return None


def _installed(wanted: dict[str, str | None]) -> dict[str, metadata.Distribution]:
    """Return the installed distribution for each shipped component.

    Raises:
        LicenceCollectionError: If a shipped component is missing, or installed at a version
            other than the one pinned.
    """
    found: dict[str, metadata.Distribution] = {}
    for dist in metadata.distributions():
        name = dist.metadata["Name"]
        if name and normalise(name) in wanted:
            found.setdefault(normalise(name), dist)

    problems = [f"{name} is not installed" for name in sorted(set(wanted) - set(found))]
    problems += [
        f"{name} is installed at {found[name].version}, but {version} ships"
        for name, version in sorted(wanted.items())
        if name in found and version is not None and found[name].version != version
    ]
    if problems:
        message = "Cannot collect the shipped licences: " + "; ".join(problems)
        raise LicenceCollectionError(message)
    return found


def collect(target: Path = TARGET, lockfile: Path = LOCKFILE) -> list[str]:
    """Write the notices for every shipped component, and the index, into *target*.

    Args:
        target: Folder to write into. Its previous contents are replaced.
        lockfile: The runtime lockfile.

    Returns:
        The names of the components the index lists.

    Raises:
        LicenceCollectionError: If a shipped component cannot be accounted for.
    """
    found = _installed(shipped_components(lockfile))

    target.mkdir(parents=True, exist_ok=True)
    for stale in target.glob("*"):
        if stale.is_file():
            stale.unlink()

    index: list[str] = [
        "# Third-Party Licences",
        "",
        "This product bundles the components below. Each licence text is included in this",
        "folder. Every licence is permissive or weak (file-level) copyleft; none imposes any",
        "obligation on this application beyond retention of these notices.",
        "",
        "PyInstaller is listed because its bootloader is compiled into the application's",
        "executable. It is used to build the application and is otherwise not distributed.",
        "",
        "| Component | Version | Licence | Notice file |",
        "|---|---|---|---|",
    ]
    missing: list[str] = []
    listed: list[str] = []

    for dist in sorted(found.values(), key=lambda d: d.metadata["Name"].lower()):
        name = dist.metadata["Name"]
        licence = _licence_of(dist)
        written = _copy_notice(dist, name, target)
        if written is None:
            missing.append(f"{name} {dist.version} ({licence})")
        index.append(f"| {name} | {dist.version} | {licence} | {written or '—'} |")
        listed.append(name)

    index += [
        "",
        "## Components whose distributions carry no separate notice file",
        "",
        "Their licence is declared in package metadata, reproduced in the table above and in",
        "`compliance/LICENCE_INVENTORY.md`.",
        "",
    ]
    index += [f"- {item}" for item in missing]
    (target / "THIRD-PARTY-NOTICES.md").write_text("\n".join(index) + "\n", encoding="utf-8")

    print(f"Collected notices for {len(listed)} shipped component(s) into {target}")
    print(f"{len(missing)} had no separate notice file (recorded in the index)")
    return listed


def main() -> int:
    """Collect the shipped licences into ``resources/licences``.

    Returns:
        0 on success, 1 if a shipped component cannot be accounted for.
    """
    try:
        collect()
    except LicenceCollectionError as exc:
        print(exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
