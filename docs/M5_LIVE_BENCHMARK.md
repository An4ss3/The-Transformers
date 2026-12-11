# M5 - Genuine live benchmark: analysis and follow-up

The project owner ran the authorized live benchmark once:

```powershell
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 10
```

Configuration: `GEMINI_MODEL=gemini-4-hydrogen`, `AI_TIMEOUT_SECONDS=30`,
`AI_MAX_RETRIES=0`, Gemini Developer API free tier, global cap 10 attempts.

Everything below was produced **offline** from the saved artifacts. No new request was
sent. Machine-readable results: `results/m5/live-benchmark.json` (written by
`scripts/m5_benchmark.py`, module `evaluation/m5/live.py`).

## 1. Preserved baseline

`results/m5/live-baseline/run-01/` holds a read-only copy of `results/m4/e2e-live.json`
and of the 15 files in `results/m4/live/` (sanitized handoffs, decisions, EvidenceStores),
with `MANIFEST.json`: SHA-256 of every file, configuration (non-secret keys only), source
state (HEAD `6d1677b` plus the uncommitted M5 working tree, diff hash recorded) and the
recorded budget. `live.baseline_integrity()` re-checks the hashes on every evaluation; it
refuses nothing silently. Replays and any future run go to other folders
(`results/m5/live-replay/`, `results/m5/live-retry-NN/`).

## 2. Provider failures

| Claim | Attachment | Task | HTTP | Category | Recorded message | Latency | Attempts | Tokens |
|---|---|---|---|---|---|---|---|---|
| CLM-DEMO-001 | att-1 damage-left-side.svg | damage_observation | 503 | provider unavailable | HTTP 503 UNAVAILABLE: service unavailable | 6627 ms | 1 | none reported |
| CLM-DEMO-001 | att-2 damage-front-bumper.svg | damage_observation | 503 | provider unavailable | same | 2477 ms | 1 | none |
| CLM-DEMO-001 | att-3 damage-rear-view.svg | damage_observation | 503 | provider unavailable | same | 3631 ms | 1 | none |
| CLM-SYN-001 | att-1 damage-left-side.svg | damage_observation | 200 | success | - | 12989 ms | 1 | 2370 prompt + 352 output + 1881 thoughts = 4603 |
| CLM-SYN-002 | att-1 damage-front-bumper.svg | damage_observation | 503 | provider unavailable | same | 1755 ms | 1 | none |
| CLM-SYN-003 | att-1 damage-left-side.svg | damage_observation | 503 | provider unavailable | same | 1432 ms | 1 | none |

Observed provider-call success: **1/6**. All five failures are HTTP 503 `UNAVAILABLE`. There
was no 429 (quota or rate limit), no 400 (schema or request rejection), no timeout (all
failures returned in 1.4-6.6 s, well under 30 s), no invalid model output and no local
semantic-validation failure. No document request was needed: every estimate was parsed
deterministically.

What the data rule out and what they do not:

- **Request content or complexity**: the same file, prompt version (`vision-observe-v1`) and
  generation schema (`vision-gen-v1`) failed twice (DEMO-001 att-1, SYN-003 att-1) and
  succeeded once (SYN-001). Content does not explain the failures.
- **Quota**: no 429 was returned, so nothing points to per-minute or daily quota.
- **Pacing**: requests were strictly sequential, with about 50-120 ms between claims.
  The 503s are server-side capacity refusals. With six samples we cannot show that
  spacing requests would help, or that it would not.
- **Retries**: `AI_MAX_RETRIES=0` made every 503 final. `GeminiProvider` already retries
  503 with backoff when retries are allowed.
- **Message detail**: "service unavailable" was a fixed client label. The provider's own
  text was dropped. That is now fixed: 5xx errors append the provider message, on one line,
  with the API key redacted and at most 160 characters (`GeminiProvider._sanitize`). A
  future run will record the actual cause, for example overload versus outage.

## 3. CLM-SYN-001: why the live decision differs from the label

Expected: covered / automatic / low, citations C-01 and C-05, eligible 1550 EUR. Live:
undetermined / human_review / low, C-01 only, eligible none.

Inputs. The form states a collision on 2026-11-17, "Lateral impact while parking." and
1850 EUR. It declares no damaged part or zone (the description gives no side). The estimate
DEV-001 lists "aile avant gauche et portiere avant gauche", 1850 EUR TTC, dated
2026-11-18. The image is the official drawing, sent label-free. Reference: damage on the
left front door, moderate, drawn region (0.388, 0.400)-(0.517, 0.564).

Evidence added by live inference (9 image items; the deterministic run has 0, the
simulated run has 6):

| Evidence | Observation | Quality | Confidence (model / used) |
|---|---|---|---|
| ev-image-att-1-image-quality | quality good, view **right_side** | sufficient | - / 0.60 |
| ev-image-att-1-visible-parts | 7 parts, all `right_*` + roof | sufficient | - / 0.60 |
| ev-image-att-1-obs-right-rear-door | **damage visible: moderate crack on right_rear_door**, bbox (0.38, 0.39)-(0.52, 0.57) | sufficient | 0.85 / 0.85 |
| 6 other `obs-*` items | no damage on right_front_door, right_front_fender, right_front/rear_wheel, right_rear_fender, roof | sufficient | 0.90-0.95 / same |

Against the reference: damage presence, part family (door), flank zone and severity are
right, and the box overlaps the drawn region (IoU 0.842). Side and front/rear position
are both wrong. That is what a profile read as facing the other way produces. The M2 smoke
test gave the same reading (same part, severity and view; box IoU 0.945 between the two
runs). Self-reported confidence of 0.85 does not reflect the error.

| Rule | Outcome | Evidence | Materiality | Blocking | Fraud |
|---|---|---|---|---|---|
| VIS-001 | ambiguous, level `orientation` (same family and zone; side and position differ); `orientation_resolved=false` | ev-pdf-att-2-repair-parts, ev-image-att-1-obs-right-rear-door | minor | **yes**: only one stated location source | not eligible |
| VIS-002 | not evaluable: no observation of the claimed `left_side` zone; nothing inferred about absence | ev-pdf-att-2-repair-parts | - | no | no |
| VIS-003 | not evaluable: no declared severity | - | - | no | no |
| DOC-001, FIN-001, TMP-001, TMP-002, COV-001 | consistent | form, estimate, policy | - | no | no |

Causal chain:

1. VIS-001 stays blocking because the claimed location comes from a single stated source,
   the estimate. The M3 rule resolves an orientation ambiguity only when two independent
   stated sources agree (frozen M3 cases RB-14 and RB-15).
2. C-01 requires that "the reported damage is consistent with the declared event". With
   VIS-001 blocking, C-01 is `ambiguous`, so **coverage is undetermined**.
3. Undetermined coverage with fraud score 0.0 routes to **human_review**.
4. C-05 applies "when a covered claim is accepted". It is `not_applicable`, so it is **not
   cited** and **no eligible amount** is computed.
5. L3 validated the decision with no issue, and every citation resolves. The missing C-05
   comes from the unresolved coverage. It is not a citation-integrity defect.

The deterministic run has no image observation (VIS rules not evaluable, non-blocking).
The simulated run observes `left_front_door` (exact match). Both reach covered /
automatic / 1550 EUR.

**Assessment: the human-review route is justified.** The genuine observation cannot tell
a mis-oriented reading of the left front door from a photograph of a different damaged
panel. With one stated location source, nothing else settles which. Approving
automatically would mean trusting an attribute the model got wrong on this drawing in 2
of 2 genuine runs. The rule is not overly strict here, and **no reasoning rule was
changed**. The official mismatch remains and is reported.

## 4. Negative controls (`evaluation/m5/controls/`, frozen before the first run)

There are 16 developer-authored cases on the SYN-001 base: collision, 1850 EUR, deductible
300 EUR, estimate dated the next day. They use scripted, live-like observations. Labels
follow the documented policy, and the SHA-256 is in `freeze.json`. They test conformity
to the policy, not independent truth.

| Case | Situation | Expected | Result |
|---|---|---|---|
| NC-01 | left/right ambiguous, one location source | human review | match |
| NC-02 | left/right ambiguous, form zone + estimate agree | covered / automatic / 1550 | match |
| NC-03 | front/rear door uncertain, one source | human review | match |
| NC-04 | front/rear door uncertain, two sources | covered / automatic / 1550 | match |
| NC-05 | live SYN-001 pattern (mirrored side + position), one source | human review | match |
| NC-06 | live SYN-001 pattern with a declared left-side zone | covered / automatic / 1550 | match |
| NC-07 | real cross-zone contradiction (front bumper damaged, claimed area visible intact) | human review | match (VIS-001 and VIS-002 contradictory) |
| NC-08 | clearly visible absence of the declared damage | human review | match (VIS-002 contradictory) |
| NC-09 | claimed region not visible, no damage elsewhere | covered / automatic | match |
| NC-10 | claimed region not visible, damage seen elsewhere | human review | match |
| NC-11 | poor-quality image with a mis-oriented damage observation | covered / automatic (no visual conclusion) | match |
| NC-12 | declared minor, image severe on the claimed part | human review | match (VIS-003 contradictory) |
| NC-13 | orientation ambiguity + one amount mismatch | human review (orientation not counted as an anomaly) | match |
| NC-14 | orientation + amount mismatch + estimate before incident | fraud review / high | match |
| NC-15 | cross-zone contradiction + amount mismatch | fraud review / high | **mismatch: human review, score 0.55** |
| NC-16 | exact visual agreement | covered / automatic / 1550 | match |

Result: 15/16. Corroborated orientation cases are decided automatically (3/3).
Contradictions are never approved automatically (3/3). Orientation is never a fraud
signal.

The NC-15 mismatch is kept, not tuned. Visual (0.20) plus financial (0.35) gives 0.55,
below the 0.65 high threshold. The policy counts two independent material anomalies, so
the label says fraud review. This is the same visual-weight question as GS-39. A
visual-location contradiction combined with one other anomaly does not reach fraud
review under the current weights.

## 5. Offline replay of the live evidence

```powershell
uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/live-replay/<label>
```

This re-reasons the saved live evidence with the current code. **It evaluates reasoning
on previously extracted live evidence; it is not a new live extraction.** Before any
change (`replay-00-unchanged-code`) it reproduced the original live decisions exactly.
With the current code: 0 decision changes. One classification change: CLM-SYN-004
LIVE-DEGRADED -> LIVE-NOT-REQUIRED (section 6; the unified marker is now LIVE-NO-CALL, and
`replay-01-current-code` keeps the name it was written with). Deterministic, simulated, M3 robustness
(31/31) and M5 generalization (42/44, holdout 37/37) results are unchanged.

## 6. Execution-status semantics

`ExecutionInfo.live_status` is new, optional and `None` outside live mode. It records what
actually ran, separately from `requested_mode`:

| live_status | Meaning | Marker |
|---|---|---|
| `live_complete` | every required inference succeeded | LIVE |
| `live_partial` | at least one genuine call succeeded, another required one failed | LIVE-PARTIAL |
| `live_failed` | inference was required (image or provider call) and none succeeded | LIVE-DEGRADED |
| `not_required` | no image, documents parsed deterministically: nothing to infer, no modality missing | LIVE-NO-CALL (historical name LIVE-NOT-REQUIRED) |

The CLI rows (`live_status`), the live summary (`summary.live_execution`), the UI badge and
the evaluation all use this field. The preserved baseline files keep their original names
and markers.

## 7. Accounting of the first live run

| Measure | Value |
|---|---|
| Official decision conformity (before any correction) | 3/4 |
| Fully successful live multimodal executions (claims needing inference) | 1/4 (SYN-001) |
| Provider-call success | 1/6 |
| Partial executions | 0 |
| Failed required inference (decided without the image) | 3 (DEMO-001, SYN-002, SYN-003) |
| Claims not requiring external inference | 1 (SYN-004) |
| Decisions published / L3-validated / EvidenceStore schema-valid | 5/5, 5/5, 5/5 |
| Extraction latency | 12825 ms (DEMO-001, 3 x 503), 13010 ms (SYN-001), 1776 ms, 1486 ms, 3 ms |
| Reasoning latency | 4.1-7.5 ms (median 4.9 ms) |
| Successful vision call | 12989 ms |
| Tokens | 4603 (2370 prompt, 352 output, 1881 thoughts), one call only |
| Genuine visual correctness (2 runs, same drawing) | presence 2/2, family 2/2, zone 2/2, severity 2/2, side 0/2, front/rear 0/2, exact part 0/2; IoU 0.869 and 0.842 |

The 3/4 needs context. SYN-002 and SYN-003 matched with vision failed, because their
labels do not depend on the image. SYN-004 needed no inference. The only claim that got
a genuine image observation is the one that did not match. The degraded decisions are
not live vision results.

## 8. Provider reliability: smallest useful step

No new mechanism is needed. The provider already retries 503 with bounded backoff
(1 s x attempt), and the global budget already counts retries. Only the configuration
disabled it. Not implemented, because nothing observed calls for them: quota-aware pacing
(no 429 seen), model fallback (would need another authorized model and an explicit
choice), and schema compaction (no 400 seen since M2.1).

Targeted verification, if authorized (not run). It retries only the five images that
failed (three in DEMO-001, one each in SYN-002 and SYN-003). SYN-001 is not repeated.
Output goes to a new folder:

```powershell
$env:AI_MAX_RETRIES = "1"
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 10 --claims CLM-DEMO-001 CLM-SYN-002 CLM-SYN-003 --out results/m5/live-retry-01
Remove-Item Env:AI_MAX_RETRIES
```

The planner reports 5 image requests and up to 2 document requests, so the worst case is
(5 + 2) x 2 = 14 attempts. The global cap of 10 is enforced first. In the first run both
estimates parsed deterministically and sent nothing, so 5 x 2 = 10 attempts cover one
retry per image. If a document ever needed the model, the budget would refuse a later call
instead of exceeding 10. To evaluate the combined evidence offline, copy
`results/m5/live-baseline/run-01/live/CLM-SYN-001.handoff.json`,
`CLM-SYN-004.handoff.json` and the retry handoffs into a new folder, then run
`--from-handoffs` on it. Report that folder as a second live run plus a merge, never as
the first run.

## 9. Fraud accounting correction

An abstention (`fraud_risk unknown`) was counted as a true negative when it fell on a
negative case. Now an abstention is never correct:

- on a positive case it is a false negative;
- on a negative case it is `abstained_negatives`, which is excluded from TN and lowers
  `specificity_all_negatives`;
- a three-way table (high / low / abstained) is reported for every benchmark.

Generalization (all 44): TP 6, FP 0, FN 1, TN **33** (was 37), abstained negatives 4,
F1 0.923, specificity over all negatives 33/37. Holdout: TP 6, FN 0, TN 28 (was 31),
abstained 3. Official, deterministic / simulated / live: TP 1, TN 2 (was 3), abstained 1
(SYN-002). Precision, recall and F1 do not change. The M3 robustness figures come from
the M3 runner, which already excluded unknown-labelled cases. No label-low M3 case
abstained, so its TN is unaffected.
