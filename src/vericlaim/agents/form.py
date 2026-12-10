"""Deterministic Form Agent (M2.3).

Turns the normalized claim form and policy facts into vocabulary evidence. Every
value cites the JSON pointer it came from. A form "states" a value; it does not
make it true. No applicability, coverage or fraud judgement is made.
"""

from __future__ import annotations

import re
from typing import Any

from vericlaim.agents.common import (
    CONFIDENCE_FORM_FIELD,
    CONFIDENCE_FORM_TEXT_KEYWORD,
    AgentRun,
    RunState,
)
from vericlaim.agents.vocabulary import (
    QualityState,
    SemanticField,
    ValueStatus,
    ValueType,
    build_evidence,
    canonical_coverage,
    canonical_part,
    declared_severity,
    declared_zones,
)
from vericlaim.core.agent_result import AgentResult
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import ErrorCode, ExtractionMethod, SourceType
from vericlaim.core.evidence import Provenance
from vericlaim.ingestion.models import ClaimContext

AGENT_NAME = "form-agent"
CLAIM_FORMAT = "claim_json"
POLICY_FORMAT = "policy_register_json"


class FormAgent:
    def __init__(self, context: ClaimContext) -> None:
        self.context = context

    @property
    def name(self) -> str:
        return AGENT_NAME

    def run(self, claim: NormalizedClaim) -> AgentResult:
        return self.run_detailed(claim).result

    # ------------------------------------------------------------------------------------
    def _form(
        self,
        state: RunState,
        field: SemanticField,
        canonical_path: str,
        *,
        value: Any,
        value_type: ValueType,
        claim_text: str,
        status: ValueStatus = ValueStatus.STATED,
        extra: dict[str, Any] | None = None,
        method: ExtractionMethod = ExtractionMethod.FORM_FIELD,
        confidence: float = CONFIDENCE_FORM_FIELD,
        basis: str = "fixed_rule:form_field",
        id_suffix: str | None = None,
        quality: QualityState = QualityState.SUFFICIENT,
        reasons: tuple[str, ...] = (),
    ) -> None:
        source = self.context.source_of(canonical_path)
        if source is None:
            state.error(ErrorCode.EXTRACTION_FAILED, f"no source pointer for {canonical_path}")
            return
        state.evidences.append(
            build_evidence(
                evidence_id=f"ev-form-{id_suffix or field.value.replace('_', '-')}",
                source_type=SourceType.FORM,
                claim=claim_text,
                confidence=confidence,
                confidence_basis=basis,
                source_ref=f"{self.context.source_file}#{source.pointer}",
                field=field,
                value=value,
                value_type=value_type,
                value_status=status,
                quality=quality,
                quality_reasons=reasons,
                extra={"source_category": "claim_form", **(extra or {})},
                provenance=Provenance(
                    extraction_method=method,
                    source_format=CLAIM_FORMAT,
                    field_name=canonical_path,
                    extracted_value=source.raw_value,
                    source_location=source.pointer,
                ),
            )
        )

    def run_detailed(self, claim: NormalizedClaim) -> AgentRun:
        state = RunState(agent_name=AGENT_NAME)
        if claim != self.context.claim:
            state.error(ErrorCode.INVALID_INPUT, "claim does not match the ingestion context")
            return state.finish()
        incident = claim.incident
        f = SemanticField
        self._form(
            state,
            f.CLAIM_ID,
            "claim_id",
            value=claim.claim_id,
            value_type=ValueType.IDENTIFIER,
            claim_text=f"The claim form identifies the claim as {claim.claim_id}.",
        )
        self._form(
            state,
            f.INCIDENT_DATE,
            "incident.date",
            value=incident.date.isoformat(),
            value_type=ValueType.DATE,
            claim_text=f"The claim form states the incident date {incident.date.isoformat()}.",
        )
        source_type = self.context.source_of("incident.incident_type")
        if source_type is not None:
            if incident.incident_type is not None:
                self._form(
                    state,
                    f.INCIDENT_TYPE,
                    "incident.incident_type",
                    value=incident.incident_type.value,
                    value_type=ValueType.ENUM,
                    claim_text="The claim form declares the incident type "
                    f"'{incident.incident_type.value}'.",
                )
            else:
                self._form(
                    state,
                    f.INCIDENT_TYPE,
                    "incident.incident_type",
                    value=None,
                    value_type=ValueType.ENUM,
                    status=ValueStatus.UNRECOGNIZED,
                    extra={"raw_value": source_type.raw_value},
                    quality=QualityState.PARTIAL,
                    reasons=("declared value is outside the incident-type vocabulary",),
                    claim_text="The claim form declares an incident type "
                    f"'{source_type.raw_value}' that is not in the vocabulary.",
                )
        if incident.description:
            self._form(
                state,
                f.INCIDENT_DESCRIPTION,
                "incident.description",
                value=incident.description,
                value_type=ValueType.TEXT,
                claim_text=f'The claim form describes the incident as: "{incident.description}"',
            )
            self._declared_damage(state, incident.description)
        if incident.location:
            self._form(
                state,
                f.INCIDENT_LOCATION,
                "incident.location",
                value=incident.location,
                value_type=ValueType.TEXT,
                claim_text=f'The claim form states the incident location "{incident.location}".',
            )
        amount = claim.financials.declared_amount
        if amount is not None:
            self._form(
                state,
                f.DECLARED_AMOUNT,
                "financials.declared_amount",
                value=amount,
                value_type=ValueType.MONEY,
                extra={"currency": "EUR", "currency_basis": "source field name suffix _eur"},
                claim_text=f"The claim form declares an estimated amount of {amount:g} EUR.",
            )
        if claim.declared_at is not None:
            stamp = claim.declared_at.strftime("%Y-%m-%dT%H:%M:%SZ")
            self._form(
                state,
                f.DECLARED_AT,
                "declared_at",
                value=stamp,
                value_type=ValueType.DATETIME,
                claim_text=f"The claim was declared at {stamp} (UTC).",
            )
        if claim.reported_by:
            self._form(
                state,
                f.REPORTED_BY,
                "reported_by",
                value=claim.reported_by,
                value_type=ValueType.TEXT,
                claim_text=f"The claim form states it was reported by {claim.reported_by}.",
            )
        self._policy(state, claim)
        return state.finish()

    # ------------------------------------------------------------------------------------
    def _declared_damage(self, state: RunState, description: str) -> None:
        f = SemanticField
        zones = declared_zones(description)
        if zones:
            self._form(
                state,
                f.DECLARED_DAMAGE_ZONES,
                "incident.description",
                value=sorted({z for z, _ in zones}),
                value_type=ValueType.LIST,
                extra={"matched_text": [m for _, m in zones]},
                method=ExtractionMethod.DETERMINISTIC_PARSER,
                confidence=CONFIDENCE_FORM_TEXT_KEYWORD,
                basis="fixed_rule:form_keyword",
                claim_text="The incident description explicitly mentions damage zone(s): "
                f"{', '.join(sorted({z for z, _ in zones}))}.",
            )
        clauses = [c for c in re.split(r"[,;.]|\bet\b|\band\b", description) if c.strip()]
        parts = [(canonical_part(c), c.strip()) for c in clauses]
        found = [(p, c) for p, c in parts if p]
        if found:
            self._form(
                state,
                f.DECLARED_DAMAGE_PARTS,
                "incident.description",
                value=sorted({p for p, _ in found}),
                value_type=ValueType.LIST,
                extra={"raw_values": [c for _, c in found]},
                method=ExtractionMethod.DETERMINISTIC_PARSER,
                confidence=CONFIDENCE_FORM_TEXT_KEYWORD,
                basis="fixed_rule:form_keyword",
                claim_text="The incident description explicitly names damaged part(s): "
                f"{', '.join(sorted({p for p, _ in found}))}.",
            )
        severity = declared_severity(description)
        if severity:
            self._form(
                state,
                f.DECLARED_DAMAGE_SEVERITY,
                "incident.description",
                value=severity[0],
                value_type=ValueType.ENUM,
                extra={"matched_text": severity[1]},
                method=ExtractionMethod.DETERMINISTIC_PARSER,
                confidence=CONFIDENCE_FORM_TEXT_KEYWORD,
                basis="fixed_rule:form_keyword",
                claim_text=f"The incident description states the damage severity as "
                f"'{severity[1]}' (canonical: {severity[0]}).",
            )

    def _policy(self, state: RunState, claim: NormalizedClaim) -> None:
        f = SemanticField
        policy = claim.policy
        self._form(
            state,
            f.POLICY_ID,
            "policy.policy_id",
            value=policy.policy_id,
            value_type=ValueType.IDENTIFIER,
            extra={"policy_resolution": self.context.policy_resolution},
            claim_text=f"The claim references policy {policy.policy_id}.",
        )
        if policy.coverage_label:
            canonical = canonical_coverage(policy.coverage_label)
            self._form(
                state,
                f.POLICY_COVERAGES,
                "policy.coverage_label",
                value=[canonical] if canonical else None,
                value_type=ValueType.LIST,
                status=ValueStatus.STATED if canonical else ValueStatus.UNRECOGNIZED,
                extra={
                    "raw_values": [policy.coverage_label],
                    "source_category": "claim_form_embedded_policy",
                },
                quality=QualityState.SUFFICIENT if canonical else QualityState.PARTIAL,
                reasons=() if canonical else ("coverage label not in vocabulary",),
                id_suffix="embedded-policy-coverages",
                claim_text=f'The claim form states the coverage "{policy.coverage_label}".',
            )
        if policy.deductible_eur is not None:
            self._form(
                state,
                f.POLICY_DEDUCTIBLE,
                "policy.deductible_eur",
                value=policy.deductible_eur,
                value_type=ValueType.MONEY,
                extra={"currency": "EUR", "source_category": "claim_form_embedded_policy"},
                id_suffix="embedded-policy-deductible",
                claim_text=f"The claim form states a deductible of {policy.deductible_eur:g} EUR.",
            )
        record = self.context.policy_record
        if record is None:
            return
        facts: list[tuple[SemanticField, str, Any, ValueType, str, dict[str, Any]]] = []
        if record.product:
            facts.append(
                (
                    f.POLICY_PRODUCT,
                    "product",
                    record.product,
                    ValueType.TEXT,
                    f"Policy {record.policy_id} is product '{record.product}'.",
                    {},
                )
            )
        if record.effective_from:
            facts.append(
                (
                    f.POLICY_START_DATE,
                    "effective_from",
                    record.effective_from.isoformat(),
                    ValueType.DATE,
                    f"Policy {record.policy_id} is effective from "
                    f"{record.effective_from.isoformat()}.",
                    {},
                )
            )
        if record.effective_to:
            facts.append(
                (
                    f.POLICY_END_DATE,
                    "effective_to",
                    record.effective_to.isoformat(),
                    ValueType.DATE,
                    f"Policy {record.policy_id} is effective until "
                    f"{record.effective_to.isoformat()}.",
                    {},
                )
            )
        canon = [canonical_coverage(c) for c in record.coverages]
        facts.append(
            (
                f.POLICY_COVERAGES,
                "coverage",
                [c for c in canon if c],
                ValueType.LIST,
                f"Policy {record.policy_id} lists the coverages: "
                f"{', '.join(record.coverages) or 'none'}.",
                {
                    "raw_values": list(record.coverages),
                    "unrecognized_values": [
                        r for r, c in zip(record.coverages, canon, strict=True) if c is None
                    ],
                },
            )
        )
        if record.deductible_eur is not None:
            facts.append(
                (
                    f.POLICY_DEDUCTIBLE,
                    "deductible_eur",
                    record.deductible_eur,
                    ValueType.MONEY,
                    f"Policy {record.policy_id} states a deductible of "
                    f"{record.deductible_eur:g} EUR.",
                    {"currency": "EUR"},
                )
            )
        for field, key, value, value_type, text, extra in facts:
            pointer = f"{record.pointer}/{key}"
            unrecognized = bool(extra.get("unrecognized_values"))
            state.evidences.append(
                build_evidence(
                    evidence_id="ev-policy-record-"
                    + field.value.removeprefix("policy_").replace("_", "-"),
                    source_type=SourceType.FORM,
                    claim=text,
                    confidence=CONFIDENCE_FORM_FIELD,
                    confidence_basis="fixed_rule:policy_register_field",
                    source_ref=f"{record.source_file}#{pointer}",
                    field=field,
                    value=value,
                    value_type=value_type,
                    quality=QualityState.PARTIAL if unrecognized else QualityState.SUFFICIENT,
                    quality_reasons=("some coverage labels are outside the vocabulary",)
                    if unrecognized
                    else (),
                    extra={
                        "source_category": "policy_record",
                        "policy_id": record.policy_id,
                        **extra,
                    },
                    provenance=Provenance(
                        extraction_method=ExtractionMethod.FORM_FIELD,
                        source_format=POLICY_FORMAT,
                        field_name=key,
                        extracted_value=list(record.coverages) if key == "coverage" else value,
                        source_location=pointer,
                    ),
                )
            )
