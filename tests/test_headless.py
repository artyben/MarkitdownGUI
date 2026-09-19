"""Headless conversion and analysis.

The headless entry point exists so the software can be a step in a pipeline rather than only a
window someone sits in front of. Its promises are that it converts through the same engine as
the interface, that it says in a machine-readable form what it did, and that a run stopped
partway can be continued rather than repeated.

The compliance argument for it is that it adds an entry point and not a capability, so the
tests that matter most are the ones showing it cannot do anything the interface could not.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from markitdown_gui import cli

# --- the command line ---------------------------------------------------------------------------


def test_asking_for_nothing_is_a_usage_error() -> None:
    """A pipeline must be told it was invoked wrongly, not silently do nothing."""
    with pytest.raises(SystemExit) as raised:
        cli.run([])

    assert raised.value.code == cli.EXIT_USAGE


def test_converting_and_analysing_at_once_is_refused() -> None:
    """The two modes are alternatives, not a combination."""
    with pytest.raises(SystemExit) as raised:
        cli.run(["--convert", "x", "--analyse", "x"])

    assert raised.value.code == cli.EXIT_USAGE


def test_a_missing_source_is_reported_rather_than_crashing(tmp_path: Path) -> None:
    code = cli.run(["--convert", str(tmp_path / "absent.pdf"), "--output", str(tmp_path)])

    assert code == cli.EXIT_USAGE


def test_a_folder_with_nothing_convertible_says_so(tmp_path: Path) -> None:
    """Distinguished from a failure, because a pipeline reacts differently to each."""
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "recording.wav").write_bytes(b"RIFF")

    code = cli.run(["--convert", str(tmp_path / "in"), "--output", str(tmp_path / "out")])

    assert code == cli.EXIT_NOTHING_TO_DO


# --- converting ----------------------------------------------------------------------------------


def test_a_file_converts_and_is_written(corpus: Path, tmp_path: Path) -> None:
    code = cli.run(["--convert", str(corpus / "contacts.csv"), "--output", str(tmp_path)])

    assert code == cli.EXIT_OK
    assert (tmp_path / "contacts.md").is_file()


def test_the_report_records_what_was_done(corpus: Path, tmp_path: Path) -> None:
    """A run that cannot say what it did cannot be audited or reproduced."""
    report_path = tmp_path / "report.json"

    cli.run(
        [
            "--convert",
            str(corpus / "text_layer.pdf"),
            "--output",
            str(tmp_path),
            "--no-ocr",
            "--report",
            str(report_path),
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["converted"] == 1
    assert report["settings"]["recognition"] == "off"
    assert report["files"][0]["pages"] == 2


def test_a_failed_file_does_not_stop_the_run(corpus: Path, tmp_path: Path) -> None:
    """One damaged document in a folder must not cost the rest of the batch."""
    source = tmp_path / "in"
    source.mkdir()
    (source / "good.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (source / "bad.pdf").write_bytes(b"%PDF-1.4\nnot actually a pdf\n")
    report_path = tmp_path / "report.json"

    code = cli.run(
        ["--convert", str(source), "--output", str(tmp_path / "out"), "--report", str(report_path)]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert code == cli.EXIT_SOME_FAILED
    assert report["converted"] == 1
    assert report["failed"] == 1


def test_a_failure_is_reported_by_kind(corpus: Path, tmp_path: Path) -> None:
    """A pipeline branches on the kind of failure, not on the wording of the message."""
    source = tmp_path / "in"
    source.mkdir()
    (source / "bad.pdf").write_bytes(b"%PDF-1.4\nnot actually a pdf\n")
    report_path = tmp_path / "report.json"

    cli.run(
        ["--convert", str(source), "--output", str(tmp_path / "out"), "--report", str(report_path)]
    )
    failure = json.loads(report_path.read_text(encoding="utf-8"))["files"][0]

    assert failure["error_kind"]
    assert failure["error"]


def test_content_loss_is_reported(corpus: Path, tmp_path: Path) -> None:
    """The silent-loss case: a scanned page among typeset ones, with recognition off.

    A document that is wholly scan raises instead, which is a different and louder failure.
    This is the one that looks like a success.
    """
    report_path = tmp_path / "report.json"

    cli.run(
        [
            "--convert",
            str(corpus / "mixed_pages.pdf"),
            "--output",
            str(tmp_path),
            "--no-ocr",
            "--report",
            str(report_path),
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["pages_without_text"] >= 1


def test_resume_skips_what_is_already_converted(corpus: Path, tmp_path: Path) -> None:
    """A run stopped at file 150 of 200 must not re-do the first 150."""
    source = tmp_path / "in"
    source.mkdir()
    (source / "one.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    destination = tmp_path / "out"

    cli.run(["--convert", str(source), "--output", str(destination)])
    report_path = tmp_path / "second.json"
    cli.run(
        [
            "--convert",
            str(source),
            "--output",
            str(destination),
            "--resume",
            "--report",
            str(report_path),
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["files"][0]["skipped"] is True


# --- analysing -------------------------------------------------------------------------------


def test_analysis_converts_nothing(corpus: Path, tmp_path: Path) -> None:
    """Requirement F8.2. The point of --analyse is that it is free of side effects."""
    code = cli.run(["--analyse", str(corpus / "text_layer.pdf"), "--quiet"])

    assert code == cli.EXIT_OK
    assert list(tmp_path.iterdir()) == []


def test_analysis_succeeds_whatever_it_finds(corpus: Path) -> None:
    """The findings are the output; the exit status says only whether analysis ran."""
    assert cli.run(["--analyse", str(corpus / "scanned.pdf"), "--quiet"]) == cli.EXIT_OK


def test_the_analysis_report_carries_the_recommendation(corpus: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "advice.json"

    cli.run(["--analyse", str(corpus / "scanned.pdf"), "--report", str(report_path)])
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["analysis"][0]["profile"] == "scanned"
    assert report["combined"]["recognition"] == "auto"


def test_auto_settings_records_both_the_advice_and_what_was_used(
    corpus: Path, tmp_path: Path
) -> None:
    """A run whose settings were chosen for it must still be explainable afterwards."""
    report_path = tmp_path / "report.json"

    cli.run(
        [
            "--convert",
            str(corpus / "scanned.pdf"),
            "--output",
            str(tmp_path),
            "--auto-settings",
            "--no-text-layer-check",
            "--report",
            str(report_path),
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["analysis"], "The advice that chose the settings must be recorded"
    assert report["settings"]["recognition"] != "off", "A scan must be recognised"


def test_advice_is_not_applied_without_being_asked_for(corpus: Path, tmp_path: Path) -> None:
    """Requirement F7.2. Without --auto-settings the command line is obeyed as written."""
    report_path = tmp_path / "report.json"

    cli.run(
        [
            "--convert",
            str(corpus / "scanned.pdf"),
            "--output",
            str(tmp_path),
            "--no-ocr",
            "--report",
            str(report_path),
        ]
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))

    assert report["settings"]["recognition"] == "off"
    assert report["analysis"] == []
