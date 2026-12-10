# M2 → M3 / M4 handoff

**Status: functionally complete for the prototype.** Gemini document, vision and
dual-schema integration are **live verified** with `gemini-4-hydrogen`
([M2_LIVE_VALIDATION.md](M2_LIVE_VALIDATION.md)). Vision **accuracy is not evaluated**.
The one live vision response localized the damage correctly in the image, but named the
wrong vehicle side and door position. All image evidence in the fixtures is still
simulated. Live vision evidence carries `generation_schema_version: "vision-gen-v1"` next
to the strict `schema_version: "vision-schema-v1"`.

**M3 warning:** image `view` / `damage_part` can be wrong on side (left/right) or position
(front/rear). Treat such mismatches with form or document parts as ambiguity (human
review), not as fraud signals. Details in M2_LIVE_VALIDATION.md, "Implications for M3".

## Public imports

```python
from vericlaim.ingestion.normalizer import (
    PolicyRegister,
    load_policy_register,
    normalize_claim_file,
    normalize_claim_record,
)
from vericlaim.ingestion.models import (
    ClaimContext,
    GapKind,
    IngestionError,
    IngestionGap,
    PolicyRecord,
)
from vericlaim.ingestion.attachments import AttachmentLimits, AttachmentLoader
from vericlaim.agents.extraction import (
    ExtractionHandoff,
    ExtractionMode,
    default_mock_provider,
    extract_claim,
)
from vericlaim.agents.form import FormAgent
from vericlaim.agents.document import DocumentAgent
from vericlaim.agents.vision import VisionAgent
from vericlaim.agents.vocabulary import (
    ObservationStatus,
    QualityState,
    SemanticField,
    ValueStatus,
    evidence_field,
    evidence_value,
    find_evidence,
)
from vericlaim.providers.gemini import GeminiProvider
from vericlaim.providers.budget import BudgetedProvider
```

## Entry points

```python
register = load_policy_register(Path("data/synthetic-dataset/policies.json"), display_root=REPO)
result = normalize_claim_file(
    Path("data/synthetic-dataset/claims.json"), policies=register, display_root=REPO
)  # -> FileNormalization
loader = AttachmentLoader([REPO / "data"], display_root=REPO)
handoff = extract_claim(
    result.contexts[0], loader=loader, mode=ExtractionMode.DETERMINISTIC
)  # -> ExtractionHandoff
store = handoff.store  # InternalEvidenceStore
```

| Function | Signature |
| --- | --- |
| `normalize_claim_file` | `(path, *, policies=None, display_root=None) -> FileNormalization(contexts, failures)` |
| `normalize_claim_record` | `(raw, *, source_file, record_pointer="", base_dir=None, policies=None) -> ClaimContext`; raises `IngestionError` |
| `extract_claim` | `(context, *, loader, mode, provider=None, provider_unavailable_reason=None, strip_svg_text=True) -> ExtractionHandoff` |
| `Agent.run` / `run_detailed` | `(claim) -> AgentResult` / `(claim) -> AgentRun(result, gaps, provider_calls)` |

## Handoff content

`ExtractionHandoff` fields: `handoff_version` (`m2.handoff.v1`), `vocabulary_version`,
`mode`, `simulated`, `live_inference`, `notice`, `claim_id`, `source_file`,
`record_pointer`, `claim`, `policy_record`, `policy_resolution`, `defaults_applied`,
`unmapped_fields`, `rejected_attachments`, `gaps`, `agents` (status, evidence IDs,
errors, metadata), `store`, `validation` (TrustGate L1+L2 result), `evidence_issues`,
`provider_calls`, timings. `handoff.valid` is true when L1/L2 pass and every item passes
`application_evidence_issues()`.

The `store` is extraction-complete but nothing is assessed:

* `analysis_status = in_progress`, so `TrustGate.create_snapshot()` refuses it until M3 sets
  a final status;
* `fraud` = M1 default `not_assessed` (score `None`). The official projection shows
  `FRAUD_RISK_NOT_EVALUATED`;
* `consistency_status = None`;
* `missing_evidence` = one entry per gap (`requirement_id = gap_id`, `rule_id = None`,
  meaning an extraction-level gap and not a business requirement);
* `agent_failures` = all rejected-attachment and agent errors; `executions` = per-agent metadata.

## Representative outputs

* `tests/fixtures/m2/handoff/<CLAIM>.json`: the five official claims. Form and document
  evidence come from the real agents; **vision evidence is simulated** (hand-authored, keyed
  by file content). Regenerate with `uv run python -m tests.m2.fixture_builder`. A test fails
  if they drift from the code.
* `results/m2/{deterministic,mock}/`: runner outputs (`uv run python scripts/m2_extract.py
  --mode ...`). These are local artifacts, committed only after supervisor approval.

## How M3 consumes the evidence

1. Load `ExtractionHandoff` (or the fixtures) and take `handoff.store`.
2. Query by semantic field: `find_evidence(store.evidences, SemanticField.REPAIR_AMOUNT)`.
3. Add clause evidence (`ev-contract-*`), `EvidenceGraph` relations, consistency issues and a
   `FraudAssessment` with `model_copy(update=...)` (stores are immutable). Then set the final
   `analysis_status` and call `TrustGate.create_snapshot()`.
4. Treat `gaps` / `missing_evidence` as absence, never as fraud. Treat `simulated`
   observations as test data only.
5. Respect the M2 rules in [M2_EVIDENCE_VOCABULARY.md](M2_EVIDENCE_VOCABULARY.md) §8.

## Remaining integration work for M4

* Cross-milestone orchestration (M2 extraction → M3 reasoning → BlindJudge → TrustGate),
  error routing and regeneration policy.
* JSONL audit trail: `TraceEvent`s from agent metadata and `provider_calls`.
* API/dashboard: display `source_ref` and image grounding (`region=…`, `bbox`, `preprocessing`).
* A live Gemini verification run, plus a decision on parallel agent execution under free-tier RPM limits.

## Shared changes made by M2 (for coordination)

| File | Change |
| --- | --- |
| `pyproject.toml`, `uv.lock` | Added `google-genai>=3.9.0`, `pillow>=13.0.0`, `pymupdf>=1.26,<2` (lock: 46 packages) |
| `docs/MILESTONES.md` | M2 status line |

No change to `src/vericlaim/core/**`, existing `evidence/**`, `providers/base.py`,
`providers/mock.py`, `agents/base.py`, `trust/gate.py`, `decision/judge.py`, `.gitignore`,
`.env.example`, `tests/builders.py` or `tests/conftest.py`.

`pymupdf` is pinned `<2` on purpose: PyMuPDF 2.x depends on `pymupdf-layout`/`pymupdf4llm`,
which pull `onnxruntime`, `numpy` and ~45 MB of ONNX layout models. That is unnecessary for
M2 and conflicts with the "no model weights" rule.
