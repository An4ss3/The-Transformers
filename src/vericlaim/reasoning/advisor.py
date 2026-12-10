"""Resolution Advisor (M3.9): rule-driven next actions for incomplete or ambiguous claims.

Templates are keyed by rule outcome; no free-text generation. Actions describe what
information would resolve a blocker. They never promise an outcome.
"""

from __future__ import annotations

from typing import Literal

from vericlaim.agents.vocabulary import slug
from vericlaim.consistency.models import RuleOutcome
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import AssessmentStatus, FraudRisk, Route
from vericlaim.core.evidence import MissingEvidence
from vericlaim.reasoning.analysis import Analysis

Priority = Literal["high", "medium", "low"]


class RecommendedAction(ContractModel):
    action_id: NonEmptyStr
    priority: Priority
    reason: NonEmptyStr
    related_rule: NonEmptyStr
    requested_information: NonEmptyStr
    resolves: NonEmptyStr
    """The decision blocker this information could resolve (not a promised outcome)."""
    related_evidence_ids: tuple[str, ...] = ()
    related_missing_evidence: tuple[str, ...] = ()


_TEMPLATES: dict[tuple[str, str], tuple[Priority, str, str]] = {
    ("FIN-001", "contradictory"): (
        "high",
        "Verify the material difference between the declared "
        "amount and the repair estimate (scope, supplements, other "
        "documents).",
        "material amount discrepancy",
    ),
    ("FIN-001", "ambiguous"): (
        "medium",
        "Obtain a single definitive repair total (the estimate "
        "states several totals or several estimates disagree).",
        "no definitive repair amount",
    ),
    ("FIN-001", "not_evaluable"): (
        "high",
        "Request a repair estimate stating the total amount and its currency.",
        "documented repair amount missing",
    ),
    ("TMP-001", "contradictory"): (
        "high",
        "Confirm the estimate's relationship to the reported "
        "accident (it is dated before the incident).",
        "estimate dated before the incident",
    ),
    ("TMP-002", "not_evaluable"): (
        "high",
        "Verify the policy effective period with the policy record.",
        "policy period unknown",
    ),
    ("COV-001", "not_evaluable"): (
        "high",
        "Confirm the incident type and the policy coverages.",
        "applicable coverage unknown",
    ),
    ("DOC-001", "contradictory"): (
        "medium",
        "Confirm that the submitted repair document relates to this incident.",
        "document relevance",
    ),
    ("VIS-001", "ambiguous"): (
        "medium",
        "Confirm the affected vehicle side and position "
        "(left/right, front/rear), e.g. with a wide photograph showing the "
        "whole flank.",
        "visual orientation ambiguity",
    ),
    ("VIS-001", "contradictory"): (
        "high",
        "Request photographs of the declared damage area.",
        "visual location contradiction",
    ),
    ("VIS-002", "contradictory"): (
        "high",
        "Request clearer photographs of the declared damaged zone.",
        "declared zone shows no visible damage",
    ),
    ("VIS-002", "not_evaluable"): (
        "low",
        "Request a photograph clearly showing the declared damaged zone.",
        "declared zone not visible",
    ),
    ("VIS-003", "contradictory"): (
        "medium",
        "Request an expert assessment of the damage severity.",
        "severity contradiction",
    ),
}


def recommend(
    analysis: Analysis, decision: ClaimDecision | None, missing: tuple[MissingEvidence, ...]
) -> tuple[RecommendedAction, ...]:
    actions: dict[str, RecommendedAction] = {}

    def add(action: RecommendedAction) -> None:
        actions.setdefault(action.action_id, action)

    for f in analysis.crosscheck.findings:
        key = (f.rule_id, f.outcome.value)
        if key not in _TEMPLATES:
            continue
        if f.outcome is RuleOutcome.NOT_EVALUABLE and not (f.blocking or f.rule_id == "FIN-001"):
            continue
        if f.rule_id == "VIS-001" and f.outcome is RuleOutcome.AMBIGUOUS and not f.blocking:
            priority: Priority = "low"
        else:
            priority = _TEMPLATES[key][0]
        _, request, blocker = _TEMPLATES[key]
        add(
            RecommendedAction(
                action_id=f"act-{slug(f.rule_id)}-{slug(f.outcome.value)}",
                priority=priority,
                reason=f.explanation[:300],
                related_rule=f.rule_id,
                requested_information=request,
                resolves=blocker,
                related_evidence_ids=f.evidence_ids,
            )
        )
    for m in missing:
        if m.rule_id in ("C-03", "C-05", "C-01"):
            add(
                RecommendedAction(
                    action_id=f"act-{slug(m.requirement_id)}",
                    priority="high",
                    reason=m.description,
                    related_rule=m.rule_id or "C-03",
                    requested_information=f"Provide: {m.description.split('missing ', 1)[-1]}",
                    resolves=f"{m.rule_id} prerequisite",
                    related_missing_evidence=(m.requirement_id,),
                )
            )
    fraud = analysis.fraud
    if decision is not None and decision.route is Route.FRAUD_REVIEW:
        add(
            RecommendedAction(
                action_id="act-fraud-review",
                priority="high",
                reason="Material contradictions reach the high-concern threshold (C-04).",
                related_rule="C-04",
                requested_information="Fraud investigation of the listed "
                "indicators; indicators are not proof.",
                resolves="fraud review (C-04)",
                related_evidence_ids=tuple(e for s in fraud.signals for e in s.evidence_ids),
            )
        )
    elif fraud.status is AssessmentStatus.INCOMPLETE and fraud.risk is not FraudRisk.HIGH:
        add(
            RecommendedAction(
                action_id="act-complete-fraud-assessment",
                priority="medium",
                reason="Fraud assessment incomplete: " + "; ".join(fraud.missing_inputs),
                related_rule="FRAUD-DNA",
                requested_information="The missing prerequisites listed in the reason.",
                resolves="fraud risk unknown (not low)",
            )
        )
    order = {"high": 0, "medium": 1, "low": 2}
    return tuple(sorted(actions.values(), key=lambda a: (order[a.priority], a.action_id)))
