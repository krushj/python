# Vectorization & Indexing — Architecture (RMS Notes, EDS)

*Companion to `research.md` (the extraction/parser bakeoff). This document covers the
next stage: turning extracted content into a searchable, **entitlement-safe** index.
It is written to slot into the existing EDS ADR set — it does not re-decide what those
already decided; it fills the vectorization + indexing layer and wires the parser
bakeoff into it.*

Aligned to: `ADR-RMS-Notes-Vectorization`, `MCP+Elasticsearch Architecture Reference`,
`Decision Guide`, `Evaluation Framework`, and the ADR feedback (phased delivery).

---

## 0. Where this fits (and what is already decided)

The ADR is a **phased** program. This doc respects that sequencing:

| Phase | What it is | This stage's role | Instrument |
|-------|-----------|-------------------|-----------|
| **A** | Hybrid search over existing `searchDescriptionArray` chunks | Embed + index pre-chunked text; prove hybrid **before** any parser work | (no parser needed) |
| **B** | Rich parse of S3 note HTML + attachments + images | Feed richer chunks into the same index | **`extraction_evals/` = this bakeoff** |
| **C** | Multimodal image/table/chart retrieval | Add figure/table chunks (see `research.md` image stage) | `extraction_evals` +images |
| **D** | MCP progressive disclosure + DLS/FLS + PII/MNPI hardening | The governance layer (§6) | — |

**Decisions inherited (not re-opened here):**
- **Storage split:** Postgres is canonical (chunk text, provenance, versioning, audit); ES/OpenSearch is the *serving* index (BM25 + vector + filters + DLS). **No production pgvector/HNSW in Postgres.** (Decision Guide §3 / ADR feedback #3.)
- **Fusion:** **Linear retriever, BM25-dominant 0.7/0.3**, RRF demoted to fallback. (Decision Guide §3.1 — financial exact-match score magnitude must survive.)
- **Authorization:** **DLS/FLS at the engine level**, never app-side. `isPrivate/allowedUsers` enforced at **every** tier. (Architecture Ref §5.2, §4.1.3.)
- **Context:** **4-tier progressive disclosure**; `searchDescriptionArray` feeds Tiers 2/3. (Architecture Ref §4.1.)
- **Fast path:** `searchDescriptionArray` (pre-chunked, in Postgres `notes`) is the Phase-A embedding input — no new chunking pipeline required to start. (Decision Guide §6.4.)

> The single most important reframing from the feedback: **do Phase A first on
> existing chunks; do not lead with the parser/OCR/multimodal pipeline.** The
> `extraction_evals` bakeoff is Phase B — it earns its way in only after Phase A sets
> a quality baseline.

---

## 1. The two content formats → one indexable unit

You have two shapes of input. Both normalize to the **same chunk contract** so the
metrics/retrieval layers never branch on source.

**(a) Research notes** = JSON body + metadata (Postgres `notes`/`notes_version`) +
HTML body (S3) + arbitrary attachments (S3).
**(b) Attachments/extracted docs** = PDF/xlsx/docx/images → the `extraction_evals`
contract (`text`, `segments[{text,locator,metadata}]`, `tables[html]`, `status`).

Normalization by phase:

| Source part | Phase | How it becomes chunks |
|-------------|-------|-----------------------|
| `searchDescriptionArray` (pre-chunked) | **A** | Embed each chunk as-is; metadata from `notes` row |
| Note metadata (`tickers`, `factsetIds`, `aiTickers`, `tags`, `publishDate`, `analyst`, `rating`, `isPrivate`, `allowedUsers`) | A | Indexed as keyword/date filter fields (not embedded) |
| S3 note **HTML body** | **B** | Parser bakeoff → structure-aware chunks (custom RMS HTML normalizer or Docling) |
| **Attachments** (PDF/xlsx/docx) | B | `extraction_evals` adapters → `segments` → chunks |
| **Embedded images / charts** | **C** | `docling_visual` (crop → on-prem VLM caption) → picture chunks |
| **Tables** (any source) | B/C | 3-form representation (§3.3) |

Every chunk carries provenance so any hit maps back to *note → element/section →
attachment page → extraction method* (ADR §3 provenance schema).

---

## 2. Vectorization (high level)

Vectorization is a **bakeoff, not a pre-selection** (ADR feedback #10/#11). Keep it
high-level: the harness decides, the eval gates it.

### 2.1 What to embed
- **Phase A:** `searchDescriptionArray` chunks + `searchDescription`.
- **Phase B+:** structure-aware chunks from parsed HTML/attachments.
- **Never embed** raw numbers as the only representation — dense vectors blur `2%` vs
  `20%` (Architecture Ref §3.4). Numbers live in BM25 + structured table fields.

### 2.2 Retrieval representation — benchmark the full ladder
Per ADR feedback #11, candidates must include: **BM25-only → dense-only → sparse-only
(ELSER) → BM25+dense → BM25+sparse → BM25+sparse+dense**, plus the **existing AI-search
Lambda baseline** (it defines the quality floor; don't replace it until beaten).

### 2.3 Embedding model candidates (decide by eval, not by brand)
| Model | Type | Residency | Why consider |
|-------|------|-----------|--------------|
| **ELSER v2** | learned sparse | ES-native, no API | strong on domain terms; no external call |
| **Voyage Finance-2** | dense | API | finance fine-tuned; ticker/number handling |
| **Cohere embed-v3** | dense | API | multilingual (HK/CN notes, e.g. `1177.HK`) |
| **E5 / BGE-large / bge-m3** | dense | **self-hosted (in-tenant)** | zero API cost; bge-m3 gives dense+sparse |
| **Titan v2** | dense | AWS-native | stays in AWS account |
| **AI-search Lambda** | reranker (baseline) | current | the floor to beat |

Selection criteria (Architecture Ref §3.6.2): **ticker/CUSIP handling, numerical
precision, domain terminology (bullish≠bearish), multi-doc disambiguation**, scored on
**real `searchDescriptionArray` chunk sizes** — not synthetic 100-word inputs.

### 2.4 Chunking (structure-aware) + contextual retrieval
- Default: **recursive / structure-aware**, 400–800 tokens, 10–20% overlap, section
  boundaries respected; **parent-child** (retrieve small, return parent). (Architecture
  Ref §4.3; feedback #17.)
- **Contextual retrieval** (Anthropic): prepend a 50–100 token context prefix per chunk
  before embedding — 35% → 49% → 67% failure reduction stacked with BM25 + rerank.
  Reserve for high-stakes sections (thesis, ratings, valuation).
- **Phase A shortcut:** `searchDescriptionArray` is already chunked — validate its chunk
  sizes fit the model's token limit; only re-split oversized chunks.

### 2.5 Tables are first-class (financial notes live and die here)
Store every table in **three forms** (feedback #17; Eval Framework §2.4):
1. **Structured JSON** — `table_id`, row/col/cell coords (exact lookup + numerical checks)
2. **Markdown/linearized** — for BM25 exact-number matching
3. **Row-as-sentence / caption-enriched** — for dense embeddings
Never split a table across chunks without parent-child linkage; never split mid-cell.
This is exactly what `extraction_evals` TEDS + `structured_data` metrics score in Phase B.

---

## 3. Indexing & storage

### 3.1 Topology (inherited)
```
Ingestion ─┬─▶ Postgres (canonical)         chunk text · full provenance · versioning · audit
           │                                 (NO vector index in MVP)
           └─▶ ES / OpenSearch (serving)     BM25 · vector(s) · filter fields · DLS/FLS · snippets
Query    ──▶ OS/ES hybrid (chunk_ids+scores) ──▶ Postgres batch-hydrate provenance
```
Write path: **outbox OR synchronous dual-write + DLQ**, reconciliation either way;
failure semantics explicit (what if Postgres commits but the index write fails?).
(ADR feedback #3; ADR §5 "dual-store" mitigation.)

### 3.2 Index shape (parallel `notes-hybrid`, alias-fronted)
Follow the **Option B** migration: build a parallel `notes-hybrid` index from
`searchDescriptionArray`, shadow-query, cut `getSearchJSONV2` over, keep old index 30
days. All clients query the **alias** `rms-search-current`, never a physical index.
(Architecture Ref §2.5.5; feedback #25.)

Serving-index fields (map your existing `notes` columns straight through):
- **searchable:** `content` (BM25), `content.semantic` / `embedding` (vector), `sparse_vector` (ELSER)
- **filters (keyword/date):** `tickers`, `aiTickers`, `factsetIds`, `tags`, `analyst`, `rating`, `publishDate`, `fund`/`tenant_id`
- **security:** `isPrivate`, `allowedUsers` — used by DLS (§6)
- **minimal `_source`:** `chunk_id`, ids/snippets only — **hydrate the rest from Postgres**

### 3.3 Filtered ANN under DLS is the make-or-break benchmark
Every production vector query carries **mandatory fund/user/private-note filters**.
Post-filtering HNSW returns < k and destroys recall; pre-filtering destroys latency.
**Benchmark filtered ANN, not corpus-wide ANN** (feedback #9). Report filtered vs
unfiltered Recall@10 and p95 **separately**. If OpenSearch filtered kNN degrades under
DLS → that is the concrete trigger to evaluate Elasticsearch **ACORN-1** (filter-aware
graph traversal, ~5× on filtered queries). See §5.

---

## 4. Retrieval

1. **Query routing** classifies intent → weights (Decision Guide §3.1):
   - structured (ticker/analyst/date/number) → **0.8 / 0.2** BM25/semantic
   - mixed (ticker + theme) → **0.7 / 0.3**
   - semantic/thematic → **0.5 / 0.5**
2. **Linear retriever** (score-magnitude-preserving) as default; **RRF** only for
   exploratory or 3+ retriever pipelines, or if the engine lacks native linear fusion.
3. **Two-stage rerank:** hybrid → top 50–100 → **cross-encoder** (Elastic Rerank / Cohere
   Rerank 3) → top 10–20 → progressive disclosure serves top 3–5. (Architecture Ref §3.5.)
4. **Non-content signals** (recency boost, read-count, analyst track record, consensus
   divergence) — feature-flagged, auditable, and **never allowed to overpower exact
   ticker/date matches** (feedback #26).

---

## 5. OpenSearch vs Elasticsearch — the decision gate (resolved)

This is **not neutral** (feedback #2). The target retrieval architecture leans on
features that differ across engines: native **linear retriever**, **ELSER** sparse,
**ACORN-1** filtered ANN under DLS, and **BBQ/int8** quantization.

| Factor | Amazon OpenSearch (current) | Elasticsearch 9.x |
|--------|-----------------------------|-------------------|
| Already deployed at EDS | ✅ (notes index) | ✗ (migration) |
| **DLS/FLS + field masking** | ✅ **free** (security plugin) | ⚠ **paid** (Platinum) |
| Native **linear fusion** | ⚠ hybrid via normalization processor (verify parity) | ✅ linear retriever |
| **ELSER** learned sparse | ✗ (use own sparse/model) | ✅ native |
| **Filtered ANN under DLS** | ⚠ benchmark required (§3.3) | ✅ **ACORN-1** |
| **Quantization** at scale | int8/PQ | ✅ BBQ/DiskBBQ (future scale) |
| Cost posture | lower (OSS + free DLS) | license + ops |

**Recommendation (staged):**
- **Phase A/B → stay on Amazon OpenSearch.** Minimize operational change; you get
  **free DLS/FLS/field-masking**, which directly serves the financial-data governance
  requirement below. **Document explicitly** whether OpenSearch's hybrid can reproduce
  BM25-dominant *linear* fusion; if not, ship **app-side normalized linear fusion** (not
  RRF) as the interim, and label it as such.
- **Gate to Elasticsearch 9.x** *if and only if* the eval shows a material need for
  **ACORN-style filtered ANN under DLS** (the §3.3 benchmark fails), **ELSER**, native
  linear retriever, or vector quantization at scale. Re-evaluate at Phase C/D.

Bottom line: **OpenSearch now (cost + free DLS + already-running); Elasticsearch 9.x
later, gated on the filtered-ANN-under-DLS benchmark.**

---

## 6. "This is financial data — I can't just give what's coming" (governance)

This is the core requirement, and it maps to five hard controls. Retrieval must be
**entitlement-aware at the engine**, and disclosure must be **tiered and audited**. Never
post-filter the LLM's output — filter at the index.

1. **Engine-level DLS/FLS (not app filtering).** Templated queries append non-bypassable
   fund/tenant/user filters at the Lucene level; even a perfect prompt injection can't
   escape it. Map `tenant_id`/`fund`, `owner`, `visibility` as keyword fields; custom
   routing by tenant. **FLS** hides `internal_analyst_commentary`, `raw_embedding`,
   `*.inference_results`, `client_annotations` from LLM-facing roles. *Every field used in
   a DLS query must remain FLS-visible or DLS silently breaks.* (Architecture Ref §5.2.)
2. **Per-note `isPrivate`/`allowedUsers` at ALL tiers.** Today it's checked only at Tier 4
   (`getValue`) — a **current gap**: private notes leak into Tier-1 search snippets. Move
   the check into the DLS query so private notes are invisible at the engine for
   unauthorized users. (Decision Guide §2.5; feedback #6.)
3. **Progressive disclosure = a security boundary, not just token economics.**
   search → summary → section → full. Tiers 1–3 = `notes:search`; **Tier 4 = `notes:read`
   with step-up auth (401/403 + WWW-Authenticate)**. A rogue agent can only exfiltrate
   metadata. Implement Tier 4 as **both** a Resource *and* a `notes.get_full` Tool (Claude
   API is Tools-only). (Architecture Ref §4.1, §4.1.1.)
4. **PII/MNPI gateway before any external LLM.** Presidio/regex/NER (rule-based, not
   LLM-based on the security path) with custom recognizers for **MNPI tags, client names,
   account refs, private-note markers**. Coverage must include OCR output **and
   VLM-generated image captions** (the `docling_visual` path introduces a new egress
   surface — captions can restate MNPI). (Feedback #19; Eval Framework §2.11.)
5. **Embedding security + audit.** Never return/log raw embeddings; segment embedding
   indices by tenant (embeddings are sensitive derivatives — inversion/membership
   inference are real for MNPI). Immutable audit trail per tool invocation (identity,
   tenant, query, generated DSL, result count, scope) → SIEM, 7-yr retention (SOX).

> If you do only one thing here: **make "read full note" strictly harder than "search,"
> enforced by DLS at the engine.** Everything else layers on that.

---

## 7. How `extraction_evals` (Phase B) feeds the index

The bakeoff already produces exactly what indexing needs — the contract *is* the chunk
source, and its metrics *are* the Phase-B acceptance gates.

| Phase-B acceptance criterion (feedback #10/#17) | Where it's covered in `extraction_evals` |
|---|---|
| 100-note HTML / 50+ attachment / 50+ table benchmark | dataset + buckets + `run_eval.sh` |
| Table cell preservation | `metrics/tables.py` (TEDS) + `structured_data` |
| base64 / embedded image extraction | `docling_visual` (crop → VLM) |
| Provenance ID stability | `Segment.locator` (page/sheet/`t=`/frame) + `extractions.jsonl` |
| Parser winner by fidelity/cost/residency | scorecard composite + per-bucket + coverage gate |
| Hybrid parser outcome likely | pluggable adapters (Docling / LlamaParse / Unstructured / custom RMS HTML) |

Flow: **parser winner(s) → `ExtractionResult.segments` → structure-aware chunker (+context
prefix, +table 3-forms) → embed (selected model) → Postgres (canonical) + serving index
(with `isPrivate/allowedUsers` + ticker/date filter fields)**. The parser is chosen by
`research.md`'s measured scorecard, per note-type — likely a **hybrid** (custom RMS HTML
normalizer for note bodies; LlamaParse/Docling for hard PDFs; VLM for figures), exactly as
the ADR feedback predicts.

---

## 8. Sequenced next steps

1. **Phase A (no parser):** build `notes-hybrid` from `searchDescriptionArray`; run the
   **embedding + representation bakeoff** (incl. Lambda baseline) on a 100-query EDS set;
   ship **linear (or app-side-linear) hybrid** behind the alias; **benchmark filtered ANN
   under DLS** (§3.3) — this decides §5.
2. **Governance in parallel:** move `isPrivate/allowedUsers` into DLS at **all tiers**;
   stand up progressive disclosure Tiers 1–4; PII/MNPI gateway before external LLM.
3. **Phase B:** run `extraction_evals` as the parser bakeoff on real S3 HTML +
   attachments; fold winning parser's chunks into `notes-hybrid`.
4. **Phase C:** add `docling_visual` figure/table chunks; extend PII gateway to captions.
5. **Trace-first eval throughout:** 100 traces → failure taxonomy → 300+ golden set →
   calibrated binary judges → CI gates (Eval Framework). Don't write metrics before
   reading traces.

---

## Appendix — alignment map to the EDS docs
- Storage split, no pgvector serving → Decision Guide §3 / feedback #3
- Linear retriever 0.7/0.3, RRF fallback → Decision Guide §3.1 / Architecture Ref §3.4
- Filtered ANN under DLS benchmark → feedback #9 / Architecture Ref §3.2 (ACORN-1)
- DLS/FLS + per-tier access → Architecture Ref §5.2, §4.1.3 / Decision Guide §2.5
- Progressive disclosure + Tier-4 dual Resource/Tool → Architecture Ref §4.1, §4.1.1
- PII/MNPI gateway → feedback #19 / Architecture Ref §5 / Eval Framework §2.11
- searchDescriptionArray fast path → Decision Guide §6.4 / Architecture Ref §3.6.7
- Parser bakeoff (this repo) → feedback #10 / research.md
```
