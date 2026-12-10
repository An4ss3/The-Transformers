from __future__ import annotations

from pathlib import Path

from tests.m2.helpers import official_contexts, policy_register, write_claim
from vericlaim.agents.form import FormAgent
from vericlaim.agents.vocabulary import evidence_field, evidence_value, find_evidence
from vericlaim.core.agent_result import AgentResult
from vericlaim.core.enums import AgentStatus, ErrorCode
from vericlaim.core.evidence import application_evidence_issues


def _by_id(result: AgentResult) -> dict:
    return {e.evidence_id: e for e in result.evidences}


def test_form_evidence_for_sample_claim() -> None:
    ctx = official_contexts()["CLM-DEMO-001"]
    result = FormAgent(ctx).run(ctx.claim)
    assert result.status is AgentStatus.SUCCESS
    ev = _by_id(result)
    date = ev["ev-form-incident-date"]
    assert evidence_value(date) == "2026-11-17"
    assert date.attributes["value_type"] == "date"
    assert date.source_ref == "data/sample-claim/claim.json#/incident/date"
    assert date.attributes["provenance"]["extraction_method"] == "form_field"
    assert date.attributes["provenance"]["extracted_value"] == "2026-11-17"
    amount = ev["ev-form-declared-amount"]
    assert (evidence_value(amount), amount.attributes["currency"]) == (1850.0, "EUR")
    assert evidence_value(ev["ev-form-declared-at"]) == "2026-11-18T09:30:00Z"
    assert evidence_value(ev["ev-form-incident-location"]) == "Parking public - zone A"
    assert evidence_value(ev["ev-form-embedded-policy-deductible"]) == 300
    assert evidence_value(ev["ev-form-embedded-policy-coverages"]) == ("collision_damage",)
    assert ev["ev-form-policy-id"].attributes["policy_resolution"] == "unresolved"
    # No incident type in the source: no evidence, no guess.
    assert "ev-form-incident-type" not in ev
    assert all(application_evidence_issues(e) == [] for e in result.evidences)


def test_policy_register_facts_are_separate_evidence() -> None:
    ctx = official_contexts()["CLM-SYN-004"]
    ev = _by_id(FormAgent(ctx).run(ctx.claim))
    assert evidence_value(ev["ev-policy-record-coverages"]) == ("third_party_liability",)
    assert evidence_value(ev["ev-policy-record-start-date"]) == "2026-01-01"
    assert evidence_value(ev["ev-policy-record-end-date"]) == "2026-12-31"
    assert evidence_value(ev["ev-policy-record-deductible"]) == 0
    assert ev["ev-policy-record-coverages"].source_ref == (
        "data/synthetic-dataset/policies.json#/3/coverage"
    )
    assert ev["ev-policy-record-coverages"].attributes["source_category"] == "policy_record"
    assert evidence_value(ev["ev-form-incident-type"]) == "mechanical_failure"
    # Facts only: no applicability or exclusion judgement is produced.
    fields = {evidence_field(e) for e in ev.values()}
    assert not fields & {"coverage_decision", "covered", "fraud", "exclusion"}


def test_ids_are_stable_and_unique() -> None:
    ctx = official_contexts()["CLM-SYN-003"]
    first = [e.evidence_id for e in FormAgent(ctx).run(ctx.claim).evidences]
    second = [e.evidence_id for e in FormAgent(ctx).run(ctx.claim).evidences]
    assert first == second
    assert len(set(first)) == len(first)


def test_declared_severity_and_zones_only_when_explicit() -> None:
    contexts = official_contexts()
    syn3 = FormAgent(contexts["CLM-SYN-003"]).run(contexts["CLM-SYN-003"].claim).evidences
    severity = find_evidence(syn3, "declared_damage_severity")
    assert [evidence_value(e) for e in severity] == ["severe"]
    assert severity[0].attributes["matched_text"] == "major damage"
    syn2 = FormAgent(contexts["CLM-SYN-002"]).run(contexts["CLM-SYN-002"].claim).evidences
    assert [evidence_value(e) for e in find_evidence(syn2, "declared_damage_zones")] == [("front",)]
    assert find_evidence(syn2, "declared_damage_severity") == ()
    syn1 = FormAgent(contexts["CLM-SYN-001"]).run(contexts["CLM-SYN-001"].claim).evidences
    # "Lateral impact while parking." names no side, no part and no severity.
    for field in ("declared_damage_zones", "declared_damage_parts", "declared_damage_severity"):
        assert find_evidence(syn1, field) == ()


def test_missing_values_produce_no_evidence(tmp_path: Path) -> None:
    ctx = write_claim(
        tmp_path,
        attachments=[],
        record={
            "incident": {"date": "2026-11-17"},
            "estimated_amount_eur": None,
            "reported_by": None,
        },
    )
    ids = {e.evidence_id for e in FormAgent(ctx).run(ctx.claim).evidences}
    assert ids == {"ev-form-claim-id", "ev-form-incident-date", "ev-form-policy-id"}


def test_unrecognized_incident_type_is_explicit(tmp_path: Path) -> None:
    ctx = write_claim(
        tmp_path,
        attachments=[],
        policies=policy_register(),
        record={
            "incident": {
                "date": "2026-11-17",
                "type": "flood",
                "description": "Choc avant sur la portiere avant droite, degats legers.",
            }
        },
    )
    evidences = FormAgent(ctx).run(ctx.claim).evidences
    incident_type = find_evidence(evidences, "incident_type")[0]
    assert incident_type.attributes["value_status"] == "unrecognized"
    assert evidence_value(incident_type) is None
    assert incident_type.attributes["raw_value"] == "flood"
    assert incident_type.attributes["quality"] == "partial"
    assert evidence_value(find_evidence(evidences, "declared_damage_parts")[0]) == (
        "right_front_door",
    )
    assert evidence_value(find_evidence(evidences, "declared_damage_severity")[0]) == "minor"


def test_context_mismatch_is_rejected() -> None:
    contexts = official_contexts()
    result = FormAgent(contexts["CLM-SYN-001"]).run(contexts["CLM-SYN-002"].claim)
    assert result.status is AgentStatus.FAILED
    assert result.errors[0].code is ErrorCode.INVALID_INPUT
