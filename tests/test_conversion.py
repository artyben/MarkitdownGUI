"""Conversion correctness across the supported formats (specification §2.1, §9)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from markitdown_gui.engine.converter import Converter, OcrOptions
from markitdown_gui.engine.errors import (
    CancelledError,
    CorruptFileError,
    EmptyDocumentError,
    NoTextLayerError,
    UnsupportedFormatError,
)
from markitdown_gui.engine.images import ImageOptions

# --- formats that need no OCR --------------------------------------------------------------


def test_text_layer_pdf_converts_without_ocr(corpus: Path, no_ocr_options: OcrOptions) -> None:
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "text_layer.pdf")
    assert "Quarterly Operations Report" in result.markdown
    assert result.pages_total == 2
    assert not result.used_ocr


def test_csv_converts(corpus: Path, no_ocr_options: OcrOptions) -> None:
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "contacts.csv")
    assert "A N Other" in result.markdown


def test_html_converts_to_markdown(corpus: Path, no_ocr_options: OcrOptions) -> None:
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "notice.html")
    assert "Notice" in result.markdown
    assert "<html>" not in result.markdown


def test_json_converts(corpus: Path, no_ocr_options: OcrOptions) -> None:
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "config.json")
    assert "retention_days" in result.markdown


def test_xlsx_includes_all_sheets(corpus: Path, no_ocr_options: OcrOptions) -> None:
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "figures.xlsx")
    assert "North" in result.markdown
    assert "GBP thousands" in result.markdown, "The second sheet must also be converted"


def test_pptx_chart_becomes_a_markdown_table(corpus: Path, no_ocr_options: OcrOptions) -> None:
    """Native chart data is structured in the file, so it converts without OCR."""
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "deck.pptx")
    assert "Board Update" in result.markdown
    assert "Chart" in result.markdown
    assert "| Q1 |" in result.markdown or "Q1" in result.markdown
    assert "1200" in result.markdown


# --- OCR ------------------------------------------------------------------------------------


def test_scanned_pdf_recovered_by_ocr(corpus: Path, default_options: OcrOptions) -> None:
    result = Converter(ocr=default_options).convert_file(corpus / "scanned.pdf")
    assert result.used_ocr
    assert result.pages_ocred >= 1
    assert "SCANNED" in result.markdown.upper()
    assert "INV-2026-0847" in result.markdown


def test_scanned_pdf_without_ocr_reports_no_text_layer(
    corpus: Path, no_ocr_options: OcrOptions
) -> None:
    """It must say why, rather than silently produce an empty file."""
    with pytest.raises(NoTextLayerError):
        Converter(ocr=no_ocr_options).convert_file(corpus / "scanned.pdf")


def test_image_of_table_becomes_a_markdown_table(corpus: Path, default_options: OcrOptions) -> None:
    result = Converter(ocr=default_options).convert_file(corpus / "table_image.png")
    assert result.tables_recognised >= 1
    assert "| North |" in result.markdown
    assert result.markdown.count("|") > 10


def test_ocr_marking_can_be_disabled(corpus: Path) -> None:
    marked = Converter(ocr=OcrOptions(mark=True)).convert_file(corpus / "scanned.pdf")
    unmarked = Converter(ocr=OcrOptions(mark=False)).convert_file(corpus / "scanned.pdf")
    assert "ocr:begin" in marked.markdown
    assert "ocr:begin" not in unmarked.markdown


def test_force_mode_ocrs_a_page_that_has_a_text_layer(corpus: Path) -> None:
    result = Converter(ocr=OcrOptions(mode="force")).convert_file(corpus / "text_layer.pdf")
    assert result.used_ocr


def test_embedded_image_in_pptx_is_ocred(corpus: Path, default_options: OcrOptions) -> None:
    """The deck embeds an image of a table; its content must reach the output."""
    result = Converter(ocr=default_options).convert_file(corpus / "deck.pptx")
    assert result.figures_ocred >= 1
    assert "North" in result.markdown


def test_data_uris_are_stripped_by_default(corpus: Path, default_options: OcrOptions) -> None:
    result = Converter(ocr=default_options).convert_file(corpus / "deck.pptx")
    assert "base64," not in result.markdown, (
        "Base64 payloads must be stripped once OCR has used them"
    )


def test_inline_mode_retains_payloads(corpus: Path) -> None:
    result = Converter(
        ocr=OcrOptions(enabled=True), images=ImageOptions(mode="inline")
    ).convert_file(corpus / "deck.pptx")
    assert "base64," in result.markdown


def test_ocr_is_additive_and_does_not_lose_extracted_text(corpus: Path) -> None:
    """OCR must never degrade what the text layer already provided."""
    plain = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "text_layer.pdf")
    with_ocr = Converter(ocr=OcrOptions(enabled=True)).convert_file(corpus / "text_layer.pdf")
    for phrase in ("Quarterly Operations Report", "consolidated ledger"):
        assert phrase in plain.markdown
        assert phrase in with_ocr.markdown


# --- error handling ---------------------------------------------------------------------------


def test_corrupt_pdf_raises_typed_error(corpus: Path, default_options: OcrOptions) -> None:
    with pytest.raises(CorruptFileError):
        Converter(ocr=default_options).convert_file(corpus / "corrupt.pdf")


def test_empty_file_raises_typed_error(corpus: Path, default_options: OcrOptions) -> None:
    with pytest.raises(EmptyDocumentError):
        Converter(ocr=default_options).convert_file(corpus / "empty.txt")


def test_audio_is_reported_as_unsupported(corpus: Path, default_options: OcrOptions) -> None:
    with pytest.raises(UnsupportedFormatError):
        Converter(ocr=default_options).convert_file(corpus / "recording.wav")


def test_missing_file_raises_typed_error(corpus: Path, default_options: OcrOptions) -> None:
    with pytest.raises(CorruptFileError):
        Converter(ocr=default_options).convert_file(corpus / "does_not_exist.pdf")


def test_errors_do_not_leak_paths_in_str(corpus: Path, default_options: OcrOptions) -> None:
    """__str__ must stay log-safe; the filename is reachable only for on-screen display."""
    try:
        Converter(ocr=default_options).convert_file(corpus / "corrupt.pdf")
    except CorruptFileError as exc:
        assert "corrupt.pdf" not in str(exc)
        assert exc.filename == "corrupt.pdf"


# --- cancellation ------------------------------------------------------------------------------


def test_cancellation_raises_promptly(corpus: Path, default_options: OcrOptions) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CancelledError):
        Converter(ocr=default_options).convert_file(corpus / "scanned.pdf", cancel=cancel)


def test_progress_callback_reports_pages(corpus: Path, default_options: OcrOptions) -> None:
    seen = []
    Converter(ocr=default_options).convert_file(
        corpus / "text_layer.pdf",
        progress=lambda stage, current, total: seen.append((stage, current, total)),
    )
    page_events = [e for e in seen if e[2] == 2]
    assert page_events, "Expected page-level progress for a 2-page PDF"
    assert max(e[1] for e in page_events) == 2


def test_force_mode_still_recovers_a_table(corpus: Path) -> None:
    """Force mode recognises whole pages, but a table must still reach the output as a table.

    Whole-page recognition returns a table's contents as loose text, which loses the column
    structure that makes a table worth having.
    """
    result = Converter(
        ocr=OcrOptions(enabled=True, mode="force", tables=True, mark=True)
    ).convert_file(corpus / "scanned_table.pdf")

    assert result.tables_recognised >= 1
    assert "| North |" in result.markdown


def test_force_mode_does_not_repeat_the_table_as_loose_text(corpus: Path) -> None:
    """The page block must not also carry the table's cells as prose."""
    result = Converter(
        ocr=OcrOptions(enabled=True, mode="force", tables=True, mark=True)
    ).convert_file(corpus / "scanned_table.pdf")

    # "North" belongs to the table. Appearing more than once means the page block repeated it.
    assert result.markdown.count("North") == 1, (
        "Table content was emitted both as a table and as page text"
    )


def test_auto_mode_recovers_the_same_table(corpus: Path) -> None:
    """Auto mode is the baseline force mode must not fall short of."""
    result = Converter(
        ocr=OcrOptions(enabled=True, mode="auto", tables=True, mark=True)
    ).convert_file(corpus / "scanned_table.pdf")

    assert result.tables_recognised >= 1
    assert "| North |" in result.markdown


# --- text-layer tables ------------------------------------------------------------------------


def test_a_ruled_table_becomes_a_markdown_table(corpus: Path, no_ocr_options: OcrOptions) -> None:
    """A table ruled in the document itself must not arrive as flattened text."""
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "ruled_table.pdf")

    assert "| Region | Q1 | Q2 | Q3 |" in result.markdown
    assert "| North | 1200 | 1450 | 1610 |" in result.markdown


def test_text_around_a_table_keeps_its_reading_order(
    corpus: Path, no_ocr_options: OcrOptions
) -> None:
    """Assembling a page from bands must not reorder the prose around a table."""
    markdown = Converter(ocr=no_ocr_options).convert_file(corpus / "ruled_table.pdf").markdown

    prologue = markdown.index("PROLOGUE")
    table = markdown.index("| Region |")
    epilogue = markdown.index("EPILOGUE")
    assert prologue < table < epilogue


def test_table_output_does_not_depend_on_the_recognition_setting(corpus: Path) -> None:
    """Toggling recognition must not change the tables extracted from the text layer.

    This is the invariant the single extraction path exists to provide: recognition adds to the
    document's own text, it does not replace it.
    """
    source = corpus / "ruled_table.pdf"
    without = Converter(ocr=OcrOptions(enabled=False)).convert_file(source).markdown
    with_ocr = Converter(ocr=OcrOptions(enabled=True, mode="auto")).convert_file(source).markdown

    table_rows = [line for line in without.splitlines() if line.startswith("|")]
    assert table_rows, "Expected the fixture to produce a table"
    for row in table_rows:
        assert row in with_ocr, f"Recognition changed a text-layer table row: {row}"


def test_table_output_does_not_depend_on_the_image_setting(corpus: Path) -> None:
    """Nor must an image option change them."""
    source = corpus / "ruled_table.pdf"
    plain = Converter(ocr=OcrOptions(enabled=False)).convert_file(source).markdown
    exported = (
        Converter(
            ocr=OcrOptions(enabled=False), images=ImageOptions(mode="export", export_diagrams=True)
        )
        .convert_file(source, output_dir=corpus / "_table_setting_out")
        .markdown
    )

    for row in [line for line in plain.splitlines() if line.startswith("|")]:
        assert row in exported, f"An image option changed a text-layer table row: {row}"


def test_a_blank_form_is_not_a_table(corpus: Path, no_ocr_options: OcrOptions) -> None:
    """Ruled lines are not sufficient: a mostly empty grid is a form, not a table.

    The detector does offer this grid as a table, so what is under test is the rejection, not
    the absence of a detection. The first assertion holds that to account: were the fixture to
    stop being detected, this test would silently stop testing anything.
    """
    import pdfplumber  # noqa: PLC0415  (deferred: heavy optional dependency)

    with pdfplumber.open(str(corpus / "blank_form.pdf")) as document:
        offered = len(document.pages[0].find_tables())
    assert offered >= 1, "Fixture is no longer detected as a table; this test would be vacuous"

    result = Converter(ocr=no_ocr_options).convert_file(corpus / "blank_form.pdf")

    assert "|" not in result.markdown, "A blank form was mistaken for a table"
    assert "INSPECTION RECORD" in result.markdown, "The form's text was lost with its rejection"


def test_prose_only_pages_produce_no_tables(corpus: Path, no_ocr_options: OcrOptions) -> None:
    """A document with no tables must not acquire any."""
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "text_layer.pdf")

    assert "|" not in result.markdown
    assert "Quarterly Operations Report" in result.markdown
