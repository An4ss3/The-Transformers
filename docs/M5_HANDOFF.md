# M5 Evaluation and release handoff

M5 measures the integrated application from M4. The evaluator sends raw files through
`Coordinator.analyze_file` and reuses the same M2 handoff, M3 decision engine and
TrustGate as Streamlit and FastAPI. The evaluator lives outside the production package,
and expected values remain outside the generated claim files.

## Reproduce

Run from the repository root with Python 3.12 and uv.

```powershell
uv sync --locked
uv run pytest -p no:cacheprovider -m acceptance
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch
uv run python scripts/m5_evaluate.py --out results/tmp/m5-first-run.json
uv run python scripts/m5_fresh_checkout.py --ref HEAD --out results/tmp/m5-clean-checkout.json
```

The runner refuses to overwrite a previous report and exits nonzero if an offline release
check fails. Use `--latency-repetitions 0` for a faster run with timing explicitly skipped.
The clean-checkout command verifies a **committed** revision in an isolated local clone with
a new virtual environment. It can reuse uv's package cache. Dependency downloads may
require internet. Evaluation and the application acceptance tests make no model requests.

## Datasets and measured outcomes

| Suite | Inputs | What it measures |
| --- | --- | --- |
| Official, deterministic | Four labelled claims and one unlabelled demo | Decision, route, risk, citations and publication |
| Official, simulation | The same dossiers with scripted image observations | Multimodal plumbing and provenance |
| Raw synthetic | Sixteen cases defined in `evaluation/m5/cases.json` | Dates and policy boundaries, amounts, franchise, missing files, incompatible currencies and fraud thresholds |
| TrustGate ablation | Real snapshots from the raw synthetic run | Rejection of missing references, unsupported amounts and wrong fraud indices, with unchanged positive controls |
| Visual matching ablation | Existing controlled M3 experiment, rerun by M5 | Exact versus hierarchical matching on known synthetic observations |
| Local performance | One warm-up pass per mode, then ten measured passes by default | Median and nearest-rank p95 for each stage and end-to-end latency |

The raw synthetic case specifications and outcomes were fixed before their first execution.
The runner verifies their SHA-256 after normalizing line endings. The team authored the cases
with knowledge of the rules. They are regression and boundary checks for this prototype.
The extraction summary checks five predefined fields per case, including expected absences.
These results cover the provided document template and claim format.

## Denominators

- Labelled claims are the denominator for complete decision agreement. The demo contributes
  to publication, validation and runtime counts.
- Confusion matrices use reference rows and predicted columns. Fraud has explicit states for
  unknown risk and unpublished output. Unpublished cases also have their own columns for
  coverage and routing.
- Fraud conditional accuracy uses evaluated predictions on low or high references.
  Accuracy over known references includes abstentions and unpublished outcomes in the
  denominator. Recall counts every high-risk reference. Reports include numerators and
  denominators. Null rates indicate an empty denominator.
- A published decision requires L3 and real snapshot references. An evidence reference can
  exist while supporting the wrong conclusion, which is why the ablation reports L1/L2
  and L1/L2/L3 on the same candidates.
- No external inference is requested during the offline runner. Zero external calls do not
  provide a paid-model cost estimate. Local timings are machine-specific.

## Security and release evidence

The fresh-checkout run executes the full regression suite, including these existing controls.

| Control | Regression evidence |
| --- | --- |
| Attachment policy and file bounds | `tests/m2/test_attachments.py`, `tests/m4/test_uploads.py` |
| SVG and image handling | `tests/m2/test_vision_agent.py`, `tests/m2/test_attachments.py` |
| Key and configuration isolation, labels kept out of production | `tests/security/test_config_and_secrets.py`, `tests/m2/test_m2_security.py` |
| Structured model output and provider budget | `tests/m2/test_gemini_provider.py`, `tests/m4/test_release_checks.py` |
| Literal rendering of dossier content in the workspace | `tests/m5/test_rendering.py` |
| L3 rejection, API diagnostics and What-If isolation | `tests/m3/test_judge_and_trustgate.py`, `tests/m4/test_api.py`, `tests/m4/test_release_checks.py` |

## Saved Gemini evidence

Optional replay with sanitized M4 live handoffs.

```powershell
uv run python scripts/m5_evaluate.py --from-handoffs results/m5/live-baseline/run-01/live --out results/tmp/m5-live-replay.json
```

Replay reuses recorded extraction and makes zero new model requests. The replay section is
separate from offline release checks. It includes original recorded request counts and is not
a fresh measurement of image extraction, provider latency or billing. The original benchmark
and handoffs should remain available for comparison. The canonical, hash-verified copy of
the first genuine live run is `results/m5/live-baseline/run-01/` (see `M5_LIVE_BENCHMARK.md`). With no saved artifacts the report
records `not_provided`.
