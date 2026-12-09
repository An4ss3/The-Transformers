"""FraudDNA contracts: evidence-backed risk signals and the assessment envelope.

No scoring rules, weights or thresholds live here (M3). This module only fixes
what a signal and an assessment must look like.

Principles encoded as invariants:

* Every signal cites at least one existing evidence item. An *absence* of
  evidence cannot be cited, so missing evidence alone cannot become a signal
  (it is a ``MissingEvidence`` entry and routes to human review).
* A ``contractual`` signal must also cite non-contract evidence (enforced by the
  store): a contract exclusion alone is a coverage outcome, not fraud.
* ``high`` risk cannot rest only on ``duplication`` or ``contractual`` signals.
* Scores are bounded risk indicators, **not** statistical fraud probabilities.
* ``unknown`` risk is never equivalent to ``low``: ``low`` requires an
  ``evaluated`` assessment.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from vericlaim.core.base import (
    ContractModel,
    EvidenceId,
    Identifier,
    NonEmptyStr,
    Probability,
    RuleId,
    unique_or_raise,
)
from vericlaim.core.enums import AssessmentStatus, FraudCategory, FraudRisk, Severity

SIGNAL_ID_PATTERN = r"^sig-[a-z0-9-]+$"
SignalId = Annotated[str, Field(pattern=SIGNAL_ID_PATTERN)]

WEAK_ALONE_CATEGORIES: frozenset[FraudCategory] = frozenset(
    {FraudCategory.DUPLICATION, FraudCategory.CONTRACTUAL}
)
"""Categories that cannot, on their own, justify ``high`` risk."""


class FraudSignal(ContractModel):
    signal_id: SignalId
    rule_id: RuleId
    category: FraudCategory
    severity: Severity
    contribution: Probability
    """Bounded contribution in [0, 1] to the aggregated risk score (weights are M3)."""
    evidence_ids: Annotated[tuple[EvidenceId, ...], Field(min_length=1)]
    explanation: NonEmptyStr

    @model_validator(mode="after")
    def _unique_refs(self) -> FraudSignal:
        unique_or_raise(self.evidence_ids, f"evidence_id in {self.signal_id}")
        return self

    def to_official_string(self) -> str:
        refs = ", ".join(self.evidence_ids)
        return (
            f"[{self.signal_id}] {self.rule_id} ({self.category.value}, {self.severity.value}, "
            f"+{self.contribution:g}): {self.explanation} [evidence: {refs}]"
        )


class FraudAssessment(ContractModel):
    """Internal FraudDNA result.

    ``status`` semantics:

    * ``not_assessed``: nothing ran. ``score`` is ``None``, ``risk`` is ``unknown``, no signals.
    * ``incomplete``: some rules ran but ``missing_inputs`` prevented a full
      assessment. ``score`` is ``None``; ``risk`` is ``unknown``, or ``high`` if
      strong signals were nevertheless observed. Never ``low``.
    * ``evaluated``: all rules ran. ``score`` is required and ``risk`` is ``low`` or ``high``.
    """

    status: AssessmentStatus = AssessmentStatus.NOT_ASSESSED
    score: Probability | None = None
    risk: FraudRisk = FraudRisk.UNKNOWN
    signals: tuple[FraudSignal, ...] = ()
    missing_inputs: tuple[NonEmptyStr, ...] = ()
    scoring_version: Identifier | None = None

    @model_validator(mode="after")
    def _status_invariants(self) -> FraudAssessment:
        unique_or_raise([s.signal_id for s in self.signals], "signal_id")
        status, risk = self.status, self.risk
        if status is AssessmentStatus.NOT_ASSESSED:
            if self.score is not None or risk is not FraudRisk.UNKNOWN or self.signals:
                raise ValueError("not_assessed requires score=None, risk=unknown and no signals")
        elif status is AssessmentStatus.INCOMPLETE:
            if self.score is not None:
                raise ValueError("an incomplete assessment must not report a score")
            if risk is FraudRisk.LOW:
                raise ValueError("an incomplete assessment cannot conclude low risk")
            if not self.missing_inputs:
                raise ValueError("an incomplete assessment must list missing_inputs")
        else:  # EVALUATED
            if self.score is None:
                raise ValueError("an evaluated assessment requires a score")
            if risk is FraudRisk.UNKNOWN:
                raise ValueError("an evaluated assessment must conclude low or high")
            if self.missing_inputs:
                raise ValueError("an evaluated assessment cannot have missing_inputs")
        if risk is FraudRisk.HIGH:
            strong = [s for s in self.signals if s.category not in WEAK_ALONE_CATEGORIES]
            if not strong:
                raise ValueError(
                    "high risk needs at least one signal outside duplication/contractual"
                )
        return self

    @property
    def is_evaluated_low(self) -> bool:
        """The only condition under which decision logic may treat risk as low."""
        return self.status is AssessmentStatus.EVALUATED and self.risk is FraudRisk.LOW

    def referenced_evidence_ids(self) -> frozenset[str]:
        return frozenset(i for s in self.signals for i in s.evidence_ids)
