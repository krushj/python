"""LlamaParse adapter — paid SaaS API, "agentic" parse mode.

Talks to the LlamaParse v1 REST API DIRECTLY over httpx (upload -> poll -> result),
NOT through the `llama-cloud`/`llama-index` SDK. That SDK pins `pydantic.v1`, which
pydantic disables on Python 3.14 (241 SDK files import it), so the SDK can't even be
imported here. The REST API has no such dependency, so this adapter works on 3.14.

Data leaves your tenant (residency = external-saas; enterprise VPC deployment exists
but that's a config choice). Cost is per-page and mode-dependent — see
config.PRICING["llamaparse"]. Needs LLAMA_CLOUD_API_KEY; without it the adapter
reports unavailable and the runner skips it cleanly.
"""
from __future__ import annotations

import mimetypes
import os
import time
from pathlib import Path

from extractors.base import STATUS_OK, STATUS_PARTIAL, Extractor, ExtractionResult, Segment
from harness.registry import register

_BASE = os.getenv("LLAMA_CLOUD_BASE_URL", "https://api.cloud.llamaindex.ai")
_TIMEOUT_S = float(os.getenv("LLAMAPARSE_TIMEOUT", "300"))     # max wait for a job
_POLL_S = float(os.getenv("LLAMAPARSE_POLL_INTERVAL", "3"))    # status poll interval


@register
class LlamaParseExtractor(Extractor):
    name = "llamaparse"
    version = "rest-v1"
    modalities = {"document", "image"}

    # "agentic" == LlamaParse's agent-driven page parsing (highest quality tier)
    parse_mode = os.getenv("LLAMAPARSE_MODE", "parse_page_with_agent")

    def available(self) -> tuple[bool, str]:
        try:
            import httpx  # noqa: F401
        except Exception as e:  # noqa: BLE001
            return False, f"httpx not importable: {e}"
        if not os.getenv("LLAMA_CLOUD_API_KEY"):
            return False, "LLAMA_CLOUD_API_KEY not set"
        return True, "ok"

    def _extract(self, file: Path) -> ExtractionResult:
        import httpx

        key = os.environ["LLAMA_CLOUD_API_KEY"]
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}

        with httpx.Client(base_url=_BASE, headers=headers, timeout=60.0) as client:
            job_id = self._upload(client, file)
            self._wait(client, job_id)
            pages = self._results(client, job_id)

        segments: list[Segment] = []
        tables_html: list[str] = []
        parts: list[str] = []
        for i, page in enumerate(pages, start=1):
            md = _page_markdown(page)
            page_no = page.get("page", i) if isinstance(page, dict) else i
            parts.append(md)
            segments.append(Segment(md, f"page:{page_no}", {"type": "page"}))
            for html in _extract_html_tables(md):
                tables_html.append(html)

        text = "\n\n".join(parts)
        meta = {
            "modality": "document",
            "n_pages": len(pages),
            "n_tables": len(tables_html),
            "n_images": 0,   # image assets require a separate download call; not counted
            "tables": tables_html,
            "n_segments": len(segments),
            "parse_mode": self.parse_mode,
            "api": "rest-v1",
        }
        status = STATUS_OK if pages else STATUS_PARTIAL
        return ExtractionResult(text=text, segments=segments, metadata=meta, status=status)

    # -- REST plumbing ---------------------------------------------------------
    def _upload(self, client, file: Path) -> str:
        mime = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        files = {"file": (file.name, file.read_bytes(), mime)}
        data = {"parse_mode": self.parse_mode}
        r = client.post("/api/v1/parsing/upload", files=files, data=data)
        _raise_for(r, "upload")
        job_id = r.json().get("id")
        if not job_id:
            raise RuntimeError(f"upload returned no job id: {r.text[:200]}")
        return job_id

    def _wait(self, client, job_id: str) -> None:
        deadline = time.monotonic() + _TIMEOUT_S
        while True:
            r = client.get(f"/api/v1/parsing/job/{job_id}")
            _raise_for(r, "status")
            status = str(r.json().get("status", "")).upper()
            if status in ("SUCCESS", "COMPLETED", "OK"):
                return
            if status in ("ERROR", "FAILED", "CANCELLED"):
                raise RuntimeError(f"job {job_id} ended with status {status}")
            if time.monotonic() > deadline:
                raise TimeoutError(f"job {job_id} not done after {_TIMEOUT_S:.0f}s (last status {status})")
            time.sleep(_POLL_S)

    def _results(self, client, job_id: str) -> list:
        # Per-page JSON gives page count + per-page markdown; fall back to combined md.
        r = client.get(f"/api/v1/parsing/job/{job_id}/result/json")
        if r.status_code == 200:
            pages = r.json().get("pages")
            if pages:
                return pages
        r = client.get(f"/api/v1/parsing/job/{job_id}/result/markdown")
        _raise_for(r, "result")
        md = r.json().get("markdown", "")
        return [{"page": 1, "md": md}] if md else []


@register
class LlamaParseFastExtractor(LlamaParseExtractor):
    """Cheaper LlamaParse tier: per-page LLM parse WITHOUT the agent loop. Lower
    $/page than agentic (see config.PRICING) — the cost/quality trade-off row."""

    name = "llamaparse_fast"
    version = "rest-v1-fast"
    parse_mode = os.getenv("LLAMAPARSE_FAST_MODE", "parse_page_with_llm")


def _raise_for(r, what: str) -> None:
    if r.status_code >= 400:
        raise RuntimeError(f"LlamaParse {what} failed: HTTP {r.status_code} {r.text[:200]}")


# ---------------------------------------------------------------------------
def _page_markdown(page) -> str:
    if isinstance(page, dict):
        for k in ("md", "markdown", "text"):
            if page.get(k):
                return page[k]
        return ""
    for attr in ("md", "markdown", "text"):
        v = getattr(page, attr, None)
        if v:
            return v
    return str(page)


def _extract_html_tables(markdown: str) -> list[str]:
    """LlamaParse emits GitHub-flavoured markdown tables; convert each to HTML so
    the TEDS metric (which compares HTML table trees) can score them."""
    out: list[str] = []
    lines = markdown.splitlines()
    i = 0
    while i < len(lines):
        if _looks_like_header(lines, i):
            block, i = _consume_table(lines, i)
            html = _md_table_to_html(block)
            if html:
                out.append(html)
        else:
            i += 1
    return out


def _looks_like_header(lines: list[str], i: int) -> bool:
    return (
        "|" in lines[i]
        and i + 1 < len(lines)
        and set(lines[i + 1].replace("|", "").replace(":", "").strip()) <= {"-", " "}
        and "-" in lines[i + 1]
    )


def _consume_table(lines: list[str], i: int) -> tuple[list[str], int]:
    block = [lines[i], lines[i + 1]]
    j = i + 2
    while j < len(lines) and "|" in lines[j] and lines[j].strip():
        block.append(lines[j])
        j += 1
    return block, j


def _split_row(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def _md_table_to_html(block: list[str]) -> str:
    if len(block) < 2:
        return ""
    header = _split_row(block[0])
    body = [_split_row(r) for r in block[2:]]
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
    thead = "".join(f"<td>{esc(c)}</td>" for c in header)
    rows = ["<tr>" + thead + "</tr>"]
    for r in body:
        rows.append("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"
