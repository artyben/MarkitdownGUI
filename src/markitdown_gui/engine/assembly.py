"""Reshaping converted documents to suit what the receiving system will accept.

A converted document is one Markdown file, which is the right shape for a reader. It is often
the wrong shape for the system it is destined for: a corporate AI tool may accept only a few
files at a time, may refuse a file above a certain size, or may not read a folder at all. The
answer is not to convert differently but to present the same conversion differently.

Two operations are offered, and both are reversible in the sense that nothing is discarded:

* **Splitting** a long document into parts, at page boundaries, with an index listing them.
* **Merging** several documents into one file, each under a heading naming its source.

Splitting requires page anchors, since they are what marks the boundaries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .errors import OutputWriteError
from .ocr.merge import page_anchor

#: Matches a page anchor and captures its number.
_ANCHOR = re.compile(r"^<!--\s*page\s+(\d+)\s*-->\s*$", re.MULTILINE)

#: Smallest number of pages a part may contain.
MIN_PAGES_PER_PART = 1


@dataclass(frozen=True)
class Part:
    """One part of a split document."""

    #: Path written.
    path: Path
    #: First page in the part.
    first_page: int
    #: Last page in the part.
    last_page: int


def split_by_pages(markdown: str, pages_per_part: int) -> list[tuple[int, int, str]]:
    """Divide a document at page boundaries.

    Args:
        markdown: Converted document carrying page anchors.
        pages_per_part: Pages in each part. Values below one are treated as one.

    Returns:
        Tuples of ``(first_page, last_page, markdown)``. A document with no page anchors comes
        back as a single part covering page zero, since there is nothing to divide it on.
    """
    pages_per_part = max(MIN_PAGES_PER_PART, pages_per_part)
    matches = list(_ANCHOR.finditer(markdown))
    if not matches:
        return [(0, 0, markdown)]

    # Anything before the first anchor belongs to the first part.
    parts: list[tuple[int, int, str]] = []
    boundaries = [(int(m.group(1)), m.start()) for m in matches]
    boundaries.append((boundaries[-1][0] + 1, len(markdown)))

    start_index = 0
    while start_index < len(boundaries) - 1:
        end_index = min(start_index + pages_per_part, len(boundaries) - 1)
        first_page = boundaries[start_index][0]
        last_page = boundaries[end_index][0] - 1
        begin = 0 if start_index == 0 else boundaries[start_index][1]
        text = markdown[begin : boundaries[end_index][1]].strip()
        if text:
            parts.append((first_page, last_page, text))
        start_index = end_index
    return parts


def write_parts(markdown: str, source: Path, output_dir: Path, pages_per_part: int) -> list[Part]:
    """Write a document as numbered parts, with an index.

    Args:
        markdown: Converted document carrying page anchors.
        source: Source document, used to derive the filenames.
        output_dir: Folder to write into, created if absent.
        pages_per_part: Pages in each part.

    Returns:
        The parts written, in order.

    Raises:
        OutputWriteError: If the folder cannot be created or a file cannot be written.
    """
    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputWriteError(filename=source.name) from exc

    divided = split_by_pages(markdown, pages_per_part)
    written: list[Part] = []
    for number, (first, last, text) in enumerate(divided, start=1):
        label = f"p{first:03d}-{last:03d}" if last >= first > 0 else f"part{number:02d}"
        target = output_dir / f"{source.stem} [{label}].md"
        header = f"<!-- part {number} of {len(divided)} of {source.stem} -->\n\n"
        try:
            target.write_text(header + text + "\n", encoding="utf-8")
        except OSError as exc:
            raise OutputWriteError(filename=target.name) from exc
        written.append(Part(path=target, first_page=first, last_page=last))

    _write_index(source, output_dir, written)
    return written


def _write_index(source: Path, output_dir: Path, parts: list[Part]) -> None:
    """Write the index listing a split document's parts.

    Args:
        source: Source document.
        output_dir: Folder the parts were written to.
        parts: Parts written.

    Raises:
        OutputWriteError: If the index cannot be written.
    """
    lines = [
        f"# {source.stem}",
        "",
        f"Converted in {len(parts)} parts.",
        "",
        "| Part | Pages | File |",
        "|---|---|---|",
    ]
    for number, part in enumerate(parts, start=1):
        pages = f"{part.first_page} to {part.last_page}" if part.last_page else "all"
        lines.append(f"| {number} | {pages} | `{part.path.name}` |")
    lines.append("")

    target = output_dir / f"{source.stem} [index].md"
    try:
        target.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise OutputWriteError(filename=target.name) from exc


def merge_documents(documents: list[tuple[str, str]], title: str) -> str:
    """Combine several converted documents into one.

    Args:
        documents: Tuples of ``(source_name, markdown)`` in the order they should appear.
        title: Heading for the combined document.

    Returns:
        The combined Markdown, each document under a heading naming its source so that a
        passage can still be attributed. Empty if *documents* is empty.
    """
    if not documents:
        return ""

    parts = [f"# {title}", "", f"{len(documents)} documents.", ""]
    for name, markdown in documents:
        parts += [f"## {name}", "", markdown.strip(), ""]
    return "\n".join(parts).strip() + "\n"


__all__ = ["Part", "merge_documents", "page_anchor", "split_by_pages", "write_parts"]
