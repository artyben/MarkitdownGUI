"""Directory scanning, time estimation, and the OCR merge helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from markitdown_gui.engine import coverage
from markitdown_gui.engine import estimate as estimate_mod
from markitdown_gui.engine.converter import OcrOptions
from markitdown_gui.engine.ocr import merge
from markitdown_gui.engine.ocr.engine import OcrLine, lines_to_text
from markitdown_gui.engine.ocr.tables import html_table_to_markdown

# --- scanning ---------------------------------------------------------------------------------


def test_scan_separates_convertible_from_skipped(corpus: Path) -> None:
    result = estimate_mod.scan(corpus)
    names = {p.name for p in result.files}
    skipped = {s.path.name: s.reason for s in result.skipped}

    assert "text_layer.pdf" in names
    assert "deck.pptx" in names
    assert "recording.wav" in skipped
    assert "empty.txt" in skipped
    assert "Audio files are not supported." in skipped["recording.wav"]


def test_scan_gives_a_reason_for_every_skipped_file(corpus: Path) -> None:
    for skipped in estimate_mod.scan(corpus).skipped:
        assert skipped.reason and skipped.reason.strip().endswith(".")


def test_scan_deduplicates(corpus: Path) -> None:
    result = estimate_mod.scan([corpus, corpus, corpus / "readme.txt"])
    paths = [p.resolve() for p in result.files]
    assert len(paths) == len(set(paths))


def test_scan_non_recursive_ignores_subfolders(corpus: Path, tmp_path: Path) -> None:
    nested = corpus / "nested"
    nested.mkdir(exist_ok=True)
    (nested / "inner.txt").write_text("hello", encoding="utf-8")
    try:
        recursive = estimate_mod.scan(corpus, recursive=True)
        flat = estimate_mod.scan(corpus, recursive=False)
        assert any(p.name == "inner.txt" for p in recursive.files)
        assert not any(p.name == "inner.txt" for p in flat.files)
    finally:
        (nested / "inner.txt").unlink()
        nested.rmdir()


# --- estimation --------------------------------------------------------------------------------


def test_ocr_estimate_exceeds_non_ocr_estimate(corpus: Path) -> None:
    files = estimate_mod.scan(corpus).files
    with_ocr = estimate_mod.estimate_batch(files, OcrOptions(enabled=True))
    without = estimate_mod.estimate_batch(files, OcrOptions(enabled=False))
    assert with_ocr.seconds > without.seconds


def test_force_mode_ocrs_every_page(corpus: Path) -> None:
    estimate = estimate_mod.estimate_file(corpus / "text_layer.pdf", OcrOptions(mode="force"))
    assert estimate.ocr_pages == estimate.pages == 2


def test_scanned_pdf_is_predicted_to_need_ocr(corpus: Path) -> None:
    estimate = estimate_mod.estimate_file(corpus / "scanned.pdf", OcrOptions(enabled=True))
    assert estimate.ocr_pages >= 1


def test_scanned_page_is_not_double_counted_as_a_figure(corpus: Path) -> None:
    """Reject double-counting of a scanned page.

    A scanned page is one large image. Charging for full-page recognition and for a
    figure would roughly double the predicted time.
    """
    estimate = estimate_mod.estimate_file(corpus / "scanned.pdf", OcrOptions(enabled=True))
    assert estimate.figures == 0


def test_estimate_never_negative_or_nan(corpus: Path) -> None:
    for path in estimate_mod.scan(corpus).files:
        estimate = estimate_mod.estimate_file(path, OcrOptions(enabled=True))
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
def test_duration_phrasing(seconds: float, expected: str) -> None:
    assert estimate_mod.format_duration(seconds) == expected


def test_duration_never_reads_zero() -> None:
    """Rounding to the nearest five must not turn a real job into 'about 0 seconds'."""
    for seconds in [3, 3.5, 4, 4.9, 5, 6, 7]:
        assert "about 0" not in estimate_mod.format_duration(seconds)


# --- merge helpers -------------------------------------------------------------------------------


def _line(
    text: str,
    box: tuple[float, float, float, float] = (0.0, 0.0, 100.0, 20.0),
    confidence: float = 0.99,
) -> OcrLine:
    """Build a recognised line for use in the merge tests."""
    return OcrLine(text=text, confidence=confidence, box=box)


def test_lines_are_grouped_into_visual_rows() -> None:
    lines = [
        _line("Total", (200, 100, 260, 120)),
        _line("Invoice", (20, 100, 120, 120)),
        _line("Next row", (20, 200, 120, 220)),
    ]
    assert lines_to_text(lines) == "Invoice Total\nNext row"


def test_duplicate_suppression_removes_text_already_extracted() -> None:
    lines = [_line("Revenue increased twelve percent"), _line("Something entirely new")]
    kept = merge.suppress_duplicates(lines, "Revenue increased twelve percent during Q3")
    assert [line.text for line in kept] == ["Something entirely new"]


def test_duplicate_suppression_keeps_short_fragments() -> None:
    """Short strings collide by chance; losing real content is worse than a duplicate."""
    lines = [_line("Q3")]
    assert merge.suppress_duplicates(lines, "Q3 results were strong") == lines


def test_marked_block_is_delimited_and_labelled() -> None:
    block = merge.format_block("Some text", mark=True, page=4)
    assert "ocr:begin" in block and "ocr:end" in block and "page=4" in block


def test_unmarked_block_is_bare() -> None:
    block = merge.format_block("Some text", mark=False)
    assert block == "Some text"


def test_table_block_is_not_blockquoted() -> None:
    """A blockquoted Markdown table stops rendering as a table."""
    table = "| a | b |\n| --- | --- |\n| 1 | 2 |"
    block = merge.format_block(table, mark=True, is_table=True)
    assert "\n> |" not in block


def test_html_table_converts_to_markdown() -> None:
    html = (
        "<table><tr><td>Region</td><td>Q1</td></tr>"
        "<tr><td>North</td><td>1200</td></tr>"
        "<tr><td>South</td><td>980</td></tr></table>"
    )
    markdown = html_table_to_markdown(html)
    assert markdown.startswith("| Region | Q1 |")
    assert "| --- | --- |" in markdown
    assert "| North | 1200 |" in markdown


def test_sparse_grid_is_rejected_as_a_table() -> None:
    """A flowchart forced into a grid must fall back to plain text (measured at 25% filled)."""
    html = (
        "<table><tr><td>Customer Request</td><td></td><td></td></tr>"
        "<tr><td></td><td></td><td>Process Payment</td></tr>"
        "<tr><td>Approved?</td><td></td><td></td></tr></table>"
    )
    assert html_table_to_markdown(html) is None


def test_pipes_in_cells_are_escaped() -> None:
    html = "<table><tr><td>a|b</td><td>c</td></tr><tr><td>d</td><td>e</td></tr></table>"
    markdown = html_table_to_markdown(html)
    assert r"a\|b" in markdown


def test_data_uri_extraction_ignores_external_references() -> None:
    """An external image reference must never be fetched — that would be a network access."""
    markdown = "![a](https://example.com/x.png)\n![b](Picture2.jpg)"
    assert merge.embedded_images(markdown) == []


def test_data_uri_stripping_preserves_alt_text() -> None:
    markdown = "![Chart](data:image/png;base64,aGVsbG8=)"
    stripped = merge.strip_data_uris(markdown)
    assert stripped == "![Chart](embedded-image)"


# --- region planning --------------------------------------------------------------------------


def test_a_figure_found_twice_is_exported_once() -> None:
    """A raster figure enclosed by a vector cluster is one figure, not two.

    This is the duplication seen in illustrated manuals: the same drawing is found as an image and
    again as a cluster of vector primitives that also encloses its caption.
    """
    raster_box = (100.0, 100.0, 400.0, 350.0)
    enclosing = (90.0, 90.0, 420.0, 400.0)

    regions = coverage.plan_regions([raster_box], [enclosing])

    assert len(regions) == 1
    assert regions[0].box == enclosing, "The larger region is kept, because it holds the caption"
    assert regions[0].kind == "diagram"


def test_two_adjacent_figures_both_survive() -> None:
    """Touching but distinct figures must not be merged into one."""
    left = (50.0, 100.0, 280.0, 300.0)
    right = (290.0, 100.0, 520.0, 300.0)

    regions = coverage.plan_regions([left, right], [])

    assert len(regions) == 2
    assert {r.box for r in regions} == {left, right}


def test_slightly_overlapping_figures_both_survive() -> None:
    """A small overlap is two figures sharing a margin, not one figure found twice."""
    first = (50.0, 100.0, 300.0, 300.0)
    second = (280.0, 100.0, 530.0, 300.0)

    regions = coverage.plan_regions([first, second], [])

    assert len(regions) == 2


def test_regions_are_numbered_within_their_kind() -> None:
    figures = [(10.0, 10.0, 100.0, 100.0), (10.0, 200.0, 100.0, 300.0)]
    diagrams = [(300.0, 10.0, 400.0, 100.0)]

    regions = coverage.plan_regions(figures, diagrams)

    assert [(r.kind, r.index) for r in regions] == [("fig", 1), ("fig", 2), ("diagram", 1)]


def test_numbering_is_contiguous_after_a_duplicate_is_removed() -> None:
    """Removing a duplicate must not leave a gap in the numbering of exported files."""
    first = (10.0, 10.0, 200.0, 200.0)
    second = (10.0, 300.0, 200.0, 500.0)
    duplicate_of_first = (12.0, 12.0, 198.0, 198.0)

    regions = coverage.plan_regions([first, second, duplicate_of_first], [])

    assert [r.index for r in regions] == [1, 2]


def test_an_image_region_is_preferred_over_an_identical_diagram_region() -> None:
    """Where both detectors return the same box, the raster signal is the more reliable one."""
    box = (100.0, 100.0, 400.0, 350.0)

    regions = coverage.plan_regions([box], [box])

    assert len(regions) == 1
    assert regions[0].kind == "fig"


def test_planning_without_diagrams_returns_the_image_regions_unchanged() -> None:
    figures = [(10.0, 10.0, 100.0, 100.0), (200.0, 200.0, 400.0, 400.0)]

    regions = coverage.plan_regions(figures, [])

    assert [r.box for r in regions] == figures


def test_degenerate_boxes_do_not_swallow_real_regions() -> None:
    """A zero-area box overlaps nothing, and must not suppress a real figure."""
    empty = (100.0, 100.0, 100.0, 100.0)
    real = (100.0, 100.0, 400.0, 350.0)

    regions = coverage.plan_regions([empty, real], [])

    assert real in [r.box for r in regions]
