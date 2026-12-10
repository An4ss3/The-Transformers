from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tests.m2.fixture_builder import (
    HANDOFF_DIR,
    SVG_DIR,
    build_handoffs,
    build_label_free_svgs,
    render,
)
from tests.m2.helpers import (
    DATA,
    official_contexts,
    official_loader,
    png_bytes,
    tmp_loader,
    write_claim,
)
from vericlaim.agents.extraction import (
    ExtractionHandoff,
    ExtractionMode,
    default_mock_provider,
    extract_claim,
)
from vericlaim.agents.vocabulary import evidence_value, find_evidence
from vericlaim.core.enums import AgentStatus, AnalysisStatus, AssessmentStatus, ErrorCode
from vericlaim.core.evidence import application_evidence_issues
from vericlaim.evidence.internal import UNASSESSED_FRAUD_MARKER, official_fraud_score_is_measured
from vericlaim.evidence.official import official_schema_issues
from vericlaim.providers.mock import MockFailure, MockProvider
from vericlaim.trust.gate import TrustGate

CLAIMS = ("CLM-DEMO-001", "CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004")


def _run(claim_id: str, mode: ExtractionMode, provider: Any = None) -> ExtractionHandoff:
    return extract_claim(
        official_contexts()[claim_id], loader=official_loader(), mode=mode, provider=provider
    )


def _statuses(handoff: ExtractionHandoff) -> dict[str, AgentStatus]:
    return {a.agent_name: a.status for a in handoff.agents}


@pytest.mark.parametrize("claim_id", CLAIMS)
def test_official_claims_deterministic_mode(claim_id: str) -> None:
    handoff = _run(claim_id, ExtractionMode.DETERMINISTIC)
    assert handoff.valid, (handoff.validation.issues, handoff.evidence_issues)
    assert handoff.simulated is False
    assert handoff.live_inference is False
    assert handoff.provider_calls == ()
    store = handoff.store
    assert store.analysis_status is AnalysisStatus.IN_PROGRESS
    assert store.fraud.status is AssessmentStatus.NOT_ASSESSED
    assert store.fraud.score is None
    assert store.consistency_status is None
    assert _statuses(handoff)["form-agent"] is AgentStatus.SUCCESS
    ids = [e.evidence_id for e in store.evidences]
    assert len(ids) == len(set(ids))
    assert all(application_evidence_issues(e) == [] for e in store.evidences)
    official = store.to_official().to_official_dict()
    assert official_schema_issues(official) == []
    assert official["fraud"]["signals"][0].startswith(UNASSESSED_FRAUD_MARKER)
    assert not official_fraud_score_is_measured(official)
    assert {m.requirement_id for m in store.missing_evidence} == {g.gap_id for g in handoff.gaps}
    assert all(m.rule_id is None for m in store.missing_evidence)


def test_deterministic_statuses_per_claim() -> None:
    expected = {
        "CLM-DEMO-001": ("success", "failed"),
        "CLM-SYN-001": ("success", "failed"),
        "CLM-SYN-002": ("skipped", "failed"),
        "CLM-SYN-003": ("success", "failed"),
        "CLM-SYN-004": ("success", "skipped"),
    }
    for claim_id, (doc, vision) in expected.items():
        statuses = _statuses(_run(claim_id, ExtractionMode.DETERMINISTIC))
        assert (statuses["document-agent"], statuses["vision-agent"]) == (doc, vision), claim_id


def test_missing_visual_observations_are_explicit_not_invented() -> None:
    handoff = _run("CLM-DEMO-001", ExtractionMode.DETERMINISTIC)
    assert find_evidence(handoff.store.evidences, "damage_observation") == ()
    not_observed = [g for g in handoff.gaps if g.kind == "not_observed"]
    assert {g.attachment_id for g in not_observed} == {"att-1", "att-2", "att-3"}
    vision_errors = [e for e in handoff.store.agent_failures if e.component == "vision-agent"]
    assert {e.code for e in vision_errors} == {ErrorCode.PROVIDER_UNAVAILABLE}


def test_mock_mode_is_unmistakably_simulated() -> None:
    handoff = _run("CLM-DEMO-001", ExtractionMode.MOCK, default_mock_provider())
    assert handoff.simulated is True
    assert handoff.live_inference is False
    assert handoff.notice is not None
    assert "SIMULATED" in handoff.notice
    images = [e for e in handoff.store.evidences if e.source_type == "image"]
    assert images
    assert all(e.claim.startswith("[SIMULATED]") for e in images)
    assert all(e.attributes["observation_method"] == "simulated_ai_vision" for e in images)
    assert all(c.simulated for c in handoff.provider_calls)
    # Form and document evidence stay deterministic and unsimulated.
    deterministic = [e for e in handoff.store.evidences if e.source_type != "image"]
    assert all(e.attributes["provenance"]["simulated"] is False for e in deterministic)


@pytest.mark.parametrize(
    ("mode", "provider", "message"),
    [
        (ExtractionMode.DETERMINISTIC, default_mock_provider(), "does not accept"),
        (ExtractionMode.MOCK, None, "requires a simulated provider"),
        (ExtractionMode.LIVE, default_mock_provider(), "refuses simulated providers"),
    ],
)
def test_modes_never_switch_silently(mode: ExtractionMode, provider: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _run("CLM-SYN-001", mode, provider)


def test_live_mode_without_provider_degrades_without_mock_evidence() -> None:
    handoff = extract_claim(
        official_contexts()["CLM-SYN-001"],
        loader=official_loader(),
        mode=ExtractionMode.LIVE,
        provider_unavailable_reason="GEMINI_API_KEY is not configured",
    )
    assert handoff.simulated is False
    assert handoff.live_inference is False
    assert find_evidence(handoff.store.evidences, "damage_observation") == ()
    assert evidence_value(find_evidence(handoff.store.evidences, "repair_amount")[0]) == 1850.0
    assert any(
        "GEMINI_API_KEY is not configured" in e.message for e in handoff.store.agent_failures
    )


def test_partial_execution_with_provider_failure() -> None:
    provider = MockProvider(
        failures={"damage_observation": MockFailure(ErrorCode.RATE_LIMIT_EXCEEDED)}
    )
    handoff = _run("CLM-SYN-003", ExtractionMode.MOCK, provider)
    assert _statuses(handoff)["vision-agent"] is AgentStatus.FAILED
    assert _statuses(handoff)["document-agent"] is AgentStatus.SUCCESS
    assert handoff.valid
    assert handoff.provider_calls[0].outcome == "rate_limit_exceeded"


def test_rejected_and_missing_attachments_are_preserved(tmp_path: Path) -> None:
    (tmp_path / "ok.png").write_bytes(png_bytes())
    ctx = write_claim(
        tmp_path, attachments=["ok.png", "absent.txt", "virus.exe", "https://example.invalid/x.png"]
    )
    handoff = extract_claim(ctx, loader=tmp_loader(tmp_path), mode=ExtractionMode.DETERMINISTIC)
    assert handoff.valid
    assert {e.attachment_id for e in handoff.rejected_attachments} == {"att-3", "att-4"}
    failures = {(e.attachment_id, e.code) for e in handoff.store.agent_failures}
    assert ("att-2", ErrorCode.MISSING_ATTACHMENT) in failures
    assert ("att-3", ErrorCode.INVALID_INPUT) in failures


def test_handoff_round_trips_and_has_no_local_paths() -> None:
    handoff = _run("CLM-SYN-001", ExtractionMode.DETERMINISTIC)
    text = handoff.model_dump_json()
    assert ExtractionHandoff.model_validate_json(text) == handoff
    root = str(DATA.parent)
    assert root not in text
    assert root.replace("\\", "\\\\") not in text


def test_snapshot_is_not_possible_before_m3_enrichment() -> None:
    handoff = _run("CLM-SYN-001", ExtractionMode.DETERMINISTIC)
    with pytest.raises(ValueError, match="in progress"):
        TrustGate().create_snapshot(handoff.store)


# --- committed fixtures for M3 ----------------------------------------------------------------


@pytest.mark.parametrize("claim_id", CLAIMS)
def test_committed_handoff_fixtures_are_valid_and_labeled(claim_id: str) -> None:
    raw = json.loads((HANDOFF_DIR / f"{claim_id}.json").read_text(encoding="utf-8"))
    assert "SIMULATED" in raw.pop("_fixture_notice")
    handoff = ExtractionHandoff.model_validate(raw)
    assert handoff.valid
    assert TrustGate().validate_store(handoff.store).valid
    for evidence in handoff.store.evidences:
        assert application_evidence_issues(evidence) == []
        simulated = evidence.attributes["provenance"]["simulated"]
        assert simulated is (evidence.source_type == "image")


def test_committed_fixtures_match_the_builder() -> None:
    for claim_id, data in build_handoffs().items():
        committed = (HANDOFF_DIR / f"{claim_id}.json").read_text(encoding="utf-8")
        assert committed.replace("\r\n", "\n") == render(data), (
            f"{claim_id} fixture is stale: run `uv run python -m tests.m2.fixture_builder`"
        )
    for name, content in build_label_free_svgs().items():
        assert (SVG_DIR / name).read_bytes().replace(b"\r\n", b"\n") == content


def test_label_free_svgs_contain_no_text_answers() -> None:
    for path in SVG_DIR.glob("*.svg"):
        content = path.read_text(encoding="utf-8").lower()
        for leaked in ("<text", "<title", "<desc", "dommage", "portiere", "synthetique"):
            assert leaked not in content, (path.name, leaked)


def test_m2_handoff_doc_imports_resolve() -> None:
    text = (DATA.parent / "docs" / "M2_HANDOFF.md").read_text(encoding="utf-8")
    block = re.findall(r"```python\n(.*?)```", text, re.DOTALL)[0]
    exec(compile(block, "M2_HANDOFF.md imports", "exec"), {})  # noqa: S102
