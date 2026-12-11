# M5 - Evaluation, Security, Robustness and Performance

All numbers come from `uv run python scripts/m5_benchmark.py` (offline, no Gemini request)
and are stored in `results/m5/`. The separate release gate (16 frozen boundary cases,
`scripts/m5_evaluate.py --out FILE`) is described in `docs/M5_HANDOFF.md`; its results are
never merged with the tables below. The genuine live run executed once by the project owner
is analysed in `docs/M5_LIVE_BENCHMARK.md` (preserved in `results/m5/live-baseline/`). Every dataset is synthetic. No result here is a measure
of real-world accuracy. Benchmarks are reported separately and never merged.

## Datasets

| Benchmark | Cases | Fraud positives | Provenance | Labels |
|---|---|---|---|---|
| Official, deterministic | 5 (4 labelled) | 1 | AXA synthetic claims; raw path, no image observation | `expected-results.json` (known during development) |
| Official, simulated vision | 5 (4 labelled) | 1 | same claims; image evidence SIMULATED (scripted MockProvider) | same |
| Genuine live (one run) | 5 (4 labelled) | 1 | official claims, `gemini-4-hydrogen`; vision succeeded on 1 of 4 image claims (5 x HTTP 503) | `expected-results.json` |
| M3 robustness | 31 (28 decision, 3 pipeline) | 1 | developer-authored, evidence level | frozen in M3 |
| M5 visual negative controls | 16 | 2 | developer-authored, evidence level, written after the live SYN-001 inspection | frozen before the first run (`evaluation/m5/controls/freeze.json`) |
| M5 generalization | 44 (37 holdout, 7 dev) | 7 (6 holdout) | developer-authored by the implementing agent, raw path | frozen before the first run (`freeze.json`) |

The generalization scenarios are written as raw files (claim JSON, policy register, repair
estimate text, the official SVG drawings) and go through normalization, M2 extraction, M3
reasoning and TrustGate L1/L2/L3. They are **not independent**: the author knew the rules.
Composition: 14 covered, 9 exclusions, 4 incomplete, 6 ambiguous, 7 fraud, 4 single
anomalies; 22 expected automatic, 15 human review, 7 fraud review. Dataset SHA-256 (LF):
`3edc6043931d161c6f32f9554027cfe5892b9763f16d4f8618e28553dec3167f`.

## Results

### Coverage and routing

| Metric | Official det. | Official sim. | Robustness | Gen. holdout | Gen. dev | Gen. all |
|---|---|---|---|---|---|---|
| Full success (all checks, incl. pipeline failures) | 4/4 | 4/4 | 31/31 | **37/37** | 5/7 | 42/44 |
| Coverage accuracy | 4/4 | 4/4 | 28/28 | 37/37 | 7/7 | 44/44 |
| Routing accuracy | 4/4 | 4/4 | 28/28 | 37/37 | 6/7 | 43/44 |
| Automatic processing rate | 2/5 | 2/5 | 15/28 | 19/37 | 3/7 | 22/44 |
| Automatic decision accuracy | 2/2 | 2/2 | 15/15 | 19/19 | 3/3 | 22/22 |
| Human review rate | 2/5 | 2/5 | 12/28 | 12/37 | 4/7 | 16/44 |
| Fraud review rate | 1/5 | 1/5 | 1/28 | 6/37 | 0/7 | 6/44 |
| Eligible amount correct (contractual calculation) | 1/1 (brief) | 1/1 | 12/12 | 12/12 | 2/2 | 14/14 |
| Required clauses cited | 4/4 | 4/4 | - | 37/37 | 7/7 | 44/44 |
| L3-validated | 5/5 | 5/5 | 28/28 | 37/37 | 7/7 | 44/44 |

Genuine live (one run, official claims): 3/4 labels, 5/5 published and L3-validated; see
`docs/M5_LIVE_BENCHMARK.md` for why the 3/4 says little about live vision. Visual negative
controls: 15/16 (NC-15 mismatch, see Limitations).

Generalization coverage confusion (all 44): perfectly diagonal (covered 14, not covered
10, undetermined 20). Routing per class (all 44): automatic precision 22/22, recall 22/22;
human review precision 15/16, recall 15/15; fraud review precision 6/6, recall 6/7.
Matrices: `results/m5/coverage-confusion-matrix.json`, `routing-confusion-matrix.json`,
figures `routing-confusion-*.png`, `coverage-confusion-holdout.png`.

### Fraud investigation routing

Positive = the scenario requires a fraud review (not proof of fraud). An abstention
(`unknown` risk) is never a correct prediction: on a positive case it is a false negative,
on a negative case it is reported as an abstained negative and is **not** a true negative
(corrected in the live follow-up; the earlier tables counted it in TN). Precision, recall
and F1 are unchanged by the correction; TN and specificity are.

| Benchmark | Pos / neg | TP | FP | FN | TN | Abstained negatives | Precision | Recall | F1 | FPR (assessed) | Specificity (all negatives) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Official det. / sim. / live | 1 / 3 | 1 | 0 | 0 | 2 | 1 (SYN-002) | 1/1 | 1/1 | 1.0 | 0/2 | 2/3 |
| Gen. holdout | 6 / 31 | 6 | 0 | 0 | 28 | 3 | 6/6 | 6/6 | 1.0 | 0/28 | 28/31 |
| Gen. dev | 1 / 6 | 0 | 0 | 1 | 5 | 1 | 0/0 (undefined) | 0/1 | undefined | 0/5 | 5/6 |
| Gen. all | 7 / 37 | 6 | 0 | 1 | 33 | 4 | 6/6 | 6/7 | 0.923 | 0/33 | 33/37 |

Fraud-assessment coverage (non-abstained): 40/44. All abstentions are claims without the
required repair evidence; none is a positive case.

### Actual failures (not hidden)

| Case | Split | Expected | Actual | Cause |
|---|---|---|---|---|
| GS-39 | dev | fraud review (inflated amount **and** claimed zone visible without damage) | human review, index 0.35 | VIS-002 is not scored on images of quality `acceptable` (only `good`), so only the financial anomaly counts. The labeling policy treats both as material. Deliberately **not** tuned (would need a rule change on visual reliability). |
| GS-20 | dev | fraud risk `unknown` | `low` (after correction) | Theft without theft cover. The correction below makes the assessment complete because no payment is possible; the label applied the policy literally ("payable incident type"). Label not edited. |

### Extraction quality (M2)

Reference values written by hand from the source files (`evaluation/m5/reference/`) and,
for generalization, from the scenario specification used to write the documents.

| Set | Stated fields | Exact match | Precision | Recall | Missing | Unsupported | Citation line correct |
|---|---|---|---|---|---|---|---|
| Official (5 claims, form + document) | 75 | 75/75 | 75/75 | 75/75 | 0/75 | 0/7 absent | 20/20 |
| Generalization (44 claims) | 740 | 740/740 | 740/740 | 740/740 | 0/740 | 0/52 absent | 218/218 |
| Handoff schema rejections | - | 0/5 official | | | | | |

Limitation: all generalization documents use the same plain-text template as the official
estimate, so this measures the parser on that layout, not on varied real documents.

**Genuine vision**: two observations of the **same** label-free drawing with
`gemini-4-hydrogen` (M2 smoke test and the M5 live benchmark, CLM-SYN-001). Both runs got
damage presence, part family (door), general zone and severity right, and both got side
(right vs left), front/rear position and the exact part wrong: 8/14 fields. Bounding-box
IoU 0.869 and 0.842; IoU between the two runs 0.945, same part and view (repeatable
error, not two independent samples). Model-reported confidence 0.85 despite the wrong
side: confidence is not correctness. The 4 other images of the live run were never
observed (HTTP 503). Simulated observations are never scored.

### Comparative experiments (`results/m5/ablation-results.json`)

**A. Hierarchical Evidence Matching.** M3 visual scenarios (same evidence for both arms):
exact matching 2/3 false contradictions, 4/5 decisions correct; hierarchical 0/3 and 5/5;
both detect 2/2 genuine cross-zone contradictions. On the 7 generalization scenarios with
(simulated) images: exact 1/7 false contradictions (GS-31 orientation), hierarchical 0/7;
decisions correct 6/7 in both (GS-39, see above), review rate 4/7 in both, no fraud false
positive. Small effect on this set: only one orientation case.

**B. Multimodal contribution** (5 official claims): deterministic 0 image evidence items, 0
visual findings evaluated; simulation 32 image evidence items, 8 visual findings evaluated.
Decisions identical (4/4 labelled correct, review rate 3/5 in both, complete fraud
assessments 4/5). Images add evidence and checks but change no official decision. The
simulated difference says nothing about vision accuracy. Live arm (one genuine run): 9
image evidence items from 1 claim, 3/4 labels; not comparable arm-to-arm (vision
failed on 3 of 4 image claims).

**C. TrustGate L3.** 163 semantically invalid candidates built from 49 valid published
decisions (official + generalization). L1/L2 reject 41/163 (only some invalid routes, via
the decision contract); L1/L2/L3 reject 163/163. Per mutation, rejected only by L3:
irrelevant existing citation 49/49, unsupported coverage 34/34, incorrect eligible amount
15/15, fabricated fraud contribution 16/16, invalid route 8/49. The 49 original decisions
all pass L3. The first run found one invalid route that passed L3 (see corrections).

**D. Threshold sensitivity** (same 44 records per configuration; low threshold has no
effect between 0.20 and 0.40): high threshold 0.45-0.65 gives routing 43/44, fraud TP 6,
FN 1, FP 0, F1 0.923; 0.70-0.75 gives routing 38/44, TP 1, FN 6, F1 0.250. Official +
robustness: 35/35 up to 0.65, 34/35 above. The default 0.65 is the sum of the financial
(0.35) and chronological (0.30) weights, proposed by the supervisor in M3 with the official
labels known; it is experimental and sits on the edge of a cliff (most fraud scenarios
score exactly 0.65).

**E. Advisor + What-If** (hypothetical, 3 scenarios without documents): adding exactly
the requested estimate (amount, EUR, date) lifts GS-24 from human review to covered /
automatic; GS-15 and GS-20 stay not covered / automatic (the exclusion is unaffected).
Original snapshots unchanged in all 3. No processing-time benefit is claimed.

### Performance (`results/m5/performance-metrics.json`)

10 repeats x 5 official claims after one warm-up per claim, developer laptop:

| Mode | Runs | Failures | Extraction mean / p95 ms | Reasoning mean / p95 ms | End-to-end median / p95 ms |
|---|---|---|---|---|---|
| Deterministic | 50 | 0 | 21.3 / 47.0 | 5.4 / 8.9 | 62.9 / 157.6 |
| Simulation | 50 | 0 | 27.1 / 63.4 | 7.3 / 12.0 | 72.3 / 211.3 |

External requests: 0. Live (one run, single observations, not distributions): the
successful vision call took 12.99 s, the five failed calls returned HTTP 503 in
1.4-6.6 s (median 2.5 s); reasoning 4.1-7.5 ms per claim; 4603 tokens for the one
successful call. Billing: Gemini Developer API free tier as confirmed by the user; no
invoice exists and no cost is estimated.

## Targeted corrections (M5.9)

Each was found by the first generalization run (`results/m5/generalization-first-run.json`,
kept unchanged) or by the L3 ablation, reproduced by a regression test in
`tests/m5/test_regressions.py`, fixed generically (no scenario ID in code), and verified to
change no official, simulated-fixture or robustness result (M3 benchmark byte-identical).

| Defect | Found by | Fix | Before -> after |
|---|---|---|---|
| L3 rejected a correct `undetermined` for a covered type without defining clause (glass) | GS-30 (holdout) | L3 recognises "covered type, no clause" as a blocking reason | rejected -> published undetermined / human review |
| Fraud review with refused coverage did not cite C-04 | GS-44 (holdout) | judge adds the C-04 reasoning whenever the route is fraud review | citations C-01 -> C-01, C-04 |
| Covered decision published with an incomplete fraud assessment (estimate without date) | GS-26 (dev) | coverage stays undetermined until the fraud assessment is complete | covered (950 EUR), risk unknown -> undetermined |
| Unpayable claim waited for repair evidence (theft without theft cover) | GS-20 (dev) | prerequisites apply only when the policy covers the type | not covered / human review -> not covered / automatic |
| L3 accepted a contested C-02 exclusion forced to automatic | L3 ablation | L3 route check for contested exclusions | 162/163 -> 163/163 rejected |
| Untrusted text rendered as Markdown (image links fetched by the browser, directives) | security review | all dynamic UI text escaped | test fails -> passes |

Generalization before -> after: holdout 35/37 -> 37/37, dev 4/7 -> 5/7, all 39/44 -> 42/44.
Two of the four engine fixes came from **holdout** cases: from then on the holdout is no
longer untouched for those two rules; the first-run holdout result (35/37) is the
untuned figure.

## Limitations

- All data synthetic; official labels known during development; generalization scenarios
  authored by the implementing agent; one or seven fraud positives per benchmark.
- One genuine live run: 1/6 provider calls succeeded (5 x HTTP 503), so live vision
  reached 1 of 4 image claims; genuine vision evaluated on one drawing (twice).
- CLM-SYN-001 does not match its label in the live run (human review instead of
  automatic) because the model mis-orients the drawing; the route is justified and no
  rule was changed (`docs/M5_LIVE_BENCHMARK.md`).
- A visual contradiction plus one other material anomaly stays below the fraud-review
  threshold (NC-15, GS-39): visual weight 0.20; not tuned.
- Document parsing evaluated on one template family.
- Latency measured on one laptop; live latency from one run only; cost not measured.
- No teammate-authored holdout yet; no second-machine installation test yet.
