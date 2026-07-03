"""Structured-data fidelity for csv / xlsx / json / tsv sources.

Parses the *source* into a table with pandas and checks how much of it survived in
the extracted text: cell coverage, row/column coverage, and exact-match fidelity
for numbers and dates (the values you most need to be correct). Only runs for
structured inputs; returns None otherwise.
"""
from __future__ import annotations

import re
from pathlib import Path

from metrics.normalize import normalize

_STRUCTURED_EXTS = {".csv", ".tsv", ".xlsx", ".xls", ".json"}
_NUM = re.compile(r"-?\d[\d,]*\.?\d*")
_DATE = re.compile(
    r"\b(\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4}|"
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})\b",
    re.IGNORECASE,
)


def is_structured(file: Path) -> bool:
    return file.suffix.lower() in _STRUCTURED_EXTS


def _load_frames(file: Path):
    import pandas as pd

    ext = file.suffix.lower()
    if ext in (".csv", ".tsv"):
        sep = "\t" if ext == ".tsv" else ","
        return [pd.read_csv(file, sep=sep, dtype=str, keep_default_na=False)]
    if ext in (".xlsx", ".xls"):
        sheets = pd.read_excel(file, sheet_name=None, dtype=str)
        return [df.fillna("") for df in sheets.values()]
    if ext == ".json":
        df = pd.read_json(file, dtype=str)
        return [df.fillna("")]
    return []


def _cells(frames) -> list[str]:
    vals: list[str] = []
    for df in frames:
        vals.extend(str(c) for c in df.columns)
        for row in df.itertuples(index=False):
            vals.extend("" if v is None else str(v) for v in row)
    return [v for v in vals if str(v).strip()]


def _present(value: str, haystack: str, haystack_norm: str) -> bool:
    v = value.strip()
    if not v:
        return False
    if v in haystack:                       # exact, formatting-sensitive
        return True
    return normalize(v, strip_md=True) in haystack_norm  # formatting-tolerant


def structured_metrics(file: Path, hypothesis: str) -> dict | None:
    if not is_structured(file):
        return None
    try:
        frames = _load_frames(file)
    except Exception as e:  # noqa: BLE001
        return {"error": f"could not parse source: {type(e).__name__}: {e}"}
    if not frames:
        return None

    hay = hypothesis
    hay_norm = normalize(hypothesis, strip_md=True)

    cells = _cells(frames)
    cell_hits = sum(1 for c in cells if _present(c, hay, hay_norm))

    numbers = {m.group() for c in cells for m in _NUM.finditer(c)}
    numbers = {n for n in numbers if len(n) >= 1}
    num_hits = sum(1 for n in numbers if _present(n, hay, hay_norm))

    dates = {m.group() for c in cells for m in _DATE.finditer(c)}
    date_hits = sum(1 for d in dates if _present(d, hay, hay_norm))

    total_rows = sum(len(df) for df in frames)
    total_cols = sum(len(df.columns) for df in frames)

    return {
        "sheets": len(frames),
        "rows": total_rows,
        "cols": total_cols,
        "cell_coverage": round(cell_hits / len(cells), 4) if cells else None,
        "number_fidelity": round(num_hits / len(numbers), 4) if numbers else None,
        "date_fidelity": round(date_hits / len(dates), 4) if dates else None,
        "n_numbers": len(numbers),
        "n_dates": len(dates),
    }
