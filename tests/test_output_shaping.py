"""Output settings that exist for a downstream retrieval system rather than a reader.

Page anchors, inferred headings, front matter, splitting and merging. Each must add structure
without altering the document's words.
"""

from __future__ import annotations

import re
from pathlib import Path

from markitdown_gui.engine import assembly, headings
from markitdown_gui.engine.converter import (
    Converter,
    ImageOptions,
    OcrOptions,
    OutputOptions,
    write_output,
)

_WORD = re.compile(r"[A-Za-z0-9]+")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)


def words(text: str) -> list[str]:
    """Return the document's own words, ignoring markers, comments and punctuation."""
    return _WORD.findall(_COMMENT.sub(" ", text))


# --- page anchors -----------------------------------------------------------------------------


def test_page_anchors_are_added_when_asked(corpus: Path) -> None:
    result = Converter(
        ocr=OcrOptions(enabled=False), output=OutputOptions(page_anchors=True)
    ).convert_file(corpus / "text_layer.pdf")

    assert "<!-- page 1 -->" in result.markdown
    assert "<!-- page 2 -->" in result.markdown


def test_page_anchors_are_absent_by_default(corpus: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "text_layer.pdf")

    assert "<!-- page" not in result.markdown


def test_page_anchors_add_no_words(corpus: Path) -> None:
    """An anchor is a marker. It must not change the document's text."""
    source = corpus / "text_layer.pdf"
    plain = Converter(ocr=OcrOptions(enabled=False)).convert_file(source).markdown
    anchored = (
        Converter(ocr=OcrOptions(enabled=False), output=OutputOptions(page_anchors=True))
        .convert_file(source)
        .markdown
    )

    assert words(anchored) == words(plain), "Anchors changed the document's words"


# --- inferred headings ------------------------------------------------------------------------


def test_numbered_sections_become_headings() -> None:
    text = "5.3.12 Speech displays.\nOrdinary prose follows here."

    promoted = headings.promote(text)

    assert promoted.startswith("### 5.3.12 Speech displays.")
    assert "Ordinary prose follows here." in promoted


def test_heading_depth_follows_the_numbering() -> None:
    assert headings.promote("5.3 Controls").startswith("## ")
    assert headings.promote("5.3.1 Controls").startswith("### ")
    assert headings.promote("5.3.1.2.3.4.5 Controls").startswith("###### ")


def test_a_measurement_is_not_a_heading() -> None:
    """A decimal quantity at the start of a line is not a section number."""
    assert headings.promote("5.5 mm clearance is required") == "5.5 mm clearance is required"


def test_a_single_number_is_not_a_heading() -> None:
    """A lone number introduces a list item far more often than a section."""
    assert headings.promote("1 Introduction") == "1 Introduction"


def test_a_long_numbered_line_is_not_a_heading() -> None:
    line = "5.3 " + "word " * 40
    assert headings.promote(line) == line


def test_table_rows_and_quotes_are_left_alone() -> None:
    text = "| 5.3 Controls | x |\n> 5.3 Controls\n#### 5.3 Controls"
    assert headings.promote(text) == text


def test_inferring_headings_adds_no_words(corpus: Path) -> None:
    """The guarantee that every word originates in the source must survive inference."""
    source = corpus / "text_layer.pdf"
    plain = Converter(ocr=OcrOptions(enabled=False)).convert_file(source).markdown
    inferred = (
        Converter(ocr=OcrOptions(enabled=False), output=OutputOptions(infer_headings=True))
        .convert_file(source)
        .markdown
    )

    assert words(inferred) == words(plain)


# --- front matter -----------------------------------------------------------------------------


def test_front_matter_records_the_source_and_settings(corpus: Path) -> None:
    result = Converter(
        ocr=OcrOptions(enabled=False), output=OutputOptions(front_matter=True)
    ).convert_file(corpus / "text_layer.pdf")

    assert result.markdown.startswith("---\n")
    assert "text_layer.pdf" in result.markdown
    assert "pages: 2" in result.markdown
    assert "recognition: off" in result.markdown


def test_front_matter_is_absent_by_default(corpus: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "text_layer.pdf")

    assert not result.markdown.startswith("---")


# --- splitting --------------------------------------------------------------------------------


def _paged(pages: int) -> str:
    """Return a document of *pages* pages, each carrying an anchor."""
    return "\n\n".join(
        f"{assembly.page_anchor(page)}\n\nContent of page {page}." for page in range(1, pages + 1)
    )


def test_splitting_divides_at_page_boundaries() -> None:
    parts = assembly.split_by_pages(_paged(6), 2)

    assert len(parts) == 3
    assert [(first, last) for first, last, _ in parts] == [(1, 2), (3, 4), (5, 6)]
    assert "Content of page 1." in parts[0][2]
    assert "Content of page 3." in parts[1][2]


def test_splitting_loses_no_content() -> None:
    parts = assembly.split_by_pages(_paged(7), 3)
    recombined = " ".join(text for _first, _last, text in parts)

    for page in range(1, 8):
        assert f"Content of page {page}." in recombined


def test_a_document_without_anchors_is_not_split() -> None:
    parts = assembly.split_by_pages("Just some text.", 2)

    assert len(parts) == 1
    assert parts[0][2] == "Just some text."


def test_written_parts_carry_an_index(tmp_path: Path) -> None:
    parts = assembly.write_parts(_paged(4), Path("Manual.pdf"), tmp_path, 2)

    assert len(parts) == 2
    assert all(part.path.is_file() for part in parts)
    index = tmp_path / "Manual [index].md"
    assert index.is_file()
    for part in parts:
        assert part.path.name in index.read_text(encoding="utf-8")


def test_split_parts_are_written_only_inside_the_output_folder(tmp_path: Path) -> None:
    out = tmp_path / "chosen"

    parts = assembly.write_parts(_paged(1), Path("Manual.pdf"), out, 1)

    for part in parts:
        assert part.path.parent == out


# --- merging ----------------------------------------------------------------------------------


def test_merging_keeps_every_document_under_its_own_heading() -> None:
    merged = assembly.merge_documents(
        [("first.pdf", "Content of the first."), ("second.pdf", "Content of the second.")],
        title="Batch",
    )

    assert "# Batch" in merged
    assert "## first.pdf" in merged
    assert "## second.pdf" in merged
    assert merged.index("## first.pdf") < merged.index("## second.pdf")


def test_merging_nothing_yields_nothing() -> None:
    assert assembly.merge_documents([], title="Batch") == ""


# --- inline images on PDFs --------------------------------------------------------------------


def test_inline_mode_carries_pdf_figures(corpus: Path) -> None:
    """Inline mode had no effect on PDFs, whose figures are areas of a page, not embedded data."""
    result = Converter(
        ocr=OcrOptions(enabled=False), images=ImageOptions(mode="inline")
    ).convert_file(corpus / "scanned.pdf")

    assert "data:image/png;base64," in result.markdown


def test_placeholder_mode_carries_no_payload(corpus: Path) -> None:
    """The same document under the default image mode must carry no image data."""
    result = Converter(
        ocr=OcrOptions(enabled=True, mode="auto"), images=ImageOptions(mode="placeholder")
    ).convert_file(corpus / "scanned.pdf")

    assert "data:image" not in result.markdown


def test_written_output_is_unaffected_by_shaping(corpus: Path, tmp_path: Path) -> None:
    """Shaping changes the content of the file, never where it is written."""
    result = Converter(
        ocr=OcrOptions(enabled=False),
        output=OutputOptions(page_anchors=True, front_matter=True, infer_headings=True),
    ).convert_file(corpus / "text_layer.pdf")
    written = write_output(result.markdown, corpus / "text_layer.pdf", tmp_path)

    assert written is not None
    assert written.parent == tmp_path
    assert written.name == "text_layer.md"
