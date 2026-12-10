from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from evaluation.m3.runner import (
    ablation,
    fixture_handoffs,
    metrics,
    robustness_expectations,
    run_official,
    run_scenarios,
)
from evaluation.m3.scenarios import scenarios

from tests.m3.helpers import official, reason
from vericlaim.core.enums import AnalysisStatus, RelationType
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig, Thresholds
from vericlaim.reasoning.output import official_decision
from vericlaim.reasoning.replay import replay
from vericlaim.reasoning.whatif import AddObservation, AddRepairEstimate, ReplaceValue, what_if

SRC = Path(__file__).resolve().parents[2] / "src" / "vericlaim"


def test_handoff_is_consumed_without_modifying_extraction_output() -> None:
    handoff = official("CLM-SYN-003")
    before = handoff.model_dump_json()
    result = reason(handoff)
    assert handoff.model_dump_json() == before
    original_ids = {e.evidence_id for e in handoff.store.evidences}
    snap_ids = {e.evidence_id for e in result.snapshot.store.evidences}
    assert original_ids <= snap_ids
    assert set(snap_ids - original_ids) == {f"ev-contract-c-0{n}" for n in range(1, 6)}
    assert result.snapshot.store.analysis_status in (
        AnalysisStatus.COMPLETED,
        AnalysisStatus.PARTIAL,
    )


def test_graph_relations_are_valid_meaningful_and_deterministic() -> None:
    first, second = reason(official("CLM-SYN-003")), reason(official("CLM-SYN-003"))
    graph = first.snapshot.store.graph
    assert graph == second.snapshot.store.graph
    kinds = {r.relation_type for r in graph.relations}
    assert {
        RelationType.CONTRADICTS,
        RelationType.GOVERNED_BY,
        RelationType.SUPPORTS,
        RelationType.DERIVED_FROM,
    } <= kinds
    contradictions = {(r.source_id, r.target_id) for r in graph.of_type(RelationType.CONTRADICTS)}
    assert ("ev-pdf-att-2-repair-amount", "ev-form-declared-amount") in contradictions
    assert ("ev-pdf-att-2-estimate-date", "ev-form-incident-date") in contradictions
    ids = {e.evidence_id for e in first.snapshot.store.evidences}
    assert all(
        r.source_id in ids and r.target_id in ids and r.source_id != r.target_id
        for r in graph.relations
    )
    keys = [(r.relation_type, r.source_id, r.target_id) for r in graph.relations]
    assert len(keys) == len(set(keys))


def test_missing_items_are_never_graph_nodes() -> None:
    result = reason(official("CLM-SYN-002"))
    graph = result.snapshot.store.graph
    assert graph.of_type(RelationType.CONTRADICTS) == ()
    m3_missing = [m for m in result.snapshot.store.missing_evidence if m.rule_id]
    assert {m.rule_id for m in m3_missing} >= {"C-03", "FRAUD-DNA"}


def test_official_projection_stays_schema_valid() -> None:
    from vericlaim.evidence.official import official_schema_issues

    for cid in ("CLM-SYN-001", "CLM-SYN-002"):
        store = reason(official(cid)).snapshot.store
        assert official_schema_issues(store.to_official().to_official_dict()) == []


def test_official_style_output() -> None:
    out = official_decision(reason(official("CLM-SYN-001")))
    assert out["decision"] == "covered"
    assert out["eligible_amount_eur"] == 1550.0
    assert {"C-01", "C-05"} <= set(out["citations"])
    assert out["validation_levels"][-1] == "L3_semantic"


def test_replay_is_identical_and_other_config_is_a_new_scenario() -> None:
    result = reason(official("CLM-SYN-003"))
    same = replay(result.snapshot, result.replay, DEFAULT_CONFIG)
    assert (same.kind, same.identical) == ("identical_replay", True)
    other = replay(
        result.snapshot, result.replay, ReasoningConfig(thresholds=Thresholds(high_at_or_above=0.7))
    )
    assert other.kind == "new_scenario"
    assert "rule configuration differs" in other.differences
    assert not other.identical


def test_resolution_advisor_actions_are_specific() -> None:
    actions = {a.action_id: a for a in reason(official("CLM-SYN-002")).recommended_actions}
    assert "act-req-c-03-repair-estimate-with-an-amount" in actions
    assert actions["act-req-c-03-repair-estimate-with-an-amount"].priority == "high"
    fraud = reason(official("CLM-SYN-003")).recommended_actions
    assert any(a.action_id == "act-fraud-review" for a in fraud)
    assert all(a.reason and a.requested_information and a.resolves for a in fraud)
    assert reason(official("CLM-SYN-001")).recommended_actions == ()


def test_what_if_is_isolated_and_labelled() -> None:
    original = reason(official("CLM-SYN-002"))
    digest = original.snapshot.content_digest
    before = original.decision.model_dump_json()
    comparison = what_if(
        original,
        (
            AddRepairEstimate(
                amount=4200, currency="EUR", estimate_date="2026-11-21", parts=("front_bumper",)
            ),
        ),
    )
    assert original.snapshot.content_digest == digest
    assert original.snapshot.verify_digest()
    assert original.decision.model_dump_json() == before
    assert comparison.result.hypothetical is True
    assert comparison.hypothetical["coverage_decision"] == "covered"
    assert "coverage_decision" in comparison.changed_fields
    hyp = [
        e
        for e in comparison.result.snapshot.store.evidences
        if e.evidence_id.startswith("ev-whatif-")
    ]
    assert hyp
    assert all(
        e.attributes["hypothetical"] is True and e.claim.startswith("[HYPOTHETICAL]") for e in hyp
    )
    assert "HYPOTHETICAL" in comparison.result.decision.explanation or comparison.notice


def test_what_if_replace_and_observation() -> None:
    original = reason(official("CLM-SYN-003"))
    comparison = what_if(
        original, (ReplaceValue(evidence_id="ev-form-declared-amount", value=1850),)
    )
    assert comparison.hypothetical["fraud_score"] == 0.3
    assert comparison.hypothetical["route"] == "human_review"
    obs = what_if(
        reason(official("CLM-SYN-001")),
        (
            AddObservation(
                part="left_front_door",
                status="damage_visible",
                damage_type="dent",
                severity="moderate",
            ),
        ),
    )
    assert obs.hypothetical["coverage_decision"] == "covered"


def test_what_if_unknown_evidence_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot replace unknown evidence"):
        what_if(reason(official("CLM-SYN-001")), (ReplaceValue(evidence_id="ev-nope", value=1),))


# --- evaluation --------------------------------------------------------------------------------


def test_official_benchmark_and_mock_fixtures_are_reported_separately() -> None:
    official_rows = [r for r in run_official() if "expected" in r]
    assert metrics(official_rows)["scenario_success"]["num"] == 4
    fixtures = fixture_handoffs()
    assert set(fixtures) == {
        "CLM-DEMO-001",
        "CLM-SYN-001",
        "CLM-SYN-002",
        "CLM-SYN-003",
        "CLM-SYN-004",
    }


def test_robustness_suite_matches_frozen_expectations() -> None:
    expectations = robustness_expectations()
    assert {s.scenario_id for s in scenarios()} == set(expectations)
    rows = run_scenarios()
    wrong = [(r["claim_id"], r["checks"]) for r in rows if not r["all_correct"]]
    assert wrong == []
    m = metrics(rows)
    assert m["fraud"]["confusion"]["fp"] == 0
    assert m["invalid_citation_rate"]["num"] == 0
    assert m["validation_failures"]["unexpected_rejections"] == []
    assert m["validation_failures"]["unexpected_errors"] == []


def test_benchmark_denominators_reconcile() -> None:
    m = metrics(run_scenarios())
    counts = m["counts"]
    assert counts["labelled"] == counts["decision_scenarios"] + counts["pipeline_scenarios"]
    assert (counts["decision_scenarios"], counts["pipeline_scenarios"]) == (28, 3)
    assert sum(counts["status"].values()) == counts["labelled"]
    # Invalid-citation rate is over the 28 engine decisions, not over corrupted candidates.
    assert m["invalid_citation_rate"]["den"] == 28
    expected = {
        (x["claim_id"], x["status"]): x["matched"] for x in m["validation_failures"]["expected"]
    }
    assert expected == {
        ("RB-29", "rejected"): True,
        ("RB-30", "error"): True,
        ("RB-31", "rejected"): True,
    }
    assert m["validation_failures"]["rejected_by_level"] == {
        "L1_structural": 0,
        "L2_referential": 1,
        "L3_semantic": 1,
    }
    cov = m["coverage_confusion"]
    assert sum(cov["expected_counts"].values()) == 28
    assert sum(sum(row.values()) for row in cov["matrix"].values()) == 28


def test_committed_benchmark_artifact_is_reproducible() -> None:
    from evaluation.m3.runner import compact, evaluate

    path = Path(__file__).resolve().parents[2] / "results" / "m3" / "benchmark.json"
    committed = json.loads(path.read_text(encoding="utf-8"))
    regenerated = json.loads(json.dumps(compact(evaluate()), sort_keys=True))
    assert regenerated == committed, "regenerate with: uv run python scripts/m3_evaluate.py"
    text = path.read_text(encoding="utf-8")
    assert "Users" not in text
    assert ":\\\\" not in text


def test_hierarchical_matching_beats_naive_matching() -> None:
    result = ablation()
    naive, hier = result["exact"], result["hierarchical"]
    assert hier["false_contradictions"]["num"] < naive["false_contradictions"]["num"]
    assert (
        hier["detected_material_contradictions"]["num"]
        == hier["detected_material_contradictions"]["den"]
    )


def test_m3_makes_no_network_call(no_network: None) -> None:
    for cid in ("CLM-SYN-001", "CLM-SYN-003"):
        assert reason(official(cid)).status == "decided"


# --- static guarantees --------------------------------------------------------------------------

M3_PACKAGES = ("reasoning", "retrieval", "consistency", "fraud", "decision", "trust")


def _strings_and_imports(path: Path) -> tuple[list[str], list[str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    strings = [
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    imports = [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    imports += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    return strings, imports


def test_reasoning_code_never_reads_labels_or_calls_providers() -> None:
    for package in M3_PACKAGES:
        for path in (SRC / package).glob("*.py"):
            strings, imports = _strings_and_imports(path)
            text = " ".join(strings)
            assert "expected-results" not in text, path
            assert "expected_results" not in text, path
            assert "expected-evidence-store" not in text, path
            assert not [
                m
                for m in imports
                if m.startswith(("vericlaim.providers.gemini", "google", "evaluation"))
            ], path


def test_reasoning_code_has_no_claim_specific_logic() -> None:
    for package in M3_PACKAGES:
        for path in (SRC / package).glob("*.py"):
            strings, _ = _strings_and_imports(path)
            assert not [s for s in strings if "CLM-" in s or "RB-" in s], path


def test_judge_module_never_touches_files_or_network() -> None:
    _, imports = _strings_and_imports(SRC / "decision" / "blind_judge.py")
    assert not [m for m in imports if m in ("pathlib", "os", "socket", "urllib", "httpx")]


def test_frozen_expectations_flag() -> None:
    data = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "evaluation"
            / "m3"
            / "robustness_expectations.json"
        ).read_text(encoding="utf-8")
    )
    assert data["frozen"] is True
    assert "Developer-authored" in data["_provenance"]
