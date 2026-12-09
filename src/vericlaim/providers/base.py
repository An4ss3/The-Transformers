"""Provider-independent structured extraction interface.

Agents depend on :class:`StructuredExtractionProvider`, never on a vendor SDK.
A future Gemini adapter (M2) and the offline :class:`~vericlaim.providers.mock.MockProvider`
implement the same protocol.

Design rules:

* The request is a loggable description of the task. Raw content (file bytes)
  is passed as a separate argument so it never ends up in requests, traces or
  errors.
* ``output_schema`` is a JSON Schema the provider's output must satisfy.
* Failures are raised as :class:`ProviderError` carrying a ``StructuredError``
  (codes ``provider_unavailable``, ``rate_limit_exceeded``, ``extraction_failed``,
  ``low_quality`` or ``schema_invalid``). Providers never return fabricated data
  on failure.
* ``self_reported_confidence`` is whatever the model claims; it is not a
  calibrated probability.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol, runtime_checkable

from pydantic import Field, field_validator

from vericlaim.core.base import (
    ContractModel,
    Identifier,
    NonEmptyStr,
    NonNegativeDuration,
    Probability,
)
from vericlaim.core.enums import AttachmentType, ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.core.jsonutil import ensure_json_compatible, freeze_json

PROVIDER_ERROR_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.RATE_LIMIT_EXCEEDED,
        ErrorCode.EXTRACTION_FAILED,
        ErrorCode.LOW_QUALITY,
        ErrorCode.SCHEMA_INVALID,
    }
)


class ExtractionRequest(ContractModel):
    request_id: Identifier
    task: Identifier
    """Logical task, e.g. ``document_fields`` or ``damage_assessment``."""
    modality: AttachmentType
    attachment_id: Identifier | None = None
    media_type: NonEmptyStr | None = None
    output_schema: dict[str, Any]
    instructions: Annotated[str, Field(max_length=4000)] | None = None

    @field_validator("output_schema")
    @classmethod
    def _frozen_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        ensure_json_compatible(value, "output_schema")
        return freeze_json(value)


class ExtractionResponse(ContractModel):
    request_id: Identifier
    provider: NonEmptyStr
    model: NonEmptyStr
    simulated: bool
    """``True`` for mock output. Simulated output must never be presented as AI inference."""
    fields: dict[str, Any]
    self_reported_confidence: Probability | None = None
    latency_ms: NonNegativeDuration | None = None

    @field_validator("fields")
    @classmethod
    def _frozen_fields(cls, value: dict[str, Any]) -> dict[str, Any]:
        ensure_json_compatible(value, "fields")
        return freeze_json(value)


class ProviderError(Exception):
    """Raised by a provider; ``error`` is the machine-readable cause."""

    def __init__(self, error: StructuredError) -> None:
        if error.code not in PROVIDER_ERROR_CODES:
            raise ValueError(f"{error.code.value} is not a provider error code")
        self.error = error
        super().__init__(f"{error.code.value}: {error.message}")


@runtime_checkable
class StructuredExtractionProvider(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def simulated(self) -> bool: ...

    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse:
        """Run a structured extraction or raise :class:`ProviderError`."""
        ...
