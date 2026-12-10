# M4 Handoff to M5

## Entry points

```python
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRequest, RunMode
from vericlaim.pipeline import exports, views
from vericlaim.pipeline.actions import run_replay, run_what_if

coord = Coordinator()  # reads .env lazily, only for live mode
run = coord.analyze(AnalysisRequest(claim_id="CLM-DEMO-001", mode=RunMode.DETERMINISTIC))
run.published  # True only for an L3-validated, non-hypothetical decision
exports.decision_output(run)  # official decision dict, or None
exports.evidence_store_output(run)  # official EvidenceStore (schema-validated)
```

`Coordinator.analyze_file(path, claim_id=..., roots=(...), display_root=..., mode=...)`
analyzes any claim file (used for new evaluation splits). `evaluation/m4/e2e.py:run_e2e`
returns `(report, runs)` for one mode.

## Current end-to-end results (offline)

`uv run python scripts/m4_e2e.py --mode deterministic` and `--mode simulation`: 4/4 labelled
official claims correct in both modes, 5/5 runs L3-validated and published, 5/5
EvidenceStores schema-valid, 0 external requests. These are development results on known
labels.

## Live end-to-end evaluation (not yet run)

Command, after setting `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env`:

```
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic
```

Planned budget with `AI_MAX_RETRIES=1` (2 attempts per request worst case):

| Claim | Images | Documents (only if parsing leaves gaps) | Attempt cap |
|---|---|---|---|
| CLM-DEMO-001 | 3 | 1 | 8 |
| CLM-SYN-001 | 1 | 1 | 4 |
| CLM-SYN-002 | 1 | 0 | 2 |
| CLM-SYN-003 | 1 | 1 | 4 |
| CLM-SYN-004 | 0 | 1 | 2 |
| **Total** | 6 image requests | up to 4 | **20 attempts maximum** |

The text estimate parses deterministically, so document requests are not expected; the
realistic count is 6 image requests (6 to 12 attempts).

**Budget semantics.** The CLI creates ONE budgeted Gemini provider for the whole benchmark.
`--max-attempts N` is a global cap on outbound HTTP attempts across all claims, retries
included (default: the planned worst case, 20). Before each call the budget reserves the
worst case `1 + AI_MAX_RETRIES`; a call that could exceed the cap is refused without being
sent and recorded as `rate_limit_exceeded`. (In the workspace and the API, a single-claim
live run has its own per-run cap, shown before execution.)

Exact command (uses the `GEMINI_MODEL` configured in `.env`):

```
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 20
```

It records, per claim: extraction and reasoning latency separately, outbound attempts,
refused calls, each provider call (task, outcome, attempts, HTTP status, latency, prompt /
output / total tokens), provider errors and missing observations. It writes:

- `results/m4/e2e-live.json`: per-claim outcomes, expected vs actual, `live_budget`
  (cap, used, refused).
- `results/m4/live/<claim>.handoff.json`: the sanitized M2 handoff (genuine evidence and
  provider call records; no prompt, image bytes, key or absolute path).
- `results/m4/live/<claim>_evidence-store_<MARKER>_<run>.json` and the decision or
  diagnostic file per claim.

Every artifact is checked before writing: the CLI refuses to write any file containing the
repository path, the home path or the API key. Failed observations stay failed; nothing is
replaced with simulated evidence. Markers: `LIVE` (every call succeeded, every image
analysed), `LIVE-PARTIAL` (some live inference, some failures), `LIVE-DEGRADED` (no
successful live call when inference was required or extraction was incomplete).
`LIVE-NO-CALL` means extraction completed without needing inference. Only `LIVE` rows
are a full live multimodal result.

Re-evaluate the recorded run later, offline, without repeating any Gemini call:

```
uv run python scripts/m4_e2e.py --from-handoffs results/m4/live
```

This writes `results/m4/e2e-live-reevaluated.json` (`new_external_requests: 0`).

## For M5

- Build the hidden split and perturbations as claim files and run them through
  `Coordinator.analyze_file` (no new pipeline code needed).
- Extraction metrics: compare `run.handoff.store.evidences` with
  `data/sample-claim/expected-evidence-store.json` (evaluation code only).
- Latency per stage is in `run.timings_ms` and `run.stages`; provider usage in
  `run.handoff.provider_calls` (tokens when the provider reports them). Cost is not
  computed in M4.
- Keep official, simulated and live results in separate artifacts.
