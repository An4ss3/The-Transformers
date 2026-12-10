"""Streamlit workspace interaction tests (AppTest runs the real script in-process)."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from vericlaim.pipeline.coordinator import REPO_ROOT
from vericlaim.pipeline.models import RunMode

APP = str(REPO_ROOT / "app" / "main.py")


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, no_external_network: list) -> AppTest:
    monkeypatch.setenv("VERICLAIM_IGNORE_DOTENV", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    return at


def _metrics(at: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in at.metric}


def _analyze(at: AppTest, claim_id: str, mode: RunMode = RunMode.DETERMINISTIC) -> None:
    at.selectbox(key="claim_select").select(claim_id)
    at.radio(key="official_mode").set_value(mode)
    at.run()
    at.button(key="analyze_official").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]


def test_nothing_runs_until_analyze_is_pressed(app: AppTest) -> None:
    assert "runs" not in app.session_state or len(app.session_state["runs"]) == 0
    app.selectbox(key="claim_select").select("CLM-SYN-002")
    app.run()
    assert "runs" not in app.session_state or len(app.session_state["runs"]) == 0
    options = " ".join(str(o) for o in app.selectbox(key="claim_select").options)
    for label in ("fraud_review", "human_review", "covered", "automatic"):
        assert label not in options


def test_deterministic_analysis_displays_the_computed_decision(app: AppTest) -> None:
    _analyze(app, "CLM-SYN-003")
    metrics = _metrics(app)
    assert metrics["FraudDNA index"] == "0.65"
    assert metrics["Declared amount"] == "9,800.00 EUR"
    assert metrics["L3 semantic"] == "Passed"
    assert metrics["Validation status"] == "l3_validated"
    assert metrics["Vision"] == "not observed"
    assert any("TrustGate L1, L2 and L3" in s.value for s in app.success)
    run = app.session_state["runs"].get(app.session_state["active_run_id"])
    assert run.reasoning.decision.route.value == "fraud_review"
    # Re-running the page (tab switch) does not start a new analysis.
    app.run()
    assert len(app.session_state["runs"]) == 1


def test_unknown_score_is_never_shown_as_zero(app: AppTest) -> None:
    _analyze(app, "CLM-SYN-002")
    assert _metrics(app)["FraudDNA index"] == "Unknown"


def test_simulation_analysis_is_labelled_simulated(app: AppTest) -> None:
    _analyze(app, "CLM-SYN-001", RunMode.SIMULATION)
    assert any(w.value.startswith("SIMULATED") for w in app.warning)
    metrics = _metrics(app)
    assert metrics["Vision"] == "observed (SIMULATED)"
    assert metrics["Eligible amount"] == "1,550.00 EUR"
    run = app.session_state["runs"].get(app.session_state["active_run_id"])
    assert run.marker == "SIMULATED"


def test_live_mode_requires_confirmation(app: AppTest) -> None:
    app.radio(key="official_mode").set_value(RunMode.LIVE)
    app.run()
    assert app.button(key="analyze_official").disabled
    assert any("not configured" in w.value for w in app.warning)


def test_what_if_lab_runs_the_engine_and_keeps_the_original(app: AppTest) -> None:
    _analyze(app, "CLM-SYN-003")
    run_id = app.session_state["active_run_id"]
    original = app.session_state["runs"].get(run_id).reasoning.decision.model_dump_json()
    app.radio(key=f"wi_kind_{run_id}").set_value("Replace a recorded value")
    app.run()
    app.selectbox(key="wi_eid").select("ev-form-declared-amount")
    app.run()
    app.number_input(key="wi_num").set_value(1850.0)
    app.run()
    app.button(key=f"wi_run_{run_id}").click()
    app.run()
    assert not app.exception
    comparison = app.session_state["per_run_whatif"][run_id]
    assert comparison.result.hypothetical
    assert comparison.hypothetical["route"] == "human_review"
    assert app.session_state["runs"].get(run_id).reasoning.decision.model_dump_json() == original


def test_replay_and_evaluation_center(app: AppTest) -> None:
    _analyze(app, "CLM-SYN-001")
    run_id = app.session_state["active_run_id"]
    app.button(key=f"replay_{run_id}").click()
    app.run()
    assert app.session_state["per_run_replay"][run_id].identical
    assert any("Identical replay" in s.value for s in app.success)
    app.radio(key="nav").set_value("Evaluation Center")
    app.run()
    assert not app.exception
    success = [m.value for m in app.metric if m.label == "Scenario success"]
    assert success[:3] == ["4/4 (100%)", "4/4 (100%)", "31/31 (100%)"]
