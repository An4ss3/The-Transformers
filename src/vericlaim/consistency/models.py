"""CrossCheck finding model (M3-owned, built on the M1 ``ContractModel`` base)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import Field, field_validator

from vericlaim.core.base import ContractModel, EvidenceId, NonEmptyStr, RuleId
from vericlaim.core.enums import FraudCategory
from vericlaim.core.jsonutil import ensure_json_compatible, freeze_json


class RuleOutcome(StrEnum):
    CONSISTENT = "consistent"
    CONTRADICTORY = "contradictory"
    AMBIGUOUS = "ambiguous"
    NOT_APPLICABLE = "not_applicable"
    """The rule does not concern this claim (e.g. no document to compare)."""
    NOT_EVALUABLE = "not_evaluable"
    """The rule concerns the claim but a prerequisite is missing or unusable."""


class Materiality(StrEnum):
    NONE = "none"
    MINOR = "minor"
    MATERIAL = "material"


class RuleFamily(StrEnum):
    FINANCIAL = "financial"
    TEMPORAL = "temporal"
    VISUAL = "visual"
    DOCUMENTARY = "documentary"
    CONTRACTUAL = "contractual"
    DUPLICATION = "duplication"


class RuleFinding(ContractModel):
    rule_id: RuleId
    family: RuleFamily
    outcome: RuleOutcome
    materiality: Materiality = Materiality.NONE
    evidence_ids: tuple[EvidenceId, ...] = ()
    explanation: NonEmptyStr
    fraud_eligible: bool = False
    """True only for a material, reliable contradiction a fraud signal may be built from."""
    fraud_category: FraudCategory | None = None
    root_cause: str | None = None
    """Findings sharing a root cause are one anomaly (anti-double-counting)."""
    blocking: bool = False
    """True when the finding prevents an automatic coverage decision."""
    limitations: tuple[NonEmptyStr, ...] = ()
    missing_prerequisites: tuple[NonEmptyStr, ...] = ()
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("details")
    @classmethod
    def _json(cls, value: dict[str, Any]) -> dict[str, Any]:
        ensure_json_compatible(value, "details")
        return freeze_json(value)

    @property
    def evaluated(self) -> bool:
        return self.outcome in (
            RuleOutcome.CONSISTENT,
            RuleOutcome.CONTRADICTORY,
            RuleOutcome.AMBIGUOUS,
        )
