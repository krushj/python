"""Run logging for reproducibility: pinned library versions, config, options, and
per-file results as JSONL. One directory per run under results/.
"""
from __future__ import annotations

import json
import platform
import sys
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

_TRACKED = [
    "docling", "unstructured", "httpx", "boto3", "jiwer", "rapidfuzz",
    "apted", "deepeval", "lxml", "pandas", "openpyxl", "openai", "pypdfium2",
    "msoffcrypto-tool",
]


def _versions() -> dict:
    out = {}
    for pkg in _TRACKED:
        try:
            out[pkg] = version(pkg)
        except PackageNotFoundError:
            out[pkg] = None
    return out


def new_run_dir(results_dir: Path, run_id: str) -> Path:
    d = results_dir / f"run_{run_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_manifest(run_dir: Path, run_id: str, opts, config_snapshot: dict) -> None:
    manifest = {
        "run_id": run_id,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "library_versions": _versions(),
        "options": asdict(opts),
        "config": config_snapshot,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))


def write_records(run_dir: Path, records: list) -> Path:
    path = run_dir / "results.jsonl"
    with path.open("w") as f:
        for r in records:
            f.write(json.dumps(asdict(r), default=str) + "\n")
    return path


def write_scorecard(run_dir: Path, summary: dict, text: str) -> None:
    (run_dir / "scorecard.json").write_text(json.dumps(summary, indent=2, default=str))
    (run_dir / "scorecard.txt").write_text(text)


def write_extractions(run_dir: Path, raw: dict) -> Path:
    """Persist WHAT each extractor actually produced — full text, segments, tables,
    and metadata — so outputs can be inspected/diffed, not just the scores.

    Writes:
      extractions.jsonl              one line per (file × extractor): the full contract
      extractions/<ext>__<file>.md   the plain extracted text (easy to read/diff)
    """
    path = run_dir / "extractions.jsonl"
    text_dir = run_dir / "extractions"
    text_dir.mkdir(exist_ok=True)
    with path.open("w") as f:
        for fname, ext_map in raw.items():
            for ext, (result, latency) in ext_map.items():
                rec = {"file": fname, "extractor": ext, "latency_ms": round(latency, 1)}
                rec.update(result.to_dict())  # text, segments, metadata (incl. tables), status
                f.write(json.dumps(rec, default=str) + "\n")
                safe = "".join(c if c.isalnum() or c in "-._" else "_" for c in fname)
                (text_dir / f"{ext}__{safe}.md").write_text(result.text or "", encoding="utf-8")
    return path
