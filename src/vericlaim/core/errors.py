"""Structured error and validation-issue contracts.

Recoverability boundary:

* ``recoverable=True``: the pipeline may continue with a degraded result
  (retry, skip the agent, route to human review). Typical for agent and
  provider failures.
* ``recoverable=False``: the current unit of work cannot proceed. Fatal input
  errors (``invalid_input``) and claim identity errors are always fatal.

Messages are redacted for obvious secrets and length-limited so raw payloads
are not copied into logs.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import Field, field_validator, model_validator

from vericlaim.core.base import ContractModel, EvidenceId, Identifier, NonEmptyStr
from vericlaim.core.enums import ErrorCode, ValidationLevel

ALWAYS_FATAL: frozenset[ErrorCode] = frozenset(
    {ErrorCode.INVALID_INPUT, ErrorCode.CLAIM_ID_MISMATCH}
)
ALWAYS_RECOVERABLE: frozenset[ErrorCode] = frozenset(
    {ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.RATE_LIMIT_EXCEEDED}
)
MAX_MESSAGE_LENGTH = 500

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_\-]{35}"),  # Google API key format
    re.compile(r"(?i)\b(api[_-]?key|secret|token|password|authorization)\b\s*[:=]\s*\S+"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]+"),
)
REDACTED = "[REDACTED]"


def redact_secrets(text: str) -> str:
    """Replace substrings that look like credentials with ``[REDACTED]``."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def _safe_message(value: str) -> str:
    value = redact_secrets(value)
    if len(value) > MAX_MESSAGE_LENGTH:
        value = value[: MAX_MESSAGE_LENGTH - 3] + "..."
    return value


SafeMessage = Annotated[NonEmptyStr, Field(max_length=10_000)]


class StructuredError(ContractModel):
    code: ErrorCode
    message: SafeMessage
    component: Identifier
    recoverable: bool
    evidence_ids: tuple[EvidenceId, ...] = ()
    attachment_id: Identifier | None = None

    @field_validator("message")
    @classmethod
    def _redact(cls, value: str) -> str:
        return _safe_message(value)

    @model_validator(mode="after")
    def _recoverability(self) -> StructuredError:
        if self.code in ALWAYS_FATAL and self.recoverable:
            raise ValueError(f"error code {self.code.value} is always fatal")
        if self.code in ALWAYS_RECOVERABLE and not self.recoverable:
            raise ValueError(f"error code {self.code.value} is always recoverable")
        return self


class ValidationIssue(ContractModel):
    """One machine-readable TrustGate finding."""

    level: ValidationLevel
    code: ErrorCode
    path: NonEmptyStr
    """Location of the problem, e.g. ``citations[2]`` or ``evidences[0].confidence``."""
    message: SafeMessage
    refs: tuple[str, ...] = ()
    """Offending identifiers (evidence, relation, signal or claim IDs)."""

    @field_validator("message")
    @classmethod
    def _redact(cls, value: str) -> str:
        return _safe_message(value)


class ContractViolationError(ValueError):
    """Raised when a contract cannot be built; carries machine-readable issues."""

    def __init__(self, issues: list[ValidationIssue] | tuple[ValidationIssue, ...]) -> None:
        self.issues: tuple[ValidationIssue, ...] = tuple(issues)
        summary = "; ".join(f"{i.code.value} at {i.path}: {i.message}" for i in self.issues[:5])
        more = f" (+{len(self.issues) - 5} more)" if len(self.issues) > 5 else ""
        super().__init__(f"{len(self.issues)} contract violation(s): {summary}{more}")
