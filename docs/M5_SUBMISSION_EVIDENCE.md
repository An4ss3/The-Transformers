# M5 - Submission Evidence (input for M6)

## Strongest verified results

- End to end on the official claims (raw files -> M2 -> M3 -> TrustGate L1/L2/L3): 4/4
  labelled correct in deterministic and in simulated-vision mode; 10/10 runs L3-validated,
  published and schema-valid; 0 external requests.
- 44 frozen generalization scenarios through the raw path: holdout 37/37 (first, untuned
  run 35/37); all 42/44 with both failures shown. Coverage 44/44, automatic decisions
  22/22 correct, no fraud false positive (0/37), fraud recall 6/7.
- TrustGate L3 rejects 163/163 semantically invalid candidates vs 41/163 for L1/L2 alone,
  while accepting all 49 valid decisions.
- Hierarchical Evidence Matching removes false visual contradictions (M3: 2/3 -> 0/3;
  generalization: 1/7 -> 0/7) without losing genuine ones (2/2).
- Field extraction on the official files: 75/75 fields exact, 20/20 citation lines correct.
- Security: 38/38 threats covered by passing tests; one real UI defect found and fixed.
- Acceptance: 17/17 automated product acceptance tests pass; fresh copy installs and
  starts without a key.
- Offline latency: about 63 ms median, 158-211 ms p95 per claim end to end.

## Requirement mapping

`results/m5/submission-compliance.json`: 32 requirements from README, SUBMISSION,
ARCHITECTURE, RESULTS_EXPECTATIONS and EVALUATOR_GUIDE; 25 PASS, 7 PARTIAL, 0 FAIL.
Partial items: genuine multimodal evidence (one live run: vision reached 1 of 4 image
claims because 5 of 6 calls returned HTTP 503), cost/latency of live inference (single
observations), extraction metrics on varied documents, independence of the tuning holdout,
second-machine installation.

## Innovations and where to find them

| Innovation | Code | Evidence |
|---|---|---|
| Hybrid Contract Intelligence (BM25 relevance + rule applicability) | `src/vericlaim/retrieval/` | AT-09 |
| CrossCheck + Hierarchical Evidence Matching | `src/vericlaim/consistency/` | ablation A |
| FraudDNA (category-capped, de-duplicated, explained) | `src/vericlaim/fraud/dna.py` | AT-08, fraud metrics |
| BlindJudge on a frozen snapshot | `src/vericlaim/decision/blind_judge.py` | security: arbiter reading raw files |
| TrustGate L3 semantic validation | `src/vericlaim/trust/semantic.py` | ablation C |
| Resolution Advisor and What-If Lab | `src/vericlaim/reasoning/` | AT-11, AT-12, experiment E |
| Decision Replay | `src/vericlaim/reasoning/replay.py` | AT-13 |
| Global live budget + offline re-evaluation of live handoffs | `pipeline/coordinator.py`, `scripts/m4_e2e.py` | `tests/m4/test_release_checks.py` |
| Execution status separating failed live inference from claims that need none (`live_status`, LIVE-NOT-REQUIRED) | `pipeline/models.py`, `pipeline/coordinator.py` | `tests/m5/test_live_benchmark.py` |
| Evaluation Center reading real artifacts | `app/vc_workspace/evaluation_m5.py` | `tests/m5/test_evaluation_center.py` |

## Report-ready figures (`results/m5/figures/`, SVG and PNG)

`routing-confusion-holdout`, `routing-confusion-all`, `coverage-confusion-holdout`,
`fraud-prf`, `l3-ablation`, `hierarchical-ablation`, `threshold-sensitivity`, `multimodal`,
`latency`.

## Statements safe to reuse

- "On 44 frozen, developer-authored synthetic scenarios run through the raw pipeline,
  VeriClaim made no fraud false positive and routed 43/44 claims as specified."
- "TrustGate L3 rejected every one of 163 structurally valid but semantically wrong
  decisions; L1/L2 alone rejected 41."
- "The fraud index is a heuristic risk index, not a probability; a fraud review is a
  request for investigation."
- "Live Gemini vision was run twice on one synthetic drawing: damage presence, part
  family, severity and location box correct (IoU 0.869 and 0.842), side and door
  position wrong both times."
- "In one live benchmark on the official claims, 1 of 6 Gemini calls succeeded (5 x
  HTTP 503); every decision was still published and L3-validated, and no failure was
  replaced by simulated evidence."
- "With a genuine but mis-oriented observation and a single location source, VeriClaim
  routed CLM-SYN-001 to human review instead of approving it automatically."

## Claims that must NOT appear

- Any real-world accuracy, precision or recall, or any claim of "100% accuracy" without
  the dataset, its size and its provenance.
- Any statement that simulation mode demonstrates computer-vision accuracy.
- "Live accuracy 3/4" without the context that 2 of the 3 matches ran without the image
  and the only live-vision claim did not match; any live latency stated as a
  distribution (one run, single observations).
- An offline replay of saved live evidence presented as a new live benchmark.
- "Independent validation" for the generalization set, or "untouched holdout" without the
  note that two corrections came from holdout cases.
- "Fraud detected" or "fraud proven"; "immune to prompt injection"; "production-ready".
