# M2 evidence vocabulary (`m2.v1`)

Contract between M2 (extraction) and M3 (reasoning). M3 must read the structured
`attributes`, never parse the English `claim` sentence. Code: `src/vericlaim/agents/vocabulary.py`.
Changing this document requires agreement from both developers.

## 1. Envelope

Every M2 evidence item is an M1 `Evidence` (official schema fields unchanged) whose
`attributes` always contain:

| Key | Type | Meaning |
| --- | --- | --- |
| `vocabulary_version` | `"m2.v1"` | Vocabulary version |
| `field` | string | Semantic field (section 3) |
| `value` | JSON | Canonical value, or `null` (see `value_status`) |
| `value_type` | enum | `identifier`, `text`, `enum`, `date`, `datetime`, `money`, `list`, `observation` |
| `value_status` | enum | `stated`, `observed`, `unrecognized`, `conflicting` |
| `quality` | enum | `sufficient`, `partial`, `low_quality`, `unobservable` |
| `quality_reasons` | list[str] | Required when `quality` is not `sufficient` |
| `confidence_basis` | string | How `confidence` was set (section 6) |
| `attachment_id` | string | Attachment-derived evidence only (`att-<n>`) |
| `source_category` | string | `claim_form`, `claim_form_embedded_policy`, `policy_record`, `document`, `image` |
| `provenance` | object | M1 `Provenance` (always present; passes `application_evidence_issues()`) |

Field-specific keys are listed in section 3. `build_evidence()` rejects (never repairs)
evidence that would break the M1 contracts or reuse a reserved key.

## 2. Value representation

| Kind | Representation |
| --- | --- |
| Scalar | JSON string/number in `value` |
| Date | `"YYYY-MM-DD"` (`value_type: date`) |
| Datetime | `"YYYY-MM-DDTHH:MM:SSZ"`, always UTC |
| Money | see "Monetary values" below |
| List | JSON array of canonical strings, sorted, de-duplicated; source wording in `raw_values` |
| Not stated | **No evidence item.** The absence is an `IngestionGap` in the handoff (and an M1 `MissingEvidence` with `rule_id: null` in the store) |
| Stated but outside the vocabulary | `value: null`, `value_status: unrecognized`, `raw_value` kept, `quality: partial` |
| Several competing values in one source | `value: null`, `value_status: conflicting`, `candidates: [...]`, `quality: partial`, confidence 0.5 |
| Unobservable (image) | Observation with `observation_status` `region_not_visible` or `inconclusive`, `damage_presence: null`, `quality: unobservable` |
| Source reference | `source_ref` = `<repo-relative file>#<location>`; locations: JSON pointer (`#/0/incident/date`), `#line=5`, `#page=2&line=4`, `#page=1` (scanned, model-assisted), `#image`, `#region=<part>` |

### Monetary values

* `value` is a JSON number in **major currency units** (euros, not cents), e.g. `1850.0`.
  It is never a string and never pre-adjusted: no deductible subtracted, no tax added or removed.
* The currency is **always** the `currency` key of the same item: an ISO 4217 code
  (`"EUR"`, `"USD"`...), or `null` when the source writes no currency. A `null` currency is
  never assumed to be EUR, and such items are `quality: partial`.
* Per field:

| `field` | Currency source | Tax basis |
| --- | --- | --- |
| `declared_amount` | always `"EUR"`, `currency_basis: "source field name suffix _eur"` | none stated |
| `policy_deductible` | always `"EUR"` (field `deductible_eur`) | not applicable |
| `repair_amount` | the currency written next to the amount (the "repair currency"), or `null` | `amount_basis`: `"TTC"` (tax included), `"HT"` (tax excluded) or `null` (not stated) |

* When a document states both TTC and HT totals, `value` is the TTC total and the others
  are in `other_amounts[{value, currency, amount_basis, location}]`.
* Line amounts inside `repair_operations.items` use `line_amount` + `line_currency`.

### Declarations, observations and verification

M2 never verifies that a fact is true. `value_status` says what kind of statement an item is:

| `value_status` | Meaning | Example |
| --- | --- | --- |
| `stated` | A source **declares** this value. Deterministic extraction guarantees the source says it, not that it is true | Claim form says incident date 2026-11-17; estimate says 1850 EUR |
| `observed` | An image-analysis provider reports seeing this | `damage_visible` on `left_front_door` |
| `unrecognized` / `conflicting` | The source says something unusable as a single canonical value | see above |

`provenance.extraction_method` tells how the statement was read: `form_field` and
`deterministic_parser` are deterministic; `ai_structured_extraction` is model output.
The document key `verification` (`quote_verified_in_text_layer` /
`model_asserted_no_text_layer`) is only about whether the model's **quotation was found in
the document**. It is not a verification of the fact. Cross-source verification
(e.g. does the estimate match the form) is CrossCheck work in M3.

### Simulated vs live evidence

AI-derived evidence is simulated when **any** of these is true, and they are always set
together by M2: `attributes.provenance.simulated == true`,
`attributes.provenance.provider == "mock"`, `claim` starts with `[SIMULATED]`, and for
images `observation_method == "simulated_ai_vision"`. Live evidence has
`simulated: false` and the real provider and model. At handoff level, `simulated: true`
plus a `notice`; `live_inference` is true only after at least one successful non-simulated
provider call. Test for `provenance.simulated`; do not rely on the text prefix.

## 3. Semantic fields

### Claim form (`source_type: form`, `source_category: claim_form`)

| `field` | ID | `value_type` | Extra keys |
| --- | --- | --- | --- |
| `claim_id` | `ev-form-claim-id` | identifier | |
| `incident_date` | `ev-form-incident-date` | date | |
| `incident_type` | `ev-form-incident-type` | enum (`collision`, `mechanical_failure`, `theft`, `glass`, `other`) | `raw_value` if unrecognized |
| `incident_description` | `ev-form-incident-description` | text | |
| `incident_location` | `ev-form-incident-location` | text | |
| `declared_amount` | `ev-form-declared-amount` | money | `currency` (`EUR`, from the `_eur` field name), `currency_basis` |
| `declared_at` | `ev-form-declared-at` | datetime | |
| `reported_by` | `ev-form-reported-by` | text | |
| `declared_damage_zones` | `ev-form-declared-damage-zones` | list of zones | `matched_text` |
| `declared_damage_parts` | `ev-form-declared-damage-parts` | list of parts | `raw_values` |
| `declared_damage_severity` | `ev-form-declared-damage-severity` | enum (`minor`, `moderate`, `severe`) | `matched_text` |

The three `declared_damage_*` fields are produced **only** when the description explicitly
names a zone, a fully positioned part or a severity next to a damage word
(`deterministic_parser`, confidence 0.8). "Lateral impact while parking" names no side and
yields none of them.

### Policy facts (`source_type: form`)

| `field` | ID (embedded in claim) | ID (policy register) | `value_type` |
| --- | --- | --- | --- |
| `policy_id` | `ev-form-policy-id` (+ `policy_resolution`) | | identifier |
| `policy_product` | | `ev-policy-record-product` | text |
| `policy_start_date` | | `ev-policy-record-start-date` | date |
| `policy_end_date` | | `ev-policy-record-end-date` | date |
| `policy_coverages` | `ev-form-embedded-policy-coverages` | `ev-policy-record-coverages` | list (`collision_damage`, `theft`, `glass`, `third_party_liability`) |
| `policy_deductible` | `ev-form-embedded-policy-deductible` | `ev-policy-record-deductible` | money (`EUR`) |

Embedded and register facts are separate items and never overwrite each other. Policy
facts are `form` evidence, not `contract` evidence. `contract` stays reserved for clause
evidence (`ev-contract-c-01`, ADR-11), which requires `attributes.clause_id`.

### Documents (`source_type: pdf`, also for `.txt` documents; `media_type` tells which)

| `field` | ID | `value_type` | Extra keys |
| --- | --- | --- | --- |
| `document_type` | `ev-pdf-<att>-document-type` | enum (`repair_estimate`, `repair_invoice`, `expert_report`, `accident_report`, `other`, `unknown`) | |
| `estimate_reference` | `ev-pdf-<att>-estimate-reference` | identifier | |
| `estimate_date` | `ev-pdf-<att>-estimate-date` | date | `parsing_rule` (`iso_8601`, `dd/mm/yyyy_french`, `french_month_name`) |
| `repair_amount` | `ev-pdf-<att>-repair-amount` | money | `currency`, `amount_basis` (`TTC`, `HT`, `null`), `other_amounts`, `candidates` |
| `repair_parts` | `ev-pdf-<att>-repair-parts` | list of parts | `raw_values`, `items`, `unmapped_raw_values`, `locations` |
| `repair_operations` | `ev-pdf-<att>-repair-operations` | list of operations | `items[{canonical, raw, part, line_amount, line_currency, location}]` |

All document items also carry `raw_text`, `document_kind` (`text`, `pdf_text`,
`pdf_scanned`) and, when an AI cross-check ran, `cross_check{value, agreement, provider,
model, simulated}`. AI-derived items add `quote`, `verification`
(`quote_verified_in_text_layer` or `model_asserted_no_text_layer`), `prompt_version`,
`schema_version`. In `repair_amount`, the `currency` is the *repair currency*.

### Images (`source_type: image`)

| `field` | ID | `value` |
| --- | --- | --- |
| `image_quality` | `ev-image-<att>-image-quality` | `good`, `acceptable`, `poor`, `unusable` (+ `view`, `vehicle_visible`, `quality_issues`) |
| `visible_parts` | `ev-image-<att>-visible-parts` | sorted list of parts |
| `damage_observation` | `ev-image-<att>-obs-<part>` | the `observation_status` |

`damage_observation` keys: `observation_status`, `damage_part`, `damage_presence`
(`true`/`false`/`null`), `damage_type` (`dent`, `scratch`, `crack`, `broken_part`,
`deformation`, `other`, `unknown`, `none`), `damage_severity` (`minor`, `moderate`,
`severe`, `unknown`, `none`), `bbox` (or `null`), `localization_status`
(`model_estimated`, `not_provided`), `model_reported_confidence`, `notes`.

The four observation statuses are never equivalent:

| `observation_status` | Meaning | `damage_presence` | `quality` |
| --- | --- | --- | --- |
| `damage_visible` | Confirmed visible damage on the part | `true` | `sufficient` (or `low_quality` on a poor image) |
| `no_damage_visible` | Part visible, no damage observed **on that part** | `false` | idem |
| `region_not_visible` | Part not visible: nothing can be said | `null` | `unobservable` |
| `inconclusive` | Part visible but no conclusion possible | `null` | `unobservable` |

`bbox` = `{x_min, y_min, x_max, y_max}` normalized to [0, 1] on the model-input image,
`coordinate_system: normalized_xyxy_model_input`, `estimated_by: model`. It is an
approximate, model-estimated localization; it is never fabricated when absent.

Grounding keys on every image item: `original_ref` (path as written in the claim),
`generation_schema_version` (only when a provider-facing schema such as `vision-gen-v1` was
used; `schema_version` always names the strict validation schema), `attachment_sha256`
(raw bytes processed), `preprocessing` (`source_format`,
`model_input_media_type`, `original_size`, `model_input_size`, `steps`,
`synthetic_rendering`), `request_id`, `prompt_version`, `schema_version`,
`observation_method` (`ai_vision` or `simulated_ai_vision`), `synthetic_rendering`.

### Required concepts → location

| Concept | Where to read it |
| --- | --- |
| incident_type / incident_date / incident_description | `field` = same name, `value` |
| declared_amount + currency | `field: declared_amount`, `value` + `currency` |
| declared_damage_parts / declared_damage_severity | same `field` names (only when explicitly stated); zones in `declared_damage_zones` |
| policy_id | `field: policy_id` (+ `policy_resolution`) |
| policy_start_date / policy_end_date | `field` = same name, ISO date in `value` (also `handoff.policy_record.effective_from/to`) |
| policy_coverages | `field: policy_coverages`, canonical list in `value`, raw labels in `raw_values` |
| policy_deductible | `field: policy_deductible`, `value` + `currency` |
| repair_amount + repair_currency | `field: repair_amount`, `value` + `currency` (+ `amount_basis`) |
| estimate_date / estimate_reference / repair_parts / repair_operations / document_type | `field` = same name |
| damage_presence / damage_type / damage_part / damage_severity / bbox | keys of `field: damage_observation` items |
| visible_parts / image_quality | `field` = same name |
| observation_status | `value` of `damage_observation` (also key `observation_status`) |

No concept requires parsing `claim`.

## 4. Canonical names

* Parts: `front_bumper`, `rear_bumper`, `hood`, `trunk`, `roof`, `windshield`,
  `rear_window`, `grille`, `{left,right}_{front,rear}_door`, `{left,right}_{front,rear}_fender`,
  `{left,right}_headlight`, `{left,right}_taillight`, `{left,right}_mirror`,
  `{left,right}_{front,rear}_wheel`, `other`.
* Zones: `front`, `rear`, `left_side`, `right_side`.
* Operations: `replace`, `repair`, `paint`, `dent_repair`, `straighten`, `labor`,
  `diagnosis`, `other`.

French and English phrases map through `canonical_part()` (e.g. "aile avant gauche" →
`left_front_fender`, "portière avant gauche" → `left_front_door`, "pare-chocs avant" →
`front_bumper`). A phrase without full position ("portière gauche") maps to `null` and is
listed in `unmapped_raw_values`; it is never guessed.

## 5. Identifiers

`ev-<source>-<attachment?>-<field>[-<part>]`, lowercase `[a-z0-9-]`. The attachment ID is
part of every attachment-derived ID, so several attachments never overwrite one another.
IDs are deterministic for the same input. Gaps use `gap-<field>-<kind>[-<att>]`.

## 6. Confidence

`confidence` is an **extraction** confidence (how sure the extractor is that it read the
value correctly). It is not the probability that the statement is true, and it is not calibrated.

| `confidence_basis` | Value |
| --- | --- |
| `fixed_rule:form_field`, `fixed_rule:policy_register_field` | 1.0 |
| `fixed_rule:form_keyword` | 0.8 |
| `fixed_rule:labeled_line` | 0.95 |
| `fixed_rule:labeled_line_item` | 0.85 |
| `fixed_rule:conflicting_values` | 0.5 |
| `model_reported_capped` | `min(model value, 0.9)` (text layer verified or image) or `min(model value, 0.6)` (scanned page) |
| `fixed_rule:ai_verified_cap` / `fixed_rule:ai_unverified_cap` | 0.9 / 0.6 when the model reports none |
| `fixed_rule:vision_default` | 0.6 |

## 7. Examples (from `tests/fixtures/m2/handoff/CLM-SYN-001.json`)

```json
{
  "evidence_id": "ev-pdf-att-2-repair-amount",
  "source_type": "pdf",
  "claim": "The document data/sample-claim/repair-estimate.txt states a total repair amount of 1850 EUR TTC.",
  "confidence": 0.95,
  "source_ref": "data/sample-claim/repair-estimate.txt#line=5",
  "attributes": {
    "vocabulary_version": "m2.v1", "field": "repair_amount", "value": 1850.0,
    "value_type": "money", "value_status": "stated", "quality": "sufficient",
    "quality_reasons": [], "confidence_basis": "fixed_rule:labeled_line",
    "attachment_id": "att-2", "source_category": "document", "media_type": "text/plain",
    "document_kind": "text", "raw_text": "Montant total TTC: 1850 EUR",
    "parsing_rule": "labeled_line", "currency": "EUR", "amount_basis": "TTC",
    "provenance": {"extraction_method": "deterministic_parser", "source_format": "text/plain",
                   "field_name": "Montant total TTC", "extracted_value": "1850 EUR",
                   "source_location": "line=5", "simulated": false, "derived_from": []}
  }
}
```

```json
{
  "evidence_id": "ev-image-att-1-obs-left-front-door",
  "source_type": "image",
  "claim": "[SIMULATED] Visual analysis of rendered synthetic drawing data/sample-claim/damage-left-side.svg: moderate deformation visible on left_front_door.",
  "confidence": 0.7,
  "source_ref": "data/sample-claim/damage-left-side.svg#region=left_front_door",
  "attributes": {
    "field": "damage_observation", "value": "damage_visible", "value_type": "observation",
    "value_status": "observed", "observation_status": "damage_visible",
    "damage_part": "left_front_door", "damage_presence": true, "damage_type": "deformation",
    "damage_severity": "moderate",
    "bbox": {"x_min": 0.3875, "y_min": 0.4, "x_max": 0.5167, "y_max": 0.5643,
             "coordinate_system": "normalized_xyxy_model_input", "estimated_by": "model"},
    "observation_method": "simulated_ai_vision", "synthetic_rendering": true,
    "preprocessing": {"steps": ["svg_validated", "svg_text_removed:4", "rasterized:1200x700"]},
    "provenance": {"extraction_method": "ai_structured_extraction", "provider": "mock",
                   "model": "mock-deterministic", "simulated": true}
  }
}
```

(The second example is abridged and comes from a **simulated** fixture.)

## 8. How M3 consumes it

```python
from vericlaim.agents.vocabulary import find_evidence, evidence_value, SemanticField

amounts = find_evidence(store.evidences, SemanticField.REPAIR_AMOUNT)
for e in amounts:
    if e.attributes["value_status"] == "stated":
        value, currency = evidence_value(e), e.attributes["currency"]
```

Rules for M3:

* Cite evidence IDs; never cite a gap as evidence.
* Treat `conflicting`, `unrecognized`, `unobservable`, `low_quality` and `partial` as
  material uncertainty, not as facts.
* `no_damage_visible` says nothing about parts that are not visible.
* Check `attributes.provenance.simulated` and `observation_method` before using an
  observation; simulated evidence must never support a real decision or an accuracy claim.
* Image evidence from `synthetic_rendering: true` describes a drawing, not a vehicle photo.
