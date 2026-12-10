"""Shared helpers for M2 agents: timing, status selection, call accounting."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime

from vericlaim.core.agent_result import AgentResult, ExecutionMetadata
from vericlaim.core.enums import AgentStatus, ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import Evidence
from vericlaim.core.trace import utc_now
from vericlaim.ingestion.models import IngestionGap
from vericlaim.providers.base import ExtractionRequest, StructuredExtractionProvider
from vericlaim.providers.records import ProviderCallRecord

# Fixed, documented confidence heuristics (extraction confidence, NOT truth or calibration).
CONFIDENCE_FORM_FIELD = 1.0
"""The structured form explicitly states the value."""
CONFIDENCE_FORM_TEXT_KEYWORD = 0.8
"""Keyword match inside a free-text form field."""
CONFIDENCE_DOC_LABELED = 0.95
"""Value read from an explicitly labeled document line by the deterministic parser."""
CONFIDENCE_DOC_ITEM = 0.85
"""List item (part, operation) read from a labeled line; canonical mapping may be partial."""
CONFIDENCE_CONFLICT = 0.5
"""The source states several competing values."""
CONFIDENCE_AI_VERIFIED_CAP = 0.9
"""AI value whose quotation was found verbatim in the extracted text."""
CONFIDENCE_AI_UNVERIFIED_CAP = 0.6
"""AI value that cannot be checked against a text layer (scanned page)."""
CONFIDENCE_VISION_CAP = 0.9
CONFIDENCE_VISION_DEFAULT = 0.6
"""Vision observation without a model-reported confidence."""


@dataclass(frozen=True)
class AgentRun:
    """Detailed M2 agent output. ``result`` is what ``EvidenceAgent.run`` returns."""

    result: AgentResult
    gaps: tuple[IngestionGap, ...] = ()
    provider_calls: tuple[ProviderCallRecord, ...] = ()
    inference_needed: bool = False


@dataclass
class RunState:
    agent_name: str
    started_at: datetime = field(default_factory=utc_now)
    t0: float = field(default_factory=time.perf_counter)
    evidences: list[Evidence] = field(default_factory=list)
    errors: list[StructuredError] = field(default_factory=list)
    gaps: list[IngestionGap] = field(default_factory=list)
    calls: list[ProviderCallRecord] = field(default_factory=list)
    inference_needed: bool = False
    provider: str | None = None
    model: str | None = None
    simulated: bool = False

    def error(
        self,
        code: ErrorCode,
        message: str,
        *,
        attachment_id: str | None = None,
        recoverable: bool | None = None,
    ) -> None:
        if recoverable is None:
            recoverable = code is not ErrorCode.INVALID_INPUT
        self.errors.append(
            StructuredError(
                code=code,
                message=message,
                component=self.agent_name,
                recoverable=recoverable,
                attachment_id=attachment_id,
            )
        )

    def add_error(self, error: StructuredError) -> None:
        self.errors.append(error)

    def finish(self, *, skip_reason: str | None = None) -> AgentRun:
        finished = utc_now()
        latency = (finished - self.started_at).total_seconds() * 1000
        metadata = ExecutionMetadata(
            started_at=self.started_at,
            finished_at=finished,
            latency_ms=round(max(latency, 0.0), 3),
            provider=self.provider,
            model=self.model if self.provider else None,
            simulated=self.simulated and self.provider is not None,
            attempts=max(1, sum(c.attempts for c in self.calls) or 1),
        )
        if not self.evidences and not self.errors:
            status = AgentStatus.SKIPPED
            skip_reason = skip_reason or "nothing to extract"
        elif self.evidences and not self.errors:
            status, skip_reason = AgentStatus.SUCCESS, None
        elif self.evidences:
            status, skip_reason = AgentStatus.PARTIAL, None
        else:
            status, skip_reason = AgentStatus.FAILED, None
        result = AgentResult(
            agent_name=self.agent_name,
            status=status,
            evidences=tuple(self.evidences),
            errors=tuple(self.errors),
            metadata=metadata,
            skip_reason=skip_reason,
        )
        return AgentRun(
            result=result,
            gaps=tuple(self.gaps),
            provider_calls=tuple(self.calls),
            inference_needed=self.inference_needed,
        )


def record_provider_call(
    state: RunState,
    provider: StructuredExtractionProvider,
    request: ExtractionRequest,
    *,
    outcome: str,
    latency_ms: float,
    model: str | None,
) -> None:
    """Record one provider call; prefers the provider's own record (tokens, attempts)."""
    own = getattr(provider, "call_records", None)
    if own:
        match = next((r for r in reversed(own) if r.request_id == request.request_id), None)
        if match is not None:
            state.calls.append(match)
            return
    state.calls.append(
        ProviderCallRecord(
            request_id=request.request_id,
            task=request.task,
            provider=provider.name,
            model=model,
            simulated=provider.simulated,
            outcome=outcome,
            attempts=1,
            latency_ms=round(max(latency_ms, 0.0), 3),
        )
    )
