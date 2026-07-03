"""Dataset layer: discover files, assign a difficulty bucket, load optional
ground truth, and derive a best-effort native "source text".

Ground-truth sidecars (all optional) live next to each file:
    <stem>.gt.md | <stem>.gt.txt   -> reference text (fidelity + semantic)
    <stem>.gt.html                 -> reference HTML tables (TEDS)
    <stem>.gt.json                 -> {"text","tables","n_tables","n_images",
                                       "n_segments","bucket"}
    <stem>.meta.json               -> {"bucket": "..."} override only

No ground truth? Reference metrics report N/A unless --pseudo-ref builds a
cross-extractor consensus reference at run time (see runner.py).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from config import EXT_MAP

_SIDECAR_MARKERS = (".gt.", ".meta.")


@dataclass
class FileItem:
    path: Path
    modality: str
    bucket: str
    reference_text: str | None = None
    reference_tables: list[str] | None = None
    reference_counts: dict = field(default_factory=dict)
    source_text: str | None = None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def has_reference(self) -> bool:
        return bool(self.reference_text or self.reference_tables)


# ---------------------------------------------------------------------------
def discover(files_dir: Path) -> list[FileItem]:
    items: list[FileItem] = []
    for p in sorted(files_dir.iterdir()):
        if not p.is_file() or p.name.startswith("."):
            continue
        if any(m in p.name for m in _SIDECAR_MARKERS):
            continue  # skip ground-truth / meta sidecars
        items.append(_build_item(p))
    return items


def _build_item(path: Path) -> FileItem:
    ext = path.suffix.lower()
    if ext not in EXT_MAP:
        ext = _sniff_ext(path) or ext  # extensionless / mislabelled files
    modality, bucket = EXT_MAP.get(ext, ("unknown", "unknown"))
    ref_text, ref_tables, ref_counts = _load_ground_truth(path)
    bucket = _load_bucket_override(path) or _refine_bucket(path, ext, bucket, ref_counts)
    source = derive_source_text(path, ext)
    return FileItem(
        path=path, modality=modality, bucket=bucket,
        reference_text=ref_text, reference_tables=ref_tables,
        reference_counts=ref_counts, source_text=source,
    )


# ---------------------------------------------------------------------------
# ground truth
# ---------------------------------------------------------------------------
def _load_ground_truth(path: Path):
    stem = path.with_suffix("")
    ref_text = None
    ref_tables = None
    counts: dict = {}

    for ext in (".gt.md", ".gt.txt"):
        sc = Path(str(stem) + ext)
        if sc.exists():
            ref_text = sc.read_text(encoding="utf-8", errors="replace")
            break

    gt_html = Path(str(stem) + ".gt.html")
    if gt_html.exists():
        ref_tables = _split_html_tables(gt_html.read_text(encoding="utf-8", errors="replace"))

    gt_json = Path(str(stem) + ".gt.json")
    if gt_json.exists():
        data = json.loads(gt_json.read_text(encoding="utf-8"))
        ref_text = data.get("text", ref_text)
        ref_tables = data.get("tables", ref_tables)
        for k in ("n_tables", "n_images", "n_segments"):
            if k in data:
                counts[k] = data[k]
        if ref_tables is not None:
            counts.setdefault("n_tables", len(ref_tables))

    return ref_text, ref_tables, counts


def _split_html_tables(markup: str) -> list[str]:
    try:
        from lxml import html as lxml_html
    except Exception:  # noqa: BLE001
        return [markup]
    try:
        root = lxml_html.fromstring(markup)
    except Exception:  # noqa: BLE001
        return [markup]
    tables = root.xpath("//table")
    if not tables:
        return []
    return [lxml_html.tostring(t, encoding="unicode") for t in tables]


def _load_bucket_override(path: Path) -> str | None:
    meta = Path(str(path.with_suffix("")) + ".meta.json")
    if meta.exists():
        try:
            return json.loads(meta.read_text()).get("bucket")
        except Exception:  # noqa: BLE001
            return None
    return None


_MAGIC = {b"%PDF": ".pdf", b"PK\x03\x04": None}  # PK = zip (docx/xlsx/pptx) -> keep real suffix


def _sniff_ext(path: Path) -> str | None:
    try:
        head = path.read_bytes()[:8]
    except Exception:  # noqa: BLE001
        return None
    for magic, ext in _MAGIC.items():
        if head.startswith(magic):
            return ext
    return None


def _refine_bucket(path: Path, ext: str, bucket: str, counts: dict) -> str:
    """Refine PDF bucket by probing the text layer: near-empty -> scanned."""
    if ext != ".pdf":
        return bucket
    text = _pdf_text(path)
    n_pages = _pdf_pages(path) or 1
    if text is not None and len(text.strip()) < 40 * n_pages:
        return "scanned_pdf"
    if counts.get("n_tables", 0) >= 3:
        return "table_heavy_pdf"
    return "clean_digital_pdf"


# ---------------------------------------------------------------------------
# native source text (for content_ratio + reference-free semantic source)
# ---------------------------------------------------------------------------
def derive_source_text(path: Path, ext: str | None = None) -> str | None:
    ext = ext or path.suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf_text(path)
        if ext in (".txt", ".md"):
            return path.read_text(encoding="utf-8", errors="replace")
        if ext in (".html", ".htm"):
            return _html_text(path.read_text(encoding="utf-8", errors="replace"))
        if ext in (".csv", ".tsv", ".xlsx", ".xls", ".json"):
            return _structured_text(path)
        if ext == ".docx":
            return _docx_text(path)
    except Exception:  # noqa: BLE001
        return None
    return None


def _pdf_text(path: Path) -> str | None:
    try:
        import pypdfium2 as pdfium
    except Exception:  # noqa: BLE001
        return None
    try:
        pdf = pdfium.PdfDocument(str(path))
        parts = []
        for i in range(len(pdf)):
            page = pdf[i]
            tp = page.get_textpage()
            parts.append(tp.get_text_range())
        return "\n".join(parts)
    except Exception:  # noqa: BLE001
        return None


def _pdf_pages(path: Path) -> int | None:
    try:
        import pypdfium2 as pdfium

        return len(pdfium.PdfDocument(str(path)))
    except Exception:  # noqa: BLE001
        return None


def _html_text(markup: str) -> str:
    try:
        from lxml import html as lxml_html

        return lxml_html.fromstring(markup).text_content()
    except Exception:  # noqa: BLE001
        return markup


def _structured_text(path: Path) -> str:
    from metrics.structured_data import _cells, _load_frames

    frames = _load_frames(path)
    lines = []
    for df in frames:
        lines.append("\t".join(str(c) for c in df.columns))
        for row in df.itertuples(index=False):
            lines.append("\t".join("" if v is None else str(v) for v in row))
    return "\n".join(lines) if lines else "\t".join(_cells(frames))


def _docx_text(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for tbl in doc.tables:
        for row in tbl.rows:
            parts.append("\t".join(c.text for c in row.cells))
    return "\n".join(parts)
