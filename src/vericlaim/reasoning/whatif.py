"""What-If Decision Engine (M3.10): counterfactual scenarios on a copy of the evidence.

A scenario never touches the original snapshot or decision (both are immutable; the
scenario builds a new store). Hypothetical evidence uses IDs ``ev-whatif-*``, carries
``attributes.hypothetical = true`` and ``provenance.extraction_method = derived_rule`` with
``rule_id = WHATIF``, and every scenario result has ``hypothetical = True`` plus a notice.
Hypothetical evidence must never be presented as a customer document.

Integrity rules: a scenario starts from **all** original case evidence (visual
observations included), changes only what the scenario states, and fabricates nothing
(an estimate without a date has no date; without a currency it has no currency, so the
amount is not compared). It reuses the original configuration and reference index unless
told otherwise, re-runs the full engine (rules, FraudDNA, BlindJudge, TrustGate L1-L3),
and lists every original material finding that the scenario no longer reports.
"""

from __future__ import annotations

from typing import Any, Literal

from vericlaim.agents.vocabulary import (
    QualityState,
    SemanticField,
    ValueStatus,
    ValueType,
    build_evidence,
    slug,
)
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.enums import ExtractionMethod, Severity, SourceType
from vericlaim.core.evidence import Evidence, Provenance
from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.facts import HYPOTHETICAL_KEY
from vericlaim.reasoning.replay import decision_digest
from vericlaim.reasoning.service import ReasoningResult, reason_claim
from vericlaim.retrieval.contract import Contract


class AddRepairEstimate(ContractModel):
    """A hypothetical repair estimate holding only the explicitly supplied values."""

    kind: Literal["add_repair_estimate"] = "add_repair_estimate"
    amount: float
    currency: str | None = None
    """Never assumed: without a currency the amount is not compared (FIN-001)."""
    amount_basis: Literal["TTC", "HT"] | None = None
    estimate_date: str | None = None
    parts: tuple[str, ...] = ()


class ReplaceValue(ContractModel):
    kind: Literal["replace_value"] = "replace_value"
    evidence_id: NonEmptyStr
    value: Any


class AddObservation(ContractModel):
    kind: Literal["add_observation"] = "add_observation"
    part: NonEmptyStr
    status: Literal["damage_visible", "no_damage_visible", "region_not_visible", "inconclusive"]
    damage_type: str = "unknown"
    severity: str = "unknown"
    image_quality: str = "good"


Change = AddRepairEstimate | ReplaceValue | AddObservation


class WhatIfComparison(ContractModel):
    scenario: tuple[Change, ...]
    original_claim_id: NonEmptyStr
    original: dict[str, Any]
    hypothetical: dict[str, Any]
    changed_fields: tuple[str, ...]
    result: ReasoningResult
    original_snapshot_digest: NonEmptyStr
    original_decision_digest: NonEmptyStr | None
    config_changed: bool = False
    """True when the scenario ran under a configuration other than the original's."""
    remaining_material_findings: tuple[NonEmptyStr, ...] = ()
    removed_material_findings: tuple[NonEmptyStr, ...] = ()
    """Rules with a material finding in the original that the scenario no longer reports
    (e.g. the contradicting value was replaced). Never silent: always listed here."""
    notice: NonEmptyStr = (
        "HYPOTHETICAL: scenario results are simulations on modified evidence, "
        "not validated claim decisions."
    )


def _provenance(anchor: str) -> Provenance:
    return Provenance(
        extraction_method=ExtractionMethod.DERIVED_RULE,
        source_format="what_if",
        rule_id="WHATIF",
        derived_from=(anchor,),
    )


def _hyp(
    evidence_id: str,
    source: SourceType,
    field: SemanticField,
    value: Any,
    value_type: ValueType,
    anchor: str,
    text: str,
    *,
    attachment_id: str | None = None,
    status: ValueStatus = ValueStatus.STATED,
    extra: dict[str, Any] | None = None,
) -> Evidence:
    return build_evidence(
        evidence_id=evidence_id,
        source_type=source,
        claim=f"[HYPOTHETICAL] {text}",
        confidence=1.0,
        confidence_basis="what_if_assumption",
        source_ref="what-if#scenario",
        field=field,
        value=value,
        value_type=value_type,
        value_status=status,
        quality=QualityState.SUFFICIENT,
        attachment_id=attachment_id,
        extra={HYPOTHETICAL_KEY: True, "source_category": "hypothetical", **(extra or {})},
        provenance=_provenance(anchor),
    )


def _apply(evidences: list[Evidence], change: Change, n: int) -> list[Evidence]:
    anchor = evidences[0].evidence_id
    att = f"att-whatif-{n}"
    if isinstance(change, AddRepairEstimate):
        new = [
            _hyp(
                f"ev-whatif-{n}-repair-amount",
                SourceType.PDF,
                SemanticField.REPAIR_AMOUNT,
                change.amount,
                ValueType.MONEY,
                anchor,
                f"Hypothetical repair estimate of {change.amount:g} "
                f"{change.currency or '(currency not stated)'}.",
                attachment_id=att,
                extra={
                    k: v
                    for k, v in (
                        ("currency", change.currency),
                        ("amount_basis", change.amount_basis),
                    )
                    if v is not None
                },
            )
        ]
        if change.estimate_date:
            new.append(
                _hyp(
                    f"ev-whatif-{n}-estimate-date",
                    SourceType.PDF,
                    SemanticField.ESTIMATE_DATE,
                    change.estimate_date,
                    ValueType.DATE,
                    anchor,
                    f"Hypothetical estimate date {change.estimate_date}.",
                    attachment_id=att,
                )
            )
        if change.parts:
            new.append(
                _hyp(
                    f"ev-whatif-{n}-repair-parts",
                    SourceType.PDF,
                    SemanticField.REPAIR_PARTS,
                    sorted(change.parts),
                    ValueType.LIST,
                    anchor,
                    "Hypothetical repair parts.",
                    attachment_id=att,
                )
            )
        return evidences + new
    if isinstance(change, ReplaceValue):
        target = next((e for e in evidences if e.evidence_id == change.evidence_id), None)
        if target is None or not target.attributes:
            raise ValueError(f"cannot replace unknown evidence {change.evidence_id}")
        attrs = dict(target.attributes)
        field = SemanticField(attrs["field"])
        extra = {
            k: v
            for k, v in attrs.items()
            if k
            not in {
                "vocabulary_version",
                "field",
                "value",
                "value_type",
                "value_status",
                "quality",
                "quality_reasons",
                "confidence_basis",
                "attachment_id",
                "provenance",
            }
        }
        # The replaced item leaves the scenario, so provenance anchors on an item that stays.
        anchor = next(e.evidence_id for e in evidences if e.evidence_id != change.evidence_id)
        replacement = _hyp(
            f"ev-whatif-{n}-{slug(change.evidence_id)}"[:110],
            target.source_type,
            field,
            change.value,
            ValueType(attrs["value_type"]),
            anchor,
            f"Hypothetical value {change.value!r} replacing {change.evidence_id}.",
            attachment_id=attrs.get("attachment_id"),
            extra=extra,
        )
        return [replacement if e.evidence_id == change.evidence_id else e for e in evidences]
    att_img = f"att-whatif-img-{n}"
    presence = {"damage_visible": True, "no_damage_visible": False}.get(change.status)
    return [
        *evidences,
        _hyp(
            f"ev-whatif-{n}-image-quality",
            SourceType.IMAGE,
            SemanticField.IMAGE_QUALITY,
            change.image_quality,
            ValueType.ENUM,
            anchor,
            "Hypothetical image quality.",
            attachment_id=att_img,
            status=ValueStatus.OBSERVED,
        ),
        _hyp(
            f"ev-whatif-{n}-visible-parts",
            SourceType.IMAGE,
            SemanticField.VISIBLE_PARTS,
            [change.part] if change.status != "region_not_visible" else [],
            ValueType.LIST,
            anchor,
            "Hypothetical visible parts.",
            attachment_id=att_img,
            status=ValueStatus.OBSERVED,
        ),
        _hyp(
            f"ev-whatif-{n}-obs-{slug(change.part)}",
            SourceType.IMAGE,
            SemanticField.DAMAGE_OBSERVATION,
            change.status,
            ValueType.OBSERVATION,
            anchor,
            f"Hypothetical observation: {change.status} on {change.part}.",
            attachment_id=att_img,
            status=ValueStatus.OBSERVED,
            extra={
                "observation_status": change.status,
                "damage_part": change.part,
                "damage_presence": presence,
                "damage_type": change.damage_type,
                "damage_severity": change.severity,
                "synthetic_rendering": False,
            },
        ),
    ]


def _summary(result: ReasoningResult) -> dict[str, Any]:
    d = result.decision or result.rejected_decision
    return {
        "status": result.status,
        "coverage_decision": d.coverage_decision.value if d else None,
        "route": d.route.value if d else None,
        "fraud_risk": d.fraud_risk.value if d else None,
        "fraud_score": d.fraud_score if d else None,
        "eligible_amount_eur": d.eligible_amount_eur if d else None,
    }


def _material(result: ReasoningResult) -> set[str]:
    if result.snapshot is None:
        return set()
    return {
        i.rule_id
        for i in result.snapshot.store.consistency_issues
        if i.rule_id and i.severity is Severity.HIGH
    }


def what_if(
    original: ReasoningResult,
    changes: tuple[Change, ...],
    *,
    config: ReasoningConfig | None = None,
    contract: Contract | None = None,
) -> WhatIfComparison:
    """Re-run the full engine on the original evidence plus ``changes``.

    ``config`` defaults to the original result's configuration, so simulated evidence
    included in the original stays included; the original reference index is reused.
    """
    if original.snapshot is None:
        raise ValueError("what-if needs an original result with a snapshot")
    if not changes:
        raise ValueError("what-if needs at least one change")
    run_config = config or original.config
    base = original.snapshot.store
    evidences = [e for e in base.evidences if e.source_type is not SourceType.CONTRACT]
    for n, change in enumerate(changes, start=1):
        evidences = _apply(evidences, change, n)
    store = InternalEvidenceStore(
        claim_id=base.claim_id,
        domain=base.domain,
        evidences=tuple(evidences),
        missing_evidence=tuple(m for m in base.missing_evidence if m.rule_id is None),
        agent_failures=base.agent_failures,
        executions=base.executions,
    )
    result = reason_claim(
        store,
        config=run_config,
        contract=contract,
        reference_index=original.reference_index,
        hypothetical=True,
    )
    before, after = _summary(original), _summary(result)
    original_decision = original.decision or original.rejected_decision
    previous_findings = _material(original)
    scenario_findings = _material(result)
    return WhatIfComparison(
        scenario=changes,
        original_claim_id=base.claim_id,
        original=before,
        hypothetical=after,
        changed_fields=tuple(k for k in before if before[k] != after[k]),
        result=result,
        original_snapshot_digest=original.snapshot.content_digest,
        original_decision_digest=decision_digest(original_decision) if original_decision else None,
        config_changed=run_config.config_hash() != original.config.config_hash(),
        removed_material_findings=tuple(sorted(previous_findings - scenario_findings)),
        remaining_material_findings=tuple(sorted(previous_findings & scenario_findings)),
    )
