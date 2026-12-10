# M2 live validation record

Model `gemini-4-hydrogen` (Gemini Developer API, free tier). The runs were executed
manually by the supervisor with `scripts/m2_live_smoke.py`. The sanitized values are in
[`results/m2_live_smoke_record.json`](../results/m2_live_smoke_record.json). Nothing here
was re-run or simulated.

## Results

| Run | Request | Outcome | Latency | Tokens (prompt / output / total) | Attempts |
| --- | --- | --- | ---: | --- | --- |
| 1 (pre-patch) | document | **Success**: `repair_estimate`, `DEV-SMOKE-1`, 2026-11-18, 1640 EUR, quotes returned | 6108.766 ms | 1225 / 129 / 1690 | 2/2 for the run |
| 1 (pre-patch) | vision | **Rejected schema**: HTTP 400 "too many states for serving" | 15680.346 ms | none | (same run) |
| 2 (patched, vision only) | vision | **Temporary provider failure**: HTTP 503 UNAVAILABLE | 6482.831 ms | none | not reported (cap 1) |
| 3 (patched, vision only) | vision | **Success**, `LIVE GEMINI VERIFIED`, `semantic_problems=[]` | 13476.695 ms | 2370 / 611 / 4344 | 1/1 |

The totals exceed prompt + output by 336 and 1363 tokens. The response did not itemize
these; they are probably thinking tokens, but that is not verified.

## Four separate questions

| Question | Status |
| --- | --- |
| API functionality (auth, model, transport, budget) | **Verified** for document and vision |
| Schema validity (`vision-gen-v1` accepted; output passes strict `vision-schema-v1`) | **Verified** |
| Internal semantic consistency (status/type/severity/bbox rules) | **Verified for this one response** |
| Observation accuracy | **Not established** (see below) |

A structurally valid, internally consistent observation can still be factually wrong.

## Observation versus reference (run 3)

| | Live model observation | Official reference |
| --- | --- | --- |
| Source | rasterized label-free drawing | `expected-evidence-store.json` `ev-image-left-side-damage`, and the SVG labels that were removed before sending |
| View / side | `right_side` | left (`damage-left-side`, "portiere avant gauche") |
| Damaged part | `right_rear_door` | left **front** door |
| Severity | `moderate` | `moderate` |
| Damage type | `crack` | not stated |
| Localization | bbox (0.383, 0.394, 0.521, 0.571) | drawn red region (0.3875, 0.400, 0.5167, 0.5643) |

Checked offline, with no API request:

* **The rendering was not mirrored.** The red region in the rendered PNG sits at the SVG
  source coordinates. Only the 4 text elements were removed, and no label text was sent.
* **In-image localization is accurate**: IoU 0.869 between the model bbox and the drawn
  damage region.
* **The part label is wrong on two axes.** The side is wrong (right vs left), and the door
  position is wrong (rear vs front). The drawing is a generic three-panel side profile
  without text. Nothing in it unambiguously fixes which side of the vehicle is shown or
  which way it faces, so the model resolved an underdetermined orientation incorrectly.
* The hand-authored **simulated** fixtures (`tests/fixtures/m2/simulated_vision_responses.json`)
  use `left_front_door`. That value follows the reference and is not model output.

The model's output was not changed. M2 records it as returned.

## Implications for M3

* **Orientation is a known false-positive risk.** Vision evidence can name the wrong side
  or the wrong front/rear position even when the damage is correctly localized in the image.
  A mismatch such as "form: left side / estimate: left front door / image: right rear door"
  can therefore be an orientation error, not a contradiction worth a fraud signal.
* Recommended treatment: when only the side or the front/rear position disagrees, treat it
  as **ambiguous** (human review) rather than as a `visual` fraud signal. Use evidence with
  `synthetic_rendering: true` with extra caution. Image `view` and `damage_part` are model
  estimates, not ground truth.
* `damage_presence`, severity and in-image location were consistent in this one case.
  A single case does not measure accuracy.

## Status

| Item | Status |
| --- | --- |
| Gemini document integration | **Live verified** |
| Gemini vision integration | **Live verified** |
| Dual-schema architecture (`vision-gen-v1` → `vision-schema-v1`) | **Live verified** |
| Vision accuracy on real vehicle photographs | **Not evaluated** |
| Visual localization / orientation uncertainty | **Documented** (this file) |
| VehiDE benchmark | **Deferred** |
