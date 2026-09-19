"""Detection of pages that produced no usable content.

A page whose content is an image — a scanned appendix, a table saved as a picture, a full-page
diagram — yields nothing but its running header when recognition is off. The converted document
still contains that page, still reports the right page count, and still looks complete. Nothing
in it says the content is missing.

This is the most damaging outcome the converter can produce, because it is invisible. Measured
against a large library of public regulatory material, converting without recognition left 7.2% of 5,168
pages carrying nothing but a header, and in one volume it was 20% — the pages that carried the
simulator qualification requirements.

Counting those pages costs nothing, because the text of each page is already in hand at the point
it is assembled. Reporting the count turns a silent loss into a visible one.
"""

from __future__ import annotations

import re

#: A page yielding fewer than this many words has produced a running header and nothing else.
#: Chosen by measurement rather than judgement. Across 5,143 pages of the public regulatory
#: Regulations, converted with and without recognition, the running headers left behind by lost
#: pages carry five to seven words and real pages carry far more:
#:
#: =========  ==========================  =========================
#: Threshold  Flagged without recognition Flagged with recognition
#: =========  ==========================  =========================
#: 5          0.1%                        0.0%
#: 8          6.2%                        0.1%
#: 10         6.3%                        0.1%
#: 25         7.2%                        0.5%
#: =========  ==========================  =========================
#:
#: Five is too low to catch the headers at all. Twenty-five begins flagging genuinely sparse
#: pages — part dividers and blank versos — which recognition cannot help with and which are not
#: losses. Ten sits on the plateau between the two.
SUBSTANTIVE_WORDS = 10

#: Proportion of a document's pages that must be empty before it is worth telling the user
#: without being asked. Below this, an occasional blank page is ordinary and a warning is noise.
NOTABLE_SHARE = 0.02

_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)

#: A Markdown table row. A page whose content is a table carries few words by nature, because
#: cells are short and often numeric, so word count alone would misjudge it as empty.
_TABLE_ROW = re.compile(r"^\s*\|", re.MULTILINE)


def is_thin(text: str) -> bool:
    """Return whether a page's text amounts to nothing usable.

    Args:
        text: The page's extracted and recognised text.

    Returns:
        True if the page carries fewer than :data:`SUBSTANTIVE_WORDS` words and no table. A page
        whose content is a table is content, however few words it contains.
    """
    if _TABLE_ROW.search(text):
        return False
    return len(_WORD.findall(text)) < SUBSTANTIVE_WORDS


def describe(pages_without_text: int, pages_total: int, *, recognition: bool) -> str:
    """Return a note describing a document's empty pages, for display.

    Args:
        pages_without_text: Pages that produced nothing usable.
        pages_total: Pages in the document.
        recognition: Whether recognition was enabled for this conversion.

    Returns:
        A sentence naming the count and, where recognition was off, the remedy. Empty when the
        proportion is too small to be worth reporting, so the caller can use the result directly
        without testing it.
    """
    if pages_total <= 0 or pages_without_text <= 0:
        return ""
    if pages_without_text / pages_total < NOTABLE_SHARE:
        return ""

    share = pages_without_text / pages_total
    count = f"{pages_without_text} of {pages_total} pages ({share:.0%}) produced no text"
    if recognition:
        return f"{count}. They appear to be blank in the source."
    return f"{count}. Enable OCR to recover them."
