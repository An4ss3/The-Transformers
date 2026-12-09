"""BlindJudge decision contract (``ClaimDecision``).

Coverage (``covered`` / ``not_covered`` / ``undetermined``), routing
(``automatic`` / ``human_review`` / ``fraud_review``) and fraud risk
(``low`` / ``high`` / ``unknown``) are separate dimensions. Invariants tie them
together without merging them:

1. ``undetermined`` coverage cannot be finalized automatically.
2. ``human_review`` and ``fraud_review`` set ``needs_human_review=True``;
   ``automatic`` sets it to ``False``. The two review routes stay distinct.
3. ``fraud_review`` requires ``high`` risk; ``high`` risk is never automatic.
   ``automatic`` requires an ``evaluated`` fraud assessment (supervisor policy):
   unassessed or incomplete risk always goes to human review.
4. ``low`` risk requires an ``evaluated`` fraud assessment. ``unknown`` is not low.
5. ``fraud_score`` is present only for an evaluated assessment.
6. ``covered`` + ``automatic`` requires an evaluated low risk and an eligible amount.
7. ``eligible_amount_eur`` is non-negative and only allowed when ``covered``.
8. Every reasoning item cites evidence, and every cited ID appears in ``citations``.
9. No text may assert confirmed fraud.

Citation *existence* against the evidence store is checked by TrustGate L2,
because a decision alone does not know which evidence exists. Existence is not
justification: whether cited evidence actually supports a statement is L3
semantic validation, which is not implemented in M1.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import Field, model_validator

from vericlaim.core.base import (
    ContractModel,
    EvidenceId,
    Identifier,
    NonEmptyStr,
    NonNegativeAmount,
    Probability,
    RuleId,
    unique_or_raise,
)
from vericlaim.core.enums import AssessmentStatus, CoverageDecision, FraudRisk, Route

_CONFIRMED_FRAUD = re.compile(
    r"(?i)\b(fraud\s+(is\s+)?(confirmed|proven|established)|confirmed\s+fraud|proves?\s+fraud"
    r"|fraude\s+(av[ée]r[ée]e|confirm[ée]e|prouv[ée]e))\b"
)


def _no_fraud_assertion(text: str, where: str) -> None:
    if _CONFIRMED_FRAUD.search(text):
        raise ValueError(f"{where} asserts confirmed fraud; only risk signals may be reported")


class ReasoningItem(ContractModel):
    rule_id: RuleId
    statement: NonEmptyStr
    evidence_ids: Annotated[tuple[EvidenceId, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def _check(self) -> ReasoningItem:
        unique_or_raise(self.evidence_ids, f"evidence_id in reasoning {self.rule_id}")
        _no_fraud_assertion(self.statement, f"reasoning {self.rule_id}")
        return self


class ClaimDecision(ContractModel):
    claim_id: Identifier
    coverage_decision: CoverageDecision
    route: Route
    needs_human_review: bool
    fraud_risk: FraudRisk
    fraud_assessment_status: AssessmentStatus
    fraud_score: Probability | None = None
    eligible_amount_eur: NonNegativeAmount | None = None
    citations: Annotated[tuple[EvidenceId, ...], Field(min_length=1)]
    """Canonical citations: evidence IDs only (clauses appear as ``ev-contract-*``)."""
    reasoning: Annotated[tuple[ReasoningItem, ...], Field(min_length=1)]
    confidence: Probability | None = None
    """Optional, rule-derived confidence. Not a calibrated probability."""
    explanation: NonEmptyStr

    @model_validator(mode="after")
    def _invariants(self) -> ClaimDecision:
        unique_or_raise(self.citations, "citation")
        coverage, route, risk = self.coverage_decision, self.route, self.fraud_risk
        status = self.fraud_assessment_status

        if coverage is CoverageDecision.UNDETERMINED and route is Route.AUTOMATIC:
            raise ValueError("an undetermined decision cannot be finalized automatically")
        if self.needs_human_review != (route is not Route.AUTOMATIC):
            raise ValueError("needs_human_review must be true exactly for review routes")
        if route is Route.FRAUD_REVIEW and risk is not FraudRisk.HIGH:
            raise ValueError("fraud_review requires high fraud risk")
        if risk is FraudRisk.HIGH and route is Route.AUTOMATIC:
            raise ValueError("high fraud risk cannot be routed automatically")

        if risk is FraudRisk.LOW and status is not AssessmentStatus.EVALUATED:
            raise ValueError("low risk requires an evaluated fraud assessment (unknown is not low)")
        if status is AssessmentStatus.NOT_ASSESSED and risk is not FraudRisk.UNKNOWN:
            raise ValueError("an unassessed fraud risk must be unknown")
        if status is AssessmentStatus.EVALUATED and risk is FraudRisk.UNKNOWN:
            raise ValueError("an evaluated assessment must conclude low or high")
        if (self.fraud_score is not None) != (status is AssessmentStatus.EVALUATED):
            raise ValueError("fraud_score is required for, and only for, an evaluated assessment")

        # Supervisor policy (ADR-10): unassessed or incomplete fraud risk always needs a human.
        if route is Route.AUTOMATIC and status is not AssessmentStatus.EVALUATED:
            raise ValueError(
                "an automatic decision requires an evaluated fraud assessment; "
                "unassessed or incomplete risk must be routed to human review"
            )

        if coverage is CoverageDecision.COVERED and route is Route.AUTOMATIC:
            if not (status is AssessmentStatus.EVALUATED and risk is FraudRisk.LOW):
                raise ValueError("automatic coverage requires an evaluated low fraud risk")
            if self.eligible_amount_eur is None:
                raise ValueError("automatic coverage requires eligible_amount_eur")
        if self.eligible_amount_eur is not None and coverage is not CoverageDecision.COVERED:
            raise ValueError("eligible_amount_eur is only allowed for covered decisions")

        cited = set(self.citations)
        for index, item in enumerate(self.reasoning):
            missing = [i for i in item.evidence_ids if i not in cited]
            if missing:
                raise ValueError(f"reasoning[{index}] uses uncited evidence: {', '.join(missing)}")
        _no_fraud_assertion(self.explanation, "explanation")
        return self

    def reasoning_evidence_ids(self) -> frozenset[str]:
        return frozenset(i for r in self.reasoning for i in r.evidence_ids)
