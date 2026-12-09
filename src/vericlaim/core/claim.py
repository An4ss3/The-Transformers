"""Canonical internal claim representation (``NormalizedClaim``).

Two official input shapes exist and differ structurally:

* ``data/sample-claim/claim.json`` (``InputFormat.SAMPLE_CLAIM``): nested
  ``incident.estimated_amount_eur``, an embedded ``policy`` object, typed
  attachments ``{"type", "path"}``, ``declared_at`` and ``incident.location``,
  but no ``incident.type``.
* ``data/synthetic-dataset/claims.json`` (``InputFormat.SYNTHETIC_DATASET``):
  top-level ``policy_id`` and ``estimated_amount_eur``, ``incident.type``,
  ``reported_by`` and untyped attachment path strings.

The field-by-field mapping is documented in ``docs/SHARED_CONTRACTS.md``. The
normalizer that applies it belongs to the ingestion layer (M2).

Rules enforced here:

* Structurally invalid input (blank IDs, impossible dates, negative or
  non-finite amounts, unsupported domain or attachment type) raises a
  ``ValidationError``; it maps to ``ErrorCode.INVALID_INPUT``.
* Absent optional information (no attachments, no description, no amount, no
  incident type) is valid input. It is reported by :meth:`NormalizedClaim.information_gaps`
  so downstream steps can treat it as *missing evidence*, never as a fraud signal.
* Nothing is invented: unknown values stay ``None``.
* File existence and path containment are checked by the ingestion layer, not here.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator

from vericlaim.core.base import (
    ContractModel,
    Identifier,
    IsoDate,
    NonEmptyStr,
    NonNegativeAmount,
    UtcDatetime,
    unique_or_raise,
)
from vericlaim.core.enums import AttachmentType, AttachmentTypeOrigin, Domain, IncidentType

MEDIA_TYPE_PATTERN = r"^[a-z]+/[a-z0-9.+-]+$"


class InputFormat(StrEnum):
    SAMPLE_CLAIM = "sample_claim"
    SYNTHETIC_DATASET = "synthetic_dataset"


class Attachment(ContractModel):
    """A reference to a claim attachment. The data model never opens the file."""

    attachment_id: Identifier
    attachment_type: AttachmentType
    type_origin: AttachmentTypeOrigin
    source_ref: Annotated[NonEmptyStr, Field(max_length=512)]
    """Path or reference exactly as given in the input (e.g. ``../sample-claim/x.svg``).
    Resolution and containment checks happen in the ingestion layer."""
    media_type: Annotated[str, Field(pattern=MEDIA_TYPE_PATTERN)] | None = None
    """Observed media type when known (``image/svg+xml``, ``text/plain``...)."""

    @field_validator("source_ref")
    @classmethod
    def _no_control_characters(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("source_ref must not contain control characters")
        return value


class PolicyReference(ContractModel):
    """Policy information. Synthetic claims carry only ``policy_id``; the sample
    claim also embeds ``coverage`` and ``deductible_eur``. Policy terms from
    ``policies.json`` are loaded separately and are not copied into the claim."""

    policy_id: Identifier
    coverage_label: NonEmptyStr | None = None
    """Free-text coverage as declared in the claim (e.g. ``"dommages collision"``)."""
    deductible_eur: NonNegativeAmount | None = None


class Incident(ContractModel):
    date: IsoDate
    incident_type: IncidentType | None = None
    """``None`` when the input does not state a type (sample-claim format)."""
    description: NonEmptyStr | None = None
    location: NonEmptyStr | None = None


class Financials(ContractModel):
    declared_amount: NonNegativeAmount | None = None
    currency: Literal["EUR"]
    """Both official formats use ``*_eur`` field names; no other currency exists yet."""


class InformationGap(ContractModel):
    """Structurally valid but absent information (missing evidence, not invalid input)."""

    field: NonEmptyStr
    reason: NonEmptyStr


class NormalizedClaim(ContractModel):
    claim_id: Identifier
    domain: Domain
    input_format: InputFormat
    policy: PolicyReference
    incident: Incident
    financials: Financials
    attachments: tuple[Attachment, ...] = ()
    declared_at: UtcDatetime | None = None
    reported_by: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _check_attachments(self) -> NormalizedClaim:
        # Temporal contradictions (e.g. declared_at before the incident date) are NOT
        # rejected here: they are evidence for CrossCheck/FraudDNA, not invalid input.
        unique_or_raise([a.attachment_id for a in self.attachments], "attachment_id")
        return self

    def attachments_of(self, attachment_type: AttachmentType) -> tuple[Attachment, ...]:
        return tuple(a for a in self.attachments if a.attachment_type == attachment_type)

    def information_gaps(self) -> tuple[InformationGap, ...]:
        """Absent optional information, in a stable order.

        This is a structural listing only. Whether a gap blocks a decision (e.g.
        clause C-03 evidence requirements) is decided by M3 rules.
        """
        gaps: list[InformationGap] = []
        if not self.attachments:
            gaps.append(InformationGap(field="attachments", reason="no attachment provided"))
        if self.incident.description is None:
            gaps.append(InformationGap(field="incident.description", reason="not provided"))
        if self.incident.incident_type is None:
            gaps.append(InformationGap(field="incident.incident_type", reason="not provided"))
        if self.financials.declared_amount is None:
            gaps.append(InformationGap(field="financials.declared_amount", reason="not provided"))
        return tuple(gaps)
