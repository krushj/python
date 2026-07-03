"""Docling adapter — OSS, self-hosted (MIT). Cost 0, data stays in-tenant.

Handles PDF / DOCX / PPTX / XLSX / CSV / HTML / MD / images. We normalise its rich
DoclingDocument down to the flat contract: markdown text, per-item segments with
page locators, and HTML for every table (so the TEDS metric can score them).
"""
from __future__ import annotations

import os
from pathlib import Path

from extractors.base import Extractor, ExtractionResult, Segment
from harness.registry import register


@register
class DoclingExtractor(Extractor):
    name = "docling"
    version = "2.107"
    modalities = {"document", "image"}

    _converter = None  # lazily built; model load is expensive, reuse across files

    def available(self) -> tuple[bool, str]:
        try:
            import docling  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"docling not importable: {e}"
        return True, "ok"

    def warmup(self) -> None:
        self._get_converter()  # build converter + load layout/table models once

    @classmethod
    def _get_converter(cls):
        if cls._converter is not None:
            return cls._converter
        from docling.document_converter import DocumentConverter

        # Configure the PDF pipeline: keep table-structure recovery, but leave OCR
        # OFF by default. Digital PDFs have a text layer (no OCR needed), and the
        # default OCR engine (PP-OCRv6) fails to load on this torch/py3.14 build.
        # Enable for scanned docs with DOCLING_OCR=1 (+ optional DOCLING_OCR_ENGINE).
        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import PdfFormatOption

            po = PdfPipelineOptions()
            po.do_ocr = os.getenv("DOCLING_OCR", "0") == "1"
            po.do_table_structure = True
            cls._converter = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=po)}
            )
        except Exception:  # noqa: BLE001 — fall back to library defaults
            cls._converter = DocumentConverter()
        return cls._converter

    def _extract(self, file: Path) -> ExtractionResult:
        conv = self._get_converter()
        result = conv.convert(str(file))
        doc = result.document

        text = doc.export_to_markdown()
        segments: list[Segment] = []
        tables_html: list[str] = []
        n_images = 0

        for item, _level in doc.iterate_items():
            page = _page_of(item)
            locator = f"page:{page}" if page is not None else "page:?"
            label = str(getattr(item, "label", type(item).__name__))

            # Tables expose export_to_html; capture HTML for TEDS + a markdown proxy for text.
            if hasattr(item, "export_to_html") and _is_table(item, label):
                try:
                    html = item.export_to_html(doc=doc)
                except TypeError:
                    html = item.export_to_html()
                tables_html.append(html)
                seg_text = _table_markdown(item, doc)
                segments.append(Segment(seg_text, locator, {"type": "table", "html": html}))
                continue

            if "picture" in label.lower() or "figure" in label.lower():
                n_images += 1
                cap = getattr(item, "caption_text", None)
                cap = cap(doc) if callable(cap) else (cap or "")
                segments.append(Segment(cap or "", locator, {"type": "picture"}))
                continue

            seg_text = getattr(item, "text", "") or ""
            if seg_text.strip():
                segments.append(Segment(seg_text, locator, {"type": label}))

        n_pages = len(getattr(doc, "pages", {}) or {}) or _max_page(doc) or 1

        meta = {
            "modality": "document",
            "n_pages": n_pages,
            "n_tables": len(tables_html),
            "n_images": n_images,
            "tables": tables_html,
            "n_segments": len(segments),
        }
        return ExtractionResult(text=text, segments=segments, metadata=meta)


# ---------------------------------------------------------------------------
# small, version-tolerant helpers (Docling's item API shifts between releases)
# ---------------------------------------------------------------------------
def _is_table(item, label: str) -> bool:
    return "table" in label.lower() or type(item).__name__.lower().startswith("table")


def _page_of(item) -> int | None:
    prov = getattr(item, "prov", None)
    if prov:
        try:
            return int(getattr(prov[0], "page_no", None))
        except (TypeError, ValueError):
            return None
    return None


def _max_page(doc) -> int | None:
    pages = set()
    try:
        for item, _ in doc.iterate_items():
            p = _page_of(item)
            if p is not None:
                pages.add(p)
    except Exception:  # noqa: BLE001
        return None
    return max(pages) if pages else None


def _table_markdown(item, doc) -> str:
    for attempt in (
        lambda: item.export_to_markdown(doc=doc),
        lambda: item.export_to_markdown(),
        lambda: item.export_to_dataframe().to_markdown(index=False),
    ):
        try:
            return attempt()
        except Exception:  # noqa: BLE001
            continue
    return ""
