"""M3.1 semantic access layer: a typed, read-only view of ``m2.v1`` evidence.

Reads only structured ``attributes`` (never the English ``claim`` text) through the
M2 helpers ``find_evidence`` / ``evidence_value``. Distinguishes, per value:

* missing (no evidence item at all) vs unrecognized vs conflicting values;
* stated declarations (``value_status: stated``) vs model observations
  (``observed``). Nothing in M2 is independently verified: verification only
  happens when M3 cross-checks independent sources;
* simulated evidence (mock provider): excluded unless the configuration opts in;
* hypothetical evidence (What-If engine only), always labelled.

Monetary values become :class:`decimal.Decimal`; a ``null`` currency is never
assumed to be EUR.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from vericlaim.agents.vocabulary import SemanticField, evidence_field
from vericlaim.core.enums import SourceType
from vericlaim.core.evidence import Evidence
from vericlaim.reasoning.config import ReasoningConfig

HYPOTHETICAL_KEY = "hypothetical"
USABLE_STATUSES = frozenset({"stated", "observed"})


@dataclass(frozen=True)
class Fact:
    evidence_id: str
    field: str
    value: Any
    status: str
    quality: str
    source_type: SourceType
    source_category: str | None
    attachment_id: str | None
    method: str | None
    simulated: bool
    hypothetical: bool
    attributes: Mapping[str, Any]
    confidence: float = 1.0

    @property
    def usable(self) -> bool:
        return self.status in USABLE_STATUSES and self.value is not None

    @property
    def is_declaration(self) -> bool:
        """A claimant-side statement (claim form), as opposed to a document or image."""
        return (self.source_category or "").startswith("claim_form")

    def attr(self, key: str, default: Any = None) -> Any:
        return self.attributes.get(key, default)


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str | None
    evidence_id: str
    basis: str | None = None

    def comparable_with(self, other: Money) -> bool:
        return self.currency is not None and self.currency == other.currency


@dataclass(frozen=True)
class Observation:
    evidence_id: str
    attachment_id: str
    part: str
    status: str
    damage_type: str
    severity: str
    quality: str
    simulated: bool
    synthetic_rendering: bool


@dataclass(frozen=True)
class ImageView:
    attachment_id: str
    quality: str | None
    quality_evidence_id: str | None
    visible_parts: tuple[str, ...]
    visible_evidence_id: str | None
    observations: tuple[Observation, ...]
    simulated: bool
    synthetic_rendering: bool
    sha256: str | None

    def usable(self, config: ReasoningConfig) -> bool:
        return self.quality in config.usable_image_qualities


@dataclass(frozen=True)
class DocumentView:
    attachment_id: str
    facts: Mapping[str, Fact]

    def get(self, name: SemanticField) -> Fact | None:
        return self.facts.get(name.value)

    @property
    def reference(self) -> str | None:
        ref = self.get(SemanticField.ESTIMATE_REFERENCE)
        return ref.value if ref is not None and ref.usable else None


@dataclass(frozen=True)
class Clause:
    clause_id: str
    evidence_id: str
    title: str | None
    text: str


@dataclass(frozen=True)
class CaseFacts:
    claim_id: str
    facts: tuple[Fact, ...]
    clauses: Mapping[str, Clause]
    excluded_simulated: tuple[str, ...] = ()
    _by_field: dict[str, tuple[Fact, ...]] = field(default_factory=dict, repr=False)

    # --- generic access ------------------------------------------------------------------
    def all(self, name: SemanticField | str, *, category: str | None = None) -> tuple[Fact, ...]:
        found = self._by_field.get(str(name), ())
        if category is not None:
            found = tuple(f for f in found if (f.source_category or "") == category)
        return found

    def one(self, name: SemanticField | str, *, category: str | None = None) -> Fact | None:
        found = self.all(name, category=category)
        return found[0] if found else None

    def value(self, name: SemanticField | str) -> Any:
        fact = self.one(name)
        return fact.value if fact is not None and fact.usable else None

    @property
    def case_evidence_ids(self) -> tuple[str, ...]:
        return tuple(f.evidence_id for f in self.facts)

    @property
    def has_case_evidence(self) -> bool:
        return bool(self.facts)

    # --- claim form ----------------------------------------------------------------------
    @property
    def incident_type(self) -> Fact | None:
        return self.one(SemanticField.INCIDENT_TYPE)

    @property
    def incident_date(self) -> date | None:
        return _date(self.value(SemanticField.INCIDENT_DATE))

    @property
    def declared_amount(self) -> Money | None:
        return _money(self.one(SemanticField.DECLARED_AMOUNT))

    @property
    def declared_zones(self) -> tuple[str, ...]:
        return tuple(self.value(SemanticField.DECLARED_DAMAGE_ZONES) or ())

    @property
    def declared_parts(self) -> tuple[str, ...]:
        return tuple(self.value(SemanticField.DECLARED_DAMAGE_PARTS) or ())

    @property
    def declared_severity(self) -> str | None:
        return self.value(SemanticField.DECLARED_DAMAGE_SEVERITY)

    # --- policy (register record preferred over facts embedded in the claim) ---------------
    def policy_fact(self, name: SemanticField) -> tuple[Fact | None, bool]:
        """``(fact, conflict)``. ``conflict`` when register and embedded facts disagree."""
        record = self.one(name, category="policy_record")
        embedded = self.one(name, category="claim_form_embedded_policy")
        if record is not None and embedded is not None and record.usable and embedded.usable:
            conflict = _normalize(record.value) != _normalize(embedded.value)
            return record, conflict
        return record or embedded, False

    @property
    def policy_start(self) -> date | None:
        fact, _ = self.policy_fact(SemanticField.POLICY_START_DATE)
        return _date(fact.value) if fact is not None and fact.usable else None

    @property
    def policy_end(self) -> date | None:
        fact, _ = self.policy_fact(SemanticField.POLICY_END_DATE)
        return _date(fact.value) if fact is not None and fact.usable else None

    @property
    def coverages(self) -> tuple[str, ...] | None:
        fact, _ = self.policy_fact(SemanticField.POLICY_COVERAGES)
        if fact is None or fact.value is None:
            return None
        return tuple(fact.value)

    @property
    def deductible(self) -> Money | None:
        fact, conflict = self.policy_fact(SemanticField.POLICY_DEDUCTIBLE)
        return None if conflict else _money(fact)

    # --- documents and images --------------------------------------------------------------
    @property
    def documents(self) -> tuple[DocumentView, ...]:
        grouped: dict[str, dict[str, Fact]] = {}
        for fact in self.facts:
            if fact.source_type is SourceType.PDF and fact.attachment_id:
                grouped.setdefault(fact.attachment_id, {})[fact.field] = fact
        return tuple(DocumentView(att, grouped[att]) for att in sorted(grouped))

    @property
    def images(self) -> tuple[ImageView, ...]:
        grouped: dict[str, list[Fact]] = {}
        for fact in self.facts:
            if fact.source_type is SourceType.IMAGE and fact.attachment_id:
                grouped.setdefault(fact.attachment_id, []).append(fact)
        views = []
        for att in sorted(grouped):
            items = grouped[att]
            quality = next((f for f in items if f.field == "image_quality"), None)
            visible = next((f for f in items if f.field == "visible_parts"), None)
            obs = tuple(
                Observation(
                    evidence_id=f.evidence_id,
                    attachment_id=att,
                    part=f.attr("damage_part"),
                    status=f.attr("observation_status"),
                    damage_type=f.attr("damage_type"),
                    severity=f.attr("damage_severity"),
                    quality=f.quality,
                    simulated=f.simulated,
                    synthetic_rendering=bool(f.attr("synthetic_rendering")),
                )
                for f in items
                if f.field == "damage_observation"
            )
            first = items[0]
            views.append(
                ImageView(
                    attachment_id=att,
                    quality=quality.value if quality else None,
                    quality_evidence_id=quality.evidence_id if quality else None,
                    visible_parts=tuple(visible.value or ()) if visible else (),
                    visible_evidence_id=visible.evidence_id if visible else None,
                    observations=obs,
                    simulated=any(f.simulated for f in items),
                    synthetic_rendering=bool(first.attr("synthetic_rendering")),
                    sha256=first.attr("attachment_sha256"),
                )
            )
        return tuple(views)


def _normalize(value: Any) -> Any:
    return tuple(sorted(value)) if isinstance(value, list | tuple) else value


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _money(fact: Fact | None) -> Money | None:
    if fact is None or not fact.usable or isinstance(fact.value, bool):
        return None
    if not isinstance(fact.value, int | float):
        return None
    return Money(
        amount=Decimal(str(fact.value)),
        currency=fact.attr("currency"),
        evidence_id=fact.evidence_id,
        basis=fact.attr("amount_basis"),
    )


def to_fact(evidence: Evidence) -> Fact | None:
    name = evidence_field(evidence)
    if name is None:
        return None
    attrs = evidence.attributes or {}
    provenance = attrs.get("provenance") or {}
    return Fact(
        evidence_id=evidence.evidence_id,
        field=name,
        value=attrs.get("value"),
        status=attrs.get("value_status", ""),
        quality=attrs.get("quality", ""),
        source_type=evidence.source_type,
        source_category=attrs.get("source_category"),
        attachment_id=attrs.get("attachment_id"),
        method=provenance.get("extraction_method"),
        simulated=bool(provenance.get("simulated")),
        hypothetical=bool(attrs.get(HYPOTHETICAL_KEY)),
        attributes=attrs,
        confidence=evidence.confidence,
    )


def build_facts(claim_id: str, evidences: Iterable[Evidence], config: ReasoningConfig) -> CaseFacts:
    facts: list[Fact] = []
    excluded: list[str] = []
    clauses: dict[str, Clause] = {}
    for evidence in evidences:
        if evidence.source_type is SourceType.CONTRACT:
            clause_id = evidence.clause_id
            if clause_id:
                attrs = evidence.attributes or {}
                clauses[clause_id] = Clause(
                    clause_id,
                    evidence.evidence_id,
                    attrs.get("clause_title"),
                    attrs.get("clause_text", evidence.claim),
                )
            continue
        fact = to_fact(evidence)
        if fact is None:
            continue
        if fact.simulated and not config.include_simulated_evidence:
            excluded.append(fact.evidence_id)
            continue
        facts.append(fact)
    by_field: dict[str, list[Fact]] = {}
    for fact in facts:
        by_field.setdefault(fact.field, []).append(fact)
    return CaseFacts(
        claim_id=claim_id,
        facts=tuple(facts),
        clauses=clauses,
        excluded_simulated=tuple(excluded),
        _by_field={k: tuple(v) for k, v in by_field.items()},
    )
