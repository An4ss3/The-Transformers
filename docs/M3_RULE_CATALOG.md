# M3 Rule Catalog (`m3-rules-v1`)

Every CrossCheck rule returns a `RuleFinding` with one outcome:

| Outcome | Meaning |
|---|---|
| `consistent` | Evidence agrees |
| `ambiguous` | Difference or uncertainty that is not material; never fraud-eligible |
| `contradictory` | Material contradiction backed by cited evidence |
| `not_evaluable` | A prerequisite is missing (listed in `missing_prerequisites`); never a fraud signal |
| `not_applicable` | The rule does not concern this claim |

A finding also records `materiality` (none, minor, material), `blocking` (prevents an
automatic decision), `fraud_eligible`, `fraud_category`, `root_cause` (for
de-duplication), `evidence_ids`, `limitations` and `details`. Only `contradictory`
findings can be fraud-eligible. Contractual rules (TMP-002, COV-001) are never fraud
signals. All numeric parameters come from `reasoning/config.py`.

## FIN-001 Financial consistency (financial, weight 0.35)

Compares the declared amount with the documented repair amount of a **related** document.

| Condition | Outcome |
|---|---|
| No declared amount, or no related document amount | not_evaluable |
| Document states contradictory totals, or several documents disagree | ambiguous, blocking |
| Currency missing on the document (EUR is never assumed) or different from the declared currency | not_evaluable, blocking |
| difference <= 10 EUR **or** relative <= 5% | consistent |
| relative >= 25% (+20% if the document is HT) **and** absolute >= 250 EUR | contradictory, material, fraud-eligible |
| otherwise | ambiguous (minor) |

The relative difference is computed against the documented amount. Rationale: small
differences come from rounding, fees or VAT; requiring both thresholds keeps a 300 EUR
difference on a 10 000 EUR repair, or a 40% difference on 100 EUR, from being flagged.

## TMP-001 Chronology (temporal, weight 0.30)

Compares the incident date with the estimate date of each related document (the worst
gap is used).

| Condition | Outcome |
|---|---|
| Incident date or related estimate date missing | not_evaluable |
| Estimate on or after the incident | consistent |
| Estimate 1 day before (grace, `grace_days=1`) | ambiguous (administrative difference) |
| Estimate more than 1 day before | contradictory, material, fraud-eligible |

## TMP-002 Policy period (contractual)

| Condition | Outcome |
|---|---|
| Incident date or policy start/end missing | not_evaluable, blocking |
| start <= incident <= end (inclusive bounds) | consistent |
| outside | contradictory, material, **not** a fraud signal (C-01 condition not met) |

## COV-001 Coverage applicability (contractual)

Maps the incident type to the required coverage (`collision` -> `collision_damage`,
`theft` -> `theft`, `glass` -> `glass`; `mechanical_failure` and `other` have none).

| Condition | Outcome |
|---|---|
| Incident type unknown | not_evaluable, blocking |
| Policy coverages unknown or conflicting between sources | not_evaluable, blocking |
| Required coverage present | consistent |
| Required coverage absent, or no clause grants it | contradictory (contractual non-coverage, not fraud) |

## DOC-001 Repair compatibility and relevance gate (documentary, weight 0.15)

Checks that a repair document relates to the declared event. One DOC-001 finding per
claim: the most severe document result, with the others kept in `details`.

| Condition | Outcome |
|---|---|
| No repair document | not_applicable |
| Document lists no parts or operations, or incident type unknown | not_evaluable |
| Mechanical failure + bodywork-only parts, no diagnosis or labour | contradictory, material, fraud-eligible; document marked unrelated |
| Collision + bodywork parts outside every declared zone | contradictory, material, fraud-eligible |
| Collision + bodywork in a declared zone | consistent |
| Glass with a glass part | consistent; otherwise ambiguous |
| Other combinations | ambiguous |

**Relevance gate.** When every document is unrelated, FIN-001 and TMP-001 become
`not_applicable` ("its amount and date are not compared"). This avoids counting one bad
document three times (SYN-004 scores 0.15, not 0.80).

## DOC-002 Duplicate and reused attachments (duplication, weight 0.10)

Duplicates are detected by estimate reference (documents) and SHA-256 (images).
Duplicates are counted once in every other rule.

| Condition | Outcome |
|---|---|
| Reuse in another claim of an explicit `reference_history` index | contradictory, material, fraud-eligible, blocking |
| Duplicate within the claim, or reuse found only in an `evaluation_set` index | ambiguous, minor, no fraud signal |
| No duplicate, index supplied | consistent |
| No duplicate, no index | not_evaluable (cross-claim reuse not checked) |

Reuse is an indicator to verify, never proof.

The contradictory finding cites the evidence holding the matched value (the estimate
reference, or the image evidence carrying the SHA-256). Its consistency issue stores the
reference-history context (key, other claim IDs, index kind, evidence ID) as canonical JSON
after `Reference-history context:`, because the M1 `ConsistencyIssue` has no details field.
BlindJudge has no index and restores the finding from this issue only after
`verify_reuse_issue()` confirms that each key equals the value of the cited evidence and
names another claim. An issue that fails the check is restored as `ambiguous`, blocking
and not scored, which sends the claim to human review.

## VIS-001 Hierarchical Evidence Matching (visual, weight 0.20)

Matches each observed damaged part to the claimed parts and zones (from the claim form and
from related repair documents) through the part hierarchy in `consistency/hierarchy.py`.
The best level over all observations is used:

| Level | Example | Outcome |
|---|---|---|
| exact | `rear_bumper` observed, `rear_bumper` claimed | consistent |
| zone | `rear_bumper` observed, zone `rear` claimed | consistent |
| orientation | `right_rear_door` observed, `left_front_door` claimed | ambiguous, never fraud-eligible; blocking unless two or more independent stated sources agree on the claimed location |
| cross_zone, claimed region not visible | front damage observed, rear claimed but not photographed | ambiguous, blocking (image of the claimed region requested) |
| cross_zone, claimed region visible | front damaged, rear visible | contradictory, material, fraud-eligible |

Orientation (left/right, front/rear) is treated as unreliable because the live Gemini
smoke test reported `right_rear_door` for an image of a left front door (see
`docs/M2_LIVE_VALIDATION.md`). Naive exact matching (`visual_matching="exact"`) exists only
for the ablation in `M3_EVALUATION.md`.

| Precondition | Outcome |
|---|---|
| No image or all images excluded (simulated) | not_evaluable |
| No usable image (quality not good/acceptable) | not_evaluable |
| No claimed part or zone | not_evaluable |
| No observed damage | not_evaluable (presence is VIS-002) |

## VIS-002 Damage presence (visual)

For each claimed zone: damage visible, visible without damage, or not observable.

| Condition | Outcome |
|---|---|
| Damage visible in a claimed zone | consistent |
| A claimed zone is visible with no damage | contradictory, material; fraud-eligible only when all images are `good` quality |
| Claimed zone not visible or inconclusive | not_evaluable (absence is not concluded) |

## VIS-003 Severity (visual)

Ordinal gap between declared and observed severity.

| Gap | Outcome |
|---|---|
| 0 | consistent |
| 1 (adjacent) | ambiguous |
| >= 2 | contradictory, material, fraud-eligible |

## Contract clause applicability

`retrieval/applicability.py` ranks clauses with BM25 (relevance only) and decides each
clause with deterministic rules:

| Clause | Rule |
|---|---|
| C-01 | applicable for a collision with collision cover in period and no unresolved blocker; denies coverage outside the period; missing information without dates; ambiguous with an unresolved blocking finding |
| C-02 | exclusion for a mechanical failure without an insured collision |
| C-03 | missing information for a payable or unknown incident type when the incident description or a related repair estimate with an amount is absent |
| C-04 | fraud review at high concern; human review at intermediate or unknown concern with signals; not applicable at low concern |
| C-05 | applies the deductible when the repair amount and deductible are known |

## Reasoning catalog (`decision/catalog.py`)

Each reasoning item of a decision names a rule. L3 checks its citations against this
catalog:

| Rule | May cite | Must cite |
|---|---|---|
| COV-001 | incident type, coverages, policy ID, description; C-01, C-02 | one of those fields |
| C-01 | coverage/date fields and signal fields; C-01 | C-01 and incident type or coverages |
| TMP-002 | incident date, policy dates; C-01 | C-01 and incident date |
| C-02 | incident type, coverages, repair parts/operations, document type; C-02 | C-02 and incident type |
| C-03 | description, amounts, document type, observation, incident type; C-03 | C-03 and one of description, declared amount, incident type |
| C-04 | signal fields; C-04 | C-04 and a signal field |
| C-05 | repair amount, deductible, declared amount; C-05 | C-05, repair amount and deductible |
| FRAUD-DNA | signal fields and coverages | one of those fields |
