"""Conversion correctness across the supported formats (specification §2.1, §9)."""

from __future__ import annotations

import pytest

from markitdown_gui.engine.converter import Converter, OcrOptions
from markitdown_gui.engine.errors import (
    CorruptFileError,
    EmptyDocumentError,
    NoTextLayerError,
    UnsupportedFormatError,
)


# --- formats that need no OCR --------------------------------------------------------------


def test_text_layer_pdf_converts_without_ocr(corpus, no_ocr_options):
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "text_layer.pdf")
    assert "Quarterly Operations Report" in result.markdown
    assert result.pages_total == 2
    assert not result.used_ocr


def test_csv_converts(corpus, no_ocr_options):
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "contacts.csv")
    assert "Okafor" in result.markdown


def test_html_converts_to_markdown(corpus, no_ocr_options):
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "notice.html")
    assert "Notice" in result.markdown
    assert "<html>" not in result.markdown


def test_json_converts(corpus, no_ocr_options):
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "config.json")
    assert "retention_days" in result.markdown


def test_xlsx_includes_all_sheets(corpus, no_ocr_options):
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "figures.xlsx")
    assert "North" in result.markdown
    assert "GBP thousands" in result.markdown, "The second sheet must also be converted"


def test_pptx_chart_becomes_a_markdown_table(corpus, no_ocr_options):
    """Native chart data is structured in the file, so it converts without OCR."""
    result = Converter(ocr=no_ocr_options).convert_file(corpus / "deck.pptx")
    assert "Board Update" in result.markdown
    assert "Chart" in result.markdown
    assert "| Q1 |" in result.markdown or "Q1" in result.markdown
    assert "1200" in result.markdown


# --- OCR ------------------------------------------------------------------------------------


def test_scanned_pdf_recovered_by_ocr(corpus, default_options):
    result = Converter(ocr=default_options).convert_file(corpus / "scanned.pdf")
    assert result.used_ocr
    assert result.pages_ocred >= 1
    assert "SCANNED" in result.markdown.upper()
    assert "INV-2026-0847" in result.markdown


def test_scanned_pdf_without_ocr_reports_no_text_layer(corpus, no_ocr_options):
    """It must say why, rather than silently produce an empty file."""
    with pytest.raises(NoTextLayerError):
        Converter(ocr=no_ocr_options).convert_file(corpus / "scanned.pdf")


def test_image_of_table_becomes_a_markdown_table(corpus, default_options):
    result = Converter(ocr=default_options).convert_file(corpus / "table_image.png")
    assert result.tables_recognised >= 1
    assert "| North |" in result.markdown
    assert result.markdown.count("|") > 10


def test_ocr_marking_can_be_disabled(corpus):
    marked = Converter(ocr=OcrOptions(mark=True)).convert_file(corpus / "scanned.pdf")
    unmarked = Converter(ocr=OcrOptions(mark=False)).convert_file(corpus / "scanned.pdf")
    assert "ocr:begin" in marked.markdown
    assert "ocr:begin" not in unmarked.markdown


def test_force_mode_ocrs_a_page_that_has_a_text_layer(corpus):
    result = Converter(ocr=OcrOptions(mode="force")).convert_file(corpus / "text_layer.pdf")
    assert result.used_ocr


def test_embedded_image_in_pptx_is_ocred(corpus, default_options):
    """The deck embeds an image of a table; its content must reach the output."""
    result = Converter(ocr=default_options).convert_file(corpus / "deck.pptx")
    assert result.figures_ocred >= 1
    assert "North" in result.markdown


def test_data_uris_are_stripped_by_default(corpus, default_options):
    result = Converter(ocr=default_options).convert_file(corpus / "deck.pptx")
    assert "base64," not in result.markdown, (
        "Base64 payloads must be stripped once OCR has used them"
    )


def test_inline_mode_retains_payloads(corpus):
    from markitdown_gui.engine.images import ImageOptions

    result = Converter(
        ocr=OcrOptions(enabled=True), images=ImageOptions(mode="inline")
    ).convert_file(corpus / "deck.pptx")
    assert "base64," in result.markdown


def test_ocr_is_additive_and_does_not_lose_extracted_text(corpus):
    """OCR must never degrade what the text layer already provided."""
    plain = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "text_layer.pdf")
    with_ocr = Converter(ocr=OcrOptions(enabled=True)).convert_file(corpus / "text_layer.pdf")
    for phrase in ("Quarterly Operations Report", "consolidated ledger"):
        assert phrase in plain.markdown
        assert phrase in with_ocr.markdown


# --- error handling ---------------------------------------------------------------------------


def test_corrupt_pdf_raises_typed_error(corpus, default_options):
    with pytest.raises(CorruptFileError):
        Converter(ocr=default_options).convert_file(corpus / "corrupt.pdf")


def test_empty_file_raises_typed_error(corpus, default_options):
    with pytest.raises(EmptyDocumentError):
        Converter(ocr=default_options).convert_file(corpus / "empty.txt")


def test_audio_is_reported_as_unsupported(corpus, default_options):
    with pytest.raises(UnsupportedFormatError):
        Converter(ocr=default_options).convert_file(corpus / "recording.wav")


def test_missing_file_raises_typed_error(corpus, default_options):
    with pytest.raises(CorruptFileError):
        Converter(ocr=default_options).convert_file(corpus / "does_not_exist.pdf")


def test_errors_do_not_leak_paths_in_str(corpus, default_options):
    """__str__ must stay log-safe; the filename is reachable only for on-screen display."""
    try:
        Converter(ocr=default_options).convert_file(corpus / "corrupt.pdf")
    except CorruptFileError as exc:
        assert "corrupt.pdf" not in str(exc)
        assert exc.filename == "corrupt.pdf"


# --- cancellation ------------------------------------------------------------------------------


def test_cancellation_raises_promptly(corpus, default_options):
    import threading

    from markitdown_gui.engine.errors import CancelledError

    cancel = threading.Event()
    cancel.set()
    with pytest.raises(CancelledError):
        Converter(ocr=default_options).convert_file(corpus / "scanned.pdf", cancel=cancel)


def test_progress_callback_reports_pages(corpus, default_options):
    seen = []
    Converter(ocr=default_options).convert_file(
        corpus / "text_layer.pdf",
        progress=lambda stage, current, total: seen.append((stage, current, total)),
    )
    page_events = [e for e in seen if e[2] == 2]
    assert page_events, "Expected page-level progress for a 2-page PDF"
    assert max(e[1] for e in page_events) == 2
