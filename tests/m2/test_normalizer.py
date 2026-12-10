from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.m2.helpers import REPO, SAMPLE_CLAIM, official_contexts, policy_register, write_claim
from vericlaim.core.enums import AttachmentType, ErrorCode
from vericlaim.ingestion.models import GapKind, IngestionError
from vericlaim.ingestion.normalizer import (
    load_policy_register,
    normalize_claim_file,
    normalize_claim_record,
)


def _kinds(context: Any) -> dict[str, GapKind]:
    return {g.field: g.kind for g in context.gaps}


def test_sample_claim_normalizes_with_all_source_values() -> None:
    ctx = official_contexts()["CLM-DEMO-001"]
    claim = ctx.claim
    assert claim.input_format == "sample_claim"
    assert claim.declared_at == datetime(2026, 11, 18, 9, 30, tzinfo=UTC)
    assert claim.incident.location == "Parking public - zone A"
    assert claim.policy.coverage_label == "dommages collision"
    assert claim.policy.deductible_eur == 300
    assert claim.financials.declared_amount == 1850
    assert [a.attachment_type for a in claim.attachments] == ["image"] * 3 + ["pdf"]
    assert {a.type_origin for a in claim.attachments} == {"declared"}
    assert ctx.source_ref("financials.declared_amount") == (
        "data/sample-claim/claim.json#/incident/estimated_amount_eur"
    )
    # Incident type is absent in this format: kept unknown, never guessed.
    assert claim.incident.incident_type is None
    assert _kinds(ctx)["incident.incident_type"] is GapKind.NOT_PROVIDED
    # POL-SYN-001 is not in policies.json: explicit unresolved reference, no fabricated policy.
    assert ctx.policy_resolution == "unresolved"
    assert ctx.policy_record is None
    assert _kinds(ctx)["policy.record"] is GapKind.UNRESOLVED_REFERENCE
    assert ctx.unmapped_fields == ()


@pytest.mark.parametrize(
    ("claim_id", "index", "incident_type", "amount", "n_att", "no_attachment_of"),
    [
        ("CLM-SYN-001", 0, "collision", 1850, 2, None),
        ("CLM-SYN-002", 1, "collision", 4200, 1, "attachments.document"),
        ("CLM-SYN-003", 2, "collision", 9800, 2, None),
        ("CLM-SYN-004", 3, "mechanical_failure", 3100, 1, "attachments.image"),
    ],
)
def test_synthetic_claims_normalize(
    claim_id: str,
    index: int,
    incident_type: str,
    amount: float,
    n_att: int,
    no_attachment_of: str | None,
) -> None:
    ctx = official_contexts()[claim_id]
    claim = ctx.claim
    assert claim.input_format == "synthetic_dataset"
    assert claim.incident.incident_type == incident_type
    assert claim.financials.declared_amount == amount
    assert len(claim.attachments) == n_att
    assert all(a.type_origin == "inferred_from_extension" for a in claim.attachments)
    assert ctx.record_pointer == f"/{index}"
    assert ctx.source_of("incident.date").pointer == f"/{index}/incident/date"
    assert ctx.policy_resolution == "resolved"
    assert ctx.policy_record is not None
    assert ctx.policy_record.pointer == f"/{index}"
    assert [d.field for d in ctx.defaults_applied] == ["domain"]
    if no_attachment_of:
        assert _kinds(ctx)[no_attachment_of] is GapKind.NO_ATTACHMENT_OF_TYPE


def test_missing_optional_fields_are_gaps_not_errors(tmp_path: Path) -> None:
    ctx = write_claim(
        tmp_path,
        attachments=[],
        record={
            "incident": {"date": "2026-11-17"},
            "estimated_amount_eur": None,
        },
    )
    assert ctx.claim.financials.declared_amount is None
    kinds = _kinds(ctx)
    for field in (
        "incident.description",
        "incident.incident_type",
        "financials.declared_amount",
        "declared_at",
        "attachments.image",
        "attachments.document",
    ):
        assert field in kinds, field


@pytest.mark.parametrize(
    ("record", "message"),
    [
        ({"incident": {"date": "2026-02-30"}}, "impossible calendar date"),
        ({"incident": {"date": "17/11/2026"}}, "expected an ISO date"),
        ({"incident": {"type": "collision"}}, "incident date is required"),
        ({"estimated_amount_eur": -10}, "must not be negative"),
        ({"estimated_amount_eur": "1850"}, "finite JSON number"),
        ({"estimated_amount_eur": True}, "finite JSON number"),
        ({"domain": "home"}, "unsupported domain"),
        ({"claim_id": "CLM 001"}, "invalid claim_id"),
        ({"declared_at": "2026-11-18T09:30:00"}, "no timezone"),
        ({"incident": {"date": "2026-11-17", "description": 42}}, "expected a string"),
        ({"attachments": "a.svg"}, "must be a JSON array"),
    ],
)
def test_malformed_input_is_rejected(tmp_path: Path, record: dict[str, Any], message: str) -> None:
    base = {"claim_id": "CLM-X", "policy_id": "POL-1", "incident": {"date": "2026-11-17"}}
    base.update(record)
    with pytest.raises(IngestionError) as excinfo:
        normalize_claim_record(base, source_file="claims.json", record_pointer="/0")
    assert message in str(excinfo.value)
    assert all(
        e.code is ErrorCode.INVALID_INPUT and not e.recoverable for e in excinfo.value.errors
    )


def test_unknown_incident_type_is_kept_raw_not_defaulted(tmp_path: Path) -> None:
    ctx = write_claim(
        tmp_path, attachments=[], record={"incident": {"date": "2026-11-17", "type": "hail_storm"}}
    )
    assert ctx.claim.incident.incident_type is None
    gap = next(g for g in ctx.gaps if g.field == "incident.incident_type")
    assert gap.kind is GapKind.UNRECOGNIZED_VALUE
    assert gap.raw_value == "hail_storm"
    assert ctx.source_of("incident.incident_type").raw_value == "hail_storm"


def test_nested_and_top_level_amounts(tmp_path: Path) -> None:
    base = {"claim_id": "CLM-X", "policy_id": "POL-1"}
    nested = normalize_claim_record(
        {**base, "incident": {"date": "2026-11-17", "estimated_amount_eur": 99.5}},
        source_file="c.json",
    )
    assert nested.claim.financials.declared_amount == 99.5
    assert (
        nested.source_of("financials.declared_amount").pointer == "/incident/estimated_amount_eur"
    )
    with pytest.raises(IngestionError, match="conflicting declared amounts"):
        normalize_claim_record(
            {
                **base,
                "estimated_amount_eur": 10,
                "incident": {"date": "2026-11-17", "estimated_amount_eur": 20},
            },
            source_file="c.json",
        )


def test_typed_and_untyped_attachments_and_rejections(tmp_path: Path) -> None:
    ctx = write_claim(
        tmp_path,
        attachments=[
            "photo.JPG",
            {"type": "pdf", "path": "estimate.txt"},
            {"type": "image", "path": "estimate.txt"},
            {"type": "video", "path": "clip.mp4"},
            "https://example.invalid/photo.png",
            "notes.docx",
            {"path": "scan.pdf", "note": "kept as unmapped"},
        ],
    )
    atts = {a.attachment_id: a for a in ctx.claim.attachments}
    assert atts["att-1"].attachment_type is AttachmentType.IMAGE
    assert atts["att-1"].media_type == "image/jpeg"
    assert atts["att-2"].type_origin == "declared"
    assert atts["att-7"].media_type == "application/pdf"
    rejected = {e.attachment_id: e.message for e in ctx.rejected_attachments}
    assert set(rejected) == {"att-3", "att-4", "att-5", "att-6"}
    assert "does not match extension" in rejected["att-3"]
    assert "unsupported attachment type" in rejected["att-4"]
    assert "never fetched" in rejected["att-5"]
    assert "unsupported file extension" in rejected["att-6"]
    assert "/attachments/6/note" in ctx.unmapped_fields


def test_json_safety_rejects_duplicate_keys_and_nan(tmp_path: Path) -> None:
    path = tmp_path / "claim.json"
    path.write_text('{"claim_id": "A", "claim_id": "B"}', encoding="utf-8")
    with pytest.raises(IngestionError, match="duplicate JSON key"):
        normalize_claim_file(path)
    path.write_text(
        '{"claim_id": "A", "policy_id": "P", "estimated_amount_eur": NaN}', encoding="utf-8"
    )
    with pytest.raises(IngestionError, match="non-finite"):
        normalize_claim_file(path)


def test_one_malformed_record_does_not_block_the_others(tmp_path: Path) -> None:
    path = tmp_path / "claims.json"
    path.write_text(
        json.dumps(
            [
                {"claim_id": "CLM-OK", "policy_id": "P", "incident": {"date": "2026-11-17"}},
                {"claim_id": "CLM-BAD", "policy_id": "P", "incident": {"date": "nope"}},
            ]
        ),
        encoding="utf-8",
    )
    result = normalize_claim_file(path)
    assert [c.claim.claim_id for c in result.contexts] == ["CLM-OK"]
    assert [pointer for pointer, _ in result.failures] == ["/1"]


def test_policy_register_validation(tmp_path: Path) -> None:
    register = policy_register()
    assert set(register.records) == {f"POL-SYN-AUTO-00{i}" for i in range(1, 5)}
    assert register.records["POL-SYN-AUTO-004"].coverages == ("third_party_liability",)
    path = tmp_path / "policies.json"
    path.write_text(
        json.dumps(
            [{"policy_id": "P", "effective_from": "2026-12-31", "effective_to": "2026-01-01"}]
        ),
        encoding="utf-8",
    )
    with pytest.raises(IngestionError, match="effective_from is after effective_to"):
        load_policy_register(path)


def test_source_file_is_repository_relative_never_absolute() -> None:
    ctx = normalize_claim_file(SAMPLE_CLAIM, display_root=REPO).contexts[0]
    assert ctx.source_file == "data/sample-claim/claim.json"
    dumped = ctx.model_dump_json()
    assert "base_dir" not in dumped
    assert str(REPO) not in dumped
    assert str(REPO).replace("\\", "\\\\") not in dumped
