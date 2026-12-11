"""M4 application envelope: one analysis run, from raw claim to validated decision.

The envelope reuses the M1/M2/M3 contracts (``ExtractionHandoff``, ``ReasoningResult``,
``StructuredError``) and only adds what the application needs on top of them: a run ID,
the requested and actual execution mode, per-stage timings and modality status.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from vericlaim.agents.extraction import ExtractionHandoff, ExtractionMode
from vericlaim.core.base import ContractModel, NonEmptyStr, UtcDatetime
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import MissingEvidence
from vericlaim.reasoning.service import ReasoningResult

RUN_ID_PATTERN = r"^run-[0-9a-f]{12}$"
LiveStatus = Literal["live_complete", "live_partial", "live_failed", "not_required"]


class RunMode(StrEnum):
    """Application execution modes (explicit; never switched silently)."""

    DETERMINISTIC = "deterministic"
    """No AI provider, no network. Images are reported as not observed."""
    SIMULATION = "simulation"
    """Runtime M2 extraction with a scripted MockProvider: image evidence is SIMULATED."""
    LIVE = "live"
    """Gemini through BudgetedProvider, after explicit opt-in."""


EXTRACTION_MODE = {
    RunMode.DETERMINISTIC: ExtractionMode.DETERMINISTIC,
    RunMode.SIMULATION: ExtractionMode.MOCK,
    RunMode.LIVE: ExtractionMode.LIVE,
}


class RunStatus(StrEnum):
    DECIDED = "decided"
    """A decision passed TrustGate L1, L2 and L3 (the only publishable state)."""
    DECISION_REJECTED = "decision_rejected"
    """M3 built a candidate decision that TrustGate rejected; it is never published."""
    REASONING_ERROR = "reasoning_error"
    """M3 could not build a decision (e.g. no usable evidence)."""
    EXTRACTION_INVALID = "extraction_invalid"
    """The M2 handoff failed validation; reasoning was not run."""
    INVALID_INPUT = "invalid_input"
    """The claim could not be normalized or was not found."""
    LIVE_NOT_AUTHORIZED = "live_not_authorized"
    """Live mode was requested without the explicit synthetic-data opt-in; nothing was sent."""


class ClaimEntry(ContractModel):
    """A selectable claim. Carries no expected label."""

    claim_id: NonEmptyStr
    source_file: NonEmptyStr
    incident_type: str | None = None
    incident_date: str | None = None
    declared_amount: float | None = None
    attachment_count: int = 0
    image_count: int = 0
    document_count: int = 0


class LivePlan(ContractModel):
    """Planned Gemini attempt budget for a live run (shown before execution)."""

    claim_id: NonEmptyStr
    gemini_configured: bool
    """Key and model both set (the key itself is never exposed)."""
    model: str | None = None
    image_requests: int
    document_requests_max: int
    """Documents call the provider only when deterministic parsing leaves fields missing."""
    attempts_per_request: int
    """1 + AI_MAX_RETRIES (worst case per request)."""
    max_attempts: int
    """Hard cap enforced by BudgetedProvider for the whole run."""
    timeout_seconds: float


class ExecutionInfo(ContractModel):
    requested_mode: RunMode
    extraction_mode: ExtractionMode | None = None
    simulated: bool = False
    """True when any AI-derived evidence comes from the mock provider."""
    live_inference: bool = False
    """True only when at least one genuine provider call succeeded."""
    simulation_source: str | None = None
    provider: str | None = None
    model: str | None = None
    live_unavailable_reason: str | None = None
    attempt_budget: int | None = None
    budget_scope: Literal["run", "global"] | None = None
    """``run``: budget for this run only; ``global``: shared by every run of a session."""
    attempts_used: int | None = None
    """Outbound attempts made by this run (retries included)."""
    budget_attempts_used_total: int | None = None
    """Attempts used so far by the whole (possibly shared) budget."""
    refused_calls: int | None = None
    external_requests: int = 0
    live_complete: bool = False
    """Live only: every provider call succeeded and every image was analysed."""
    live_status: LiveStatus | None = None
    """Live only: what actually happened to the modalities that need a model.

    * ``live_complete`` (marker LIVE): every required inference succeeded;
    * ``live_partial`` (LIVE-PARTIAL): at least one genuine call succeeded, another required
      one did not;
    * ``live_failed`` (LIVE-DEGRADED): inference was required (an image, a scanned or
      incompletely parsed document, a provider call) and none succeeded, including when no
      provider is configured;
    * ``not_required`` (LIVE-NO-CALL): nothing needed a model, so no request was sent and no
      modality is missing.

    Handoffs that carry ``live_no_call_needed`` (written by the extraction agents) decide
    ``not_required`` directly; older handoffs without the field use a conservative
    derivation (no image, no provider call, no agent error). ``requested_mode`` keeps what
    was asked; this field records what was executed. ``None`` outside live mode."""
    reevaluated_from_handoff: bool = False
    """M3 re-run on a saved handoff; no provider call happened in this run."""


class ModalityStatus(ContractModel):
    modality: Literal["form", "document", "vision"]
    agent: NonEmptyStr
    status: NonEmptyStr
    evidence_count: int
    error_count: int
    simulated: bool = False
    live: bool = False
    skip_reason: str | None = None
    observed: bool
    """Whether this modality produced evidence for the claim."""


class StageTiming(ContractModel):
    stage: NonEmptyStr
    status: NonEmptyStr
    duration_ms: float | None = None
    detail: str | None = None


class ImagePreview(ContractModel):
    """Image actually prepared for the vision model, kept for visual grounding.

    ``inference_png`` is regenerated with the same function and options M2 used for the
    model input (label-free rasterization for SVG); ``original_png`` keeps the text
    labels for human reference only. Bytes are excluded from every JSON export.
    """

    attachment_id: NonEmptyStr
    file_name: NonEmptyStr
    inference_png: bytes = Field(repr=False, exclude=True)
    original_png: bytes | None = Field(default=None, repr=False, exclude=True)
    width: int
    height: int
    steps: tuple[str, ...] = ()
    synthetic_rendering: bool = False
    labels_removed: bool = False


class AnalysisRun(ContractModel):
    run_id: str = Field(pattern=RUN_ID_PATTERN)
    created_at: UtcDatetime
    claim_id: NonEmptyStr
    claim_source: NonEmptyStr
    """Display path of the claim file (never an absolute host path)."""
    status: RunStatus
    input_origin: Literal["catalogue", "upload", "other"] = "other"
    execution: ExecutionInfo
    modalities: tuple[ModalityStatus, ...] = ()
    stages: tuple[StageTiming, ...] = ()
    handoff: ExtractionHandoff | None = None
    reasoning: ReasoningResult | None = None
    errors: tuple[StructuredError, ...] = ()
    timings_ms: dict[str, float] = Field(default_factory=dict)
    images: tuple[ImagePreview, ...] = Field(default=(), exclude=True)

    @property
    def published(self) -> bool:
        """True only for an L3-validated, non-hypothetical decision."""
        r = self.reasoning
        return (
            self.status is RunStatus.DECIDED
            and r is not None
            and r.l3_validated
            and not r.hypothetical
        )

    @property
    def validation_status(self) -> str:
        return self.reasoning.validation_status if self.reasoning else "not_validated"

    @property
    def simulated(self) -> bool:
        return bool(
            self.execution.simulated
            or (self.reasoning and self.reasoning.simulated_evidence_included)
        )

    @property
    def missing_evidence(self) -> tuple[MissingEvidence, ...]:
        if self.reasoning and self.reasoning.snapshot:
            return self.reasoning.snapshot.store.missing_evidence
        return self.handoff.store.missing_evidence if self.handoff else ()

    @property
    def marker(self) -> str:
        """Provenance marker used in export filenames and UI badges."""
        if self.simulated:
            return "SIMULATED"
        if self.execution.live_inference:
            return "LIVE" if self.execution.live_complete else "LIVE-PARTIAL"
        if self.execution.requested_mode is RunMode.LIVE:
            if self.execution.live_status == "not_required" or (
                self.handoff is not None and self.handoff.live_no_call_needed
            ):
                return "LIVE-NO-CALL"
            return "LIVE-DEGRADED"
        return "DETERMINISTIC"


class AnalysisRequest(ContractModel):
    claim_id: NonEmptyStr
    mode: RunMode = RunMode.DETERMINISTIC
    confirm_live_synthetic: bool = False
    """Required for live mode: the user confirms a free-tier project and synthetic data."""
    max_attempts: int | None = Field(default=None, ge=0, le=50)
    """Live mode: cap on outbound attempts (default: the planned worst case)."""
