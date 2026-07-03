"""Central configuration: pricing, residency, judge settings, difficulty buckets.

Everything operational (cost, data-residency, judge determinism) lives here so a
run is reproducible from one file. Nothing here knows about a specific modality —
adding an AudioExtractor later means adding a row to PRICING/RESIDENCY, not editing
the eval core.
"""
from __future__ import annotations

import os
from pathlib import Path

# ----------------------------------------------------------------------------
# Paths
# ----------------------------------------------------------------------------
PKG_DIR = Path(__file__).resolve().parent
FILES_DIR = PKG_DIR / "files"          # drop input files (and optional ground truth) here
RESULTS_DIR = PKG_DIR / "results"      # per-run JSONL + scorecard + manifest

# ----------------------------------------------------------------------------
# Difficulty buckets (modality-agnostic labels; audio/video added later)
# ----------------------------------------------------------------------------
BUCKETS = (
    "clean_digital_pdf",
    "table_heavy_pdf",
    "scanned_pdf",
    "structured",       # csv / xlsx / json / tsv
    "document",         # docx / pptx / md / html / txt
    "image",            # png / jpg  (later modality)
    "audio",            # wav / mp3  (later modality)
    "video",            # mp4        (later modality)
    "unknown",
)

# extension -> (modality, default bucket).  The PDF bucket is refined at runtime
# by probing the text layer (scanned vs digital vs table-heavy).
EXT_MAP = {
    ".pdf": ("document", "clean_digital_pdf"),
    ".csv": ("document", "structured"),
    ".tsv": ("document", "structured"),
    ".xlsx": ("document", "structured"),
    ".xls": ("document", "structured"),
    ".json": ("document", "structured"),
    ".docx": ("document", "document"),
    ".doc": ("document", "document"),
    ".pptx": ("document", "document"),
    ".md": ("document", "document"),
    ".html": ("document", "document"),
    ".htm": ("document", "document"),
    ".txt": ("document", "document"),
    ".png": ("image", "image"),
    ".jpg": ("image", "image"),
    ".jpeg": ("image", "image"),
    ".tiff": ("image", "image"),
    ".wav": ("audio", "audio"),
    ".mp3": ("audio", "audio"),
    ".m4a": ("audio", "audio"),
    ".mp4": ("video", "video"),
    ".mov": ("video", "video"),
}

# ----------------------------------------------------------------------------
# Operational metadata per extractor (declared, not measured)
#   cost_per_page : USD; 0.0 for self-hosted OSS
#   residency     : "in-tenant"  -> data never leaves your account/host
#                   "external-saas" -> sent to a third-party SaaS
# These are published list prices at time of writing; override via env if yours differ.
# ----------------------------------------------------------------------------
PRICING = {
    "docling":            float(os.getenv("DOCLING_COST_PER_PAGE", "0.0")),
    "docling_visual":     float(os.getenv("DOCLING_VISUAL_COST_PER_PAGE", "0.0")),  # docling free; LLM vision calls billed separately
    "unstructured":       float(os.getenv("UNSTRUCTURED_COST_PER_PAGE", "0.0")),  # OSS lib (Apache-2.0)
    "unstructured_hires": float(os.getenv("UNSTRUCTURED_COST_PER_PAGE", "0.0")),  # same lib, hi_res strategy
    "llamaparse":         float(os.getenv("LLAMAPARSE_COST_PER_PAGE", "0.03")),   # "agentic" tier
    "llamaparse_fast":    float(os.getenv("LLAMAPARSE_FAST_COST_PER_PAGE", "0.009")),  # per-page LLM, no agent
    "textract":           float(os.getenv("TEXTRACT_COST_PER_PAGE", "0.015")),    # AnalyzeDocument TABLES
}

RESIDENCY = {
    "docling":            "in-tenant",     # runs on your host, MIT-licensed
    "docling_visual":     "external-saas", # figure images are sent to the LLM vision API
    "unstructured":       "in-tenant",     # OSS library on your host (hosted API is separate)
    "unstructured_hires": "in-tenant",
    "llamaparse":         "external-saas", # SaaS API (VPC deployment available on enterprise)
    "llamaparse_fast":    "external-saas",
    "textract":           "in-tenant",     # stays inside your AWS account / region
}

# ----------------------------------------------------------------------------
# LLM-judge (DeepEval G-Eval) determinism controls
# ----------------------------------------------------------------------------
JUDGE_MODEL = os.getenv("EXTRACT_JUDGE_MODEL", "gpt-4o-mini")
JUDGE_RUNS = int(os.getenv("EXTRACT_JUDGE_RUNS", "3"))   # average N runs to control variance
JUDGE_SEED = int(os.getenv("EXTRACT_JUDGE_SEED", "12345"))
JUDGE_TEMPERATURE = float(os.getenv("EXTRACT_JUDGE_TEMPERATURE", "0.0"))

# Quality bar for the recommendation logic (composite score, 0..1)
QUALITY_BAR = float(os.getenv("EXTRACT_QUALITY_BAR", "0.80"))
# Minimum fraction of files an extractor must successfully process to be eligible
# to win. A tool that crashes on most of the corpus cannot be recommended, however
# well it scores on the files it did handle.
MIN_COVERAGE = float(os.getenv("EXTRACT_MIN_COVERAGE", "0.80"))
# Residency preference for the recommendation: prefer in-tenant when scores tie
PREFER_IN_TENANT = os.getenv("EXTRACT_PREFER_IN_TENANT", "1") == "1"


def load_dotenv(path: Path | None = None) -> None:
    """Tiny .env loader (no dependency). Loads KEY=VALUE lines into os.environ
    without overwriting values already set in the environment."""
    path = path or (PKG_DIR.parent / ".env")
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)
