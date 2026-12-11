"""M5 acceptance and measurement regression tests."""

from __future__ import annotations

from pathlib import Path

import pytest
from evaluation.m5.metrics import decision_metrics, latency
from evaluation.m5.runner import evaluate


@pytest.mark.acceptance
def test_offline_release_evaluation(no_network: None) -> None:
    report = evaluate(repetitions=1)
    failed_rows = [row for row in report["raw_synthetic"]["rows"] if not row["correct"]]
    assert report["offline_passed"], (report["release_checks"], failed_rows)
    assert report["live_handoff_replay"] == {"status": "not_provided"}
    assert report["raw_synthetic"]["metrics"]["labelled"] == 16
    assert report["raw_synthetic"]["extraction_field_checks"]["total"] == 80
    ablation = report["trustgate_ablation"]
    assert ablation["invalid_rejected_l12"] < ablation["invalid_rejected_l123"]
    assert ablation["invalid_rejected_l123"] == ablation["invalid_candidates"]
    assert ablation["valid_controls_accepted_l123"] == ablation["valid_controls"] == 16
    assert all(
        mode["total_ms"]["count"] == 5 for mode in report["local_performance"]["modes"].values()
    )


@pytest.mark.acceptance
def test_fraud_abstentions_and_unpublished_decisions_have_distinct_denominators() -> None:
    rows = []
    for expected, actual, published in [
        ("high", "high", True),
        ("high", "unknown", True),
        ("low", "low", True),
        ("low", "unknown", True),
        ("low", None, False),
        ("unknown", "high", True),
    ]:
        labels = {"coverage": "undetermined", "route": "human_review", "fraud_risk": expected}
        rows.append(
            {
                **labels,
                "fraud_risk": actual,
                "expected": labels,
                "official_output_published": published,
                "correct": published and actual == expected,
                "citations_valid": published,
            }
        )
    fraud = decision_metrics(rows)["fraud"]
    assert fraud["known_references"] == 5
    assert fraud["risk_assessment_coverage"]["count"] == 2
    assert fraud["abstained_on_known_references"] == 2
    assert fraud["unpublished_on_known_references"] == 1
    assert fraud["confusion"]["unknown"]["high"] == 1
    assert fraud["conditional_accuracy"]["rate"] == 1
    assert fraud["accuracy_over_known_references"]["rate"] == 0.4
    assert fraud["recall_over_known_positives"]["rate"] == 0.5


def test_latency_reports_empty_input_and_nearest_rank_p95() -> None:
    assert latency([]) == {"count": 0, "median_ms": None, "p95_ms": None}
    assert latency(list(range(1, 21))) == {"count": 20, "median_ms": 10.5, "p95_ms": 19}


@pytest.mark.acceptance
def test_m5_replays_a_saved_live_handoff(tmp_path: Path, no_network: None) -> None:
    from tests.m4.conftest import FakeLiveProvider, configured_settings
    from vericlaim.pipeline.coordinator import Coordinator
    from vericlaim.pipeline.models import AnalysisRequest, RunMode

    provider = FakeLiveProvider()
    coordinator = Coordinator(
        settings_loader=configured_settings,
        live_provider_factory=lambda _: provider,
    )
    run = coordinator.analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert run.handoff is not None
    assert provider.calls
    (tmp_path / "syn001.handoff.json").write_text(run.handoff.model_dump_json(), encoding="utf-8")
    report = evaluate(repetitions=0, live_handoffs=tmp_path)
    replay = report["live_handoff_replay"]
    assert replay["status"] == "replayed"
    assert replay["new_external_requests"] == 0
    assert replay["rows"][0]["reevaluated_from_handoff"]
    assert replay["rows"][0]["marker"] == "LIVE"
    assert replay["rows"][0]["eligible_amount_eur"] == 1550
    assert "errors" not in replay["rows"][0]


def test_existing_report_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import scripts.m5_evaluate as release
    from scripts.m5_evaluate import main

    def must_not_run(**_kwargs: object) -> None:
        raise AssertionError("the evaluation ran although --out already exists")

    monkeypatch.setattr(release, "evaluate", must_not_run)
    report = tmp_path / "report.json"
    report.write_text("historical run", encoding="utf-8")
    with pytest.raises(SystemExit) as error:
        main(["--out", str(report)])
    assert error.value.code == 2
    # The refusal is the overwrite guard, not an argparse rejection of an unknown option.
    assert "--out already exists" in capsys.readouterr().err
    assert report.read_text(encoding="utf-8") == "historical run"
