"""Content-fidelity metrics: CER/WER (jiwer) + normalized edit distance and
content-preservation ratio (rapidfuzz).

All functions take (reference, hypothesis) and return floats, or None when there
is no reference to score against. They only see strings — so they work identically
for a PDF body, an Excel flatten, or an audio transcript.
"""
from __future__ import annotations

from metrics.normalize import normalize


def cer(reference: str | None, hypothesis: str) -> float | None:
    """Character Error Rate (0 = perfect). Lower is better."""
    if not reference:
        return None
    import jiwer

    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return None
    return float(jiwer.cer(ref, hyp))


def wer(reference: str | None, hypothesis: str) -> float | None:
    """Word Error Rate (0 = perfect). Lower is better. Reused verbatim for
    audio/video transcript fidelity later — no new metric code."""
    if not reference:
        return None
    import jiwer

    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return None
    return float(jiwer.wer(ref, hyp))


def text_edit_norm(reference: str | None, hypothesis: str) -> float | None:
    """Normalized Levenshtein *distance* in [0,1] via rapidfuzz (0 = identical).
    Feeds the composite score as (1 - text_edit_norm)."""
    if not reference:
        return None
    from rapidfuzz.distance import Levenshtein

    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return None
    return float(Levenshtein.normalized_distance(ref, hyp))


def content_ratio(source: str | None, hypothesis: str) -> float | None:
    """Content-preservation ratio = extracted_chars / source_chars.

    ~1.0 = faithful; <1 = dropped content; >1 = added/duplicated/hallucinated
    boilerplate. `source` is the reference text if present, else the file's own
    native text layer (see dataset.derive_source_text)."""
    if not source:
        return None
    src = normalize(source, strip_md=False)
    hyp = normalize(hypothesis, strip_md=False)
    if not src:
        return None
    return round(len(hyp) / len(src), 4)


def all_fidelity(reference: str | None, source: str | None, hypothesis: str) -> dict:
    """Bundle every fidelity metric. `reference` = labelled ground truth (may be
    None); `source` = best-effort source text for the ratio (ref or native layer)."""
    return {
        "cer": cer(reference, hypothesis),
        "wer": wer(reference, hypothesis),
        "text_edit_norm": text_edit_norm(reference, hypothesis),
        "content_ratio": content_ratio(source or reference, hypothesis),
    }
