from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.m3.helpers import base_collision, official, reason
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode, Route
from vericlaim.core.fraud import FraudAssessment
from vericlaim.decision.blind_judge import RuleBasedBlindJudge, eligible_amount
from vericlaim.decision.judge import BlindJudge
from vericlaim.evidence.clauses import cited_clause_ids
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.reasoning.config import DEFAULT_CONFIG
from vericlaim.trust.gate import L3_IMPLEMENTED, TrustGate
from vericlaim.trust.semantic import L3_SEMANTIC_VALIDATOR_IMPLEMENTED, RuleSemanticValidator

OFFICIAL = json.loads(
    (
        Path(__file__).resolve().parents[2] / "data" / "synthetic-dataset" / "expected-results.json"
    ).read_text(encoding="utf-8")
)


@pytest.mark.parametrize("expected", OFFICIAL, ids=lambda e: e["claim_id"])
def test_official_development_benchmark(expected: dict[str, Any]) -> None:
    result = reason(official(expected["claim_id"]))
    assert result.status == "decided", result.errors
    d = result.decision
    assert d.coverage_decision.value == expected["coverage_decision"]
    assert d.route.value == expected["route"]
    assert d.fraud_risk.value == expected["fraud_risk"]
    clauses = cited_clause_ids(d.citations, result.snapshot.store.evidences)
    assert set(expected["required_citations"]) <= set(clauses)
    assert result.validation.levels_checked[-1].value == "L3_semantic"


def test_syn001_eligible_amount_is_1550() -> None:
    d = reason(official("CLM-SYN-001")).decision
    assert d.eligible_amount_eur == 1550.0
    c05 = next(r for r in d.reasoning if r.rule_id == "C-05")
    assert "ev-policy-record-deductible" in c05.evidence_ids
    assert "ev-contract-c-05" in c05.evidence_ids


def test_eligible_amount_is_decimal_safe_and_never_negative() -> None:
    from decimal import Decimal

    assert eligible_amount(Decimal("1850"), Decimal("1850"), Decimal("300")) == Decimal("1550.00")
    assert eligible_amount(Decimal("1000.10"), Decimal("1200"), Decimal("0.20")) == Decimal(
        "999.90"
    )
    assert eligible_amount(Decimal("100"), Decimal("150"), Decimal("300")) == Decimal("0.00")
    assert eligible_amount(None, Decimal("80.555"), Decimal("0")) == Decimal("80.56")


def test_judge_is_the_m1_protocol_and_decides_from_the_snapshot_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = reason(official("CLM-SYN-001"))
    text = result.snapshot.to_json()
    monkeypatch.chdir(tmp_path)
    assert os.listdir(tmp_path) == []

    def blocked(*_a: object, **_k: object) -> None:
        raise AssertionError("BlindJudge tried to open a file")

    monkeypatch.setattr("builtins.open", blocked)
    monkeypatch.setattr(Path, "open", blocked)
    monkeypatch.setattr(Path, "read_text", blocked)
    snapshot = ValidatedEvidenceStore.from_json(text)
    judge = RuleBasedBlindJudge()
    assert isinstance(judge, BlindJudge)
    assert judge.decide(snapshot) == result.decision


def test_judge_rejects_raw_inputs() -> None:
    judge = RuleBasedBlindJudge()
    for raw in (official("CLM-SYN-001"), official("CLM-SYN-001").store, {"claim_id": "x"}):
        with pytest.raises(TypeError, match="ValidatedEvidenceStore"):
            judge.decide(raw)  # type: ignore[arg-type]


def test_coverage_and_route_are_separate() -> None:
    d = reason(base_collision("J1", incident_type="mechanical_failure", declared=3100).store())
    assert d.decision.coverage_decision.value == "not_covered"
    assert d.decision.route is Route.HUMAN_REVIEW  # contested exclusion under collision cover
    outside = reason(
        base_collision("J2", incident_date="2027-02-01", doc_date="2027-02-02").store()
    )
    assert (outside.decision.coverage_decision.value, outside.decision.route) == (
        "not_covered",
        Route.AUTOMATIC,
    )


def test_every_reason_cites_existing_evidence_and_no_fraud_assertion() -> None:
    for cid in ("CLM-DEMO-001", "CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        result = reason(official(cid))
        ids = {e.evidence_id for e in result.snapshot.store.evidences}
        assert set(result.decision.citations) <= ids
        assert all(r.evidence_ids for r in result.decision.reasoning)
        assert "fraud confirmed" not in result.decision.explanation.lower()


def test_empty_evidence_is_a_structured_error() -> None:
    from vericlaim.evidence.internal import InternalEvidenceStore

    result = reason(InternalEvidenceStore(claim_id="EMPTY"))
    assert result.status == "error"
    assert result.decision is None
    assert result.errors[0].code is ErrorCode.NEEDS_HUMAN_REVIEW


# --- TrustGate L3 -----------------------------------------------------------------------------


def _validate(decision: ClaimDecision, snapshot: ValidatedEvidenceStore):
    return TrustGate().validate_decision(
        decision, snapshot, semantic_validator=RuleSemanticValidator()
    )


def _mutate(decision: ClaimDecision, **changes: Any) -> ClaimDecision:
    return ClaimDecision.model_validate({**decision.model_dump(mode="json"), **changes})


def test_l3_flags() -> None:
    assert L3_SEMANTIC_VALIDATOR_IMPLEMENTED is True
    assert L3_IMPLEMENTED is False  # M1 built-in default untouched; L3 is injected


def test_l3_accepts_engine_decisions() -> None:
    for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        result = reason(official(cid))
        assert _validate(result.decision, result.snapshot).valid


def test_l3_rejects_an_unrelated_existing_citation() -> None:
    result = reason(official("CLM-SYN-001"))
    data = result.decision.model_dump(mode="json")
    swap = {"ev-policy-record-deductible": "ev-form-reported-by"}
    data["citations"] = [swap.get(c, c) for c in data["citations"]]
    for item in data["reasoning"]:
        item["evidence_ids"] = [swap.get(c, c) for c in item["evidence_ids"]]
    res = _validate(ClaimDecision.model_validate(data), result.snapshot)
    assert not res.valid
    assert any("not relevant to rule C-05" in i.message for i in res.issues)


def test_l3_rejects_coverage_flip() -> None:
    result = reason(official("CLM-SYN-001"))
    res = _validate(
        _mutate(result.decision, coverage_decision="not_covered", eligible_amount_eur=None),
        result.snapshot,
    )
    assert any("not_covered without a recomputable reason" in i.message for i in res.issues)


def test_l3_rejects_automatic_when_prerequisites_are_missing() -> None:
    store = (
        base_collision("L3A", doc_parts=["left_front_door"])
        .image(
            "att-2",
            "good",
            ["right_front_door"],
            [("right_front_door", "damage_visible", "dent", "moderate")],
        )
        .store()
    )
    result = reason(store)  # unresolved orientation -> undetermined / human review
    assert result.decision.route is Route.HUMAN_REVIEW
    forged = _mutate(
        result.decision,
        coverage_decision="covered",
        route="automatic",
        needs_human_review=False,
        eligible_amount_eur=1000.0,
    )
    res = _validate(forged, result.snapshot)
    assert any("automatic coverage with unresolved" in i.message for i in res.issues)


def test_l3_rejects_altered_eligible_amount() -> None:
    result = reason(official("CLM-SYN-001"))
    res = _validate(_mutate(result.decision, eligible_amount_eur=1850.0), result.snapshot)
    assert any("!= recomputed 1550.00" in i.message for i in res.issues)


def test_l3_rejects_an_altered_fraud_contribution() -> None:
    result = reason(official("CLM-SYN-003"))
    store = result.snapshot.store
    signals = tuple(
        s.model_copy(update={"contribution": 0.5}) if s.rule_id == "FIN-001" else s
        for s in store.fraud.signals
    )
    fraud = FraudAssessment(
        status="evaluated",
        score=0.8,
        risk="high",
        signals=signals,
        scoring_version=store.fraud.scoring_version,
    )
    tampered = TrustGate().create_snapshot(store.model_copy(update={"fraud": fraud}))
    decision = _mutate(result.decision, fraud_score=0.8)
    res = _validate(decision, tampered)
    assert any("configured weight is 0.35" in i.message for i in res.issues)


def test_l3_rejects_unsupported_contractual_conclusion() -> None:
    result = reason(official("CLM-SYN-001"))
    data = result.decision.model_dump(mode="json")
    data.update(coverage_decision="not_covered", eligible_amount_eur=None)
    data["reasoning"] = [
        {
            "rule_id": "C-02",
            "statement": "Excluded as a mechanical failure.",
            "evidence_ids": ["ev-form-incident-type", "ev-contract-c-02"],
        }
    ]
    data["citations"] = ["ev-form-incident-type", "ev-contract-c-02"]
    res = _validate(ClaimDecision.model_validate(data), result.snapshot)
    messages = " ".join(i.message for i in res.issues)
    assert "C-02 exclusion asserted but the incident is not" in messages


def test_l3_rejects_unknown_rules_and_missing_required_clause() -> None:
    result = reason(official("CLM-SYN-002"))
    data = result.decision.model_dump(mode="json")
    data["reasoning"][0]["rule_id"] = "MAGIC-1"
    assert any(
        "unknown reasoning rule" in i.message
        for i in _validate(ClaimDecision.model_validate(data), result.snapshot).issues
    )
    data = result.decision.model_dump(mode="json")
    data["reasoning"][0]["evidence_ids"] = ["ev-form-incident-description"]
    data["citations"] = [c for c in data["citations"] if c != "ev-contract-c-03"]
    assert any(
        "must cite clause C-03" in i.message
        for i in _validate(ClaimDecision.model_validate(data), result.snapshot).issues
    )


def test_l3_rejects_inflated_confidence() -> None:
    result = reason(official("CLM-SYN-003"))
    res = _validate(_mutate(result.decision, confidence=0.99), result.snapshot)
    assert any("confidence exceeds" in i.message for i in res.issues)


def test_pipeline_rejects_and_keeps_the_rejected_decision_for_audit() -> None:
    from vericlaim.reasoning import service

    original = service.RuleSemanticValidator

    class Strict(original):  # type: ignore[misc, valid-type]
        def validate(self, decision, snapshot):
            from vericlaim.trust.semantic import _issue

            return (_issue("x", "forced failure for the test"),)

    service.RuleSemanticValidator = Strict  # type: ignore[misc]
    try:
        result = reason(official("CLM-SYN-001"))
    finally:
        service.RuleSemanticValidator = original  # type: ignore[misc]
    assert result.status == "rejected"
    assert result.decision is None
    assert result.rejected_decision is not None
    assert result.errors[0].code is ErrorCode.SEMANTIC_VALIDATION_FAILED


def test_config_default_is_used_by_validator() -> None:
    assert RuleSemanticValidator().config == DEFAULT_CONFIG
