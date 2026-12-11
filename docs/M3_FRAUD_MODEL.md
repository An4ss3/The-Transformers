# M3 FraudDNA Model (`frauddna-v1`)

FraudDNA is a rule-based, explainable **risk index**. It is not a probability and not a
trained classifier. No classifier was trained: only four labeled synthetic claims exist.
A high index means "material contradictions that require a fraud review", never "fraud
proven".

## Formula

```
index = min(1, sum over contributing categories of weight(category))
```

A finding contributes only when all of these hold:

- the rule marks it `fraud_eligible` with a `fraud_category` (rules only do so for
  material contradictions);
- it cites at least one evidence ID;
- no earlier finding of the same category contributed (**category cap**);
- no earlier finding with the same `root_cause` contributed (**root-cause dedup**).

Findings are processed in rule-ID order, so the result is deterministic. The index is
rounded to 4 decimals with Decimal arithmetic.

## Weights

Initial heuristic parameters proposed by the supervisor, not statistically validated:

| Category | Rule(s) | Weight |
|---|---|---|
| financial | FIN-001 | 0.35 |
| temporal | TMP-001 | 0.30 |
| visual | VIS-001, VIS-002, VIS-003 (one counts) | 0.20 |
| documentary | DOC-001 | 0.15 |
| duplication | DOC-002 (explicit reference history only) | 0.10 |

The duplication weight is an M3 addition. It is kept low so that reuse alone never
reaches the high threshold.

## Thresholds

| Index | Concern | Official `fraud_risk` | Route effect |
|---|---|---|---|
| < 0.30 | low | low | automatic possible |
| 0.30 to < 0.65 | intermediate | low | human review (C-04) |
| >= 0.65 | high | high | fraud review (C-04) |

The official risk enum has only `low`, `high` and `unknown`, so intermediate concern is
reported as `low` risk with `human_review`. It stays distinguishable: the internal band is
`ReasoningResult.fraud_concern` and `fraud_concern_level` in `official_decision()`, and the
explanation names it. An intermediate case is never routed automatically (BlindJudge
requires low concern; L3 rejects an automatic route unless the evaluated score is below
0.30).

**Experimental thresholds.** The weights and the 0.30 / 0.65 thresholds are initial
heuristic values, kept unchanged for this release. They were set while the four official
labels were known, and checked only against those cases and the developer-authored
scenarios. They are not calibrated on real claims.

**Exact comparison.** Scores and thresholds are compared as decimals quantized to 4
places (`fraud.dna.score_decimal`), the precision at which the score is computed. Binary
float noise cannot move a score across a threshold: `0.35 + 0.30` is `0.6499999999999999`
as a float, and compares as `0.6500` (high). Tests cover 0.2999, 0.30, 0.6499, 0.65 and
0.6501, and SYN-003 with the financial weight set to 0.3499, 0.35 and 0.3501 (routes:
human review, fraud review, fraud review).

## Assessment completeness

For payable incident types (collision, theft, glass) or an unknown type, a fraud
assessment requires both FIN-001 and TMP-001 to be evaluated against a related repair
document. If either is missing, the assessment is `incomplete`:

- official risk `unknown` (unknown risk is not low risk), score `null`;
- the partial index is kept in the breakdown; if it already reaches 0.65 the risk is `high`;
- the missing inputs are listed (for SYN-002: FIN-001 and TMP-001 need a repair document).

A mechanical-failure exclusion needs no image or estimate to be assessed. Since M5, the
same holds for a payable type that the policy does not cover (e.g. theft without theft
cover): no payment is possible, so repair evidence cannot change the outcome. The
prerequisite stays in force whenever the policy covers the type or the coverages are
unknown.

## What never counts

| Finding | Reason recorded in `FraudBreakdown.ineligible` |
|---|---|
| `not_evaluable` (missing evidence) | missing evidence is not fraud |
| `ambiguous` (minor differences, orientation mismatch, 1-day date gap) | uncertainty, not a material contradiction |
| TMP-002, COV-001 | contractual eligibility, not a fraud indicator |
| VIS-002 on a non-`good` image | contradiction not reliable enough |
| Within-claim duplicate upload, reuse found only in an evaluation set | counted once, no signal |
| Simulated observations (default) | excluded before the rules run |

## Anti-double-counting

- **Category cap.** RB-19 has FIN-001, TMP-001 and a cross-zone visual contradiction that
  both VIS-001 and VIS-002 report. VIS-001 contributes; VIS-002 is suppressed with
  "category cap: visual" (0.35 + 0.30 + 0.20 = 0.85).
- **Root cause.** VIS-001 and VIS-002 share the root cause `visual-location`.
- **Relevance gate.** An unrelated document produces one DOC-001 finding; its amount and
  date are not compared, so FIN-001 and TMP-001 do not add to it (SYN-004: 0.15).

Suppressed findings and their reasons are listed in `FraudBreakdown.suppressed`.

## Official cases

| Claim | Contributions | Index | Status | Risk |
|---|---|---|---|---|
| SYN-001 | none | 0.00 | evaluated | low |
| SYN-002 | none (no repair document) | null (partial 0.00) | incomplete | unknown |
| SYN-003 | FIN-001 0.35 (9800 vs 1850 EUR) + TMP-001 0.30 (estimate 7 days before) | 0.65 | evaluated | high |
| SYN-004 | DOC-001 0.15 (bodywork estimate on a mechanical claim) | 0.15 | evaluated | low |

## Sensitivity

The high threshold can move from 0.50 to 0.65 without changing any evaluated outcome. At
0.70 and 0.75, SYN-003 (0.65) falls below it and is routed to human review instead of
fraud review. The low threshold (0.20 to 0.40) changes no outcome on the current set.
See `M3_EVALUATION.md`.

## Outputs

- Official `FraudAssessment` (M1 contract) in the snapshot: status, score, risk, signals,
  missing inputs, scoring version. Each `FraudSignal` has `rule_id`, `category`,
  `contribution` (= weight), `evidence_ids` and an explanation.
- `FraudBreakdown` (M3, in `ReasoningResult.analysis.fraud_breakdown`): contributions,
  suppressed and ineligible findings, thresholds, concern level, partial score.

L3 recomputes the sum, checks each contribution against the configured weight, checks one
signal per category and checks the risk against the thresholds. It also requires every
signal to be backed by a material consistency issue of the same rule that cites the same
evidence, and a DOC-002 signal to carry a reference-history context that matches the
snapshot evidence. A fabricated signal is rejected.
