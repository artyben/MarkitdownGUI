"""Inspection of a document before conversion, and a recommendation of how to convert it.

The user guide explains which settings suit which documents. That works when the user has read
it, can tell a scanned page from a born-digital one, and is willing to open the document first.
On a five-thousand-page library the cost of choosing wrongly is an hour of conversion and a
result quietly missing part of its content, discovered later or not at all.

The decision turns out to be mechanical. Everything needed to make it is already computed by
:mod:`markitdown_gui.engine.coverage`, which runs before every conversion; the information was
simply being discarded. This module samples a document, reads those signals, and states what it
found and what it implies.

What it does not do
-------------------

It recommends and never applies. The user accepts the recommendation or ignores it, in the
interface by pressing a button and headlessly by passing ``--auto-settings``. This is the same
principle that keeps heading inference off by default: the software should not silently decide
something the user would want to know it had decided.

On sampling
-----------

Analysing every page of a thousand-page volume costs twenty to forty seconds, which is a second
conversion rather than a preliminary. Pages are therefore sampled, spread evenly through the
document rather than taken from the front, because front matter is unrepresentative: the first
twenty pages of a regulation volume are title pages and tables of contents. The sample size was
chosen by measurement; see :data:`SAMPLE_PAGES`.

Because the result is a sample, every proportion it reports is an estimate, and the advice says
so. A minority too small to appear in the sample is a minority too small to change the
recommendation.
"""

from __future__ import annotations

import re
from collections import Counter
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from . import coverage, headings, pagetext
from . import estimate as estimate_mod
from .calibration import Calibration
from .converter import IMAGE_EXTENSIONS, OcrOptions, OutputOptions
from .errors import ConversionError, CorruptFileError, PasswordProtectedError
from .images import ImageOptions
from .safelog import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from pdfplumber.page import Page

_log = get_logger(__name__)

#: Pages sampled per PDF.
#:
#: Chosen by measurement against fourteen documents of both evaluation corpora, 7,300 pages in
#: all, for which the true per-page figures are known from a full pass. The comparison is on the
#: *settings* the sample leads to, not on the profile label: profile agreement turned out not to
#: improve with sample size at all, because a profile is a hard partition of continuous signals
#: and a document sitting at 4.9% thin pages against a 5% threshold changes label on nothing.
#:
#: Judged on the settings, 60 is the smallest sample that reproduces every decision the full
#: pass makes, and it holds the error in the reported share of empty pages to about four points.
#: Smaller samples got four decisions wrong at 40 and three at 25. Accuracy is not monotonic
#: above 60 — 70 disagrees on one borderline document and 80 on none — because what remains is
#: single near-threshold decisions flipping on which pages the sample happens to land on, not a
#: sample too small to see the document.
#:
#: Measured cost of sampling sixty pages: 2 seconds on a 25-page excerpt, 4 on a 219-page
#: standard, 6 on a 1,004-page regulation volume. It is nearly flat in document length,
#: because sixty pages is sixty pages.
SAMPLE_PAGES = 60

#: Pages recognised when judging the quality of an existing text layer.
#:
#: This is the expensive part of an analysis and is deliberately small. Measured across the
#: evaluation corpora, sampling sixty pages costs 2 to 6 seconds while the whole analysis
#: costs 6 to 37, so recognising these five pages is most of the bill — a page must be
#: rendered as well as read. It is skipped entirely on a document with no text layer, where
#: there is nothing to compare against, and can be turned off with ``--no-text-layer-check``
#: where the caller already knows the text layers are sound.
RECOGNITION_SAMPLE_PAGES = 5

#: Proportion of sampled pages with no text layer above which the document is a scan.
SCANNED_SHARE = 0.6

#: Proportion of sampled pages with no or sparse text above which recognition is advised. Set
#: low because this is the silent-loss case: the pages convert to nothing and the output still
#: looks complete.
MIXED_SHARE = 0.05

#: Proportion of detected ruled tables that must be rejected as unusable before the text layer
#: is judged too poor to read tables from.
TABLE_REJECTION_SHARE = 0.8

#: Vector diagram candidates per page above which diagram export is advised.
DIAGRAM_PER_PAGE = 0.2

#: Headings per page above which heading inference is advised, and below which it is reported
#: as having nothing to do.
HEADINGS_PER_PAGE = 0.33
HEADINGS_PER_PAGE_NEGLIGIBLE = 0.05

#: Proportion of pages carrying at least one promotable heading, above which inference is
#: advised whatever the rate per page says.
#:
#: Two statistics are used because the rate per page alone is heavy-tailed and estimates badly
#: from a sample. A regulation volume averages 1.25 headings a page while only 7% of its pages
#: carry any: the mean is made almost entirely by a handful of contents pages, so a sample that
#: misses them reports a rate near zero for a document that is in fact densely sectioned. The
#: share of pages carrying a heading is a plain proportion and behaves. Measured across both
#: corpora it separates cleanly — 4.6% to 79% for documents that number their sections against
#: 0% to 1.2% for those that do not — so the threshold sits in the gap.
HEADINGS_PAGE_SHARE = 0.03

#: Proportion of recognised words that must be found in the extracted text for a text layer to
#: be judged sound. Below it, Force mode is recommended. See :func:`_text_layer_agreement`.
#:
#: Measured over the fourteen corpus documents, eight sampled pages each. Born-digital documents
#: sit between 0.94 and 1.00, nine of them above 0.97. The one document the evaluation
#: independently identified as carrying an old recognition layer — a scanned technical manual
#: from the 1970s — scored 0.67, and the next lowest, an illustrated procedure manual dense
#: with captioned line drawings, 0.88.
#:
#: The threshold is set at 0.80 rather than in the middle of that gap, because the measure has a
#: known confound and the mistake it would make is expensive. Words printed inside a figure are
#: read by recognition and are legitimately absent from the text layer, so a document of
#: diagrams scores low without its text layer being at fault; the illustrated manual is
#: probably that case rather than a poor layer. Force mode re-reads every page and can multiply a
#: conversion's duration several times over, whereas failing to recommend it leaves the user
#: with a merely mediocre text layer and a guide that tells them what to try. At 0.80 the rule
#: fires only on the case the evaluation actually established.
AGREEMENT_THRESHOLD = 0.80

#: A word, for comparing recognised text with extracted text. Digits are excluded because a
#: page of figures matches itself by coincidence, and single or double letters match too often
#: to distinguish a poor text layer from a good one.
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)

#: How a document is characterised. The profile selects the recommendation; the findings
#: explain it.
type Profile = Literal[
    "born_digital_text",
    "born_digital_tabular",
    "scanned",
    "mixed",
    "poor_text_layer",
    "diagram_heavy",
    "spreadsheet_or_office",
    "unsupported",
]

#: How much a finding matters.
type Severity = Literal["information", "caution", "warning"]

#: Human-readable names for the profiles, for display.
PROFILE_NAMES: dict[str, str] = {
    "born_digital_text": "Typeset text",
    "born_digital_tabular": "Typeset text with tables",
    "scanned": "Scanned document",
    "mixed": "Typeset text with scanned pages",
    "poor_text_layer": "Poor text layer",
    "diagram_heavy": "Diagram-heavy document",
    "spreadsheet_or_office": "Office document",
    "unsupported": "Not convertible",
}


@dataclass(frozen=True)
class Finding:
    """One thing observed about a document, and what it implies."""

    #: How much it matters.
    severity: Severity
    #: A plain statement of what was observed and what follows from it.
    message: str


@dataclass(frozen=True)
class Recommendation:
    """The settings advised for a document."""

    ocr: OcrOptions
    images: ImageOptions
    output: OutputOptions


@dataclass(frozen=True)
class Advice:
    """What analysing one document found, and what it recommends.

    Carries no document content: page counts, proportions and settings only. The findings name
    what was observed, never what was read.
    """

    #: The document the advice is about.
    path: Path
    #: How the document was characterised.
    profile: Profile
    #: The settings advised.
    recommended: Recommendation
    #: What was observed, most important first.
    findings: list[Finding] = field(default_factory=list)
    #: Pages examined, and pages in the document.
    pages_sampled: int = 0
    pages_total: int = 0
    #: Predicted duration under the recommendation, and under the settings currently chosen.
    estimate_seconds: float = 0.0
    estimate_seconds_current: float = 0.0
    #: Why the document could not be analysed, when it could not be.
    error: str = ""

    @property
    def ok(self) -> bool:
        """Return whether the document was analysed."""
        return not self.error

    @property
    def profile_name(self) -> str:
        """Return the profile's human-readable name."""
        return PROFILE_NAMES.get(self.profile, self.profile)


@dataclass
class _Signals:
    """What a sample of a document's pages showed.

    Counts rather than proportions, so that a page failing to parse reduces the sample rather
    than corrupting the result.
    """

    pages_total: int = 0
    pages_sampled: int = 0
    #: Pages with no usable text layer.
    pages_none: int = 0
    #: Pages with a sparse text layer.
    pages_mixed: int = 0
    #: Ruled tables found in the text layer, and candidates rejected as unusable.
    tables: int = 0
    table_candidates: int = 0
    #: Raster figures and vector diagram candidates.
    figures: int = 0
    diagrams: int = 0
    #: Lines heading inference would promote, and pages carrying at least one of them.
    headings: int = 0
    pages_with_headings: int = 0
    #: Agreement between recognised text and the extracted text layer, where it was measured.
    agreement: float | None = None

    @property
    def empty_share(self) -> float:
        """Return the proportion of sampled pages with no text layer."""
        return self.pages_none / self.pages_sampled if self.pages_sampled else 0.0

    @property
    def thin_share(self) -> float:
        """Return the proportion of sampled pages with no or only sparse text."""
        if not self.pages_sampled:
            return 0.0
        return (self.pages_none + self.pages_mixed) / self.pages_sampled

    @property
    def diagrams_per_page(self) -> float:
        """Return vector diagram candidates per sampled page."""
        return self.diagrams / self.pages_sampled if self.pages_sampled else 0.0

    @property
    def headings_per_page(self) -> float:
        """Return promotable heading lines per sampled page."""
        return self.headings / self.pages_sampled if self.pages_sampled else 0.0

    @property
    def heading_page_share(self) -> float:
        """Return the proportion of sampled pages carrying at least one promotable heading."""
        return self.pages_with_headings / self.pages_sampled if self.pages_sampled else 0.0

    @property
    def is_sectioned(self) -> bool:
        """Return whether heading inference has enough to work with.

        Either statistic suffices, for the reason given at :data:`HEADINGS_PAGE_SHARE`.
        """
        return (
            self.headings_per_page >= HEADINGS_PER_PAGE
            or self.heading_page_share >= HEADINGS_PAGE_SHARE
        )


def sample_indices(pages_total: int, sample_size: int) -> list[int]:
    """Return the page indices to examine, spread evenly through the document.

    Args:
        pages_total: Pages in the document.
        sample_size: Most pages to examine.

    Returns:
        Zero-based page indices, ascending and distinct. Every page when the document is no
        longer than the sample.
    """
    if pages_total <= 0:
        return []
    if pages_total <= sample_size:
        return list(range(pages_total))
    step = pages_total / sample_size
    # Offset by half a step so the sample sits in the middle of each band rather than on its
    # leading edge, which keeps page one — a title page in most documents — out of the sample.
    last = pages_total - 1
    return sorted({min(last, int(index * step + step / 2)) for index in range(sample_size)})


def _sample_pdf(path: Path, sample_size: int) -> _Signals:
    """Examine a sample of a PDF's pages.

    Args:
        path: PDF to examine.
        sample_size: Most pages to examine.

    Returns:
        What the sampled pages showed. A page that cannot be examined reduces the sample rather
        than failing the analysis, matching how conversion treats one bad page.

    Raises:
        ConversionError: If the document cannot be opened at all.
    """
    import pdfplumber  # noqa: PLC0415  (deferred: heavy optional dependency)

    signals = _Signals()
    try:
        document = pdfplumber.open(str(path))
    except Exception as exc:
        raise _open_failure(path, exc) from exc

    with document:
        signals.pages_total = len(document.pages)
        for index in sample_indices(signals.pages_total, sample_size):
            page = document.pages[index]
            try:
                _record_page(signals, page)
            except Exception:  # noqa: BLE001  (contained: one page must not fail the analysis)
                _log.debug("A sampled page could not be examined")
            finally:
                page.close()
    return signals


def _record_page(signals: _Signals, page: Page) -> None:
    """Fold one examined page into *signals*.

    Args:
        signals: Totals to accumulate into.
        page: Page to examine.
    """
    content = pagetext.extract(page)
    text = content.text
    signals.pages_sampled += 1

    classification = coverage.classify(len(text.strip()))
    if classification is coverage.Coverage.NONE:
        signals.pages_none += 1
    elif classification is coverage.Coverage.MIXED:
        signals.pages_mixed += 1

    signals.tables += len(content.table_boxes)
    signals.table_candidates += content.tables_detected
    signals.figures += len(coverage.image_boxes(page))
    signals.diagrams += sum(
        1
        for box in coverage.diagram_boxes(page)
        if coverage.keep_diagram(page, box, content.table_boxes)
    )
    promotable = _promotable_headings(text)
    signals.headings += promotable
    signals.pages_with_headings += 1 if promotable else 0


def _promotable_headings(text: str) -> int:
    """Return how many lines heading inference would promote in *text*."""
    before = sum(1 for line in text.splitlines() if line.startswith("#"))
    after = sum(1 for line in headings.promote(text).splitlines() if line.startswith("#"))
    return max(0, after - before)


def _open_failure(path: Path, exc: Exception) -> ConversionError:
    """Return the error to raise when a document cannot be opened.

    The engine already distinguishes encryption from corruption, and the advisor must report
    the same reason the conversion would, so the user is not told two different things about
    one document.
    """
    from .ocr import raster  # noqa: PLC0415  (deferred: heavy optional dependency)

    try:
        if raster.is_encrypted(path):
            return PasswordProtectedError(path.name)
    except Exception:  # noqa: BLE001  (contained: the original failure is the one to report)
        _log.debug("Encryption could not be checked for a document being analysed")
    _log.debug("A document could not be opened for analysis: %s", type(exc).__name__)
    return CorruptFileError(path.name)


def _text_layer_agreement(path: Path, signals: _Signals) -> float | None:
    """Return how far a document's text layer agrees with what is printed on its pages.

    A scanned document that was put through recognition years ago has a text layer, so nothing
    looks wrong: the page yields text and the conversion reports no loss. The text is simply
    not what the page says. Detecting this needs the page image, so a few pages are recognised
    and the result compared with what extraction produced for the same pages.

    Agreement is measured as the proportion of recognised words that also appear in the
    extracted text. That direction is deliberate. Extraction may legitimately find more than
    recognition does — text set too small to recognise, text inside a figure — but a word
    plainly visible on the page and absent from the text layer means the text layer is missing
    it.

    Args:
        path: Document to check.
        signals: What sampling already found, used to skip the check where it cannot inform.

    Returns:
        The median agreement over the pages compared, from 0.0 to 1.0, or None when the check
        did not run: on a document with no usable text layer there is nothing to compare, and
        on one that cannot be rendered the check is simply unavailable.
    """
    if signals.pages_total <= 0 or signals.empty_share >= SCANNED_SHARE:
        return None

    import pdfplumber  # noqa: PLC0415  (deferred: heavy optional dependency)

    from .ocr import engine as ocr_engine  # noqa: PLC0415  (deferred: heavy optional dependency)
    from .ocr import raster  # noqa: PLC0415  (deferred: heavy optional dependency)

    scores: list[float] = []
    try:
        recogniser = ocr_engine.shared_engine()
        document = raster.open_pdf(path)
    except Exception:  # noqa: BLE001  (contained: the check is an improvement, not a requirement)
        _log.debug("Text-layer quality could not be checked")
        return None

    try:
        with pdfplumber.open(str(path)) as plumb:
            indices = sample_indices(len(plumb.pages), RECOGNITION_SAMPLE_PAGES)
            for index in indices:
                page = plumb.pages[index]
                try:
                    extracted = page.extract_text() or ""
                    if len(extracted.strip()) < coverage.HIGH_CHAR_THRESHOLD:
                        continue
                    rendered = raster.render_page(document, index)
                    lines = recogniser.recognise(rendered.array)
                    scores.append(agreement(ocr_engine.lines_to_text(lines), extracted))
                except Exception:  # noqa: BLE001  (contained: one page must not fail the check)
                    _log.debug("A page could not be compared with its text layer")
                finally:
                    page.close()
    except Exception:  # noqa: BLE001  (contained: the check is an improvement, not a requirement)
        _log.debug("Text-layer quality could not be checked")
        return None
    finally:
        with suppress(Exception):
            document.close()

    if not scores:
        return None
    scores.sort()
    return scores[len(scores) // 2]


def agreement(recognised: str, extracted: str) -> float:
    """Return the proportion of recognised words that appear in the extracted text.

    Args:
        recognised: Text read from the page image.
        extracted: Text taken from the page's own text layer.

    Returns:
        A value from 0.0 to 1.0. Returns 1.0 when recognition found nothing, since a page
        recognition cannot read says nothing about the quality of its text layer.
    """
    found = Counter(word.lower() for word in _WORD.findall(recognised))
    if not found:
        return 1.0
    have = Counter(word.lower() for word in _WORD.findall(extracted))
    matched = sum(min(count, have[word]) for word, count in found.items())
    return matched / sum(found.values())


# --- turning signals into advice ----------------------------------------------------------------
#
# The profile is a label, and the recommendation is derived from the signals directly rather
# than from the label. That separation was forced by measurement: comparing a sampled profile
# with the profile a full pass gives, agreement did not improve as the sample grew — a hundred
# pages scored worse than fifty. The cause is that a profile is a hard partition of continuous
# signals, so a document sitting at 4.9% thin pages against a 5% threshold changes label on
# nothing. Judged instead by whether the sample produces the same *settings* as a full pass,
# the measurement behaves as expected. The label is for the user to read; the settings are what
# is acted on, and they are what was tuned.


def _profile_for(signals: _Signals) -> Profile:
    """Characterise a document from what sampling found, for display.

    The order is the order of consequence. A document that is mostly scan must be recognised or
    it converts to nothing, so that is decided first. A text layer that exists but is wrong is
    next, because it is the failure the user cannot see. Everything after that describes the
    document rather than deciding anything.

    Args:
        signals: What the sample showed.

    Returns:
        The profile.
    """
    ordered: list[tuple[bool, Profile]] = [
        (signals.pages_sampled == 0, "unsupported"),
        (signals.empty_share >= SCANNED_SHARE, "scanned"),
        (
            signals.agreement is not None and signals.agreement < AGREEMENT_THRESHOLD,
            "poor_text_layer",
        ),
        (signals.thin_share >= MIXED_SHARE, "mixed"),
        (signals.diagrams_per_page >= DIAGRAM_PER_PAGE, "diagram_heavy"),
        (bool(signals.tables), "born_digital_tabular"),
    ]
    for applies, profile in ordered:
        if applies:
            return profile
    return "born_digital_text"


def _recommend(signals: _Signals) -> Recommendation:
    """Return the settings advised for a document.

    Each decision is taken from the signal that bears on it, not from the profile, for the
    reason given above this section.

    Args:
        signals: What the sample showed.

    Returns:
        The recommendation.
    """
    # Recognition is advised whenever there is something for it to recover: pages with no usable
    # text, or figures whose labels are in the image rather than the text layer. The asymmetry
    # is deliberate — recognising a document that did not need it costs time, and not
    # recognising one that did costs content, silently.
    force = signals.agreement is not None and signals.agreement < AGREEMENT_THRESHOLD
    recognise = force or signals.thin_share >= MIXED_SHARE or signals.figures > 0

    export_diagrams = signals.diagrams_per_page >= DIAGRAM_PER_PAGE
    export = export_diagrams or signals.figures > 0
    images = ImageOptions(
        mode="export" if export else "placeholder",
        export_pages=False,
        export_diagrams=export_diagrams,
    )

    return Recommendation(
        ocr=OcrOptions(
            enabled=recognise,
            mode="force" if force else "auto",
            mark=True,
            tables=True,
        ),
        images=images,
        # Page markers and provenance cost nothing and are what makes a passage traceable once
        # it has been chunked by a retrieval system, so they are always advised. Heading
        # inference is advised only where the document is numbered enough for it to do work.
        output=OutputOptions(
            page_anchors=True,
            infer_headings=signals.is_sectioned,
            front_matter=True,
        ),
    )


def _findings_for(profile: Profile, signals: _Signals) -> list[Finding]:
    """Return what the user should be told, most important first.

    Each finding states what was observed and what follows from it, so that the recommendation
    can be judged rather than merely accepted.

    Args:
        profile: How the document was characterised.
        signals: What the sample showed.

    Returns:
        The findings.
    """
    findings: list[Finding] = []
    _add_coverage_findings(findings, profile, signals)
    _add_structure_findings(findings, signals)
    return findings


def _add_coverage_findings(findings: list[Finding], profile: Profile, signals: _Signals) -> None:
    """Add the findings about what the document's text layer does and does not hold."""
    projected = round(signals.thin_share * signals.pages_total)

    if profile == "scanned":
        findings.append(
            Finding(
                "warning",
                f"{signals.empty_share:.0%} of the pages examined have no text layer. This is a "
                f"scanned document: without recognition it converts to almost nothing.",
            )
        )
    elif profile == "poor_text_layer":
        findings.append(
            Finding(
                "warning",
                f"The text layer disagrees with what is printed on the pages: only "
                f"{signals.agreement:.0%} of the words read from the page images were found in "
                f"it. This is usually an old recognition layer. Force mode reads the pages "
                f"again and is likely to be more faithful.",
            )
        )
    elif signals.thin_share >= MIXED_SHARE:
        findings.append(
            Finding(
                "warning",
                f"About {signals.thin_share:.0%} of pages have little or no text layer - "
                f"roughly {projected:,} of {signals.pages_total:,}. Converting without "
                f"recognition would lose them, and the output would not look incomplete.",
            )
        )
    else:
        findings.append(
            Finding(
                "information",
                "Every page examined has a usable text layer. Conversion will be fast and "
                "exact, and recognition is needed only for text inside figures.",
            )
        )


def _add_structure_findings(findings: list[Finding], signals: _Signals) -> None:
    """Add the findings about tables, figures and section numbering."""
    rejected = signals.table_candidates - signals.tables
    if signals.table_candidates and rejected / signals.table_candidates >= TABLE_REJECTION_SHARE:
        findings.append(
            Finding(
                "caution",
                f"{signals.table_candidates} ruled regions were offered as tables and "
                f"{signals.tables} held up. The rules are drawn but the text layer does not "
                f"place words inside them, so the tables will arrive as prose. Recognition "
                f"recovers them from the page image instead.",
            )
        )
    elif signals.tables:
        findings.append(
            Finding(
                "information",
                f"{signals.tables} ruled tables found in the pages examined. They will be "
                f"preserved as Markdown tables.",
            )
        )

    if signals.diagrams_per_page >= DIAGRAM_PER_PAGE:
        findings.append(
            Finding(
                "caution",
                f"Vector diagrams were found on the pages examined, about "
                f"{signals.diagrams_per_page:.1f} a page. Their content is lines, not text, so "
                f"exporting them as images keeps something a reader can be shown.",
            )
        )
    elif signals.figures:
        findings.append(
            Finding(
                "information",
                f"{signals.figures} figures found in the pages examined. Exporting them gives "
                f"a file that can be supplied alongside the Markdown.",
            )
        )

    if signals.is_sectioned:
        projected = max(
            round(signals.headings_per_page * signals.pages_total),
            round(signals.heading_page_share * signals.pages_total),
        )
        findings.append(
            Finding(
                "information",
                f"The document numbers its sections - roughly {projected:,} of them. Heading "
                f"inference will give the output a structure a retrieval system can use.",
            )
        )
    elif signals.headings_per_page < HEADINGS_PER_PAGE_NEGLIGIBLE:
        findings.append(
            Finding(
                "information",
                "The document does not number its sections, so heading inference would add "
                "nothing.",
            )
        )


# --- the public entry points --------------------------------------------------------------------


@dataclass(frozen=True)
class AnalysisOptions:
    """How an analysis is to be run.

    Gathered into one object rather than passed separately, so that the interface, the headless
    entry point and the tests all present the same choices in the same shape.
    """

    #: The settings presently chosen, so the cost of following the advice can be shown against
    #: the cost of ignoring it. The application's defaults when not given.
    current: Recommendation | None = None
    #: Most pages to examine per document. The default was chosen by measurement.
    sample_pages: int = SAMPLE_PAGES
    #: Whether a few pages are recognised to judge whether an existing text layer is sound.
    #: Costs about a second a page, and is the only part of analysis that loads the models.
    check_text_layer: bool = True
    #: What has been learned about this machine's speed, applied to both estimates.
    machine: Calibration | None = None


def advise(path: Path, options: AnalysisOptions | None = None) -> Advice:
    """Examine a document and recommend how to convert it.

    Args:
        path: Document to examine.
        options: How to run the analysis. Defaults apply when not given.

    Returns:
        The advice. A document that cannot be examined returns advice whose :attr:`Advice.ok`
        is false and whose :attr:`Advice.error` says why, because one unreadable document must
        not stop a batch being analysed.
    """
    options = options or AnalysisOptions()
    if path.suffix.lower() == ".pdf":
        return _advise_pdf(path, options)
    return _advise_other(path, options)


def advise_all(
    paths: list[Path],
    options: AnalysisOptions | None = None,
    *,
    should_continue: Callable[[], bool] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
) -> list[Advice]:
    """Examine several documents.

    Args:
        paths: Documents to examine, in order.
        options: How to run the analysis. Defaults apply when not given.
        should_continue: Consulted between documents; analysis stops when it returns False, so
            that a long analysis is cancellable exactly as a conversion is.
        on_progress: Called with ``(completed, total)`` after each document.

    Returns:
        One piece of advice per document examined. Shorter than *paths* if analysis was
        cancelled.
    """
    results: list[Advice] = []
    for position, path in enumerate(paths, start=1):
        if should_continue is not None and not should_continue():
            break
        results.append(advise(path, options))
        if on_progress is not None:
            on_progress(position, len(paths))
    return results


def combine(advices: list[Advice]) -> Recommendation:
    """Return one recommendation covering a whole batch.

    A batch is converted under one set of settings, so the settings have to suit the document
    that needs the most. Each option is therefore enabled if any document wants it, except
    Force mode, which is enabled only when the documents wanting it are the majority: forcing
    recognition over a batch because one member has a poor text layer would multiply the
    conversion time of every other member for no gain.

    Args:
        advices: The advice for each document. Documents that could not be examined are
            ignored.

    Returns:
        The combined recommendation. The application's defaults when nothing was examined.
    """
    usable = [advice for advice in advices if advice.ok]
    if not usable:
        return _defaults()

    forced = sum(1 for advice in usable if advice.recommended.ocr.mode == "force")
    force = forced * 2 > len(usable)

    def any_of(predicate: Callable[[Advice], bool]) -> bool:
        return any(predicate(advice) for advice in usable)

    export = any_of(lambda advice: advice.recommended.images.mode == "export")
    return Recommendation(
        ocr=OcrOptions(
            enabled=force or any_of(lambda advice: advice.recommended.ocr.enabled),
            mode="force" if force else "auto",
            mark=True,
            tables=True,
        ),
        images=ImageOptions(
            mode="export" if export else "placeholder",
            export_pages=False,
            export_diagrams=any_of(lambda advice: advice.recommended.images.export_diagrams),
        ),
        output=OutputOptions(
            page_anchors=True,
            infer_headings=any_of(lambda advice: advice.recommended.output.infer_headings),
            front_matter=True,
        ),
    )


def _advise_pdf(path: Path, options: AnalysisOptions) -> Advice:
    """Examine a PDF."""
    try:
        signals = _sample_pdf(path, options.sample_pages)
    except ConversionError as exc:
        return Advice(
            path=path, profile="unsupported", recommended=_defaults(), error=exc.user_message()
        )

    if options.check_text_layer:
        signals.agreement = _text_layer_agreement(path, signals)

    profile = _profile_for(signals)
    recommended = _recommend(signals)
    return Advice(
        path=path,
        profile=profile,
        recommended=recommended,
        findings=_findings_for(profile, signals),
        pages_sampled=signals.pages_sampled,
        pages_total=signals.pages_total,
        estimate_seconds=_estimate(path, recommended, options.machine),
        estimate_seconds_current=_estimate(path, options.current or _defaults(), options.machine),
    )


def _advise_other(path: Path, options: AnalysisOptions) -> Advice:
    """Examine a document that is not a PDF.

    Only PDFs carry the ambiguity the advisor exists to resolve. An Office document holds real
    text and real tables, and an image file is an image; for both the right settings follow
    from the format, and nothing has to be inspected to know them.
    """
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        profile: Profile = "scanned"
        recommended = Recommendation(
            ocr=OcrOptions(enabled=True, mode="auto", mark=True, tables=True),
            images=ImageOptions(mode="export"),
            output=OutputOptions(front_matter=True),
        )
        findings = [
            Finding(
                "information",
                "This is an image. All of its text comes from recognition, and the output "
                "marks it as recognised.",
            )
        ]
    elif suffix in estimate_mod.SUPPORTED_EXTENSIONS:
        profile = "spreadsheet_or_office"
        recommended = Recommendation(
            ocr=OcrOptions(enabled=True, mode="auto", mark=True, tables=True),
            images=ImageOptions(mode="placeholder"),
            output=OutputOptions(front_matter=True),
        )
        findings = [
            Finding(
                "information",
                "This format carries its own text and table structure, so conversion is exact. "
                "Recognition applies only to text inside any images it contains.",
            )
        ]
    else:
        return Advice(
            path=path,
            profile="unsupported",
            recommended=_defaults(),
            error=f"{suffix or 'No extension'} is not a supported file type.",
        )

    return Advice(
        path=path,
        profile=profile,
        recommended=recommended,
        findings=findings,
        estimate_seconds=_estimate(path, recommended, options.machine),
        estimate_seconds_current=_estimate(path, options.current or _defaults(), options.machine),
    )


def _defaults() -> Recommendation:
    """Return the application's own default settings."""
    return Recommendation(ocr=OcrOptions(), images=ImageOptions(), output=OutputOptions())


def _estimate(path: Path, settings: Recommendation, machine: Calibration | None) -> float:
    """Return the predicted duration of converting one document under *settings*."""
    try:
        return estimate_mod.estimate_batch(
            [path], settings.ocr, settings.images, machine=machine
        ).seconds
    except Exception:  # noqa: BLE001  (contained: a missing estimate must not fail the advice)
        return 0.0


def describe(advice: Advice) -> str:
    """Return the advice as plain text, for a console or a log of a headless run.

    Args:
        advice: The advice to render.

    Returns:
        A short report, in ASCII throughout, for the reason given at :func:`summarise`. Names
        the document by its file name only, never its contents.
    """
    if not advice.ok:
        return f"{advice.path.name}: {advice.error}"

    lines = [f"{advice.path.name}: {advice.profile_name}"]
    if advice.pages_total:
        lines.append(
            f"  {advice.pages_sampled} of {advice.pages_total:,} pages examined"
            if advice.pages_sampled < advice.pages_total
            else f"  {advice.pages_total:,} pages, all examined"
        )
    lines.extend(f"  {_MARKS[finding.severity]} {finding.message}" for finding in advice.findings)
    lines.append(f"  Recommended: {summarise(advice.recommended)}")
    lines.append(
        f"  Estimated:   {estimate_mod.format_duration(advice.estimate_seconds)} as recommended, "
        f"{estimate_mod.format_duration(advice.estimate_seconds_current)} as currently set"
    )
    return "\n".join(lines)


#: How each severity is shown in plain text. ASCII, because a console code page that cannot
#: render a symbol would fail the write rather than print a substitute.
_MARKS: dict[str, str] = {"information": "-", "caution": "!", "warning": "!!"}


def summarise(recommendation: Recommendation) -> str:
    """Return a one-line description of a recommendation, for display.

    Deliberately ASCII. This string reaches a console as well as the window, and a Windows
    console running a legacy code page renders a typographic separator as a replacement
    character, which makes correct output look broken.
    """
    parts: list[str] = []
    if not recommendation.ocr.enabled:
        parts.append("recognition off")
    else:
        parts.append("recognition " + ("forced" if recommendation.ocr.mode == "force" else "auto"))
        if recommendation.ocr.tables:
            parts.append("tables")
    parts.append(f"{recommendation.images.mode} images")
    if recommendation.images.export_diagrams:
        parts.append("diagrams")
    if recommendation.output.page_anchors:
        parts.append("page markers")
    if recommendation.output.infer_headings:
        parts.append("headings")
    if recommendation.output.front_matter:
        parts.append("provenance")
    return ", ".join(parts)
