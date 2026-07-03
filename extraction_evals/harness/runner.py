"""Runner: extract every file with every available extractor, time it, cost it,
then score the output with the (modality-agnostic) metrics layer.

Reference resolution per file:
  1. explicit ground truth (sidecar), else
  2. --pseudo-ref: a leave-one-out cross-extractor consensus reference (the most
     central of the *other* extractors' outputs), so reference metrics still
     produce fair comparative numbers without labels, else
  3. reference metrics report N/A (operational + structure metrics still apply).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

from extractors.base import STATUS_FAILED, ExtractionResult, Segment
from harness.dataset import FileItem
from metrics.fidelity import all_fidelity
from metrics.semantic import semantic_score
from metrics.structure import structure_metrics
from metrics.structured_data import structured_metrics
from metrics.tables import teds_document


@dataclass
class RunOptions:
    judge_model: str
    judge_runs: int = 3
    judge_seed: int | None = None
    judge_temperature: float = 0.0
    do_semantic: bool = True
    pseudo_ref: bool = False
    structure_only_teds: bool = False


@dataclass
class Record:
    file: str
    bucket: str
    modality: str
    extractor: str
    status: str
    latency_ms: float
    cost_per_page: float
    cost_total: float
    residency: str
    reference_source: str          # "ground_truth" | "consensus_loo" | "none"
    file_size: int = 0             # bytes of the source file
    file_ext: str = ""             # source extension (e.g. ".pdf")
    n_pages: int = 0               # pages/sheets this extractor reported
    metrics: dict = field(default_factory=dict)
    composite: float | None = None
    composite_parts: list = field(default_factory=list)
    error: str | None = None


# ---------------------------------------------------------------------------
def run(items: list[FileItem], extractors, opts: RunOptions) -> list[Record]:
    """In-process path: extract with every extractor, then score. Fine when the
    models fit in RAM together. For memory-tight machines use extract()/score()
    across separate processes (see main.py --extract-only / --score-only)."""
    raw = extract(items, extractors)
    return score(items, raw, opts)


def extract(items: list[FileItem], extractors) -> dict:
    """Run extraction only. Returns {file_name: {extractor: (ExtractionResult, latency_ms)}}.
    Warms up (untimed) so first-file latency is fair."""
    usable = _filter_available(extractors)
    for ex in usable:
        ex.warmup()
    raw: dict = {}
    for item in items:
        raw[item.name] = _extract_all(item, usable)
    return raw


def score(items: list[FileItem], raw: dict, opts: RunOptions) -> list[Record]:
    """Score already-extracted outputs (no models loaded here). `raw` may come from
    one process or be merged from several per-extractor extraction processes."""
    by_name = {it.name: it for it in items}
    records: list[Record] = []
    for fname, ext_map in raw.items():
        item = by_name.get(fname)
        if item is None:
            continue
        refs = {name: _resolve_reference(item, name, ext_map, opts) for name in ext_map}
        # Decide, ONCE per file, which composite components are applicable — so every
        # extractor on this file is scored on the SAME denominator (Finding 3). An
        # extractor that produced nothing for an applicable component scores 0, not "absent".
        applicable = _applicable_components(item, refs, opts)
        for name, (result, latency) in ext_map.items():
            ref_text, ref_tables, ref_src = refs[name]
            rec = _score(item, name, result, latency, ref_text, ref_tables, ref_src, opts, applicable)
            records.append(rec)
    return records


# -- raw extraction persistence (for cross-process, memory-isolated runs) --------
def dump_raw(raw: dict, raw_dir) -> None:
    import json
    from pathlib import Path

    d = Path(raw_dir)
    d.mkdir(parents=True, exist_ok=True)
    for fname, ext_map in raw.items():
        for ext, (result, latency) in ext_map.items():
            safe = "".join(c if c.isalnum() or c in "-._" else "_" for c in fname)
            payload = {"file": fname, "extractor": ext, "latency_ms": latency,
                       "result": result.to_dict()}
            (d / f"{ext}__{safe}.json").write_text(json.dumps(payload))


def load_raw(raw_dir) -> dict:
    import json
    from pathlib import Path

    raw: dict = {}
    for p in sorted(Path(raw_dir).glob("*.json")):
        payload = json.loads(p.read_text())
        r = payload["result"]
        result = ExtractionResult(
            text=r.get("text", ""),
            segments=[Segment(**s) for s in r.get("segments", [])],
            metadata=r.get("metadata", {}),
            status=r.get("status", "ok"),
        )
        raw.setdefault(payload["file"], {})[payload["extractor"]] = (result, payload["latency_ms"])
    return raw


def _applicable_components(item: FileItem, refs: dict, opts: RunOptions) -> dict:
    any_text_ref = any(rt for (rt, _tb, _s) in refs.values())
    any_table_ref = any(tb for (_rt, tb, _s) in refs.values())
    source_available = bool(item.source_text) or any_text_ref
    return {
        "text": bool(any_text_ref),
        "teds": bool(any_table_ref),
        "semantic": bool(opts.do_semantic and source_available),
    }


def _filter_available(extractors) -> list:
    out = []
    for ex in extractors:
        ok, reason = ex.available()
        status = "available" if ok else f"UNAVAILABLE ({reason})"
        print(f"  extractor {ex.name:<12} {status}")
        if ok:
            out.append(ex)
    return out


def _extract_all(item: FileItem, extractors) -> dict:
    out: dict = {}
    for ex in extractors:
        if not ex.handles(item.modality):
            continue
        t0 = time.perf_counter()
        result = ex.extract(item.path)
        latency = (time.perf_counter() - t0) * 1000.0
        out[ex.name] = (result, latency)
    return out


# ---------------------------------------------------------------------------
# reference resolution
# ---------------------------------------------------------------------------
def _resolve_reference(item: FileItem, name: str, raw: dict, opts: RunOptions):
    if item.reference_text or item.reference_tables:
        return item.reference_text, item.reference_tables, "ground_truth"
    if opts.pseudo_ref:
        ref = _consensus_reference(name, raw)
        if ref is not None:
            return ref[0], ref[1], "consensus_loo"
    return None, None, "none"


def _consensus_reference(exclude: str, raw: dict):
    """Leave-one-out consensus: among the OTHER extractors that succeeded, pick the
    most central output (highest mean similarity to the rest) as the reference."""
    from rapidfuzz.distance import Levenshtein

    from metrics.normalize import normalize

    others = {
        n: r for n, (r, _) in raw.items()
        if n != exclude and r.status != STATUS_FAILED and r.text.strip()
    }
    if not others:
        return None
    if len(others) == 1:
        r = next(iter(others.values()))
        return r.text, r.tables_html

    norms = {n: normalize(r.text) for n, r in others.items()}
    best, best_score = None, -1.0
    for n, txt in norms.items():
        sims = [
            Levenshtein.normalized_similarity(txt, other)
            for m, other in norms.items() if m != n
        ]
        mean = sum(sims) / len(sims)
        if mean > best_score:
            best, best_score = n, mean
    r = others[best]
    return r.text, r.tables_html


# ---------------------------------------------------------------------------
# scoring
# ---------------------------------------------------------------------------
def _score(item, name, result: ExtractionResult, latency, ref_text, ref_tables, ref_src, opts, applicable) -> Record:
    cost_pp = _cost_per_page(name)
    try:
        size = item.path.stat().st_size
    except OSError:
        size = 0
    rec = Record(
        file=item.name, bucket=item.bucket, modality=item.modality,
        extractor=name, status=result.status,
        latency_ms=round(latency, 1),
        cost_per_page=cost_pp,
        cost_total=round(cost_pp * result.n_pages, 6),
        residency=_residency(name),
        reference_source=("none" if result.status == STATUS_FAILED else ref_src),
        file_size=size,
        file_ext=item.path.suffix.lower(),
        n_pages=result.n_pages,
    )
    if result.status == STATUS_FAILED:
        rec.error = result.metadata.get("error")
        return rec

    metrics: dict = {}
    metrics["fidelity"] = all_fidelity(ref_text, item.source_text, result.text)
    metrics["structure"] = structure_metrics(result, item.reference_counts)
    metrics["tables"] = {
        "teds": teds_document(result.tables_html, ref_tables,
                              structure_only=opts.structure_only_teds),
        "n_pred_tables": result.n_tables,
        "n_ref_tables": len(ref_tables) if ref_tables else None,
    }
    sd = structured_metrics(item.path, result.text)
    if sd is not None:
        metrics["structured_data"] = sd

    if opts.do_semantic:
        src = ref_text or item.source_text
        metrics["semantic"] = semantic_score(
            src, result.text,
            model=opts.judge_model, runs=opts.judge_runs,
            temperature=opts.judge_temperature, seed=opts.judge_seed,
        )

    rec.metrics = metrics
    rec.composite, rec.composite_parts = _composite(metrics, applicable)
    return rec


def _composite(metrics: dict, applicable: dict):
    """OmniDocBench-style: ((1 - text_edit_norm) + TEDS + semantic) / n, over the
    components APPLICABLE to this file (fixed across extractors). A component that
    is applicable but which this extractor produced nothing for scores 0 — so
    dropping tables/text lowers the score instead of silently shrinking the
    denominator (Finding 3)."""
    parts = []
    if applicable.get("text"):
        ten = metrics.get("fidelity", {}).get("text_edit_norm")
        parts.append(("text", (1.0 - ten) if ten is not None else 0.0))
    if applicable.get("teds"):
        teds = metrics.get("tables", {}).get("teds")
        parts.append(("teds", teds if teds is not None else 0.0))
    if applicable.get("semantic"):
        sem = (metrics.get("semantic") or {}).get("score")
        parts.append(("semantic", sem if sem is not None else 0.0))
    if not parts:
        return None, []
    score = round(sum(v for _, v in parts) / len(parts), 4)
    return score, [p for p, _ in parts]


def _cost_per_page(name: str) -> float:
    from config import PRICING
    return PRICING.get(name, 0.0)


def _residency(name: str) -> str:
    from config import RESIDENCY
    return RESIDENCY.get(name, "unknown")
