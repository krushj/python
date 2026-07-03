"""Semantic quality via DeepEval's G-Eval LLM-judge.

Criterion: "does the extracted text faithfully and completely represent the
source?" The judge model + temperature are fixed and we average over N runs to
control variance (per the plan's determinism constraint). Returns None when there
is no source to judge against or no OPENAI_API_KEY.

Reused unchanged for caption/transcript quality when audio/video are added — the
judge only ever sees `source` and `actual_output` strings.
"""
from __future__ import annotations

import os
import statistics

# keep DeepEval offline/quiet: no telemetry, no cloud upload
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
os.environ.setdefault("ERROR_REPORTING", "NO")
os.environ.setdefault("DEEPEVAL_UPDATE_WARNING_OPT_OUT", "YES")

_CRITERIA = (
    "Given a SOURCE document (INPUT) and its machine-EXTRACTED text (ACTUAL_OUTPUT), "
    "judge whether the extraction faithfully and completely represents the source. "
    "Reward: all headings, paragraphs, list items, and table cell values preserved "
    "with correct reading order and no invented content. "
    "Penalise: dropped sections, garbled or hallucinated text, merged/scrambled "
    "tables, and missing numbers or dates."
)

_MAX_CHARS = int(os.getenv("EXTRACT_JUDGE_MAX_CHARS", "12000"))


def semantic_score(
    source: str | None,
    hypothesis: str,
    *,
    model: str,
    runs: int = 3,
    temperature: float = 0.0,
    seed: int | None = None,
) -> dict | None:
    """Average G-Eval score in [0,1] over `runs`, with the spread reported."""
    if not source or not hypothesis.strip():
        return None
    if not os.getenv("OPENAI_API_KEY"):
        return {"score": None, "reason": "OPENAI_API_KEY not set", "runs": 0}

    try:
        from deepeval.metrics import GEval
        from deepeval.test_case import LLMTestCase, LLMTestCaseParams
    except Exception as e:  # noqa: BLE001
        return {"score": None, "reason": f"deepeval import failed: {e}", "runs": 0}

    judge = _make_model(model, temperature, seed)
    src = source[:_MAX_CHARS]
    hyp = hypothesis[:_MAX_CHARS]

    scores: list[float] = []
    reasons: list[str] = []
    for _ in range(max(1, runs)):
        try:
            metric = GEval(
                name="Extraction Faithfulness",
                criteria=_CRITERIA,
                evaluation_params=[
                    LLMTestCaseParams.INPUT,
                    LLMTestCaseParams.ACTUAL_OUTPUT,
                ],
                model=judge,
            )
            tc = LLMTestCase(input=src, actual_output=hyp)
            metric.measure(tc)
            if metric.score is not None:
                scores.append(float(metric.score))
                if metric.reason:
                    reasons.append(metric.reason)
        except Exception as e:  # noqa: BLE001
            reasons.append(f"run error: {type(e).__name__}: {e}")

    if not scores:
        return {"score": None, "reason": "; ".join(reasons) or "no score produced", "runs": 0}

    return {
        "score": round(statistics.mean(scores), 4),
        "stdev": round(statistics.pstdev(scores), 4) if len(scores) > 1 else 0.0,
        "runs": len(scores),
        "reason": reasons[-1] if reasons else "",
        "truncated": len(source) > _MAX_CHARS or len(hypothesis) > _MAX_CHARS,
    }


def _make_model(model: str, temperature: float, seed: int | None):
    """Build a temperature-pinned judge; fall back to the plain model string."""
    try:
        from deepeval.models import GPTModel

        kwargs = {"model": model, "temperature": temperature}
        try:
            return GPTModel(**kwargs)
        except TypeError:
            return GPTModel(model=model)
    except Exception:  # noqa: BLE001
        return model
