"""Unstructured adapter — OSS (Apache-2.0), self-hosted. Cost 0, data in-tenant.
(Unstructured also sells a hosted Platform/Serverless API; this adapter uses the
open-source `unstructured` library, so residency stays in-tenant.)

`partition(...)` returns a flat list of typed Elements (Title / NarrativeText /
Table / Image / ListItem / ...). We map that straight onto the contract: element
text -> segments with page locators, Table elements' `text_as_html` -> tables for
TEDS, Image elements -> image count.

Strategy is configurable via UNSTRUCTURED_STRATEGY (default "fast" — pdfminer, no
models or system binaries). Set "hi_res" for layout/table models (needs
`unstructured[pdf]` + poppler/tesseract) or "ocr_only" for scanned docs.
"""
from __future__ import annotations

import os
from pathlib import Path

from extractors.base import STATUS_OK, STATUS_PARTIAL, Extractor, ExtractionResult, Segment
from harness.registry import register


@register
class UnstructuredExtractor(Extractor):
    name = "unstructured"
    version = "0.18"
    modalities = {"document", "image"}

    strategy = os.getenv("UNSTRUCTURED_STRATEGY", "fast")

    def available(self) -> tuple[bool, str]:
        try:
            import unstructured  # noqa: F401
            from unstructured.partition.auto import partition  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"unstructured not importable: {e}"
        return True, "ok"

    def warmup(self) -> None:
        try:
            import unstructured.partition.pdf  # noqa: F401 — force heavy deps to load once
        except Exception:  # noqa: BLE001
            pass

    def _extract(self, file: Path) -> ExtractionResult:
        from unstructured.partition.auto import partition

        # infer_table_structure=True makes hi_res emit per-table HTML (text_as_html),
        # which the TEDS metric needs; it's a no-op for the pdfminer 'fast' path.
        elements = partition(
            filename=str(file),
            strategy=self.strategy,
            infer_table_structure=True,
        )

        segments: list[Segment] = []
        tables_html: list[str] = []
        parts: list[str] = []
        n_images = 0
        pages: set[int] = set()

        for el in elements:
            category = _category(el)
            page = _page(el)
            if page is not None:
                pages.add(page)
            locator = f"page:{page}" if page is not None else "page:?"
            el_text = (getattr(el, "text", "") or "").strip()

            if category == "Table":
                html = _table_html(el)
                if html:
                    tables_html.append(html)
                segments.append(Segment(el_text, locator, {"type": "table", "html": html or ""}))
                if el_text:
                    parts.append(el_text)
                continue

            if category == "Image":
                n_images += 1
                segments.append(Segment(el_text, locator, {"type": "picture"}))
                continue

            if el_text:
                parts.append(el_text)
                segments.append(Segment(el_text, locator, {"type": category}))

        text = "\n\n".join(parts)
        meta = {
            "modality": "document",
            "n_pages": len(pages) or 1,
            "n_tables": len(tables_html),
            "n_images": n_images,
            "tables": tables_html,
            "n_segments": len(segments),
            "strategy": self.strategy,
        }
        status = STATUS_OK if segments else STATUS_PARTIAL
        return ExtractionResult(text=text, segments=segments, metadata=meta, status=status)


@register
class UnstructuredHiResExtractor(UnstructuredExtractor):
    """`hi_res` strategy: runs layout + table-structure models instead of pdfminer,
    so it reconstructs tables that `fast` drops (fairer table comparison vs Docling /
    LlamaParse-agentic). Needs `unstructured[pdf]` + poppler + tesseract for PDFs."""

    name = "unstructured_hires"
    version = "0.18-hires"
    strategy = "hi_res"


# ---------------------------------------------------------------------------
def _category(el) -> str:
    return str(getattr(el, "category", None) or type(el).__name__)


def _page(el) -> int | None:
    md = getattr(el, "metadata", None)
    p = getattr(md, "page_number", None) if md is not None else None
    try:
        return int(p) if p is not None else None
    except (TypeError, ValueError):
        return None


def _table_html(el) -> str | None:
    md = getattr(el, "metadata", None)
    html = getattr(md, "text_as_html", None) if md is not None else None
    return html or None
