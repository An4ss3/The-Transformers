"""M4 release checks: global live budget, live completeness, offline re-evaluation,
no provider call on UI reruns, example decision, export invariants."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from evaluation.m4.e2e import reevaluate, run_e2e
from streamlit.testing.v1 import AppTest

from tests.m4.conftest import FakeLiveProvider, configured_settings
from vericlaim.core.enums import ErrorCode
from vericlaim.pipeline import exports
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import AnalysisRequest, RunMode
from vericlaim.providers.gemini import GeminiProvider


def _shared(failure: ErrorCode | None = None, fail_on_call: int | None = None):
    made: list[FakeLiveProvider] = []

    def factory(_settings):  # type: ignore[no-untyped-def]
        made.append(FakeLiveProvider(failure, fail_on_call))
        return made[-1]

    return Coordinator(settings_loader=configured_settings, live_provider_factory=factory), made


def test_live_benchmark_budget_is_global(no_network: None) -> None:
    coord, made = _shared()
    report, runs = run_e2e(
        RunMode.LIVE, coordinator=coord, confirm_live_synthetic=True, max_attempts=3
    )
    assert len(made) == 1  # one provider for the whole benchmark
    budget = report["live_budget"]
    assert budget["max_attempts"] == 3
    assert budget["planned_worst_case"] == 20
    assert budget["attempts_used"] <= 3
    assert budget["refused_calls"] >= 1
    assert len(made[0].calls) == budget["attempts_used"]
    assert all(r.execution.budget_scope == "global" for r in runs if r.execution.provider)
    assert sum(r.execution.attempts_used or 0 for r in runs) == budget["attempts_used"]
    refused = [e for r in runs for e in r.errors if e.code is ErrorCode.RATE_LIMIT_EXCEEDED]
    assert refused
    assert all("request not sent" in e.message for e in refused)
    starved = [r for r in runs if r.execution.refused_calls]
    assert starved
    assert all(r.marker in ("LIVE-PARTIAL", "LIVE-DEGRADED") for r in starved)
    assert not any(r.simulated for r in runs)


def test_partially_failed_live_run_is_not_reported_as_full_multimodal(no_network: None) -> None:
    coord, _ = _shared(ErrorCode.PROVIDER_UNAVAILABLE, fail_on_call=2)
    run = coord.analyze(
        AnalysisRequest(claim_id="CLM-DEMO-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert run.execution.live_inference
    assert not run.execution.live_complete
    assert run.marker == "LIVE-PARTIAL"
    assert "LIVE-PARTIAL" in exports.filename(run, "decision")
    full, _ = _shared()
    ok = full.analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert ok.execution.live_complete
    assert ok.marker == "LIVE"


def test_saved_live_handoffs_reevaluate_offline_without_calls(
    tmp_path: Path, no_network: None
) -> None:
    coord, made = _shared()
    report, runs = run_e2e(RunMode.LIVE, coordinator=coord, confirm_live_synthetic=True)
    for run in runs:
        (tmp_path / f"{run.claim_id}.handoff.json").write_text(
            run.handoff.model_dump_json(), encoding="utf-8"
        )
    calls = len(made[0].calls)
    again, reruns = reevaluate(tmp_path, coordinator=coord)
    assert len(made) == 1
    assert len(made[0].calls) == calls  # no new provider call
    assert again["reevaluated_from_handoffs"] is True
    assert again["new_external_requests"] == 0
    syn004 = next(row for row in again["rows"] if row["claim_id"] == "CLM-SYN-004")
    assert syn004["marker"] == "LIVE-NO-CALL"
    assert syn004["image_evidence_source"] == "no live inference"
    before = {r["claim_id"]: (r["coverage"], r["route"], r["fraud_score"]) for r in report["rows"]}
    after = {r["claim_id"]: (r["coverage"], r["route"], r["fraud_score"]) for r in again["rows"]}
    assert before == after
    assert all(r.execution.reevaluated_from_handoff for r in reruns)
    assert [r.marker for r in reruns] == [r.marker for r in sorted(runs, key=lambda x: x.claim_id)]
    assert not any(r.simulated for r in reruns)


def test_ui_reruns_never_call_the_provider_again(
    monkeypatch: pytest.MonkeyPatch, no_external_network: list
) -> None:
    provider = FakeLiveProvider()
    monkeypatch.setattr(GeminiProvider, "from_settings", classmethod(lambda _c, _s: provider))
    monkeypatch.setenv("VERICLAIM_IGNORE_DOTENV", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-ui-test-value")
    monkeypatch.setenv("GEMINI_MODEL", "fake-live-model")
    at = AppTest.from_file(str(REPO_ROOT / "app" / "main.py"), default_timeout=120)
    at.run()
    at.selectbox(key="claim_select").select("CLM-SYN-001")
    at.radio(key="official_mode").set_value(RunMode.LIVE)
    at.run()
    at.checkbox(key="official_confirm_live").check()
    at.run()
    assert provider.calls == []  # nothing before the button
    at.button(key="analyze_official").click()
    at.run()
    assert not at.exception
    after_analysis = len(provider.calls)
    assert after_analysis == 1
    run_id = at.session_state["active_run_id"]
    assert at.session_state["runs"].get(run_id).marker == "LIVE"
    at.run()  # tab switch / plain rerun
    at.selectbox(key="claim_select").select("CLM-SYN-003")
    at.run()  # selection change
    at.button(key=f"replay_{run_id}").click()
    at.run()  # replay
    at.radio(key=f"wi_kind_{run_id}").set_value("Replace a recorded value")
    at.run()
    at.selectbox(key="wi_eid").select("ev-form-declared-amount")
    at.run()
    at.number_input(key="wi_num").set_value(1000.0)
    at.run()
    at.button(key=f"wi_run_{run_id}").click()
    at.run()  # what-if
    at.radio(key="nav").set_value("Evaluation Center")
    at.run()
    assert not at.exception
    assert len(provider.calls) == after_analysis


def test_example_decision_is_valid_and_reproducible(
    coordinator: Coordinator, no_network: None
) -> None:
    committed = json.loads((REPO_ROOT / "results" / "example-decision.json").read_text("utf-8"))
    run = coordinator.analyze(AnalysisRequest(claim_id=committed["claim_id"]))
    assert exports.decision_output(run) == committed
    assert tuple(committed) == exports.DECISION_KEYS
    assert committed["eligible_amount_eur"] == 1550.0
    assert {"C-01", "C-05"} <= set(committed["citations"])


def test_simulated_run_cannot_become_the_example(tmp_path: Path, no_network: None) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import m4_e2e
    finally:
        sys.path.remove(str(REPO_ROOT / "scripts"))
    target = tmp_path / "example.json"
    args = ["--mode", "simulation", "--out", str(tmp_path), "--example-decision", str(target)]
    assert m4_e2e.main(args) == 0
    assert not target.exists()
    written = list((tmp_path / "simulation").iterdir())
    assert written
    assert all("_SIMULATED_" in p.name for p in written)


@pytest.mark.parametrize("mode", [RunMode.DETERMINISTIC, RunMode.SIMULATION])
def test_every_published_decision_has_the_required_fields(
    coordinator: Coordinator, mode: RunMode, no_network: None
) -> None:
    for entry in coordinator.catalog():
        run = coordinator.analyze(AnalysisRequest(claim_id=entry.claim_id, mode=mode))
        d = exports.decision_output(run)
        assert d is not None
        for key in ("claim_id", "decision", "route", "fraud_risk", "citations", "confidence"):
            assert d[key] is not None, (entry.claim_id, key)
        assert d["citations"]
        if d["fraud_risk"] == "unknown":
            assert d["fraud_score"] is None


def test_hypothetical_result_is_never_publishable(coordinator: Coordinator) -> None:
    from vericlaim.pipeline.actions import run_what_if
    from vericlaim.reasoning.whatif import ReplaceValue

    run = coordinator.analyze(AnalysisRequest(claim_id="CLM-SYN-003"))
    comparison = run_what_if(
        run,
        (ReplaceValue(evidence_id="ev-form-declared-amount", value=1850),),
        coordinator.contract,
    )
    assert comparison.result.l3_validated  # validated internally...
    hypothetical_run = run.model_copy(update={"reasoning": comparison.result})
    assert not hypothetical_run.published  # ...but never published as a decision
    assert exports.decision_output(hypothetical_run) is None
    payload = exports.whatif_output(run, comparison)
    assert payload["HYPOTHETICAL_SCENARIO"] is True
    assert "decision" not in payload
    assert exports.decision_output(run) is not None  # the original is unaffected
