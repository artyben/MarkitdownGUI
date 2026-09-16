"""Phase 4 — hostile and edge-case inputs (specification §11, §12).

All input is treated as potentially hostile: a user may convert a document received from outside
the organisation. These tests cover the cases that break document converters in practice —
malformed containers, resource-exhaustion attempts, encryption, and awkward filenames.

The standard for every case is the same: **fail safely and informatively, never hang, never
crash, never corrupt the batch.**
"""

from __future__ import annotations

import threading
import time
import zipfile
from contextlib import suppress
from pathlib import Path

import pytest

from markitdown_gui.engine.converter import Converter, OcrOptions, write_output
from markitdown_gui.engine.errors import CancelledError, ConversionError, PasswordProtectedError
from markitdown_gui.engine.ocr.raster import is_encrypted

pytestmark = pytest.mark.stress


# --- fixtures ----------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def stress_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory shared by every test in this module."""
    return tmp_path_factory.mktemp("stress")


@pytest.fixture(scope="module")
def large_pdf(stress_dir: Path) -> Path:
    """A long document. Exercises paging, memory behaviour and progress reporting."""
    from fpdf import FPDF  # noqa: PLC0415  (deferred: heavy fixture dependency)

    path = stress_dir / "large_120_pages.pdf"
    pdf = FPDF()
    for page in range(120):
        pdf.add_page()
        pdf.set_font("helvetica", size=11)
        pdf.cell(0, 10, f"Section {page + 1}", new_x="LMARGIN", new_y="NEXT")
        for _ in range(8):
            pdf.multi_cell(
                0,
                6,
                "Operational figures for the period are reconciled against the ledger and "
                "reviewed by the regional finance team before publication.",
                new_x="LMARGIN",
                new_y="NEXT",
            )
    pdf.output(str(path))
    return path


@pytest.fixture(scope="module")
def encrypted_pdf(stress_dir: Path) -> Path:
    """A password-protected document."""
    from fpdf import FPDF  # noqa: PLC0415  (deferred: heavy fixture dependency)

    path = stress_dir / "password_protected.pdf"
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.cell(0, 10, "Confidential contents")
    pdf.set_encryption(owner_password="owner-secret", user_password="user-secret")
    pdf.output(str(path))
    return path


@pytest.fixture(scope="module")
def wide_workbook(stress_dir: Path) -> Path:
    """Fifty sheets — a shape that breaks naive spreadsheet handling."""
    from openpyxl import Workbook  # noqa: PLC0415  (deferred: heavy fixture dependency)

    path = stress_dir / "fifty_sheets.xlsx"
    wb = Workbook()
    wb.remove(wb.active)
    for index in range(50):
        ws = wb.create_sheet(f"Sheet{index + 1}")
        ws.append(["Item", "Value"])
        for row in range(20):
            ws.append([f"Item {row}", row * index])
    wb.save(str(path))
    return path


# --- large documents ------------------------------------------------------------------------


def test_large_pdf_converts_completely(large_pdf: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(large_pdf)
    assert result.pages_total == 120
    assert "Section 1" in result.markdown
    assert "Section 120" in result.markdown, "The final page must not be dropped"


def test_large_pdf_reports_monotonic_progress(large_pdf: Path) -> None:
    """Progress must advance steadily; a bar that jumps or resets is worse than none."""
    seen: list[int] = []
    Converter(ocr=OcrOptions(enabled=True)).convert_file(
        large_pdf,
        progress=lambda _stage, current, total: seen.append(current) if total else None,
    )
    assert seen == sorted(seen), "Progress went backwards"
    assert seen[-1] == 120


def test_large_pdf_can_be_cancelled_promptly(large_pdf: Path) -> None:
    """Cancellation must take effect within a page or two, not run to completion."""
    cancel = threading.Event()

    def on_progress(_stage: str, current: int, _total: int) -> None:
        if current >= 3:
            cancel.set()

    started = time.time()
    with pytest.raises(CancelledError):
        Converter(ocr=OcrOptions(enabled=True)).convert_file(
            large_pdf, progress=on_progress, cancel=cancel
        )
    assert time.time() - started < 60, "Cancellation did not take effect promptly"


def test_wide_workbook_includes_every_sheet(wide_workbook: Path) -> None:
    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(wide_workbook)
    assert "Sheet1" in result.markdown
    assert "Sheet50" in result.markdown, "Later sheets must not be dropped"


# --- encryption -------------------------------------------------------------------------------


def test_password_protected_pdf_is_identified_as_such(encrypted_pdf: Path) -> None:
    """Not merely "an error" — the *right* error.

    pdfplumber surfaces encryption as an empty-message exception, so without explicit detection
    this reports "the file is damaged", which sends the user hunting for the wrong problem.
    """
    with pytest.raises(PasswordProtectedError) as info:
        Converter(ocr=OcrOptions(enabled=False)).convert_file(encrypted_pdf)
    assert "password" in info.value.user_message().lower()


def test_password_protected_pdf_with_ocr_also_identified(encrypted_pdf: Path) -> None:
    with pytest.raises(PasswordProtectedError):
        Converter(ocr=OcrOptions(enabled=True)).convert_file(encrypted_pdf)


def test_unencrypted_pdf_is_not_misreported_as_encrypted(large_pdf: Path) -> None:
    """The encryption sniffer must not produce false positives on ordinary files."""
    assert not is_encrypted(large_pdf)


# --- malformed containers -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,payload",
    [
        ("truncated.docx", b"PK\x03\x04" + b"\x00" * 40),
        ("truncated.pptx", b"PK\x03\x04" + b"\x00" * 40),
        ("truncated.xlsx", b"PK\x03\x04" + b"\x00" * 40),
        ("not_really.pdf", b"%PDF-1.7\ngarbage\n"),
        ("empty.zip", b"PK\x05\x06" + b"\x00" * 18),
        ("random.docx", bytes(range(256)) * 4),
        ("html_named_pdf.pdf", b"<html><body>Not a PDF</body></html>"),
    ],
)
def test_malformed_files_fail_safely(stress_dir: Path, name: str, payload: bytes) -> None:
    path = stress_dir / name
    path.write_bytes(payload)
    try:
        Converter(ocr=OcrOptions(enabled=False)).convert_file(path)
    except ConversionError:
        pass  # the expected outcome
    except Exception as exc:  # noqa: BLE001  (the test asserts only that nothing escapes untyped)
        pytest.fail(f"{name} raised an untyped {type(exc).__name__}: {exc}")


def test_extension_mismatch_does_not_crash(stress_dir: Path) -> None:
    """A PNG named .pdf. Content-based detection should cope, or fail cleanly."""
    import cv2  # noqa: PLC0415  (deferred: heavy fixture dependency)
    import numpy as np  # noqa: PLC0415  (deferred: heavy fixture dependency)

    path = stress_dir / "actually_an_image.pdf"
    image = np.full((200, 400, 3), 255, dtype=np.uint8)
    cv2.putText(image, "Hello", (20, 100), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (0, 0, 0), 2)
    cv2.imwrite(str(stress_dir / "_tmp.png"), image)
    path.write_bytes((stress_dir / "_tmp.png").read_bytes())

    try:
        Converter(ocr=OcrOptions(enabled=True)).convert_file(path)
    except ConversionError:
        pass
    except Exception as exc:  # noqa: BLE001  (the test asserts only that nothing escapes untyped)
        pytest.fail(f"Raised an untyped {type(exc).__name__}: {exc}")


# --- archives ------------------------------------------------------------------------------------


def test_nested_archives_are_handled(stress_dir: Path) -> None:
    """Archives inside archives: must terminate, not recurse indefinitely."""
    inner = stress_dir / "inner.zip"
    with zipfile.ZipFile(inner, "w") as zf:
        zf.writestr("notes.txt", "innermost content marker")

    middle = stress_dir / "middle.zip"
    with zipfile.ZipFile(middle, "w") as zf:
        zf.write(inner, "inner.zip")
        zf.writestr("readme.txt", "middle layer")

    outer = stress_dir / "nested.zip"
    with zipfile.ZipFile(outer, "w") as zf:
        zf.write(middle, "middle.zip")
        zf.writestr("top.txt", "outer layer")

    try:
        result = Converter(ocr=OcrOptions(enabled=False)).convert_file(outer)
        assert "outer layer" in result.markdown
    except ConversionError:
        pass  # declining to recurse is also an acceptable, safe outcome


def test_highly_compressible_archive_does_not_exhaust_memory(stress_dir: Path) -> None:
    """A modest zip-bomb shape: small on disk, very large expanded (specification §11)."""
    path = stress_dir / "compressible.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for index in range(5):
            zf.writestr(f"big{index}.txt", "A" * (5 * 1024 * 1024))

    assert path.stat().st_size < 200_000, "fixture should be small on disk"
    try:
        Converter(ocr=OcrOptions(enabled=False)).convert_file(path)
    except ConversionError:
        pass
    except MemoryError:
        pytest.fail("Ran out of memory on a compressible archive")


def test_archive_with_traversal_member_name(stress_dir: Path) -> None:
    """A member named ../../evil.txt must never escape the extraction directory."""
    path = stress_dir / "traversal.zip"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("../../escaped.txt", "should not be written outside")
        zf.writestr("safe.txt", "ordinary content")

    parent = stress_dir.parent
    before = {p.name for p in parent.iterdir()}
    with suppress(ConversionError):
        Converter(ocr=OcrOptions(enabled=False)).convert_file(path)
    assert "escaped.txt" not in {p.name for p in parent.iterdir()} - before


# --- awkward filenames ------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "rapport_financiér_2026.txt",
        "季度报告.txt",
        "отчёт.txt",
        "file with  multiple   spaces.txt",
        "file.with.many.dots.txt",
        "UPPERCASE.TXT",
        "emoji_📊_report.txt",
        "a" * 120 + ".txt",
    ],
)
def test_awkward_filenames_convert_and_write(stress_dir: Path, tmp_path: Path, name: str) -> None:
    source = stress_dir / name
    try:
        source.write_text("Content marker present.\n", encoding="utf-8")
    except (OSError, ValueError):
        pytest.skip("filesystem rejected this name")

    result = Converter(ocr=OcrOptions(enabled=False)).convert_file(source)
    assert "Content marker" in result.markdown

    written = write_output(result.markdown, source, tmp_path / "out")
    assert written is not None and written.is_file()
    assert written.suffix == ".md"


# --- batch resilience -------------------------------------------------------------------


def test_one_bad_file_does_not_stop_a_batch(stress_dir: Path, tmp_path: Path) -> None:
    """The property the GUI depends on: a failure is per-file, never per-batch."""
    good_a = stress_dir / "good_a.txt"
    good_a.write_text("first good file", encoding="utf-8")
    bad = stress_dir / "bad_middle.pdf"
    bad.write_bytes(b"%PDF-1.4 not a pdf")
    good_b = stress_dir / "good_b.txt"
    good_b.write_text("second good file", encoding="utf-8")

    converter = Converter(ocr=OcrOptions(enabled=False))
    output = tmp_path / "out"
    succeeded, failed = 0, 0
    for path in (good_a, bad, good_b):
        try:
            result = converter.convert_file(path)
            write_output(result.markdown, path, output)
            succeeded += 1
        except ConversionError:
            failed += 1

    assert succeeded == 2 and failed == 1
    assert (output / "good_a.md").is_file()
    assert (output / "good_b.md").is_file()


def test_converter_is_reusable_after_a_failure(stress_dir: Path) -> None:
    """A failure must not leave the converter in a broken state."""
    converter = Converter(ocr=OcrOptions(enabled=False))
    bad = stress_dir / "bad_reuse.pdf"
    bad.write_bytes(b"%PDF-1.4 broken")
    good = stress_dir / "good_reuse.txt"
    good.write_text("still works", encoding="utf-8")

    with pytest.raises(ConversionError):
        converter.convert_file(bad)
    assert "still works" in converter.convert_file(good).markdown
