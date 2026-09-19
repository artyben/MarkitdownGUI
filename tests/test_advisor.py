"""The advisor: what it concludes from a document, and what it refuses to do.

Two kinds of test are here. The first kind fixes each rule against a fixture that exhibits the
condition it is for, so that a threshold cannot be changed without a test saying which document
class the change affects. The second kind holds the advisor to its two promises: that it never
applies what it recommends, and that analysing a document writes nothing.

The thresholds themselves were set by measurement against the evaluation corpora, not by these
fixtures — the fixtures are small and synthetic, and would justify almost any threshold. What
the fixtures establish is that each rule fires on the case it names.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from markitdown_gui.engine import advisor
from markitdown_gui.engine.advisor import AnalysisOptions
from markitdown_gui.engine.converter import OcrOptions, OutputOptions
from markitdown_gui.engine.images import ImageOptions

# --- sampling ----------------------------------------------------------------------------------


def test_a_short_document_is_read_whole() -> None:
    """Nothing is inferred from a sample when the whole document costs no more."""
    assert advisor.sample_indices(12, 60) == list(range(12))


def test_a_long_document_is_sampled_across_its_length() -> None:
    indices = advisor.sample_indices(1000, 60)

    assert len(indices) == 60
    assert max(indices) > 900, "The sample must reach the end of the document"


def test_the_sample_avoids_the_title_page() -> None:
    """Front matter is unrepresentative: a regulation volume opens with contents pages."""
    assert advisor.sample_indices(1000, 60)[0] > 0


def test_an_empty_document_is_not_sampled() -> None:
    assert advisor.sample_indices(0, 60) == []


# --- what each rule concludes --------------------------------------------------------------------


def test_a_scan_is_recognised_as_one(corpus: Path) -> None:
    """The case where getting it wrong produces an empty document."""
    advice = advisor.advise(corpus / "scanned.pdf", AnalysisOptions(check_text_layer=False))

    assert advice.profile == "scanned"
    assert advice.recommended.ocr.enabled


def test_a_scan_is_told_it_would_convert_to_nothing(corpus: Path) -> None:
    advice = advisor.advise(corpus / "scanned.pdf", AnalysisOptions(check_text_layer=False))

    assert any(finding.severity == "warning" for finding in advice.findings)


def test_a_text_document_is_not_sent_for_recognition(corpus: Path) -> None:
    """Recognition on a document that does not need it costs time and adds nothing."""
    advice = advisor.advise(corpus / "text_layer.pdf", AnalysisOptions(check_text_layer=False))

    assert advice.profile == "born_digital_text"
    assert not advice.recommended.ocr.enabled


def test_a_ruled_table_is_reported(corpus: Path) -> None:
    advice = advisor.advise(corpus / "ruled_table.pdf", AnalysisOptions(check_text_layer=False))

    assert advice.profile == "born_digital_tabular"
    assert any("table" in finding.message.lower() for finding in advice.findings)


def test_page_markers_and_provenance_are_always_advised(corpus: Path) -> None:
    """They cost nothing and are what makes a chunk traceable once a retrieval system has it."""
    advice = advisor.advise(corpus / "text_layer.pdf", AnalysisOptions(check_text_layer=False))

    assert advice.recommended.output.page_anchors
    assert advice.recommended.output.front_matter


def test_an_unnumbered_document_is_told_headings_would_do_nothing(corpus: Path) -> None:
    advice = advisor.advise(corpus / "text_layer.pdf", AnalysisOptions(check_text_layer=False))

    assert not advice.recommended.output.infer_headings
    assert any("heading" in finding.message.lower() for finding in advice.findings)


def test_an_image_needs_no_inspection_to_be_understood(corpus: Path) -> None:
    """An image is all recognition, and nothing has to be sampled to know it."""
    advice = advisor.advise(corpus / "table_image.png")

    assert advice.recommended.ocr.enabled
    assert advice.ok


def test_an_office_document_is_recognised_as_carrying_its_own_structure(corpus: Path) -> None:
    advice = advisor.advise(corpus / "figures.xlsx")

    assert advice.profile == "spreadsheet_or_office"


def test_an_unsupported_file_says_so_rather_than_guessing(corpus: Path) -> None:
    advice = advisor.advise(corpus / "recording.wav")

    assert not advice.ok
    assert "supported" in advice.error


def test_a_damaged_document_reports_the_reason_conversion_would(corpus: Path) -> None:
    """The user must not be told two different things about one document."""
    advice = advisor.advise(corpus / "corrupt.pdf", AnalysisOptions(check_text_layer=False))

    assert not advice.ok
    assert advice.error


def test_one_unreadable_document_does_not_stop_a_batch(corpus: Path) -> None:
    advices = advisor.advise_all(
        [corpus / "corrupt.pdf", corpus / "text_layer.pdf"],
        AnalysisOptions(check_text_layer=False),
    )

    assert len(advices) == 2
    assert [advice.ok for advice in advices] == [False, True]


# --- comparing the two text layers ---------------------------------------------------------------


def test_a_sound_text_layer_scores_near_one() -> None:
    extracted = "The rope has a tendency to stretch under sustained load."
    assert advisor.agreement(extracted, extracted) == pytest.approx(1.0)


def test_a_text_layer_holding_none_of_what_is_printed_scores_zero() -> None:
    assert advisor.agreement("tendency stretch sustained", "wholly different vocabulary") == 0.0


def test_a_page_recognition_cannot_read_says_nothing() -> None:
    """A blank result must not be read as a damning verdict on the text layer."""
    assert advisor.agreement("", "The rope has a tendency to stretch.") == 1.0


def test_extra_text_in_the_layer_is_not_held_against_it() -> None:
    """Extraction legitimately finds running heads too small to recognise."""
    score = advisor.agreement("rope tendency stretch", "rope tendency stretch page heading note")

    assert score == pytest.approx(1.0)


# --- what the advisor will not do ----------------------------------------------------------------


def test_advice_does_not_change_the_settings_it_was_given(corpus: Path) -> None:
    """The advisor recommends; applying is the user's act."""
    current = advisor.Recommendation(
        ocr=OcrOptions(enabled=False),
        images=ImageOptions(),
        output=OutputOptions(),
    )

    advisor.advise(corpus / "scanned.pdf", AnalysisOptions(current=current, check_text_layer=False))

    assert current.ocr.enabled is False, "The settings passed in must be untouched"


def test_analysis_writes_nothing(corpus: Path, tmp_path: Path) -> None:
    """Requirement F7.3. Analysis reads; only conversion writes."""
    before = sorted(path.name for path in corpus.iterdir())

    advisor.advise_all(
        [corpus / "text_layer.pdf", corpus / "scanned.pdf", corpus / "ruled_table.pdf"],
        AnalysisOptions(check_text_layer=False),
    )

    assert sorted(path.name for path in corpus.iterdir()) == before
    assert list(tmp_path.iterdir()) == []


def test_the_advice_names_no_document_content(corpus: Path) -> None:
    """Requirement F7.1. Findings state proportions and counts, never what was read."""
    advice = advisor.advise(corpus / "text_layer.pdf", AnalysisOptions(check_text_layer=False))

    combined = " ".join(finding.message for finding in advice.findings)

    assert "Revenue increased" not in combined
    assert "northern region" not in combined


def test_an_analysis_can_be_stopped(corpus: Path) -> None:
    """A long analysis must be cancellable, exactly as a conversion is."""
    advices = advisor.advise_all(
        [corpus / "text_layer.pdf", corpus / "ruled_table.pdf", corpus / "scanned.pdf"],
        AnalysisOptions(check_text_layer=False),
        should_continue=lambda: False,
    )

    assert advices == []


# --- combining advice over a batch ---------------------------------------------------------------


def test_a_batch_takes_the_settings_its_neediest_member_wants(corpus: Path) -> None:
    advices = advisor.advise_all(
        [corpus / "text_layer.pdf", corpus / "scanned.pdf"],
        AnalysisOptions(check_text_layer=False),
    )

    assert advisor.combine(advices).ocr.enabled, "One scan in the batch is enough"


def test_one_poor_text_layer_does_not_force_recognition_on_a_whole_batch() -> None:
    """Force mode over a batch would multiply every other member's conversion time."""
    forced = _advice_forcing_recognition()
    ordinary = [_advice_needing_nothing() for _ in range(4)]

    assert advisor.combine([forced, *ordinary]).ocr.mode == "auto"


def test_a_batch_that_is_mostly_poor_text_layers_is_forced() -> None:
    forced = [_advice_forcing_recognition() for _ in range(3)]
    ordinary = [_advice_needing_nothing()]

    assert advisor.combine([*forced, *ordinary]).ocr.mode == "force"


def test_combining_nothing_returns_the_defaults() -> None:
    combined = advisor.combine([])

    assert combined.ocr.enabled
    assert combined.ocr.mode == "auto"


def _advice_forcing_recognition() -> advisor.Advice:
    """Return advice recommending Force mode, for the batch-combining tests."""
    return advisor.Advice(
        path=Path("poor.pdf"),
        profile="poor_text_layer",
        recommended=advisor.Recommendation(
            ocr=OcrOptions(enabled=True, mode="force"),
            images=ImageOptions(),
            output=OutputOptions(),
        ),
    )


def _advice_needing_nothing() -> advisor.Advice:
    """Return advice recommending plain extraction, for the batch-combining tests."""
    return advisor.Advice(
        path=Path("plain.pdf"),
        profile="born_digital_text",
        recommended=advisor.Recommendation(
            ocr=OcrOptions(enabled=False),
            images=ImageOptions(),
            output=OutputOptions(),
        ),
    )
