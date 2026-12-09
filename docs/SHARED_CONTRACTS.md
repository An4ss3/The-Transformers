# Shared contracts

Status: **stabilized at M1**. Changing anything in this document requires agreement from both
developers (see [COLLABORATION.md](COLLABORATION.md)). Every model inherits
`vericlaim.core.base.ContractModel`: unknown fields are forbidden, instances are frozen and
NaN/Infinity are rejected.

## 1. Shared field types (`core/base.py`)

| Type | Rule |
| --- | --- |
| `Identifier` | 1-128 chars, `^[A-Za-z0-9][A-Za-z0-9._-]*$` (no spaces, no path separators) |
| `EvidenceId` | Official pattern `^ev-[a-z0-9-]+$` |
| `RuleId` | Like `Identifier`, `:` also allowed (e.g. `C-05`, `FD-TEMPORAL-01`) |
| `Probability` | Finite float in [0, 1]; booleans rejected. A bounded value, **not** a calibrated probability |
| `NonNegativeAmount` | Finite float ≥ 0; booleans rejected |
| `IsoDate` | Strict `YYYY-MM-DD` string or `date`; datetimes and impossible dates rejected |
| `UtcDatetime` | Timezone-aware datetime, normalized to UTC; naive datetimes rejected |

## 2. Claim (`core/claim.py`)

`NormalizedClaim`: `claim_id`, `domain` (`auto`), `input_format`, `policy: PolicyReference`,
`incident: Incident`, `financials: Financials`, `attachments: tuple[Attachment]`,
`declared_at?`, `reported_by?`.

- `PolicyReference`: `policy_id`, `coverage_label?`, `deductible_eur?`.
- `Incident`: `date`, `incident_type?` (`collision`, `mechanical_failure`, `theft`, `glass`,
  `other`), `description?`, `location?`.
- `Financials`: `declared_amount?`, `currency` (`EUR` only).
- `Attachment`: `attachment_id`, `attachment_type` (`image`, `pdf`, `audio`), `type_origin`
  (`declared` or `inferred_from_extension`), `source_ref` (as given, no control characters),
  `media_type?`.

**Invalid input vs missing evidence.** Blank IDs, impossible dates, negative or non-finite
amounts, an unsupported domain or attachment type, and duplicate attachment IDs raise a
`ValidationError` (maps to `invalid_input`). Absent optional data is valid and listed by
`information_gaps()`; it is never a fraud signal. A declaration timestamp earlier than the
incident is **not** rejected: it is a contradiction for CrossCheck, not malformed input.

### Mapping rules (normalizer implemented in M2)

| Canonical field | `data/sample-claim/claim.json` | `data/synthetic-dataset/claims.json` |
| --- | --- | --- |
| `input_format` | `sample_claim` | `synthetic_dataset` |
| `claim_id`, `domain` | same names | `claim_id`; `domain` absent → `auto` (the only official domain; recorded as a normalizer default) |
| `policy.policy_id` | `policy.policy_id` | `policy_id` |
| `policy.coverage_label` | `policy.coverage` | — (`None`) |
| `policy.deductible_eur` | `policy.deductible_eur` | — (`None`; terms come from `policies.json`) |
| `incident.date` | `incident.date` | `incident.date` |
| `incident.incident_type` | — (`None`, never guessed) | `incident.type` |
| `incident.description` | `incident.description` | `incident.description` |
| `incident.location` | `incident.location` | — |
| `financials.declared_amount` | `incident.estimated_amount_eur` | `estimated_amount_eur` |
| `financials.currency` | `EUR` (from the `_eur` suffix) | `EUR` |
| `declared_at` | `declared_at` | — |
| `reported_by` | — | `reported_by` |
| `attachments[i]` | `{type, path}` → `attachment_type=type`, `type_origin=declared` | path string → type from extension, `type_origin=inferred_from_extension` |
| `attachment_id` | `att-<1-based index>` | `att-<1-based index>` |

Extension inference: `.svg .png .jpg .jpeg .webp` → `image`; `.pdf .txt` → `pdf` (the official
sample already types the `.txt` estimate as `pdf`); `.wav .mp3 .m4a .ogg` → `audio`; anything
else → `invalid_input`. In both formats `media_type` is set from the extension when known
(`.svg` → `image/svg+xml`, `.txt` → `text/plain`, `.pdf` → `application/pdf`), so a declared
type never hides the real file format. `source_ref` keeps the path exactly as written; it is
relative to the directory of the input file (e.g. `../sample-claim/…` from
`data/synthetic-dataset/`). Resolution, file existence and path containment are ingestion
checks (M2).

Nothing is dropped: `tests/unit/test_m1_review_regressions.py` maps the sample claim and all
four synthetic claims with a test-local implementation of this table and asserts that every
source value (location, embedded policy coverage and deductible, `declared_at`, attachment
paths, `reported_by`, incident type) is present in the canonical model. Policy terms in
`policies.json` (effective dates, coverage list, deductible) are not claim data; M3 loads them
separately. `domain = "auto"` for synthetic claims is the only value not present in the source
row; it is the single domain of the official schema and of the auto-only pack.

## 3. Evidence (`core/evidence.py`)

Matches `contracts/evidence-store.schema.json` exactly: `evidence_id`, `source_type`
(`form|image|pdf|audio|contract`), `claim`, `confidence`, `source_ref?`, `attributes?`.
Stricter than the schema: `claim` not blank, finite confidence, `attributes` plain JSON and stored
deeply read-only. `to_official_dict()` omits absent optional fields because the schema does not
allow `null`.

`confidence` is the producer's own estimate. For AI output it is self-reported and is not
treated as calibrated.

**Provenance** lives in `attributes.provenance` (`Provenance` model): `extraction_method`
(`form_field`, `deterministic_parser`, `contract_parser`, `ai_structured_extraction`,
`derived_rule`), `source_format`, `field_name?`, `extracted_value?`, `source_location?`,
`provider?`, `model?`, `simulated`, `rule_id?`, `derived_from`.

- Official fixtures load **without** provenance.
- Evidence generated by VeriClaim must pass `application_evidence_issues()`: provenance present;
  AI evidence names its provider; derived evidence has `rule_id` and `derived_from`; contract
  evidence has `attributes.clause_id`.

`MissingEvidence`: `requirement_id`, `description`, `expected_source_type?`, `rule_id?`.

### Contract clauses as evidence (`evidence/clauses.py`)

`C-01` → `ev-contract-c-01`, `source_type=contract`, `attributes.clause_id="C-01"` (verbatim),
`attributes.clause_text`, `source_ref` pointing at the contract section. Decisions cite the
evidence ID. `cited_clause_ids(citations, evidences)` returns `("C-01", "C-05")` for evaluation
against `expected-results.json` by reading `attributes.clause_id`, never by parsing the ID.

```json
{
  "evidence_id": "ev-contract-c-05",
  "source_type": "contract",
  "claim": "Contract clause C-05: Collision damage is covered.",
  "confidence": 1.0,
  "source_ref": "policy.md#C-05",
  "attributes": {
    "clause_id": "C-05",
    "clause_text": "Collision damage is covered.",
    "provenance": {
      "extraction_method": "contract_parser",
      "source_format": "contract_markdown",
      "source_location": "policy.md#C-05",
      "simulated": false,
      "derived_from": []
    }
  }
}
```

## 4. Evidence stores (`evidence/`)

| Model | Role | Integrity |
| --- | --- | --- |
| `OfficialEvidenceStore` | Exact mirror of the official schema (`claim_id`, `domain`, `evidences`, `fraud{score, signals}`, `consistency{status, issues}`) | Unique evidence IDs at construction; `schema_issues()` runs `jsonschema` on the serialized payload |
| `InternalEvidenceStore` | Pipeline working state: evidences, `graph`, `fraud: FraudAssessment`, `consistency_status?`, `consistency_issues`, `missing_evidence`, `agent_failures`, `executions`, `analysis_status` | Structural at construction; references and duplicates reported by `integrity_issues()` / TrustGate L2 |
| `ValidatedEvidenceStore` | Frozen snapshot for BlindJudge: `format_version`, `store`, `content_digest`, `created_at` | L2 must be clean, `analysis_status != in_progress`, digest must match, checked again on every reload |

### Official projection and unknown values

`InternalEvidenceStore.to_official()` is the only path to the official format, and it is
one-way.

- Evaluated fraud: `score` = assessed score, `signals` = one string per `FraudSignal`.
- Not evaluated (`not_assessed` or `incomplete`): `score = 0.0` **placeholder** required by the
  schema, and the first signal starts with `FRAUD_RISK_NOT_EVALUATED:` stating the status. The
  0.0 is not a measured low risk. Decision logic cannot see it: BlindJudge reads the snapshot,
  where `fraud.status` and `fraud.score = None` remain explicit.
- **Supervisor policy (ADR-10):** the placeholder is never consumed as an evaluated score, and a
  claim whose risk is not evaluated cannot be decided automatically (it requires human review,
  enforced by `ClaimDecision`). Dashboards and metrics must use
  `official_fraud_score_is_measured(official)` and report placeholder values separately. The
  check uses the marker, not the value: an evaluated score of `0.0` counts as measured.
- Consistency not analysed: `status = "ambiguous"` plus an issue starting with
  `CONSISTENCY_NOT_ASSESSED:`.
- `missing_evidence`, `agent_failures` and `executions` have no official field and are not
  projected.

```json
{
  "fraud": {
    "score": 0.0,
    "signals": ["FRAUD_RISK_NOT_EVALUATED: assessment status is 'not_assessed' and risk is 'unknown'; score 0.0 is a schema placeholder, not a measured low risk."]
  },
  "consistency": {
    "status": "ambiguous",
    "issues": ["CONSISTENCY_NOT_ASSESSED: cross-modal consistency has not been analysed; status 'ambiguous' is a placeholder."]
  }
}
```

### Snapshot immutability and replay

A frozen Pydantic model does not freeze nested containers, so the snapshot combines:

1. frozen models (attribute assignment raises);
2. tuples for every collection;
3. `FrozenDict` (read-only `dict` subclass) and tuples for free-form JSON, applied on validation,
   so writes to `attributes` raise `TypeError`, including after `copy.deepcopy`;
4. a SHA-256 `content_digest` of canonical JSON (sorted keys, no NaN), verified on reload and by
   `require_blind_input`, which detects edited files and deliberate bypasses such as
   `object.__setattr__`.

The digest is **content-integrity verification, not authentication**. It is not a signature:
anyone able to edit a snapshot file can recompute it, so it gives no proof of origin.

Tests cover nested mutation of evidence attributes (lists inside dicts inside lists), provenance
values, fraud signals and their evidence IDs, the fraud score, graph relations, consistency
issues, and decision citations and reasoning.

Replay: `snapshot.to_json()` is byte-stable across reloads; `ValidatedEvidenceStore.from_json()`
needs no claim files. A deterministic BlindJudge given the same snapshot must return the same
decision.

## 5. EvidenceGraph (`core/relations.py`)

`EvidenceRelation`: `relation_id` (`^rel-[a-z0-9-]+$`), `source_id`, `target_id`,
`relation_type`, `rule_id?`, `severity?` (`low|medium|high`), `explanation?`. Direction is
always source → target.

| Type | Meaning |
| --- | --- |
| `SUPPORTS` | source corroborates target |
| `CONTRADICTS` | source conflicts with target |
| `DERIVED_FROM` | source was computed from target |
| `GOVERNED_BY` | source falls under target clause; target must be `contract` evidence |

Constraints: no self-reference; unique relation IDs; relations sorted by ID (deterministic
serialization); empty graphs allowed; endpoints must exist in the same store (L2). Helpers:
`with_relation`, `outgoing`, `incoming`, `of_type`, `referenced_evidence_ids`.

```json
{
  "relations": [
    {
      "relation_id": "rel-estimate-date-contradicts-incident",
      "source_id": "ev-pdf-estimate-date",
      "target_id": "ev-form-incident-date",
      "relation_type": "CONTRADICTS",
      "rule_id": "XC-TEMPORAL-01",
      "severity": "high",
      "explanation": "The estimate is dated before the declared incident."
    },
    {
      "relation_id": "rel-estimate-governed-by-c-05",
      "source_id": "ev-pdf-estimate-amount",
      "target_id": "ev-contract-c-05",
      "relation_type": "GOVERNED_BY"
    }
  ]
}
```

## 6. Agents and providers

```python
class EvidenceAgent(Protocol):  # vericlaim.agents.base
    @property
    def name(self) -> str: ...
    def run(self, claim: NormalizedClaim) -> AgentResult: ...


class StructuredExtractionProvider(Protocol):  # vericlaim.providers.base
    @property
    def name(self) -> str: ...
    @property
    def simulated(self) -> bool: ...
    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse: ...
```

`AgentResult`: `agent_name`, `status`, `evidences`, `errors`, `metadata: ExecutionMetadata`
(`started_at?`, `finished_at?`, `latency_ms?`, `provider?`, `model?`, `simulated`, `attempts`),
`skip_reason?`.

| Status | Evidence | Errors | Other |
| --- | --- | --- | --- |
| `success` | ≥ 1 | none | |
| `partial` | ≥ 1 | ≥ 1 | |
| `failed` | **none** | ≥ 1 | no fabricated evidence |
| `skipped` | none | none | `skip_reason` required |

`ExtractionRequest`: `request_id`, `task`, `modality`, `attachment_id?`, `media_type?`,
`output_schema` (JSON Schema), `instructions?`. Raw bytes are a separate argument and never part
of a request, trace or error. `ExtractionResponse`: `request_id`, `provider`, `model`,
`simulated`, `fields`, `self_reported_confidence?`, `latency_ms?`. Failures raise
`ProviderError(StructuredError)` with `provider_unavailable`, `rate_limit_exceeded`,
`extraction_failed`, `low_quality` or `schema_invalid`.

`MockProvider` returns scripted responses keyed by `request_id` then `task`, always
`simulated=True`, `provider="mock"`, `model="mock-deterministic"`. It validates scripted output
against `output_schema` (`schema_invalid` on mismatch), raises scripted failures, fails with
`extraction_failed` when nothing is scripted, and records only `(request_id, sha256(content))`.

## 7. FraudDNA (`core/fraud.py`)

`FraudSignal`: `signal_id` (`^sig-[a-z0-9-]+$`), `rule_id`, `category` (`financial`,
`temporal`, `visual`, `documentary`, `duplication`, `contractual`), `severity`, `contribution`
∈ [0, 1], `evidence_ids` (≥ 1, unique, must exist in the store), `explanation`.

`FraudAssessment`: `status`, `score?`, `risk`, `signals`, `missing_inputs`, `scoring_version?`.

| Status | Score | Risk |
| --- | --- | --- |
| `not_assessed` | `None` | `unknown`, no signals |
| `incomplete` | `None` | `unknown` or `high`, never `low`; `missing_inputs` required |
| `evaluated` | required | `low` or `high` |

Principles: a signal must cite existing evidence, so missing evidence alone cannot be one; a
`contractual` signal must cite non-contract evidence (an exclusion alone is not fraud); `high`
risk needs at least one signal outside `duplication`/`contractual`; scores are risk indicators,
not fraud probabilities. `is_evaluated_low` is the only "low risk" test decision logic may use.

## 8. Decision (`core/decision.py`)

`ClaimDecision`: `claim_id`, `coverage_decision` (`covered|not_covered|undetermined`), `route`
(`automatic|human_review|fraud_review`), `needs_human_review`, `fraud_risk`
(`low|high|unknown`), `fraud_assessment_status`, `fraud_score?`, `eligible_amount_eur?`,
`citations` (≥ 1 evidence IDs), `reasoning` (≥ 1 `ReasoningItem{rule_id, statement,
evidence_ids}`), `confidence?`, `explanation`.

Invariants: undetermined is never automatic; `needs_human_review` is true exactly for the two
review routes; `fraud_review` requires high risk and high risk is never automatic; **an
automatic route requires an evaluated fraud assessment** (unassessed or incomplete risk always
goes to human review); low risk requires an evaluated assessment; `fraud_score` present only
when evaluated; covered + automatic requires evaluated low risk and an amount; an amount only
when covered; `citations` and `reasoning` are never empty and every reasoning item cites at
least one evidence ID; reasoning cites only listed citations; no text asserts confirmed fraud.
TrustGate L2 additionally requires every citation and reasoning reference to exist in the
validated snapshot and the decision's fraud fields to equal the snapshot's assessment.

**Existence is not justification.** L2 accepts a decision that cites an existing but unrelated
evidence item. Checking that cited evidence supports the statement is L3 (M3, not implemented).

**Operational errors without evidence** are `StructuredError` entries with empty
`evidence_ids` plus `MissingEvidence` entries; no evidence ID is invented. When no evidence can
be cited at all, no `ClaimDecision` can be built; the outcome is an explicit error
(`needs_human_review`) handled by the orchestrator (M4).

```json
{
  "claim_id": "CLM-TEST-001",
  "coverage_decision": "covered",
  "route": "automatic",
  "needs_human_review": false,
  "fraud_risk": "low",
  "fraud_assessment_status": "evaluated",
  "fraud_score": 0.1,
  "eligible_amount_eur": 1550.0,
  "citations": ["ev-pdf-estimate-amount", "ev-contract-c-01", "ev-contract-c-05"],
  "reasoning": [
    {
      "rule_id": "C-05",
      "statement": "The 300 EUR deductible is subtracted from the 1850 EUR estimate.",
      "evidence_ids": ["ev-pdf-estimate-amount", "ev-contract-c-05"]
    }
  ],
  "confidence": 0.9,
  "explanation": "Collision covered; deductible applied."
}
```

`BlindJudge.decide(snapshot: ValidatedEvidenceStore) -> ClaimDecision`, guarded by
`require_blind_input`.

## 9. Errors, validation and traces

`ErrorCode`: `invalid_input`, `missing_attachment`, `low_quality`, `extraction_failed`,
`provider_unavailable`, `rate_limit_exceeded`, `schema_invalid`, `citation_invalid`,
`semantic_validation_failed`, `needs_human_review` (the five official states are included), plus
`reference_invalid`, `duplicate_identifier`, `claim_id_mismatch` for TrustGate.

`StructuredError`: `code`, `message` (secrets redacted, ≤ 500 chars), `component`, `recoverable`,
`evidence_ids`, `attachment_id?`. `invalid_input` and `claim_id_mismatch` are always fatal;
`provider_unavailable` and `rate_limit_exceeded` are always recoverable. Agent errors are
normally recoverable (the pipeline continues degraded); TrustGate converts its issues to fatal
errors for the rejected artifact.

`ValidationIssue`: `level`, `code`, `path`, `message`, `refs`. `ValidationResult`: `subject`,
`levels_checked`, `issues`, `valid`, `to_structured_errors()`, `raise_if_invalid()`.

`TraceEvent`: `trace_id`, `claim_id?`, `component`, `status`, `started_at`, `finished_at?`,
`duration_ms?` (must match timestamps ±1 ms), `provider?`, `model?`, `simulated`, `errors`. UTC
only; no payloads, prompts or file content.

## 10. Configuration (`core/config.py`)

`Settings` reads `AI_PROVIDER` (`gemini|mock`, default `gemini`), `GEMINI_API_KEY`
(`SecretStr`, empty → `None`), `GEMINI_MODEL` (empty → `None`; no default model name),
`AI_TIMEOUT_SECONDS` (default 30), `AI_MAX_RETRIES` (default 1). Loads without any key.
`gemini_configured` is true only when both key and model are set. `load_settings(env_file=None)`
ignores local `.env` files.
