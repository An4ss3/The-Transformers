"""Extraction-only service and M2 -> M3 handoff (M2.8).

``extract_claim`` runs Form, Document and Vision agents sequentially on one
normalized claim and returns an :class:`ExtractionHandoff` containing an
``InternalEvidenceStore`` in the state *extraction complete, nothing assessed*:

* ``analysis_status = in_progress`` (M3 still has to enrich it, so it cannot be
  snapshotted by mistake);
* ``fraud`` is the M1 default ``not_assessed`` (score ``None``, risk ``unknown``);
* ``consistency_status = None`` (CrossCheck has not run).

It never calls BlindJudge, never decides coverage, and never scores fraud.

Modes are explicit and never switch silently:

* ``deterministic``: no AI provider; vision is reported as not observed.
* ``mock``: a simulated provider; every AI-derived item is marked simulated.
* ``live``: a real (non-simulated) provider; if it is unavailable the run degrades
  to deterministic results plus explicit errors, never to mock evidence.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from vericlaim.agents.common import AgentRun
from vericlaim.agents.document import DocumentAgent
from vericlaim.agents.form import FormAgent
from vericlaim.agents.prompts import DOCUMENT_TASK, VISION_TASK
from vericlaim.agents.vision import VisionAgent
from vericlaim.agents.vocabulary import VOCABULARY_VERSION
from vericlaim.core.agent_result import ExecutionMetadata
from vericlaim.core.base import ContractModel, Identifier, NonEmptyStr, UtcDatetime
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import AgentStatus, AnalysisStatus
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import MissingEvidence, application_evidence_issues
from vericlaim.core.trace import utc_now
from vericlaim.evidence.internal import AgentExecution, InternalEvidenceStore
from vericlaim.ingestion.attachments import AttachmentLoader
from vericlaim.ingestion.models import AppliedDefault, ClaimContext, IngestionGap, PolicyRecord
from vericlaim.providers.base import StructuredExtractionProvider
from vericlaim.providers.mock import MockProvider, MockResponse
from vericlaim.providers.records import ProviderCallRecord
from vericlaim.trust.gate import TrustGate, ValidationResult

HANDOFF_VERSION = "m2.handoff.v1"
SIMULATED_NOTICE = (
    "SIMULATED: AI-derived evidence in this handoff was produced by a mock provider. "
    "It is not genuine model inference and must not be used to measure accuracy."
)


class ExtractionMode(StrEnum):
    DETERMINISTIC = "deterministic"
    MOCK = "mock"
    LIVE = "live"


class AgentSummary(ContractModel):
    agent_name: Identifier
    status: AgentStatus
    evidence_ids: tuple[str, ...] = ()
    errors: tuple[StructuredError, ...] = ()
    metadata: ExecutionMetadata = ExecutionMetadata()
    skip_reason: NonEmptyStr | None = None


class ExtractionHandoff(ContractModel):
    handoff_version: Literal["m2.handoff.v1"] = HANDOFF_VERSION
    vocabulary_version: Literal["m2.v1"] = VOCABULARY_VERSION
    mode: ExtractionMode
    simulated: bool
    """True when any AI-derived evidence comes from a mock provider."""
    live_inference: bool
    """True only when at least one genuine (non-simulated) provider call succeeded."""
    live_no_call_needed: bool = False
    """Live extraction completed without needing provider inference."""
    notice: NonEmptyStr | None = None
    claim_id: Identifier
    source_file: NonEmptyStr
    record_pointer: str
    claim: NormalizedClaim
    policy_record: PolicyRecord | None = None
    policy_resolution: str
    defaults_applied: tuple[AppliedDefault, ...] = ()
    unmapped_fields: tuple[str, ...] = ()
    rejected_attachments: tuple[StructuredError, ...] = ()
    gaps: tuple[IngestionGap, ...] = ()
    agents: tuple[AgentSummary, ...]
    store: InternalEvidenceStore
    validation: ValidationResult
    evidence_issues: tuple[str, ...] = ()
    provider_calls: tuple[ProviderCallRecord, ...] = ()
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    latency_ms: float | None = None

    @property
    def valid(self) -> bool:
        return self.validation.valid and not self.evidence_issues


def default_mock_provider() -> MockProvider:
    """Generic simulated responses: wiring only, deliberately uninformative.

    The document response states nothing; the vision response identifies no part
    and observes nothing. No claim-specific content is scripted.
    """
    return MockProvider(
        {
            DOCUMENT_TASK: MockResponse(
                {
                    "document_type": "unknown",
                    "estimate_reference": None,
                    "estimate_date": None,
                    "repair_amount": None,
                    "repair_parts": [],
                    "repair_operations": [],
                }
            ),
            VISION_TASK: MockResponse(
                {
                    "image_quality": "acceptable",
                    "vehicle_visible": True,
                    "view": "unknown",
                    "visible_parts": [],
                    "observations": [],
                }
            ),
        }
    )


def _check_mode(mode: ExtractionMode, provider: StructuredExtractionProvider | None) -> None:
    if mode is ExtractionMode.DETERMINISTIC and provider is not None:
        raise ValueError("deterministic mode does not accept an AI provider")
    if mode is ExtractionMode.MOCK and (provider is None or not provider.simulated):
        raise ValueError("mock mode requires a simulated provider")
    if mode is ExtractionMode.LIVE and provider is not None and provider.simulated:
        raise ValueError("live mode refuses simulated providers (no silent mock fallback)")


def _summary(run: AgentRun) -> AgentSummary:
    r = run.result
    return AgentSummary(
        agent_name=r.agent_name,
        status=r.status,
        evidence_ids=tuple(e.evidence_id for e in r.evidences),
        errors=r.errors,
        metadata=r.metadata,
        skip_reason=r.skip_reason,
    )


def _missing(gap: IngestionGap) -> MissingEvidence:
    return MissingEvidence(
        requirement_id=gap.gap_id,
        description=f"[{gap.kind.value}] {gap.description}",
        expected_source_type=gap.expected_source_type,
        rule_id=None,  # extraction-level gap, not a business requirement (M3 decides)
    )


def extract_claim(
    context: ClaimContext,
    *,
    loader: AttachmentLoader,
    mode: ExtractionMode,
    provider: StructuredExtractionProvider | None = None,
    provider_unavailable_reason: str | None = None,
    strip_svg_text: bool = True,
) -> ExtractionHandoff:
    _check_mode(mode, provider)
    started = utc_now()
    claim = context.claim
    runs = [
        FormAgent(context).run_detailed(claim),
        DocumentAgent(context, loader, provider).run_detailed(claim),
        VisionAgent(
            context,
            loader,
            provider,
            strip_svg_text=strip_svg_text,
            unavailable_reason=provider_unavailable_reason
            or (f"{mode.value} mode has no AI provider" if provider is None else None),
        ).run_detailed(claim),
    ]
    evidences = tuple(e for run in runs for e in run.result.evidences)
    gaps = (*context.gaps, *(g for run in runs for g in run.gaps))
    errors = (*context.rejected_attachments, *(e for run in runs for e in run.result.errors))
    store = InternalEvidenceStore(
        claim_id=claim.claim_id,
        analysis_status=AnalysisStatus.IN_PROGRESS,
        evidences=evidences,
        missing_evidence=tuple(_missing(g) for g in gaps),
        agent_failures=errors,
        executions=tuple(
            AgentExecution(
                agent_name=r.result.agent_name, status=r.result.status, metadata=r.result.metadata
            )
            for r in runs
        ),
    )
    calls = tuple(c for run in runs for c in run.provider_calls)
    issues = tuple(issue for e in evidences for issue in application_evidence_issues(e))
    simulated = any(
        (e.provenance() or None) is not None and e.provenance().simulated for e in evidences
    ) or any(c.simulated for c in calls)
    finished = utc_now()
    return ExtractionHandoff(
        mode=mode,
        simulated=simulated,
        live_inference=any(not c.simulated and c.outcome == "success" for c in calls),
        live_no_call_needed=(
            mode is ExtractionMode.LIVE
            and not errors
            and not calls
            and not any(run.inference_needed for run in runs)
        ),
        notice=SIMULATED_NOTICE if simulated else None,
        claim_id=claim.claim_id,
        source_file=context.source_file,
        record_pointer=context.record_pointer,
        claim=claim,
        policy_record=context.policy_record,
        policy_resolution=context.policy_resolution,
        defaults_applied=context.defaults_applied,
        unmapped_fields=context.unmapped_fields,
        rejected_attachments=context.rejected_attachments,
        gaps=gaps,
        agents=tuple(_summary(r) for r in runs),
        store=store,
        validation=TrustGate().validate_store(store),
        evidence_issues=issues,
        provider_calls=calls,
        started_at=started,
        finished_at=finished,
        latency_ms=round((finished - started).total_seconds() * 1000, 3),
    )
