"""Regression tests for the M1 supervisor review (unknown risk, citations, snapshot, mapping)."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import (
    REPO_ROOT,
    build_decision,
    covered_decision,
    load_json,
    make_store,
    sample_signal,
)
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import AnalysisStatus, ErrorCode, ValidationLevel
from vericlaim.core.errors import StructuredError
from vericlaim.core.evidence import Evidence, MissingEvidence
from vericlaim.core.fraud import FraudAssessment
from vericlaim.evidence.internal import (
    ConsistencyIssue,
    InternalEvidenceStore,
    official_fraud_score_is_measured,
)
from vericlaim.evidence.official import official_schema_issues
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.trust.gate import TrustGate

L3 = ValidationLevel.L3_SEMANTIC

# --- 1. Unknown fraud risk ------------------------------------------------------------------

UNEVALUATED = [
    {"fraud_risk": "unknown", "fraud_assessment_status": "not_assessed", "fraud_score": None},
    {"fraud_risk": "unknown", "fraud_assessment_status": "incomplete", "fraud_score": None},
]


@pytest.mark.parametrize("fraud", UNEVALUATED)
@pytest.mark.parametrize("coverage", ["covered", "not_covered"])
def test_unevaluated_risk_never_gets_an_automatic_decision(
    fraud: dict[str, Any], coverage: str
) -> None:
    with pytest.raises(ValidationError, match="requires an evaluated fraud assessment"):
        build_decision(coverage_decision=coverage, eligible_amount_eur=None, **fraud)


@pytest.mark.parametrize("fraud", UNEVALUATED)
@pytest.mark.parametrize("coverage", ["covered", "not_covered", "undetermined"])
def test_unevaluated_risk_is_accepted_with_human_review(
    fraud: dict[str, Any], coverage: str
) -> None:
    decision = build_decision(
        coverage_decision=coverage,
        eligible_amount_eur=None,
        route="human_review",
        needs_human_review=True,
        **fraud,
    )
    assert decision.needs_human_review
    assert decision.fraud_score is None


def test_evaluated_not_covered_can_still_be_automatic() -> None:
    decision = build_decision(coverage_decision="not_covered", eligible_amount_eur=None)
    assert decision.route == "automatic"


def test_placeholder_score_is_distinguishable_from_a_measured_score() -> None:
    placeholder = InternalEvidenceStore(claim_id="CLM-X").to_official()
    assert placeholder.fraud.score == 0.0
    assert not official_fraud_score_is_measured(placeholder)
    assert not official_fraud_score_is_measured(placeholder.to_official_dict())

    incomplete = InternalEvidenceStore(
        claim_id="CLM-X",
        fraud=FraudAssessment(status="incomplete", missing_inputs=("estimate",)),
    ).to_official()
    assert not official_fraud_score_is_measured(incomplete)

    measured_zero = make_store(
        fraud=FraudAssessment(status="evaluated", score=0.0, risk="low")
    ).to_official()
    assert measured_zero.fraud.score == 0.0
    assert official_fraud_score_is_measured(measured_zero)

    measured_high = make_store(
        fraud=FraudAssessment(
            status="evaluated", score=0.7, risk="high", signals=(sample_signal(),)
        )
    ).to_official()
    assert official_fraud_score_is_measured(measured_high)


def test_official_fixture_score_counts_as_measured(official_fixture: dict[str, Any]) -> None:
    assert official_fraud_score_is_measured(official_fixture)


def test_snapshot_keeps_score_none_for_unevaluated_risk(gate: TrustGate) -> None:
    store = make_store(fraud=FraudAssessment(status="incomplete", missing_inputs=("estimate",)))
    snapshot = gate.create_snapshot(store)
    reloaded = ValidatedEvidenceStore.from_json(snapshot.to_json())
    assert reloaded.store.fraud.score is None
    assert not reloaded.store.fraud.is_evaluated_low


# --- 2. Citation integrity ------------------------------------------------------------------


@pytest.mark.parametrize("coverage", ["covered", "not_covered"])
@pytest.mark.parametrize("field", ["citations", "reasoning"])
def test_automatic_decisions_need_citations_and_reasoning(coverage: str, field: str) -> None:
    amount = 1550 if coverage == "covered" else None
    with pytest.raises(ValidationError, match="at least 1"):
        build_decision(coverage_decision=coverage, eligible_amount_eur=amount, **{field: ()})


def test_reasoning_with_empty_evidence_rejected() -> None:
    with pytest.raises(ValidationError, match="at least 1"):
        build_decision(reasoning=({"rule_id": "C-05", "statement": "x", "evidence_ids": ()},))


def test_existing_ids_are_not_semantic_justification(
    gate: TrustGate, snapshot: ValidatedEvidenceStore
) -> None:
    """An unrelated but existing citation passes L1/L2; only L3 (M3) could catch it."""
    decision = build_decision(
        citations=("ev-form-incident-date",),
        reasoning=(
            {
                "rule_id": "C-05",
                "statement": "The deductible is subtracted from the repair amount.",
                "evidence_ids": ("ev-form-incident-date",),
            },
        ),
    )
    result = gate.validate_decision(decision, snapshot)
    assert result.valid
    assert L3 not in result.levels_checked  # not semantically validated, and not claimed


def test_operational_error_without_evidence_is_explicit(gate: TrustGate) -> None:
    """All agents failed: errors carry no evidence IDs and nothing is invented."""
    failure = StructuredError(
        code=ErrorCode.PROVIDER_UNAVAILABLE,
        message="vision provider unavailable",
        component="vision-agent",
        recoverable=True,
        attachment_id="att-1",
    )
    store = InternalEvidenceStore(
        claim_id="CLM-X",
        analysis_status=AnalysisStatus.FAILED,
        agent_failures=(failure,),
        missing_evidence=(
            MissingEvidence(
                requirement_id="req-damage-image",
                description="No usable image",
                expected_source_type="image",
            ),
        ),
        fraud=FraudAssessment(status="not_assessed"),
    )
    assert failure.evidence_ids == ()
    snapshot = gate.create_snapshot(store)
    assert snapshot.store.evidences == ()
    assert official_schema_issues(store.to_official().to_official_dict()) == []
    # No decision can be built without citing evidence; the outcome is an explicit error.
    with pytest.raises(ValidationError):
        ClaimDecision.model_validate(covered_decision(claim_id="CLM-X", citations=(), reasoning=()))
    review = StructuredError(
        code=ErrorCode.NEEDS_HUMAN_REVIEW,
        message="no evidence available",
        component="pipeline",
        recoverable=False,
    )
    assert review.evidence_ids == ()


def test_inventing_an_id_for_an_operational_error_is_rejected(gate: TrustGate) -> None:
    store = make_store(
        agent_failures=(
            StructuredError(
                code=ErrorCode.EXTRACTION_FAILED,
                message="m",
                component="doc",
                recoverable=True,
                evidence_ids=("ev-invented",),
            ),
        )
    )
    result = gate.validate_store(store)
    assert result.codes() == {ErrorCode.REFERENCE_INVALID}


# --- 3. Snapshot nested immutability --------------------------------------------------------


@pytest.fixture
def rich_snapshot(gate: TrustGate) -> ValidatedEvidenceStore:
    nested = Evidence.model_validate(
        {
            "evidence_id": "ev-image-zones",
            "source_type": "image",
            "claim": "Damage zones detected.",
            "confidence": 0.8,
            "attributes": {
                "zones": [{"name": "left door", "boxes": [[1, 2, 3, 4]]}],
                "provenance": {
                    "extraction_method": "ai_structured_extraction",
                    "source_format": "image/svg+xml",
                    "provider": "mock",
                    "model": "mock-deterministic",
                    "simulated": True,
                    "extracted_value": {"zones": ["left door"]},
                },
            },
        }
    )
    store = make_store(
        evidences=(*make_store().evidences, nested),
        fraud=FraudAssessment(
            status="evaluated", score=0.7, risk="high", signals=(sample_signal(),)
        ),
        consistency_status="inconsistent",
        consistency_issues=(
            ConsistencyIssue(
                issue_id="iss-1", description="d", evidence_ids=("ev-form-incident-date",)
            ),
        ),
    )
    return gate.create_snapshot(store)


def test_nested_decision_relevant_fields_are_immutable(
    rich_snapshot: ValidatedEvidenceStore,
) -> None:
    store = rich_snapshot.store
    image = store.get_evidence("ev-image-zones")
    assert image is not None
    assert image.attributes is not None
    zones = image.attributes["zones"]
    with pytest.raises(TypeError):
        zones[0]["name"] = "rear"
    with pytest.raises(AttributeError):
        zones.append({})
    with pytest.raises(TypeError):
        zones[0]["boxes"][0][0] = 99
    with pytest.raises(TypeError):
        image.attributes["provenance"]["extracted_value"]["zones"] = ()
    with pytest.raises(AttributeError):
        store.fraud.signals[0].evidence_ids.append("ev-x")  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        store.fraud.signals[0].contribution = 0.0  # type: ignore[misc]
    with pytest.raises(ValidationError):
        store.fraud.score = 0.0  # type: ignore[misc]
    with pytest.raises(AttributeError):
        store.graph.relations.append(None)  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        store.consistency_issues[0].evidence_ids.append("ev-x")  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        store.consistency_issues[0].description = "changed"  # type: ignore[misc]
    assert rich_snapshot.verify_digest()


def test_decision_nested_fields_are_immutable() -> None:
    decision = build_decision()
    with pytest.raises(AttributeError):
        decision.citations.append("ev-x")  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        decision.reasoning[0].evidence_ids.append("ev-x")  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        decision.reasoning[0].statement = "changed"  # type: ignore[misc]


def test_mutating_a_thawed_copy_does_not_affect_the_snapshot(
    rich_snapshot: ValidatedEvidenceStore,
) -> None:
    payload = rich_snapshot.to_jsonable()
    payload["store"]["fraud"]["score"] = 0.0
    assert rich_snapshot.store.fraud.score == 0.7
    assert rich_snapshot.verify_digest()


# --- 4. NormalizedClaim mapping is lossless for both official formats ------------------------
# Test-local mapping that follows docs/SHARED_CONTRACTS.md section 2. It is not the M2 normalizer.

_EXT_TYPE = {
    ".svg": "image",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".txt": "pdf",
    ".pdf": "pdf",
}
_EXT_MEDIA = {".svg": "image/svg+xml", ".txt": "text/plain", ".pdf": "application/pdf"}


def _attachment(index: int, ref: str, declared_type: str | None) -> dict[str, Any]:
    suffix = PurePosixPath(ref).suffix.lower()
    return {
        "attachment_id": f"att-{index}",
        "attachment_type": declared_type or _EXT_TYPE[suffix],
        "type_origin": "declared" if declared_type else "inferred_from_extension",
        "source_ref": ref,
        "media_type": _EXT_MEDIA.get(suffix),
    }


def _map_sample(raw: dict[str, Any]) -> NormalizedClaim:
    return NormalizedClaim.model_validate(
        {
            "claim_id": raw["claim_id"],
            "domain": raw["domain"],
            "input_format": "sample_claim",
            "declared_at": raw["declared_at"],
            "policy": {
                "policy_id": raw["policy"]["policy_id"],
                "coverage_label": raw["policy"]["coverage"],
                "deductible_eur": raw["policy"]["deductible_eur"],
            },
            "incident": {
                "date": raw["incident"]["date"],
                "description": raw["incident"]["description"],
                "location": raw["incident"]["location"],
            },
            "financials": {
                "declared_amount": raw["incident"]["estimated_amount_eur"],
                "currency": "EUR",
            },
            "attachments": [
                _attachment(i, a["path"], a["type"])
                for i, a in enumerate(raw["attachments"], start=1)
            ],
        }
    )


def _map_synthetic(raw: dict[str, Any]) -> NormalizedClaim:
    return NormalizedClaim.model_validate(
        {
            "claim_id": raw["claim_id"],
            "domain": "auto",
            "input_format": "synthetic_dataset",
            "policy": {"policy_id": raw["policy_id"]},
            "incident": {
                "date": raw["incident"]["date"],
                "incident_type": raw["incident"]["type"],
                "description": raw["incident"]["description"],
            },
            "financials": {"declared_amount": raw["estimated_amount_eur"], "currency": "EUR"},
            "attachments": [
                _attachment(i, path, None) for i, path in enumerate(raw["attachments"], start=1)
            ],
            "reported_by": raw["reported_by"],
        }
    )


def _leaves(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set().union(*(_leaves(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_leaves(v) for v in value)) if value else set()
    if isinstance(value, bool) or value is None:
        return {repr(value)}
    if isinstance(value, int | float):
        return {repr(float(value))}
    return {str(value)}


def _assert_lossless(raw: dict[str, Any], claim: NormalizedClaim) -> None:
    missing = _leaves(raw) - _leaves(json.loads(claim.model_dump_json()))
    assert missing == set(), f"source values lost in mapping: {sorted(missing)}"


def test_sample_claim_mapping_keeps_every_source_value() -> None:
    raw = load_json(REPO_ROOT / "data" / "sample-claim" / "claim.json")
    claim = _map_sample(raw)
    _assert_lossless(raw, claim)
    assert claim.incident.location == "Parking public - zone A"
    assert claim.policy.coverage_label == "dommages collision"
    assert claim.policy.deductible_eur == 300
    assert claim.declared_at is not None
    assert [a.source_ref for a in claim.attachments] == [a["path"] for a in raw["attachments"]]
    assert claim.attachments[3].attachment_type == "pdf"
    assert claim.attachments[3].media_type == "text/plain"


@pytest.mark.parametrize("index", range(4))
def test_synthetic_claim_mapping_keeps_every_source_value(index: int) -> None:
    raw = load_json(REPO_ROOT / "data" / "synthetic-dataset" / "claims.json")[index]
    claim = _map_synthetic(raw)
    _assert_lossless(raw, claim)
    assert [a.source_ref for a in claim.attachments] == raw["attachments"]
    assert all(a.type_origin == "inferred_from_extension" for a in claim.attachments)
