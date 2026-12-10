"""Developer-authored synthetic robustness scenarios (provenance: The Transformers, M3).

These are NOT official data and NOT real claims. Each scenario is built directly as
``m2.v1`` evidence (what M2 would hand over), so M3 can be tested on situations the four
official claims do not cover. Expected outcomes live in ``robustness_expectations.json``,
written from the general insurance rules in ``docs/M3_RULE_CATALOG.md`` before the
evaluation was run. These scenarios cannot prove real-world accuracy.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vericlaim.agents.vocabulary import (
    QualityState,
    SemanticField,
    ValueStatus,
    ValueType,
    build_evidence,
)
from vericlaim.consistency.crosscheck import ReferenceEntry, ReferenceIndex
from vericlaim.core.enums import ExtractionMethod, SourceType
from vericlaim.core.evidence import Evidence, Provenance
from vericlaim.evidence.internal import InternalEvidenceStore

EXPECTATIONS = Path(__file__).with_name("robustness_expectations.json")
F = SemanticField
VT = ValueType


def _prov(method: ExtractionMethod, fmt: str, **kw: Any) -> Provenance:
    return Provenance(extraction_method=method, source_format=fmt, **kw)


class Builder:
    def __init__(self, claim_id: str) -> None:
        self.claim_id = claim_id
        self.items: list[Evidence] = []

    def _add(
        self,
        evidence_id: str,
        source: SourceType,
        field: F,
        value: Any,
        vtype: VT,
        text: str,
        provenance: Provenance,
        *,
        status: ValueStatus = ValueStatus.STATED,
        quality: QualityState = QualityState.SUFFICIENT,
        reasons: tuple[str, ...] = (),
        attachment_id: str | None = None,
        extra: dict[str, Any] | None = None,
        confidence: float = 1.0,
    ) -> Builder:
        self.items.append(
            build_evidence(
                evidence_id=evidence_id,
                source_type=source,
                claim=text,
                confidence=confidence,
                confidence_basis="scenario",
                source_ref=f"scenario/{self.claim_id}#{evidence_id}",
                field=field,
                value=value,
                value_type=vtype,
                value_status=status,
                quality=quality,
                quality_reasons=reasons,
                attachment_id=attachment_id,
                extra=extra,
                provenance=provenance,
            )
        )
        return self

    def form(self, field: F, value: Any, vtype: VT, **extra: Any) -> Builder:
        name = field.value.replace("_", "-")
        return self._add(
            f"ev-form-{name}",
            SourceType.FORM,
            field,
            value,
            vtype,
            f"Scenario form states {field.value} = {value}.",
            _prov(ExtractionMethod.FORM_FIELD, "claim_json", field_name=field.value),
            extra={"source_category": "claim_form", **extra},
        )

    def policy(self, field: F, value: Any, vtype: VT, **extra: Any) -> Builder:
        name = field.value.removeprefix("policy_").replace("_", "-")
        return self._add(
            f"ev-policy-record-{name}",
            SourceType.FORM,
            field,
            value,
            vtype,
            f"Scenario policy record states {field.value} = {value}.",
            _prov(ExtractionMethod.FORM_FIELD, "policy_register_json", field_name=field.value),
            extra={"source_category": "policy_record", **extra},
        )

    def doc(
        self,
        att: str,
        field: F,
        value: Any,
        vtype: VT,
        *,
        status: ValueStatus = ValueStatus.STATED,
        **extra: Any,
    ) -> Builder:
        name = field.value.replace("_", "-")
        quality = (
            QualityState.PARTIAL if status is ValueStatus.CONFLICTING else QualityState.SUFFICIENT
        )
        return self._add(
            f"ev-pdf-{att}-{name}",
            SourceType.PDF,
            field,
            value,
            vtype,
            f"Scenario document {att} states {field.value} = {value}.",
            _prov(ExtractionMethod.DETERMINISTIC_PARSER, "text/plain", field_name=field.value),
            status=status,
            quality=quality,
            reasons=("conflicting values",) if quality is QualityState.PARTIAL else (),
            attachment_id=att,
            extra={"source_category": "document", **extra},
            confidence=0.95,
        )

    def image(
        self,
        att: str,
        quality: str,
        visible: list[str],
        observations: list[tuple[str, str, str, str]],
        *,
        simulated: bool = False,
        sha256: str | None = None,
    ) -> Builder:
        prov = _prov(
            ExtractionMethod.AI_STRUCTURED_EXTRACTION,
            "image/png",
            provider="mock" if simulated else "gemini",
            model="mock-deterministic" if simulated else "scenario-model",
            simulated=simulated,
        )
        grounding = {
            "source_category": "image",
            "synthetic_rendering": False,
            "attachment_sha256": sha256,
            "observation_method": "simulated_ai_vision" if simulated else "ai_vision",
        }
        degraded = quality in ("poor", "unusable")
        self._add(
            f"ev-image-{att}-image-quality",
            SourceType.IMAGE,
            F.IMAGE_QUALITY,
            quality,
            VT.ENUM,
            f"Scenario image {att} quality {quality}.",
            prov,
            status=ValueStatus.OBSERVED,
            quality=QualityState.LOW_QUALITY if degraded else QualityState.SUFFICIENT,
            reasons=("degraded image",) if degraded else (),
            attachment_id=att,
            extra=grounding,
            confidence=0.6,
        )
        self._add(
            f"ev-image-{att}-visible-parts",
            SourceType.IMAGE,
            F.VISIBLE_PARTS,
            sorted(visible),
            VT.LIST,
            f"Scenario image {att} visible parts.",
            prov,
            status=ValueStatus.OBSERVED,
            attachment_id=att,
            extra=grounding,
            confidence=0.6,
        )
        presence = {"damage_visible": True, "no_damage_visible": False}
        for part, status, dtype, sev in observations:
            conclusive = status in presence
            self._add(
                f"ev-image-{att}-obs-{part.replace('_', '-')}",
                SourceType.IMAGE,
                F.DAMAGE_OBSERVATION,
                status,
                VT.OBSERVATION,
                f"Scenario observation {status} on {part}.",
                prov,
                status=ValueStatus.OBSERVED,
                quality=QualityState.SUFFICIENT if conclusive else QualityState.UNOBSERVABLE,
                reasons=() if conclusive else (f"observation status {status}",),
                attachment_id=att,
                confidence=0.7,
                extra={
                    **grounding,
                    "observation_status": status,
                    "damage_part": part,
                    "damage_presence": presence.get(status),
                    "damage_type": dtype,
                    "damage_severity": sev,
                },
            )
        return self

    def store(self) -> InternalEvidenceStore:
        return InternalEvidenceStore(claim_id=self.claim_id, evidences=tuple(self.items))


def base_collision(
    claim_id: str,
    *,
    incident_date: str = "2026-05-10",
    declared: float = 1200,
    zones: list[str] | None = None,
    parts: list[str] | None = None,
    policy: bool = True,
    coverages: list[str] | None = None,
    deductible: float = 200,
    doc: bool = True,
    doc_amount: float | None = 1200,
    doc_currency: str = "EUR",
    doc_date: str = "2026-05-12",
    doc_parts: list[str] | None = None,
    reference: str = "R-1",
    incident_type: str = "collision",
    severity: str | None = None,
) -> Builder:
    b = Builder(claim_id)
    b.form(F.CLAIM_ID, claim_id, VT.IDENTIFIER)
    b.form(F.INCIDENT_DATE, incident_date, VT.DATE)
    b.form(F.INCIDENT_TYPE, incident_type, VT.ENUM)
    b.form(F.INCIDENT_DESCRIPTION, "Scenario incident description.", VT.TEXT)
    b.form(F.DECLARED_AMOUNT, declared, VT.MONEY, currency="EUR")
    b.form(F.POLICY_ID, f"POL-{claim_id}", VT.IDENTIFIER)
    if zones:
        b.form(F.DECLARED_DAMAGE_ZONES, sorted(zones), VT.LIST)
    if parts:
        b.form(F.DECLARED_DAMAGE_PARTS, sorted(parts), VT.LIST)
    if severity:
        b.form(F.DECLARED_DAMAGE_SEVERITY, severity, VT.ENUM)
    if policy:
        b.policy(F.POLICY_START_DATE, "2026-01-01", VT.DATE)
        b.policy(F.POLICY_END_DATE, "2026-12-31", VT.DATE)
        b.policy(
            F.POLICY_COVERAGES,
            coverages if coverages is not None else ["collision_damage"],
            VT.LIST,
        )
        b.policy(F.POLICY_DEDUCTIBLE, deductible, VT.MONEY, currency="EUR")
    if doc:
        add_document(
            b,
            "att-1",
            doc_amount,
            doc_currency,
            doc_date,
            doc_parts if doc_parts is not None else ["rear_bumper"],
            reference,
        )
    return b


def add_document(
    b: Builder,
    att: str,
    amount: float | None,
    currency: str | None,
    date: str,
    parts: list[str],
    reference: str,
    *,
    conflicting: bool = False,
) -> Builder:
    b.doc(att, F.DOCUMENT_TYPE, "repair_estimate", VT.ENUM)
    b.doc(att, F.ESTIMATE_REFERENCE, reference, VT.IDENTIFIER)
    if conflicting:
        b.doc(
            att,
            F.REPAIR_AMOUNT,
            None,
            VT.MONEY,
            status=ValueStatus.CONFLICTING,
            currency=currency,
            amount_basis="TTC",
            candidates=[{"value": 1200.0}, {"value": 2400.0}],
        )
    elif amount is not None:
        b.doc(att, F.REPAIR_AMOUNT, amount, VT.MONEY, currency=currency, amount_basis="TTC")
    b.doc(att, F.ESTIMATE_DATE, date, VT.DATE)
    if parts:
        b.doc(att, F.REPAIR_PARTS, sorted(parts), VT.LIST, raw_values=sorted(parts))
    return b


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    description: str
    build: Callable[[], InternalEvidenceStore]
    tags: tuple[str, ...] = ()
    reference_index: ReferenceIndex | None = None
    mutation: str | None = None
    """For pipeline scenarios: how the produced decision is corrupted before validation."""
    meta: dict[str, Any] = field(default_factory=dict)


def _s(
    sid: str, desc: str, fn: Callable[[], Builder | InternalEvidenceStore], **kw: Any
) -> Scenario:
    def build() -> InternalEvidenceStore:
        out = fn()
        return out.store() if isinstance(out, Builder) else out

    return Scenario(sid, desc, build, **kw)


REAR_OK = [
    ("rear_bumper", "damage_visible", "dent", "moderate"),
    ("trunk", "no_damage_visible", "none", "none"),
]


def scenarios() -> tuple[Scenario, ...]:
    history = ReferenceIndex(
        entries=(
            ReferenceEntry(
                key="estimate_reference:R-REUSED",
                claim_ids=("RB-OLD-77",),
                kind="reference_history",
            ),
        )
    )
    return (
        _s(
            "RB-01",
            "Valid covered collision with matching image",
            lambda: base_collision("RB-01", zones=["rear"]).image(
                "att-2", "good", ["rear_bumper", "trunk"], REAR_OK
            ),
        ),
        _s(
            "RB-02",
            "Mechanical failure, policy with collision cover, no document",
            lambda: base_collision("RB-02", incident_type="mechanical_failure", doc=False),
        ),
        _s(
            "RB-03",
            "Incident exactly on the policy end date",
            lambda: base_collision("RB-03", incident_date="2026-12-31", doc_date="2027-01-02"),
        ),
        _s(
            "RB-04",
            "Incident outside the policy period",
            lambda: base_collision("RB-04", incident_date="2027-01-05", doc_date="2027-01-07"),
        ),
        _s(
            "RB-05",
            "Unknown policy: no policy facts resolved",
            lambda: base_collision("RB-05", policy=False),
        ),
        _s(
            "RB-06",
            "Missing repair estimate, image only",
            lambda: base_collision("RB-06", doc=False, zones=["rear"]).image(
                "att-2", "good", ["rear_bumper", "trunk"], REAR_OK
            ),
        ),
        _s("RB-07", "Missing image, consistent estimate", lambda: base_collision("RB-07")),
        _s(
            "RB-08", "Material amount mismatch only", lambda: base_collision("RB-08", declared=3000)
        ),
        _s(
            "RB-09",
            "Currency mismatch (estimate in USD)",
            lambda: base_collision("RB-09", doc_currency="USD"),
        ),
        _s(
            "RB-10",
            "Contradictory estimate totals",
            lambda: add_document(
                base_collision("RB-10", doc=False),
                "att-1",
                None,
                "EUR",
                "2026-05-12",
                ["rear_bumper"],
                "R-1",
                conflicting=True,
            ),
        ),
        _s(
            "RB-11",
            "Minor date discrepancy (estimate 1 day before)",
            lambda: base_collision("RB-11", doc_date="2026-05-09"),
        ),
        _s(
            "RB-12",
            "Material chronological anomaly (estimate 20 days before)",
            lambda: base_collision("RB-12", doc_date="2026-04-20"),
        ),
        _s(
            "RB-13",
            "Correct visual agreement at exact part level",
            lambda: base_collision(
                "RB-13", zones=["left_side"], doc_parts=["left_front_door"]
            ).image(
                "att-2",
                "good",
                ["left_front_door", "left_rear_door"],
                [
                    ("left_front_door", "damage_visible", "dent", "moderate"),
                    ("left_rear_door", "no_damage_visible", "none", "none"),
                ],
            ),
            tags=("visual_exact",),
        ),
        _s(
            "RB-14",
            "Isolated left/right + front/rear orientation mismatch (live-derived: "
            "right_rear_door observed, left front door claimed); independent sources agree",
            lambda: base_collision(
                "RB-14", zones=["left_side"], doc_parts=["left_front_door"]
            ).image(
                "att-2",
                "good",
                ["right_rear_door", "right_front_door"],
                [
                    ("right_rear_door", "damage_visible", "crack", "moderate"),
                    ("right_front_door", "no_damage_visible", "none", "none"),
                ],
            ),
            tags=("orientation_only",),
        ),
        _s(
            "RB-15",
            "Orientation mismatch without independent confirmation",
            lambda: base_collision("RB-15", doc_parts=["left_front_door"]).image(
                "att-2",
                "good",
                ["right_front_door"],
                [("right_front_door", "damage_visible", "dent", "moderate")],
            ),
            tags=("orientation_only",),
        ),
        _s(
            "RB-16",
            "Damaged region not visible in the image",
            lambda: base_collision("RB-16", zones=["rear"]).image(
                "att-2",
                "good",
                ["front_bumper", "hood"],
                [
                    ("front_bumper", "no_damage_visible", "none", "none"),
                    ("rear_bumper", "region_not_visible", "unknown", "unknown"),
                ],
            ),
        ),
        _s(
            "RB-17",
            "Low-quality image claiming no damage",
            lambda: base_collision("RB-17", zones=["rear"]).image(
                "att-2",
                "poor",
                ["rear_bumper"],
                [("rear_bumper", "no_damage_visible", "none", "none")],
            ),
        ),
        _s(
            "RB-18",
            "Duplicate upload of the same estimate",
            lambda: add_document(
                base_collision("RB-18"), "att-3", 1200, "EUR", "2026-05-12", ["rear_bumper"], "R-1"
            ),
        ),
        _s(
            "RB-19",
            "Multiple independent fraud signals (amount, chronology, visual zone)",
            lambda: base_collision(
                "RB-19", declared=4800, doc_date="2026-04-01", zones=["rear"]
            ).image(
                "att-2",
                "good",
                ["rear_bumper", "front_bumper", "hood"],
                [
                    ("rear_bumper", "no_damage_visible", "none", "none"),
                    ("front_bumper", "damage_visible", "broken_part", "severe"),
                ],
            ),
            tags=("cross_zone",),
        ),
        _s(
            "RB-20",
            "Irrelevant reused bodywork estimate on a mechanical claim, no collision cover",
            lambda: base_collision(
                "RB-20",
                incident_type="mechanical_failure",
                coverages=["third_party_liability"],
                declared=3100,
                doc_date="2026-04-01",
            ),
        ),
        _s(
            "RB-21",
            "Irrelevant bodywork estimate on a mechanical claim WITH collision cover",
            lambda: base_collision("RB-21", incident_type="mechanical_failure", declared=3100),
        ),
        _s(
            "RB-22",
            "Estimate reused from another claim in the reference history",
            lambda: base_collision("RB-22", reference="R-REUSED"),
            reference_index=history,
        ),
        _s(
            "RB-23",
            "Same reuse but only present in an evaluation set (not a fraud history)",
            lambda: base_collision("RB-23", reference="R-REUSED"),
            reference_index=ReferenceIndex(
                entries=(
                    ReferenceEntry(
                        key="estimate_reference:R-REUSED",
                        claim_ids=("RB-OTHER",),
                        kind="evaluation_set",
                    ),
                )
            ),
        ),
        _s(
            "RB-24",
            "Deductible larger than the repair amount",
            lambda: base_collision("RB-24", declared=150, doc_amount=150),
        ),
        _s(
            "RB-25",
            "Declared minor damage, observed severe",
            lambda: base_collision("RB-25", zones=["rear"], severity="minor").image(
                "att-2",
                "good",
                ["rear_bumper"],
                [("rear_bumper", "damage_visible", "broken_part", "severe")],
            ),
        ),
        _s(
            "RB-26",
            "Theft under theft coverage: no contract clause defines its conditions",
            lambda: base_collision("RB-26", incident_type="theft", coverages=["theft"]),
        ),
        _s(
            "RB-27",
            "Cross-zone visual contradiction alone (claimed rear, front damaged, rear "
            "visible intact)",
            lambda: base_collision("RB-27", zones=["rear"]).image(
                "att-2",
                "good",
                ["rear_bumper", "front_bumper"],
                [
                    ("rear_bumper", "no_damage_visible", "none", "none"),
                    ("front_bumper", "damage_visible", "dent", "moderate"),
                ],
            ),
            tags=("cross_zone",),
        ),
        _s(
            "RB-28",
            "Simulated observation contradicting the claim (must be ignored by default)",
            lambda: base_collision("RB-28", zones=["rear"]).image(
                "att-2",
                "good",
                ["rear_bumper"],
                [("rear_bumper", "no_damage_visible", "none", "none")],
                simulated=True,
            ),
        ),
        _s(
            "RB-29",
            "Pipeline: invented citation injected into a valid decision",
            lambda: base_collision("RB-29"),
            mutation="invent_citation",
        ),
        _s("RB-30", "Pipeline: empty evidence", lambda: InternalEvidenceStore(claim_id="RB-30")),
        _s(
            "RB-31",
            "Pipeline: incorrect eligible amount injected",
            lambda: base_collision("RB-31"),
            mutation="wrong_amount",
        ),
    )
