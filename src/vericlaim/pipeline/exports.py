"""M4.7 exports: official outputs, application analysis, audit manifest, diagnostics.

* ``decision_output`` follows ``RESULTS_EXPECTATIONS.md`` (the example decision keys plus
  ``fraud_risk``). It is produced **only** for a published run (status ``decided``, L3
  validated, not hypothetical); otherwise it returns ``None`` and callers export
  ``diagnostic_output`` instead. Application metadata (concern band, validation status,
  simulation markers) never enters this strict file; it is in ``analysis_output``.
* ``evidence_store_output`` is the official EvidenceStore projection, validated against
  ``contracts/evidence-store.schema.json``.
* Filenames carry the run's provenance marker (DETERMINISTIC, SIMULATED, LIVE, LIVE-PARTIAL,
  LIVE-DEGRADED, LIVE-NO-CALL). Hypothetical outputs carry HYPOTHETICAL, so actual,
  simulated and hypothetical outputs are never confused.
"""

from __future__ import annotations

from typing import Any

from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.evidence.official import official_schema_issues
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.reasoning.output import official_decision
from vericlaim.reasoning.whatif import WhatIfComparison

DECISION_KEYS = (
    "claim_id",
    "decision",
    "route",
    "fraud_score",
    "fraud_risk",
    "fraud_signals",
    "eligible_amount_eur",
    "citations",
    "confidence",
    "needs_human_review",
    "explanation",
)
"""Official example keys (RESULTS_EXPECTATIONS.md) plus ``fraud_risk``: the brief lists
fraud risk as mandatory, and ``fraud_score`` is ``null`` when the assessment is
incomplete (an unknown score is never reported as 0)."""


class ExportError(ValueError):
    pass


def filename(run: AnalysisRun, kind: str) -> str:
    return f"{run.claim_id}_{kind}_{run.marker}_{run.run_id}.json"


def decision_output(run: AnalysisRun) -> dict[str, Any] | None:
    """Strict official-format decision, or ``None`` when nothing may be published."""
    if not run.published or run.reasoning is None:
        return None
    full = official_decision(run.reasoning)
    if full is None:
        return None
    return {key: full[key] for key in DECISION_KEYS}


def _store(run: AnalysisRun) -> InternalEvidenceStore | None:
    if run.reasoning and run.reasoning.snapshot:
        return run.reasoning.snapshot.store
    return run.handoff.store if run.handoff else None


def evidence_store_output(run: AnalysisRun) -> dict[str, Any]:
    """Official EvidenceStore JSON; raises ExportError if it violates the official schema."""
    store = _store(run)
    if store is None:
        raise ExportError("no evidence store: the claim was not extracted")
    payload = store.to_official().to_official_dict()
    issues = official_schema_issues(payload)
    if issues:
        raise ExportError("; ".join(i.message for i in issues[:5]))
    return payload


def _validation(run: AnalysisRun) -> dict[str, Any] | None:
    r = run.reasoning
    if r is None or r.validation is None:
        return None
    return {
        "valid": r.validation.valid,
        "levels_checked": [lvl.value for lvl in r.validation.levels_checked],
        "issues": [
            {"level": i.level.value, "code": i.code.value, "path": i.path, "message": i.message}
            for i in r.validation.issues
        ],
    }


def markers(run: AnalysisRun) -> dict[str, Any]:
    r = run.reasoning
    return {
        "marker": run.marker,
        "requested_mode": run.execution.requested_mode.value,
        "simulated": run.simulated,
        "live_inference": run.execution.live_inference,
        "hypothetical": bool(r and r.hypothetical),
        "published": run.published,
        "validation_status": run.validation_status,
    }


def analysis_output(run: AnalysisRun) -> dict[str, Any]:
    """Application analysis (envelope + markers); not an official format."""
    r = run.reasoning
    return {
        "format": "vericlaim.analysis.v1",
        "notice": "Application analysis export. The official decision is the separate "
        "decision file, produced only for an L3-validated run.",
        **markers(run),
        "official_decision": decision_output(run),
        "fraud_concern_level": r.fraud_concern if r else None,
        "run": run.model_dump(mode="json"),
    }


def diagnostic_output(run: AnalysisRun) -> dict[str, Any]:
    """Structured diagnostics for a run that has no publishable decision."""
    r = run.reasoning
    rejected = r.rejected_decision if r else None
    return {
        "format": "vericlaim.diagnostic.v1",
        "notice": "NO VALIDATED DECISION. This file explains why; it is not a claim decision.",
        "claim_id": run.claim_id,
        "run_id": run.run_id,
        "status": run.status.value,
        **markers(run),
        "errors": [e.model_dump(mode="json") for e in run.errors],
        "validation": _validation(run),
        "rejected_candidate": (
            {"REJECTED_NOT_A_DECISION": True, **rejected.model_dump(mode="json")}
            if rejected
            else None
        ),
        "missing_evidence": [m.model_dump(mode="json") for m in run.missing_evidence],
    }


def _schema_versions(run: AnalysisRun) -> list[str]:
    found: set[str] = set()
    for e in run.handoff.store.evidences if run.handoff else ():
        attrs = e.attributes or {}
        for key in ("schema_version", "generation_schema_version"):
            if isinstance(attrs.get(key), str):
                found.add(f"{key}={attrs[key]}")
    return sorted(found)


def audit_output(run: AnalysisRun) -> dict[str, Any]:
    """Audit trail and replay manifest. Holds no credential and no document content."""
    h, r = run.handoff, run.reasoning
    return {
        "format": "vericlaim.audit.v1",
        "claim_id": run.claim_id,
        "run_id": run.run_id,
        "created_at": run.created_at.isoformat(),
        "status": run.status.value,
        **markers(run),
        "execution": run.execution.model_dump(mode="json"),
        "stages": [s.model_dump(mode="json") for s in run.stages],
        "timings_ms": run.timings_ms,
        "agents": [
            {
                "agent": a.agent_name,
                "status": a.status.value,
                "evidence": len(a.evidence_ids),
                "errors": [f"{e.code.value}: {e.message}" for e in a.errors],
                "provider": a.metadata.provider,
                "model": a.metadata.model,
                "simulated": a.metadata.simulated,
                "latency_ms": a.metadata.latency_ms,
                "skip_reason": a.skip_reason,
            }
            for a in (h.agents if h else ())
        ],
        "provider_calls": [
            c.model_dump(
                mode="json",
                include={
                    "request_id",
                    "task",
                    "provider",
                    "model",
                    "simulated",
                    "outcome",
                    "attempts",
                    "latency_ms",
                    "http_status",
                    "total_tokens",
                },
            )
            for c in (h.provider_calls if h else ())
        ],
        "schema_versions": _schema_versions(run),
        "snapshot_digest": r.snapshot.content_digest if r and r.snapshot else None,
        "replay_manifest": r.replay.model_dump(mode="json") if r and r.replay else None,
        "reasoning_config": {
            "rules_version": r.config.rules_version,
            "scoring_version": r.config.scoring_version,
            "config_hash": r.config.config_hash(),
            "include_simulated_evidence": r.config.include_simulated_evidence,
        }
        if r
        else None,
        "validation": _validation(run),
        "limits": "Replay proves that the same snapshot, contract and configuration give the "
        "same decision. It does not authenticate the source documents or the contents of an "
        "external claim-history index.",
    }


def graph_output(run: AnalysisRun) -> dict[str, Any] | None:
    r = run.reasoning
    if r is None or r.graph is None:
        return None
    return {"claim_id": run.claim_id, "run_id": run.run_id, **r.graph.model_dump(mode="json")}


def whatif_output(run: AnalysisRun, comparison: WhatIfComparison) -> dict[str, Any]:
    """Hypothetical scenario export. Never contains an official decision."""
    result = comparison.result
    return {
        "format": "vericlaim.whatif.v1",
        "HYPOTHETICAL_SCENARIO": True,
        "notice": comparison.notice,
        "claim_id": run.claim_id,
        "original_run_id": run.run_id,
        "changes": [c.model_dump(mode="json") for c in comparison.scenario],
        "original": comparison.original,
        "hypothetical_outcome": comparison.hypothetical,
        "changed_fields": list(comparison.changed_fields),
        "remaining_material_findings": list(comparison.remaining_material_findings),
        "removed_material_findings": list(comparison.removed_material_findings),
        "config_changed": comparison.config_changed,
        "original_snapshot_digest": comparison.original_snapshot_digest,
        "original_decision_digest": comparison.original_decision_digest,
        "hypothetical_validation_status": result.validation_status,
        "hypothetical_explanation": (result.decision or result.rejected_decision).explanation
        if (result.decision or result.rejected_decision)
        else None,
    }


def whatif_filename(run: AnalysisRun) -> str:
    return f"{run.claim_id}_whatif_HYPOTHETICAL_{run.run_id}.json"
