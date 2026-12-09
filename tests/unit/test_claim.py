from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import REPO_ROOT, canonical_claim, load_json
from vericlaim.core.claim import Attachment, InputFormat, NormalizedClaim
from vericlaim.core.enums import AttachmentType


def test_canonical_synthetic_claim_accepted() -> None:
    claim = canonical_claim()
    assert claim.input_format is InputFormat.SYNTHETIC_DATASET
    assert claim.financials.declared_amount == 1850
    assert claim.information_gaps() == ()
    assert [a.attachment_id for a in claim.attachments_of(AttachmentType.PDF)] == ["att-2"]


def test_canonical_sample_claim_preserves_all_official_information() -> None:
    """Hand-mapped CLM-DEMO-001 per docs/SHARED_CONTRACTS.md (the normalizer is M2)."""
    raw = load_json(REPO_ROOT / "data" / "sample-claim" / "claim.json")
    claim = NormalizedClaim.model_validate(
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
                {
                    "attachment_id": f"att-{i}",
                    "attachment_type": a["type"],
                    "type_origin": "declared",
                    "source_ref": a["path"],
                }
                for i, a in enumerate(raw["attachments"], start=1)
            ],
        }
    )
    assert claim.declared_at == datetime(2026, 11, 18, 9, 30, tzinfo=UTC)
    assert claim.policy.deductible_eur == 300
    assert len(claim.attachments_of(AttachmentType.IMAGE)) == 3
    # The sample format has no incident type: it stays unknown, it is not invented.
    assert claim.incident.incident_type is None
    assert [g.field for g in claim.information_gaps()] == ["incident.incident_type"]


@pytest.mark.parametrize("amount", [-1, -0.01])
def test_negative_amount_rejected(amount: float) -> None:
    with pytest.raises(ValidationError):
        canonical_claim(financials={"declared_amount": amount, "currency": "EUR"})


@pytest.mark.parametrize("amount", [math.nan, math.inf, "Infinity", True])
def test_non_finite_or_non_numeric_amount_rejected(amount: Any) -> None:
    with pytest.raises(ValidationError):
        canonical_claim(financials={"declared_amount": amount, "currency": "EUR"})


def test_negative_deductible_rejected() -> None:
    with pytest.raises(ValidationError):
        canonical_claim(policy={"policy_id": "POL-1", "deductible_eur": -300})


@pytest.mark.parametrize(
    "bad_date", ["2026-02-30", "2026-13-01", "17/11/2026", "2026-11-17T10:00:00Z", "", 20261117]
)
def test_invalid_date_rejected(bad_date: Any) -> None:
    with pytest.raises(ValidationError):
        canonical_claim(incident={"date": bad_date})


def test_naive_declaration_timestamp_rejected() -> None:
    with pytest.raises(ValidationError):
        canonical_claim(declared_at="2026-11-18T09:30:00")


@pytest.mark.parametrize("domain", ["home", "health", "AUTO", ""])
def test_invalid_domain_rejected(domain: str) -> None:
    with pytest.raises(ValidationError):
        canonical_claim(domain=domain)


@pytest.mark.parametrize("claim_id", ["", "   ", "CLM 001", "../etc"])
def test_invalid_claim_id_rejected(claim_id: str) -> None:
    with pytest.raises(ValidationError):
        canonical_claim(claim_id=claim_id)


def test_unsupported_attachment_category_rejected() -> None:
    with pytest.raises(ValidationError):
        Attachment(
            attachment_id="att-1",
            attachment_type="video",
            type_origin="declared",
            source_ref="clip.mp4",
        )


def test_attachment_source_ref_rejects_control_characters() -> None:
    with pytest.raises(ValidationError):
        Attachment(
            attachment_id="att-1",
            attachment_type="image",
            type_origin="declared",
            source_ref="a\x00.svg",
        )


def test_duplicate_attachment_ids_rejected() -> None:
    attachment = canonical_claim().attachments[0].model_dump()
    with pytest.raises(ValidationError, match="duplicate attachment_id"):
        canonical_claim(attachments=[attachment, attachment])


def test_missing_evidence_is_valid_input_not_an_error() -> None:
    """CLM-SYN-004 style: no image; CLM-SYN-002 style: no estimate. Both are valid input."""
    no_attachments = canonical_claim(attachments=())
    no_amount = canonical_claim(
        financials={"declared_amount": None, "currency": "EUR"},
        incident={"date": "2026-11-17"},
    )
    assert [g.field for g in no_attachments.information_gaps()] == ["attachments"]
    assert [g.field for g in no_amount.information_gaps()] == [
        "incident.description",
        "incident.incident_type",
        "financials.declared_amount",
    ]


def test_temporal_contradiction_is_not_rejected_as_invalid_input() -> None:
    claim = canonical_claim(declared_at="2026-11-10T08:00:00+01:00")
    assert claim.declared_at == datetime(2026, 11, 10, 7, 0, tzinfo=UTC)


def test_claim_is_immutable() -> None:
    claim = canonical_claim()
    with pytest.raises(ValidationError):
        claim.claim_id = "CLM-OTHER"  # type: ignore[misc]
