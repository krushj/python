"""Aggregate per-file records into the summary scorecard + a recommendation.

Scorecard columns:
  extractor | ok/N | CER | WER | TEDS | content | DeepEval | latency | $/page | residency | composite

Two properties the ranking treats as first-class (a scorecard that ignores them
can crown a tool that can't parse your files, or one that merely agrees with the herd):

  * COVERAGE — the fraction of files an extractor actually processed. A tool that
    crashes on most of the corpus is ineligible to win, however well it scores on
    the few it handled (config.MIN_COVERAGE).
  * REFERENCE BASIS — whether scores are vs real ground truth (absolute accuracy)
    or vs a consensus/native-text baseline (agreement, NOT accuracy). The absolute
    QUALITY_BAR is only applied when ground truth exists; otherwise the verdict is
    explicitly comparative.
"""
from __future__ import annotations

from statistics import mean

from config import MIN_COVERAGE, PREFER_IN_TENANT, QUALITY_BAR

_W = 116


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return mean(vals) if vals else None


def _fmt(v, nd=3):
    if v is None:
        return "  N/A"
    if isinstance(v, float):
        return f"{v:.{nd}f}"
    return str(v)


def _human_size(n: int) -> str:
    x = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if x < 1024 or unit == "GB":
            return f"{x:.0f}{unit}" if unit == "B" else f"{x:.1f}{unit}"
        x /= 1024
    return f"{n}B"


def _render_files(records: list, ap) -> None:
    """Per-file summary: type, size, pages, ground-truth basis, and which extractor
    scored best on that file (+ the average composite across extractors)."""
    by_file: dict[str, list] = {}
    order: list[str] = []
    for r in records:
        if r.file not in by_file:
            by_file[r.file] = []
            order.append(r.file)
        by_file[r.file].append(r)

    ap("")
    ap("  PER-FILE SUMMARY")
    ap("  " + "-" * (_W - 2))
    ap(f"  {'file':<40} {'type':<18} {'size':>8} {'pages':>5} {'ref':>11} "
       f"{'best extractor':>20} {'avg':>6}")
    for fname in order:
        recs = by_file[fname]
        bucket = recs[0].bucket
        size = _human_size(max((r.file_size for r in recs), default=0))
        pages = max((r.n_pages for r in recs), default=0)
        has_gt = any(r.reference_source == "ground_truth" for r in recs)
        cons = any(r.reference_source == "consensus_loo" for r in recs)
        ref = "ground_truth" if has_gt else ("consensus" if cons else "none")
        scored = [(r.extractor, r.composite) for r in recs if r.composite is not None]
        if scored:
            best_e, best_c = max(scored, key=lambda x: x[1])
            best = f"{best_e} ({best_c:.3f})"
            avg = _fmt(mean([c for _, c in scored]))
        else:
            best, avg = "—", "  N/A"
        ap(f"  {fname[:38]:<40} {bucket:<18} {size:>8} {pages:>5} {ref:>11} {best:>20} {avg:>6}")


def _basis(ok_records) -> str:
    bases = {r.reference_source for r in ok_records} - {"none"}
    if not bases:
        return "none"
    if bases == {"ground_truth"}:
        return "ground_truth"
    if bases == {"consensus_loo"}:
        return "consensus"
    return "mixed"


# ---------------------------------------------------------------------------
def aggregate(records: list) -> dict:
    by_ext: dict[str, list] = {}
    for r in records:
        by_ext.setdefault(r.extractor, []).append(r)

    summary = {}
    for ext, recs in by_ext.items():
        ok = [r for r in recs if r.status != "failed"]
        fid = lambda k: _avg([r.metrics.get("fidelity", {}).get(k) for r in ok])
        summary[ext] = {
            "n_files": len(recs),
            "n_ok": len(ok),
            "n_failed": len(recs) - len(ok),
            "coverage": round(len(ok) / len(recs), 4) if recs else 0.0,
            "ref_basis": _basis(ok),
            "cer": fid("cer"),
            "wer": fid("wer"),
            "teds": _avg([r.metrics.get("tables", {}).get("teds") for r in ok]),
            "content_ratio": fid("content_ratio"),
            "deepeval": _avg([(r.metrics.get("semantic") or {}).get("score") for r in ok]),
            "latency_ms": _avg([r.latency_ms for r in ok]),
            "cost_per_page": recs[0].cost_per_page,
            "residency": recs[0].residency,
            "composite": _avg([r.composite for r in ok]),
            "by_bucket": _by_bucket(recs),
        }
    return summary


def _by_bucket(recs) -> dict:
    """Per bucket: (mean composite over successful files, ok, total)."""
    buckets: dict[str, list] = {}
    for r in recs:
        buckets.setdefault(r.bucket, []).append(r)
    out = {}
    for b, rs in buckets.items():
        ok = [r for r in rs if r.status != "failed"]
        out[b] = (_avg([r.composite for r in ok]), len(ok), len(rs))
    return out


# ---------------------------------------------------------------------------
def render(summary: dict, records: list) -> str:
    lines: list[str] = []
    ap = lines.append

    ap("")
    ap("=" * _W)
    ap("  EXTRACTION SCORECARD")
    ap("=" * _W)
    header = (f"  {'extractor':<12} {'ok/N':>6} {'CER':>6} {'WER':>6} {'TEDS':>6} "
              f"{'content':>8} {'DeepEval':>9} {'latency':>9} {'$/page':>8} "
              f"{'residency':>14} {'composite':>10}")
    ap(header)
    ap("  " + "-" * (_W - 2))
    # rank: eligible-by-coverage first, then by composite
    def rank(kv):
        s = kv[1]
        return (s["coverage"] < MIN_COVERAGE, s["composite"] is None, -(s["composite"] or 0))
    for ext, s in sorted(summary.items(), key=rank):
        ok_n = f"{s['n_ok']}/{s['n_files']}"
        flag = "" if s["coverage"] >= MIN_COVERAGE else " ‼"  # low-coverage marker
        ap(f"  {ext:<12} {ok_n:>6} {_fmt(s['cer']):>6} {_fmt(s['wer']):>6} {_fmt(s['teds']):>6} "
           f"{_fmt(s['content_ratio']):>8} {_fmt(s['deepeval']):>9} "
           f"{_fmt(s['latency_ms'],0):>9} {('$'+format(s['cost_per_page'],'.4f')):>8} "
           f"{s['residency']:>14} {_fmt(s['composite']):>10}{flag}")
    ap("  " + "-" * (_W - 2))
    ap("  ok/N = files processed / total (‼ = below coverage gate, ineligible to win)")
    ap("  CER/WER: lower better | TEDS/content/DeepEval/composite: higher better")
    ap("  composite = mean of applicable {(1-text_edit), TEDS, semantic}; a dropped applicable component scores 0")
    ap("  latency = single warmed sample per doc (indicative; network tools include RTT)")

    # per-file summary: type, size, pages, GT + which extractor did best on it
    _render_files(records, ap)

    # reference provenance — loud, because it changes what the numbers MEAN
    basis = ", ".join(f"{e}={s['ref_basis']}" for e, s in sorted(summary.items()))
    ap("")
    ap(f"  Reference basis: {basis}")
    if any(s["ref_basis"] in ("consensus", "mixed", "none") for s in summary.values()):
        ap("  ⚠ consensus/native-text scores measure AGREEMENT with a baseline, NOT accuracy vs the")
        ap("    real document. For an absolute verdict, add .gt.md/.gt.html ground-truth sidecars.")

    # per-bucket composites (with coverage)
    all_buckets = sorted({b for s in summary.values() for b in s["by_bucket"]})
    if all_buckets:
        ap("")
        ap("  COMPOSITE BY DIFFICULTY BUCKET  (score | ok/total)")
        ap("  " + "-" * (_W - 2))
        ap(f"  {'extractor':<12} " + " ".join(f"{b:>20}" for b in all_buckets))
        for ext, s in summary.items():
            cells = []
            for b in all_buckets:
                cell = s["by_bucket"].get(b)
                if cell is None:
                    cells.append(f"{'—':>20}")
                else:
                    comp, ok, tot = cell
                    cells.append(f"{_fmt(comp)+' | '+str(ok)+'/'+str(tot):>20}")
            ap(f"  {ext:<12} " + " ".join(cells))

    # failures / skips
    failed = [r for r in records if r.status == "failed"]
    if failed:
        ap("")
        ap(f"  FAILURES / SKIPS ({len(failed)})")
        ap("  " + "-" * (_W - 2))
        for r in failed:
            ap(f"  {r.extractor:<12} {r.file:<40} {r.error}")

    ap("")
    ap(recommend(summary, records))
    ap("=" * _W)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
def recommend(summary: dict, records: list) -> str:
    scored = {e: s for e, s in summary.items() if s["composite"] is not None and s["n_ok"] > 0}
    if not scored:
        return ("  RECOMMENDATION: quality could not be scored (no ground truth and no "
                "consensus reference, or all extractors failed). Add .gt.* sidecars or "
                "enable --pseudo-ref with ≥2 extractors, then re-run.")

    cov_pct = f"{MIN_COVERAGE * 100:.0f}%"
    eligible = {e: s for e, s in scored.items() if s["coverage"] >= MIN_COVERAGE}
    dropped = {e: s for e, s in scored.items() if e not in eligible}
    note = ""
    if dropped:
        note = "\n  Coverage-excluded: " + "; ".join(
            f"{e} (processed {s['n_ok']}/{s['n_files']}, {s['n_failed']} failed — "
            f"composite {s['composite']:.3f} is on the successes ONLY, so not comparable)"
            for e, s in sorted(dropped.items()))

    # Finding 1: nobody clears the coverage gate -> no trustworthy ranking exists.
    if not eligible:
        best = max(scored.items(), key=lambda kv: kv[1]["coverage"])
        return (f"  RECOMMENDATION: NONE. No extractor processed ≥{cov_pct} of the files, so no "
                f"quality ranking is trustworthy (best coverage: {best[0]} at "
                f"{best[1]['coverage'] * 100:.0f}%). Fix extraction (dependencies/config) first." + note)

    has_gt = any(r.reference_source == "ground_truth" for r in records)

    # Finding 2: no ground truth -> scores are agreement, not accuracy. No absolute bar.
    if not has_gt:
        e, s = max(eligible.items(), key=lambda kv: kv[1]["composite"])
        return (f"  RECOMMENDATION (COMPARATIVE — no ground truth): {e} leads by composite "
                f"{s['composite']:.3f} over {s['n_ok']}/{s['n_files']} files, ${s['cost_per_page']:.4f}/page, "
                f"{s['residency']}.\n  These are AGREEMENT scores vs a consensus/native-text baseline, not "
                f"accuracy — the {QUALITY_BAR:.2f} quality bar is deliberately NOT applied. "
                f"Add .gt.md/.gt.html labels on a subset for an absolute verdict." + note)

    # Ground truth exists -> absolute framing, but only among coverage-eligible tools.
    bar = QUALITY_BAR
    clears = {e: s for e, s in eligible.items() if s["composite"] >= bar}
    if "docling" in clears:
        s = clears["docling"]
        return (f"  RECOMMENDATION: Docling (composite {s['composite']:.3f} ≥ bar {bar:.2f}, "
                f"coverage {s['coverage'] * 100:.0f}%). Zero marginal cost, in-tenant — pick it." + note)
    if clears:
        def key(item):
            e, s = item
            in_tenant = 0 if s["residency"] == "in-tenant" else 1
            return (s["cost_per_page"], in_tenant if PREFER_IN_TENANT else 0, -s["composite"])

        e, s = sorted(clears.items(), key=key)[0]
        return (f"  RECOMMENDATION: {e} (composite {s['composite']:.3f} ≥ bar {bar:.2f}, "
                f"${s['cost_per_page']:.4f}/page, {s['residency']}, coverage {s['coverage'] * 100:.0f}%). "
                f"Cheapest eligible option clearing the bar." + note)

    e, s = max(eligible.items(), key=lambda kv: kv[1]["composite"])
    return (f"  RECOMMENDATION: none clear the quality bar ({bar:.2f}). Best eligible: {e} "
            f"(composite {s['composite']:.3f}, coverage {s['coverage'] * 100:.0f}%). "
            f"Improve the extractor/config or lower the bar deliberately." + note)
