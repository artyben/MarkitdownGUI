"""Image export — correctness, and the compliance rules that constrain it.

The export tests marked below are **build-gating**: writing image files is the only part of the
product that puts document content on disk under a name of its own, so the boundary of where it
may write is enforced, not assumed.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from contextlib import suppress
from pathlib import Path
from urllib.parse import unquote

import numpy as np
import pytest

from markitdown_gui.engine import safelog
from markitdown_gui.engine.converter import Converter, OcrOptions, write_output
from markitdown_gui.engine.errors import OutputWriteError
from markitdown_gui.engine.images import (
    ImageExporter,
    ImageOptions,
    ImageOrigin,
    is_worth_exporting,
    sidecar_name,
    slugify,
)
from markitdown_gui.engine.ocr.engine import OcrLine
from markitdown_gui.engine.ocr.merge import caption_of

EXPORT = ImageOptions(mode="export")
NO_OCR = OcrOptions(enabled=False)
WITH_OCR = OcrOptions(enabled=True)

_IMAGE_REF = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<target>[^)]*)\)")


def references(markdown: str) -> list[str]:
    return [m.group("target") for m in _IMAGE_REF.finditer(markdown)]


# --- filters -----------------------------------------------------------------------------


def test_tiny_images_are_rejected() -> None:
    assert not is_worth_exporting(np.zeros((10, 10, 3), dtype=np.uint8))


def test_uniform_images_are_rejected() -> None:
    """A solid colour block is a spacer or a rule, not content."""
    assert not is_worth_exporting(np.full((200, 200, 3), 255, dtype=np.uint8))


def test_varied_images_are_accepted() -> None:
    rng = np.random.default_rng(0)
    assert is_worth_exporting(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8))


# --- naming and folder ---------------------------------------------------------------------


def test_sidecar_name_is_derived_from_the_document() -> None:
    assert sidecar_name("Quarterly Report") == "Quarterly Report_images"


@pytest.mark.parametrize("stem", ["../../evil", "..\\..\\evil", "a/b/c", "a:b", "....", "con*"])
def test_sidecar_name_cannot_escape_the_output_folder(tmp_path: Path, stem: str) -> None:
    """Document names reach this function from the filesystem and must not steer the path."""
    name = sidecar_name(stem)
    assert "/" not in name and "\\" not in name and ":" not in name
    resolved = (tmp_path / name).resolve()
    assert resolved.parent == tmp_path.resolve()


def test_no_folder_is_created_when_nothing_is_exported(tmp_path: Path) -> None:
    exporter = ImageExporter(tmp_path, "doc", EXPORT)
    exporter.export_array(np.zeros((4, 4, 3), dtype=np.uint8))  # rejected by the filter
    exporter.discard_if_empty()
    assert not exporter.folder.exists()


def test_folder_is_created_only_on_first_write(tmp_path: Path) -> None:
    rng = np.random.default_rng(1)
    exporter = ImageExporter(tmp_path, "doc", EXPORT)
    assert not exporter.folder.exists()
    exporter.export_array(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8))
    assert exporter.folder.is_dir()


# --- deduplication -------------------------------------------------------------------------


def test_identical_images_are_written_once(tmp_path: Path) -> None:
    """A logo repeated on fifty slides must not become fifty files."""
    rng = np.random.default_rng(2)
    array = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    exporter = ImageExporter(tmp_path, "doc", EXPORT)

    first = exporter.export_array(array, ImageOrigin(index=1))
    repeats = [exporter.export_array(array, ImageOrigin(index=n)) for n in range(2, 12)]

    assert exporter.stats.written == 1
    assert exporter.stats.deduplicated == 10
    assert len(list(exporter.folder.iterdir())) == 1
    assert all(r.reference == first.reference for r in repeats)


# --- format preservation --------------------------------------------------------------------


def test_original_bytes_and_format_are_preserved(tmp_path: Path) -> None:
    """Re-encoding a JPEG as PNG would be both lossy and larger."""
    from PIL import Image  # noqa: PLC0415  (deferred: heavy fixture dependency)

    rng = np.random.default_rng(3)
    buffer = io.BytesIO()
    Image.fromarray(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)).save(buffer, format="JPEG")
    payload = buffer.getvalue()

    exporter = ImageExporter(tmp_path, "doc", EXPORT)
    exported = exporter.export_bytes(payload, ImageOrigin(index=1), mime="image/jpeg")

    assert exported.path.suffix == ".jpg"
    assert exported.path.read_bytes() == payload


def test_extension_follows_the_bytes_not_the_declared_type(tmp_path: Path) -> None:
    """A document may declare a MIME type that does not match its payload."""
    from PIL import Image  # noqa: PLC0415  (deferred: heavy fixture dependency)

    buffer = io.BytesIO()
    rng = np.random.default_rng(4)
    Image.fromarray(rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)).save(buffer, format="PNG")
    exporter = ImageExporter(tmp_path, "doc", EXPORT)
    exported = exporter.export_bytes(buffer.getvalue(), ImageOrigin(index=1), mime="image/jpeg")
    assert exported.path.suffix == ".png"


# --- end-to-end ------------------------------------------------------------------------------


def test_pptx_embedded_image_is_exported_and_referenced(corpus: Path, tmp_path: Path) -> None:
    result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(
        corpus / "deck.pptx", output_dir=tmp_path
    )
    assert result.images_exported >= 1
    assert result.images_folder is not None and result.images_folder.is_dir()

    targets = [t for t in references(result.markdown) if "_images/" in t]
    assert targets, "the Markdown must reference the exported file"
    assert "base64," not in result.markdown, "the payload must not also remain inline"


def test_reference_resolves_relative_to_the_markdown(corpus: Path, tmp_path: Path) -> None:
    """The .md and its images must work as a pair wherever they are moved."""
    source = corpus / "deck.pptx"
    result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(source, output_dir=tmp_path)
    written = write_output(result.markdown, source, tmp_path)

    for target in references(result.markdown):
        if "_images/" not in target:
            continue
        resolved = (written.parent / unquote(target)).resolve()
        assert resolved.is_file(), f"reference does not resolve: {target}"


def test_export_works_with_ocr_disabled(corpus: Path, tmp_path: Path) -> None:
    """Export and OCR are independent features; neither should require the other."""
    result = Converter(ocr=NO_OCR, images=EXPORT).convert_file(
        corpus / "deck.pptx", output_dir=tmp_path
    )
    assert result.images_exported >= 1
    assert not result.used_ocr


def test_pdf_figures_are_exported(corpus: Path, tmp_path: Path) -> None:
    result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(
        corpus / "scanned.pdf", output_dir=tmp_path
    )
    assert result.images_exported >= 1
    names = [p.name for p in result.images_folder.iterdir()]
    assert any(name.startswith("p001-") for name in names), names


def test_scanned_page_export_does_not_duplicate_its_own_figure(
    corpus: Path, tmp_path: Path
) -> None:
    """A scanned page is one full-page image; exporting page *and* region duplicates it."""
    result = Converter(
        ocr=WITH_OCR, images=ImageOptions(mode="export", export_pages=True)
    ).convert_file(corpus / "scanned.pdf", output_dir=tmp_path)

    names = [p.name for p in result.images_folder.iterdir()]
    assert any(n.endswith("-page.png") for n in names)
    assert not any("fig" in n for n in names), f"page and figure both exported: {names}"


def test_standalone_image_is_exported(corpus: Path, tmp_path: Path) -> None:
    result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(
        corpus / "table_image.png", output_dir=tmp_path
    )
    assert result.images_exported == 1


def test_no_sidecar_folder_for_a_document_without_images(corpus: Path, tmp_path: Path) -> None:
    result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(
        corpus / "text_layer.pdf", output_dir=tmp_path
    )
    assert result.images_exported == 0
    assert result.images_folder is None
    assert not any(p.is_dir() for p in tmp_path.iterdir())


def test_placeholder_mode_writes_nothing(corpus: Path, tmp_path: Path) -> None:
    result = Converter(ocr=WITH_OCR, images=ImageOptions(mode="placeholder")).convert_file(
        corpus / "deck.pptx", output_dir=tmp_path
    )
    assert result.images_exported == 0
    assert list(tmp_path.iterdir()) == []


def test_export_requires_an_output_folder(corpus: Path) -> None:
    with pytest.raises(OutputWriteError):
        Converter(ocr=NO_OCR, images=EXPORT).convert_file(corpus / "deck.pptx")


# --- compliance (build-gating) ------------------------------------------------------------------


def test_no_image_is_written_outside_the_output_folder(corpus: Path, tmp_path: Path) -> None:
    """The direct analogue of the A2 retention test, for the one feature that writes images."""
    output = tmp_path / "chosen"
    output.mkdir()
    sentinel = tmp_path / "outside"
    sentinel.mkdir()

    corpus_before = {p.name for p in corpus.iterdir()}
    converter = Converter(
        ocr=WITH_OCR, images=ImageOptions(mode="export", export_pages=True, export_diagrams=True)
    )
    for path in sorted(corpus.iterdir()):
        if path.is_file():
            # Some corpus fixtures are deliberately unconvertible; what matters here is
            # only where files are written.
            with suppress(Exception):
                result = converter.convert_file(path, output_dir=output)
                write_output(result.markdown, path, output)

    assert list(sentinel.iterdir()) == [], "wrote outside the chosen output folder"
    assert {p.name for p in corpus.iterdir()} == corpus_before, "wrote into the input folder"

    for item in output.rglob("*"):
        assert output.resolve() in item.resolve().parents or item.parent == output


def test_malicious_image_name_cannot_escape(tmp_path: Path) -> None:
    """A document-supplied image name must never influence the output path.

    Filenames are generated, so this is enforced by construction rather than by sanitising —
    but the property is asserted here so a future change cannot quietly reintroduce it.
    """
    rng = np.random.default_rng(5)
    array = rng.integers(0, 255, (200, 200, 3), dtype=np.uint8)
    exporter = ImageExporter(tmp_path / "out", "doc", EXPORT)
    exported = exporter.export_array(array, ImageOrigin(caption="../../../evil"))

    assert exported.path.parent == exporter.folder
    assert ".." not in exported.reference
    assert exported.path.name.startswith("fig")


def test_docx_with_traversal_image_part_stays_contained(tmp_path: Path) -> None:
    """An Office file is a ZIP; its image parts can be named anything at all."""
    document = tmp_path / "crafted.docx"
    with zipfile.ZipFile(document, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/media/../../../escaped.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 100)
        zf.writestr("word/document.xml", "<document/>")

    output = tmp_path / "out"
    output.mkdir()
    # Failing to parse a deliberately crafted file is an acceptable outcome; the
    # assertion below is about containment, not success.
    with suppress(Exception):
        Converter(ocr=NO_OCR, images=EXPORT).convert_file(document, output_dir=output)
    assert not (tmp_path / "escaped.png").exists()
    assert not (tmp_path.parent / "escaped.png").exists()


def test_exported_image_paths_are_never_logged(corpus: Path, tmp_path: Path) -> None:
    """Extends the A3 policy to the new feature."""
    log_dir = tmp_path / "logs"
    safelog.configure_logging(enabled=True, log_dir=log_dir, level=logging.DEBUG)
    try:
        result = Converter(ocr=WITH_OCR, images=EXPORT).convert_file(
            corpus / "deck.pptx", output_dir=tmp_path
        )
        logging.getLogger("test.canary").error("CANARY")
        for handler in logging.getLogger().handlers:
            handler.flush()

        text = "\n".join(
            p.read_text(encoding="utf-8", errors="replace") for p in log_dir.glob("*.log*")
        )
        assert "CANARY" in text
        assert "deck.pptx" not in text
        if result.images_folder:
            assert result.images_folder.name not in text
            for image in result.images_folder.iterdir():
                assert image.name not in text
    finally:
        safelog.clear_sensitive()
        safelog.configure_logging(enabled=False)


# --- caption-derived filenames ------------------------------------------------------------------


def test_a_caption_makes_the_filename_meaningful() -> None:
    """A folder of p003-fig01.png cannot be browsed; a caption fixes that."""
    name = ImageExporter._name("fig", 3, 1, ".png", "1-11. Wire-rope cutter")

    assert name == "p003-fig01-1-11-wire-rope-cutter.png"


def test_a_crafted_caption_cannot_escape_the_folder() -> None:
    """The caption is document content, so it is treated as hostile."""
    hostile_captions = (
        "../../../evil",
        r"..\..\evil",
        r"C:\Windows\system32\evil",
        "/etc/passwd",
    )
    for hostile in hostile_captions:
        name = ImageExporter._name("fig", 3, 1, ".png", hostile)
        assert "/" not in name
        assert "\\" not in name
        assert ".." not in name
        assert name.startswith("p003-fig01-")
        assert name.endswith(".png")


def test_a_caption_never_replaces_the_generated_name() -> None:
    """Identity comes from the generated part, so two figures cannot collide on one caption."""
    first = ImageExporter._name("fig", 3, 1, ".png", "Figure 1")
    second = ImageExporter._name("fig", 3, 2, ".png", "Figure 1")

    assert first != second


def test_an_unusable_caption_leaves_the_generated_name_alone() -> None:
    assert ImageExporter._name("fig", 3, 1, ".png", "...") == "p003-fig01.png"
    assert ImageExporter._name("fig", 3, 1, ".png", None) == "p003-fig01.png"


def test_a_long_caption_is_truncated() -> None:
    assert len(slugify("word " * 50)) <= 40


def test_a_caption_is_found_on_a_figure() -> None:
    lines = [
        OcrLine(text="Wire rope", confidence=0.9, box=(0, 0, 10, 10)),
        OcrLine(text="Figure 1-11. Wire-rope cutter", confidence=0.9, box=(0, 20, 10, 30)),
    ]

    assert caption_of(lines) == "1-11. Wire-rope cutter"


def test_text_without_a_caption_yields_none() -> None:
    lines = [OcrLine(text="Blade and seizings", confidence=0.9, box=(0, 0, 10, 10))]

    assert caption_of(lines) is None
