"""Verify that no file content is transferred, duplicated or retained.

This suite is a build gate: a failure stops the release.

Covers the guarantees in the specification: source files are never modified or copied, temporary
directories are always removed, nothing is written outside the chosen output folder, and the
settings file holds no document identity.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from contextlib import suppress
from dataclasses import fields
from pathlib import Path

import pytest

from markitdown_gui.engine import tempspace
from markitdown_gui.engine.converter import Converter, OcrOptions, write_output
from markitdown_gui.gui.settings import Settings


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- temp directory lifecycle ------------------------------------------------------------------


def test_run_space_is_removed_on_success() -> None:
    with tempspace.run_space() as space:
        (space / "scratch.bin").write_bytes(b"x" * 4096)
        held = space
        assert held.exists()
    assert not held.exists()
    assert tempspace.live_count() == 0


def test_run_space_is_removed_on_exception() -> None:
    """Teardown must survive the error path, which is where leaks usually happen."""
    with pytest.raises(ValueError), tempspace.run_space() as space:
        (space / "scratch.bin").write_bytes(b"data")
        held = space
        message = "deliberate failure inside the run space"
        raise ValueError(message)
    assert not held.exists()
    assert tempspace.live_count() == 0


def test_run_space_removes_nested_content() -> None:
    with tempspace.run_space() as space:
        (space / "a" / "b").mkdir(parents=True)
        (space / "a" / "b" / "deep.bin").write_bytes(b"y" * 1024)
        held = space
    assert not held.exists()


def test_run_spaces_are_isolated_from_each_other() -> None:
    with tempspace.run_space() as first, tempspace.run_space() as second:
        assert first != second
        assert tempspace.live_count() == 2
    assert tempspace.live_count() == 0


def test_orphan_sweep_removes_only_our_own_stale_directories() -> None:
    root = Path(tempfile.gettempdir())
    orphan = root / f"{tempspace.PREFIX}deadbeef"
    orphan.mkdir(exist_ok=True)
    (orphan / "left.bin").write_bytes(b"z")
    stale = time.time() - (24 * 3600)
    os.utime(orphan, (stale, stale))

    bystander = root / "unrelated-directory-not-ours"
    bystander.mkdir(exist_ok=True)
    os.utime(bystander, (stale, stale))

    try:
        tempspace.sweep_orphans()
        assert not orphan.exists(), "A stale run directory should be swept"
        assert bystander.exists(), "The sweep must not touch directories that are not ours"
    finally:
        for path in (orphan, bystander):
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)


# --- source files are untouched -----------------------------------------------------------------


def test_conversion_does_not_modify_source_files(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    sources = [p for p in sorted(corpus.iterdir()) if p.is_file()]
    before = {p: _digest(p) for p in sources}

    converter = Converter(ocr=default_options)
    for path in sources:
        # Some corpus fixtures are deliberately unconvertible. This test is about
        # whether the source files change, not whether conversion succeeds.
        with suppress(Exception):
            result = converter.convert_file(path)
            write_output(result.markdown, path, tmp_path / "out")

    for path, digest in before.items():
        assert _digest(path) == digest, f"Source file was modified: {path.name}"


def test_conversion_creates_no_files_outside_the_output_folder(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    """Nothing may be left in the temp directory or anywhere else once a run completes."""
    temp_root = Path(tempfile.gettempdir())
    before = {p.name for p in temp_root.glob(f"{tempspace.PREFIX}*")}
    corpus_before = {p.name for p in corpus.iterdir()}

    output = tmp_path / "out"
    converter = Converter(ocr=default_options)
    for path in sorted(corpus.iterdir()):
        if path.is_file():
            # As above: the assertion is about where files are written.
            with suppress(Exception):
                result = converter.convert_file(path)
                write_output(result.markdown, path, output)

    after = {p.name for p in temp_root.glob(f"{tempspace.PREFIX}*")}
    assert after <= before, f"Temporary directories were left behind: {after - before}"

    assert {p.name for p in corpus.iterdir()} == corpus_before, (
        "Conversion wrote into the input folder"
    )

    # Every produced file must be a .md in the chosen output folder.
    produced = list(output.iterdir())
    assert produced, "Expected output files"
    assert all(p.suffix == ".md" for p in produced)


def test_output_written_only_to_chosen_folder(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    output = tmp_path / "chosen"
    source = corpus / "readme.txt"
    converter = Converter(ocr=default_options)
    result = converter.convert_file(source)
    written = write_output(result.markdown, source, output)

    assert written is not None
    assert written.parent == output
    assert written.name == "readme.md"


# --- collision policy ---------------------------------------------------------------------------


def test_collision_rename_does_not_destroy_existing_output(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    output = tmp_path / "out"
    source = corpus / "readme.txt"
    converter = Converter(ocr=default_options)
    result = converter.convert_file(source)

    first = write_output(result.markdown, source, output, collision="rename")
    second = write_output(result.markdown, source, output, collision="rename")
    assert first != second
    assert first.exists() and second.exists()


def test_collision_skip_leaves_original_untouched(
    corpus: Path, tmp_path: Path, default_options: OcrOptions
) -> None:
    output = tmp_path / "out"
    source = corpus / "readme.txt"
    converter = Converter(ocr=default_options)
    result = converter.convert_file(source)

    first = write_output(result.markdown, source, output, collision="skip")
    digest = _digest(first)
    assert write_output("REPLACED", source, output, collision="skip") is None
    assert _digest(first) == digest


# --- settings hold no document identity ----------------------------------------------------------


def test_settings_contain_no_input_file_identity() -> None:
    names = {f.name for f in fields(Settings)}
    forbidden = {"recent_files", "last_input", "input_dir", "history", "recent"}
    assert not (names & forbidden), (
        "Settings must not record any input file identity (specification §6.4)"
    )
    # output_dir is permitted: a folder the user deliberately chose.
    assert "output_dir" in names
