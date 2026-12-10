"""Operational EvidenceGraph (M3.4) built from CrossCheck findings and clause assessments.

Edges (M1 ``RelationType``, direction source -> target):

* ``SUPPORTS`` / ``CONTRADICTS``: a document or image fact corroborates / conflicts with
  a claim-form declaration (consistent / material contradictory findings only).
  Ambiguities stay in consistency issues: an edge is never created for uncertainty or
  for missing information.
* ``DERIVED_FROM``: declared zones, parts and severity -> the incident description they
  were parsed from (M2 provenance).
* ``GOVERNED_BY``: case evidence -> contract clause evidence, for clauses that decide or
  condition the claim.

IDs are ``rel-<rule>-<8 hex>`` from a hash of (type, source, target): deterministic and
unique. Equivalent edges are merged; pairs from the same attachment are never treated
as independent corroboration.
"""

from __future__ import annotations

import hashlib

from vericlaim.agents.vocabulary import SemanticField, slug
from vericlaim.consistency.models import Materiality, RuleFinding, RuleOutcome
from vericlaim.core.enums import RelationType, Severity, SourceType
from vericlaim.core.relations import EvidenceGraph, EvidenceRelation
from vericlaim.reasoning.facts import CaseFacts
from vericlaim.retrieval.applicability import Applicability, ClauseAssessment

_DERIVED_FIELDS = (
    SemanticField.DECLARED_DAMAGE_ZONES,
    SemanticField.DECLARED_DAMAGE_PARTS,
    SemanticField.DECLARED_DAMAGE_SEVERITY,
)


def _rel_id(rule: str, kind: RelationType, src: str, tgt: str) -> str:
    digest = hashlib.sha256(f"{kind.value}|{src}|{tgt}".encode()).hexdigest()[:8]
    return f"rel-{slug(rule)}-{digest}"


def build_graph(
    facts: CaseFacts, findings: tuple[RuleFinding, ...], clauses: tuple[ClauseAssessment, ...]
) -> EvidenceGraph:
    by_id = {f.evidence_id: f for f in facts.facts}
    edges: dict[tuple[RelationType, str, str], EvidenceRelation] = {}

    def add(
        rule: str,
        kind: RelationType,
        src: str,
        tgt: str,
        text: str,
        severity: Severity | None = None,
    ) -> None:
        if src == tgt or (kind, src, tgt) in edges:
            return
        a, b = by_id.get(src), by_id.get(tgt)
        if kind is not RelationType.GOVERNED_BY and (a is None or b is None):
            return
        if a and b and a.attachment_id and a.attachment_id == b.attachment_id:
            return  # same attachment: not independent
        edges[(kind, src, tgt)] = EvidenceRelation(
            relation_id=_rel_id(rule, kind, src, tgt),
            source_id=src,
            target_id=tgt,
            relation_type=kind,
            rule_id=rule,
            severity=severity,
            explanation=text[:400],
        )

    for f in findings:
        if f.family.value == "contractual":
            continue  # contract conditions are represented by GOVERNED_BY edges below
        if f.outcome not in (RuleOutcome.CONSISTENT, RuleOutcome.CONTRADICTORY):
            continue
        if f.outcome is RuleOutcome.CONTRADICTORY and f.materiality is not Materiality.MATERIAL:
            continue
        kind = (
            RelationType.SUPPORTS
            if f.outcome is RuleOutcome.CONSISTENT
            else RelationType.CONTRADICTS
        )
        severity = Severity.HIGH if f.outcome is RuleOutcome.CONTRADICTORY else None
        ids = [i for i in f.evidence_ids if i in by_id]
        declarations = [i for i in ids if by_id[i].source_type is SourceType.FORM]
        checks = [i for i in ids if by_id[i].source_type is not SourceType.FORM]
        if checks and declarations:
            for src in checks:
                for tgt in declarations:
                    add(f.rule_id, kind, src, tgt, f.explanation, severity)
        elif len(ids) >= 2:
            add(f.rule_id, kind, ids[0], ids[1], f.explanation, severity)

    description = facts.one(SemanticField.INCIDENT_DESCRIPTION)
    if description is not None:
        for name in _DERIVED_FIELDS:
            fact = facts.one(name)
            if fact is not None:
                add(
                    "M2-PARSE",
                    RelationType.DERIVED_FROM,
                    fact.evidence_id,
                    description.evidence_id,
                    f"{name.value} was parsed from the incident description.",
                )

    deciding = (Applicability.APPLICABLE, Applicability.EXCLUSION, Applicability.AMBIGUOUS)
    for clause in clauses:
        if clause.applicability not in deciding and clause.effect.value != "denies_coverage":
            continue
        for src in clause.case_evidence_ids:
            if src in by_id:
                add(
                    clause.clause_id,
                    RelationType.GOVERNED_BY,
                    src,
                    clause.evidence_id,
                    f"{clause.clause_id} ({clause.applicability.value}): {clause.explanation}",
                )
    return EvidenceGraph(relations=tuple(edges.values()))
