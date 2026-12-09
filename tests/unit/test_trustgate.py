from __future__ import annotations

import json
from typing import Any

import pytest

from tests.builders import (
    CLAIM_ID,
    build_decision,
    covered_decision,
    form_evidence,
    make_store,
    pdf_evidence,
)
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode, ValidationLevel
from vericlaim.core.errors import ContractViolationError, ValidationIssue
from vericlaim.evidence.internal import ConsistencyIssue
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.trust.gate import L3_IMPLEMENTED, SemanticValidator, TrustGate

L1 = ValidationLevel.L1_STRUCTURAL
L2 = ValidationLevel.L2_REFERENTIAL
L3 = ValidationLevel.L3_SEMANTIC


def test_valid_decision_and_citations_accepted(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    result = gate.validate_decision(build_decision(), snapshot)
    assert result.valid
    assert result.levels_checked == (L1, L2)


def test_invented_citation_rejected(gate: TrustGate, snapshot: ValidatedEvidenceStore) -> None:
    decision = build_decision(
        citations=("ev-pdf-estimate-amount", "ev-contract-c-05", "ev-contract-c-99")
    )
    result = gate.validate_decision(decision, snapshot)
    assert not result.valid
    assert [(i.code, i.path, i.refs) for i in result.issues] == [
        (ErrorCode.CITATION_INVALID, "citations[2]", ("ev-contract-c-99",))
    ]


def test_dangling_reasoning_reference_rejected(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    decision = build_decision(
        citations=("ev-pdf-estimate-amount", "ev-image-ghost"),
        reasoning=(
            {"rule_id": "R-1", "statement": "Damage visible.", "evidence_ids": ("ev-image-ghost",)},
        ),
    )
    result = gate.validate_decision(decision, snapshot)
    paths = [(i.code, i.path) for i in result.issues]
    assert (ErrorCode.CITATION_INVALID, "reasoning[0]") in paths
    assert (ErrorCode.CITATION_INVALID, "citations[1]") in paths


def test_mismatched_claim_id_rejected(gate: TrustGate, snapshot: ValidatedEvidenceStore) -> None:
    result = gate.validate_decision(build_decision(claim_id="CLM-OTHER-999"), snapshot)
    assert result.codes() == {ErrorCode.CLAIM_ID_MISMATCH}
    assert result.issues[0].refs == ("CLM-OTHER-999", CLAIM_ID)


def test_decision_fraud_fields_must_match_store(gate: TrustGate) -> None:
    from vericlaim.core.fraud import FraudAssessment

    snap = gate.create_snapshot(
        make_store(fraud=FraudAssessment(status="evaluated", score=0.3, risk="low"))
    )
    result = gate.validate_decision(build_decision(), snap)  # decision says score 0.1
    assert result.codes() == {ErrorCode.REFERENCE_INVALID}


def test_structurally_invalid_decision_payload_rejected_at_l1(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    payload = covered_decision(route="manual", confidence=1.7)
    result = gate.validate_decision(payload, snapshot)
    assert result.levels_checked == (L1,)
    assert result.codes() == {ErrorCode.SCHEMA_INVALID}
    assert {i.path for i in result.issues} == {"$.route", "$.confidence"}


def test_structured_errors_preserved(gate: TrustGate, snapshot: ValidatedEvidenceStore) -> None:
    decision = build_decision(
        claim_id="CLM-OTHER",
        citations=("ev-pdf-estimate-amount", "ev-contract-c-05", "ev-invented"),
    )
    result = gate.validate_decision(decision, snapshot)
    errors = result.to_structured_errors()
    assert [e.code for e in errors] == [ErrorCode.CLAIM_ID_MISMATCH, ErrorCode.CITATION_INVALID]
    assert errors[1].evidence_ids == ("ev-invented",)
    assert all(not e.recoverable and e.component == "trustgate" for e in errors)
    with pytest.raises(ContractViolationError) as excinfo:
        result.raise_if_invalid()
    assert excinfo.value.issues == result.issues
    # Machine-readable and JSON-serializable.
    assert json.loads(result.model_dump_json())["issues"][1]["code"] == "citation_invalid"


def test_invalid_decision_is_not_repaired(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    decision = build_decision(citations=("ev-pdf-estimate-amount", "ev-contract-c-05", "ev-x"))
    gate.validate_decision(decision, snapshot)
    assert decision.citations == ("ev-pdf-estimate-amount", "ev-contract-c-05", "ev-x")


def test_store_duplicates_and_dangling_refs_reported(gate: TrustGate) -> None:
    store = make_store(
        evidences=(form_evidence(), form_evidence(), pdf_evidence()),
        consistency_issues=(
            ConsistencyIssue(issue_id="iss-1", description="x", evidence_ids=("ev-ghost",)),
        ),
    )
    result = gate.validate_store(store)
    codes = [i.code for i in result.issues]
    assert ErrorCode.DUPLICATE_IDENTIFIER in codes
    assert codes.count(ErrorCode.REFERENCE_INVALID) >= 2  # graph target + consistency issue
    with pytest.raises(ContractViolationError):
        gate.create_snapshot(store)


def test_store_payload_l1_failure(gate: TrustGate) -> None:
    payload: dict[str, Any] = {
        "claim_id": CLAIM_ID,
        "analysis_status": "done",
        "evidences": [{"evidence_id": "bad"}],
    }
    result = gate.validate_store(payload)
    assert result.levels_checked == (L1,)
    assert result.issues_at(L1)
    assert not result.issues_at(L2)


def test_store_payload_dict_accepted(gate: TrustGate) -> None:
    payload = json.loads(make_store().model_dump_json())
    assert gate.validate_store(payload).valid


def test_official_payload_duplicate_ids_reported_as_duplicate(
    gate: TrustGate, official_fixture: dict[str, Any]
) -> None:
    assert gate.validate_official(official_fixture).valid
    official_fixture["evidences"].append(official_fixture["evidences"][0])
    result = gate.validate_official(official_fixture)
    assert result.codes() == {ErrorCode.DUPLICATE_IDENTIFIER}


def test_l3_is_not_implemented_and_not_claimed(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    assert L3_IMPLEMENTED is False
    result = gate.validate_decision(build_decision(), snapshot)
    assert L3 not in result.levels_checked


def test_l3_interface_accepts_a_semantic_validator(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    class RejectAll:
        def validate(
            self, decision: ClaimDecision, snapshot: ValidatedEvidenceStore
        ) -> tuple[ValidationIssue, ...]:
            return (
                ValidationIssue(
                    level=L3,
                    code=ErrorCode.SEMANTIC_VALIDATION_FAILED,
                    path="reasoning[0]",
                    message="test stub",
                ),
            )

    validator = RejectAll()
    assert isinstance(validator, SemanticValidator)
    result = gate.validate_decision(build_decision(), snapshot, semantic_validator=validator)
    assert result.levels_checked == (L1, L2, L3)
    assert result.codes() == {ErrorCode.SEMANTIC_VALIDATION_FAILED}


def test_store_reports_dangling_derived_from_and_malformed_provenance() -> None:
    derived = form_evidence(
        "ev-derived-amount-gap",
        attributes={
            "provenance": {
                "extraction_method": "derived_rule",
                "source_format": "evidence_store",
                "rule_id": "XC-AMOUNT-01",
                "derived_from": ["ev-pdf-estimate-amount", "ev-ghost"],
            }
        },
    )
    malformed = form_evidence("ev-form-bad", attributes={"provenance": {"unknown": 1}})
    store = make_store(evidences=(*make_store().evidences, derived, malformed))
    issues = store.integrity_issues()
    assert [(i.code, i.refs) for i in issues] == [
        (ErrorCode.REFERENCE_INVALID, ("ev-ghost",)),
        (ErrorCode.SCHEMA_INVALID, ("ev-form-bad",)),
    ]
    assert store.get_evidence("ev-derived-amount-gap") is derived
    assert "ev-form-bad" in store.evidence_ids()


def test_consistency_issues_are_projected_with_their_evidence(gate: TrustGate) -> None:
    issue = ConsistencyIssue(
        issue_id="iss-date-order",
        description="Estimate dated before the incident.",
        evidence_ids=("ev-form-incident-date", "ev-pdf-estimate-amount"),
        rule_id="XC-TEMPORAL-01",
        severity="high",
    )
    store = make_store(consistency_status="inconsistent", consistency_issues=(issue,))
    assert gate.validate_store(store).valid
    official = store.to_official().to_official_dict()["consistency"]
    assert official["status"] == "inconsistent"
    assert official["issues"] == [
        "[iss-date-order] Estimate dated before the incident. "
        "[evidence: ev-form-incident-date, ev-pdf-estimate-amount]"
    ]
