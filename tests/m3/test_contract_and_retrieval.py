from __future__ import annotations

import pytest

from tests.m3.helpers import base_collision, contract, official
from vericlaim.reasoning.analysis import analyze
from vericlaim.reasoning.config import DEFAULT_CONFIG
from vericlaim.retrieval.applicability import Applicability, ClauseEffect, build_query
from vericlaim.retrieval.bm25 import BM25, tokenize
from vericlaim.retrieval.contract import parse_contract


def _analysis(store):
    return analyze(store.claim_id, (*store.evidences, *contract().evidence()), DEFAULT_CONFIG)


def test_official_contract_is_loaded_verbatim() -> None:
    c = contract()
    assert [x.clause_id for x in c.clauses] == ["C-01", "C-02", "C-03", "C-04", "C-05"]
    assert c.clauses[1].title == "Mechanical failure"
    assert c.clauses[1].text == (
        "Mechanical failure without an insured collision is excluded "
        "from `collision_damage` coverage."
    )
    assert c.source_ref == "data/synthetic-dataset/contracts/auto-policy-synthetic.md"
    assert len(c.sha256) == 64
    ev = c.evidence()
    assert ev[0].evidence_id == "ev-contract-c-01"
    assert ev[0].clause_id == "C-01"
    assert ev[0].source_ref.endswith("#clause=C-01&line=3")


def test_contract_parser_rejects_duplicates_and_empty_clauses() -> None:
    with pytest.raises(ValueError, match="duplicate"):
        parse_contract("## Clause C-01 - A\n\nx\n\n## Clause C-01 - B\n\ny\n", source_ref="t")
    with pytest.raises(ValueError, match="no text"):
        parse_contract("## Clause C-09 - Empty\n\n## Clause C-10 - X\n\nz\n", source_ref="t")


def test_bm25_ranks_deterministically_with_french_synonyms() -> None:
    index = BM25(
        {
            "A": "mechanical failure excluded",
            "B": "collision damage covered",
            "C": "deductible subtracted",
        }
    )
    assert [r.doc_id for r in index.rank("panne moteur")][:1] == ["A"]
    assert [r.doc_id for r in index.rank("franchise")][:1] == ["C"]
    tie = index.rank("nothing matches here")
    assert [r.doc_id for r in tie] == ["A", "B", "C"]
    assert all(r.score == 0 for r in tie)
    assert tokenize("Dégâts à l'avant") == ["degats", "avant"]


def test_retrieval_query_uses_structured_facts_only() -> None:
    facts, _ = _analysis(official("CLM-SYN-004").store)
    query = build_query(facts)
    assert "mechanical failure" in query
    assert "CLM-SYN" not in query


def test_mandatory_clauses_are_assessed_even_when_ranked_last() -> None:
    _, a = _analysis(official("CLM-SYN-004").store)
    assert {c.clause_id for c in a.clauses} == {"C-01", "C-02", "C-03", "C-04", "C-05"}
    low = max(a.clauses, key=lambda c: c.retrieval_rank)
    assert low.retrieval_rank == 5
    assert a.clause("C-02").applicability is Applicability.EXCLUSION


@pytest.mark.parametrize(
    ("builder", "clause", "status", "effect"),
    [
        (
            lambda: base_collision("A1"),
            "C-01",
            Applicability.APPLICABLE,
            ClauseEffect.GRANTS_COVERAGE,
        ),
        (
            lambda: base_collision("A2", incident_date="2027-02-01", doc_date="2027-02-02"),
            "C-01",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.DENIES_COVERAGE,
        ),
        (
            lambda: base_collision("A3", policy=False),
            "C-01",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
        ),
        (
            lambda: base_collision("A4", coverages=["theft"]),
            "C-01",
            Applicability.NOT_APPLICABLE,
            ClauseEffect.DENIES_COVERAGE,
        ),
        (
            lambda: base_collision("A5", incident_type="mechanical_failure"),
            "C-02",
            Applicability.EXCLUSION,
            ClauseEffect.DENIES_COVERAGE,
        ),
        (
            lambda: base_collision("A6", doc=False),
            "C-03",
            Applicability.MISSING_INFORMATION,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
        ),
        (
            lambda: base_collision("A7"),
            "C-05",
            Applicability.APPLICABLE,
            ClauseEffect.APPLIES_DEDUCTIBLE,
        ),
        (
            lambda: base_collision("A8", declared=4000, doc_date="2026-04-01"),
            "C-04",
            Applicability.APPLICABLE,
            ClauseEffect.REQUIRES_FRAUD_REVIEW,
        ),
        (
            lambda: base_collision("A9", declared=4000),
            "C-04",
            Applicability.AMBIGUOUS,
            ClauseEffect.REQUIRES_HUMAN_REVIEW,
        ),
    ],
)
def test_clause_applicability(
    builder,
    clause: str,
    status: Applicability,
    effect: ClauseEffect,
) -> None:
    _, a = _analysis(builder().store())
    assessment = a.clause(clause)
    assert (assessment.applicability, assessment.effect) == (status, effect)
    assert assessment.explanation


def test_boundary_dates_are_inside_the_period() -> None:
    for day in ("2026-01-01", "2026-12-31"):
        _, a = _analysis(base_collision("B", incident_date=day, doc_date="2027-01-03").store())
        period = a.crosscheck.get("TMP-002")
        assert period.outcome.value == "consistent"
        assert period.details["boundary"] is True
