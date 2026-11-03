"""The licence notices that ship with the product describe what ships, and nothing else.

Until 0.4.2 the collector took a notice from every package installed in the build environment, so
the shipped index listed the build and test tools as bundled components: 0.4.1 named 100 where
57 ship. The tests here run inside that same kind of environment — pytest, at least, is installed
while they run — which is what makes them able to catch it.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tools import collect_licences
from tools.collect_licences import LicenceCollectionError, normalise, shipped_components


def _listed(target: Path) -> set[str]:
    """Return the components the written index lists, by canonical name."""
    index = (target / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    rows = [row for row in index.splitlines() if row.startswith("| ")]
    return {normalise(row.split("|")[1].strip()) for row in rows if "Component" not in row}


def test_the_index_lists_exactly_what_ships(tmp_path: Path) -> None:
    """Requirement L1.1. The runtime lockfile, plus PyInstaller, whose bootloader is embedded."""
    collect_licences.collect(target=tmp_path)

    assert _listed(tmp_path) == set(shipped_components())


def test_a_build_tool_is_not_listed_although_it_is_installed(tmp_path: Path) -> None:
    """The defect itself. pytest is running these tests, so it is certainly installed."""
    collect_licences.collect(target=tmp_path)

    listed = _listed(tmp_path)
    for tool in ("pytest", "mypy", "ruff", "fpdf2", "pluggy"):
        assert tool not in listed, f"{tool} is a build tool and does not ship"


def test_pyinstaller_is_listed_because_its_bootloader_ships(tmp_path: Path) -> None:
    collect_licences.collect(target=tmp_path)

    assert "pyinstaller" in _listed(tmp_path)


def test_each_listed_notice_file_is_written(tmp_path: Path) -> None:
    collect_licences.collect(target=tmp_path)

    index = (tmp_path / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
    named = [row.split("|")[4].strip() for row in index.splitlines() if row.startswith("| ")]
    files = [name for name in named if name not in ("Notice file", "—")]
    assert files, "Some shipped components carry notice files"
    assert all((tmp_path / name).is_file() for name in files)


def test_a_shipped_package_that_is_not_installed_stops_the_collection(tmp_path: Path) -> None:
    """A notice that cannot be found is a gap in what ships, not something to skip quietly."""
    lockfile = tmp_path / "requirements.lock"
    lockfile.write_text("a-package-that-does-not-exist==1.0\n", encoding="utf-8")

    with pytest.raises(LicenceCollectionError, match="not installed"):
        collect_licences.collect(target=tmp_path / "out", lockfile=lockfile)


def test_a_version_other_than_the_one_pinned_stops_the_collection(tmp_path: Path) -> None:
    """Otherwise the notices would describe a different version from the one that ships."""
    lockfile = tmp_path / "requirements.lock"
    lockfile.write_text("six==0.0.1\n", encoding="utf-8")

    with pytest.raises(LicenceCollectionError, match="six is installed at"):
        collect_licences.collect(target=tmp_path / "out", lockfile=lockfile)


def test_the_committed_notices_are_current() -> None:
    """The folder in the repository is what gets packaged, so it must match the lockfile."""
    assert _listed(collect_licences.TARGET) == set(shipped_components())
