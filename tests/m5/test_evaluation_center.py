"""M5.10: the Evaluation Center shows values read from results/m5 artifacts."""

from __future__ import annotations

import json

import pytest
from streamlit.testing.v1 import AppTest

from vericlaim.pipeline.coordinator import REPO_ROOT

SUMMARY = REPO_ROOT / "results" / "m5" / "benchmark-summary.json"


@pytest.mark.skipif(not SUMMARY.exists(), reason="run scripts/m5_benchmark.py first")
def test_m5_views_render_artifact_values(
    monkeypatch: pytest.MonkeyPatch, no_external_network: list
) -> None:
    monkeypatch.setenv("VERICLAIM_IGNORE_DOTENV", "1")
    at = AppTest.from_file(str(REPO_ROOT / "app" / "main.py"), default_timeout=120)
    at.run()
    at.radio(key="nav").set_value("Evaluation Center")
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    holdout = summary["generalization_holdout"]["full_success"]
    expected = f"{holdout['num']}/{holdout['den']} ({holdout['value']:.0%})"
    assert expected in [m.value for m in at.metric if m.label == "Holdout full success"]
    live_text = " ".join(w.value for w in at.warning)
    if not summary["live"]["available"]:
        assert "unavailable" in live_text
    security = json.loads((REPO_ROOT / "results/m5/security-report.json").read_text("utf-8"))
    assert f"{security['passed']}/{security['threats']}" in [
        m.value for m in at.metric if m.label == "Threats with passing tests"
    ]
