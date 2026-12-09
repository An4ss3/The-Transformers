from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import build_decision, covered_decision


def _review(**overrides: Any) -> dict[str, Any]:
    """An undetermined decision sent to human review with unknown risk (CLM-SYN-002 style)."""
    data = covered_decision(
        coverage_decision="undetermined",
        route="human_review",
        needs_human_review=True,
        fraud_risk="unknown",
        fraud_assessment_status="incomplete",
        fraud_score=None,
        eligible_amount_eur=None,
        citations=("ev-contract-c-03",),
        reasoning=(
            {
                "rule_id": "C-03",
                "statement": "No repair estimate was provided.",
                "evidence_ids": ("ev-contract-c-03",),
            },
        ),
        explanation="Missing repair evidence; human review required.",
    )
    data.update(overrides)
    return data


def test_valid_covered_automatic_decision() -> None:
    decision = build_decision()
    assert decision.reasoning_evidence_ids() == {"ev-pdf-estimate-amount", "ev-contract-c-05"}
    assert not decision.needs_human_review


def test_valid_human_review_decision_with_unknown_risk() -> None:
    from vericlaim.core.decision import ClaimDecision

    decision = ClaimDecision.model_validate(_review())
    assert decision.fraud_score is None


def test_valid_fraud_review_decision() -> None:
    from vericlaim.core.decision import ClaimDecision

    decision = ClaimDecision.model_validate(
        _review(
            route="fraud_review",
            fraud_risk="high",
            fraud_assessment_status="evaluated",
            fraud_score=0.8,
        )
    )
    assert decision.needs_human_review


def test_valid_not_covered_automatic_decision() -> None:
    decision = build_decision(coverage_decision="not_covered", eligible_amount_eur=None)
    assert decision.coverage_decision == "not_covered"


@pytest.mark.parametrize("coverage", ["accepted", "partially_covered", ""])
def test_invalid_coverage_decision_rejected(coverage: str) -> None:
    with pytest.raises(ValidationError):
        build_decision(coverage_decision=coverage)


@pytest.mark.parametrize("route", ["manual", "auto", "review"])
def test_invalid_route_rejected(route: str) -> None:
    with pytest.raises(ValidationError):
        build_decision(route=route)


def test_negative_eligible_amount_rejected() -> None:
    with pytest.raises(ValidationError):
        build_decision(eligible_amount_eur=-1)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"coverage_decision": "undetermined", "eligible_amount_eur": None},
            "cannot be finalized automatically",
        ),
        ({"needs_human_review": True}, "needs_human_review"),
        ({"route": "fraud_review", "needs_human_review": True}, "fraud_review requires high"),
        ({"fraud_risk": "high"}, "high fraud risk cannot be routed automatically"),
        ({"eligible_amount_eur": None}, "requires eligible_amount_eur"),
        ({"coverage_decision": "not_covered"}, "only allowed for covered"),
        ({"citations": ("ev-pdf-estimate-amount",)}, "uncited evidence"),
        ({"citations": ("ev-a", "ev-a")}, "duplicate citation"),
        ({"citations": ()}, "at least 1"),
        ({"reasoning": ()}, "at least 1"),
    ],
)
def test_contradictory_decision_states_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        build_decision(**overrides)


def test_review_routes_stay_distinct_and_require_a_human() -> None:
    from vericlaim.core.decision import ClaimDecision

    with pytest.raises(ValidationError, match="needs_human_review"):
        ClaimDecision.model_validate(_review(needs_human_review=False))
    with pytest.raises(ValidationError, match="fraud_review requires high"):
        ClaimDecision.model_validate(_review(route="fraud_review"))


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"fraud_assessment_status": "not_assessed", "fraud_score": None},
            "low risk requires an evaluated",
        ),
        (
            {"fraud_assessment_status": "incomplete", "fraud_score": None},
            "low risk requires an evaluated",
        ),
        ({"fraud_score": None}, "fraud_score is required"),
    ],
)
def test_unknown_risk_cannot_be_presented_as_low(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        build_decision(**overrides)


def test_unassessed_risk_must_be_unknown_and_has_no_score() -> None:
    from vericlaim.core.decision import ClaimDecision

    with pytest.raises(ValidationError, match="unassessed fraud risk must be unknown"):
        ClaimDecision.model_validate(
            _review(fraud_assessment_status="not_assessed", fraud_risk="high")
        )
    with pytest.raises(ValidationError, match="fraud_score is required for, and only for"):
        ClaimDecision.model_validate(_review(fraud_score=0.0))
    with pytest.raises(ValidationError, match="must conclude low or high"):
        ClaimDecision.model_validate(_review(fraud_assessment_status="evaluated", fraud_score=0.3))


def test_automatic_coverage_rejected_without_evaluated_low_risk() -> None:
    from vericlaim.core.decision import ClaimDecision

    with pytest.raises(ValidationError):
        ClaimDecision.model_validate(
            _review(
                coverage_decision="covered",
                route="automatic",
                needs_human_review=False,
                eligible_amount_eur=100,
            )
        )


@pytest.mark.parametrize(
    "text",
    [
        "Fraud is confirmed.",
        "This proves fraud.",
        "Confirmed fraud by the customer.",
        "Fraude avérée.",
    ],
)
def test_confirmed_fraud_assertions_rejected(text: str) -> None:
    with pytest.raises(ValidationError, match="asserts confirmed fraud"):
        build_decision(explanation=text)
    with pytest.raises(ValidationError, match="asserts confirmed fraud"):
        build_decision(
            reasoning=(
                {"rule_id": "C-04", "statement": text, "evidence_ids": ("ev-contract-c-01",)},
            )
        )


def test_risk_signal_wording_is_allowed() -> None:
    decision = build_decision(explanation="Fraud risk indicators require review; not proof.")
    assert "not proof" in decision.explanation
