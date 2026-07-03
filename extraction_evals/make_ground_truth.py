"""Derive ground-truth sidecars (<stem>.gt.md + <stem>.gt.html) from a source file,
so the eval can score ACCURACY vs the document's real content — not just agreement
between extractors.

Provenance matters (and is honest about it):
  * xlsx  -> reference = the actual cell values, read canonically with pandas.
             For structured data the cells ARE the ground truth; a faithful
             extractor must reproduce them. This is real truth, not a tool's guess.
  * html  -> reference = the source markup's own text + <table> elements (lxml).
             The HTML source is authoritative for its own content.
  * docx  -> hand-authored separately (see add_docx_gt) from the known source text,
             independent of any parser = gold.

    python extraction_evals/make_ground_truth.py            # process xlsx+html in ./files
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import FILES_DIR  # noqa: E402

_ESC = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _rows_to_html(rows: list[list[str]]) -> str:
    trs = ["<tr>" + "".join(f"<td>{_ESC(c)}</td>" for c in r) + "</tr>" for r in rows]
    return "<table>" + "".join(trs) + "</table>"


def _rows_to_md(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    head, *body = rows
    out = ["| " + " | ".join(_ESC(c) for c in head) + " |",
           "| " + " | ".join("---" for _ in head) + " |"]
    out += ["| " + " | ".join(_ESC(c) for c in r) + " |" for r in body]
    return "\n".join(out)


def gt_from_xlsx(path: Path) -> tuple[str, str]:
    import pandas as pd

    sheets = pd.read_excel(path, sheet_name=None, dtype=str)
    md_parts, html_parts = [], []
    for name, df in sheets.items():
        df = df.fillna("")
        rows = [list(df.columns)] + [list(r) for r in df.itertuples(index=False)]
        md_parts.append(f"# {name}\n\n{_rows_to_md(rows)}")
        html_parts.append(_rows_to_html(rows))
    return "\n\n".join(md_parts), "\n".join(html_parts)


def gt_from_html(path: Path) -> tuple[str, str]:
    from lxml import html as lxml_html

    root = lxml_html.parse(str(path)).getroot()
    text = root.text_content()
    tables = root.xpath("//table")
    html_tables = "\n".join(lxml_html.tostring(t, encoding="unicode") for t in tables)
    return text, html_tables


def add_docx_gt(stem: Path) -> None:
    """Hand-authored GT for the generated sample_report.docx — from the KNOWN source
    content (make_samples.ROWS), independent of any parser => gold reference."""
    rows = [
        ["Segment", "Q1 Revenue", "Q2 Revenue", "YoY %"],
        ["Cloud", "1,240,000", "1,510,000", "21.8"],
        ["Devices", "830,500", "795,200", "-4.2"],
        ["Services", "402,750", "466,900", "15.9"],
    ]
    md = "\n".join([
        "# Acme Corp — Q2 2026 Segment Review",
        "",
        "This report summarises revenue by business segment for the second quarter "
        "of fiscal year 2026. All figures are in USD and unaudited.",
        "",
        "## Revenue by Segment",
        "",
        _rows_to_md(rows),
        "",
        "Cloud remained the primary growth driver at 21.8% year over year, while "
        "Devices contracted modestly on softer consumer demand.",
    ])
    (Path(str(stem) + ".gt.md")).write_text(md, encoding="utf-8")
    (Path(str(stem) + ".gt.html")).write_text(_rows_to_html(rows), encoding="utf-8")


def _write(stem: Path, md: str, html: str) -> None:
    Path(str(stem) + ".gt.md").write_text(md, encoding="utf-8")
    Path(str(stem) + ".gt.html").write_text(html, encoding="utf-8")


def main() -> None:
    written = []
    for p in sorted(FILES_DIR.iterdir()):
        if not p.is_file() or ".gt." in p.name or ".meta." in p.name:
            continue
        ext = p.suffix.lower()
        stem = p.with_suffix("")
        if ext in (".xlsx", ".xls"):
            md, html = gt_from_xlsx(p)
            _write(stem, md, html)
            written.append(p.name)
        elif ext in (".html", ".htm"):
            md, html = gt_from_html(p)
            _write(stem, md, html)
            written.append(p.name)
        elif ext == ".docx" and p.name == "sample_report.docx":
            add_docx_gt(stem)
            written.append(p.name + " (gold)")
    print(f"Wrote ground truth for: {written or '(nothing eligible)'}")
    for p in sorted(FILES_DIR.glob("*.gt.*")):
        print(f"  - {p.name}")


if __name__ == "__main__":
    main()
