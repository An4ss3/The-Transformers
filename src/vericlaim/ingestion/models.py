"""Ingestion output models (M2-owned, built on the M1 ``ContractModel`` base).

``ClaimContext`` wraps the M1 ``NormalizedClaim`` with what the pure claim model
deliberately does not hold: where every value came from (JSON pointers and raw
values), the resolved policy record, explicit information gaps and attachments
rejected during ingestion. Agents read source pointers from the context so that
every evidence item can cite the exact input field.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator

from vericlaim.core.base import (
    ContractModel,
    Identifier,
    IsoDate,
    NonEmptyStr,
    NonNegativeAmount,
)
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import ErrorCode, SourceType
from vericlaim.core.errors import StructuredError
from vericlaim.core.jsonutil import ensure_json_compatible, freeze_json

GAP_ID_PATTERN = r"^gap-[a-z0-9-]+$"


class GapKind(StrEnum):
    NOT_PROVIDED = "not_provided"
    """The input does not contain the field (or it is blank)."""
    UNRECOGNIZED_VALUE = "unrecognized_value"
    """The input contains a value outside the vocabulary; the raw value is kept."""
    UNRESOLVED_REFERENCE = "unresolved_reference"
    """A reference (e.g. ``policy_id``) could not be resolved in the supplied data."""
    ATTACHMENT_REJECTED = "attachment_rejected"
    """An attachment reference was rejected (unsupported, unsafe or malformed)."""
    ATTACHMENT_UNAVAILABLE = "attachment_unavailable"
    """An attachment could not be read (missing file, unreadable content)."""
    NO_ATTACHMENT_OF_TYPE = "no_attachment_of_type"
    """The claim provides no attachment of a given category (e.g. no document)."""
    NOT_FOUND_IN_SOURCE = "not_found_in_source"
    """A readable source does not state the field (e.g. no amount in the estimate)."""
    NOT_OBSERVED = "not_observed"
    """No observation could be produced (e.g. no image analysis provider available)."""


class IngestionGap(ContractModel):
    """Explicit missing or unusable information. Never a fraud signal by itself."""

    gap_id: str = Field(pattern=GAP_ID_PATTERN, max_length=120)
    kind: GapKind
    field: NonEmptyStr
    description: NonEmptyStr
    attachment_id: Identifier | None = None
    expected_source_type: SourceType | None = None
    source_location: NonEmptyStr | None = None
    raw_value: Any = None

    @field_validator("raw_value")
    @classmethod
    def _json_raw(cls, value: Any) -> Any:
        ensure_json_compatible(value, "raw_value")
        return freeze_json(value)


class FieldSource(ContractModel):
    """Where a canonical claim field came from in the original input file."""

    field: NonEmptyStr
    """Canonical path in ``NormalizedClaim`` (e.g. ``incident.date``)."""
    pointer: NonEmptyStr
    """RFC 6901 JSON pointer inside ``ClaimContext.source_file``."""
    raw_value: Any = None

    @field_validator("raw_value")
    @classmethod
    def _json_raw(cls, value: Any) -> Any:
        ensure_json_compatible(value, "raw_value")
        return freeze_json(value)


class AppliedDefault(ContractModel):
    """A documented default applied because the input format has no such field."""

    field: NonEmptyStr
    value: NonEmptyStr
    reason: NonEmptyStr


class PolicyRecord(ContractModel):
    """A policy record from a policy register file (e.g. ``policies.json``).

    Values are copied as stated; no applicability is assessed.
    """

    policy_id: Identifier
    product: NonEmptyStr | None = None
    effective_from: IsoDate | None = None
    effective_to: IsoDate | None = None
    coverages: tuple[NonEmptyStr, ...] = ()
    deductible_eur: NonNegativeAmount | None = None
    source_file: NonEmptyStr
    pointer: str
    """JSON pointer of the record inside ``source_file`` (e.g. ``/2``)."""
    unmapped_fields: tuple[str, ...] = ()


class ClaimContext(ContractModel):
    claim: NormalizedClaim
    source_file: NonEmptyStr
    """Display path of the input file (repository-relative POSIX path when possible)."""
    record_pointer: str
    """JSON pointer of the claim record (``""`` for a single-object file, ``/0`` in an array)."""
    base_dir: Path | None = Field(default=None, exclude=True)
    """Directory that relative attachment paths are resolved against. Never serialized."""
    field_sources: tuple[FieldSource, ...] = ()
    defaults_applied: tuple[AppliedDefault, ...] = ()
    policy_record: PolicyRecord | None = None
    policy_resolution: Literal["resolved", "unresolved", "not_attempted"] = "not_attempted"
    gaps: tuple[IngestionGap, ...] = ()
    rejected_attachments: tuple[StructuredError, ...] = ()
    unmapped_fields: tuple[str, ...] = ()

    def source_of(self, field: str) -> FieldSource | None:
        return next((s for s in self.field_sources if s.field == field), None)

    def source_ref(self, field: str) -> str | None:
        source = self.source_of(field)
        return f"{self.source_file}#{source.pointer}" if source else None


class IngestionError(ValueError):
    """Malformed claim input. ``errors`` are fatal ``invalid_input`` structured errors."""

    def __init__(self, errors: list[StructuredError] | tuple[StructuredError, ...]) -> None:
        self.errors: tuple[StructuredError, ...] = tuple(errors)
        super().__init__("; ".join(e.message for e in self.errors))


def invalid_input(message: str, *, component: str = "claim-normalizer") -> StructuredError:
    return StructuredError(
        code=ErrorCode.INVALID_INPUT, message=message, component=component, recoverable=False
    )
