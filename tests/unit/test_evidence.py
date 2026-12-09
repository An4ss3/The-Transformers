from __future__ import annotations

import math
from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import clause, form_evidence, pdf_evidence
from vericlaim.core.evidence import (
    Evidence,
    Provenance,
    application_evidence_issues,
)
from vericlaim.evidence.official import OfficialEvidenceStore


def _evidence(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "evidence_id": "ev-image-left-side",
        "source_type": "image",
        "claim": "Moderate damage on the front left door.",
        "confidence": 0.9,
    }
    data.update(overrides)
    return data


def test_valid_evidence_accepted() -> None:
    evidence = Evidence.model_validate(_evidence(attributes={"zone": "left door"}))
    assert evidence.evidence_id == "ev-image-left-side"
    assert evidence.to_official_dict() == {**_evidence(), "attributes": {"zone": "left door"}}


@pytest.mark.parametrize(
    "bad_id", ["EV-upper", "ev_underscore", "ev-", "evidence-1", "ev-a b", " ev-a", "ev-é"]
)
def test_invalid_evidence_id_rejected(bad_id: str) -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(evidence_id=bad_id))


@pytest.mark.parametrize("confidence", [-0.01, 1.01, 2, True])
def test_confidence_outside_range_rejected(confidence: Any) -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(confidence=confidence))


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
def test_non_finite_confidence_rejected(value: float) -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(confidence=value))


@pytest.mark.parametrize(
    "attributes",
    [{"x": math.nan}, {"x": [1, math.inf]}, {"x": {"y": b"raw"}}, {"x": {1, 2}}, {1: "a"}],
)
def test_non_json_attributes_rejected(attributes: dict[Any, Any]) -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(attributes=attributes))


def test_nan_rejected_when_parsing_json_text() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate_json(
            '{"evidence_id":"ev-a","source_type":"form","claim":"x","confidence":NaN}'
        )


@pytest.mark.parametrize("source_type", ["video", "PDF", "document", ""])
def test_invalid_source_type_rejected(source_type: str) -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(source_type=source_type))


def test_blank_claim_and_unknown_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(claim="   "))
    with pytest.raises(ValidationError):
        Evidence.model_validate(_evidence(unexpected="field"))


def test_duplicate_evidence_ids_rejected_in_official_store() -> None:
    evidence = form_evidence()
    with pytest.raises(ValidationError, match="duplicate evidence_id"):
        OfficialEvidenceStore(
            claim_id="CLM-1",
            domain="auto",
            evidences=(evidence, evidence),
            fraud={"score": 0.1, "signals": []},
            consistency={"status": "consistent", "issues": []},
        )


def test_provenance_round_trip_and_application_rules() -> None:
    evidence = pdf_evidence()
    provenance = evidence.provenance()
    assert isinstance(provenance, Provenance)
    assert provenance.extraction_method == "deterministic_parser"
    assert application_evidence_issues(evidence) == []
    assert application_evidence_issues(clause("C-03")) == []


def test_application_rules_require_provenance_and_provider() -> None:
    bare = Evidence.model_validate(_evidence())
    assert application_evidence_issues(bare) == [
        "ev-image-left-side: missing attributes.provenance"
    ]

    ai = Evidence.model_validate(
        _evidence(
            attributes={
                "provenance": {
                    "extraction_method": "ai_structured_extraction",
                    "source_format": "image/svg+xml",
                }
            }
        )
    )
    assert "must name its provider" in application_evidence_issues(ai)[0]

    derived = Evidence.model_validate(
        _evidence(
            attributes={
                "provenance": {
                    "extraction_method": "derived_rule",
                    "source_format": "evidence_store",
                }
            }
        )
    )
    assert "rule_id and derived_from" in application_evidence_issues(derived)[0]

    malformed = Evidence.model_validate(_evidence(attributes={"provenance": {"bad": 1}}))
    assert "malformed provenance" in application_evidence_issues(malformed)[0]

    contract_without_clause = Evidence.model_validate(
        _evidence(
            evidence_id="ev-contract-x",
            source_type="contract",
            attributes={
                "provenance": {
                    "extraction_method": "contract_parser",
                    "source_format": "contract_markdown",
                }
            },
        )
    )
    assert "clause_id" in application_evidence_issues(contract_without_clause)[0]


def test_clause_id_only_for_contract_evidence() -> None:
    assert clause("C-02").clause_id == "C-02"
    not_contract = Evidence.model_validate(_evidence(attributes={"clause_id": "C-01"}))
    assert not_contract.clause_id is None
