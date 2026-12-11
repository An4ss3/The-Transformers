"""M5 live-benchmark follow-up: execution-status semantics, provider error detail,
abstention accounting, the preserved live baseline and the frozen visual controls.

Everything here is offline: fake providers or saved artifacts, never a network call.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from evaluation.m5 import live, visual_controls
from evaluation.m5.common import binary
from evaluation.m5.extraction import vision_live
from google.genai import errors as genai_errors
from pydantic import SecretStr

from tests.m4.conftest import FakeLiveProvider, configured_settings, offline_settings
from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.core.enums import ErrorCode
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRequest, RunMode
from vericlaim.pipeline.uploads import analyze_upload
from vericlaim.providers.base import ProviderError
from vericlaim.providers.gemini import GeminiProvider

pytestmark = pytest.mark.usefixtures("no_external_network")


def _coord(failure: ErrorCode | None = None, fail_on_call: int | None = None) -> Coordinator:
    def factory(_settings):  # type: ignore[no-untyped-def]
        return FakeLiveProvider(failure, fail_on_call)

    return Coordinator(settings_loader=configured_settings, live_provider_factory=factory)


def _live(coord: Coordinator, claim_id: str):  # type: ignore[no-untyped-def]
    return coord.analyze(
        AnalysisRequest(claim_id=claim_id, mode=RunMode.LIVE, confirm_live_synthetic=True)
    )


# --- execution-status semantics ----------------------------------------------------------------


def test_claim_without_image_needs_no_inference_and_is_not_degraded() -> None:
    run = _live(_coord(), "CLM-SYN-004")
    assert run.execution.requested_mode is RunMode.LIVE
    assert run.execution.live_status == "not_required"
    assert run.marker == "LIVE-NO-CALL"
    assert run.execution.external_requests == 0
    assert not run.execution.live_inference  # nothing was inferred, nothing claimed as live
    vision = next(m for m in run.modalities if m.modality == "vision")
    assert vision.status == "skipped"


def test_claim_without_image_and_without_configuration_is_still_not_required() -> None:
    run = Coordinator(settings_loader=offline_settings).analyze(
        AnalysisRequest(claim_id="CLM-SYN-004", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert run.execution.live_status == "not_required"
    assert run.marker == "LIVE-NO-CALL"
    # Nothing needed the model, so the missing key is not reported as a live failure.
    assert run.execution.live_unavailable_reason is None
    setup = next(s for s in run.stages if s.stage == "provider_setup")
    assert setup.status == "skipped"


def test_visual_inference_without_configuration_is_degraded() -> None:
    run = Coordinator(settings_loader=offline_settings).analyze(
        AnalysisRequest(claim_id="CLM-SYN-001", mode=RunMode.LIVE, confirm_live_synthetic=True)
    )
    assert run.execution.live_status == "live_failed"
    assert run.marker == "LIVE-DEGRADED"
    assert "GEMINI_API_KEY" in (run.execution.live_unavailable_reason or "")
    assert run.execution.external_requests == 0


def test_document_needing_the_model_is_never_no_call_without_a_provider() -> None:
    claim = {
        "claim_id": "CLM-DOC-NEEDS-MODEL",
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {"date": "2026-06-03", "type": "collision", "description": "Choc arriere."},
        "estimated_amount_eur": 1200,
        "attachments": ["estimate.txt"],
        "reported_by": "policyholder",
    }
    # No amount and no date: deterministic parsing cannot settle the key fields.
    estimate = "DEVIS DE REPARATION\nReference: D-9\nZone: pare-chocs arriere\n"
    run = analyze_upload(
        Coordinator(settings_loader=offline_settings),
        "claim.json",
        json.dumps(claim).encode(),
        [("estimate.txt", estimate.encode())],
        mode=RunMode.LIVE,
        confirm_live_synthetic=True,
    )
    assert run.handoff is not None
    assert not run.handoff.live_no_call_needed
    assert run.execution.live_status == "live_failed"
    assert run.marker == "LIVE-DEGRADED"
    assert run.execution.live_unavailable_reason
    setup = next(s for s in run.stages if s.stage == "provider_setup")
    assert setup.status != "skipped"


@pytest.mark.skipif(not live.available(), reason="no preserved live baseline")
def test_historical_handoffs_without_the_flag_use_the_conservative_derivation() -> None:
    coord = Coordinator(settings_loader=offline_settings)
    folder = live.BASELINE / "live"
    handoffs = {
        p.name.split(".")[0]: ExtractionHandoff.model_validate_json(p.read_text("utf-8"))
        for p in folder.glob("*.handoff.json")
    }
    for h in handoffs.values():
        assert "live_no_call_needed" not in h.model_fields_set  # written before the field
    syn004 = coord.reason_handoff(handoffs["CLM-SYN-004"], RunMode.LIVE)
    assert (syn004.execution.live_status, syn004.marker) == ("not_required", "LIVE-NO-CALL")
    demo = coord.reason_handoff(handoffs["CLM-DEMO-001"], RunMode.LIVE)
    assert (demo.execution.live_status, demo.marker) == ("live_failed", "LIVE-DEGRADED")
    syn001 = coord.reason_handoff(handoffs["CLM-SYN-001"], RunMode.LIVE)
    assert (syn001.execution.live_status, syn001.marker) == ("live_complete", "LIVE")
    # When the agents record that the model was needed, that record wins over the derivation.
    needed = ExtractionHandoff.model_validate(
        {**handoffs["CLM-SYN-004"].model_dump(mode="json"), "live_no_call_needed": False}
    )
    rerun = coord.reason_handoff(needed, RunMode.LIVE)
    assert (rerun.execution.live_status, rerun.marker) == ("live_failed", "LIVE-DEGRADED")


def test_current_handoffs_record_the_flag_and_round_trip() -> None:
    run = _live(_coord(), "CLM-SYN-004")
    assert run.handoff is not None
    assert run.handoff.live_no_call_needed
    again = ExtractionHandoff.model_validate_json(run.handoff.model_dump_json())
    assert "live_no_call_needed" in again.model_fields_set
    assert _coord().reason_handoff(again, RunMode.LIVE).marker == "LIVE-NO-CALL"


def test_failed_required_inference_is_degraded() -> None:
    run = _live(_coord(ErrorCode.PROVIDER_UNAVAILABLE), "CLM-SYN-001")
    assert run.execution.live_status == "live_failed"
    assert run.marker == "LIVE-DEGRADED"


def test_successful_inference_is_complete() -> None:
    run = _live(_coord(), "CLM-SYN-001")
    assert run.execution.live_status == "live_complete"
    assert run.marker == "LIVE"


def test_one_failed_image_out_of_three_is_partial() -> None:
    run = _live(_coord(ErrorCode.PROVIDER_UNAVAILABLE, fail_on_call=2), "CLM-DEMO-001")
    assert run.execution.live_status == "live_partial"
    assert run.marker == "LIVE-PARTIAL"


def test_non_live_modes_have_no_live_status() -> None:
    run = Coordinator(settings_loader=offline_settings).analyze(
        AnalysisRequest(claim_id="CLM-SYN-004")
    )
    assert run.execution.live_status is None
    assert run.marker == "DETERMINISTIC"


# --- provider error detail -------------------------------------------------------------------


class _Client:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.models = self

    def generate_content(self, **_kwargs):  # type: ignore[no-untyped-def]
        raise self.exc


def test_503_keeps_the_sanitized_provider_message() -> None:
    key = "AIza-test-key-not-real"
    exc = genai_errors.ServerError(
        503,
        {
            "error": {
                "code": 503,
                "status": "UNAVAILABLE",
                "message": f"The model is overloaded.\n Please try again later. {key}",
            }
        },
    )
    provider = GeminiProvider(
        api_key=SecretStr(key), model="m", max_retries=0, client=_Client(exc), sleep=lambda _s: None
    )
    from tests.m2.test_gemini_provider import _vision_request

    with pytest.raises(ProviderError) as info:
        provider.extract(_vision_request(), b"\x89PNG fake")
    message = info.value.error.message
    assert message.startswith("HTTP 503 UNAVAILABLE: service unavailable (")
    assert "The model is overloaded. Please try again later." in message
    assert key not in message
    assert "[redacted]" in message
    assert "\n" not in message
    record = provider.call_records[0]
    assert (record.outcome, record.http_status, record.attempts) == ("provider_unavailable", 503, 1)


# --- fraud abstention accounting ---------------------------------------------------------------


def test_abstention_on_a_negative_case_is_not_a_true_negative() -> None:
    m = binary([(True, "high"), (True, "unknown"), (False, "low"), (False, "unknown")])
    c = m["strict"]["confusion"]
    assert (c["tp"], c["fp"], c["fn"], c["tn"], c["abstained_negatives"]) == (1, 0, 1, 1, 1)
    assert m["strict"]["specificity_all_negatives"]["value"] == 0.5
    assert m["strict"]["false_positive_rate"] == {"value": 0.0, "num": 0, "den": 1}
    assert m["three_way"] == {
        "positive": {"high": 1, "low": 0, "abstained": 1},
        "negative": {"high": 0, "low": 1, "abstained": 1},
    }
    assert m["excluding_abstentions"]["confusion"]["tn"] == 1


# --- preserved live baseline (offline) -------------------------------------------------------

needs_baseline = pytest.mark.skipif(not live.available(), reason="no preserved live baseline")


def test_baseline_hash_accepts_git_line_endings_but_detects_json_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live, "BASELINE", tmp_path)
    file = tmp_path / "run.json"
    content = b'{\r\n  "value": 1\r\n}\r\n'
    checksum = hashlib.sha256(content).hexdigest()
    (tmp_path / "MANIFEST.json").write_text(
        json.dumps({"files": {file.name: {"sha256": checksum}}}), encoding="utf-8"
    )
    file.write_bytes(content)
    assert live.baseline_integrity()["intact"]
    file.write_bytes(content.replace(b"\r\n", b"\n"))
    assert live.baseline_integrity()["intact"]
    file.write_bytes(content.replace(b"1", b"2"))
    assert live.baseline_integrity()["hash_mismatches"] == [file.name]


@needs_baseline
def test_live_baseline_is_intact_and_never_rewritten() -> None:
    assert live.baseline_integrity()["intact"]
    m = live.manifest()
    assert m["configuration"] == {
        "GEMINI_MODEL": "gemini-4-hydrogen",
        "AI_TIMEOUT_SECONDS": "30",
        "AI_MAX_RETRIES": "0",
    }


@needs_baseline
def test_provider_failures_are_classified_from_recorded_status() -> None:
    d = live.provider_diagnosis()
    assert d["calls"] == 6
    assert d["success_rate"] == {"value": 0.1667, "num": 1, "den": 6}
    assert d["categories"] == {"provider_unavailable_503": 5, "success": 1}
    assert all(r["latency_ms"] < 30_000 for r in d["rows"])  # no client timeout
    left = [
        g for g in d["same_input_outcomes"].values() if g["attachment"] == "damage-left-side.svg"
    ]
    assert left[0]["calls"] == 3
    assert left[0]["succeeded"] == 1


@needs_baseline
def test_classify_distinguishes_every_failure_kind() -> None:
    assert live.classify("rate_limit_exceeded", 429, "") == "quota_or_rate_limit_429"
    assert (
        live.classify("rate_limit_exceeded", None, "request not sent") == "budget_refused_not_sent"
    )
    assert live.classify("extraction_failed", 400, "") == "request_or_schema_rejected_400"
    assert live.classify("provider_unavailable", None, "request timed out after 30s") == "timeout"
    assert live.classify("schema_invalid", None, "") == "invalid_model_output"
    assert (
        live.classify("success", 200, "att-1: vision output rejected: x")
        == "local_semantic_validation_failure"
    )


@needs_baseline
def test_replay_changes_classification_only_and_explains_syn001() -> None:
    report = live.evaluate()
    assert report["replay"]["new_external_requests"] == 0
    assert report["replay"]["decision_changes"] == 0
    assert report["replay"]["classification_changes"] == ["CLM-SYN-004"]
    acc = report["accounting"]
    assert acc["official_decision_conformity"]["num"] == 3
    assert acc["live_execution"]["not_required"] == ["CLM-SYN-004"]
    assert acc["live_execution"]["live_complete"] == ["CLM-SYN-001"]
    assert acc["fully_successful_live_multimodal"] == {"value": 0.25, "num": 1, "den": 4}
    assert acc["tokens"]["total_tokens"] == 4603
    s = report["syn001"]
    vis = {f["rule_id"]: f for f in s["visual_findings"]["live"]}
    assert vis["VIS-001"]["outcome"] == "ambiguous"
    assert vis["VIS-001"]["blocking"]
    assert not vis["VIS-001"]["fraud_eligible"]
    assert vis["VIS-001"]["details"]["orientation_resolved"] is False
    assert s["clauses"]["live"]["C-05"] == "not_applicable"
    assert s["clauses"]["deterministic"]["C-05"] == "applicable"
    assert s["l3"] == {"status": "l3_validated", "issues": []}
    assert s["decisions"]["deterministic"]["eligible_amount_eur"] == 1550.0


@needs_baseline
def test_genuine_vision_is_scored_on_both_runs_of_the_same_drawing() -> None:
    v = vision_live()
    assert v["samples"] == 2
    assert v["distinct_images"] == 1
    assert v["per_field"]["damage_presence"]["num"] == 2
    assert v["per_field"]["side"]["num"] == 0
    assert v["per_field"]["front_rear_position"]["num"] == 0
    assert v["repeatability"]["same_part"]
    assert v["repeatability"]["same_view"]


# --- frozen visual controls ------------------------------------------------------------------


def test_visual_controls_are_frozen() -> None:
    spec = json.loads(visual_controls.SPEC.read_text(encoding="utf-8"))
    assert visual_controls.load_spec() == spec
    assert len(spec["controls"]) == 16


def test_visual_controls_keep_contradictions_and_resolve_corroborated_orientation() -> None:
    out = visual_controls.evaluate()
    rows = {r["id"]: r for r in out["rows"]}
    assert out["orientation_never_fraud_signal"]
    assert out["legitimate_orientation_auto_decided"]["value"] == 1.0
    assert out["contradictions_not_auto_approved"]["value"] == 1.0
    assert rows["NC-05"]["route"] == "human_review"  # the live SYN-001 pattern
    assert rows["NC-06"]["route"] == "automatic"  # same pattern, location corroborated
    assert rows["NC-14"]["route"] == "fraud_review"
    for nc in ("NC-07", "NC-08", "NC-12"):
        assert rows[nc]["coverage"] == "undetermined"
