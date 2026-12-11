# M3 - Reasoning & Decision Intelligence

M3 turns the M2 extraction handoff into a validated `ClaimDecision`. It is deterministic,
offline (no provider or API call) and explainable: every conclusion is a rule outcome
that cites evidence IDs. The design principle is **reason over evidence, never over
unsupported assumptions**: a missing fact makes a rule `not_evaluable`, never `consistent`
and never a fraud signal.

Related documents: [rule catalog](M3_RULE_CATALOG.md), [fraud model](M3_FRAUD_MODEL.md),
[evaluation](M3_EVALUATION.md), [M4 handoff](M3_HANDOFF.md).

## Pipeline

```
ExtractionHandoff / InternalEvidenceStore            (M2 output, M1 contracts)
  -> contract evidence      retrieval/contract.py     parse C-01..C-05 into Evidence
  -> facts                  reasoning/facts.py        semantic view of the evidence
  -> CrossCheck rules       consistency/crosscheck.py FIN/TMP/VIS/DOC/COV findings
  -> clause applicability   retrieval/applicability.py BM25 + rule-based effect
  -> FraudDNA               fraud/dna.py              weighted, de-duplicated index
  -> EvidenceGraph          consistency/graph.py      supports/contradicts relations
  -> snapshot               evidence/snapshot.py      frozen, digested (M1)
  -> BlindJudge             decision/blind_judge.py   decide(snapshot) only
  -> TrustGate L1+L2+L3     trust/gate.py + trust/semantic.py
  -> Resolution Advisor     reasoning/advisor.py      next actions
  -> Replay manifest        reasoning/replay.py
```

`reasoning/service.reason_claim()` runs these steps. `reasoning/whatif.what_if()` re-runs
them on hypothetical evidence. `reasoning/output.official_decision()` projects a result to
the official decision format of `RESULTS_EXPECTATIONS.md`.

## Modules

| Module | Responsibility |
|---|---|
| `reasoning/config.py` | `ReasoningConfig`: every weight, threshold and tolerance; `config_hash()`; `RULES_VERSION = "m3-rules-v1"`, `scoring_version = "frauddna-v1"` |
| `reasoning/facts.py` | `build_facts()`: typed view (`CaseFacts`) of evidence by semantic field; documents, images and observations; policy facts with source conflicts; simulated evidence filtered unless enabled |
| `retrieval/contract.py` | Parses the synthetic policy into `ContractClause`s and contract `Evidence` (`ev-contract-c-0N`, `source_ref` with clause and line) |
| `retrieval/bm25.py` | Deterministic BM25 with French/English synonym expansion; ties broken by clause ID |
| `retrieval/applicability.py` | Hybrid Contract Intelligence: BM25 ranks clause relevance; deterministic rules decide applicability (`applicable`, `exclusion`, `missing_information`, `ambiguous`, `not_applicable`) and effect |
| `consistency/hierarchy.py` | Part hierarchy (part, orientation, zone) for Hierarchical Evidence Matching |
| `consistency/crosscheck.py` | The CrossCheck rules; `ReferenceIndex` for explicit cross-claim reuse |
| `consistency/graph.py` | Operational EvidenceGraph: one relation per finding (`rel-<rule>-<8hex>`) |
| `fraud/dna.py` | FraudDNA index, official `FraudAssessment`, explainable `FraudBreakdown` |
| `decision/catalog.py` | Which evidence fields and clauses each reasoning rule may and must cite |
| `decision/blind_judge.py` | `RuleBasedBlindJudge.decide(snapshot)`; eligible amount |
| `trust/semantic.py` | `RuleSemanticValidator`, the L3 semantic check, injected into the M1 TrustGate |
| `reasoning/analysis.py` | Pure `analyze()` used both before the snapshot and by the judge on the snapshot |
| `reasoning/advisor.py` | Resolution Advisor (`RecommendedAction`) |
| `reasoning/service.py` | `reason_claim()` orchestration and `ReasoningResult` |
| `reasoning/replay.py` | Decision Replay manifest and `replay()` |
| `reasoning/whatif.py` | What-If simulation |
| `reasoning/output.py` | Official-style decision projection |

## Key design choices

**Blindness.** `RuleBasedBlindJudge.decide()` receives only the frozen
`ValidatedEvidenceStore`. It re-runs the pure `analyze()` on the snapshot evidence, with the
stored fraud assessment and stored consistency issues, and does not read any precomputed
in-memory analysis. Findings that depend on outside context (DOC-002 cross-claim reuse
needs the `ReferenceIndex`) are restored from the snapshot's high-severity consistency
issues, so the judge's decision matches the pre-snapshot analysis and replays.

**Decision precedence** (first matching branch wins, in `decide_from_analysis`):

1. Incident type unknown -> `undetermined` (COV-001).
2. C-02 exclusion (mechanical failure without an insured collision) -> `not_covered`. If
   DOC-001 contests the declaration and the policy has collision cover, the route is blocked
   from automatic.
3. COV-001 contradictory (the required coverage is missing) -> `not_covered`.
4. Coverage unknown or contradictory -> `undetermined`.
5. Incident type with coverage but no defining clause (e.g. theft) -> `undetermined`.
6. Incident outside the policy period (TMP-002, C-01) -> `not_covered`.
7. Policy period unknown -> `undetermined`.
8. High fraud concern -> `undetermined`, C-04.
9. C-03 evidence requirement not met -> `undetermined`.
10. A blocking cross-modal finding is unresolved (C-01 ambiguous) -> `undetermined`.
11. Deductible unknown (C-05 not applicable) -> `undetermined`.
12. Fraud assessment incomplete (e.g. estimate without a date) -> `undetermined` (M5: a
    payment is never confirmed while the risk is unknown).
13. Otherwise `covered`, eligible amount per C-05.

Whenever the route is `fraud_review`, the decision also cites C-04, including when
coverage is refused for a contractual reason (M5 correction).

Routing: high official risk -> `fraud_review`; `automatic` only when the coverage decision
is determined, nothing blocks, the fraud assessment is `evaluated` and the concern is low;
otherwise `human_review`.

**Eligible amount.** `min(declared, documented) - deductible`, floored at 0, Decimal
arithmetic rounded half-up to cents. The declared amount caps the payment; the documented
amount is the supported cost.

**Confidence.** The lowest confidence among cited case evidence, halved when the route is
not automatic. It is a provenance-quality indicator, not a calibrated probability.

**Simulated evidence.** Mock (simulated) observations are excluded by default
(`include_simulated_evidence=False`). The M2 mock-fixture evaluation opts in, and every
such result carries `simulated_evidence_included=True`.

**No shared contract changes.** The M1 contracts (`core/`, `evidence/`, `trust/gate.py`,
`decision/judge.py`) are unchanged. L3 is injected through the existing
`semantic_validator=` parameter; M1's `L3_IMPLEMENTED=False` constant is left as is, and
`trust/semantic.py` exposes `L3_SEMANTIC_VALIDATOR_IMPLEMENTED = True`.

## TrustGate L3

`RuleSemanticValidator.validate(decision, snapshot)` returns the list of L3 issues
(empty on success). It recomputes what it needs from the
snapshot evidence, clauses and stored assessments. It does not call the judge, so a judge
error is caught instead of repeated. Check families:

| Check | Rejects |
|---|---|
| L3-RULE | a reasoning rule absent from the catalog |
| L3-CITE | a citation that exists but is irrelevant to its rule; a rule missing a required citation |
| L3-COVERAGE | `covered` without collision, collision cover, in-period incident, repair amount, C-01/C-05, or with high risk or a material contradiction; `not_covered` without a recomputable reason; C-02 cited when its precondition fails; `undetermined` without a blocking reason (a covered incident type without a defining clause counts as one since M5) |
| L3-FRAUD | score not equal to the sum of contributions; a contribution not equal to its configured weight; two signals in one category; risk inconsistent with thresholds; a signal without a material consistency issue of its rule; a DOC-002 signal whose reference-history context does not match the snapshot |
| L3-ROUTE | high risk not routed to fraud review; automatic without evaluated low concern; automatic C-02 exclusion contested by a document when the policy covers collision (M5) |
| L3-AMOUNT | eligible amount not equal to the recomputed value |
| L3-CONF | confidence above the lowest cited case-evidence confidence |

Limits: L3 validates a decision against the M3 rule catalog and the evidence. It cannot
tell whether the evidence itself is true, and it shares the evidence vocabulary with the
judge.

**Enforcement.** `reason_claim()` always passes `RuleSemanticValidator` to the gate, and
returns `status="decided"` only when the validation is valid **and** lists L3 among the
levels checked; otherwise the candidate is returned as `rejected_decision`. M4 should test
`ReasoningResult.l3_validated` (or `validation_status == "l3_validated"`), not M1's
`L3_IMPLEMENTED` constant, which stays `False` because L3 is injected.
`official_decision()` returns `None` for any result that is not L3-validated.

## Resolution Advisor

`recommend(analysis, decision, missing)` maps each blocking or contradictory finding and each
missing requirement to a `RecommendedAction` with a priority, the reason, the requested
information, and the blocker it could resolve (not a promised outcome). Example for
SYN-003: verify the amount difference, investigate the listed indicators (stated as
indicators, not proof), and confirm the estimate's relation to the accident.

## Decision Replay

`reason_claim()` records a `ReplayManifest`: snapshot digest, judge version, rules version,
scoring version, configuration hash, contract file hash, clause-evidence hash,
reference-index hash and decision digest. `replay(snapshot, manifest, config, *,
contract=None, reference_index=None, check_reference_index=False)` re-runs the judge.
`kind` is `identical_replay` when every compared input matches; `identical` also requires
the same decision digest. Any changed input gives `new_scenario` with the differences:
"snapshot digest differs" (any evidence, issue or fraud change), "contract clause evidence
differs", "contract file differs", "rule configuration differs", "reference index
differs", "judge version differs".

## What-If

`what_if(original, changes)` applies `AddRepairEstimate`, `ReplaceValue` or
`AddObservation` to a copy of all original case evidence (visual observations included)
and re-runs the whole engine, TrustGate L3 included. Integrity rules:

- Only supplied values exist. `AddRepairEstimate` has no default currency, date, parts or
  amount basis; an estimate without a currency is not compared (FIN-001 not evaluable),
  and one without a date leaves the fraud assessment incomplete (risk unknown).
- The original configuration and reference index are reused, so simulated evidence or a
  claim-history finding of the original stays in the scenario. `config_changed` flags an
  explicit change.
- `removed_material_findings` lists every material finding of the original that the
  scenario no longer reports (for example FIN-001 after replacing the declared amount).
- The original snapshot and decision are immutable; their digests are recorded in the
  comparison.
- Hypothetical evidence has IDs `ev-whatif-*`, `attributes.hypothetical=True`, claim text
  prefixed `[HYPOTHETICAL]` and `derived_rule` provenance (`WHATIF`). Any result built on
  such evidence has `hypothetical=True`, and its explanation starts with
  `[HYPOTHETICAL SCENARIO - not a claim decision]`.

Examples: SYN-002 plus an estimate of 4200 EUR dated 2026-11-21 for `front_bumper` gives
covered / automatic / 3700 EUR. That is the same rule path as SYN-001: amount equals the
declared amount, estimate after the incident, part in the declared front zone, no image
observation available in deterministic mode. With the amount only, the result is
human review with fraud risk unknown. On the simulated-fixture version of SYN-002, the
image contradiction (VIS-002) is preserved and the scenario stays undetermined /
human review. SYN-003 with the declared amount replaced by 1850 gives a 0.30 index,
intermediate concern and human review; FIN-001 is listed as removed and TMP-001 remains.

## Limitations

- The rules and weights are heuristics fitted to a four-claim synthetic dataset and a
  developer-authored robustness set. They are not validated on real claims.
- Only C-01 defines a coverage condition (collision). Other incident types with coverage
  (theft, glass) are `undetermined` because the contract has no clause for them.
- DOC-002 cross-claim reuse is checked only against an explicit `ReferenceIndex`; none is
  provided for the official cases. The judge can verify that a stored reuse issue matches
  the snapshot evidence, but not that the other claim IDs really exist in the history;
  that needs the index itself (`replay(..., reference_index=...)` compares its hash).
- In deterministic mode, images are not analysed (no observation), and an automatic
  decision does not require one. This matches the official SYN-001 label.
- Visual rules depend on M2 vision observations; live vision is the only non-simulated
  image source and is not used in the offline evaluation.
- BM25 ranks relevance only; it never decides coverage.
