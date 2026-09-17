"""Combination of recognised text with text extracted from a document.

Recognition is additive: extracted text remains authoritative and is never replaced. Recognition
fills only the gaps extraction cannot cover.

Two merge paths exist:

* **PDF.** Page-oriented. Coverage analysis decides, per page, whether recognition covers the
  whole page or only its image regions. See :mod:`markitdown_gui.engine.coverage`.
* **Container formats** such as DOCX, PPTX, XLSX, EPub and HTML. The converter emits every
  embedded image as a Markdown image reference, so recognised text is injected immediately after
  the reference it belongs to. Position is therefore correct by construction and one
  implementation serves every such format.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

from .engine import OcrLine, lines_to_text

#: Opening delimiter of a recognised-content block, formatted with its attributes.
BEGIN_MARK = "<!-- ocr:begin{attrs} -->"

#: Closing delimiter of a recognised-content block.
END_MARK = "<!-- ocr:end -->"

#: Shortest normalised string compared when suppressing duplicates. Shorter fragments collide by
#: coincidence, and discarding real content is worse than retaining a duplicate.
_MIN_DUPLICATE_LENGTH = 8

_NORMALISE = re.compile(r"[^a-z0-9]+")
_IMAGE_REF = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<target>[^)]*)\)")
_DATA_URI = re.compile(r"^data:(?P<mime>image/[\w.+-]+);base64,(?P<payload>.+)$", re.DOTALL)


def format_block(
    content: str,
    *,
    mark: bool,
    page: int | None = None,
    figure: int | None = None,
    is_table: bool = False,
) -> str:
    """Wrap recognised content for insertion into a document.

    When *mark* is enabled the block is delimited and labelled, so recognised text can be
    distinguished from extracted text. Recognition has a non-zero error rate on poor scans, and
    the distinction is material to a reader.

    Args:
        content: Recognised content to wrap.
        mark: Whether to delimit and label the block.
        page: 1-based page number, if the content came from a page.
        figure: 1-based figure number within the page, if applicable.
        is_table: Whether *content* is a Markdown table. Tables are not blockquoted, because a
            blockquoted table does not render as a table.

    Returns:
        The wrapped content, or an empty string if *content* is empty or whitespace.
    """
    content = content.strip()
    if not content:
        return ""

    if not mark:
        return content

    attrs = ""
    if page is not None:
        attrs += f" page={page}"
    if figure is not None:
        attrs += f" figure={figure}"

    if figure is not None:
        label = f"Figure — OCR extracted{' table' if is_table else ' text'}"
    elif page is not None:
        label = f"Page {page} — OCR extracted text"
    else:
        label = "Table — OCR extracted" if is_table else "OCR extracted text"

    if is_table:
        body = f"**[{label}]**\n\n{content}"
    else:
        quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in content.splitlines())
        body = f"> **[{label}]**\n>\n{quoted}"

    return f"{BEGIN_MARK.format(attrs=attrs)}\n{body}\n{END_MARK}"


def _normalise(text: str) -> str:
    """Reduce *text* to lowercase alphanumerics for comparison."""
    return _NORMALISE.sub("", text.lower())


def suppress_duplicates(lines: list[OcrLine], existing_text: str) -> list[OcrLine]:
    """Discard recognised lines whose content already appears in extracted text.

    Required only where recognition covers a region that extraction also covered. Where
    recognition is confined to image regions of a page with usable text, nothing overlaps and
    this is not needed.

    Args:
        lines: Recognised lines to filter.
        existing_text: Text already extracted from the same region.

    Returns:
        The lines not already present in *existing_text*. Returns *lines* unchanged when
        *existing_text* is empty.
    """
    if not existing_text or not lines:
        return lines

    haystack = _normalise(existing_text)
    if not haystack:
        return lines

    kept: list[OcrLine] = []
    for line in lines:
        needle = _normalise(line.text)
        if len(needle) >= _MIN_DUPLICATE_LENGTH and needle in haystack:
            continue
        kept.append(line)
    return kept


@dataclass(frozen=True)
class EmbeddedImage:
    """An image embedded in Markdown as a data URI."""

    #: Offset of the start of the image reference in the source Markdown.
    start: int
    #: Offset of the end of the image reference in the source Markdown.
    end: int
    #: Decoded image bytes.
    data: bytes
    #: MIME type declared by the data URI.
    mime: str
    #: Alt text from the image reference.
    alt: str


def embedded_images(markdown: str) -> list[EmbeddedImage]:
    """Find images embedded in *markdown* as data URIs.

    Only data URIs are returned. A reference to an external file cannot be resolved offline and
    must never be fetched, because doing so would constitute network access.

    Args:
        markdown: Markdown to scan.

    Returns:
        The embedded images in document order. Empty if there are none.
    """
    found: list[EmbeddedImage] = []
    for match in _IMAGE_REF.finditer(markdown):
        data_match = _DATA_URI.match(match.group("target").strip())
        if not data_match:
            continue
        try:
            payload = base64.b64decode(data_match.group("payload"), validate=False)
        except ValueError:
            continue
        if payload:
            found.append(
                EmbeddedImage(
                    start=match.start(),
                    end=match.end(),
                    data=payload,
                    mime=data_match.group("mime"),
                    alt=match.group("alt").strip(),
                )
            )
    return found


def replace_ranges(markdown: str, replacements: dict[tuple[int, int], str]) -> str:
    """Replace spans of *markdown* with new text.

    Applied from the end of the document backwards, so offsets earlier in the document remain
    valid as the string changes length.

    Args:
        markdown: Markdown to modify.
        replacements: Mapping of ``(start, end)`` span to replacement text.

    Returns:
        The modified Markdown. Returns *markdown* unchanged if *replacements* is empty.
    """
    for start, end in sorted(replacements, key=lambda span: span[0], reverse=True):
        markdown = markdown[:start] + replacements[(start, end)] + markdown[end:]
    return markdown


def inject_after_images(markdown: str, blocks: dict[int, str]) -> str:
    """Insert blocks after the image references they describe.

    Applied from the end of the document backwards, so earlier offsets remain valid.

    Args:
        markdown: Markdown to modify.
        blocks: Mapping of image-reference end offset to the text to insert there.

    Returns:
        The modified Markdown. Returns *markdown* unchanged if *blocks* is empty.
    """
    for end in sorted(blocks, reverse=True):
        block = blocks[end]
        if block:
            markdown = markdown[:end] + "\n\n" + block + "\n" + markdown[end:]
    return markdown


def strip_data_uris(markdown: str) -> str:
    """Replace embedded image payloads with a short placeholder.

    Data URIs are requested from the converter so that embedded images can be recognised or
    exported. Once that is done the payloads serve no purpose and would inflate the output
    substantially. Alt text is preserved so the image's position and description remain.

    Args:
        markdown: Markdown to modify.

    Returns:
        The Markdown with every data URI replaced by a placeholder reference.
    """

    def replace(match: re.Match[str]) -> str:
        if not _DATA_URI.match(match.group("target").strip()):
            return match.group(0)
        alt = match.group("alt").strip()
        return f"![{alt}](embedded-image)"

    return _IMAGE_REF.sub(replace, markdown)


def page_anchor(page_number: int) -> str:
    """Return the marker identifying where a page begins.

    An HTML comment, so it is invisible wherever the Markdown is rendered but present in the
    text a retrieval system indexes. Without it a passage recovered from a long document cannot
    be traced back to a page, which is what a reader asks for first.

    Args:
        page_number: 1-based page number.

    Returns:
        The marker.
    """
    return f"<!-- page {page_number} -->"


def assemble_pdf(page_parts: list[tuple[int, str, str]], *, anchors: bool = False) -> str:
    """Assemble per-page content into one document.

    Args:
        page_parts: Tuples of ``(page_number, extracted_text, recognised_block)`` in page order.
        anchors: Whether to mark where each page begins.

    Returns:
        The assembled Markdown. Pages contributing no content are omitted, so a blank page does
        not leave a gap.
    """
    chunks: list[str] = []
    for page, extracted, recognised in page_parts:
        section = "\n\n".join(part for part in (extracted.strip(), recognised.strip()) if part)
        if section:
            chunks.append(f"{page_anchor(page)}\n\n{section}" if anchors else section)
    return "\n\n".join(chunks)


def ocr_text_of(lines: list[OcrLine]) -> str:
    """Return recognised lines as text in visual reading order.

    Args:
        lines: Recognised lines.

    Returns:
        The assembled text. Empty if *lines* is empty.
    """
    return lines_to_text(lines)


def suppress_inside(
    lines: list[OcrLine], boxes: list[tuple[float, float, float, float]]
) -> list[OcrLine]:
    """Discard recognised lines whose centre falls inside one of *boxes*.

    Used where a region of the page has already been handled in a better form than the
    whole-page pass can produce — a table recovered with its column structure intact. Matching
    on position rather than on text is necessary because the two passes recognise different
    images, the whole page and a crop of it, and so differ in their output by a character here
    and there.

    Args:
        lines: Recognised lines to filter.
        boxes: Areas to exclude, as ``(x0, top, x1, bottom)`` in pixels of the same image the
            lines were recognised from.

    Returns:
        The lines falling outside every box. Returns *lines* unchanged when *boxes* is empty.
    """
    if not boxes or not lines:
        return lines

    kept: list[OcrLine] = []
    for line in lines:
        centre_x = (line.box[0] + line.box[2]) / 2.0
        centre_y = line.centre_y
        inside = any(box[0] <= centre_x <= box[2] and box[1] <= centre_y <= box[3] for box in boxes)
        if not inside:
            kept.append(line)
    return kept


#: Words that begin a figure caption in technical documents.
_CAPTION_WORDS = r"(?:Figure|Fig\.?|Table|Diagram|Chart|Plate|Scheme|Exhibit)"

#: A caption line: a leading caption word, an identifier, then the caption's own words.
_CAPTION = re.compile(
    rf"^\s*{_CAPTION_WORDS}\s*([0-9IVXLC][\w.\u2013-]*)[.:\u2013-]?\s*(.{{0,80}})",
    re.IGNORECASE,
)

#: Longest caption text carried into a filename.
_CAPTION_WORDS_KEPT = 6


def caption_of(lines: list[OcrLine]) -> str | None:
    """Find the figure caption among a region's recognised lines.

    A generated filename such as ``p003-fig01.png`` tells a reader nothing, so a folder of them
    cannot be browsed and a figure cannot be named in a request to another tool. Where the
    figure carries a caption, it is used to make the name meaningful.

    Args:
        lines: Lines recognised within the region.

    Returns:
        The caption, trimmed to a few words, or None if no line looks like one. The result is
        document content and is sanitised before it reaches a filename.
    """
    for line in lines:
        match = _CAPTION.match(line.text)
        if not match:
            continue
        identifier, rest = match.group(1), match.group(2)
        words = rest.split()[:_CAPTION_WORDS_KEPT]
        return " ".join([identifier, *words]).strip() or identifier
    return None
