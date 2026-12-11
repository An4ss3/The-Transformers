"""Multipart, render provenance, and assistant action boundaries through the public API."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from tests.m4.conftest import configured_settings, offline_settings
from vericlaim.api.main import create_app
from vericlaim.assistant.service import Assistant
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator


def _claim_files():
    rows = json.loads((REPO_ROOT / "data/synthetic-dataset/claims.json").read_text("utf-8"))
    claim = next(row for row in rows if row["claim_id"] == "CLM-SYN-001")
    claim["attachments"] = ["damage.svg", "estimate.txt"]
    sample = REPO_ROOT / "data/sample-claim"
    return [
        ("claim", ("claim.json", json.dumps(claim).encode(), "application/json")),
        (
            "attachments",
            ("damage.svg", (sample / "damage-left-side.svg").read_bytes(), "image/svg+xml"),
        ),
        (
            "attachments",
            ("estimate.txt", (sample / "repair-estimate.txt").read_bytes(), "text/plain"),
        ),
    ]


def test_upload_uses_the_pipeline_and_serves_sanitized_preview(no_external_network: list) -> None:
    client = TestClient(create_app(Coordinator(settings_loader=offline_settings)))
    response = client.post("/api/claims/upload", data={"mode": "simulation"}, files=_claim_files())
    assert response.status_code == 201, response.text
    run = response.json()
    assert run["input_origin"] == "upload"
    assert run["eligible_amount_eur"] == 1550
    assert run["validation_status"] == "l3_validated"
    base = f"/api/runs/{run['run_id']}"
    images = client.get(f"{base}/images").json()["images"]
    assert len(images) == 1
    image = images[0]
    assert image["has_original"]
    assert "inference_png" not in image
    for variant in ("inference", "original"):
        preview = client.get(f"{base}/images/{image['attachment_id']}/{variant}")
        assert preview.status_code == 200
        assert preview.headers["content-type"] == "image/png"
        assert preview.headers["cache-control"] == "no-store"
        assert preview.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert client.get(f"{base}/images/missing/inference").status_code == 404
    assert client.get("/api/scenarios/options").json()["parts"]


def test_upload_rejects_invalid_envelopes_without_creating_a_run(no_external_network: list) -> None:
    client = TestClient(create_app(Coordinator(settings_loader=offline_settings)))
    assert client.post("/api/claims/upload", json={}).status_code == 415
    assert (
        client.post("/api/claims/upload", files=[("claim", ("../bad.json", b"{}"))]).status_code
        == 422
    )
    assert (
        client.post("/api/claims/upload", files=_claim_files(), data={"mode": "live"}).status_code
        == 400
    )
    duplicate = [*_claim_files(), ("attachments", ("estimate.txt", b"duplicate"))]
    assert client.post("/api/claims/upload", files=duplicate).status_code == 422
    files = [("claim", ("claim.json", b"x" * (256 * 1024 + 1)))]
    assert client.post("/api/claims/upload", files=files).status_code == 413
    assert client.get("/api/runs").json() == []


def test_assistant_interprets_and_executes_synthetic_commands(no_external_network: list) -> None:
    outputs = iter(
        [
            {"action": "analyze", "claim_id": "CLM-SYN-003"},
            {"action": "what_if_amount", "amount": 1850},
            {"action": "export_decision"},
            {"action": "replay"},
            {
                "action": "answer",
                "answer": "Preuve : ev-form-declared-amount.",
                "citations": ["ev-form-declared-amount"],
            },
            {"action": "answer", "answer": "Preuve : ev-missing.", "citations": ["ev-missing"]},
            {"action": "analyze", "claim_id": "CLM-OUTSIDE"},
            {"action": "analyze", "mode": "live"},
            {"action": "export_decision", "claim_id": "CLM-SYN-001"},
            {"action": "export_decision"},
            {"action": "what_if_amount"},
            {"action": "export_evidence"},
            {"action": "answer", "answer_scope": "general", "answer": "Ouvrez les exports."},
            {"action": "answer", "answer_scope": "dossier", "answer": "Le dossier est couvert."},
        ]
    )

    def configured():
        return configured_settings().model_copy(update={"vericlaim_assistant_enabled": True})

    def generate(_settings, _model, prompt, data):
        assert "Capacités de" in prompt
        context = json.loads(data)
        assert all("claim_id" in item for item in context["catalogue"])
        if context["selected_run"]:
            selected = context["selected_run"]
            assert selected["claim_id"] == "CLM-SYN-003"
            references = {row["id"] for row in selected["evidence"]}
            assert {row["category"] for row in selected["contributions"]} == {
                "financial",
                "temporal",
            }
            for contribution in selected["contributions"]:
                assert set(contribution["evidence_ids"]) <= references
        assert "/home/" not in data
        return json.dumps(next(outputs))

    assistant = Assistant(configured, generate)
    client = TestClient(
        create_app(Coordinator(settings_loader=offline_settings), assistant=assistant)
    )
    assert client.get("/api/assistant").json()["configured"]

    def ask(question, run_id=None, expected=200):
        response = client.post(
            "/api/assistant",
            json={
                "question": question,
                "confirm_synthetic": True,
                "run_id": run_id,
            },
        )
        assert response.status_code == expected, response.text
        return response.json()

    assert client.post("/api/assistant", json={"question": "Analyse un dossier"}).status_code == 400
    analysis = ask("Analyse CLM-SYN-003")["result"]["run"]
    run_id = analysis["run_id"]
    assert analysis["fraud_score"] == 0.65
    assert analysis["input_origin"] == "catalogue"
    comparison = ask("Simule une déclaration à 1850 EUR", run_id)["result"]["outcome"]
    assert comparison["hypothetical_outcome"]["fraud_score"] == 0.30
    assert "FIN-001" in comparison["removed_material_findings"]
    assert "TMP-001" in comparison["remaining_material_findings"]
    decision = ask("Exporte la décision", run_id)["result"]["payload"]
    assert decision["fraud_score"] == 0.65
    assert ask("Rejoue l'analyse", run_id)["result"]["identical"]
    assert ask("Sur quelle preuve ?", run_id)["citations"] == ["ev-form-declared-amount"]
    ask("Sur quelle autre preuve ?", run_id, 502)
    ask("Analyse CLM-OUTSIDE", expected=422)
    ask("Lance Gemini pour la vision", expected=502)
    ask("Exporte CLM-SYN-001", run_id, expected=502)
    ask("Exporte la décision de clm-syn-001.", run_id, expected=422)
    ask("Change le montant déclaré", run_id, expected=502)
    assert ask("Exporte les preuves", run_id)["result"]["kind"] == "download"
    assert ask("Comment exporter ?", run_id)["result"] is None
    ask("Pourquoi la couverture ?", run_id, expected=502)
    assert len(client.get("/api/runs").json()) == 1


def test_assistant_rejects_imported_context_before_using_model(no_external_network: list) -> None:
    def forbidden(*args):
        raise AssertionError("assistant must not receive uploaded content")

    assistant = Assistant(settings_loader=offline_settings, generate=forbidden)
    client = TestClient(
        create_app(Coordinator(settings_loader=offline_settings), assistant=assistant)
    )
    imported = client.post("/api/claims/upload", files=_claim_files()).json()
    assert imported["input_origin"] == "upload"
    response = client.post(
        "/api/assistant",
        json={
            "question": "Explique ce fichier",
            "run_id": imported["run_id"],
            "confirm_synthetic": True,
        },
    )
    assert response.status_code == 409
    assert client.get("/api/assistant").json() == {
        "configured": False,
        "model": None,
        "provider": "gemini",
    }
