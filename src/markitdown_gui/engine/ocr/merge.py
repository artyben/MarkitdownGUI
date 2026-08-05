"""Merging OCR output into MarkItDown output.

Core principle: **OCR is additive and never degrades the extracted result.** Where a text layer
exists it stays authoritative; OCR only fills gaps the text layer cannot cover.

Two merge paths:

* **PDF** — page-oriented. Coverage analysis decides per page whether OCR covers the whole page
  or only its image regions (see :mod:`..coverage`).
* **Container formats** (DOCX, PPTX, XLSX, EPub, HTML) — MarkItDown already emits every embedded
  image as a Markdown image reference. We OCR each one and inject the result immediately after
  the reference, so placement is correct by construction and one implementation covers every
  such format.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass

from ..safelog import get_logger
from .engine import OcrLine, lines_to_text

_log = get_logger(__name__)

BEGIN_MARK = "<!-- ocr:begin{attrs} -->"
END_MARK = "<!-- ocr:end -->"


def format_block(
    content: str,
    *,
    mark: bool,
    page: int | None = None,
    figure: int | None = None,
    is_table: bool = False,
) -> str:
    """Wrap OCR-derived content for insertion into the document.

    When *mark* is enabled (the default) the block is delimited and labelled. Provenance matters:
    OCR has a real error rate on poor scans, and a reader — human or machine — should be able to
    tell recognised text from extracted text.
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

    label = "Table — OCR extracted" if is_table else "OCR extracted text"
    if page is not None and figure is None:
        label = f"Page {page} — OCR extracted text"
    elif figure is not None:
        label = f"Figure — OCR extracted{' table' if is_table else ' text'}"

    if is_table:
        # A Markdown table must not be blockquoted or it stops rendering as a table.
        body = f"**[{label}]**\n\n{content}"
    else:
        body = "\n".join(f"> {line}" if line.strip() else ">" for line in content.splitlines())
        body = f"> **[{label}]**\n>\n{body}"

    return f"{BEGIN_MARK.format(attrs=attrs)}\n{body}\n{END_MARK}"


# --- duplicate suppression -------------------------------------------------------------------

_NORMALISE = re.compile(r"[^a-z0-9]+")


def _normalise(text: str) -> str:
    return _NORMALISE.sub("", text.lower())


def suppress_duplicates(lines: list[OcrLine], existing_text: str) -> list[OcrLine]:
    """Drop OCR lines whose content already appears in the extracted text.

    Only needed in MIXED and Force modes. In Auto mode on a HIGH-coverage page, OCR is confined
    to image regions, so there is nothing to deduplicate by construction — which is why this is
    a narrow safety net rather than the primary mechanism.
    """
    if not existing_text or not lines:
        return lines

    haystack = _normalise(existing_text)
    if not haystack:
        return lines

    kept: list[OcrLine] = []
    for line in lines:
        needle = _normalise(line.text)
        # Very short fragments match by coincidence; keep them rather than lose content.
        if len(needle) >= 8 and needle in haystack:
            continue
        kept.append(line)
    return kept


# --- container formats: inject after embedded image references --------------------------------

#: Matches Markdown image references, capturing data URIs and plain paths alike.
_IMAGE_REF = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<target>[^)]*)\)")
_DATA_URI = re.compile(r"^data:(?P<mime>image/[\w.+-]+);base64,(?P<payload>.+)$", re.DOTALL)


@dataclass(frozen=True)
class EmbeddedImage:
    start: int
    end: int
    data: bytes
    mime: str
    alt: str


def embedded_images(markdown: str) -> list[EmbeddedImage]:
    """Find embedded images in Markdown, with their offsets, bytes and declared type.

    Only data-URI images are returned. A reference to an external file cannot be resolved
    offline and, critically, must never be fetched — doing so would be a network access.

    The MIME type is carried so that an exported image can keep its original format: re-encoding
    a JPEG as PNG would be both lossy and larger.
    """
    found: list[EmbeddedImage] = []
    for match in _IMAGE_REF.finditer(markdown):
        target = match.group("target").strip()
        data_match = _DATA_URI.match(target)
        if not data_match:
            continue
        try:
            payload = base64.b64decode(data_match.group("payload"), validate=False)
        except Exception:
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
    """Replace ``(start, end)`` spans with new text, applied right-to-left.

    Used to swap a base64 image reference for one pointing at an exported file. Working
    backwards keeps the earlier offsets valid as the string changes length.
    """
    for (start, end) in sorted(replacements, key=lambda span: span[0], reverse=True):
        markdown = markdown[:start] + replacements[(start, end)] + markdown[end:]
    return markdown


def inject_after_images(markdown: str, blocks: dict[int, str]) -> str:
    """Insert OCR blocks after their corresponding image references.

    *blocks* maps the end offset of an image reference to the text to insert there. Applied in
    reverse offset order so that earlier offsets stay valid.
    """
    if not blocks:
        return markdown
    for end in sorted(blocks, reverse=True):
        block = blocks[end]
        if block:
            markdown = markdown[:end] + "\n\n" + block + "\n" + markdown[end:]
    return markdown


def strip_data_uris(markdown: str) -> str:
    """Replace base64 image payloads with a short placeholder.

    Data URIs are requested so that embedded images can be OCR'd (see
    :func:`embedded_images`). Once that is done the payloads serve no purpose and would inflate
    the output enormously — a deck with a dozen screenshots can run to tens of megabytes of
    base64. The alt text is preserved so the image's position and description remain visible.
    """

    def replace(match: re.Match[str]) -> str:
        target = match.group("target").strip()
        if not _DATA_URI.match(target):
            return match.group(0)
        alt = match.group("alt").strip()
        return f"![{alt}](embedded-image)" if alt else "![](embedded-image)"

    return _IMAGE_REF.sub(replace, markdown)


def assemble_pdf(page_parts: list[tuple[int, str, str]]) -> str:
    """Assemble per-page ``(page_number, extracted_text, ocr_block)`` into one document.

    Page order is preserved; empty parts are dropped so a blank page does not leave a gap.
    """
    chunks: list[str] = []
    for _page, extracted, ocr_block in page_parts:
        section = "\n\n".join(part for part in (extracted.strip(), ocr_block.strip()) if part)
        if section:
            chunks.append(section)
    return "\n\n".join(chunks)


def ocr_text_of(lines: list[OcrLine]) -> str:
    """Readable text for a set of recognised lines, preserving visual row order."""
    return lines_to_text(lines)
