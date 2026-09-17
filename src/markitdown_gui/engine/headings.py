"""Inference of heading structure from a document's own section numbering.

A PDF records no headings. It records glyphs at positions, and whether a line is a heading is
something a human infers from its size and placement. Converted PDFs therefore arrive as flat
text, and a retrieval system given flat text divides it by position rather than by section: a
passage answering a question may be split from the heading that says what it is about.

Technical documents almost always number their sections in the body text — ``5.3.12.1 Use.`` —
and that numbering survives conversion. This module promotes such lines to Markdown headings at
a depth matching the numbering.

What this does and does not do
------------------------------

It adds ``#`` characters at the start of a line. It adds no words, removes none, and reorders
none: the guarantee that every character of prose originates in the source document is
unaffected, and a test holds that to account. It is nonetheless inference — a line may be
numbered without being a heading — so it is off by default and is offered as a choice.
"""

from __future__ import annotations

import re

#: A numbered line: an identifier such as ``5.3.12.1``, then the heading's own text.
_NUMBERED = re.compile(r"^(?P<number>\d+(?:\.\d+)*)\.?\s+(?P<title>\S.*)$")

#: Deepest heading level Markdown defines.
MAX_LEVEL = 6

#: Longest line still considered a heading. A numbered paragraph runs on; a heading does not.
MAX_HEADING_LENGTH = 100

#: Shortest title accepted, to reject a numbered line whose remainder is a stray character.
MIN_TITLE_LENGTH = 2


def _is_heading(number: str, title: str, line: str) -> bool:
    """Return whether a numbered line reads as a heading.

    Args:
        number: The leading identifier.
        title: The text following it.
        line: The whole line.

    Returns:
        True if the line should be promoted.
    """
    if len(line) > MAX_HEADING_LENGTH or len(title) < MIN_TITLE_LENGTH:
        return False
    if not title[0].isupper():
        # A heading begins with a capital. This rejects "5.5 mm clearance is required".
        return False
    if title[0].isdigit() or title.startswith(("mm", "cm", "in", "ft")):
        return False
    # A single number followed by prose is more often a list item than a section heading, so a
    # heading is required to carry at least two components: "5.3" rather than "5".
    return "." in number


def promote(text: str) -> str:
    """Promote numbered section lines in *text* to Markdown headings.

    Args:
        text: Markdown for one page or document.

    Returns:
        The text with numbered section lines prefixed by heading markers. Lines already
        carrying a marker, and lines inside a table, are left alone.
    """
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "|", ">", "<!--")):
            out.append(line)
            continue

        match = _NUMBERED.match(stripped)
        if not match or not _is_heading(match["number"], match["title"], stripped):
            out.append(line)
            continue

        depth = min(match["number"].count(".") + 1, MAX_LEVEL)
        out.append(f"{'#' * depth} {stripped}")
    return "\n".join(out)
