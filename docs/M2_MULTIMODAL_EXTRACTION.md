# M2 — Multimodal evidence extraction

*Observe, don't assume.* M2 turns a raw claim into validated, provenance-tagged evidence.
It makes no coverage, fraud, contract-applicability or routing decision.

## Architecture

```mermaid
flowchart LR
    RAW[claim.json / claims.json] --> N[normalizer<br/>ClaimContext]
    POL[policies.json] --> N
    N --> F[FormAgent<br/>deterministic]
    N --> D[DocumentAgent<br/>deterministic first]
    N --> V[VisionAgent]
    L[AttachmentLoader<br/>roots, symlinks, signatures, limits] --> D
    L --> V
    D -. only if key fields missing .-> P[(Provider<br/>Gemini / Mock)]
    V --> P
    F --> H[extract_claim<br/>ExtractionHandoff]
    D --> H
    V --> H
    H --> S[InternalEvidenceStore<br/>in_progress, fraud not_assessed]
    S --> TG[TrustGate L1+L2]
```

| Module | Responsibility |
| --- | --- |
| `ingestion/normalizer.py` | Both official claim formats → `ClaimContext` (`NormalizedClaim` + JSON pointers, raw values, policy record, gaps, rejected attachments) |
| `ingestion/attachments.py` | Secure resolution and loading |
| `ingestion/documents.py` | TXT/PDF → numbered lines; scanned/empty/corrupt/encrypted PDF classification |
| `ingestion/images.py` | Safe raster decoding, SVG sanitization and rasterization |
| `agents/form.py`, `document.py`, `vision.py` | `EvidenceAgent` implementations (M1 protocol `run(claim) -> AgentResult`, plus `run_detailed()` returning gaps and provider calls) |
| `agents/document_parser.py` | French/English labeled-line parser, locale-aware amounts and dates |
| `agents/vocabulary.py` | Semantic vocabulary, canonicalization, `build_evidence()`, M3 accessors |
| `agents/prompts.py` | Versioned instructions and JSON output schemas |
| `agents/extraction.py` | Extraction-only orchestration and `ExtractionHandoff` |
| `providers/gemini.py`, `budget.py`, `records.py` | Gemini provider, request budget, call accounting |

Agents are constructed per claim (`FormAgent(context)`, `DocumentAgent(context, loader,
provider)`, `VisionAgent(context, loader, provider)`). The context provides source pointers
and the attachment base directory, which the M1 `NormalizedClaim` deliberately does not carry.
`run()` rejects a claim that does not match its context.

## Supported formats

| Input | Handling |
| --- | --- |
| Claim JSON | `sample_claim` and `synthetic_dataset` shapes; strict JSON (no NaN, no duplicate keys, 5 MB limit) |
| TXT | UTF-8, 1 MB limit, line references |
| PDF | PyMuPDF; text layer with page and line references; scanned pages rendered (≤ 3 pages) for AI reading; 20 MB / 50 pages limit |
| PNG, JPEG | Pillow; 40 Mpx pixel budget checked before decoding; EXIF orientation applied; longest side ≤ 1600 px for the model |
| SVG | Validated, text labels removed, rasterized in memory by PyMuPDF; 2 MB, 10 000 units, 5 000 elements |
| Audio | Accepted by the normalizer as a category; no agent (out of M2 scope) |

## Extraction methods

* **Form**: `form_field` (direct JSON value). Declared zones, parts and severity in the description are found by
  `deterministic_parser` keyword matching, only when stated explicitly.
* **Documents (adaptive)**: deterministic first. The provider is called only when
  `repair_amount`, `estimate_date` or `document_type` is missing, conflicting or ambiguous,
  or when the PDF is scanned. On the official estimate, no AI call is made.
* **AI-assisted documents**: every proposed value needs a quotation. On text documents the
  quotation must occur in the text layer **and** parse to the proposed value (amount, date,
  reference); instruction-like quotations are refused. On scanned pages, values are marked
  `model_asserted_no_text_layer`, `quality: partial`, confidence ≤ 0.6.
  A deterministic value is never overwritten. AI disagreement is stored as `cross_check`.
* **Vision**: one structured request per image; the response must pass the JSON schema and
  semantic checks (consistent status/type/severity, parts visible, valid bbox rectangles,
  no conclusion on an unusable image, no duplicate parts). Any violation rejects the whole
  response for that image.

## Quality controls and provenance

Every item passes M1 `application_evidence_issues()` (provenance present; AI items name their
provider). Quality states (`sufficient`, `partial`, `low_quality`, `unobservable`) come from
transparent rules, each with written reasons. Extraction failures produce no evidence: they
are `StructuredError`s plus `IngestionGap`s. Provenance records the method, source format,
field/label, raw extracted value, location, provider, model and the `simulated` flag. Details:
[M2_EVIDENCE_VOCABULARY.md](M2_EVIDENCE_VOCABULARY.md).

## Error handling

| Situation | Result |
| --- | --- |
| Malformed claim | `IngestionError` (`invalid_input`, fatal for that record; other records continue) |
| Unsupported or unsafe attachment reference | Rejected at ingestion (`invalid_input`, `attachment_id` set) + `attachment_rejected` gap |
| File missing | `missing_attachment` (recoverable) + `attachment_unavailable` gap |
| Traversal, absolute path, URI, symlink escape, size, signature mismatch | `invalid_input` scoped to the attachment |
| Corrupt / encrypted PDF | `extraction_failed` |
| Empty PDF, tiny or unusable image | `low_quality` |
| Ambiguous or conflicting values | No value selected; `extraction_failed` error and/or `conflicting` evidence |
| Provider unavailable, rate limit, invalid output | Provider codes; other agents and deterministic results unaffected |

`invalid_input` is always fatal under M1 rules. For attachment errors the fatal unit is that
attachment (`attachment_id` is set). The claim keeps being processed.

## Security boundaries

* Attachments are resolved against the claim file directory, symlinks resolved first, then
  containment checked against authorized roots (default `data/`). Nothing is downloaded or
  executed.
* SVG: DOCTYPE/ENTITY/processing instructions, `<script>`, `<foreignObject>`, XInclude
  `<include>`, `<link>`, event handlers and `javascript:` are rejected. Every `href`, `src`
  and `url(...)` must be a same-document `#fragment`: relative or absolute local paths,
  `file:`/`http(s):` URIs and `data:` images are all rejected. In CSS (`style` attributes
  and `<style>`), escapes, every at-rule (`@import`, `@font-face`...) and resource functions
  other than `url(#id)` (`image-set()`, `image()`...) are rejected. MuPDF therefore receives
  a document with no reference outside itself. A test renders the official SVGs with
  sockets blocked. Text labels are removed before rendering, and raw SVG XML is never sent to a model.
* Live request budget: `BudgetedProvider` caps **outbound HTTP attempts, retries
  included**. It reserves the worst case (`1 + AI_MAX_RETRIES`) before each call and charges
  the attempts actually made afterwards, so the cap is never exceeded.
* Prompts are constants; document text travels as delimited untrusted content; outputs are
  schema-constrained (`additionalProperties: false`, no decision fields) and validated locally.
  No tools, grounding or code execution are enabled.
* Credentials are `SecretStr`, never in messages, records, `repr` or artifacts.
* Default tests block sockets and never construct a network request.

**Residual prompt-injection risk:** a model could still be misled into returning a value
whose quotation exists in the document (e.g. a fake "Total TTC" line). Deterministic
extraction runs first and conflicts are reported, which reduces the risk without removing it.
Scanned pages cannot be cross-checked against a text layer.

## Current limitations

* **Status: implemented and tested offline; live Gemini verification pending.** The
  Vision Agent is **not empirically validated**: no genuine model output has been observed
  and real-model vision quality is unmeasured.
* The official images are synthetic vector drawings. Results on them say nothing about real
  vehicle photographs. The VehiDE evaluation is future work.
* The document parser covers labeled-line layouts. Tables and free prose rely on the AI fallback.
* No OCR without a provider. Scanned PDFs are not read offline.
* Agents run sequentially. No response caching is implemented (P2).
