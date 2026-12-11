"""Regression tests for defects found by the M5 generalization benchmark (first run).

Each test reproduces the defect with evidence-level scenarios (no dataset ID is used by
production code). See docs/M5_EVALUATION.md, section "Targeted corrections".
"""

from __future__ import annotations

from tests.m3.helpers import base_collision, reason
from vericlaim.core.enums import AssessmentStatus, CoverageDecision, Route
from vericlaim.evidence.clauses import cited_clause_ids


def _clauses(result) -> set[str]:  # type: ignore[no-untyped-def]
    d = result.decision or result.rejected_decision
    return set(cited_clause_ids(d.citations, result.snapshot.store.evidences))


def test_undetermined_for_covered_type_without_clause_is_published() -> None:
    """GS-30: glass with glass cover has no defining clause; L3 rejected the decision."""
    result = reason(
        base_collision(
            "RG-GLASS", incident_type="glass", coverages=["glass"], doc_parts=["windshield"]
        ).store()
    )
    assert result.status == "decided", result.validation.issues if result.validation else None
    assert result.l3_validated
    assert result.decision.coverage_decision is CoverageDecision.UNDETERMINED
    assert result.decision.route is Route.HUMAN_REVIEW


def test_fraud_review_always_cites_c04() -> None:
    """GS-44: outside the policy period with high fraud concern did not cite C-04."""
    b = base_collision("RG-C04", incident_date="2027-02-10", declared=8000, doc_amount=2000)
    b.items = [
        e for e in b.items if not (e.attributes and e.attributes.get("field") == "estimate_date")
    ]
    from evaluation.m3.scenarios import VT, F

    b.doc("att-1", F.ESTIMATE_DATE, "2027-02-01", VT.DATE)
    result = reason(b.store())
    assert result.l3_validated
    assert result.decision.coverage_decision is CoverageDecision.NOT_COVERED
    assert result.decision.route is Route.FRAUD_REVIEW
    assert "C-04" in _clauses(result)


def test_covered_requires_a_complete_fraud_assessment() -> None:
    """GS-26: an estimate without a date was published as covered (risk unknown)."""
    b = base_collision("RG-NODATE")
    b.items = [
        e for e in b.items if not (e.attributes and e.attributes.get("field") == "estimate_date")
    ]
    result = reason(b.store())
    assert result.l3_validated
    d = result.decision
    assert d.fraud_assessment_status is AssessmentStatus.INCOMPLETE
    assert d.coverage_decision is CoverageDecision.UNDETERMINED
    assert d.eligible_amount_eur is None
    assert d.route is Route.HUMAN_REVIEW


def test_unpayable_incident_type_needs_no_fraud_documents() -> None:
    """GS-20: theft without theft cover waited for repair evidence that can change nothing."""
    b = base_collision("RG-THEFT", incident_type="theft", coverages=["collision_damage"], doc=False)
    result = reason(b.store())
    assert result.l3_validated
    d = result.decision
    assert d.coverage_decision is CoverageDecision.NOT_COVERED
    assert d.fraud_assessment_status is AssessmentStatus.EVALUATED
    assert d.route is Route.AUTOMATIC


def test_payable_type_with_cover_still_needs_documents() -> None:
    """The prerequisite stays in force when a payment could be due."""
    b = base_collision("RG-THEFT2", incident_type="theft", coverages=["theft"], doc=False)
    result = reason(b.store())
    assert result.decision.fraud_assessment_status is AssessmentStatus.INCOMPLETE
    assert result.decision.route is not Route.AUTOMATIC


def test_l3_rejects_automatic_contested_exclusion() -> None:
    """L3 ablation (M5): a contested C-02 exclusion forced to automatic passed L3."""
    from vericlaim.core.decision import ClaimDecision
    from vericlaim.trust.semantic import RuleSemanticValidator

    result = reason(base_collision("RG-C02", incident_type="mechanical_failure").store())
    d = result.decision
    assert (d.coverage_decision, d.route) == (CoverageDecision.NOT_COVERED, Route.HUMAN_REVIEW)
    forced = ClaimDecision.model_validate(
        {**d.model_dump(mode="json"), "route": "automatic", "needs_human_review": False}
    )
    issues = RuleSemanticValidator().validate(forced, result.snapshot)
    assert any("contests the declared event" in i.message for i in issues)
    # The uncontested exclusion (no collision cover) stays valid as automatic.
    ok = reason(
        base_collision(
            "RG-C02B", incident_type="mechanical_failure", coverages=["third_party_liability"]
        ).store()
    )
    assert ok.decision.route is Route.AUTOMATIC
    assert ok.l3_validated
