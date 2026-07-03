"""Docling + LLM visual extractor — the "visual extraction" path.

Docling crops every figure/chart/image out of the document; each crop is sent to
your configured multimodal LLM (OPENAI_API_KEY, default gpt-4o-mini — vision-capable)
which returns a factual summary. Those summaries become picture Segments AND are
appended to the document text, so the SAME metrics (DeepEval, fidelity) score them —
no new metric code (the modality-agnostic promise, now covering images).

Residency is external-saas: figure images are sent to the LLM API. Text/table
extraction itself stays in-tenant (Docling). Tune with:
  EXTRACT_VISION_MODEL (default = judge model), EXTRACT_VISION_MAX_IMAGES (25),
  EXTRACT_VISION_MAX_PX (1024), DOCLING_IMAGES_SCALE (2.0).
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path

from extractors.base import ExtractionResult, Segment
from extractors.docling_extractor import (
    DoclingExtractor,
    _is_table,
    _page_of,
    _table_markdown,
)
from harness.registry import register

_VISION_MODEL = os.getenv("EXTRACT_VISION_MODEL", os.getenv("EXTRACT_JUDGE_MODEL", "gpt-4o-mini"))
_MAX_IMAGES = int(os.getenv("EXTRACT_VISION_MAX_IMAGES", "25"))
_MAX_PX = int(os.getenv("EXTRACT_VISION_MAX_PX", "1024"))
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tiff", ".bmp", ".gif"}
_PROMPT = (
    "You are extracting content from a figure inside a document. Describe what it is "
    "(chart, table, diagram, photo, logo), then summarize its content: axis labels, "
    "series, key values, and the main trend or takeaway. Be concise and factual — "
    "do NOT invent numbers you cannot read."
)


@register
class DoclingVisualExtractor(DoclingExtractor):
    name = "docling_visual"
    version = "2.107+llm-vision"
    modalities = {"document", "image"}

    _vconverter = None  # separate converter that also crops picture images

    def available(self) -> tuple[bool, str]:
        try:
            import docling  # noqa: F401
            from openai import OpenAI  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"import failed: {e}"
        if not os.getenv("OPENAI_API_KEY"):
            return False, "OPENAI_API_KEY not set"
        return True, "ok"

    def warmup(self) -> None:
        self._get_vconverter()

    @classmethod
    def _get_vconverter(cls):
        if cls._vconverter is not None:
            return cls._vconverter
        from docling.document_converter import DocumentConverter

        try:
            from docling.datamodel.base_models import InputFormat
            from docling.datamodel.pipeline_options import PdfPipelineOptions
            from docling.document_converter import PdfFormatOption

            po = PdfPipelineOptions()
            po.do_ocr = os.getenv("DOCLING_OCR", "0") == "1"
            po.do_table_structure = True
            po.generate_picture_images = True          # <-- keep cropped figure images
            po.images_scale = float(os.getenv("DOCLING_IMAGES_SCALE", "2.0"))
            cls._vconverter = DocumentConverter(
                format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=po)}
            )
        except Exception:  # noqa: BLE001
            cls._vconverter = DocumentConverter()
        return cls._vconverter

    def _extract(self, file: Path) -> ExtractionResult:
        from docling_core.types.doc.document import PictureItem

        doc = self._get_vconverter().convert(str(file)).document
        client = _client()

        text = doc.export_to_markdown()
        segments: list[Segment] = []
        tables_html: list[str] = []
        summaries: list[str] = []
        n_images = 0
        n_summarized = 0

        for item, _lvl in doc.iterate_items():
            page = _page_of(item)
            locator = f"page:{page}" if page is not None else "page:?"
            label = str(getattr(item, "label", type(item).__name__))

            if isinstance(item, PictureItem):
                n_images += 1
                summary = ""
                if n_summarized < _MAX_IMAGES:
                    summary = _try_summarize(client, item, doc)
                    if summary and not summary.startswith("[image summary failed"):
                        n_summarized += 1
                if summary:
                    summaries.append(f"[Figure p{page}] {summary}")
                segments.append(Segment(summary, locator, {"type": "picture",
                                                            "summarized": bool(summary)}))
                continue

            if hasattr(item, "export_to_html") and _is_table(item, label):
                try:
                    html = item.export_to_html(doc=doc)
                except TypeError:
                    html = item.export_to_html()
                tables_html.append(html)
                segments.append(Segment(_table_markdown(item, doc), locator,
                                        {"type": "table", "html": html}))
                continue

            t = getattr(item, "text", "") or ""
            if t.strip():
                segments.append(Segment(t, locator, {"type": label}))

        # bare image files: Docling may not emit a PictureItem (the page IS the image)
        if not n_summarized and file.suffix.lower() in _IMAGE_EXTS:
            s = _summarize_path(client, file)
            if s:
                n_images = max(n_images, 1)
                n_summarized += 1
                summaries.append(f"[Image] {s}")
                segments.append(Segment(s, "page:1", {"type": "picture", "summarized": True}))

        if summaries:
            text = f"{text}\n\n## Figure summaries\n\n" + "\n\n".join(summaries)

        n_pages = len(getattr(doc, "pages", {}) or {}) or 1
        meta = {
            "modality": "document",
            "n_pages": n_pages,
            "n_tables": len(tables_html),
            "n_images": n_images,
            "n_images_summarized": n_summarized,
            "tables": tables_html,
            "n_segments": len(segments),
            "vision_model": _VISION_MODEL,
            "images_capped_at": _MAX_IMAGES if n_images > _MAX_IMAGES else None,
        }
        return ExtractionResult(text=text, segments=segments, metadata=meta)


# ---------------------------------------------------------------------------
def _client():
    from openai import OpenAI

    return OpenAI()


def _try_summarize(client, item, doc) -> str:
    try:
        pil = item.get_image(doc)
        if pil is None:
            return ""
        return _summarize_image(client, pil)
    except Exception as e:  # noqa: BLE001
        return f"[image summary failed: {type(e).__name__}]"


def _summarize_path(client, path: Path) -> str:
    try:
        from PIL import Image

        return _summarize_image(client, Image.open(str(path)))
    except Exception as e:  # noqa: BLE001
        return f"[image summary failed: {type(e).__name__}]"


def _summarize_image(client, pil) -> str:
    pil = pil.convert("RGB")
    w, h = pil.size
    scale = min(1.0, _MAX_PX / max(w, h))
    if scale < 1.0:
        pil = pil.resize((max(1, int(w * scale)), max(1, int(h * scale))))
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    resp = client.chat.completions.create(
        model=_VISION_MODEL,
        temperature=0,
        max_tokens=300,
        messages=[{"role": "user", "content": [
            {"type": "text", "text": _PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
        ]}],
    )
    return (resp.choices[0].message.content or "").strip()
