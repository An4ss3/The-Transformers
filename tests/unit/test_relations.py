from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import make_store
from vericlaim.core.enums import ErrorCode, RelationType
from vericlaim.core.relations import EvidenceGraph, EvidenceRelation


def rel(relation_id: str = "rel-a", **overrides: Any) -> EvidenceRelation:
    data: dict[str, Any] = {
        "relation_id": relation_id,
        "source_id": "ev-form-incident-date",
        "target_id": "ev-pdf-estimate-amount",
        "relation_type": "CONTRADICTS",
        "rule_id": "XC-TEMPORAL-01",
        "severity": "high",
        "explanation": "The estimate is dated before the incident.",
    }
    data.update(overrides)
    return EvidenceRelation.model_validate(data)


def test_valid_relations_accepted_and_sorted() -> None:
    graph = EvidenceGraph(relations=(rel("rel-b"), rel("rel-a", relation_type="SUPPORTS")))
    assert [r.relation_id for r in graph.relations] == ["rel-a", "rel-b"]
    assert graph.of_type(RelationType.SUPPORTS)[0].relation_id == "rel-a"
    assert {r.relation_id for r in graph.outgoing("ev-form-incident-date")} == {"rel-a", "rel-b"}
    assert graph.incoming("ev-form-incident-date") == ()
    assert graph.referenced_evidence_ids() == {"ev-form-incident-date", "ev-pdf-estimate-amount"}


def test_serialization_is_deterministic() -> None:
    one = EvidenceGraph(relations=(rel("rel-b"), rel("rel-a")))
    two = EvidenceGraph(relations=(rel("rel-a"), rel("rel-b")))
    assert one.model_dump_json() == two.model_dump_json()
    assert EvidenceGraph.model_validate_json(one.model_dump_json()) == one


def test_empty_graph_supported() -> None:
    graph = EvidenceGraph()
    assert graph.relations == ()
    assert make_store(graph=graph).integrity_issues() == []


def test_with_relation_returns_new_graph() -> None:
    graph = EvidenceGraph()
    grown = graph.with_relation(rel())
    assert graph.relations == ()
    assert len(grown.relations) == 1


@pytest.mark.parametrize("relation_type", ["CAUSES", "supports", "", None])
def test_unsupported_relation_type_rejected(relation_type: Any) -> None:
    with pytest.raises(ValidationError):
        rel(relation_type=relation_type)


@pytest.mark.parametrize("relation_id", ["r-1", "REL-1", "rel_1"])
def test_invalid_relation_id_rejected(relation_id: str) -> None:
    with pytest.raises(ValidationError):
        rel(relation_id)


def test_duplicate_relation_ids_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate relation_id"):
        EvidenceGraph(relations=(rel("rel-a"), rel("rel-a", relation_type="SUPPORTS")))


def test_self_reference_rejected() -> None:
    with pytest.raises(ValidationError, match="self-referencing"):
        rel(target_id="ev-form-incident-date")


def test_dangling_references_reported_by_store() -> None:
    graph = EvidenceGraph(relations=(rel(target_id="ev-image-missing"),))
    issues = make_store(graph=graph).integrity_issues()
    assert [(i.code, i.refs) for i in issues] == [
        (ErrorCode.REFERENCE_INVALID, ("ev-image-missing",))
    ]
    assert issues[0].path == "graph.relations[0]"


def test_governed_by_target_must_be_contract_evidence() -> None:
    graph = EvidenceGraph(relations=(rel(relation_type="GOVERNED_BY"),))
    issues = make_store(graph=graph).integrity_issues()
    assert len(issues) == 1
    assert "GOVERNED_BY target must be contract evidence" in issues[0].message
