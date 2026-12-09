# M1 → M2/M3 handoff

Both developers work on `BRANCH_The-Transformers`. Work is split by milestone, not by branch or
by person; who leads M2 and M3 is agreed between the two developers. M2 and M3 can start in
parallel because both consume only the M1 contracts below. Full field-level documentation is in
[SHARED_CONTRACTS.md](SHARED_CONTRACTS.md).

## Setup for the second developer

Prerequisites: Git and uv ≥ 0.11 (uv downloads Python 3.12 if it is missing, about 30 MB).

```powershell
git clone https://github.com/An4ss3/The-Transformers.git
cd The-Transformers
git switch BRANCH_The-Transformers
git remote add upstream https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge.git
git remote set-url --push upstream DISABLED_no_push_to_upstream
uv sync                         # creates .venv from uv.lock (Python 3.12)
```

No API key is needed: everything runs offline with `MockProvider`. Do not create a `.env`
unless you need Gemini later; it is git-ignored and must never be committed.

## Test and quality commands

```powershell
uv run pytest -p no:cacheprovider --cov=vericlaim --cov-branch
uv run ruff check .
uv run ruff format --check .
uv lock --check
git diff --check
```

All five must pass before every push.

## Stable interfaces

```text
EvidenceAgent.run(claim: NormalizedClaim) -> AgentResult
StructuredExtractionProvider.extract(request: ExtractionRequest, content: bytes) -> ExtractionResponse
TrustGate.validate_store(store) -> ValidationResult
TrustGate.create_snapshot(store: InternalEvidenceStore) -> ValidatedEvidenceStore
BlindJudge.decide(snapshot: ValidatedEvidenceStore) -> ClaimDecision
TrustGate.validate_decision(decision, snapshot, *, semantic_validator=None) -> ValidationResult
SemanticValidator.validate(decision, snapshot) -> tuple[ValidationIssue, ...]
InternalEvidenceStore.to_official() -> OfficialEvidenceStore
```

## Imports required by M2 (Multimodal Evidence Extraction)

```python
from vericlaim.agents.base import (
    EvidenceAgent,
    failed_result,
    result_from_provider_error,
    skipped_result,
)
from vericlaim.core.agent_result import AgentResult, ExecutionMetadata
from vericlaim.core.claim import (
    Attachment,
    Financials,
    Incident,
    InputFormat,
    NormalizedClaim,
    PolicyReference,
)
from vericlaim.core.config import Settings, load_settings
from vericlaim.core.enums import (
    AgentStatus,
    AttachmentType,
    AttachmentTypeOrigin,
    ErrorCode,
    ExtractionMethod,
    SourceType,
)
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import Evidence, Provenance, application_evidence_issues
from vericlaim.core.trace import TraceEvent, new_trace_id, utc_now
from vericlaim.providers.base import (
    ExtractionRequest,
    ExtractionResponse,
    ProviderError,
    StructuredExtractionProvider,
)
from vericlaim.providers.mock import MockFailure, MockProvider, MockResponse
```

M2 rules: agents never raise for expected failures; failed results carry no evidence; new
evidence must pass `application_evidence_issues()`; simulated output keeps `simulated=True`;
raw file bytes never go into requests, errors or traces.

## Imports required by M3 (Reasoning & Decision Intelligence)

```python
from vericlaim.core.decision import ClaimDecision, ReasoningItem
from vericlaim.core.enums import (
    AnalysisStatus,
    AssessmentStatus,
    ConsistencyStatus,
    CoverageDecision,
    FraudCategory,
    FraudRisk,
    RelationType,
    Route,
    Severity,
    ValidationLevel,
)
from vericlaim.core.errors import ValidationIssue
from vericlaim.core.evidence import MissingEvidence
from vericlaim.core.fraud import FraudAssessment, FraudSignal
from vericlaim.core.relations import EvidenceGraph, EvidenceRelation
from vericlaim.decision.judge import BlindJudge, require_blind_input
from vericlaim.evidence.clauses import (
    build_clause_evidence,
    cited_clause_ids,
    clause_evidence_id,
    clause_index,
)
from vericlaim.evidence.internal import (
    ConsistencyIssue,
    InternalEvidenceStore,
    official_fraud_score_is_measured,
)
from vericlaim.evidence.official import OfficialEvidenceStore, official_schema_issues
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.trust.gate import L3_IMPLEMENTED, SemanticValidator, TrustGate, ValidationResult
```

M3 rules: BlindJudge reads only `ValidatedEvidenceStore`; no claim-ID-specific logic; risk is
`low` only when evaluated, and unevaluated risk is never automatic; the official `0.0`
placeholder is never read as a score; the CLM-SYN-002/003/004 contradictions are resolved by
general rules (see [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md)); set
`L3_IMPLEMENTED = True` only once a real semantic validator exists and is tested.

## Shared files requiring coordination

Announce before editing; change in a dedicated commit with tests and docs
(see [COLLABORATION.md](COLLABORATION.md)):

- `src/vericlaim/core/**`, `src/vericlaim/evidence/**`
- `src/vericlaim/trust/gate.py`, `src/vericlaim/providers/base.py`,
  `src/vericlaim/agents/base.py`, `src/vericlaim/decision/judge.py`
- `pyproject.toml`, `uv.lock`, `.gitignore`, `.env.example`
- `tests/builders.py`, `tests/conftest.py`
- `docs/SHARED_CONTRACTS.md`, `docs/ARCHITECTURE.md`, `docs/ARCHITECTURE_DECISIONS.md`,
  `docs/HANDOFF.md`

Never modify official files: root `*.md` documents, `contracts/`, `data/`.

## Dependency and lockfile changes

Use `uv add` / `uv add --dev` only, commit `pyproject.toml` and `uv.lock` together, run
`uv lock --check` and the tests first, and regenerate the lockfile with `uv lock` on conflicts
instead of merging it by hand. Full procedure in [COLLABORATION.md](COLLABORATION.md).
