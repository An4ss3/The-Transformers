# M3 Evaluation

**Scope and honesty notice.** These are results on a development benchmark: the four
official synthetic claims (whose labels are known and were read while designing the
rules) and 31 developer-authored robustness scenarios. They show that the rules behave as
specified on these cases. They are **not** a measure of real-world accuracy, and the
fraud metrics on four plus a few dozen synthetic cases have no statistical weight. No API
call is made (`external_api_calls: 0`).

Run:

```
uv run python scripts/m3_evaluate.py     # writes results/m3/evaluation.json
uv run python scripts/m3_reason.py       # per-claim results in results/m3/deterministic/
uv run python scripts/m3_reason.py --fixtures   # M2 mock fixtures, SIMULATED images
```

Expected results are loaded only by `evaluation/m3/runner.py` and tests. Production code
never reads them and contains no case ID.

## Benchmarks

| Benchmark | Source | Labels |
|---|---|---|
| official | M2 deterministic extraction of the official claims (`official_handoffs()`) | `data/synthetic-dataset/expected-results.json` |
| m2_mock_simulated | committed M2 handoff fixtures; image observations are mock (simulated) and included on purpose | same |
| robustness | `evaluation/m3/scenarios.py`, RB-01 to RB-31 | `evaluation/m3/robustness_expectations.json` |

CLM-DEMO-001 has no label. It is reported but not scored:
undetermined / human_review / low (no incident type; policy POL-SYN-001 does not resolve).

## Official cases

| Claim | Expected | M3 | Index | Eligible | Clauses | Match |
|---|---|---|---|---|---|---|
| SYN-001 | covered / automatic / low / 1550 | covered / automatic / low | 0.00 | 1550.00 (1850 - 300) | C-01, C-05 | yes |
| SYN-002 | undetermined / human_review / unknown | undetermined / human_review / unknown (incomplete) | null | - | C-03 | yes |
| SYN-003 | undetermined / fraud_review / high | undetermined / fraud_review / high | 0.65 | - | C-01, C-04 | yes |
| SYN-004 | not_covered / automatic / low | not_covered / automatic / low | 0.15 | - | C-02 | yes |

The m2_mock_simulated benchmark gives the same four outcomes with simulated image
evidence included.

## Metrics

Each benchmark separates **decision scenarios** (an insurance outcome is expected) from
**pipeline scenarios** (a rejection or an error is the expected outcome). Decision
metrics use decision scenarios only. Pipeline scenarios test TrustGate and error handling;
they are not insurance-decision accuracy.

| Metric | official | m2_mock_simulated | robustness |
|---|---|---|---|
| Scenario success (all checks) | 4/4 | 4/4 | 31/31 |
| Decision scenarios / pipeline scenarios | 4 / 0 | 4 / 0 | 28 / 3 |
| Decision success | 4/4 | 4/4 | 28/28 |
| Coverage decision accuracy | 4/4 | 4/4 | 28/28 |
| Routing accuracy | 4/4 | 4/4 | 28/28 |
| Eligible amount accuracy | not labelled | not labelled | 12/12 |
| Automatic decision accuracy (of decisions finalized automatically) | 2/2 | 2/2 | 15/15 |
| Review rate (human or fraud review) | 2/4 | 2/4 | 13/28 |
| Unknown fraud assessments (incomplete) | 1/4 (SYN-002) | 1/4 | 2/28 (RB-06, RB-09) |
| Intermediate concern cases | 0 | 0 | 2 (RB-08, RB-12) |
| Fraud labels high / low / unknown (excluded) | 1 / 2 / 1 | 1 / 2 / 1 | 1 / 25 / 2 |
| Fraud confusion TP / FP / FN / TN | 1 / 0 / 0 / 2 | 1 / 0 / 0 / 2 | 1 / 0 / 0 / 25 |
| Fraud precision / recall / F1 | 1.0 / 1.0 / 1.0 | 1.0 / 1.0 / 1.0 | 1.0 / 1.0 / 1.0 |
| Invalid citation rate (engine decisions) | 0/4 | 0/4 | 0/28 |
| L3-validated decisions | 4/4 | 4/4 | 28/28 |
| Expected validation failures, matched | none | none | 3/3 |
| Unexpected rejections / errors | 0 / 0 | 0 / 0 | 0 / 0 |
| Latency mean / p95 / n (ms) | 3.6 / 4.2 / 4 | 4.3 / 4.8 / 4 | 3.7 / 5.5 / 31 |

The positive fraud class is "fraud review expected". Each benchmark has exactly **one**
positive case (SYN-003; RB-19 in robustness), so precision, recall and F1 of 1.0 mean
"the one positive was caught and no negative was flagged". They carry no statistical
weight. Official labels give no eligible amount field, so amount accuracy is only scored
on robustness (the SYN-001 amount of 1550 EUR matches the brief).

**Confusion matrices (robustness, 28 decision scenarios).** Every case is on the diagonal:

| Coverage | expected covered | expected not_covered | expected undetermined |
|---|---|---|---|
| predicted covered | 12 | 0 | 0 |
| predicted not_covered | 0 | 4 | 0 |
| predicted undetermined | 0 | 0 | 12 |

| Route | expected automatic | expected human_review | expected fraud_review |
|---|---|---|---|
| predicted automatic | 15 | 0 | 0 |
| predicted human_review | 0 | 12 | 0 |
| predicted fraud_review | 0 | 0 | 1 |

Official (4 cases): coverage covered 1, not_covered 1, undetermined 2; route automatic 2,
human_review 1, fraud_review 1; all on the diagonal.

**Denominator reconciliation (robustness).** 31 scenarios = 28 decision scenarios (all
`decided` and L3-validated) + 3 pipeline scenarios: RB-29 (corrupted candidate, rejected
at L2), RB-31 (corrupted candidate, rejected at L3) and RB-30 (empty evidence, `error`,
no candidate). The earlier report gave the invalid-citation rate as 0/29: that
denominator wrongly included RB-30, which has no decision, and excluded the two corrupted
candidates on purpose. The corrected denominator is the 28 engine decisions. The rate is
still 0.

Latency is wall-clock on a developer laptop (Windows, Python 3.12) for the full offline
M3 pipeline per claim. It varies between runs by a few milliseconds and is not in the
committed artifact.

## Artifacts

- `results/m3/benchmark.json` (committed): per-case outcomes (expected, actual, concern,
  fraud status, signals, cited clauses, validation status, rejection level, checks) and
  aggregate metrics for the three benchmarks, plus the ablation and threshold
  sensitivity. It contains no evidence text, snapshot, path or latency, and is
  deterministic: `tests/m3/test_service_replay_whatif.py` regenerates it and fails if it
  differs.
- `results/m3/evaluation.json` and `results/m3/<source>/` (local, ignored): full runtime
  output including snapshots and latency.

## Robustness scenarios

| ID | Scenario | M3 outcome |
|---|---|---|
| RB-01 | Valid covered collision with matching image | covered / automatic / low |
| RB-02 | Mechanical failure, collision cover, no document | not_covered / automatic / low |
| RB-03 | Incident on the policy end date (inclusive) | covered / automatic / low |
| RB-04 | Incident outside the policy period | not_covered / automatic / low |
| RB-05 | Unknown policy | undetermined / human_review / low |
| RB-06 | Missing estimate, image only | undetermined / human_review / unknown |
| RB-07 | Missing image, consistent estimate | covered / automatic / low |
| RB-08 | Material amount mismatch only (0.35) | undetermined / human_review / low |
| RB-09 | Estimate in USD | undetermined / human_review / unknown |
| RB-10 | Contradictory estimate totals | undetermined / human_review / low |
| RB-11 | Estimate 1 day before the incident | covered / automatic / low |
| RB-12 | Estimate 20 days before (0.30) | undetermined / human_review / low |
| RB-13 | Visual agreement at exact part level | covered / automatic / low |
| RB-14 | Orientation mismatch (live-derived), independent sources agree | covered / automatic / low |
| RB-15 | Orientation mismatch without confirmation | undetermined / human_review / low |
| RB-16 | Claimed region not visible | covered / automatic / low |
| RB-17 | Low-quality image showing no damage | covered / automatic / low |
| RB-18 | Duplicate upload of the same estimate | covered / automatic / low |
| RB-19 | Amount + chronology + cross-zone visual (0.85) | undetermined / fraud_review / high |
| RB-20 | Unrelated bodywork estimate, mechanical claim, no collision cover | not_covered / automatic / low |
| RB-21 | Same, with collision cover | not_covered / human_review / low |
| RB-22 | Estimate reused from another claim in the reference history (0.10) | undetermined / human_review / low |
| RB-23 | Same reuse, only in an evaluation set | covered / automatic / low |
| RB-24 | Deductible larger than the repair amount | covered / automatic / low, eligible 0.00 |
| RB-25 | Declared minor, observed severe (0.20) | undetermined / human_review / low |
| RB-26 | Theft with theft cover, no defining clause | undetermined / human_review / low |
| RB-27 | Cross-zone contradiction alone (0.20) | undetermined / human_review / low |
| RB-28 | Simulated observation contradicting the claim | covered / automatic / low (ignored) |
| RB-29 | Invented citation injected | rejected at L2 |
| RB-30 | Empty evidence | error (no decision) |
| RB-31 | Wrong eligible amount injected | rejected at L3 |

**Expectation history.** `robustness_expectations.json` was written before the first
evaluation run. On that run RB-22 did not match: the judge, which does not have the
`ReferenceIndex`, lost the DOC-002 finding and produced `covered`, which L3 then rejected.
The fix was a code change (`_restore_external` in `reasoning/analysis.py` restores
external-context findings from the snapshot's consistency issues). The expectation was not
edited.

## L3 mutation tests

Each mutation is applied to a valid decision; the original passes L3 and every mutation is
rejected (`tests/m3/test_judge_and_trustgate.py`):

| Mutation | L3 message (excerpt) |
|---|---|
| Unrelated evidence cited under C-05 | "not relevant to rule C-05" |
| covered changed to not_covered | "not_covered without a recomputable reason" |
| Eligible amount 1550 changed to 1850 | "eligible amount 1850.00 != recomputed 1550.00" |
| Forced automatic route with unresolved blocker | "automatic coverage with unresolved ..." |
| Altered fraud contribution | "configured weight is 0.35" |
| C-02 cited on a collision, unknown rule, inflated confidence | rejected (precondition, catalog, "confidence exceeds") |
| Intermediate-concern case forced to covered / automatic | "automatic route requires an evaluated low-concern fraud assessment" |
| DOC-002 fraud signal with no backing issue | "not backed by a material DOC-002 consistency issue" |
| DOC-002 signal backed by an issue without reference-history context | "reuse signal is unsupported" |
| Judge output corrupted inside `reason_claim()` | `status="rejected"`, `decision=None`, `official_decision()` returns `None` |
| Gate that skips L3, inside `reason_claim()` | `status="rejected"`: "TrustGate L3 semantic validation did not run" |

These are in `tests/m3/test_judge_and_trustgate.py` and `tests/m3/test_closure.py`.

## Ablation: visual matching

Five visual scenarios (RB-13, RB-14, RB-15, RB-19, RB-27), comparing naive exact
part-string matching with Hierarchical Evidence Matching:

| Mode | False contradictions | Material contradictions detected | Decisions correct |
|---|---|---|---|
| exact | 2/3 (67%) | 2/2 | 4/5 |
| hierarchical | 0/3 (0%) | 2/2 | 5/5 |

Exact matching flags the orientation-only cases (RB-14, RB-15) as contradictions. On RB-14
this blocks a claim that independent sources confirm. Hierarchical matching keeps both
real cross-zone contradictions.

## Threshold sensitivity

Official plus robustness cases (35 scenarios; 32 decision scenarios with a route), varying
the thresholds:

| High threshold | Scenario success | Route correct | Fraud F1 | False positives |
|---|---|---|---|---|
| 0.50 to 0.65 | 35/35 | 32/32 | 1.0 | 0 |
| 0.70, 0.75 | 34/35 | 31/32 | 0.667 | 0 |

At 0.70 or above SYN-003 (index 0.65) goes to human review instead of fraud review. The low
threshold (0.20, 0.30, 0.40) changes no result. The chosen values (0.30 / 0.65) are inside
the stable range but sit exactly on SYN-003's index, so the margin on the high side is zero.

## Live extraction

No live M2 handoff artifact is stored, so `live_extracted` is `available: false`. The one
live observation (right_rear_door vs a left front door) is reproduced as RB-14.
