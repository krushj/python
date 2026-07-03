"""Text normalisation shared by every fidelity metric.

Keep this deliberately light: collapse whitespace, optionally lowercase, strip
markdown table pipes so a table's *content* is compared, not its formatting.
Modality-agnostic — the same normaliser cleans a PDF dump or a Whisper transcript.
"""
from __future__ import annotations

import re

_WS = re.compile(r"\s+")
_MD_NOISE = re.compile(r"[|>*_`#]+")


def normalize(text: str, *, lower: bool = True, strip_md: bool = True) -> str:
    if not text:
        return ""
    if strip_md:
        text = _MD_NOISE.sub(" ", text)
    text = _WS.sub(" ", text).strip()
    return text.lower() if lower else text
