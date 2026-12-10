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
* **Vision**: one structured request per image. Gemini receives a compact *generation*
  schema (`vision-gen-v1`, see "Dual vision schemas" below). Each response is mapped
  explicitly to the strict internal schema (`vision-schema-v1`) and must pass it plus
  semantic checks (consistent status/type/severity, parts visible, valid bbox rectangles,
  no conclusion on an unusable image, no duplicate parts). Any violation rejects the whole
  response for that image.

## Dual vision schemas (M2.1 patch)

The first live run (`gemini-4-hydrogen`) rejected the strict vision schema with
`400 INVALID_ARGUMENT: ... too many states for serving`. The cause was the strict schema
used as a decoding grammar: 86 enum values (two 27-value part enums, an 11-value view
enum), `maxItems` 20/30/5 bounds, which duplicate the item grammar per position, 10
numeric bounds, and 4 optional properties including a nested optional `bbox` object.

| | Strict internal `vision-schema-v1` (unchanged) | Generation `vision-gen-v1` (sent to Gemini) |
| --- | --- | --- |
| Enum values | 86 | 21 (`image_quality`, `status`, `damage_type`, `severity`) |
| Part / view codes | enums | plain strings; allowed codes listed in descriptions |
| Array / numeric bounds | 3 `maxItems`, 10 `minimum`/`maximum` | none |
| Optional properties | 4 | 0 (all required) |
| `bbox` | optional nested object | required flat array: `[]` or `[x_min, y_min, x_max, y_max]` |
| `notes` | optional | removed |
| Objects | 3 | 2 |

Only vision uses the adapter. The document schema is sent unchanged, and it worked live.
The adapter (`agents/vision_schema.py`) refuses missing or unknown keys and bboxes that are
not `[]` or 4 numbers. It normalizes code formatting only (trim, lowercase,
spaces/hyphens → `_`), never synonyms. Every mapped response is then validated against
the strict schema (bounds, part enums, `[0,1]` coordinates, confidence range), the
semantic checks and the evidence contracts. `MockProvider` and the fixtures keep using the
strict schema. Evidence `schema_version` stays `vision-schema-v1` (the contract the
output was validated against). When a provider-facing schema was used, image evidence
also records `generation_schema_version` (`vision-gen-v1`); mock evidence does not.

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

* **Status:**
  * document integration: live verified;
  * vision integration: live verified;
  * dual-schema architecture: live verified;
  * vision accuracy on real vehicle photographs: not evaluated;
  * visual localization/orientation uncertainty: documented;
  * VehiDE benchmark: deferred.

  See [M2_LIVE_VALIDATION.md](M2_LIVE_VALIDATION.md). One live response: damage localized
  in the image (IoU 0.869), but side and door position wrong (`right_rear_door` vs the
  reference's left front door).
* The official images are synthetic vector drawings. Results on them say nothing about real
  vehicle photographs. The VehiDE evaluation is future work.
* The document parser covers labeled-line layouts. Tables and free prose rely on the AI fallback.
* No OCR without a provider. Scanned PDFs are not read offline.
* Agents run sequentially. No response caching is implemented (P2).
