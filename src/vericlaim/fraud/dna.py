"""FraudDNA (M3.5): transparent, rule-based fraud-risk index.

score = sum over fraud categories of ``weight(category)`` for categories with at least
one eligible finding, where an eligible finding is a material, reliable contradiction
(``RuleFinding.fraud_eligible``). Anti-double-counting:

* **category cap**: a category contributes at most its weight once, however many
  findings it has;
* **root-cause dedup**: findings sharing a ``root_cause`` count once across categories;
* the relevance gate in CrossCheck already prevents an unrelated document from
  producing separate amount and date contributions.

Never scored: missing documents or images, unresolved policies, isolated orientation
ambiguities, policy exclusions or period issues, provider failures, unassessed or
simulated observations (unless explicitly included for evaluation).

Prerequisites: for incident types where a payment could be due (collision, theft, glass)
or an unknown type, FIN-001 and TMP-001 must have been evaluated against a related
document; otherwise the assessment is ``incomplete`` (score ``None``). Risk is ``high``
for an incomplete assessment only if the partial score already reaches the high threshold.

The score is a heuristic risk index in [0, 1], **not a probability of fraud**.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from vericlaim.agents.vocabulary import slug
from vericlaim.consistency.crosscheck import REQUIRED_COVERAGE, CrossCheckResult
from vericlaim.consistency.models import RuleFinding
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.enums import AssessmentStatus, FraudCategory, FraudRisk, Severity
from vericlaim.core.fraud import FraudAssessment, FraudSignal
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.facts import CaseFacts

ConcernLevel = Literal["low", "intermediate", "high", "unknown"]
REQUIRED_FOR_PAYABLE = ("FIN-001", "TMP-001")
SCORE_QUANTUM = Decimal("0.0001")
"""Scores and thresholds are compared at 4-decimal precision, the precision of the score."""


def score_decimal(value: float | Decimal | str) -> Decimal:
    """Exact decimal form of a score or threshold, immune to binary float noise.

    ``0.35 + 0.30`` is ``0.6499999999999999`` in binary floating point; quantizing the
    decimal string representation to 4 places gives exactly ``0.6500``, so a score that
    sits on a threshold always routes the same way.
    """
    return Decimal(str(value)).quantize(SCORE_QUANTUM, rounding=ROUND_HALF_UP)


class Contribution(ContractModel):
    category: FraudCategory
    rule_id: NonEmptyStr
    weight: float
    evidence_ids: tuple[str, ...]


class SuppressedFinding(ContractModel):
    rule_id: NonEmptyStr
    reason: NonEmptyStr


class FraudBreakdown(ContractModel):
    scoring_version: NonEmptyStr
    status: AssessmentStatus
    score: float | None
    partial_score: float
    concern_level: ConcernLevel
    official_risk: FraudRisk
    thresholds: dict[str, float]
    contributions: tuple[Contribution, ...] = ()
    suppressed: tuple[SuppressedFinding, ...] = ()
    """Eligible findings not counted again (category cap or shared root cause)."""
    ineligible: tuple[SuppressedFinding, ...] = ()
    """Non-consistent findings that are not fraud signals, with the reason."""
    missing_prerequisites: tuple[NonEmptyStr, ...] = ()
    notice: NonEmptyStr = (
        "Heuristic risk index, not a probability of fraud. A signal is an "
        "indicator to verify, never proof."
    )


def _ineligible_reason(f: RuleFinding) -> str:
    if f.family.value == "contractual":
        return "contractual eligibility question, not a fraud indicator"
    if f.outcome.value == "ambiguous":
        return "uncertainty, not a material contradiction"
    if f.outcome.value == "not_evaluable":
        return "not evaluable (missing prerequisite); missing evidence is not fraud"
    return "contradiction not reliable enough for fraud scoring"


def concern_for(score: float | Decimal, config: ReasoningConfig) -> ConcernLevel:
    """low: score < low_below; intermediate: low_below <= score < high; high: score >= high."""
    value = score_decimal(score)
    if value >= score_decimal(config.thresholds.high_at_or_above):
        return "high"
    if value >= score_decimal(config.thresholds.low_below):
        return "intermediate"
    return "low"


def assess_fraud(
    facts: CaseFacts, crosscheck: CrossCheckResult, config: ReasoningConfig
) -> tuple[FraudAssessment, FraudBreakdown]:
    findings = crosscheck.findings
    eligible = sorted(
        (f for f in findings if f.fraud_eligible and f.fraud_category), key=lambda f: f.rule_id
    )
    seen_categories: set[FraudCategory] = set()
    seen_roots: set[str] = set()
    contributions: list[Contribution] = []
    suppressed: list[SuppressedFinding] = []
    signals: list[FraudSignal] = []
    for f in eligible:
        category = f.fraud_category
        if category is None:
            continue
        if category in seen_categories:
            suppressed.append(
                SuppressedFinding(rule_id=f.rule_id, reason=f"category cap: {category.value}")
            )
            continue
        if f.root_cause and f.root_cause in seen_roots:
            suppressed.append(
                SuppressedFinding(rule_id=f.rule_id, reason=f"same root cause: {f.root_cause}")
            )
            continue
        if not f.evidence_ids:
            suppressed.append(SuppressedFinding(rule_id=f.rule_id, reason="no evidence cited"))
            continue
        weight = config.weights.weight(category)
        seen_categories.add(category)
        if f.root_cause:
            seen_roots.add(f.root_cause)
        contributions.append(
            Contribution(
                category=category,
                rule_id=f.rule_id,
                weight=float(weight),
                evidence_ids=f.evidence_ids,
            )
        )
        signals.append(
            FraudSignal(
                signal_id=f"sig-{slug(f.rule_id)}",
                rule_id=f.rule_id,
                category=category,
                severity=Severity.HIGH if weight >= Decimal("0.30") else Severity.MEDIUM,
                contribution=float(weight),
                evidence_ids=f.evidence_ids,
                explanation=f.explanation[:300],
            )
        )
    ineligible = [
        SuppressedFinding(rule_id=f.rule_id, reason=_ineligible_reason(f))
        for f in findings
        if not f.fraud_eligible and f.outcome.value not in ("consistent", "not_applicable")
    ]
    total = sum((Decimal(str(c.weight)) for c in contributions), Decimal(0))
    total = score_decimal(min(total, Decimal(1)))

    itype = facts.incident_type
    incident = itype.value if itype is not None and itype.usable else None
    required = REQUIRED_COVERAGE.get(incident) if incident is not None else None
    coverages = facts.coverages
    # A payment could be due only for a payable type the policy covers (or when the type or
    # the coverages are unknown); otherwise repair evidence cannot change the outcome.
    payable = incident is None or (
        incident in config.payable_incident_types and (coverages is None or required in coverages)
    )
    missing: list[str] = []
    if payable:
        for rule_id in REQUIRED_FOR_PAYABLE:
            f = crosscheck.get(rule_id)
            if f is None or not f.evaluated:
                missing.append(
                    f"{rule_id}: "
                    + (
                        ", ".join(f.missing_prerequisites)
                        if f and f.missing_prerequisites
                        else "related repair document"
                    )
                )
    thresholds = config.thresholds.model_dump()
    concern = concern_for(total, config)
    if missing:
        risk = FraudRisk.HIGH if concern == "high" else FraudRisk.UNKNOWN
        assessment = FraudAssessment(
            status=AssessmentStatus.INCOMPLETE,
            risk=risk,
            signals=tuple(signals),
            missing_inputs=tuple(missing),
            scoring_version=config.scoring_version,
        )
        breakdown = FraudBreakdown(
            scoring_version=config.scoring_version,
            status=AssessmentStatus.INCOMPLETE,
            score=None,
            partial_score=float(total),
            concern_level="high" if concern == "high" else "unknown",
            official_risk=risk,
            thresholds=thresholds,
            contributions=tuple(contributions),
            suppressed=tuple(suppressed),
            ineligible=tuple(ineligible),
            missing_prerequisites=tuple(missing),
        )
        return assessment, breakdown
    risk = FraudRisk.HIGH if concern == "high" else FraudRisk.LOW
    assessment = FraudAssessment(
        status=AssessmentStatus.EVALUATED,
        score=float(total),
        risk=risk,
        signals=tuple(signals),
        scoring_version=config.scoring_version,
    )
    breakdown = FraudBreakdown(
        scoring_version=config.scoring_version,
        status=AssessmentStatus.EVALUATED,
        score=float(total),
        partial_score=float(total),
        concern_level=concern,
        official_risk=risk,
        thresholds=thresholds,
        contributions=tuple(contributions),
        suppressed=tuple(suppressed),
        ineligible=tuple(ineligible),
    )
    return assessment, breakdown


def breakdown_from_assessment(assessment: FraudAssessment, config: ReasoningConfig) -> ConcernLevel:
    """Concern level recomputed from a stored assessment (used by the judge and L3)."""
    if assessment.status is not AssessmentStatus.EVALUATED or assessment.score is None:
        return "high" if assessment.risk is FraudRisk.HIGH else "unknown"
    return concern_for(assessment.score, config)
