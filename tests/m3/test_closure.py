"""M3 closure checks: threshold integrity, What-If integrity, L3 enforcement, DOC-002 and
replay integrity."""

from __future__ import annotations

from decimal import Decimal

import pytest
from evaluation.m3.runner import fixture_handoffs
from evaluation.m3.scenarios import scenarios

from tests.m3.helpers import base_collision, contract, official, reason
from vericlaim.consistency.crosscheck import ReferenceEntry, ReferenceIndex
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import (
    AssessmentStatus,
    FraudCategory,
    FraudRisk,
    Route,
    Severity,
    ValidationLevel,
)
from vericlaim.core.fraud import FraudAssessment, FraudSignal
from vericlaim.decision.blind_judge import HYPOTHETICAL_PREFIX, RuleBasedBlindJudge
from vericlaim.evidence.internal import ConsistencyIssue
from vericlaim.fraud.dna import concern_for, score_decimal
from vericlaim.reasoning import service
from vericlaim.reasoning.config import DEFAULT_CONFIG, FraudWeights, ReasoningConfig
from vericlaim.reasoning.output import official_decision
from vericlaim.reasoning.replay import decision_digest, replay
from vericlaim.reasoning.whatif import AddRepairEstimate, ReplaceValue, what_if
from vericlaim.retrieval.contract import parse_contract
from vericlaim.trust.gate import TrustGate
from vericlaim.trust.semantic import RuleSemanticValidator


def _scenario(sid: str):
    return next(s for s in scenarios() if s.scenario_id == sid)


# --- 1. FraudDNA threshold integrity ------------------------------------------------------


def test_float_noise_cannot_move_a_score_off_the_threshold() -> None:
    assert 0.35 + 0.30 != 0.65  # binary floating point
    assert score_decimal(0.35 + 0.30) == Decimal("0.6500")
    assert concern_for(0.35 + 0.30, DEFAULT_CONFIG) == "high"
    assert concern_for(0.1 + 0.2, DEFAULT_CONFIG) == "intermediate"


@pytest.mark.parametrize(
    ("score", "concern"),
    [
        (0.0, "low"),
        (0.2999, "low"),
        (0.30, "intermediate"),
        (0.6499, "intermediate"),
        (0.65, "high"),
        (0.6501, "high"),
        (1.0, "high"),
    ],
)
def test_threshold_bands_are_exact(score: float, concern: str) -> None:
    assert concern_for(score, DEFAULT_CONFIG) == concern
    assert concern_for(Decimal(str(score)), DEFAULT_CONFIG) == concern


@pytest.mark.parametrize(
    ("financial", "score", "route", "risk", "concern"),
    [
        (0.3499, 0.6499, "human_review", "low", "intermediate"),
        (0.35, 0.65, "fraud_review", "high", "high"),
        (0.3501, 0.6501, "fraud_review", "high", "high"),
    ],
)
def test_syn003_routing_below_at_and_above_the_high_threshold(
    financial: float, score: float, route: str, risk: str, concern: str
) -> None:
    config = ReasoningConfig(weights=FraudWeights(financial=financial))
    result = reason(official("CLM-SYN-003"), config)
    assert result.l3_validated
    assert result.decision.fraud_score == score
    assert (result.decision.route.value, result.decision.fraud_risk.value) == (route, risk)
    assert result.fraud_concern == concern
    out = official_decision(result)
    assert out["fraud_concern_level"] == concern
    assert out["needs_human_review"] is True


def test_intermediate_concern_is_never_published_as_automatic() -> None:
    result = reason(base_collision("CL-INT", declared=2000, doc_amount=1200).store())
    assert result.fraud_concern == "intermediate"
    assert (result.decision.fraud_risk, result.decision.route) == (
        FraudRisk.LOW,
        Route.HUMAN_REVIEW,
    )
    forced = ClaimDecision.model_validate(
        {
            **result.decision.model_dump(mode="json"),
            "coverage_decision": "covered",
            "eligible_amount_eur": 1000.0,
            "route": "automatic",
            "needs_human_review": False,
        }
    )
    issues = RuleSemanticValidator().validate(forced, result.snapshot)
    assert any("evaluated low-concern" in i.message for i in issues)


# --- 2. What-If integrity -----------------------------------------------------------------


def _hyp_evidence(comparison) -> list:
    return [
        e
        for e in comparison.result.snapshot.store.evidences
        if e.evidence_id.startswith("ev-whatif-")
    ]


def test_what_if_estimate_holds_only_supplied_values() -> None:
    original = reason(official("CLM-SYN-002"))
    comparison = what_if(original, (AddRepairEstimate(amount=4200),))
    hyp = _hyp_evidence(comparison)
    assert [e.attributes["field"] for e in hyp] == ["repair_amount"]
    assert "currency" not in hyp[0].attributes
    assert "amount_basis" not in hyp[0].attributes
    result = comparison.result
    assert result.analysis.crosscheck.get("FIN-001").outcome.value == "not_evaluable"
    assert result.decision.route is not Route.AUTOMATIC

    dated = what_if(original, (AddRepairEstimate(amount=4200, currency="EUR"),))
    assert {e.attributes["field"] for e in _hyp_evidence(dated)} == {"repair_amount"}
    fraud = dated.result.snapshot.store.fraud
    assert fraud.status is AssessmentStatus.INCOMPLETE
    assert fraud.risk is FraudRisk.UNKNOWN
    assert dated.result.decision.route is Route.HUMAN_REVIEW


def test_syn002_complete_hypothetical_estimate_is_justified_and_separate() -> None:
    original = reason(official("CLM-SYN-002"))
    digest, before = original.snapshot.content_digest, original.decision.model_dump_json()
    comparison = what_if(
        original,
        (
            AddRepairEstimate(
                amount=4200, currency="EUR", estimate_date="2026-11-21", parts=("front_bumper",)
            ),
        ),
    )
    result = comparison.result
    # Full engine re-run: every rule prerequisite is met, L3 validated the decision.
    assert result.l3_validated
    assert comparison.hypothetical == {
        "status": "decided",
        "coverage_decision": "covered",
        "route": "automatic",
        "fraud_risk": "low",
        "fraud_score": 0.0,
        "eligible_amount_eur": 3700.0,
    }
    outcomes = {f.rule_id: f.outcome.value for f in result.analysis.crosscheck.findings}
    assert outcomes["FIN-001"] == outcomes["TMP-001"] == outcomes["DOC-001"] == "consistent"
    assert result.snapshot.store.fraud.status is AssessmentStatus.EVALUATED
    # Original evidence kept, original snapshot and decision unchanged.
    original_ids = {e.evidence_id for e in original.snapshot.store.evidences}
    assert original_ids <= {e.evidence_id for e in result.snapshot.store.evidences}
    assert original.snapshot.content_digest == digest == comparison.original_snapshot_digest
    assert original.snapshot.verify_digest()
    assert original.decision.model_dump_json() == before
    assert comparison.original_decision_digest == decision_digest(original.decision)
    assert comparison.removed_material_findings == ()
    # Visibly separate from real decisions.
    assert result.hypothetical is True
    assert result.decision.explanation.startswith(HYPOTHETICAL_PREFIX)
    assert not original.decision.explanation.startswith(HYPOTHETICAL_PREFIX)
    assert official_decision(result)["hypothetical"] is True
    assert result.snapshot.content_digest != digest


def test_what_if_preserves_visual_contradiction_of_the_original() -> None:
    config = ReasoningConfig(include_simulated_evidence=True)
    original = reason(fixture_handoffs()["CLM-SYN-002"], config)
    assert original.analysis.crosscheck.get("VIS-002").outcome.value == "contradictory"
    estimate = AddRepairEstimate(
        amount=4200, currency="EUR", estimate_date="2026-11-21", parts=("front_bumper",)
    )
    comparison = what_if(original, (estimate,))
    assert comparison.config_changed is False
    image_ids = {
        e.evidence_id for e in original.snapshot.store.evidences if "image" in e.evidence_id
    }
    assert image_ids <= {e.evidence_id for e in comparison.result.snapshot.store.evidences}
    assert comparison.result.analysis.crosscheck.get("VIS-002").outcome.value == "contradictory"
    assert comparison.hypothetical["route"] != "automatic"
    assert comparison.hypothetical["coverage_decision"] == "undetermined"
    assert "VIS-002" not in comparison.removed_material_findings
    # Dropping the simulated evidence is only possible explicitly, and it is reported.
    other = what_if(original, (estimate,), config=DEFAULT_CONFIG)
    assert other.config_changed is True
    assert "VIS-002" in other.removed_material_findings


def test_syn003_counterfactual_lists_the_resolved_finding() -> None:
    original = reason(official("CLM-SYN-003"))
    comparison = what_if(
        original, (ReplaceValue(evidence_id="ev-form-declared-amount", value=1850),)
    )
    result = comparison.result
    assert result.l3_validated
    assert comparison.hypothetical["fraud_score"] == 0.3
    assert comparison.hypothetical["route"] == "human_review"
    assert result.fraud_concern == "intermediate"
    assert comparison.removed_material_findings == ("FIN-001",)
    assert result.analysis.crosscheck.get("TMP-001").outcome.value == "contradictory"
    assert "ev-form-declared-amount" not in {e.evidence_id for e in result.snapshot.store.evidences}


def test_what_if_keeps_external_reuse_context() -> None:
    s = _scenario("RB-22")
    original = reason(s.build(), reference_index=s.reference_index)
    comparison = what_if(
        original, (ReplaceValue(evidence_id="ev-form-declared-amount", value=1200),)
    )
    assert "DOC-002" not in comparison.removed_material_findings
    assert any(sig.rule_id == "DOC-002" for sig in comparison.result.snapshot.store.fraud.signals)


# --- 3. TrustGate L3 enforcement ----------------------------------------------------------


def test_decided_results_are_l3_validated() -> None:
    for cid in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
        result = reason(official(cid))
        assert result.status == "decided"
        assert result.l3_validated
        assert result.validation_status == "l3_validated"
        assert ValidationLevel.L3_SEMANTIC in result.validation.levels_checked


def test_l3_failure_is_never_published(monkeypatch: pytest.MonkeyPatch) -> None:
    real = RuleBasedBlindJudge.decide

    def corrupt(self, snapshot):
        d = real(self, snapshot)
        return ClaimDecision.model_validate(
            {**d.model_dump(mode="json"), "eligible_amount_eur": 9999.0}
        )

    monkeypatch.setattr(RuleBasedBlindJudge, "decide", corrupt)
    result = reason(official("CLM-SYN-001"))
    assert result.status == "rejected"
    assert result.decision is None
    assert result.rejected_decision.eligible_amount_eur == 9999.0
    assert not result.l3_validated
    assert result.validation_status == "rejected"
    assert official_decision(result) is None
    assert any("recomputed" in e.message for e in result.errors)


def test_result_without_l3_is_never_published(monkeypatch: pytest.MonkeyPatch) -> None:
    class L2OnlyGate(TrustGate):
        def validate_decision(self, decision, snapshot, semantic_validator=None):
            return super().validate_decision(decision, snapshot)

    monkeypatch.setattr(service, "TrustGate", L2OnlyGate)
    result = reason(official("CLM-SYN-001"))
    assert result.status == "rejected"
    assert result.decision is None
    assert not result.l3_validated
    assert any("L3 semantic validation did not run" in e.message for e in result.errors)


# --- 4. DOC-002 and replay integrity ------------------------------------------------------


def test_reuse_issue_records_auditable_context_and_replays() -> None:
    s = _scenario("RB-22")
    result = reason(s.build(), reference_index=s.reference_index)
    store = result.snapshot.store
    issue = next(i for i in store.consistency_issues if i.rule_id == "DOC-002")
    assert '"key":"estimate_reference:R-REUSED"' in issue.description
    assert '"kind":"reference_history"' in issue.description
    cited = {e.evidence_id: e for e in store.evidences if e.evidence_id in issue.evidence_ids}
    assert [e.attributes["field"] for e in cited.values()] == ["estimate_reference"]
    signal = next(sig for sig in store.fraud.signals if sig.rule_id == "DOC-002")
    assert set(signal.evidence_ids) == set(issue.evidence_ids)
    report = replay(
        result.snapshot, result.replay, DEFAULT_CONFIG, reference_index=s.reference_index
    )
    assert (report.kind, report.identical) == ("identical_replay", True)
    other = ReferenceIndex(
        entries=(
            ReferenceEntry(
                key="estimate_reference:R-REUSED", claim_ids=("X",), kind="reference_history"
            ),
        )
    )
    changed = replay(result.snapshot, result.replay, DEFAULT_CONFIG, reference_index=other)
    assert "reference index differs" in changed.differences
    assert changed.kind == "new_scenario"
    missing = replay(result.snapshot, result.replay, DEFAULT_CONFIG, check_reference_index=True)
    assert "reference index differs" in missing.differences


def _with(store, **update):
    return TrustGate().create_snapshot(store.model_copy(update=update))


def test_fabricated_reuse_issue_is_not_scored_and_fails_safe() -> None:
    result = reason(base_collision("CL-FAB").store())
    store = result.snapshot.store
    assert result.decision.route is Route.AUTOMATIC
    ref = next(
        e for e in store.evidences if e.attributes and e.attributes["field"] == "estimate_reference"
    )
    for description in (
        "[contradictory] Reused in another claim.",  # no context at all
        '[contradictory] x. Reference-history context: [{"claims":["OTHER"],'
        f'"evidence_id":"{ref.evidence_id}","key":"estimate_reference:NOT-THIS",'
        '"kind":"reference_history"}]',  # key does not match the evidence value
    ):
        fake = ConsistencyIssue(
            issue_id="iss-doc-002",
            description=description,
            evidence_ids=(ref.evidence_id,),
            rule_id="DOC-002",
            severity=Severity.HIGH,
        )
        snapshot = _with(store, consistency_issues=(*store.consistency_issues, fake))
        decision = RuleBasedBlindJudge().decide(snapshot)
        assert decision.route is not Route.AUTOMATIC
        assert decision.coverage_decision.value == "undetermined"
        assert decision.fraud_score == 0.0
        assert decision.fraud_risk is FraudRisk.LOW
        report = replay(snapshot, result.replay, DEFAULT_CONFIG)
        assert "snapshot digest differs" in report.differences


def test_fabricated_reuse_signal_is_rejected_by_l3() -> None:
    result = reason(base_collision("CL-FAB2").store())
    store = result.snapshot.store
    ref = next(
        e for e in store.evidences if e.attributes and e.attributes["field"] == "estimate_reference"
    )
    signal = FraudSignal(
        signal_id="sig-doc-002",
        rule_id="DOC-002",
        category=FraudCategory.DUPLICATION,
        severity=Severity.MEDIUM,
        contribution=0.1,
        evidence_ids=(ref.evidence_id,),
        explanation="fabricated reuse",
    )
    fraud = FraudAssessment(
        status=AssessmentStatus.EVALUATED,
        score=0.1,
        risk=FraudRisk.LOW,
        signals=(signal,),
        scoring_version="frauddna-v1",
    )
    unbacked = _with(store, fraud=fraud)
    decision = RuleBasedBlindJudge().decide(unbacked)
    issues = RuleSemanticValidator().validate(decision, unbacked)
    assert any("not backed by a material DOC-002" in i.message for i in issues)

    fake = ConsistencyIssue(
        issue_id="iss-doc-002",
        description="[contradictory] Reused in another claim.",
        evidence_ids=(ref.evidence_id,),
        rule_id="DOC-002",
        severity=Severity.HIGH,
    )
    unsupported = _with(store, fraud=fraud, consistency_issues=(*store.consistency_issues, fake))
    decision = RuleBasedBlindJudge().decide(unsupported)
    issues = RuleSemanticValidator().validate(decision, unsupported)
    assert any("reuse signal is unsupported" in i.message for i in issues)


def test_replay_detects_changed_evidence_contract_and_config() -> None:
    result = reason(official("CLM-SYN-001"))
    same = replay(result.snapshot, result.replay, DEFAULT_CONFIG, contract=contract())
    assert (same.kind, same.identical, same.differences) == ("identical_replay", True, ())

    store = result.snapshot.store
    edited = tuple(
        e.model_copy(update={"confidence": 0.5})
        if e.evidence_id == "ev-form-declared-amount"
        else e
        for e in store.evidences
    )
    changed = replay(_with(store, evidences=edited), result.replay, DEFAULT_CONFIG)
    assert changed.kind == "new_scenario"
    assert "snapshot digest differs" in changed.differences

    other_contract = parse_contract(
        "## Clause C-01 - Collision coverage\n\nAltered text.\n", source_ref=contract().source_ref
    )
    assert other_contract.sha256 != contract().sha256
    c = replay(result.snapshot, result.replay, DEFAULT_CONFIG, contract=other_contract)
    assert "contract file differs" in c.differences

    cfg = replay(result.snapshot, result.replay, ReasoningConfig(include_simulated_evidence=True))
    assert "rule configuration differs" in cfg.differences
