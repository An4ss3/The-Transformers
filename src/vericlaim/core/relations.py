"""EvidenceGraph contracts: typed, directed relations between evidence items.

Semantics (edge direction is always ``source_id -> target_id``):

* ``SUPPORTS``: the source evidence corroborates the target evidence.
* ``CONTRADICTS``: the source evidence conflicts with the target evidence.
* ``DERIVED_FROM``: the source evidence was computed from the target evidence.
* ``GOVERNED_BY``: the source evidence falls under the target contract clause
  (the target must be ``source_type == "contract"``; checked by the store).

The graph is a plain immutable value: a sorted tuple of relations. No graph
database is used. Reference existence is checked against an evidence store
(see ``vericlaim.evidence.integrity``) because a graph alone does not know
which evidence exists.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, field_validator, model_validator

from vericlaim.core.base import ContractModel, EvidenceId, NonEmptyStr, RuleId, unique_or_raise
from vericlaim.core.enums import RelationType, Severity

RELATION_ID_PATTERN = r"^rel-[a-z0-9-]+$"
RelationId = Annotated[str, Field(pattern=RELATION_ID_PATTERN)]


class EvidenceRelation(ContractModel):
    relation_id: RelationId
    source_id: EvidenceId
    target_id: EvidenceId
    relation_type: RelationType
    rule_id: RuleId | None = None
    severity: Severity | None = None
    explanation: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _no_self_reference(self) -> EvidenceRelation:
        # No relation type is meaningful from an evidence item to itself.
        if self.source_id == self.target_id:
            raise ValueError(f"{self.relation_id}: self-referencing relation is not allowed")
        return self


class EvidenceGraph(ContractModel):
    relations: tuple[EvidenceRelation, ...] = ()

    @field_validator("relations")
    @classmethod
    def _unique_and_sorted(
        cls, value: tuple[EvidenceRelation, ...]
    ) -> tuple[EvidenceRelation, ...]:
        unique_or_raise([r.relation_id for r in value], "relation_id")
        # Canonical order so serialization does not depend on construction order.
        return tuple(sorted(value, key=lambda r: r.relation_id))

    def with_relation(self, relation: EvidenceRelation) -> EvidenceGraph:
        """Return a new graph containing ``relation`` (this graph is unchanged)."""
        return EvidenceGraph(relations=(*self.relations, relation))

    def referenced_evidence_ids(self) -> frozenset[str]:
        return frozenset(i for r in self.relations for i in (r.source_id, r.target_id))

    def outgoing(self, evidence_id: str) -> tuple[EvidenceRelation, ...]:
        return tuple(r for r in self.relations if r.source_id == evidence_id)

    def incoming(self, evidence_id: str) -> tuple[EvidenceRelation, ...]:
        return tuple(r for r in self.relations if r.target_id == evidence_id)

    def of_type(self, relation_type: RelationType) -> tuple[EvidenceRelation, ...]:
        return tuple(r for r in self.relations if r.relation_type is relation_type)
