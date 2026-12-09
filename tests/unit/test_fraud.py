from __future__ import annotations

import math
from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import make_store, sample_signal
from vericlaim.core.enums import AssessmentStatus, ErrorCode, FraudRisk
from vericlaim.core.fraud import FraudAssessment


def test_valid_signal_accepted() -> None:
    signal = sample_signal()
    assert signal.contribution == 0.4
    text = signal.to_official_string()
    assert "FD-TEMPORAL-01" in text
    assert "ev-pdf-estimate-amount" in text


@pytest.mark.parametrize("contribution", [-0.1, 1.5, math.nan, math.inf, True])
def test_invalid_contribution_rejected(contribution: Any) -> None:
    with pytest.raises(ValidationError):
        sample_signal(contribution=contribution)


def test_signal_without_evidence_rejected() -> None:
    """Missing evidence cannot be cited, so it cannot become a fraud signal on its own."""
    with pytest.raises(ValidationError):
        sample_signal(evidence_ids=())


@pytest.mark.parametrize(
    "overrides",
    [
        {"signal_id": "signal-1"},
        {"category": "behavioural"},
        {"severity": "critical"},
        {"explanation": " "},
        {"evidence_ids": ("ev-a", "ev-a")},
    ],
)
def test_malformed_signal_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        sample_signal(**overrides)


def test_signal_with_unknown_evidence_reported_by_store() -> None:
    fraud = FraudAssessment(
        status="evaluated",
        score=0.6,
        risk="high",
        signals=(sample_signal(evidence_ids=("ev-form-incident-date", "ev-ghost")),),
    )
    issues = make_store(fraud=fraud).integrity_issues()
    assert [(i.code, i.refs) for i in issues] == [(ErrorCode.REFERENCE_INVALID, ("ev-ghost",))]


def test_contract_exclusion_alone_is_not_a_fraud_signal() -> None:
    signal = sample_signal(
        signal_id="sig-excluded",
        category="contractual",
        severity="low",
        evidence_ids=("ev-contract-c-01",),
    )
    fraud = FraudAssessment(status="evaluated", score=0.1, risk="low", signals=(signal,))
    issues = make_store(fraud=fraud).integrity_issues()
    assert len(issues) == 1
    assert "an exclusion alone is not fraud" in issues[0].message


@pytest.mark.parametrize("category", ["duplication", "contractual"])
def test_high_risk_cannot_rest_on_weak_categories_alone(category: str) -> None:
    with pytest.raises(ValidationError, match="high risk needs"):
        FraudAssessment(
            status="evaluated", score=0.9, risk="high", signals=(sample_signal(category=category),)
        )


def test_unknown_risk_is_not_evaluated_low() -> None:
    default = FraudAssessment()
    assert default.status is AssessmentStatus.NOT_ASSESSED
    assert default.risk is FraudRisk.UNKNOWN
    assert default.score is None
    assert not default.is_evaluated_low
    incomplete = FraudAssessment(status="incomplete", missing_inputs=("estimate",))
    assert not incomplete.is_evaluated_low
    assert FraudAssessment(status="evaluated", score=0.05, risk="low").is_evaluated_low


@pytest.mark.parametrize(
    "data",
    [
        {"status": "not_assessed", "score": 0.0},
        {"status": "not_assessed", "risk": "low"},
        {"status": "incomplete", "risk": "low", "missing_inputs": ("x",)},
        {"status": "incomplete", "score": 0.2, "missing_inputs": ("x",)},
        {"status": "incomplete"},
        {"status": "evaluated", "risk": "low"},
        {"status": "evaluated", "score": 0.1},
        {"status": "evaluated", "score": 0.1, "risk": "low", "missing_inputs": ("x",)},
    ],
)
def test_assessment_status_invariants(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FraudAssessment.model_validate(data)


def test_incomplete_assessment_may_still_report_high_risk() -> None:
    assessment = FraudAssessment(
        status="incomplete", risk="high", signals=(sample_signal(),), missing_inputs=("history",)
    )
    assert assessment.risk is FraudRisk.HIGH
    assert assessment.referenced_evidence_ids() == {
        "ev-form-incident-date",
        "ev-pdf-estimate-amount",
    }


def test_duplicate_signal_ids_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate signal_id"):
        FraudAssessment(
            status="evaluated", score=0.8, risk="high", signals=(sample_signal(), sample_signal())
        )
