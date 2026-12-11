"""FastAPI endpoints (TestClient, no server socket, no network)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from vericlaim.api.main import create_app
from vericlaim.decision.blind_judge import RuleBasedBlindJudge
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.runs import RunStore


@pytest.fixture
def client(coordinator: Coordinator, no_external_network: list) -> TestClient:
    return TestClient(create_app(coordinator, RunStore(capacity=8)))


def _analyze(client: TestClient, claim_id: str, mode: str = "deterministic") -> dict:
    r = client.post("/api/claims/analyze", json={"claim_id": claim_id, "mode": mode})
    assert r.status_code == 201, r.text
    return r.json()


def test_health_and_claims_without_labels(client: TestClient) -> None:
    health = client.get("/health").json()
    assert health["status"] == "ok"
    assert health["default_mode"] == "deterministic"
    claims = client.get("/api/claims")
    assert claims.status_code == 200
    ids = {c["claim_id"] for c in claims.json()}
    assert ids == {"CLM-DEMO-001", "CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"}
    text = claims.text
    for label in ("fraud_review", "human_review", "covered", "expected"):
        assert label not in text


def test_analyze_decision_evidence_reasoning_graph_audit(client: TestClient) -> None:
    run = _analyze(client, "CLM-SYN-003")
    assert (run["status"], run["route"], run["fraud_risk"]) == ("decided", "fraud_review", "high")
    assert run["validation_status"] == "l3_validated"
    rid = run["run_id"]
    detail = client.get(f"/api/runs/{rid}").json()
    assert detail["execution"]["requested_mode"] == "deterministic"
    decision = client.get(f"/api/runs/{rid}/decision").json()
    assert decision["decision"]["route"] == "fraud_review"
    assert decision["metadata"]["published"] is True
    evidence = client.get(f"/api/runs/{rid}/evidence").json()
    assert evidence["official_evidence_store"]["claim_id"] == "CLM-SYN-003"
    reasoning = client.get(f"/api/runs/{rid}/reasoning").json()
    assert [c["rule_id"] for c in reasoning["fraud"]["contributions"]] == ["FIN-001", "TMP-001"]
    assert {c["clause_id"] for c in reasoning["clauses"]} == {
        "C-01",
        "C-02",
        "C-03",
        "C-04",
        "C-05",
    }
    graph = client.get(f"/api/runs/{rid}/graph").json()
    ids = {n["id"] for n in graph["nodes"]}
    assert all(e["source"] in ids and e["target"] in ids for e in graph["edges"])
    assert any(e["type"] == "CONTRADICTS" for e in graph["edges"])
    audit = client.get(f"/api/runs/{rid}/audit").json()
    assert audit["snapshot_digest"]
    assert [r["run_id"] for r in client.get("/api/runs").json()] == [rid]


def test_live_decision_with_no_inference_needed(client: TestClient) -> None:
    response = client.post(
        "/api/claims/analyze",
        json={"claim_id": "CLM-SYN-004", "mode": "live", "confirm_live_synthetic": True},
    )
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["marker"] == "LIVE-NO-CALL"
    assert run["live_inference"] is False
    decision = client.get(f"/api/runs/{run['run_id']}/decision").json()
    assert decision["metadata"]["marker"] == "LIVE-NO-CALL"
    assert decision["metadata"]["validation_status"] == "l3_validated"


def test_what_if_and_replay_endpoints(client: TestClient) -> None:
    rid = _analyze(client, "CLM-SYN-002")["run_id"]
    before = client.get(f"/api/runs/{rid}/decision").json()["decision"]
    body = {
        "changes": [
            {
                "kind": "add_repair_estimate",
                "amount": 4200,
                "currency": "EUR",
                "estimate_date": "2026-11-21",
                "parts": ["front_bumper"],
            }
        ]
    }
    w = client.post(f"/api/runs/{rid}/what-if", json=body)
    assert w.status_code == 200
    data = w.json()
    assert data["HYPOTHETICAL_SCENARIO"] is True
    assert data["hypothetical_outcome"]["coverage_decision"] == "covered"
    assert "decision" not in data
    assert client.get(f"/api/runs/{rid}/decision").json()["decision"] == before
    same = client.post(f"/api/runs/{rid}/replay").json()
    assert (same["kind"], same["identical"]) == ("identical_replay", True)
    other = client.post(f"/api/runs/{rid}/replay", json={"high_at_or_above": 0.7}).json()
    assert other["kind"] == "new_scenario"
    assert "rule configuration differs" in other["differences"]
    bad = client.post(f"/api/runs/{rid}/what-if", json={"changes": []})
    assert bad.status_code == 422
    unknown = client.post(
        f"/api/runs/{rid}/what-if",
        json={"changes": [{"kind": "replace_value", "evidence_id": "ev-nope", "value": 1}]},
    )
    assert unknown.status_code == 422


def test_errors_are_structured(client: TestClient) -> None:
    assert client.get("/api/runs/run-000000000000").status_code == 404
    bad_id = client.get("/api/runs/not-a-run/decision")
    assert bad_id.status_code == 422
    assert bad_id.json()["error"]["code"] == "invalid_input"
    unknown = client.post("/api/claims/analyze", json={"claim_id": "CLM-NOPE"})
    assert unknown.status_code == 404
    live = client.post("/api/claims/analyze", json={"claim_id": "CLM-SYN-001", "mode": "live"})
    assert live.status_code == 400
    assert live.json()["error"]["code"] == "live_not_authorized"
    extra = client.post("/api/claims/analyze", json={"claim_id": "CLM-SYN-001", "x": 1})
    assert extra.status_code == 422
    big = client.post(
        "/api/claims/analyze",
        content=b"{" + b" " * 70_000 + b"}",
        headers={"content-type": "application/json"},
    )
    assert big.status_code == 413
    plan = client.get("/api/claims/CLM-SYN-001/live-plan").json()
    assert plan["max_attempts"] >= 1
    assert "key" not in str(plan).lower() or "gemini_configured" in plan


def test_rejected_decision_returns_409_with_diagnostics(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from vericlaim.core.decision import ClaimDecision

    real = RuleBasedBlindJudge.decide

    def corrupt(self, snapshot):  # type: ignore[no-untyped-def]
        d = real(self, snapshot)
        return ClaimDecision.model_validate({**d.model_dump(mode="json"), "confidence": 1.0})

    monkeypatch.setattr(RuleBasedBlindJudge, "decide", corrupt)
    run = _analyze(client, "CLM-SYN-001")
    assert run["status"] == "decision_rejected"
    assert run["coverage_decision"] is None
    r = client.get(f"/api/runs/{run['run_id']}/decision")
    assert r.status_code == 409
    details = r.json()["error"]["details"]
    assert details["format"] == "vericlaim.diagnostic.v1"
    assert details["rejected_candidate"]["REJECTED_NOT_A_DECISION"] is True


def test_openapi_documents_endpoints_without_secrets(client: TestClient) -> None:
    spec = client.get("/openapi.json").json()
    paths = set(spec["paths"])
    assert {
        "/health",
        "/api/claims",
        "/api/claims/analyze",
        "/api/runs/{run_id}",
        "/api/runs/{run_id}/decision",
        "/api/runs/{run_id}/evidence",
        "/api/runs/{run_id}/what-if",
        "/api/runs/{run_id}/replay",
    } <= paths
    text = str(spec).lower()
    assert "gemini_api_key" not in text
    assert "secret" not in text
