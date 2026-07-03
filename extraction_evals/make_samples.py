"""Generate a couple of sample input files (+ ground-truth sidecars) into ./files
so the harness can be run end-to-end before you drop in your own documents.

    python extraction_evals/make_samples.py

Creates:
  files/sample_report.docx        (headings + paragraphs + a table)   [modality=document]
  files/sample_report.gt.md       (reference text for fidelity/semantic)
  files/sample_report.gt.html     (reference table for TEDS)
  files/sample_financials.xlsx    (two sheets of tabular data)         [bucket=structured]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import FILES_DIR  # noqa: E402

ROWS = [
    ("Segment", "Q1 Revenue", "Q2 Revenue", "YoY %"),
    ("Cloud", "1,240,000", "1,510,000", "21.8"),
    ("Devices", "830,500", "795,200", "-4.2"),
    ("Services", "402,750", "466,900", "15.9"),
]


def make_docx(path: Path) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("Acme Corp — Q2 2026 Segment Review", level=1)
    doc.add_paragraph(
        "This report summarises revenue by business segment for the second quarter "
        "of fiscal year 2026. All figures are in USD and unaudited."
    )
    doc.add_heading("Revenue by Segment", level=2)
    table = doc.add_table(rows=len(ROWS), cols=len(ROWS[0]))
    for r, row in enumerate(ROWS):
        for c, val in enumerate(row):
            table.rows[r].cells[c].text = val
    doc.add_paragraph(
        "Cloud remained the primary growth driver at 21.8% year over year, while "
        "Devices contracted modestly on softer consumer demand."
    )
    doc.save(str(path))


def make_gt(md_path: Path, html_path: Path) -> None:
    md = [
        "# Acme Corp — Q2 2026 Segment Review",
        "",
        "This report summarises revenue by business segment for the second quarter "
        "of fiscal year 2026. All figures are in USD and unaudited.",
        "",
        "## Revenue by Segment",
        "",
        "| " + " | ".join(ROWS[0]) + " |",
        "| " + " | ".join("---" for _ in ROWS[0]) + " |",
    ]
    for row in ROWS[1:]:
        md.append("| " + " | ".join(row) + " |")
    md += [
        "",
        "Cloud remained the primary growth driver at 21.8% year over year, while "
        "Devices contracted modestly on softer consumer demand.",
    ]
    md_path.write_text("\n".join(md), encoding="utf-8")

    cells = "".join(
        "<tr>" + "".join(f"<td>{v}</td>" for v in row) + "</tr>" for row in ROWS
    )
    html_path.write_text(f"<table>{cells}</table>", encoding="utf-8")


def make_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Revenue"
    for row in ROWS:
        ws.append(list(row))
    ws2 = wb.create_sheet("Headcount")
    ws2.append(["Segment", "Headcount", "Open Reqs"])
    ws2.append(["Cloud", "2,410", "88"])
    ws2.append(["Devices", "1,190", "12"])
    ws2.append(["Services", "760", "34"])
    wb.save(str(path))


def main() -> None:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    make_docx(FILES_DIR / "sample_report.docx")
    make_gt(FILES_DIR / "sample_report.gt.md", FILES_DIR / "sample_report.gt.html")
    make_xlsx(FILES_DIR / "sample_financials.xlsx")
    print(f"Wrote samples into {FILES_DIR}:")
    for p in sorted(FILES_DIR.iterdir()):
        print(f"  - {p.name}")


if __name__ == "__main__":
    main()
