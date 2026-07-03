"""Extraction-quality eval harness — CLI entry point.

Compares document extractors (Docling / LlamaParse / Textract, pluggable) on the
files in ./files, scores each with a modality-agnostic metrics layer, writes
per-file JSONL + a scorecard, and prints a cost/quality/residency recommendation.

Usage (from the repo root or this dir):
    python extraction_evals/main.py                      # run all available extractors
    python extraction_evals/main.py --extractors docling
    python extraction_evals/main.py --no-semantic        # skip the LLM judge
    python extraction_evals/main.py --pseudo-ref on      # force consensus reference
    python extraction_evals/main.py --list               # show registered extractors
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

# make the package's top-level modules importable regardless of CWD
sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402
from harness import dataset, registry, runlog, scorecard  # noqa: E402
from harness.runner import (  # noqa: E402
    RunOptions,
    dump_raw,
    extract,
    load_raw,
    run,
    score,
)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="Document-extraction quality eval harness")
    p.add_argument("--files-dir", type=Path, default=config.FILES_DIR,
                   help="directory of input files (default: ./files)")
    p.add_argument("--extractors", nargs="*", default=None,
                   help="subset of extractors to run (default: all registered)")
    p.add_argument("--pseudo-ref", choices=["auto", "on", "off"], default="auto",
                   help="cross-extractor consensus reference when no ground truth "
                        "(auto = on iff no file has ground truth)")
    p.add_argument("--no-semantic", action="store_true",
                   help="skip the DeepEval G-Eval LLM judge")
    p.add_argument("--judge-model", default=config.JUDGE_MODEL)
    p.add_argument("--judge-runs", type=int, default=config.JUDGE_RUNS)
    p.add_argument("--structure-only-teds", action="store_true",
                   help="score table structure only (ignore cell text) in TEDS")
    p.add_argument("--list", action="store_true", help="list registered extractors and exit")
    # memory-isolated two-phase mode: run each extractor in its own process so only
    # one model is resident at a time, then score all cached outputs together.
    p.add_argument("--extract-only", action="store_true",
                   help="extract with --extractors and cache raw outputs to --raw-dir (no scoring)")
    p.add_argument("--score-only", action="store_true",
                   help="score cached raw outputs from --raw-dir (no models loaded)")
    p.add_argument("--raw-dir", type=Path, default=None,
                   help="cache dir for raw extraction outputs (extract-only / score-only)")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    config.load_dotenv()

    if args.list:
        print("Registered extractors:")
        for name in registry.available_names():
            ex = registry.build([name])[0]
            ok, reason = ex.available()
            flag = "available" if ok else f"unavailable ({reason})"
            print(f"  - {name:<12} ${ex.cost_per_page:.4f}/page  {ex.residency:<14} [{flag}]")
        return 0

    files_dir = args.files_dir
    items = dataset.discover(files_dir) if files_dir.exists() else []
    if not items:
        print(f"No input files found in {files_dir}.")
        print("Drop PDFs / xlsx / csv / docx there (optionally with .gt.md / .gt.html "
              "ground-truth sidecars) and re-run.")
        return 1

    print(f"Discovered {len(items)} file(s) in {files_dir}:")
    for it in items:
        gt = "GT" if it.has_reference else "no-GT"
        print(f"  - {it.name:<32} bucket={it.bucket:<18} modality={it.modality:<8} [{gt}]")

    raw_dir = args.raw_dir or (config.RESULTS_DIR / "raw_cache")

    # Phase 1 (memory-isolated): extract with the chosen extractors, cache, exit.
    if args.extract_only:
        print(f"\nExtract-only → caching raw outputs to {raw_dir}")
        print("Checking extractor availability:")
        raw = extract(items, registry.build(args.extractors))
        dump_raw(raw, raw_dir)
        n = sum(len(m) for m in raw.values())
        print(f"Cached {n} extraction(s) across {len(raw)} file(s).")
        return 0

    has_gt = any(it.has_reference for it in items)
    pseudo = {"on": True, "off": False, "auto": not has_gt}[args.pseudo_ref]
    opts = RunOptions(
        judge_model=args.judge_model,
        judge_runs=args.judge_runs,
        do_semantic=not args.no_semantic,
        pseudo_ref=pseudo,
        judge_seed=config.JUDGE_SEED,
        judge_temperature=config.JUDGE_TEMPERATURE,
        structure_only_teds=args.structure_only_teds,
    )
    print(f"\nGround truth present: {has_gt}  |  pseudo-reference: {pseudo}  |  "
          f"semantic judge: {opts.do_semantic} ({opts.judge_model} x{opts.judge_runs})")

    # Phase 2: score cached outputs (no models), or run the in-process path.
    if args.score_only:
        print(f"Score-only → loading raw outputs from {raw_dir}")
        raw = load_raw(raw_dir)
        if not raw:
            print(f"No cached extractions in {raw_dir}. Run --extract-only first.")
            return 1
        print(f"Loaded {sum(len(m) for m in raw.values())} extraction(s) across {len(raw)} file(s).")
        records = score(items, raw, opts)
    else:
        print("\nChecking extractor availability:")
        raw = extract(items, registry.build(args.extractors))
        records = score(items, raw, opts)

    summary = scorecard.aggregate(records)
    text = scorecard.render(summary, records)
    print(text)

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = runlog.new_run_dir(config.RESULTS_DIR, run_id)
    runlog.write_manifest(run_dir, run_id, opts, {
        "quality_bar": config.QUALITY_BAR,
        "pricing": config.PRICING,
        "residency": config.RESIDENCY,
        "prefer_in_tenant": config.PREFER_IN_TENANT,
    })
    jsonl = runlog.write_records(run_dir, records)
    runlog.write_scorecard(run_dir, summary, text)
    extractions = runlog.write_extractions(run_dir, raw)
    print(f"\nWrote: {jsonl}  (metrics per file×extractor)")
    print(f"       {extractions}  (extracted text/tables/segments)")
    print(f"       {run_dir/'extractions'}/  (readable per-output text dumps)")
    print(f"       {run_dir/'scorecard.txt'}")
    print(f"       {run_dir/'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
