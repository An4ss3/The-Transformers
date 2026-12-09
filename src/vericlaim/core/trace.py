"""Execution trace contracts (UTC timestamps, no secrets, no raw payloads).

Traces describe *what ran*, not *what the files contained*: no attachment
content, prompts or provider payloads are part of this contract.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from pydantic import model_validator

from vericlaim.core.base import (
    ContractModel,
    Identifier,
    NonEmptyStr,
    NonNegativeDuration,
    UtcDatetime,
)
from vericlaim.core.enums import TraceStatus
from vericlaim.core.errors import StructuredError

DURATION_TOLERANCE_MS = 1.0


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_trace_id() -> str:
    return f"trace-{uuid.uuid4().hex}"


class TraceEvent(ContractModel):
    trace_id: Identifier
    claim_id: Identifier | None = None
    component: Identifier
    status: TraceStatus
    started_at: UtcDatetime
    finished_at: UtcDatetime | None = None
    duration_ms: NonNegativeDuration | None = None
    provider: NonEmptyStr | None = None
    model: NonEmptyStr | None = None
    simulated: bool = False
    errors: tuple[StructuredError, ...] = ()

    @model_validator(mode="after")
    def _timing(self) -> TraceEvent:
        if self.status is TraceStatus.STARTED:
            if self.finished_at is not None or self.duration_ms is not None:
                raise ValueError("a started trace event has no finish time or duration")
            return self
        if self.finished_at is None:
            raise ValueError(f"status {self.status.value} requires finished_at")
        if self.finished_at < self.started_at:
            raise ValueError("finished_at is earlier than started_at")
        if self.duration_ms is not None:
            measured = (self.finished_at - self.started_at).total_seconds() * 1000
            if abs(measured - self.duration_ms) > DURATION_TOLERANCE_MS:
                raise ValueError("duration_ms does not match started_at/finished_at")
        if self.status is TraceStatus.FAILED and not self.errors:
            raise ValueError("a failed trace event must carry at least one error")
        if self.model is not None and self.provider is None:
            raise ValueError("model requires provider")
        return self
