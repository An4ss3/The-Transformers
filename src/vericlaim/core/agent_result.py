"""Agent result contract returned by every ``EvidenceAgent.run``.

Status invariants:

* ``success``: at least one evidence item, no errors.
* ``partial``: at least one evidence item and at least one error explaining
  what could not be extracted.
* ``failed``: **no evidence** (a failure must not emit fabricated evidence) and
  at least one error.
* ``skipped``: no evidence, no errors, and a ``skip_reason`` (e.g. the claim
  has no attachment of the agent's type).
"""

from __future__ import annotations

from pydantic import model_validator

from vericlaim.core.base import (
    ContractModel,
    Identifier,
    NonEmptyStr,
    NonNegativeDuration,
    UtcDatetime,
    unique_or_raise,
)
from vericlaim.core.enums import AgentStatus
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import Evidence


class ExecutionMetadata(ContractModel):
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    latency_ms: NonNegativeDuration | None = None
    provider: NonEmptyStr | None = None
    model: NonEmptyStr | None = None
    simulated: bool = False
    """``True`` when any output came from a mock provider."""
    attempts: int = 1

    @model_validator(mode="after")
    def _check(self) -> ExecutionMetadata:
        if self.started_at and self.finished_at and self.finished_at < self.started_at:
            raise ValueError("finished_at is earlier than started_at")
        if self.model is not None and self.provider is None:
            raise ValueError("model requires provider")
        if self.simulated and self.provider is None:
            raise ValueError("simulated execution must name the (mock) provider")
        if self.attempts < 1:
            raise ValueError("attempts must be >= 1")
        return self


class AgentResult(ContractModel):
    agent_name: Identifier
    status: AgentStatus
    evidences: tuple[Evidence, ...] = ()
    errors: tuple[StructuredError, ...] = ()
    metadata: ExecutionMetadata = ExecutionMetadata()
    skip_reason: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _status_invariants(self) -> AgentResult:
        unique_or_raise([e.evidence_id for e in self.evidences], "evidence_id")
        has_evidence, has_errors = bool(self.evidences), bool(self.errors)
        status = self.status
        if status is AgentStatus.SUCCESS and (not has_evidence or has_errors):
            raise ValueError("success requires evidence and no errors")
        if status is AgentStatus.PARTIAL and (not has_evidence or not has_errors):
            raise ValueError("partial requires both evidence and errors")
        if status is AgentStatus.FAILED and (has_evidence or not has_errors):
            raise ValueError("failed requires errors and must not carry evidence")
        if status is AgentStatus.SKIPPED and (has_evidence or has_errors or not self.skip_reason):
            raise ValueError("skipped requires a skip_reason and no evidence or errors")
        if status is not AgentStatus.SKIPPED and self.skip_reason is not None:
            raise ValueError("skip_reason is only allowed for skipped results")
        return self
