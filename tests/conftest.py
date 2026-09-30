"""Shared fixtures.

The test corpus is *generated* rather than committed, so the repository carries no binary
blobs and the fixtures are auditable as code.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from markitdown_gui.engine import bootstrap
from markitdown_gui.engine.converter import OcrOptions

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

#: Deliberately distinctive strings. The A3 logging test asserts that none of these ever reach a
#: log record, so they must not resemble ordinary prose.
SECRET_STEM = "Zephyrine-Q4-Boardpack-CONFIDENTIAL"
SECRET_CONTENT = "Xylophone-Quarantine-Marker-8817"


@pytest.fixture(scope="session", autouse=True)
def _bootstrap_engine() -> None:
    """Bootstrap once per session, exactly as the application does."""
    bootstrap(diagnostics=False)


def _write_mixed_pages(root: Path) -> None:
    """Write a PDF of typeset pages with one scanned page among them.

    The silent-loss case, and the one the content-loss count exists for. A document that is
    wholly scan raises when recognition is off, so it is not this case: here the document
    converts, looks complete, and is quietly missing a page.

    Args:
        root: Corpus directory to write into.
    """
    import cv2  # noqa: PLC0415  (deferred: heavy fixture dependency)
    from fpdf import FPDF  # noqa: PLC0415  (deferred: heavy fixture dependency)

    page = np.full((1100, 850, 3), 255, dtype=np.uint8)
    y = 140
    for line in ("APPENDIX B", "Reproduced from the original.", "Tolerance 0.25 mm maximum"):
        cv2.putText(page, line, (60, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)
        y += 90
    inserted = root / "_inserted.png"
    cv2.imwrite(str(inserted), page)

    pdf = FPDF(unit="pt", format=(612, 792))
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    for _ in range(6):
        pdf.multi_cell(
            0,
            14,
            "The assembly shall be inspected before despatch and the result recorded in the "
            "register held by the supervising engineer.",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.add_page()
    pdf.image(str(inserted), x=0, y=0, w=612, h=792)
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    for _ in range(6):
        pdf.multi_cell(
            0,
            14,
            "Records are retained for six years from the date of despatch.",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.output(str(root / "mixed_pages.pdf"))
    inserted.unlink()


@pytest.fixture(scope="session")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A small corpus covering every interesting conversion path."""
    import cv2  # noqa: PLC0415  (deferred: heavy fixture dependency)
    from fpdf import FPDF  # noqa: PLC0415  (deferred: heavy fixture dependency)

    root = tmp_path_factory.mktemp("corpus")

    # --- text-layer PDF, 2 pages ---
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", "B", 16)
    pdf.cell(0, 12, "Quarterly Operations Report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("helvetica", size=11)
    # new_x/new_y return the cursor to the left margin; without them a zero-width multi_cell
    # leaves x at the right margin and the next call has no room to render.
    for _ in range(6):
        pdf.multi_cell(
            0,
            7,
            "Revenue increased twelve percent across the northern region during the third "
            "quarter, with headcount flat at one hundred and forty eight employees.",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    for _ in range(6):
        pdf.multi_cell(
            0,
            7,
            "Appendix figures are drawn from the consolidated ledger.",
            new_x="LMARGIN",
            new_y="NEXT",
        )
    pdf.output(str(root / "text_layer.pdf"))

    # --- PDF with a ruled table, and prose either side of it ---
    # Ruled tables are the case the text-layer table extraction is for. Prose above and below
    # guards the reading order, which band-by-band assembly could disturb.
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    pdf.multi_cell(
        0,
        7,
        "PROLOGUE. The figures below summarise regional performance for the period.",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(4)
    with pdf.table() as built:
        for row in (
            ("Region", "Q1", "Q2", "Q3"),
            ("North", "1200", "1450", "1610"),
            ("South", "980", "1020", "1105"),
            ("East", "1340", "1290", "1388"),
        ):
            built_row = built.row()
            for cell in row:
                built_row.cell(cell)
    pdf.ln(4)
    pdf.multi_cell(
        0,
        7,
        "EPILOGUE. Figures are drawn from the consolidated ledger and are unaudited.",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.output(str(root / "ruled_table.pdf"))

    # --- PDF with a ruled but nearly empty grid: a blank form, not a table ---
    # The detector does offer this as a table, so the fixture exercises the rejection rather
    # than passing because nothing was detected.
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=11)
    pdf.multi_cell(0, 7, "INSPECTION RECORD. Complete in ink.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)
    with pdf.table() as built:
        for row in (
            ("Item", "Result", "Initials", "Date"),
            ("1", "", "", ""),
            ("2", "", "", ""),
            ("3", "", "", ""),
            ("4", "", "", ""),
        ):
            built_row = built.row()
            for cell in row:
                built_row.cell(cell)
    pdf.output(str(root / "blank_form.pdf"))

    # --- scanned PDF: an image of text, no text layer ---
    page = np.full((1100, 850, 3), 255, dtype=np.uint8)
    y = 140
    for line in (
        "SCANNED DOCUMENT",
        "No text layer exists here.",
        "Invoice number INV-2026-0847",
        "Amount due 4250.00 GBP",
    ):
        cv2.putText(page, line, (60, y), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (10, 10, 10), 2)
        y += 90
    scan = root / "_scan.png"
    cv2.imwrite(str(scan), page)
    pdf = FPDF(unit="pt", format=(612, 792))
    pdf.add_page()
    pdf.image(str(scan), x=0, y=0, w=612, h=792)
    pdf.output(str(root / "scanned.pdf"))
    scan.unlink()

    _write_mixed_pages(root)

    # --- image of a table ---
    table = np.full((420, 900, 3), 255, dtype=np.uint8)
    cols = [40, 300, 500, 700]
    rows = [80, 160, 240, 320]
    cells = [
        ["Region", "Q1", "Q2", "Q3"],
        ["North", "1200", "1450", "1610"],
        ["South", "980", "1020", "1105"],
        ["East", "1340", "1290", "1388"],
    ]
    for r, row in enumerate(cells):
        for c, cell in enumerate(row):
            cv2.putText(
                table, cell, (cols[c], rows[r]), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2
            )
    for r in rows:
        cv2.line(table, (20, r + 18), (880, r + 18), (0, 0, 0), 2)
    for x in (20, 280, 480, 680, 880):
        cv2.line(table, (x, 40), (x, 340), (0, 0, 0), 2)
    cv2.imwrite(str(root / "table_image.png"), table)

    # --- scanned page whose content is a table, with no text layer ---
    # Force mode recognises whole pages. Without region handling it returns a table's contents
    # as loose text, so this fixture exists to hold that behaviour to account.
    page = np.full((1100, 850, 3), 255, dtype=np.uint8)
    page[300:720, 20:830] = cv2.resize(table, (810, 420))
    cv2.putText(page, "QUARTERLY SUMMARY", (60, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (0, 0, 0), 2)
    scan_table = root / "_scan_table.png"
    cv2.imwrite(str(scan_table), page)
    pdf = FPDF(unit="pt", format=(612, 792))
    pdf.add_page()
    pdf.image(str(scan_table), x=0, y=0, w=612, h=792)
    pdf.output(str(root / "scanned_table.pdf"))
    scan_table.unlink()

    # --- PPTX with chart and embedded picture ---
    from pptx import Presentation  # noqa: PLC0415  (deferred: heavy fixture dependency)
    from pptx.chart.data import (  # noqa: PLC0415  (deferred: heavy fixture dependency)
        CategoryChartData,
    )
    from pptx.enum.chart import XL_CHART_TYPE  # noqa: PLC0415  (deferred: heavy fixture dependency)
    from pptx.util import Inches  # noqa: PLC0415  (deferred: heavy fixture dependency)

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Board Update"
    slide.placeholders[1].text = "Trading ahead of plan\nTwo new sites opened"
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Revenue by Quarter"
    data = CategoryChartData()
    data.categories = ["Q1", "Q2", "Q3", "Q4"]
    data.add_series("Revenue", (1200, 1450, 1610, 1720))
    slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(8), Inches(4.5), data
    )
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Table"
    slide.shapes.add_picture(str(root / "table_image.png"), Inches(1), Inches(2), width=Inches(7))
    prs.save(str(root / "deck.pptx"))

    # --- XLSX ---
    from openpyxl import Workbook  # noqa: PLC0415  (deferred: heavy fixture dependency)

    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    for row in cells:
        ws.append(row)
    wb.create_sheet("Notes").append(["All figures in GBP thousands"])
    wb.save(str(root / "figures.xlsx"))

    # --- plain formats ---
    (root / "contacts.csv").write_text(
        "name,role\nJ Doe,Operations\nA N Other,Finance\n", encoding="utf-8"
    )
    (root / "config.json").write_text(json.dumps({"retention_days": 30}), encoding="utf-8")
    (root / "notice.html").write_text(
        "<html><body><h1>Notice</h1><p>Access is <b>restricted</b>.</p></body></html>",
        encoding="utf-8",
    )
    (root / "readme.txt").write_text("Plain text file.\n", encoding="utf-8")

    # --- edge cases ---
    (root / "empty.txt").write_bytes(b"")
    (root / "corrupt.pdf").write_bytes(b"%PDF-1.4\nnot actually a pdf\n")
    (root / "recording.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt ")

    # --- a file whose NAME and CONTENT are distinctive, for the A3 logging test ---
    (root / f"{SECRET_STEM}.txt").write_text(
        f"{SECRET_CONTENT}\nSensitive body text.\n", encoding="utf-8"
    )

    return root


@pytest.fixture
def default_options() -> OcrOptions:
    """Recognition enabled in automatic mode, with tables and marking."""
    return OcrOptions(enabled=True, mode="auto", mark=True, tables=True)


@pytest.fixture
def no_ocr_options() -> OcrOptions:
    """Recognition disabled."""
    return OcrOptions(enabled=False)
