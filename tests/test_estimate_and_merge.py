"""Directory scanning, time estimation, and the OCR merge helpers."""

from __future__ import annotations

import pytest

from markitdown_gui.engine import estimate as E
from markitdown_gui.engine.converter import OcrOptions
from markitdown_gui.engine.ocr import merge
from markitdown_gui.engine.ocr.engine import OcrLine, lines_to_text
from markitdown_gui.engine.ocr.tables import html_table_to_markdown

# --- scanning ---------------------------------------------------------------------------------


def test_scan_separates_convertible_from_skipped(corpus):
    result = E.scan(corpus)
    names = {p.name for p in result.files}
    skipped = {s.path.name: s.reason for s in result.skipped}

    assert "text_layer.pdf" in names
    assert "deck.pptx" in names
    assert "recording.wav" in skipped
    assert "empty.txt" in skipped
    assert "Audio files are not supported." in skipped["recording.wav"]


def test_scan_gives_a_reason_for_every_skipped_file(corpus):
    for skipped in E.scan(corpus).skipped:
        assert skipped.reason and skipped.reason.strip().endswith(".")


def test_scan_deduplicates(corpus):
    result = E.scan([corpus, corpus, corpus / "readme.txt"])
    paths = [p.resolve() for p in result.files]
    assert len(paths) == len(set(paths))


def test_scan_non_recursive_ignores_subfolders(corpus, tmp_path):
    nested = corpus / "nested"
    nested.mkdir(exist_ok=True)
    (nested / "inner.txt").write_text("hello", encoding="utf-8")
    try:
        recursive = E.scan(corpus, recursive=True)
        flat = E.scan(corpus, recursive=False)
        assert any(p.name == "inner.txt" for p in recursive.files)
        assert not any(p.name == "inner.txt" for p in flat.files)
    finally:
        (nested / "inner.txt").unlink()
        nested.rmdir()


# --- estimation --------------------------------------------------------------------------------


def test_ocr_estimate_exceeds_non_ocr_estimate(corpus):
    files = E.scan(corpus).files
    with_ocr = E.estimate_batch(files, OcrOptions(enabled=True))
    without = E.estimate_batch(files, OcrOptions(enabled=False))
    assert with_ocr.seconds > without.seconds


def test_force_mode_ocrs_every_page(corpus):
    estimate = E.estimate_file(corpus / "text_layer.pdf", OcrOptions(mode="force"))
    assert estimate.ocr_pages == estimate.pages == 2


def test_scanned_pdf_is_predicted_to_need_ocr(corpus):
    estimate = E.estimate_file(corpus / "scanned.pdf", OcrOptions(enabled=True))
    assert estimate.ocr_pages >= 1


def test_scanned_page_is_not_double_counted_as_a_figure(corpus):
    """A scanned page is one big image; charging for full-page OCR *and* a figure would
    roughly double the predicted time.
    """
    estimate = E.estimate_file(corpus / "scanned.pdf", OcrOptions(enabled=True))
    assert estimate.figures == 0


def test_estimate_never_negative_or_nan(corpus):
    for path in E.scan(corpus).files:
        estimate = E.estimate_file(path, OcrOptions(enabled=True))
        assert estimate.seconds >= 0


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (0.5, "a moment"),
        (2.9, "a moment"),
        (3, "about 5 seconds"),
        (27, "about 25 seconds"),
        (58, "about a minute"),
        (90, "about 1.5 minutes"),
        (600, "about 10 minutes"),
        (3000, "about 50 minutes"),
        (7200, "about 2 hours"),
    ],
)
def test_duration_phrasing(seconds, expected):
    assert E.format_duration(seconds) == expected


def test_duration_never_reads_zero():
    """Rounding to the nearest five must not turn a real job into 'about 0 seconds'."""
    for seconds in [3, 3.5, 4, 4.9, 5, 6, 7]:
        assert "about 0" not in E.format_duration(seconds)


# --- merge helpers -------------------------------------------------------------------------------


def _line(text, x0=0.0, top=0.0, x1=100.0, bottom=20.0, conf=0.99):
    return OcrLine(text=text, confidence=conf, box=(x0, top, x1, bottom))


def test_lines_are_grouped_into_visual_rows():
    lines = [
        _line("Total", 200, 100, 260, 120),
        _line("Invoice", 20, 100, 120, 120),
        _line("Next row", 20, 200, 120, 220),
    ]
    assert lines_to_text(lines) == "Invoice Total\nNext row"


def test_duplicate_suppression_removes_text_already_extracted():
    lines = [_line("Revenue increased twelve percent"), _line("Something entirely new")]
    kept = merge.suppress_duplicates(lines, "Revenue increased twelve percent during Q3")
    assert [line.text for line in kept] == ["Something entirely new"]


def test_duplicate_suppression_keeps_short_fragments():
    """Short strings collide by chance; losing real content is worse than a duplicate."""
    lines = [_line("Q3")]
    assert merge.suppress_duplicates(lines, "Q3 results were strong") == lines


def test_marked_block_is_delimited_and_labelled():
    block = merge.format_block("Some text", mark=True, page=4)
    assert "ocr:begin" in block and "ocr:end" in block and "page=4" in block


def test_unmarked_block_is_bare():
    block = merge.format_block("Some text", mark=False)
    assert block == "Some text"


def test_table_block_is_not_blockquoted():
    """A blockquoted Markdown table stops rendering as a table."""
    table = "| a | b |\n| --- | --- |\n| 1 | 2 |"
    block = merge.format_block(table, mark=True, is_table=True)
    assert "\n> |" not in block


def test_html_table_converts_to_markdown():
    html = (
        "<table><tr><td>Region</td><td>Q1</td></tr>"
        "<tr><td>North</td><td>1200</td></tr>"
        "<tr><td>South</td><td>980</td></tr></table>"
    )
    markdown = html_table_to_markdown(html)
    assert markdown.startswith("| Region | Q1 |")
    assert "| --- | --- |" in markdown
    assert "| North | 1200 |" in markdown


def test_sparse_grid_is_rejected_as_a_table():
    """A flowchart forced into a grid must fall back to plain text (measured at 25% filled)."""
    html = (
        "<table><tr><td>Customer Request</td><td></td><td></td></tr>"
        "<tr><td></td><td></td><td>Process Payment</td></tr>"
        "<tr><td>Approved?</td><td></td><td></td></tr></table>"
    )
    assert html_table_to_markdown(html) is None


def test_pipes_in_cells_are_escaped():
    html = "<table><tr><td>a|b</td><td>c</td></tr><tr><td>d</td><td>e</td></tr></table>"
    markdown = html_table_to_markdown(html)
    assert r"a\|b" in markdown


def test_data_uri_extraction_ignores_external_references():
    """An external image reference must never be fetched — that would be a network access."""
    markdown = "![a](https://example.com/x.png)\n![b](Picture2.jpg)"
    assert merge.embedded_images(markdown) == []


def test_data_uri_stripping_preserves_alt_text():
    markdown = "![Chart](data:image/png;base64,aGVsbG8=)"
    stripped = merge.strip_data_uris(markdown)
    assert stripped == "![Chart](embedded-image)"
