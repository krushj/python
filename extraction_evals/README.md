# Extraction-quality eval harness

Compare document extractors on real files and get a scorecard that picks a winner
on **quality, cost, and data-residency**. The eval core is **modality-agnostic**:
new extractors and new modalities (audio, video, images) plug in without touching
the metrics layer.

```
extraction_evals/
├── main.py                 # CLI entry point / orchestrator
├── config.py               # pricing, residency, judge determinism, buckets
├── make_samples.py         # generate demo files + ground truth into ./files
├── requirements.txt        # pinned versions (Python 3.14 verified)
├── files/                  # <-- drop your input files here (+ optional ground truth)
├── results/                # one dir per run: results.jsonl + scorecard + manifest
├── extractors/             # thin adapters, all returning the SAME contract
│   ├── base.py             #   Extractor ABC + ExtractionResult contract
│   ├── docling_extractor.py
│   ├── unstructured_extractor.py
│   ├── llamaparse_extractor.py
│   └── textract_extractor.py
├── metrics/                # each metric only sees the contract (never the extractor)
│   ├── fidelity.py         #   CER/WER (jiwer) + edit distance / content ratio (rapidfuzz)
│   ├── tables.py           #   TEDS (apted + lxml)
│   ├── structure.py        #   element/table/image counts + dropped-content check
│   ├── semantic.py         #   DeepEval G-Eval LLM judge
│   └── structured_data.py  #   row/col coverage + number/date fidelity
└── harness/
    ├── registry.py         # pluggable extractor registry
    ├── dataset.py          # discovery, difficulty buckets, ground truth, source text
    ├── runner.py           # extract + time + cost + score
    ├── scorecard.py        # aggregate + composite + recommendation
    └── runlog.py           # reproducibility manifest + JSONL
```

## The one contract (why new modalities are free)

Every extractor — a PDF parser, an Excel flattener, a Whisper transcriber, a video
keyframe captioner — returns the exact same shape:

```python
ExtractionResult(
    text     = "full document as markdown/plain text",
    segments = [Segment(text, locator, metadata), ...],  # locator = page:3 | sheet:X!A1 | t=00:01:23 | frame:42
    metadata = {"n_pages", "tables": [html...], "n_images", "modality", ...},
    status   = "ok" | "partial" | "failed",
)
```

The metrics layer consumes only this contract, so adding an `AudioExtractor`
(faster-whisper) means: write one adapter, `@register` it — `jiwer` WER scores the
transcript and DeepEval scores caption quality with **no new metric code**.

## Install

```bash
pip install -r extraction_evals/requirements.txt
```

Credentials (via environment or `.env` at the repo root):

- `OPENAI_API_KEY` — DeepEval G-Eval judge (semantic score)
- `LLAMA_CLOUD_API_KEY` — LlamaParse
- AWS creds (`AWS_PROFILE` / env / role) + `AWS_REGION` — Textract

## Run

```bash
python extraction_evals/make_samples.py          # optional: demo files into ./files
python extraction_evals/main.py --list           # show extractors + availability
python extraction_evals/main.py                   # run all available extractors
python extraction_evals/main.py --extractors docling
python extraction_evals/main.py --no-semantic     # skip the LLM judge
python extraction_evals/main.py --pseudo-ref on   # force consensus reference
```

## Ground truth (optional sidecars, per file)

| sidecar               | feeds                                                      |
| --------------------- | ---------------------------------------------------------- |
| `<name>.gt.md/.txt` | CER, WER, edit distance, semantic                          |
| `<name>.gt.html`    | TEDS (one`<table>` per reference table)                  |
| `<name>.gt.json`    | `{text, tables, n_tables, n_images, n_segments, bucket}` |
| `<name>.meta.json`  | `{bucket}` override only                                 |

No ground truth? The harness runs **operational + structure + content-ratio +
semantic-vs-native-text** metrics, and — with `--pseudo-ref` — builds a
**leave-one-out cross-extractor consensus** reference so CER/WER/TEDS still produce
fair *comparative* numbers across extractors without labels.

## Metrics & composite

| column        | source                                                               |
| ------------- | -------------------------------------------------------------------- |
| CER / WER     | `jiwer`                                                            |
| TEDS          | `apted` + `lxml` (OmniDocBench/PubTabNet algorithm)              |
| content_ratio | `rapidfuzz` — extracted_chars / source_chars                      |
| DeepEval      | G-Eval faithfulness+completeness, judge fixed + averaged over 3 runs |
| latency_ms    | single warmed sample per doc (indicative; network tools include RTT)  |
| $/page        | `config.PRICING` (0 for Docling)                                   |
| residency     | `config.RESIDENCY` (in-tenant vs external-saas)                    |

**Composite** (OmniDocBench style, over the components applicable to each file):

```
composite = ((1 - text_edit_norm) + TEDS + semantic_score) / n_applicable
```

reported overall and **per difficulty bucket** (`clean_digital_pdf`,
`table_heavy_pdf`, `scanned_pdf`, `structured`, `document`, …). The applicable
component set is fixed **per file**, so every extractor is scored on the same
denominator; a component that is applicable but which an extractor produced nothing
for scores **0**, not "absent" (dropping tables lowers the score, it doesn't hide it).

**Two guards the ranking treats as first-class:**

- **Coverage gate** — an extractor must successfully process ≥ `config.MIN_COVERAGE`
  (default 0.80) of the corpus to be *eligible to win*. A tool that crashes on most
  files cannot be recommended, however well it scored on the few it handled. The
  `ok/N` column and a `‼` flag surface this; sub-gate tools are excluded with a reason.
- **Reference basis** — scores are *absolute accuracy* only when compared to real
  ground truth. Without labels, CER/WER/TEDS are computed against a consensus /
  native-text baseline, which measures **agreement, not accuracy**. The scorecard
  says so loudly, and the recommendation switches to an explicit **COMPARATIVE**
  verdict that does **not** apply the quality bar.

**Recommendation logic:** among coverage-eligible extractors — if ground truth
exists and Docling clears `QUALITY_BAR`, take it (zero cost, in-tenant); else the
cheapest option clearing the bar, in-tenant preferred on ties. With no ground truth,
report the comparative leader and ask for labels. With no eligible extractor, refuse
to recommend and point at the failures.

## Reproducibility

Every run writes `results/run_<timestamp>/`:

- `results.jsonl` — one record per (file × extractor) with all raw metrics
- `scorecard.json` / `scorecard.txt` — the aggregate
- `manifest.json` — pinned library versions, Python/platform, config, options

The LLM judge is pinned (`config.JUDGE_MODEL`, `JUDGE_TEMPERATURE=0`,
`JUDGE_SEED`) and averaged over `JUDGE_RUNS` (default 3) to control variance.

## Adding an extractor (or a modality)

```python
# extractors/mistral_ocr.py
from extractors.base import Extractor, ExtractionResult, Segment
from harness.registry import register

@register
class MistralOCR(Extractor):
    name = "mistral_ocr"
    modalities = {"document", "image"}
    def available(self): ...          # check import + creds
    def _extract(self, file):         # return the contract
        return ExtractionResult(text=..., segments=[...], metadata={...})
```

Add `name` to `config.PRICING` / `config.RESIDENCY`, register the import in
`harness/registry._ensure_imported`, done. For audio/video, set
`modalities = {"audio"}` / `{"video"}` and emit time/frame locators — the runner
routes files by modality and the metrics are unchanged.

## Extractors

| adapter          | kind              | $/page | residency     | notes                                                                                                                                               |
| ---------------- | ----------------- | ------ | ------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| `docling`      | OSS, self-hosted  | 0      | in-tenant     | strong tables (per-page structure model), slower                                                                                                    |
| `unstructured` | OSS, self-hosted  | 0      | in-tenant     | `fast` = pdfminer (very fast, weak tables); `hi_res` for tables (needs `unstructured[pdf]` + poppler/tesseract) via `UNSTRUCTURED_STRATEGY` |
| `llamaparse`   | paid SaaS         | ~0.03  | external-saas | "agentic" mode via v1 REST API over httpx (SDK-free, works on py3.14); needs `LLAMA_CLOUD_API_KEY`                                                 |
| `textract`     | paid API (in AWS) | ~0.015 | in-tenant     | needs AWS creds; sync path = single-page PDF/image                                                                                                  |

## Environment notes

- **Verified on Python 3.14** (torch 2.12.1 wheels available).
- **Docling** default OCR engine (PP-OCRv6) fails to load on this torch/py3.14 build,
  so OCR is **off by default** (fine for digital PDFs). Enable with `DOCLING_OCR=1`.
- **Unstructured** `fast` strategy (default) needs no models or system binaries;
  `hi_res`/`ocr_only` need `poppler` + `tesseract` installed.
- **LlamaParse**: the `llama-cloud-services` SDK can't be imported on Python 3.14
  (it pins `pydantic.v1`, which pydantic disables on 3.14). This adapter therefore
  calls the **LlamaParse v1 REST API directly over httpx** — SDK-free, so it works
  on 3.14. Set `LLAMA_CLOUD_API_KEY` to enable it; tune with `LLAMAPARSE_MODE`
  (default `parse_page_with_agent`), `LLAMA_CLOUD_BASE_URL` (e.g. EU region),
  `LLAMAPARSE_TIMEOUT`.
- **Textract**: sync path handles single-page PDFs and images (bytes, no S3);
  multi-page PDFs need the async S3 path (set `TEXTRACT_S3_BUCKET` to wire it in).
  It bills your AWS account per page.
