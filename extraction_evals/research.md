# Extraction Stage — Research, Benchmark & Decision Guide

*Benchmarked 2026-07-02 with the harness in this folder. All numbers below come from a
real run (`results/run_20260702_172942/`), not vendor marketing.*

## 1. Why this stage decides everything downstream

The **Extraction Stage** ingests raw financial documents (PDF, Excel, HTML, slides,
scans) and converts them into clean, standardized text + tables (Markdown/HTML). It is
the entry point of the semantic-search pipeline:

```
Extraction  →  Chunking  →  Embedding  →  Vector search  →  LLM answer
   ^ you are here
```

If a table cell is misaligned or a number is dropped **here**, every downstream step
inherits broken data → failed retrievals and LLM hallucinations. So the choice of
extractor is a data-quality decision, not a convenience one — which is why we built a
measured eval instead of trusting feature lists.

---

## 2. What we measured (methodology)

- **Corpus (5 files, stratified):**

| File                     | Type / bucket     | Size   | Pages/sheets | Ground truth            |
| ------------------------ | ----------------- | ------ | ------------ | ----------------------- |
| `sample_report.docx`   | document          | 36 KB  | 1            | ✅ gold (hand-authored) |
| `1177.HK.xlsx`         | structured        | 143 KB | 5 sheets     | ✅ derived from cells   |
| `92316307-….html`     | document          | 457 KB | 10           | ✅ derived from source  |
| `pdf_25859.234830.pdf` | clean_digital_pdf | 1.8 MB | 24           | ⚠ consensus only       |
| `AAPL_Chart.png`       | image             | 202 KB | 1            | ⚠ consensus only       |

- **Metrics (one contract, modality-agnostic):** CER/WER (`jiwer`), normalized edit +
  content ratio (`rapidfuzz`), **TEDS** table similarity (`apted`+`lxml`), **DeepEval
  G-Eval** semantic faithfulness (judge = `gpt-4o-mini`, temp 0, avg of 3 runs), plus
  operational cost/latency/residency.
- **Composite** = mean of applicable `{(1 − text_edit), TEDS, semantic}`, per the
  OmniDocBench style, with a **coverage gate** (a tool must process ≥ 80 % of files to
  be eligible) so a tool that crashes on most files can't "win" on the few it handled.
- **Ground-truth vs consensus:** where a `.gt.*` reference exists the score is *absolute
  accuracy*; where it doesn't, the harness falls back to *cross-extractor consensus*,
  which measures **agreement, not accuracy** (see §4 caveats).

---

## 3. Benchmark results (measured, judged)

| Extractor                      | ok/N | CER↓           | WER↓           | TEDS↑          | DeepEval↑      | latency | $/page | residency  | **composite↑** |
| ------------------------------ | ---- | --------------- | --------------- | --------------- | --------------- | ------- | ------ | ---------- | --------------------- |
| **unstructured** (fast)  | 4/5  | **0.131** | **0.224** | 0.263           | **0.766** | 1.3 s   | $0     | in-tenant  | 0.632\*         |
| **llamaparse_fast**      | 4/5  | ⚠3.73          | ⚠3.53          | **0.664** | 0.708           | 3.2 s   | $0.009 | ext/SaaS¹ | 0.583                 |
| **llamaparse** (agentic) | 5/5  | ⚠2.87          | ⚠2.81          | 0.533           | 0.692           | 3.4 s   | $0.030 | ext/SaaS¹ | 0.568                 |
| **unstructured_hires**   | 5/5  | 0.290           | 0.362           | 0.232           | 0.657           | 20.6 s  | $0     | in-tenant  | 0.533                 |
| **docling_visual**       | 5/5  | 0.653           | 0.687           | 0.186           | 0.525           | 25.3 s  | $0²   | ext²      | 0.417                 |
| **docling**              | 5/5  | 0.481           | 0.446           | 0.186           | 0.484           | 11.9 s  | $0     | in-tenant  | 0.403                 |

¹ LlamaParse residency is **SaaS by default but can be self-hosted** — see §5.
² `docling_visual` = Docling + an LLM captioning each figure; residency/cost depend on
the vision model (external if OpenAI, in-tenant if on-prem — see §6).
\* **Not a medal.** This is the *mixed* composite; `unstructured` only tops it because of
the consensus artifact on the no-GT PDF (§4). On **ground-truth files only, LlamaParse
leads**. Sample size is **n=5 (GT on 3 files)** — treat all gaps as provisional.

**Cost note:** `llamaparse_fast` = the **balanced** tier (`parse_page_with_llm`, **$0.009**);
`llamaparse` = **agentic** (`parse_page_with_agent`, **$0.030**). The cheapest no-LLM tier
(~$0.003) was **not** benchmarked. §5 and §7 use exactly these numbers.

**By difficulty bucket (composite):**

| Extractor          | clean_digital_pdf | document (docx+html) | structured (xlsx) | image (chart)       |
| ------------------ | ----------------- | -------------------- | ----------------- | ------------------- |
| docling            | 0.586             | 0.519                | 0.336             | 0.052               |
| docling_visual     | 0.553             | 0.516                | 0.333             | 0.164               |
| llamaparse         | 0.549             | **0.764**      | 0.616             | 0.148               |
| llamaparse_fast    | — (timeout)      | 0.733                | **0.623**   | **0.246**     |
| unstructured       | 0.524             | **0.764**      | 0.477             | — (can't read img) |
| unstructured_hires | **0.592**   | 0.762                | 0.475             | 0.076               |

**Per-file winner:** docx → LlamaParse (0.985) · xlsx → LlamaParse_fast · html → Unstructured_hires · PDF → Unstructured_hires · chart → (unreliable, no GT).

---

## 4. How to read these numbers (honest caveats)

1. **CER > 1 for LlamaParse is a scoring artifact, not bad extraction.** On the no-GT
   24-page PDF the "reference" is the *consensus* of the other tools; LlamaParse produced
   more (correct) text than its peers, so the edit-distance ratio inflates. On
   ground-truth files LlamaParse is excellent (docx 0.985, best on xlsx).
2. **The image row is essentially noise.** There is no ground truth for `AAPL_Chart.png`,
   so image scores (0.05–0.25) reflect agreement, not caption quality. Only
   `docling_visual` produced *real* figure content (a correct chart summary) — the metric
   just can't credit it without an image reference.
3. **`docling_visual` looks "worse" for a good reason:** it *adds* figure summaries that
   aren't in the text-only ground truth, so CER penalizes it for capturing **more**.
4. **Coverage gaps:** `unstructured` (fast) **cannot read image files** (use `hi_res`);
   `llamaparse_fast` hit a one-off network timeout on the 1.8 MB PDF.
5. **Docling vs Unstructured is not callable at n=5.** On the 3 GT files Unstructured
   edges Docling on text (and Docling's DeepEval is lowest, 0.484, because its verbose
   markdown diverges from plain-text GT) — but that's **n=3** and format-sensitive. The
   OSS choice is **provisional** (§8), not decided by this study.
6. **The chart read is unverified.** The `AAPL_Chart.png` output ($294.38 etc.) is
   plausible but has **no image ground truth** to check against.

**Net, trustworthy read:** the one clear quality verdict is **tables → LlamaParse**
(TEDS 0.53–0.66 vs OSS ≈0.19–0.26). **Docling vs Unstructured is a wash at this sample
size**; Docling's genuine edge is **determinism** (rule-based, reproducible), not table
accuracy.

---

## 5. Choosing LlamaIndex/LlamaParse: SaaS vs On-Premise

LlamaParse can run **as a hosted SaaS** *or* **self-hosted (enterprise VPC / on-prem)**.
This is the single biggest lever on the decision, because it moves residency and cost.

| Factor                | LlamaParse**SaaS**                                              | LlamaParse**Self-hosted / VPC**                                               |
| --------------------- | --------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| **Residency**   | Data leaves tenant (external)                                         | **In-tenant** (your cloud/DC)                                                 |
| **Cost model**  | Pay-per-page: ~$0.003 (fast, **not run**) / **$0.009 (balanced)** / **$0.030 (agentic)** | **Enterprise license + your GPU/infra + ops** (flat/negotiated, not per-page) |
| **Setup / ops** | Zero — just an API key                                               | You run & maintain their stack (GPUs, upgrades, scaling)                            |
| **Quality**     | Best-in-class (agentic tier)                                          | Same models, in your walls                                                          |
| **Scaling**     | Their parallel cloud                                                  | Bounded by your GPUs                                                                |
| **Best when**   | Non-sensitive data, spiky volume, no ops team                         | Sensitive/regulated data, steady high volume, have MLOps                            |

**Cost intuition (illustrative, verify with your rates):**

- SaaS agentic on **10 k pages/mo** ≈ 10 000 × $0.03 = **~$300/mo**, zero ops.
- SaaS agentic on **1 M pages/mo** ≈ **~$30 k/mo** — at this scale self-hosting (fixed
  license + a few GPUs) usually wins on unit cost *and* fixes residency.
- Self-hosted = **license + ~1–4 GPUs + engineer time**; economical only at steady scale.

> ⚠ Confirm exact self-hosted terms/components with LlamaIndex — deployment tiers,
> which models are included, and GPU requirements vary by contract. Don't assume it's
> free or turnkey.

**In the harness this is a config flip, not a code change** — residency/cost are
env-driven, so you can model the self-hosted scenario and let the recommendation
recompute (it prefers in-tenant on ties):

```bash
LLAMAPARSE_RESIDENCY=in-tenant  LLAMAPARSE_COST_PER_PAGE=<amortized>  python extraction_evals/main.py ...
```

---

## 6. Extending Docling & Unstructured for image / visual understanding

Neither Docling's default nor Unstructured's `fast` mode *describes* charts/figures —
they extract text and tables. The robust pattern is to **decouple image understanding
into its own stage** driven by a **swappable, on-prem vision model**, so it works with
any parser and keeps data in-tenant. Three stages:

1. **Acquire** figure images *independently of the parser* — `pypdfium2` (already
   installed) renders pages and extracts embedded images, so you're not limited by
   whether the library "supports" images.
2. **Understand** — send each crop to a **pluggable vision model** (your on-prem VLM via
   an OpenAI-compatible `base_url`, or OpenAI for validation) → caption + chart data.
3. **Index** — embed the descriptions (and/or CLIP image embeddings) → **semantic search
   over figures** ("show me the revenue chart / any proof / any diagram").

Each figure becomes a `Segment(type="picture", text=<description>)` in the same contract,
so DeepEval scores caption quality **with no new metric code**.

| Approach                                          | How images are obtained                 | Who "reads" the image                                                     | Residency           | Cost        | Control                       | Portable across parsers |
| ------------------------------------------------- | --------------------------------------- | ------------------------------------------------------------------------- | ------------------- | ----------- | ----------------------------- | ----------------------- |
| **LlamaParse built-in (SaaS)**              | Its agentic parser                      | LlamaParse's model                                                        | External            | Per-page    | Low (fixed)                   | ❌ LlamaParse only      |
| **LlamaParse built-in (self-hosted)**       | Its agentic parser                      | LlamaParse's model                                                        | In-tenant           | License+GPU | Low                           | ❌ LlamaParse only      |
| **Docling + on-prem VLM** *(recommended)* | `pypdfium2`/Docling crops             | **Your** VLM (Qwen2-VL, Llama-3.2-Vision, InternVL via vLLM/Ollama) | **In-tenant** | Your GPU    | **Full** (prompt→JSON) | ✅ any parser           |
| **Unstructured `hi_res` + on-prem VLM**   | `extract_image_block_types=["Image"]` | **Your** VLM                                                        | **In-tenant** | Your GPU    | **Full**                | ✅ any parser           |
| **Docling built-in VLM pipeline**           | Docling                                 | SmolDocling / Granite-Vision (local)                                      | In-tenant           | Your GPU    | Medium                        | ❌ Docling only         |
| **`docling_visual` (this repo, today)**   | Docling crops                           | `gpt-4o-mini` vision                                                    | External*           | ~$/image    | Full (prompt)                 | ⚠ Docling-tied         |

\*swap the vision backend to your on-prem endpoint → becomes in-tenant.

**Proven mechanically (not on quality):** `docling_visual` runs this flow end-to-end — on
`AAPL_Chart.png` it returned a coherent read (axes, latest price $294.38, high/low, volume,
trend). This is **plausible but unverified** — no image ground truth exists yet, so it
validates the **plumbing**, not accuracy. Swapping `gpt-4o-mini` for your on-prem VLM
(a `base_url` change) makes the whole path in-tenant.

---

## 7. Total cost of ownership (all options)

| Option                               | License           | Per-page       | Infra                             | Residency | Ops burden |
| ------------------------------------ | ----------------- | -------------- | --------------------------------- | --------- | ---------- |
| **Docling**                    | Free (MIT)        | $0             | CPU (GPU optional)                | In-tenant | Low        |
| **Unstructured OSS (fast)**    | Free (Apache-2.0) | $0             | CPU                               | In-tenant | Low        |
| **Unstructured OSS (hi_res)**  | Free              | $0             | **GPU + poppler/tesseract** | In-tenant | Medium     |
| **LlamaParse SaaS**            | —                | $0.009 balanced / $0.030 agentic (fast $0.003 not run) | None      | External  | None       |
| **LlamaParse self-hosted**     | Enterprise        | (flat)         | GPUs                              | In-tenant | High       |
| **+ on-prem VLM for images**   | Free (OSS models) | $0             | GPU                               | In-tenant | Medium     |
| **+ OpenAI vision for images** | —                | ~$/image       | None                              | External  | Low        |

---

## 8. Recommendation — and why this architecture is better

For **sensitive financial data + semantic search**, the winning design is:

> **OSS parser in-tenant (Unstructured for text/speed, or Docling for determinism) +
> a decoupled, on-prem vision model for figures** — with LlamaParse (self-hosted) held
> as the premium option where its measured **table** edge justifies the license/ops cost.

**Why this is better than picking one bundled library:**

1. **Residency by construction.** Text and images both stay in-tenant — no financial data
   leaves your walls, air-gappable. (LlamaParse SaaS can't offer this; self-hosted can,
   at license+ops cost.)
2. **No lock-in, fully swappable.** Parser and vision model are independent, pluggable
   components — swap Docling↔Unstructured, or your VLM↔another, without touching the
   pipeline or the metrics.
3. **Cost control.** Zero per-page fees on the OSS path; you pay compute you already own.
4. **Control over output.** Your prompt/schema (e.g., chart → JSON series), your model,
   your latency budget — impossible with a fixed SaaS parser.
5. **It's measurable.** Every choice — parser, mode, vision model, SaaS vs on-prem — is a
   row in this eval, scored on the same contract. Decisions are made on **numbers on your
   documents**, not vendor claims. That is the real deliverable: not "we picked Docling,"
   but "we can prove, per document type, which tool wins and at what cost."

**Confidence-tagged calls:**

- ✅ **Tables → LlamaParse** (agentic, or the balanced tier at ⅓ the cost for near-parity
  here). The one clear quality verdict; survives the GT-only view.
- ✅ **Decoupled on-prem VLM image stage** + **in-tenant residency** — durable regardless
  of the numbers.
- 🟡 **OSS default (Docling vs Unstructured) is provisional — not decided by this study**
  (n=5). If forced today: Unstructured is marginally ahead on text and far faster; Docling
  wins on determinism. **Re-run on a bigger corpus before committing.**
- 🟡 **Tables, in-tenant/OSS-only:** no OSS option is strong yet (best OSS TEDS ≈ 0.26 vs
  LlamaParse 0.53–0.66) — a gap, **not** a Docling strength. (Correcting the earlier
  "Docling for tables" line: our own TEDS puts Docling lowest at 0.186.)
- ⛔ **Best image/figure extractor: not answerable yet** — needs image ground truth.

**To close it:** bigger corpus (≫5 files), **image ground truth**, and scoring **on GT
files only** as the default headline — then promote the OSS default from provisional to
decided.
