"""Reasoning orchestration (M3.8): M2 handoff -> validated decision, for M4.

Flow: case evidence -> contract clause evidence -> analysis (retrieval, applicability,
CrossCheck, FraudDNA) -> enriched store (graph, consistency, fraud, prerequisites;
``analysis_status`` completed or partial) -> TrustGate snapshot (L1/L2) -> BlindJudge on
the snapshot only -> TrustGate L1/L2/L3 -> result with audit data and recommended actions.

Extraction output is never modified in place; original evidence IDs and provenance are
kept. No network call is made.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from vericlaim.consistency.crosscheck import ReferenceIndex
from vericlaim.consistency.graph import build_graph
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import AnalysisStatus, ErrorCode, SourceType, ValidationLevel
from vericlaim.core.errors import ContractViolationError, StructuredError
from vericlaim.core.relations import EvidenceGraph
from vericlaim.decision.blind_judge import NoEvidenceError, RuleBasedBlindJudge
from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.fraud.dna import ConcernLevel
from vericlaim.reasoning.advisor import RecommendedAction, recommend
from vericlaim.reasoning.analysis import (
    Analysis,
    analyze,
    consistency_issues,
    consistency_status,
    missing_requirements,
)
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig
from vericlaim.reasoning.facts import HYPOTHETICAL_KEY
from vericlaim.reasoning.replay import ReplayManifest, build_manifest
from vericlaim.retrieval.contract import Contract, load_contract
from vericlaim.trust.gate import TrustGate, ValidationResult
from vericlaim.trust.semantic import RuleSemanticValidator

COMPONENT = "reasoning-service"
L3 = ValidationLevel.L3_SEMANTIC
ValidationStatus = Literal["l3_validated", "rejected", "not_validated"]


class ReasoningResult(ContractModel):
    claim_id: NonEmptyStr
    status: Literal["decided", "rejected", "error"]
    """decided: decision passed TrustGate L1, L2 **and** L3 (``l3_validated`` is True);
    rejected: the candidate decision failed TrustGate; error: no decision."""
    decision: ClaimDecision | None = None
    rejected_decision: ClaimDecision | None = None
    validation: ValidationResult | None = None
    errors: tuple[StructuredError, ...] = ()
    snapshot: ValidatedEvidenceStore | None = None
    analysis: Analysis | None = None
    recommended_actions: tuple[RecommendedAction, ...] = ()
    replay: ReplayManifest | None = None
    hypothetical: bool = False
    simulated_evidence_included: bool = False
    excluded_simulated_evidence: tuple[str, ...] = ()
    notices: tuple[NonEmptyStr, ...] = ()
    latency_ms: float = 0.0
    config: ReasoningConfig = DEFAULT_CONFIG
    """Configuration the result was produced with (reused by What-If and replay)."""
    reference_index: ReferenceIndex | None = None
    """External reference history used for DOC-002, if any (reused by What-If)."""

    @property
    def graph(self) -> EvidenceGraph | None:
        return self.snapshot.store.graph if self.snapshot else None

    @property
    def l3_validated(self) -> bool:
        """True only for a decision that passed TrustGate L1, L2 and the M3 L3 validator.

        Use this, not M1's historical ``trust.gate.L3_IMPLEMENTED`` constant (which stays
        ``False`` because L3 is injected, not built into the gate).
        """
        return (
            self.status == "decided"
            and self.decision is not None
            and self.validation is not None
            and self.validation.valid
            and L3 in self.validation.levels_checked
        )

    @property
    def validation_status(self) -> ValidationStatus:
        if self.l3_validated:
            return "l3_validated"
        return "rejected" if self.status == "rejected" else "not_validated"

    @property
    def fraud_concern(self) -> ConcernLevel | None:
        """Internal concern band (low / intermediate / high / unknown).

        The official ``fraud_risk`` enum reports the intermediate band as ``low``; the
        route (human review) and this property keep it distinguishable.
        """
        return self.analysis.fraud_breakdown.concern_level if self.analysis else None


def _error(
    claim_id: str,
    message: str,
    t0: float,
    code: ErrorCode = ErrorCode.NEEDS_HUMAN_REVIEW,
    **extra: Any,
) -> ReasoningResult:
    return ReasoningResult(
        claim_id=claim_id,
        status="error",
        errors=(
            StructuredError(code=code, message=message, component=COMPONENT, recoverable=False),
        ),
        latency_ms=round((time.perf_counter() - t0) * 1000, 3),
        **extra,
    )


def _store_of(source: Any) -> InternalEvidenceStore:
    store = getattr(source, "store", source)
    if not isinstance(store, InternalEvidenceStore):
        raise TypeError("reason_claim expects an ExtractionHandoff or an InternalEvidenceStore")
    return store


def reason_claim(
    source: Any,
    *,
    config: ReasoningConfig = DEFAULT_CONFIG,
    contract: Contract | None = None,
    reference_index: ReferenceIndex | None = None,
    hypothetical: bool = False,
) -> ReasoningResult:
    t0 = time.perf_counter()
    store = _store_of(source)
    case = tuple(e for e in store.evidences if e.source_type is not SourceType.CONTRACT)
    # Evidence carrying What-If assumptions always yields a hypothetical result.
    hypothetical = hypothetical or any((e.attributes or {}).get(HYPOTHETICAL_KEY) for e in case)
    notices: list[str] = []
    if config.include_simulated_evidence:
        notices.append(
            "SIMULATED evidence included: results are for pipeline evaluation only, "
            "not real decisions or accuracy claims."
        )
    if hypothetical:
        notices.append("HYPOTHETICAL scenario: this is not a validated claim decision.")
    context = {"config": config, "reference_index": reference_index, "hypothetical": hypothetical}
    if not case:
        return _error(
            store.claim_id,
            "no case evidence: no decision can be justified",
            t0,
            notices=tuple(notices),
            **context,
        )
    contract = contract or load_contract()
    present = {e.evidence_id for e in store.evidences}
    evidences = (
        *store.evidences,
        *(e for e in contract.evidence() if e.evidence_id not in present),
    )
    facts, analysis = analyze(store.claim_id, evidences, config, reference_index=reference_index)
    if not facts.has_case_evidence:
        return _error(
            store.claim_id,
            "no usable case evidence (all evidence simulated and "
            "excluded, or outside the vocabulary)",
            t0,
            analysis=analysis,
            excluded_simulated_evidence=facts.excluded_simulated,
            notices=tuple(notices),
            **context,
        )
    missing = missing_requirements(analysis)
    enriched = InternalEvidenceStore(
        claim_id=store.claim_id,
        domain=store.domain,
        analysis_status=AnalysisStatus.PARTIAL
        if store.agent_failures
        else AnalysisStatus.COMPLETED,
        evidences=evidences,
        graph=build_graph(facts, analysis.crosscheck.findings, analysis.clauses),
        fraud=analysis.fraud,
        consistency_status=consistency_status(analysis),
        consistency_issues=consistency_issues(analysis),
        missing_evidence=(*store.missing_evidence, *missing),
        agent_failures=store.agent_failures,
        executions=store.executions,
    )
    gate = TrustGate()
    common = {
        "analysis": analysis,
        "simulated_evidence_included": config.include_simulated_evidence,
        "excluded_simulated_evidence": facts.excluded_simulated,
        "notices": tuple(notices),
        **context,
    }
    try:
        snapshot = gate.create_snapshot(enriched)
    except ContractViolationError as exc:
        return _error(
            store.claim_id,
            f"snapshot rejected by TrustGate: {exc}",
            t0,
            code=ErrorCode.SCHEMA_INVALID,
            **common,
        )
    judge = RuleBasedBlindJudge(config)
    try:
        decision = judge.decide(snapshot)
    except (NoEvidenceError, ValueError) as exc:
        return _error(
            store.claim_id,
            f"no valid decision could be built: {str(exc)[:300]}",
            t0,
            snapshot=snapshot,
            **common,
        )
    validation = gate.validate_decision(
        decision, snapshot, semantic_validator=RuleSemanticValidator(config)
    )
    actions = recommend(analysis, decision, missing)
    manifest = build_manifest(snapshot, decision, judge, config, contract, reference_index)
    latency = round((time.perf_counter() - t0) * 1000, 3)
    if not validation.valid or L3 not in validation.levels_checked:
        # A decision is never published unless the semantic validator actually ran.
        errors = validation.to_structured_errors() or (
            StructuredError(
                code=ErrorCode.NEEDS_HUMAN_REVIEW,
                message="TrustGate L3 semantic validation did not run",
                component=COMPONENT,
                recoverable=False,
            ),
        )
        return ReasoningResult(
            claim_id=store.claim_id,
            status="rejected",
            rejected_decision=decision,
            validation=validation,
            errors=errors,
            snapshot=snapshot,
            recommended_actions=actions,
            replay=manifest,
            latency_ms=latency,
            **common,
        )
    return ReasoningResult(
        claim_id=store.claim_id,
        status="decided",
        decision=decision,
        validation=validation,
        snapshot=snapshot,
        recommended_actions=actions,
        replay=manifest,
        latency_ms=latency,
        **common,
    )
