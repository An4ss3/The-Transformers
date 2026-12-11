# VeriClaim Quick Start

VeriClaim runs locally and needs no API key. Everything below is run from the repository
root.

## Prerequisites

- Python 3.12 (uv installs it if missing).
- [uv](https://docs.astral.sh/uv/getting-started/installation/).

## Install

```
uv sync --locked
```

## Launch the workspace (no Gemini key needed)

```
uv run streamlit run app/main.py
```

Open http://127.0.0.1:8501 (the server binds to 127.0.0.1 only).

1. In **Claims Workspace > Official claims**, pick a claim (CLM-DEMO-001, CLM-SYN-001 to 004).
2. Choose an execution mode:
   - **Deterministic**: offline, no AI. Form and document evidence are extracted; images are
     reported as not observed.
   - **Simulation**: runs the real M2 agents with a scripted mock vision provider. Image
     evidence is marked SIMULATED everywhere (it is not model inference).
   - **Live Gemini**: see below.
3. Press **Analyze claim**. Nothing runs before you press it, and switching tabs, changing
   the selection, downloading, replaying or running What-If never starts a new analysis or
   a new model call.
4. Inspect the results:
   - **Decision Overview**: coverage and routing (separate), FraudDNA index ("Unknown",
     never 0, when the assessment is incomplete), concern band, eligible amount, TrustGate
     L1/L2/L3 status, modalities, and each reasoning step with its cited evidence.
   - **Evidence Explorer**: every evidence item with filters, provenance and confidence;
     visual grounding draws model boxes on the label-free image the model received.
   - **EvidenceGraph**: real evidence IDs linked by recorded SUPPORTS, CONTRADICTS,
     DERIVED_FROM and GOVERNED_BY relations, with a filter for material contradictions.
   - **FraudDNA**: index, thresholds, contribution per rule and category, signals with
     evidence, suppressed duplicates, missing prerequisites. A heuristic, not a probability.
   - **Contract Intelligence**: retrieval rank and score kept separate from applicability;
     clause text, unresolved conditions, deductible.
   - **Advisor and What-If Lab**: recommended actions; hypothetical scenarios (add an
     estimate, replace an amount or date, add an observation) re-run the engine on a copy,
     labelled HYPOTHETICAL, never exported as a decision.
   - **Audit and Replay**: recorded stages, agents, provider calls, digests; replay the
     decision from its frozen snapshot (optionally under other thresholds).
5. **Exports** tab: download the official decision (only for an L3-validated run), the
   official EvidenceStore (validated against `contracts/evidence-store.schema.json`), the
   application analysis, the audit manifest and the graph. File names carry the mode marker
   (DETERMINISTIC, SIMULATED, LIVE, LIVE-PARTIAL, LIVE-DEGRADED, LIVE-NO-CALL, HYPOTHETICAL).
6. **Evaluation Center** (sidebar) shows the committed benchmark `results/m3/benchmark.json`
   and any local end-to-end runs.

**Import a synthetic claim** (second tab) accepts a claim JSON plus the files it references
by plain name (up to 8 files, `.svg .png .jpg .jpeg .pdf .txt`). Files are staged in a
temporary folder that is deleted after the analysis.

## REST API

```
uv run uvicorn vericlaim.api.main:app --host 127.0.0.1 --port 8000
```

Interactive documentation: http://127.0.0.1:8000/docs. Example:

```
curl -X POST http://127.0.0.1:8000/api/claims/analyze -H "content-type: application/json" -d "{\"claim_id\": \"CLM-SYN-001\", \"mode\": \"deterministic\"}"
curl http://127.0.0.1:8000/api/runs/<run_id>/decision
```

## End-to-end CLI

```
uv run python scripts/m4_e2e.py --mode deterministic
uv run python scripts/m4_e2e.py --mode simulation
```

Each run goes raw claim -> normalization -> M2 extraction -> M3 reasoning -> TrustGate
L1/L2/L3 -> official output, compares the four labelled claims with
`data/synthetic-dataset/expected-results.json` (evaluation code only), and writes
`results/m4/e2e-<mode>.json` plus one decision file per claim in `results/m4/<mode>/`.
The exit code is 1 if any labelled claim mismatches.

The official example output `results/example-decision.json` is regenerated from a real run:

```
uv run python scripts/m4_e2e.py --mode deterministic --example-decision results/example-decision.json
```

## Optional live Gemini inference

1. Copy `.env.example` to `.env` and set `GEMINI_API_KEY` and `GEMINI_MODEL` (free-tier
   project; `.env` is ignored by git).
2. In the workspace choose **Live Gemini**: the planned request and attempt budget is shown;
   tick the synthetic-data confirmation, then press Analyze. Or from the CLI:

```
uv run python scripts/m4_e2e.py --mode live --confirm-free-tier-synthetic --max-attempts 20
```

`--max-attempts` is one global cap for the whole benchmark, retries included. Live mode never
falls back to simulated evidence. Without a usable key, it extracts form and document
evidence and reports vision as unavailable (marker LIVE-DEGRADED); a run where only some
calls succeeded is marked LIVE-PARTIAL. If extraction completed without needing the model
(no image, estimate parsed deterministically), the marker is LIVE-NO-CALL, not degraded; a
scanned or incompletely parsed document that needs the model stays LIVE-DEGRADED when no
provider is available. See `docs/M4_HANDOFF.md` for the saved artifacts and
offline re-evaluation (`--from-handoffs`).

## Tests

```
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch
uv run pytest -p no:cacheprovider -m acceptance   # AT-01..AT-17 and release-gate checks
uv run ruff check .
```

Default tests make no external network request and need no key.

## Evaluation (offline)

```
uv run python scripts/m5_benchmark.py                              # all M5 artifacts and figures
uv run python scripts/m5_evaluate.py --out results/m5/<new>.json  # release gate (16 cases)
```

The benchmark writes all M5 metrics, per-case results and figures to `results/m5/` (no
Gemini request); they are shown in **Evaluation Center > M5 evaluation**. See
`docs/M5_EVALUATION.md`. The release gate writes one new report and refuses an existing
path; see `docs/M5_HANDOFF.md`.

## Known limitations

- Benchmarks use the four labelled official cases and team-written scenarios: development
  results, not real-world accuracy.
- The FraudDNA index is a heuristic, not a probability; fraud review is not proof of fraud.
- Simulation mode demonstrates the pipeline, not computer-vision accuracy.
- Deterministic mode does not analyse images.
- Local single-user prototype: no authentication, runs kept in memory (lost on restart).
- The strict official decision file has no provenance field; its file name carries the
  marker, and the paired analysis file and the EvidenceStore (`[SIMULATED]` claims) state it.

## M5 release evaluation

See [M5 handoff](M5_HANDOFF.md) for the offline evaluation, clean-checkout recipe and denominators.
