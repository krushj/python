"""Structure / coverage metrics: element, table and image counts vs. reference,
plus a dropped-content check. All counts come from the flat contract, so the same
code covers "did we lose a table in a PDF" and (later) "did we drop a scene in a
video keyframe extraction".
"""
from __future__ import annotations

from extractors.base import ExtractionResult


def _ratio(got: int, ref: int | None):
    if not ref:  # None or 0 reference -> nothing to cover against
        return None
    return round(min(got, ref) / ref, 4)


def structure_metrics(result: ExtractionResult, reference: dict | None) -> dict:
    """`reference` (optional) may carry expected counts: n_tables, n_images,
    n_segments. Coverage = min(got, ref)/ref in [0,1]; <1 flags dropped content."""
    ref = reference or {}
    got_tables, got_images, got_segs = result.n_tables, result.n_images, len(result.segments)

    table_cov = _ratio(got_tables, ref.get("n_tables"))
    image_cov = _ratio(got_images, ref.get("n_images"))
    seg_cov = _ratio(got_segs, ref.get("n_segments"))

    dropped = []
    if table_cov is not None and table_cov < 1.0:
        dropped.append(f"tables {got_tables}/{ref.get('n_tables')}")
    if image_cov is not None and image_cov < 1.0:
        dropped.append(f"images {got_images}/{ref.get('n_images')}")

    return {
        "n_tables": got_tables,
        "n_images": got_images,
        "n_segments": got_segs,
        "table_coverage": table_cov,
        "image_coverage": image_cov,
        "segment_coverage": seg_cov,
        "dropped_content": dropped or None,
    }
