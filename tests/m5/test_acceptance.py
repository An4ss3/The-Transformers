"""M5.1 functional acceptance suite (AT-01..AT-17). Offline, no Gemini request.

Run alone with:  uv run pytest -p no:cacheprovider -m acceptance
Every test name starts with its acceptance identifier (test_atNN_...). Business values
are recomputed here from the contract and the source files, not copied from the engine.
"""

from __future__ import annotations

import json
import re
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from tests.m3.helpers import base_collision, reason
from tests.m4.conftest import FakeLiveProvider
from vericlaim.api.main import create_app
from vericlaim.core.decision import ClaimDecision
from vericlaim.decision.blind_judge import RuleBasedBlindJudge
from vericlaim.evidence.official import official_schema_issues
from vericlaim.pipeline import exports, views
from vericlaim.pipeline.actions import run_replay, run_what_if
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import AnalysisRequest, AnalysisRun, RunMode, RunStatus
from vericlaim.pipeline.runs import RunStore
from vericlaim.pipeline.uploads import UploadError, analyze_upload
from vericlaim.providers.gemini import GeminiProvider
from vericlaim.reasoning.config import Thresholds
from vericlaim.reasoning.whatif import AddRepairEstimate, ReplaceValue
from vericlaim.retrieval.contract import load_contract, parse_contract

pytestmark = pytest.mark.acceptance
APP = str(REPO_ROOT / "app" / "main.py")
ESTIMATE = (REPO_ROOT / "data" / "sample-claim" / "repair-estimate.txt").read_text("utf-8")
POLICIES = {
    p["policy_id"]: p
    for p in json.loads((REPO_ROOT / "data/synthetic-dataset/policies.json").read_text("utf-8"))
}
CLAIMS = {
    c["claim_id"]: c
    for c in json.loads((REPO_ROOT / "data/synthetic-dataset/claims.json").read_text("utf-8"))
}


def _run(
    coordinator: Coordinator, claim_id: str, mode: RunMode = RunMode.DETERMINISTIC
) -> AnalysisRun:
    return coordinator.analyze(AnalysisRequest(claim_id=claim_id, mode=mode))


def _clauses(run: AnalysisRun) -> set[str]:
    d = run.reasoning.decision
    by_id = {e.evidence_id: e for e in run.reasoning.snapshot.store.evidences}
    return {by_id[c].clause_id for c in d.citations if c in by_id and by_id[c].clause_id}


def _ids(run: AnalysisRun) -> set[str]:
    return {e.evidence_id for e in run.reasoning.snapshot.store.evidences}


def _field(run: AnalysisRun, field: str) -> object:
    return next(
        (e.attributes or {}).get("value")
        for e in run.reasoning.snapshot.store.evidences
        if (e.attributes or {}).get("field") == field
    )


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, no_external_network: list) -> AppTest:
    monkeypatch.setenv("VERICLAIM_IGNORE_DOTENV", "1")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    return at


def _analyze_ui(at: AppTest, claim_id: str, mode: RunMode = RunMode.DETERMINISTIC) -> AnalysisRun:
    at.selectbox(key="claim_select").select(claim_id)
    at.radio(key="official_mode").set_value(mode)
    at.run()
    at.button(key="analyze_official").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at.session_state["runs"].get(at.session_state["active_run_id"])


def _metric(at: AppTest, label: str) -> list[str]:
    return [m.value for m in at.metric if m.label == label]


# --- AT-01..AT-05: official claims ------------------------------------------------------------


def test_at01_legitimate_covered_claim(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-001")
    d = run.reasoning.decision
    # Independent recomputation from the source files and C-05.
    declared = Decimal(str(CLAIMS["CLM-SYN-001"]["estimated_amount_eur"]))
    supported = Decimal(re.search(r"Montant total TTC: (\d+) EUR", ESTIMATE)[1])
    deductible = Decimal(str(POLICIES["POL-SYN-AUTO-001"]["deductible_eur"]))
    assert (declared, supported, deductible) == (Decimal(1850), Decimal(1850), Decimal(300))
    assert Decimal(str(d.eligible_amount_eur)) == min(declared, supported) - deductible == 1550
    assert (d.coverage_decision.value, d.route.value, d.fraud_risk.value) == (
        "covered",
        "automatic",
        "low",
    )
    assert d.fraud_score == 0.0
    assert _field(run, "declared_amount") == 1850.0
    assert _field(run, "repair_amount") == 1850.0
    assert _field(run, "policy_deductible") == 300.0
    assert {"C-01", "C-05"} <= _clauses(run)
    assert run.reasoning.l3_validated
    ui = _analyze_ui(app, "CLM-SYN-001")
    assert ui.reasoning.decision.eligible_amount_eur == 1550.0
    assert _metric(app, "Eligible amount") == ["1,550.00 EUR"]
    assert _metric(app, "Declared amount") == ["1,850.00 EUR"]
    assert _metric(app, "Documented repair amount") == ["1,850.00 EUR"]
    assert _metric(app, "FraudDNA index")[0] == "0.00"
    assert _metric(app, "L3 semantic") == ["Passed"]


def test_at02_incomplete_claim(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-002")
    d = run.reasoning.decision
    assert (d.coverage_decision.value, d.route.value, d.fraud_risk.value) == (
        "undetermined",
        "human_review",
        "unknown",
    )
    assert d.fraud_score is None
    assert "C-03" in _clauses(run)
    assert any("repair estimate" in m.description for m in run.missing_evidence)
    assert run.reasoning.l3_validated
    advice = " ".join(a.requested_information for a in run.reasoning.recommended_actions).lower()
    assert "estimate" in advice
    _analyze_ui(app, "CLM-SYN-002")
    assert set(_metric(app, "FraudDNA index")) == {"Unknown"}


def test_at03_material_fraud_indicators(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-003")
    d = run.reasoning.decision
    assert (d.coverage_decision.value, d.route.value, d.fraud_risk.value) == (
        "undetermined",
        "fraud_review",
        "high",
    )
    assert d.fraud_score == 0.65
    assert {"C-01", "C-04"} <= _clauses(run)
    fin = run.reasoning.analysis.crosscheck.get("FIN-001")
    assert Decimal(fin.details["declared"]) - Decimal(fin.details["documented"]) == 7950
    assert (Decimal(fin.details["declared"]), Decimal(fin.details["documented"])) == (9800, 1850)
    contributions = {
        c.rule_id: c.weight for c in run.reasoning.analysis.fraud_breakdown.contributions
    }
    assert contributions == {"FIN-001": 0.35, "TMP-001": 0.30}
    ids = _ids(run)
    for c in run.reasoning.analysis.fraud_breakdown.contributions:
        assert c.evidence_ids
        assert set(c.evidence_ids) <= ids
    assert "not proof" in d.explanation
    assert run.reasoning.l3_validated
    _analyze_ui(app, "CLM-SYN-003")
    assert any("not a finding of fraud" in i.value for i in app.info)


def test_at04_contractual_exclusion(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-004")
    d = run.reasoning.decision
    assert (d.coverage_decision.value, d.route.value, d.fraud_risk.value) == (
        "not_covered",
        "automatic",
        "low",
    )
    assert d.fraud_score == 0.15
    assert d.eligible_amount_eur is None
    assert "C-02" in _clauses(run)
    assert "C-04" not in _clauses(run)
    assert run.reasoning.l3_validated
    _analyze_ui(app, "CLM-SYN-004")
    assert _metric(app, "Eligible amount") == ["-"]
    assert not any("not a finding of fraud" in i.value for i in app.info)


def test_at05_official_sample_claim(coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-DEMO-001")
    assert run.status in (RunStatus.DECIDED, RunStatus.DECISION_REJECTED)
    assert official_schema_issues(exports.evidence_store_output(run)) == []
    gaps = [m.description for m in run.missing_evidence]
    assert any("not_observed" in g for g in gaps)
    assert run.published == (exports.decision_output(run) is not None)
    labels = json.loads(
        (REPO_ROOT / "data/synthetic-dataset/expected-results.json").read_text("utf-8")
    )
    assert "CLM-DEMO-001" not in {e["claim_id"] for e in labels}


# --- AT-06..AT-10: explorer, graph, FraudDNA, contract, grounding ---------------------------


def test_at06_evidence_explorer(app: AppTest, coordinator: Coordinator) -> None:
    run = _analyze_ui(app, "CLM-SYN-001", RunMode.SIMULATION)
    runs_before = len(app.session_state["runs"])
    table = app.dataframe[0].value
    store_ids = _ids(run)
    assert set(table["evidence_id"]) == store_ids
    rows = {r["evidence_id"]: r for r in views.evidence_rows(run)}
    assert rows["ev-pdf-att-2-repair-amount"]["value"] == 1850.0
    assert rows["ev-form-incident-date"]["value"] == "2026-11-17"
    assert rows["ev-pdf-att-2-repair-amount"]["source_ref"].endswith("repair-estimate.txt#line=5")
    assert all(rows[i]["provenance"] for i in rows if not i.startswith("ev-contract"))
    images = [r for r in rows.values() if r["source_type"] == "image"]
    assert images
    assert all(r["simulated"] for r in images)
    assert set(table[table["source"] == "image"]["provenance"]) == {"simulated"}
    unseen = rows["ev-image-att-1-obs-front-bumper"]
    assert unseen["value"] == "region_not_visible"
    app.multiselect(key="ev_src").select("pdf")
    app.run()
    assert set(app.dataframe[0].value["source"]) == {"pdf"}
    app.selectbox(key="ev_inspect").select("ev-pdf-att-2-repair-amount")
    app.run()
    assert not app.exception
    assert len(app.session_state["runs"]) == runs_before


def test_at07_evidence_graph(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-003")
    g = views.graph_view(run)
    ids = _ids(run)
    nodes = {n["id"] for n in g["nodes"]}
    assert nodes <= ids
    assert all(e["source"] in nodes and e["target"] in nodes for e in g["edges"])
    real = {r.relation_id for r in run.reasoning.graph.relations}
    assert {e["relation_id"] for e in g["edges"]} == real
    contra = {
        (e["rule_id"], e["source"], e["target"]) for e in g["edges"] if e["type"] == "CONTRADICTS"
    }
    assert ("FIN-001", "ev-pdf-att-2-repair-amount", "ev-form-declared-amount") in contra
    assert ("TMP-001", "ev-pdf-att-2-estimate-date", "ev-form-incident-date") in contra
    empty = coordinator.analyze(AnalysisRequest(claim_id="CLM-NOPE"))
    assert views.graph_view(empty) == {"nodes": [], "edges": []}
    _analyze_ui(app, "CLM-SYN-003")
    app.toggle(key="graph_material").set_value(True)
    app.run()
    edge_tables = [
        df.value
        for df in app.dataframe
        if "type" in df.value.columns and "target" in df.value.columns
    ]
    assert edge_tables
    assert set(edge_tables[0]["type"]) == {"CONTRADICTS"}
    app.multiselect(key="graph_types").set_value(["GOVERNED_BY"])
    app.toggle(key="graph_material").set_value(False)
    app.run()
    edge_tables = [
        df.value
        for df in app.dataframe
        if "type" in df.value.columns and "target" in df.value.columns
    ]
    assert set(edge_tables[0]["type"]) == {"GOVERNED_BY"}


def test_at08_fraud_dna(app: AppTest, coordinator: Coordinator) -> None:
    run = _run(coordinator, "CLM-SYN-003")
    f = views.fraud_view(run)
    weights = run.reasoning.config.weights.model_dump()
    assert f["score"] == run.reasoning.decision.fraud_score == 0.65
    assert all(c["weight"] == weights[c["category"]] for c in f["contributions"])
    assert len({c["category"] for c in f["contributions"]}) == len(f["contributions"])
    ids = _ids(run)
    assert all(set(s["evidence_ids"]) <= ids for s in f["signals"])
    rb19 = reason(
        base_collision("AT08", declared=4800, doc_date="2026-04-01", zones=["rear"])
        .image(
            "att-2",
            "good",
            ["rear_bumper", "front_bumper", "hood"],
            [
                ("rear_bumper", "no_damage_visible", "none", "none"),
                ("front_bumper", "damage_visible", "broken_part", "severe"),
            ],
        )
        .store()
    )
    suppressed = {s.rule_id for s in rb19.analysis.fraud_breakdown.suppressed}
    scored = {c.rule_id for c in rb19.analysis.fraud_breakdown.contributions}
    assert "VIS-002" in suppressed
    assert not suppressed & scored
    intermediate = reason(base_collision("AT08B", declared=2000, doc_amount=1200).store())
    assert intermediate.fraud_concern == "intermediate"
    assert intermediate.decision.fraud_risk.value == "low"
    unknown = _run(coordinator, "CLM-SYN-002")
    assert views.fraud_view(unknown)["score"] is None
    _analyze_ui(app, "CLM-SYN-003")
    assert _metric(app, "FraudDNA index") == ["0.65", "0.65"]
    ui_text = " ".join(p.read_text("utf-8") for p in (REPO_ROOT / "app").rglob("*.py")).lower()
    for m in re.finditer(r"probabilit", ui_text):
        window = ui_text[max(0, m.start() - 40) : m.start()]
        assert "not" in window, window


def test_at09_contract_intelligence(coordinator: Coordinator) -> None:
    contract = load_contract()
    texts = {c.clause_id: c.text for c in contract.clauses}
    run = _run(coordinator, "CLM-SYN-004")
    rows = views.clause_rows(run, contract)
    assert {r["clause_id"] for r in rows} == set(texts)
    assert all(r["text"] == texts[r["clause_id"]] for r in rows)
    assert sorted(r["retrieval_rank"] for r in rows) == list(range(1, len(rows) + 1))
    assert all(isinstance(r["retrieval_score"], float) for r in rows)
    c02 = next(r for r in rows if r["clause_id"] == "C-02")
    assert c02["applicability"] == "exclusion"
    assert c02["cited_by_decision"]
    applied = {r["clause_id"] for r in rows if r["cited_by_decision"]}
    assert applied == _clauses(run)
    # Retrieval relevance is not applicability: some clauses are retrieved but not applied.
    assert any(not r["cited_by_decision"] for r in rows)
    assert len({r["applicability"] for r in rows}) > 1
    store_clauses = {e.clause_id for e in run.reasoning.snapshot.store.evidences if e.clause_id}
    assert _clauses(run) <= store_clauses


def test_at10_visual_grounding(coordinator: Coordinator) -> None:
    sys.path.insert(0, str(REPO_ROOT / "app"))
    try:
        from vc_workspace.evidence import _overlay
    finally:
        sys.path.remove(str(REPO_ROOT / "app"))
    run = _run(coordinator, "CLM-SYN-001", RunMode.SIMULATION)
    preview = run.images[0]
    assert preview.labels_removed
    assert preview.original_png is not None
    assert preview.original_png != preview.inference_png
    obs = [r for r in views.evidence_rows(run) if r["field"] == "damage_observation"]
    boxes = [r for r in obs if r["bbox"]]
    assert len(boxes) == 1  # only the damaged door has a box; none is invented
    box = boxes[0]["bbox"]
    assert 0 <= box["x_min"] < box["x_max"] <= 1
    assert 0 <= box["y_min"] < box["y_max"] <= 1
    assert tuple(boxes[0]["model_input_size"]) == (preview.width, preview.height)
    fig = _overlay(preview, obs)
    rect = fig.layout.shapes[0]
    assert len(fig.layout.shapes) == 1
    assert rect.x0 == pytest.approx(box["x_min"] * preview.width)
    assert rect.y1 == pytest.approx(box["y_max"] * preview.height)
    det = _run(coordinator, "CLM-SYN-001")
    no_obs = [r for r in views.evidence_rows(det) if r["field"] == "damage_observation"]
    assert no_obs == []
    assert len(_overlay(det.images[0], no_obs).layout.shapes) == 0
    files = [
        (
            "damage-left-side.svg",
            (REPO_ROOT / "data/sample-claim/damage-left-side.svg").read_bytes(),
        ),
        ("estimate.txt", ESTIMATE.encode()),
    ]
    claim = dict(CLAIMS["CLM-SYN-001"], claim_id="CLM-AT10", attachments=[n for n, _ in files])
    up = analyze_upload(
        coordinator, "claim.json", json.dumps(claim).encode(), files, mode=RunMode.SIMULATION
    )
    assert up.images[0].inference_png.startswith(b"\x89PNG")


# --- AT-11..AT-14: advisor, what-if, replay, exports -----------------------------------------


def test_at11_resolution_advisor(coordinator: Coordinator) -> None:
    syn2 = _run(coordinator, "CLM-SYN-002").reasoning.recommended_actions
    assert any(
        a.related_rule == "C-03" and "estimate" in a.requested_information.lower() for a in syn2
    )
    run3 = _run(coordinator, "CLM-SYN-003")
    rules = {a.related_rule for a in run3.reasoning.recommended_actions}
    assert {"FIN-001", "TMP-001"} <= rules
    ids = _ids(run3)
    assert all(set(a.related_evidence_ids) <= ids for a in run3.reasoning.recommended_actions)
    assert any(a.related_evidence_ids for a in run3.reasoning.recommended_actions)


def test_at12_what_if_lab(coordinator: Coordinator, no_external_network: list) -> None:
    contract = coordinator.contract
    run = _run(coordinator, "CLM-SYN-003")
    digest = run.reasoning.snapshot.content_digest
    original = run.reasoning.decision.model_dump_json()
    cmp = run_what_if(
        run, (ReplaceValue(evidence_id="ev-form-declared-amount", value=1850),), contract
    )
    assert (cmp.original["fraud_score"], cmp.hypothetical["fraud_score"]) == (0.65, 0.3)
    assert (cmp.original["route"], cmp.hypothetical["route"]) == ("fraud_review", "human_review")
    assert cmp.removed_material_findings == ("FIN-001",)
    assert cmp.result.analysis.crosscheck.get("TMP-001").outcome.value == "contradictory"
    assert run.reasoning.snapshot.content_digest == digest == cmp.original_snapshot_digest
    assert run.reasoning.decision.model_dump_json() == original
    assert cmp.result.hypothetical
    assert cmp.result.decision.explanation.startswith("[HYPOTHETICAL SCENARIO")
    hypothetical_run = run.model_copy(update={"reasoning": cmp.result})
    assert exports.decision_output(hypothetical_run) is None
    assert "decision" not in exports.whatif_output(run, cmp)
    syn2 = _run(coordinator, "CLM-SYN-002")
    amount_only = run_what_if(syn2, (AddRepairEstimate(amount=4200),), contract)
    hyp = [
        e
        for e in amount_only.result.snapshot.store.evidences
        if e.evidence_id.startswith("ev-whatif-")
    ]
    assert [e.attributes["field"] for e in hyp] == ["repair_amount"]
    assert "currency" not in hyp[0].attributes
    assert amount_only.hypothetical["route"] != "automatic"
    sim = _run(coordinator, "CLM-SYN-002", RunMode.SIMULATION)
    assert sim.reasoning.analysis.crosscheck.get("VIS-002").outcome.value == "contradictory"
    full = AddRepairEstimate(
        amount=4200, currency="EUR", estimate_date="2026-11-21", parts=("front_bumper",)
    )
    kept = run_what_if(sim, (full,), contract)
    assert kept.result.analysis.crosscheck.get("VIS-002").outcome.value == "contradictory"
    assert kept.hypothetical["route"] != "automatic"


def test_at13_decision_replay(coordinator: Coordinator, no_external_network: list) -> None:
    run = _run(coordinator, "CLM-SYN-003")
    same = run_replay(run, coordinator.contract)
    assert (same.kind, same.identical, same.differences) == ("identical_replay", True, ())
    assert same.decision_digest == run.reasoning.replay.decision_digest
    other_cfg = run.reasoning.config.model_copy(
        update={"thresholds": Thresholds(high_at_or_above=0.7)}
    )
    changed = run_replay(run, coordinator.contract, other_cfg)
    assert changed.kind == "new_scenario"
    assert "rule configuration differs" in changed.differences
    altered = parse_contract(
        "## Clause C-01 - Collision\n\nAltered.\n", source_ref=coordinator.contract.source_ref
    )
    assert "contract file differs" in run_replay(run, altered).differences


def test_at14_exports(coordinator: Coordinator, monkeypatch: pytest.MonkeyPatch) -> None:
    forbidden = [
        str(REPO_ROOT),
        str(REPO_ROOT).replace("\\", "/"),
        str(Path.home()),
        json.dumps(str(Path.home()))[1:-1],
    ]
    for claim_id in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004", "CLM-DEMO-001"):
        for mode in (RunMode.DETERMINISTIC, RunMode.SIMULATION):
            run = _run(coordinator, claim_id, mode)
            store = exports.evidence_store_output(run)
            assert official_schema_issues(store) == []
            decision = exports.decision_output(run)
            assert tuple(decision) == exports.DECISION_KEYS
            valid = {e["evidence_id"] for e in store["evidences"]} | {
                "C-01",
                "C-02",
                "C-03",
                "C-04",
                "C-05",
            }
            assert set(decision["citations"]) <= valid
            if decision["fraud_risk"] == "unknown":
                assert decision["fraud_score"] is None
            marker = "SIMULATED" if mode is RunMode.SIMULATION else "DETERMINISTIC"
            for kind in ("decision", "evidence-store", "analysis", "audit", "graph"):
                assert f"_{marker}_" in exports.filename(run, kind)
            blobs = [
                decision,
                store,
                exports.analysis_output(run),
                exports.audit_output(run),
                exports.graph_output(run),
            ]
            text = json.dumps(blobs)
            assert not any(f in text for f in forbidden)
            assert exports.analysis_output(run)["simulated"] is (mode is RunMode.SIMULATION)
    committed = json.loads((REPO_ROOT / "results" / "example-decision.json").read_text("utf-8"))
    assert exports.decision_output(_run(coordinator, "CLM-SYN-001")) == committed
    real = RuleBasedBlindJudge.decide

    def corrupt(self, snapshot):  # type: ignore[no-untyped-def]
        d = real(self, snapshot)
        return ClaimDecision.model_validate(
            {**d.model_dump(mode="json"), "eligible_amount_eur": 1.0}
        )

    monkeypatch.setattr(RuleBasedBlindJudge, "decide", corrupt)
    rejected = _run(coordinator, "CLM-SYN-001")
    assert rejected.status is RunStatus.DECISION_REJECTED
    assert exports.decision_output(rejected) is None
    assert exports.diagnostic_output(rejected)["rejected_candidate"]["REJECTED_NOT_A_DECISION"]


# --- AT-15..AT-17: import, API, session and quota -------------------------------------------


def test_at15_custom_claim_import(coordinator: Coordinator, no_external_network: list) -> None:
    estimate = (
        "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION\nReference: IMP-777\n"
        "Zone: pare-chocs arriere\nMontant total TTC: 2240 EUR\nDate du devis: 2026-06-04\n"
    )
    claim = {
        "claim_id": "CLM-IMPORT-777",
        "policy_id": "POL-SYN-AUTO-002",
        "incident": {
            "date": "2026-06-03",
            "type": "collision",
            "description": "Choc arriere en ville.",
        },
        "estimated_amount_eur": 2240,
        "attachments": ["devis-imp-777.txt"],
        "reported_by": "policyholder",
    }
    run = analyze_upload(
        coordinator,
        "claim.json",
        json.dumps(claim).encode(),
        [("devis-imp-777.txt", estimate.encode())],
        mode=RunMode.DETERMINISTIC,
    )
    d = run.reasoning.decision
    assert run.published
    assert (d.coverage_decision.value, d.route.value) == ("covered", "automatic")
    assert d.eligible_amount_eur == 2240 - POLICIES["POL-SYN-AUTO-002"]["deductible_eur"]
    assert official_schema_issues(exports.evidence_store_output(run)) == []
    incomplete = analyze_upload(
        coordinator,
        "claim.json",
        json.dumps({**claim, "attachments": []}).encode(),
        [],
        mode=RunMode.DETERMINISTIC,
    )
    assert incomplete.reasoning.decision.route.value == "human_review"
    with pytest.raises(UploadError):
        analyze_upload(coordinator, "claim.json", b"{broken", [], mode=RunMode.DETERMINISTIC)
    with pytest.raises(UploadError):
        analyze_upload(
            coordinator,
            "claim.json",
            json.dumps(claim).encode(),
            [("../x.txt", b"x")],
            mode=RunMode.DETERMINISTIC,
        )
    bad = analyze_upload(
        coordinator, "claim.json", b'{"not": "a claim"}', [], mode=RunMode.DETERMINISTIC
    )
    assert bad.status is RunStatus.INVALID_INPUT


def test_at16_api_acceptance(
    coordinator: Coordinator, monkeypatch: pytest.MonkeyPatch, no_external_network: list
) -> None:
    client = TestClient(create_app(coordinator, RunStore(capacity=8)))
    assert client.get("/health").json()["status"] == "ok"
    assert len(client.get("/api/claims").json()) == 5
    run = client.post("/api/claims/analyze", json={"claim_id": "CLM-SYN-003"}).json()
    rid = run["run_id"]
    assert client.get(f"/api/runs/{rid}").status_code == 200
    assert (
        client.get(f"/api/runs/{rid}/evidence").json()["official_evidence_store"]["claim_id"]
        == "CLM-SYN-003"
    )
    assert client.get(f"/api/runs/{rid}/decision").json()["decision"]["route"] == "fraud_review"
    assert client.get(f"/api/runs/{rid}/reasoning").json()["fraud"]["score"] == 0.65
    assert client.get(f"/api/runs/{rid}/graph").json()["edges"]
    assert client.get(f"/api/runs/{rid}/audit").json()["snapshot_digest"]
    body = {
        "changes": [
            {"kind": "replace_value", "evidence_id": "ev-form-declared-amount", "value": 1850}
        ]
    }
    assert (
        client.post(f"/api/runs/{rid}/what-if", json=body).json()["HYPOTHETICAL_SCENARIO"] is True
    )
    assert client.post(f"/api/runs/{rid}/replay").json()["identical"] is True
    assert (
        client.post("/api/claims/analyze", json={"claim_id": "CLM-SYN-001", "bogus": 1}).json()[
            "error"
        ]["code"]
        == "invalid_input"
    )
    assert client.get("/api/runs/run-000000000000").status_code == 404
    assert client.get("/api/runs/bad-id").status_code == 422
    assert (
        client.post(
            "/api/claims/analyze", json={"claim_id": "CLM-SYN-001", "mode": "live"}
        ).status_code
        == 400
    )
    real = RuleBasedBlindJudge.decide
    monkeypatch.setattr(
        RuleBasedBlindJudge,
        "decide",
        lambda self, s: ClaimDecision.model_validate(
            {**real(self, s).model_dump(mode="json"), "confidence": 1.0}
        ),
    )
    bad = client.post("/api/claims/analyze", json={"claim_id": "CLM-SYN-001"}).json()
    assert client.get(f"/api/runs/{bad['run_id']}/decision").status_code == 409


def test_at17_session_and_quota(monkeypatch: pytest.MonkeyPatch, no_external_network: list) -> None:
    provider = FakeLiveProvider()
    monkeypatch.setattr(GeminiProvider, "from_settings", classmethod(lambda _c, _s: provider))
    monkeypatch.setenv("VERICLAIM_IGNORE_DOTENV", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "fake-acceptance-value")
    monkeypatch.setenv("GEMINI_MODEL", "fake-live-model")
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    at.selectbox(key="claim_select").select("CLM-SYN-001")
    at.radio(key="official_mode").set_value(RunMode.LIVE)
    at.run()
    at.checkbox(key="official_confirm_live").check()
    at.run()
    assert provider.calls == []
    at.button(key="analyze_official").click()
    at.run()
    calls = len(provider.calls)
    assert calls == 1
    rid = at.session_state["active_run_id"]
    actions = [
        lambda: at.run(),  # rerender / tab switch (all tabs render on every run)
        lambda: at.selectbox(key="claim_select").select("CLM-SYN-004"),
        lambda: at.multiselect(key="ev_src").select("pdf"),  # Evidence Explorer
        lambda: at.toggle(key="graph_material").set_value(True),  # EvidenceGraph
        lambda: at.button(key=f"replay_{rid}").click(),  # Decision Replay
        lambda: at.radio(key=f"wi_kind_{rid}").set_value("Replace a recorded value"),
        lambda: at.radio(key="nav").set_value("Evaluation Center"),
    ]
    for act in actions:
        act()
        at.run()
        assert not at.exception
    assert len(provider.calls) == calls
    # Downloads are served by the browser from data already computed; the export functions
    # make no provider call (checked here because AppTest cannot click a download).
    run = at.session_state["runs"].get(rid)
    for fn in (exports.decision_output, exports.analysis_output, exports.audit_output):
        fn(run)
    assert len(provider.calls) == calls
