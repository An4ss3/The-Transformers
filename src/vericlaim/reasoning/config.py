"""Versioned M3 reasoning configuration (rules, weights, thresholds).

Every tunable number of M3 lives here; rule implementations read it instead of
hardcoding values. The configuration hash is part of the decision replay manifest:
a replay with a different hash is a new scenario, not an identical replay.

The fraud weights and thresholds are **initial heuristic parameters proposed by
the supervisor**, not statistically validated values (only four labeled synthetic
claims exist).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import Field

from vericlaim.core.base import ContractModel
from vericlaim.core.enums import FraudCategory
from vericlaim.core.jsonutil import canonical_json, sha256_hex

RULES_VERSION = "m3-rules-v1"


class FraudWeights(ContractModel):
    financial: float = 0.35
    temporal: float = 0.30
    visual: float = 0.20
    documentary: float = 0.15
    duplication: float = 0.10
    """Cross-claim reuse in an explicit reference history (never alone sufficient)."""

    def weight(self, category: FraudCategory) -> Decimal:
        value = getattr(self, category.value, 0.0)
        return Decimal(str(value))


class Thresholds(ContractModel):
    low_below: float = 0.30
    """score < low_below -> low concern (automatic possible if assessment complete)."""
    high_at_or_above: float = 0.65
    """score >= high_at_or_above -> high concern (official risk ``high``, fraud review)."""


class FinancialRule(ContractModel):
    minor_relative: float = 0.05
    """Relative difference up to which amounts are consistent."""
    tolerance_eur: float = 10.0
    """Absolute difference up to which amounts are consistent (rounding, fees)."""
    material_relative: float = 0.25
    material_absolute: float = 250.0
    """A difference is material only when BOTH relative and absolute thresholds are met."""
    vat_allowance_when_ht: float = 0.20
    """Extra relative tolerance when the documented amount is tax-excluded (HT)."""


class TemporalRule(ContractModel):
    grace_days: int = 1
    """Estimate dated up to this many days before the incident: administrative difference."""


class ReasoningConfig(ContractModel):
    rules_version: Literal["m3-rules-v1"] = RULES_VERSION
    scoring_version: str = Field(default="frauddna-v1", pattern=r"^[a-z0-9-]+$")
    weights: FraudWeights = FraudWeights()
    thresholds: Thresholds = Thresholds()
    financial: FinancialRule = FinancialRule()
    temporal: TemporalRule = TemporalRule()
    visual_matching: Literal["hierarchical", "exact"] = "hierarchical"
    """``exact`` exists only for the ablation study (naive part-string comparison)."""
    include_simulated_evidence: bool = False
    """Default: simulated (mock) observations are ignored by reasoning. Evaluation of the
    M2 mock fixtures sets this to True and labels every result as simulated."""
    usable_image_qualities: tuple[str, ...] = ("good", "acceptable")
    payable_incident_types: tuple[str, ...] = ("collision", "theft", "glass")
    """Incident types for which a payment could be due: their fraud assessment requires
    the financial and chronological checks against a related repair document."""

    def config_hash(self) -> str:
        return sha256_hex(canonical_json(self.model_dump(mode="json")))


DEFAULT_CONFIG = ReasoningConfig()
