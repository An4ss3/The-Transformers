"""Official-style decision output (``RESULTS_EXPECTATIONS.md`` ``results/example-decision.json``).

The official example lists both evidence IDs and clause IDs in ``citations``. This
projection keeps the validated evidence IDs and appends the clause IDs derived from the
cited contract evidence (``cited_clause_ids``), so both views are available.
"""

from __future__ import annotations

from typing import Any

from vericlaim.evidence.clauses import cited_clause_ids
from vericlaim.reasoning.service import ReasoningResult


def official_decision(result: ReasoningResult) -> dict[str, Any] | None:
    decision = result.decision
    if decision is None or result.snapshot is None or not result.l3_validated:
        return None
    clauses = cited_clause_ids(decision.citations, result.snapshot.store.evidences)
    signals = [f"{s.rule_id}: {s.explanation}" for s in result.snapshot.store.fraud.signals]
    return {
        "claim_id": decision.claim_id,
        "decision": decision.coverage_decision.value,
        "route": decision.route.value,
        "fraud_score": decision.fraud_score,
        "fraud_risk": decision.fraud_risk.value,
        "fraud_assessment_status": decision.fraud_assessment_status.value,
        "fraud_concern_level": result.fraud_concern,
        "fraud_signals": signals,
        "eligible_amount_eur": decision.eligible_amount_eur,
        "citations": [*decision.citations, *clauses],
        "cited_clauses": list(clauses),
        "confidence": decision.confidence,
        "needs_human_review": decision.needs_human_review,
        "explanation": decision.explanation,
        "recommended_actions": [a.requested_information for a in result.recommended_actions],
        "validation_levels": [lvl.value for lvl in result.validation.levels_checked]
        if result.validation
        else [],
        "validation_status": result.validation_status,
        "hypothetical": result.hypothetical,
        "simulated_evidence_included": result.simulated_evidence_included,
    }
