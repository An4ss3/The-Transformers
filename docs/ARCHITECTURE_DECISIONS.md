# Architecture decisions

Each entry: context, decision, consequence. "Approved" means approved by the external supervisor
after M0; "M1" means an implementation decision taken during M1 within the approved architecture.

## ADR-01 Hybrid AI architecture (approved)

AI models extract observations from images and documents. Deterministic code validates them,
relates them, scores risk and decides. This keeps every decision reproducible and auditable,
which the traceability criterion (10 points) and the "blind arbiter" requirement reward, while
still using AI where it adds value (multimodal extraction, 20 points).

## ADR-02 Deterministic orchestration (approved)

Root `ARCHITECTURE.md` requires the coordinator to be code. The pipeline is a fixed sequence with
explicit error states; no LLM chooses steps, retries or validation.

## ADR-03 Gemini behind a provider abstraction (approved)

Agents depend on `StructuredExtractionProvider`, not on a vendor SDK. The free-tier Gemini API is
planned for M2; `MockProvider` keeps tests and demos offline and free. No SDK is installed in M1
and no model name is hardcoded (`GEMINI_MODEL` is empty by default).

## ADR-04 No mandatory Ollama dependency (approved)

Developer B's laptop cannot run local models comfortably, and local models add download size and
setup risk before a deadline. Ollama is not used.

## ADR-05 No supervised fraud model (approved)

The synthetic pack has four cases with categorical fraud labels only. A trained model would be
overfit and unmeasurable. FraudDNA uses explicit, versioned rules whose signals each cite
evidence. Scores are risk indicators, not probabilities.

## ADR-06 BM25 contract retrieval (approved, M3)

The contract has five short clauses. BM25 plus clause-ID lookup is transparent, has no model
download and is enough at this size. Embeddings can be added later if measurements justify them.

## ADR-07 EvidenceGraph without a graph database (approved)

A claim has tens of evidence items. A sorted tuple of typed relations, validated against the
store, is enough, serializes deterministically and needs no service.

## ADR-08 Separate coverage, risk and routing (approved)

`expected-results.json` already treats them as independent labels (CLM-SYN-003 is
`undetermined` + `fraud_review` + `high`). `ClaimDecision` keeps three fields and only enforces
cross-field invariants.

## ADR-09 Official schema preservation (approved)

`contracts/evidence-store.schema.json` is read-only. `OfficialEvidenceStore` mirrors it and every
projection is re-validated with `jsonschema`. A test pins the LF-normalized SHA-256 of the schema
and of every official data file.

## ADR-10 Unknown risk is explicit (supervisor decision, M1 review)

`FraudAssessment.status` distinguishes `evaluated`, `incomplete` and `not_assessed`. Approved
policy:

- Internal `not_assessed` and `incomplete` assessments keep `score = None`.
- The official AXA projection may write `fraud.score = 0.0` **only** as a schema-compatibility
  placeholder, always with a first signal starting `FRAUD_RISK_NOT_EVALUATED:`.
- The placeholder is never consumed as an evaluated score. Decision logic reads the snapshot
  (`score = None`, explicit status), never the projection.
- A claim whose fraud risk is not `evaluated` cannot receive an automatic final decision:
  `ClaimDecision` rejects `route = automatic` unless `fraud_assessment_status = evaluated`, so
  such claims always require human review. Only `evaluated` can yield `low`.
- Dashboards and evaluation metrics must call `official_fraud_score_is_measured()` and report
  placeholder values separately from measured scores. Detection uses the marker, not the value,
  because an evaluated score can legitimately be `0.0`.

No scoring rule, weight or threshold exists yet (M3).

## ADR-11 Clause IDs mapped to evidence IDs (approved)

`C-01` → `ev-contract-c-01` with `attributes.clause_id="C-01"`. Citations are evidence IDs only;
clause IDs are derived for evaluation. This satisfies both the `^ev-` pattern and the
`required_citations` labels without touching AXA files.

## ADR-12 Internal store reports, snapshot enforces (M1)

`InternalEvidenceStore` accepts structurally valid drafts with broken references so TrustGate L2
can report each problem with a precise code (`duplicate_identifier`, `reference_invalid`).
`ValidatedEvidenceStore` and `OfficialEvidenceStore` refuse such content. Alternative rejected:
raising inside the internal model, which would hide the problem list behind one exception.

## ADR-13 Snapshot immutability via FrozenDict + digest (M1)

Frozen Pydantic models do not freeze nested dicts. Free-form JSON is converted to a read-only
`dict` subclass (serialization unchanged) and tuples; a SHA-256 digest detects anything that
bypasses this. Alternative rejected: `MappingProxyType`, which Pydantic and `copy.deepcopy`
handle poorly.

The digest is **content-integrity verification only** (supervisor review). It detects accidental
edits and in-process bypasses. It is not a signature: anyone who can edit a snapshot can
recompute it, so it provides no authentication and no proof of origin. No signing
infrastructure is planned.

## ADR-16 Citation existence is not justification (supervisor review)

TrustGate L2 proves that every citation and reasoning reference exists in the validated
snapshot. It does not prove that the cited evidence supports the statement; a decision citing
an unrelated existing evidence item passes L2. That check is L3 semantic validation, planned for
M3. Until then `ValidationResult.levels_checked` never lists L3 and `L3_IMPLEMENTED = False`.

Operational failures with no usable evidence are represented as `StructuredError` entries with
empty `evidence_ids` (in `AgentResult.errors` and `InternalEvidenceStore.agent_failures`) and as
`MissingEvidence` entries. No evidence ID is ever invented for them; L2 rejects any reference to
a non-existent ID.

## ADR-14 Temporal contradictions are not invalid input (M1)

A declaration timestamp before the incident date is kept and left to CrossCheck/FraudDNA. Only
malformed values are `invalid_input`; contradictions are evidence.

## ADR-15 Decision text may not assert confirmed fraud (M1)

`ClaimDecision` rejects phrases such as "fraud confirmed" / "fraude avérée" in the explanation
and reasoning. This enforces `RESULTS_EXPECTATIONS.md` ("aucune décision de fraude ne doit être
présentée comme une certitude"). It is a guard rail, not a complete language filter.

## Unresolved contradictions from M0 (not resolved in code)

No claim-ID-specific exception exists anywhere in the code. The supervisor decided that these
are resolved in M3 through general business rules and evidence materiality analysis, not now.
No fraud threshold or coverage precedence rule is implemented in M1:

1. **CLM-SYN-002.** Label: `undetermined` / `human_review` / `unknown`, cite C-03 (missing repair
   evidence). But the only image (`damage-front-bumper.svg`) shows **no** front damage while the
   claim declares a front impact. A strict CrossCheck may raise a contradiction and push towards
   `fraud_review`. Needed: a precedence rule (proposal: missing required evidence → human review
   before contradiction-based fraud review) and whether a visual contradiction with no estimate
   counts as "material" under C-04.
2. **CLM-SYN-004.** Label: `not_covered` / `automatic` / `low`, cite C-02. But the attached
   estimate describes bodywork (left wing and door, 1850 EUR, dated 2026-11-18) while the claim
   declares an engine failure (3100 EUR, 2026-11-28), and the policy only covers
   `third_party_liability`. Needed: whether an exclusion decided first (C-02) takes precedence
   over documentary contradictions, and whether the fraud assessment must still be `evaluated`
   to report `low` (our contracts require it).
3. **CLM-SYN-003 citations.** `EVALUATOR_GUIDE.md` lists C-04; `expected-results.json` lists
   C-01 and C-04. Proposal: cite both.
4. **Input shapes.** The sample claim references `POL-SYN-001`, absent from `policies.json`.
   Proposal: use the embedded policy fields and record the missing policy record as missing
   evidence.
5. **Fraud thresholds.** Labels are categorical; no numeric threshold is defined anywhere.
