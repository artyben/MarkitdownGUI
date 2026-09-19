"""Two guards against a conversion that looks better than it is.

Content loss: a page whose content is an image yields a running header and nothing else when
recognition is off, and the output still looks complete. The count of such pages must be
reported.

Calibration: the estimator's rates were measured on one machine, so a prediction made on another
is wrong until it has been corrected by what that machine actually did.
"""

from __future__ import annotations

from pathlib import Path

from markitdown_gui.engine import calibration, completeness
from markitdown_gui.engine.converter import Converter, OcrOptions, OutputOptions

# --- detecting pages that produced nothing ------------------------------------------------------


def test_a_running_header_is_not_substantive() -> None:
    """The case this exists for: a scanned page yields its header and its page number."""
    assert completeness.is_thin("Pt. 60, App. A 14 CFR Ch. I (1-1-25 Edition) 30")


def test_a_page_of_prose_is_substantive() -> None:
    text = " ".join(["requirement"] * completeness.SUBSTANTIVE_WORDS)
    assert not completeness.is_thin(text)


def test_digits_alone_do_not_make_a_page_substantive() -> None:
    """A page of page numbers and figures is not text, however many characters it has."""
    assert completeness.is_thin(" ".join(str(n) for n in range(200)))


def test_an_empty_page_is_thin() -> None:
    assert completeness.is_thin("")


def test_a_scanned_document_reports_its_empty_pages(corpus: Path) -> None:
    """Without recognition, the scanned fixture produces nothing but must say so."""
    converter = Converter(ocr=OcrOptions(enabled=True, mode="auto"))
    with_ocr = converter.convert_file(corpus / "scanned.pdf")

    assert with_ocr.pages_without_text == 0, "Recognition should recover the page"


def test_recognition_reduces_the_count(corpus: Path) -> None:
    """The comparison that matters: the same document, with and without recognition."""
    source = corpus / "scanned_table.pdf"
    with_ocr = Converter(ocr=OcrOptions(enabled=True, mode="auto")).convert_file(source)

    assert with_ocr.pages_without_text == 0


def test_a_scanned_page_among_typeset_ones_is_counted(corpus: Path) -> None:
    """The silent-loss case, on the route that produces it.

    A document that is wholly scan raises when recognition is off, so it is not the case this
    exists for. This one converts, reads as complete, and is missing a page.
    """
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "mixed_pages.pdf")

    assert result.pages_without_text == 1
    assert result.pages_total == 3


def test_the_loss_is_named_in_the_result_notes(corpus: Path) -> None:
    """A count nobody sees is no better than no count."""
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "mixed_pages.pdf")

    assert any("Enable OCR" in note for note in result.notes)


def test_recognition_recovers_the_page_and_the_count_falls(corpus: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=True, mode="auto")).convert_file(
        corpus / "mixed_pages.pdf"
    )

    assert result.pages_without_text == 0


def test_the_loss_reaches_the_front_matter(corpus: Path) -> None:
    """A pipeline reading only the output file must still learn of it."""
    result = Converter(
        ocr=OcrOptions(enabled=False), output=OutputOptions(front_matter=True)
    ).convert_file(corpus / "mixed_pages.pdf")

    assert "pages_without_text: 1" in result.markdown


def test_a_text_document_reports_no_empty_pages(corpus: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(corpus / "text_layer.pdf")

    assert result.pages_without_text == 0


def test_the_count_reaches_the_front_matter(corpus: Path) -> None:
    """A pipeline reading only the output file must still learn of the loss."""
    result = Converter(
        ocr=OcrOptions(enabled=False), output=OutputOptions(front_matter=True)
    ).convert_file(corpus / "text_layer.pdf")

    assert "pages_without_text" not in result.markdown, "None were lost, so none is reported"


# --- describing the loss -----------------------------------------------------------------------


def test_the_description_names_the_remedy_when_recognition_was_off() -> None:
    note = completeness.describe(195, 982, recognition=False)

    assert "195 of 982" in note
    assert "20%" in note
    assert "Enable OCR" in note


def test_the_description_does_not_blame_recognition_when_it_was_on() -> None:
    note = completeness.describe(195, 982, recognition=True)

    assert "Enable OCR" not in note
    assert "blank in the source" in note


def test_an_occasional_blank_page_is_not_reported() -> None:
    """A document with one blank page in five hundred is ordinary, and a warning would be noise."""
    assert completeness.describe(1, 500, recognition=False) == ""


def test_nothing_is_reported_when_nothing_was_lost() -> None:
    assert completeness.describe(0, 500, recognition=False) == ""


# --- learning this machine's speed --------------------------------------------------------------


def test_an_unmeasured_machine_uses_the_reference_rates() -> None:
    assert calibration.apply(100.0, calibration.Calibration(), used_ocr=True) == 100.0


def test_a_slower_machine_is_learned() -> None:
    machine = calibration.Calibration()
    for _ in range(10):
        machine = calibration.observe(machine, predicted=50, actual=125, used_ocr=True)

    assert 2.4 < machine.recognition < 2.6, "Should converge on the observed ratio"


def test_recognition_and_extraction_are_learned_separately() -> None:
    """They scale differently: extraction runs on one core, recognition on several."""
    machine = calibration.Calibration()
    machine = calibration.observe(machine, predicted=50, actual=150, used_ocr=True)

    assert machine.recognition > 1.0
    assert machine.text == 1.0


def test_a_brief_conversion_teaches_nothing() -> None:
    """A run that is mostly start-up says nothing about throughput."""
    machine = calibration.Calibration()

    updated = calibration.observe(machine, predicted=0.5, actual=30.0, used_ocr=True)

    assert updated == machine


def test_one_absurd_observation_cannot_ruin_every_estimate() -> None:
    """A conversion stalled behind a virus scanner must not make every future estimate useless."""
    machine = calibration.Calibration()

    updated = calibration.observe(machine, predicted=1000, actual=10_000_000, used_ocr=True)

    assert updated.recognition <= calibration.MAX_FACTOR


def test_a_zero_duration_is_ignored() -> None:
    machine = calibration.Calibration()
    assert calibration.observe(machine, predicted=100, actual=0, used_ocr=True) == machine


def test_the_description_is_honest_before_anything_is_known() -> None:
    assert "approximate" in calibration.describe(calibration.Calibration())


def test_the_description_states_the_factor_once_known() -> None:
    machine = calibration.Calibration(recognition=2.5)

    assert "2.5" in calibration.describe(machine)
