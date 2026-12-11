"""End-to-end pipeline through the M4 coordinator (raw claim -> M2 -> M3 -> TrustGate)."""

from __future__ import annotations

import json

import pytest
from evaluation.m4.e2e import labels, run_e2e

from tests.m4.conftest import FAKE_SECRET
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode, ValidationLevel
from vericlaim.decision.blind_judge import RuleBasedBlindJudge
from vericlaim.evidence.official import official_schema_issues
from vericlaim.pipeline import exports
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRequest, RunMode, RunStatus
from vericlaim.pipeline.runs import RunStore

OFFICIAL = ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004")


@pytest.mark.parametrize("mode", [RunMode.DETERMINISTIC, RunMode.SIMULATION])
def test_official_claims_end_to_end_match_expected(
    coordinator: Coordinator, mode: RunMode, no_network: None
) -> None:
    report, runs = run_e2e(mode, coordinator=coordinator)
    summary = report["summary"]
    assert summary["labelled"] == 4
    assert summary["correct"] == 4, summary["mismatches"]
    assert summary["published"] == summary["claims"] == 5
    assert summary["l3_validated"] == 5
    assert summary["evidence_store_schema_valid"] == 5
    assert report["external_requests"] == 0
    assert all(r.execution.external_requests == 0 for r in runs)
    syn001 = next(r for r in report["rows"] if r["claim_id"] == "CLM-SYN-001")
    assert syn001["eligible_amount_eur"] == 1550.0
    assert set(labels()) == set(OFFICIAL)


def test_deterministic_mode_needs_no_credentials_and_reports_vision_unobserved(
    coordinator: Coordinator, no_network: None
) -> None:
    run = coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-001"))
    assert run.status is RunStatus.DECIDED
    assert run.published
    assert run.marker == "DETERMINISTIC"
    vision = next(m for m in run.modalities if m.modality == "vision")
    assert not vision.observed
    assert not vision.simulated
    assert any(e.code is ErrorCode.PROVIDER_UNAVAILABLE for e in run.errors)
    assert any("not_observed" in m.description for m in run.missing_evidence)
    image_ev = [e for e in run.handoff.store.evidences if e.source_type.value == "image"]
    assert image_ev == []  # no simulated replacement


def test_simulation_markers_propagate(coordinator: Coordinator, no_network: None) -> None:
    run = coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.SIMULATION))
    assert run.marker == "SIMULATED"
    assert run.simulated
    assert run.execution.simulated
    assert run.reasoning.simulated_evidence_included
    images = [e for e in run.reasoning.snapshot.store.evidences if e.source_type.value == "image"]
    assert images
    assert all(e.provenance().simulated for e in images)
    assert all(e.claim.startswith("[SIMULATED]") for e in images)
    assert "SIMULATED" in exports.filename(run, "decision")
    assert exports.analysis_output(run)["simulated"] is True
    assert exports.audit_output(run)["simulated"] is True


def test_live_requires_explicit_opt_in_and_sends_nothing(live_coordinator) -> None:
    coord, made = live_coordinator()
    run = coord.analyze(AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE))
    assert run.status is RunStatus.LIVE_NOT_AUTHORIZED
    assert made == []
    assert run.handoff is None
    assert not run.published


def test_live_success_is_marked_live_and_budgeted(live_coordinator, no_network: None) -> None:
    coord, made = live_coordinator()
    plan = coord.live_plan("CLM-SYN-001")
    assert (plan.image_requests, plan.document_requests_max, plan.attempts_per_request) == (1, 1, 2)
    assert plan.max_attempts == 4
    run = coord.analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert run.execution.live_inference
    assert run.marker == "LIVE"
    assert not run.simulated
    assert run.execution.attempt_budget == 4
    assert run.execution.attempts_used == len(made[0].calls) == 1
    vision = next(m for m in run.modalities if m.modality == "vision")
    assert vision.observed
    assert vision.live
    assert run.published


def test_live_provider_failure_is_preserved_without_mock_fallback(
    live_coordinator, no_network: None
) -> None:
    coord, _ = live_coordinator(ErrorCode.PROVIDER_UNAVAILABLE)
    run = coord.analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert not run.execution.live_inference
    assert run.marker == "LIVE-DEGRADED"
    assert run.execution.live_unavailable_reason
    assert any("fake live failure" in e.message for e in run.errors)
    images = [e for e in run.handoff.store.evidences if e.source_type.value == "image"]
    assert images == []
    vision = next(m for m in run.modalities if m.modality == "vision")
    assert not vision.observed


def test_live_without_inference_needed_is_reported_consistently(
    coordinator: Coordinator, live_coordinator, no_network: None
) -> None:
    configured, made = live_coordinator()
    request = AnalysisRequest(
        claim_id="CLM-SYN-004", mode=RunMode.LIVE, confirm_live_synthetic=True
    )
    for coord in (configured, coordinator):
        run = coord.analyze(request)
        assert run.published
        assert run.marker == "LIVE-NO-CALL"
        assert not run.execution.live_inference
        assert run.execution.external_requests == 0
        assert run.execution.live_unavailable_reason is None
        assert exports.analysis_output(run)["marker"] == "LIVE-NO-CALL"
        assert "LIVE-NO-CALL" in exports.filename(run, "decision")
        assert coord.reason_handoff(run.handoff, RunMode.LIVE).marker == run.marker
    assert made[0].calls == []


def test_live_without_configuration_degrades_explicitly(
    coordinator: Coordinator, no_network: None
) -> None:
    run = coordinator.analyze(
        AnalysisRequest(claim_id="CLM-SYN-003", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert "GEMINI_API_KEY" in run.execution.live_unavailable_reason
    assert run.marker == "LIVE-DEGRADED"
    assert run.execution.external_requests == 0
    assert not run.simulated


def test_live_refuses_a_simulated_provider() -> None:
    from tests.m4.conftest import configured_settings
    from vericlaim.providers.mock import MockProvider

    coord = Coordinator(
        settings_loader=configured_settings, live_provider_factory=lambda _s: MockProvider()
    )
    with pytest.raises(ValueError, match="refuses a simulated provider"):
        coord.analyze(
            AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
        )


def test_unknown_claim_is_invalid_input(coordinator: Coordinator) -> None:
    run = coordinator.analyze(AnalysisRequest(claim_id="CLM-NOPE"))
    assert run.status is RunStatus.INVALID_INPUT
    assert run.errors[0].code is ErrorCode.INVALID_INPUT
    assert not run.published
    assert exports.decision_output(run) is None
    assert exports.diagnostic_output(run)["status"] == "invalid_input"


def test_l3_rejection_is_never_published(
    coordinator: Coordinator, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = RuleBasedBlindJudge.decide

    def corrupt(self, snapshot):  # type: ignore[no-untyped-def]
        d = real(self, snapshot)
        return ClaimDecision.model_validate(
            {**d.model_dump(mode="json"), "eligible_amount_eur": 9999.0}
        )

    monkeypatch.setattr(RuleBasedBlindJudge, "decide", corrupt)
    run = coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-001"))
    assert run.status is RunStatus.DECISION_REJECTED
    assert not run.published
    assert run.reasoning.decision is None
    assert exports.decision_output(run) is None
    diag = exports.diagnostic_output(run)
    assert diag["rejected_candidate"]["REJECTED_NOT_A_DECISION"] is True
    assert any(
        i["level"] == ValidationLevel.L3_SEMANTIC.value for i in diag["validation"]["issues"]
    )


def test_official_outputs_are_schema_valid_and_strict(
    coordinator: Coordinator, no_network: None
) -> None:
    for claim_id in (*OFFICIAL, "CLM-DEMO-001"):
        run = coordinator.analyze(AnalysisRequest(claim_id=claim_id))
        store = exports.evidence_store_output(run)
        assert official_schema_issues(store) == []
        decision = exports.decision_output(run)
        assert tuple(decision) == exports.DECISION_KEYS
        assert "fraud_concern_level" not in decision
        assert {"C-01", "C-02", "C-03", "C-04", "C-05"} & set(decision["citations"])
    syn002 = exports.decision_output(coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-002")))
    assert syn002["fraud_score"] is None  # unknown is never 0
    assert syn002["fraud_risk"] == "unknown"


def test_runs_are_isolated_and_storage_is_bounded(coordinator: Coordinator) -> None:
    store = RunStore(capacity=2)
    a = store.add(coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-001")))
    b = store.add(coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-001")))
    assert a.run_id != b.run_id
    assert a.reasoning.snapshot is not b.reasoning.snapshot
    c = store.add(coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-003")))
    assert len(store) == 2
    assert store.get(a.run_id) is None
    assert store.get(c.run_id) is c
    assert store.get("../etc/passwd") is None
    assert store.get("run-ZZZZZZZZZZZZ") is None


def test_secret_never_appears_in_outputs(live_coordinator, no_network: None) -> None:
    coord, _ = live_coordinator()
    run = coord.analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    blobs = [
        json.dumps(exports.analysis_output(run)),
        json.dumps(exports.audit_output(run)),
        json.dumps(exports.evidence_store_output(run)),
        json.dumps(exports.decision_output(run)),
        run.model_dump_json(),
        repr(coord.live_plan("CLM-SYN-001")),
    ]
    assert not any(FAKE_SECRET in blob for blob in blobs)
