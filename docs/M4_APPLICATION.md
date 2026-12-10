# M4 - Integration and Intelligence Workspace

M4 connects M2 extraction and M3 reasoning behind one deterministic coordinator, and exposes
it through a Streamlit workspace, a FastAPI service and an end-to-end CLI. The three front
ends share the same code path; none of them computes a decision, a score or an amount.

## Architecture

```
app/main.py (Streamlit)    vericlaim.api.main (FastAPI)    scripts/m4_e2e.py (CLI)
          \                          |                            /
           +---------- vericlaim.pipeline.coordinator.Coordinator --------+
                                     |
   normalize_claim_file -> AttachmentLoader -> provider for the mode -> extract_claim (M2)
     -> handoff validation -> reason_claim (M3: snapshot, BlindJudge, TrustGate L1/L2/L3)
                                     |
                             AnalysisRun envelope
                                     |
   pipeline.views (read-only reshaping)   pipeline.exports   pipeline.actions (What-If, Replay)
```

| Module | Role |
|---|---|
| `pipeline/models.py` | `RunMode`, `RunStatus`, `AnalysisRequest`, `AnalysisRun` envelope, `LivePlan`, `ModalityStatus`, `StageTiming`, `ImagePreview` |
| `pipeline/coordinator.py` | `Coordinator`: catalog, live plan, `analyze`, `analyze_file`, `analyze_context` |
| `pipeline/runs.py` | `RunStore`: bounded, thread-safe in-memory runs; run IDs `run-<12 hex>` |
| `pipeline/exports.py` | Official decision, official EvidenceStore, analysis, diagnostic, audit, graph, What-If exports |
| `pipeline/views.py` | Evidence rows, graph view, clause rows, findings, FraudDNA view, run summary |
| `pipeline/actions.py` | `run_what_if`, `run_replay` on a stored run (M3 functions, no provider call) |
| `pipeline/uploads.py` | Safe custom-claim staging and analysis |
| `api/main.py` | FastAPI app factory `create_app()` and `app` |
| `app/` | Streamlit workspace (`app/main.py`, `app/vc_workspace/*`) |
| `evaluation/m4/e2e.py` | End-to-end evaluation (the only M4 code that reads expected labels) |

## Execution modes

| Mode | Provider | Image evidence | Network |
|---|---|---|---|
| `deterministic` | none | not observed (explicit `provider_unavailable` error and `not_observed` gap) | none |
| `simulation` | runtime `MockProvider` scripted from `tests/fixtures/m2/simulated_vision_responses.json`, keyed by image content digest | SIMULATED, marked in claim text, provenance and run marker | none |
| `live` | `GeminiProvider` wrapped in `BudgetedProvider` | genuine model output | Gemini only, after opt-in |

- Simulation is a runtime M2 run, not the prebuilt handoff fixtures (those are evaluated
  separately by `scripts/m3_evaluate.py`). Unscripted requests fail explicitly; nothing is
  invented. Reasoning runs with `include_simulated_evidence=True` and every result is
  `simulated`.
- Live mode needs `confirm_live_synthetic=True`; otherwise the run is
  `live_not_authorized` and no provider is even created. The planned budget
  (`Coordinator.live_plan`) is `(images + documents) x (1 + AI_MAX_RETRIES)`, capped at 50,
  and is enforced by `BudgetedProvider`. Document requests are sent only when deterministic
  parsing leaves fields missing. Without a key and model the run degrades to deterministic
  extraction and records the reason (marker `LIVE-DEGRADED`); it never uses mock evidence.
  A run where some live calls succeeded and others failed (or some images were not
  analysed) is marked `LIVE-PARTIAL`. `LIVE-NO-CALL` means extraction completed without
  needing model inference. `LIVE` means every call succeeded. The
  benchmark CLI shares one provider and one global attempt budget across all claims
  (`Coordinator.live_session`); see `M4_HANDOFF.md`.
- The provider is created only inside `analyze`, which runs only on an explicit request
  (button press, POST, CLI). Streamlit reruns and tab switches do not call it.

## Run envelope and publication rule

`AnalysisRun` holds the run ID, the requested mode, `ExecutionInfo` (simulated,
live_inference, provider, model, attempt budget and usage, external requests), modality
statuses, recorded stage timings, the M2 `ExtractionHandoff`, the M3 `ReasoningResult`,
structured errors and timings (`normalization_ms`, `extraction_ms`, `reasoning_ms`,
`total_ms`).

`RunStatus`: `decided`, `decision_rejected`, `reasoning_error`, `extraction_invalid`,
`invalid_input`, `live_not_authorized`.

A decision is published only when `run.published`: status `decided`,
`reasoning.l3_validated` true, and not hypothetical. Every other state exposes diagnostics
only; a rejected candidate is exported under `rejected_candidate` with
`REJECTED_NOT_A_DECISION: true`.

## Outputs

| Export | Content |
|---|---|
| `<claim>_decision_<MARKER>_<run>.json` | `RESULTS_EXPECTATIONS.md` decision keys plus `fraud_risk`; evidence IDs and clause IDs in `citations`; `fraud_score` is `null` when unknown |
| `<claim>_diagnostic_<MARKER>_<run>.json` | Errors, validation issues, rejected candidate, missing evidence (no decision) |
| `<claim>_evidence-store_<MARKER>_<run>.json` | Official EvidenceStore, validated against `contracts/evidence-store.schema.json` before export |
| `<claim>_analysis_<MARKER>_<run>.json` | Full envelope with markers (`simulated`, `hypothetical`, `published`, `validation_status`, concern band) |
| `<claim>_audit_<MARKER>_<run>.json` | Stages, agents, provider calls (no prompt, content or key), schema versions, snapshot digest, replay manifest, configuration hash, validation |
| `<claim>_graph_<MARKER>_<run>.json` | EvidenceGraph relations |
| `<claim>_whatif_HYPOTHETICAL_<run>.json` | Scenario changes and outcome; never an official decision |

## API

| Method | Path | Result |
|---|---|---|
| GET | `/health` | Service status and modes |
| GET | `/api/claims` | Official claims (no labels) |
| GET | `/api/claims/{claim_id}/live-plan` | Planned live budget (no call) |
| POST | `/api/claims/analyze` | 201 run summary; 404 unknown claim; 400 live not confirmed |
| GET | `/api/runs` | Runs in memory |
| GET | `/api/runs/{run_id}` | Summary, execution info, stages |
| GET | `/api/runs/{run_id}/decision` | Official decision; 409 with diagnostics if not published |
| GET | `/api/runs/{run_id}/evidence` | Official EvidenceStore and evidence rows |
| GET | `/api/runs/{run_id}/reasoning` | Findings, FraudDNA, clauses, advisor actions, reasoning items |
| GET | `/api/runs/{run_id}/graph` | Graph nodes and edges |
| GET | `/api/runs/{run_id}/audit` | Audit and replay manifest |
| POST | `/api/runs/{run_id}/what-if` | Hypothetical scenario (1 to 5 changes) |
| POST | `/api/runs/{run_id}/replay` | Replay report; optional alternative thresholds |

Errors use `{"error": {"code", "message", "details"}}`. Run IDs are validated (422 if
malformed, 404 if unknown). Bodies above 64 KiB get 413. Up to 32 runs are kept in memory.
There is no authentication: bind to 127.0.0.1.

## Workspace

- **Claims Workspace**: claim selector (no labels), mode selector with live budget and
  confirmation, Analyze button, safe import, recent analyses of this session.
- **Decision Overview**: incident type and date, declared and documented amounts, coverage
  and routing as separate badges, FraudDNA index (Unknown, never 0, when incomplete),
  concern band, eligible amount (from M3), TrustGate L1/L2/L3 status, modalities,
  reasoning items with their cited evidence, missing information, timings.
- **Evidence Explorer**: filters by source type, attachment, field, quality, observation
  status, provenance (actual, simulated, hypothetical), role and decision citation; detail
  with provenance and findings. **Visual grounding** draws the returned box on the
  label-free image actually used as model input, only when a box exists and the coordinate
  space matches; the labelled original is shown separately for reference.
- **EvidenceGraph**: real evidence IDs and recorded relations, coloured by type, filters for
  relation types and material contradictions, edge table.
- **FraudDNA**: index, concern band, official risk, thresholds, contribution chart and
  table with configured weights, signals with evidence, suppressed and non-scored findings,
  missing prerequisites, CrossCheck findings.
- **Contract Intelligence**: BM25 rank and score separate from applicability and effect,
  clause text, grounding evidence, unresolved conditions, decision citation, deductible.
- **Advisor and What-If Lab**: M3 advisor actions; scenarios add an estimate (only the
  entered fields exist), replace a recorded amount or date, or add an observation. The
  comparison shows original and hypothetical outcomes, removed material findings,
  remaining blockers and that the original snapshot is unchanged.
- **Audit and Replay**: recorded stages, agents, provider calls, digests, versions; replay
  from the snapshot, optionally under other thresholds; limits of replay stated.
- **Evaluation Center**: `results/m3/benchmark.json` (official, simulated fixtures and
  robustness kept separate, denominators, confusion matrices, expected-error scenarios
  apart from decision accuracy), ablation, threshold sensitivity, local end-to-end
  artifacts by mode. A live section is labelled as a live benchmark only when its rows
  contain genuine live inference.

## Security

- Key only in the ignored `.env`, read as `SecretStr`; never in outputs, OpenAPI or logs
  (tested with a fake key).
- Streamlit and API bind to 127.0.0.1 (`.streamlit/config.toml`, `vericlaim.api.__main__`).
- Uploads: plain file names with allowed extensions, size and count limits, exclusive
  create, isolated temporary root deleted after use; `..`, absolute paths and URLs are
  refused by the normalizer and `AttachmentLoader`.
- The only HTML the UI emits is a static CSS block; document text is shown as plain text.
- Runs are per session (Streamlit) or per run ID (API), bounded in memory.

## Limitations

- No real-world validation; see `M3_EVALUATION.md`.
- No genuine live end-to-end benchmark has been run in M4 (no authorization yet).
- The strict official decision file has no provenance field (the marker is in its file name
  and in the paired analysis file).
- Runs are not persisted across restarts.
- Uploaded claims must reference a policy of the official synthetic register.
