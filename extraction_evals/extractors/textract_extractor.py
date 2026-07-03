"""AWS Textract adapter — paid API, stays inside your AWS account (in-tenant).

Uses the *synchronous* AnalyzeDocument path (bytes in, no S3) for single-page
PDFs and images, which keeps the harness self-contained. Multi-page PDFs need the
async S3 path; if TEXTRACT_S3_BUCKET is set we could wire that in, otherwise we
return a `partial`/`failed` result with a clear reason rather than crashing.

Requires AWS credentials on the standard boto3 chain (env / shared config / role).
Text is reconstructed from LINE blocks; tables from TABLE/CELL blocks into HTML
so the TEDS metric can score them.
"""
from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from extractors.base import (
    STATUS_OK,
    STATUS_PARTIAL,
    Extractor,
    ExtractionResult,
    Segment,
)
from harness.registry import register

_SYNC_EXTS = {".png", ".jpg", ".jpeg", ".tiff", ".pdf"}  # pdf: single-page only in sync mode


@register
class TextractExtractor(Extractor):
    name = "textract"
    version = "boto3"
    modalities = {"document", "image"}

    region = os.getenv("AWS_REGION", "us-east-1")

    def available(self) -> tuple[bool, str]:
        try:
            import boto3  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"boto3 not importable: {e}"
        try:
            import boto3
            creds = boto3.Session().get_credentials()
        except Exception as e:  # noqa: BLE001
            return False, f"boto3 session error: {e}"
        if creds is None:
            return False, "no AWS credentials on the boto3 chain"
        return True, "ok"

    def _extract(self, file: Path) -> ExtractionResult:
        import boto3

        ext = file.suffix.lower()
        if ext not in _SYNC_EXTS:
            return self.failed(f"textract sync path does not accept {ext}")

        client = boto3.client("textract", region_name=self.region)
        try:
            resp = client.analyze_document(
                Document={"Bytes": file.read_bytes()},
                FeatureTypes=["TABLES"],
            )
        except client.exceptions.UnsupportedDocumentException:
            # almost always a multi-page PDF hitting the sync API
            return self.failed(
                "multi-page PDF needs the async S3 path (set TEXTRACT_S3_BUCKET)",
                needs_async=True,
            )

        blocks = resp.get("Blocks", [])
        by_id = {b["Id"]: b for b in blocks}

        lines = [b["Text"] for b in blocks if b["BlockType"] == "LINE" and b.get("Text")]
        text = "\n".join(lines)

        tables_html, table_segs = _tables_to_html(blocks, by_id)
        pages = {b.get("Page", 1) for b in blocks}

        segments: list[Segment] = [
            Segment(t, f"page:{b.get('Page', 1)}", {"type": "line"})
            for b in blocks
            if b["BlockType"] == "LINE" and (t := b.get("Text"))
        ]
        segments.extend(table_segs)

        meta = {
            "modality": "document",
            "n_pages": len(pages) or 1,
            "n_tables": len(tables_html),
            "n_images": 0,
            "tables": tables_html,
            "n_segments": len(segments),
        }
        status = STATUS_OK if lines or tables_html else STATUS_PARTIAL
        return ExtractionResult(text=text, segments=segments, metadata=meta, status=status)


# ---------------------------------------------------------------------------
# Textract block graph -> HTML tables
# ---------------------------------------------------------------------------
def _child_ids(block, rel_type="CHILD") -> list[str]:
    for rel in block.get("Relationships", []) or []:
        if rel["Type"] == rel_type:
            return rel["Ids"]
    return []


def _cell_text(cell, by_id) -> str:
    words = []
    for cid in _child_ids(cell):
        c = by_id.get(cid, {})
        if c.get("BlockType") in ("WORD", "SELECTION_ELEMENT"):
            if c.get("BlockType") == "WORD":
                words.append(c.get("Text", ""))
            elif c.get("SelectionStatus") == "SELECTED":
                words.append("X")
    return " ".join(words).strip()


def _tables_to_html(blocks, by_id):
    tables = [b for b in blocks if b["BlockType"] == "TABLE"]
    html_list: list[str] = []
    segs: list[Segment] = []
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    for tbl in tables:
        grid: dict[int, dict[int, str]] = defaultdict(dict)
        max_col = 0
        for cid in _child_ids(tbl):
            cell = by_id.get(cid, {})
            if cell.get("BlockType") != "CELL":
                continue
            r, c = cell.get("RowIndex", 1), cell.get("ColumnIndex", 1)
            grid[r][c] = _cell_text(cell, by_id)
            max_col = max(max_col, c + int(cell.get("ColumnSpan", 1)) - 1)

        rows_html = []
        for r in sorted(grid):
            cells = "".join(f"<td>{esc(grid[r].get(c, ''))}</td>" for c in range(1, max_col + 1))
            rows_html.append(f"<tr>{cells}</tr>")
        html = "<table>" + "".join(rows_html) + "</table>"
        html_list.append(html)
        segs.append(Segment("", f"page:{tbl.get('Page', 1)}", {"type": "table", "html": html}))

    return html_list, segs
