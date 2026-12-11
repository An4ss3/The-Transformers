# M5 - Experiment Protocol

## Offline reproduction (no key, no network)

```
uv sync --locked
uv run python scripts/m5_benchmark.py          # all M5 artifacts and figures (about 3 min)
uv run python scripts/m5_benchmark.py --fast   # skip the pytest-based acceptance/security runs
uv run python scripts/m5_benchmark.py --out-dir DIR   # same, written to DIR
uv run python scripts/m5_evaluate.py --out results/m5/<new>.json   # release gate (16 cases)
uv run pytest -p no:cacheprovider -m acceptance   # AT-01..AT-17 plus the release-gate acceptance checks
uv run python scripts/m5_fresh_copy.py       # AT-18: disposable copy of the working tree, start the app
uv run python scripts/m5_fresh_checkout.py --ref HEAD --out results/m5/<new>.json   # clean clone of a commit
uv run python scripts/m4_e2e.py --mode deterministic
uv run python scripts/m4_e2e.py --mode simulation
uv run python scripts/m3_evaluate.py          # M3 benchmark (results/m3/benchmark.json)
```

`scripts/m5_benchmark.py` builds every coordinator with settings that ignore `.env` and the
environment, so it cannot create a live provider. It refuses to write an artifact that
contains a local path. Latency figures differ between runs; every other value is
deterministic.

Artifacts (`results/m5/`): `benchmark-summary.json`, `per-case-results.json`,
`extraction-metrics.json`, `fraud-metrics.json`, `coverage-confusion-matrix.json`,
`routing-confusion-matrix.json`, `performance-metrics.json`, `ablation-results.json`,
`threshold-sensitivity.json`, `security-report.json`, `acceptance-report.json`,
`submission-compliance.json`, `fresh-checkout.json`, `generalization-first-run.json`
(the first, uncorrected run), `experiment-manifest.json`, and `figures/*.svg|png`.

## Datasets and hashes (SHA-256 of LF-normalized files)

| Dataset | File | Hash |
|---|---|---|
| M5 generalization (frozen) | `evaluation/m5/generalization/scenarios.json` | `3edc6043931d161c6f32f9554027cfe5892b9763f16d4f8618e28553dec3167f` |
| M5 extraction reference | `evaluation/m5/reference/official_extraction_reference.json` | `f554bfe96bae2c1d6d396524c5df5c3a9a8f7d2e261e70e7ef63de5d3260717b` |

Official claims, labels and the M3 robustness expectations are hashed in
`experiment-manifest.json` on every run.

## Generalization labeling

1. The labeling policy (in `scenarios.json`, `labeling_policy`) was written first: coverage,
   route, materiality, fraud investigation, fraud risk and eligible amount rules derived from
   the contract (C-01..C-05) and the documented tolerances of `M3_RULE_CATALOG.md`.
2. 44 scenarios and their expected labels were written by hand from that policy, never by
   running VeriClaim.
3. `freeze.json` recorded the file hash at 2026-12-10T16:32:35Z, before the first engine run.
   `generalization.load_spec()` refuses to run if the hash differs.
4. The first run was saved unchanged (`generalization-first-run.json`). Corrections were made
   after it; their before/after is in `benchmark-summary.json` (`before_after_corrections`).
5. Splits: 7 `dev`, 37 `holdout`. Two corrections were motivated by holdout cases (GS-30,
   GS-44); this is reported, and the first-run holdout figure is the untuned one.

The scenarios are developer-authored by the implementing agent: they test generalization
across combinations the rules were meant to handle, not independent external validity.
A teammate-authored holdout can be added as a separate dataset with the same format and its
own `freeze.json`.

## Extraction reference annotation

`official_extraction_reference.json` was written from the source files only: claim fields
from `claims.json`/`claim.json`, policy fields from `policies.json` (null when the policy is
unresolved), document fields and line numbers from `repair-estimate.txt`, part names mapped
to the M2 vocabulary. The visual reference for `damage-left-side.svg` uses the drawn red
region (SVG path) for the box, and the official `expected-evidence-store.json` for part and
severity. `null` means "not stated": an extracted value there counts as unsupported.

## Saved live handoffs and the preserved live baseline

A live run saves one sanitized M2 handoff per claim in `<out>/live/` (default
`results/m4/live/`). The first genuine run is preserved verbatim, read-only and hashed in
`results/m5/live-baseline/run-01/` (`MANIFEST.json`). It is never overwritten: every
evaluation re-checks the hashes. Re-evaluate M3 on it offline, with no new call, writing
to a separate folder:

```
uv run python scripts/m4_e2e.py --from-handoffs results/m5/live-baseline/run-01/live --out results/m5/live-replay/<label>
```

This re-runs reasoning only, on previously extracted live evidence. It is not a new live
extraction. If extraction code changes later, replaying old handoffs does not verify the
new extraction. `replay-00-unchanged-code` was written before any follow-up change and
reproduces the original decisions exactly.

## Authorized live benchmark (executed once by the project owner)

Requires explicit authorization, a free-tier Gemini project and synthetic data only.
Configuration in `.env`: `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-4-hydrogen`,
`AI_TIMEOUT_SECONDS=30`, `AI_MAX_RETRIES=0`.

```
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 10
```

Budget semantics: one provider for the whole benchmark. `--max-attempts` caps outbound
HTTP attempts across all claims, retries included. Calls beyond the cap are refused
without being sent. The first run used 6 of 10 attempts: 1 succeeded and 5 returned
HTTP 503. Analysis: `docs/M5_LIVE_BENCHMARK.md`. Any further live run needs a new
authorization, uses `--claims` to target only the failed claims, and writes to its own
`--out` folder (for example `results/m5/live-retry-01`). It is reported as a separate run.

## Visual negative controls

`evaluation/m5/controls/controls.json` holds 16 cases. They were written after the live
SYN-001 inspection and frozen (`freeze.json`) before their first run. They are reasoned
with the production engine through the M3 scenario builder. Labels are never edited after
a run.
