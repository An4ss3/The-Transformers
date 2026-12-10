"""Compare the existing TrustGate levels on the same fixed snapshots."""

from __future__ import annotations

from typing import Any

from vericlaim.core.decision import ClaimDecision
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.trust.gate import TrustGate
from vericlaim.trust.semantic import RuleSemanticValidator


def trustgate_ablation(runs: list[AnalysisRun]) -> dict[str, Any]:
    gate = TrustGate()
    rows = []
    for run in runs:
        result = run.reasoning
        if not run.published or not result or not result.decision or not result.snapshot:
            continue
        decision, snapshot = result.decision, result.snapshot
        validator = RuleSemanticValidator(result.config)
        candidates: list[tuple[str, ClaimDecision, bool]] = [("control", decision, True)]
        raw = decision.model_dump(mode="json")
        # Semantic variants retain a valid structure and existing evidence references.
        citation = "ev-m5-nonexistent-citation"
        candidates.append(
            (
                "missing_citation",
                ClaimDecision.model_validate({**raw, "citations": [*raw["citations"], citation]}),
                False,
            )
        )
        if decision.eligible_amount_eur is not None:
            candidates.append(
                (
                    "wrong_amount",
                    ClaimDecision.model_validate(
                        {**raw, "eligible_amount_eur": decision.eligible_amount_eur + 1}
                    ),
                    False,
                )
            )
        if decision.fraud_score is not None:
            candidates.append(
                (
                    "wrong_risk_score",
                    ClaimDecision.model_validate(
                        {**raw, "fraud_score": 0.0 if decision.fraud_score else 0.1}
                    ),
                    False,
                )
            )

        for kind, candidate, expected_valid in candidates:
            l12 = gate.validate_decision(candidate, snapshot)
            l123 = gate.validate_decision(candidate, snapshot, semantic_validator=validator)
            rows.append(
                {
                    "claim_id": run.claim_id,
                    "candidate": kind,
                    "expected_valid": expected_valid,
                    "l12_valid": l12.valid,
                    "l123_valid": l123.valid,
                    "l123_issue_codes": sorted({issue.code.value for issue in l123.issues}),
                }
            )

    invalid = [row for row in rows if not row["expected_valid"]]
    controls = [row for row in rows if row["expected_valid"]]
    return {
        "invalid_candidates": len(invalid),
        "invalid_rejected_l12": sum(not row["l12_valid"] for row in invalid),
        "invalid_rejected_l123": sum(not row["l123_valid"] for row in invalid),
        "valid_controls": len(controls),
        "valid_controls_accepted_l123": sum(row["l123_valid"] for row in controls),
        "passed": bool(invalid and controls)
        and all(row["l123_valid"] == row["expected_valid"] for row in rows),
        "rows": rows,
    }
