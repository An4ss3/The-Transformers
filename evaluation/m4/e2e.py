"""End-to-end runs of the official claims through the M4 coordinator.

This is evaluation code: it is the only place where the official expected results are
read, and only to compare them with what the application produced. Production code
(``vericlaim.pipeline``, ``vericlaim.api``, ``app/``) never reads them.

Each row records the execution mode and the actual provenance of the image evidence:

* ``deterministic``: deterministically extracted form/document evidence; no image
  observation (vision reported as not observed); no provider.
* ``simulation``: the same deterministic form/document extraction run at runtime, plus a
  runtime ``MockProvider`` scripted from ``tests/fixtures/m2/simulated_vision_responses.json``
  (content-keyed). Image evidence is SIMULATED. This is **not** the prebuilt handoff
  fixtures, which are evaluated separately by ``scripts/m3_evaluate.py``.
* ``live``: genuine Gemini calls through ``BudgetedProvider`` (only with explicit opt-in).
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Any

from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.evidence.clauses import cited_clause_ids
from vericlaim.pipeline import exports
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import EXTRACTION_MODE, AnalysisRequest, AnalysisRun, RunMode

OFFICIAL_LABELS = REPO_ROOT / "data" / "synthetic-dataset" / "expected-results.json"
BRIEF_AMOUNTS = {"CLM-SYN-001": 1550.0}
"""Eligible amount stated in RESULTS_EXPECTATIONS.md (1850 EUR estimate - 300 EUR deductible);
the label file itself has no amount field."""
SOURCE = {
    RunMode.DETERMINISTIC: "deterministic raw extraction; no image observation",
    RunMode.SIMULATION: "runtime M2 extraction + runtime MockProvider (SIMULATED vision)",
    RunMode.LIVE: "genuine Gemini inference through BudgetedProvider",
}


def labels() -> dict[str, dict[str, Any]]:
    return {e["claim_id"]: e for e in json.loads(OFFICIAL_LABELS.read_text(encoding="utf-8"))}


def row(run: AnalysisRun, expected: dict[str, Any] | None) -> dict[str, Any]:
    r = run.reasoning
    d = r.decision if r else None
    candidate = d or (r.rejected_decision if r else None)
    clauses = (
        sorted(cited_clause_ids(candidate.citations, r.snapshot.store.evidences))
        if candidate and r and r.snapshot
        else []
    )
    official = exports.decision_output(run)
    evidences = r.snapshot.store.evidences if r and r.snapshot else ()
    image_source = SOURCE[run.execution.requested_mode]
    if run.execution.requested_mode is RunMode.LIVE and not run.execution.live_inference:
        image_source = "no live inference"
    out: dict[str, Any] = {
        "claim_id": run.claim_id,
        "run_status": run.status.value,
        "marker": run.marker,
        "requested_mode": run.execution.requested_mode.value,
        "image_evidence_source": image_source,
        "simulated": run.simulated,
        "live_inference": run.execution.live_inference,
        "live_complete": run.execution.live_complete,
        "live_status": run.execution.live_status,
        "reevaluated_from_handoff": run.execution.reevaluated_from_handoff,
        "model": run.execution.model,
        "external_requests": run.execution.external_requests,
        "attempts_used": run.execution.attempts_used,
        "budget_scope": run.execution.budget_scope,
        "budget_attempts_used_total": run.execution.budget_attempts_used_total,
        "refused_calls": run.execution.refused_calls,
        "provider_calls": [
            {
                "task": c.task,
                "outcome": c.outcome,
                "attempts": c.attempts,
                "http_status": c.http_status,
                "latency_ms": c.latency_ms,
                "prompt_tokens": c.prompt_tokens,
                "output_tokens": c.output_tokens,
                "total_tokens": c.total_tokens,
            }
            for c in (run.handoff.provider_calls if run.handoff else ())
        ],
        "total_tokens": sum(
            c.total_tokens or 0 for c in (run.handoff.provider_calls if run.handoff else ())
        ),
        "agents": {m.agent: m.status for m in run.modalities},
        "evidence_counts": {
            "total": len(evidences),
            "case": sum(1 for e in evidences if e.source_type.value != "contract"),
            "by_source": {
                s: sum(1 for e in evidences if e.source_type.value == s)
                for s in ("form", "pdf", "image", "contract")
            },
            "simulated": sum(1 for e in evidences if (e.provenance() and e.provenance().simulated)),
        },
        "coverage": d.coverage_decision.value if d else None,
        "route": d.route.value if d else None,
        "fraud_risk": d.fraud_risk.value if d else None,
        "fraud_status": d.fraud_assessment_status.value if d else None,
        "fraud_score": d.fraud_score if d else None,
        "fraud_concern": r.fraud_concern if r else None,
        "eligible_amount_eur": d.eligible_amount_eur if d else None,
        "cited_clauses": clauses,
        "validation_status": run.validation_status,
        "levels_checked": [lvl.value for lvl in r.validation.levels_checked]
        if r and r.validation
        else [],
        "official_output_published": official is not None,
        "official_output_keys_ok": official is not None
        and tuple(official) == exports.DECISION_KEYS,
        "evidence_store_schema_valid": _schema_ok(run),
        "extraction_ms": run.timings_ms.get("extraction_ms"),
        "reasoning_ms": run.timings_ms.get("reasoning_ms"),
        "total_ms": run.timings_ms.get("total_ms"),
        "errors": [f"{e.code.value}: {e.message}" for e in run.errors],
        "missing_information": [m.description for m in run.missing_evidence],
    }
    if expected is not None:
        checks = {
            "coverage": out["coverage"] == expected["coverage_decision"],
            "route": out["route"] == expected["route"],
            "fraud_risk": out["fraud_risk"] == expected["fraud_risk"],
            "citations": set(expected["required_citations"]) <= set(clauses),
            "l3_validated": out["validation_status"] == "l3_validated",
            "published": out["official_output_published"],
        }
        if run.claim_id in BRIEF_AMOUNTS:
            checks["eligible_amount"] = out["eligible_amount_eur"] == BRIEF_AMOUNTS[run.claim_id]
        out["expected"] = {
            "coverage": expected["coverage_decision"],
            "route": expected["route"],
            "fraud_risk": expected["fraud_risk"],
            "required_citations": expected["required_citations"],
            **(
                {"eligible_amount_eur": BRIEF_AMOUNTS[run.claim_id]}
                if run.claim_id in BRIEF_AMOUNTS
                else {}
            ),
        }
        out["checks"] = checks
        out["mismatches"] = [k for k, ok in checks.items() if not ok]
        out["correct"] = not out["mismatches"]
    return out


def _schema_ok(run: AnalysisRun) -> bool:
    try:
        exports.evidence_store_output(run)
    except exports.ExportError:
        return False
    return True


def run_e2e(
    mode: RunMode,
    *,
    coordinator: Coordinator | None = None,
    claim_ids: list[str] | None = None,
    confirm_live_synthetic: bool = False,
    max_attempts: int | None = None,
) -> tuple[dict[str, Any], list[AnalysisRun]]:
    """Analyze each claim once; return the report and the runs (for decision files).

    Live mode uses ONE provider for the whole benchmark: ``max_attempts`` is a global cap on
    outbound attempts (retries included) across all claims, defaulting to the planned worst
    case. Once it is reached, further calls are refused without being sent and recorded.
    """
    coord = coordinator or Coordinator()
    expected = labels()
    ids = claim_ids or [c.claim_id for c in coord.catalog()]
    session = None
    budget: dict[str, Any] | None = None
    if mode is RunMode.LIVE and confirm_live_synthetic:
        plan = coord.benchmark_plan(ids)
        cap = plan["worst_case_attempts"] if max_attempts is None else max_attempts
        session = coord.live_session(cap)
        budget = {
            "scope": "global (whole benchmark, retries included)",
            "max_attempts": cap,
            "planned_worst_case": plan["worst_case_attempts"],
            "image_requests": plan["image_requests"],
            "document_requests_max": plan["document_requests_max"],
            "provider_available": session.provider is not None,
            "unavailable_reason": session.unavailable,
        }
    rows = []
    runs: list[AnalysisRun] = []
    for claim_id in ids:
        run = coord.analyze(
            AnalysisRequest(
                claim_id=claim_id,
                mode=mode,
                confirm_live_synthetic=confirm_live_synthetic,
            ),
            live_session=session,
        )
        runs.append(run)
        rows.append(row(run, expected.get(claim_id)))
    if budget is not None and session is not None:
        budget["attempts_used"] = session.used_attempts
        budget["refused_calls"] = session.provider.refused_calls if session.provider else 0
    report = _report(mode, rows)
    if budget is not None:
        report["live_budget"] = budget
    return report, runs


def reevaluate(
    directory: Path, *, coordinator: Coordinator | None = None
) -> tuple[dict[str, Any], list[AnalysisRun]]:
    """Re-run M3 offline on saved handoffs (``*.handoff.json``); no provider is created."""
    coord = coordinator or Coordinator()
    expected = labels()
    rows, runs = [], []
    modes = set()
    for path in sorted(directory.glob("*.handoff.json")):
        handoff = ExtractionHandoff.model_validate_json(path.read_text(encoding="utf-8"))
        mode = next(m for m, e in EXTRACTION_MODE.items() if e is handoff.mode)
        modes.add(mode)
        run = coord.reason_handoff(handoff, mode)
        runs.append(run)
        rows.append(row(run, expected.get(run.claim_id)))
    if len(modes) != 1:
        raise ValueError(f"expected handoffs of one mode in {directory}, found {sorted(modes)}")
    report = _report(modes.pop(), rows)
    report["reevaluated_from_handoffs"] = True
    report["new_external_requests"] = 0
    report["notice"] += (
        " Re-evaluated offline from saved handoffs: no new model call; external_requests, "
        "attempts and tokens are the values recorded during the original run."
    )
    return report, runs


def _report(mode: RunMode, rows: list[dict[str, Any]]) -> dict[str, Any]:
    labelled = [r for r in rows if "checks" in r]
    lat = sorted(r["total_ms"] for r in rows if r["total_ms"] is not None)
    report = {
        "format": "vericlaim.e2e.v1",
        "notice": "End-to-end run of the official synthetic claims. Known development labels; "
        "not a measure of real-world accuracy.",
        "mode": mode.value,
        "image_evidence_source": SOURCE[mode],
        "external_requests": sum(r["external_requests"] for r in rows),
        "attempts_used": sum(r["attempts_used"] or 0 for r in rows),
        "total_tokens": sum(r["total_tokens"] for r in rows),
        "summary": {
            "claims": len(rows),
            "labelled": len(labelled),
            "correct": sum(r["correct"] for r in labelled),
            "mismatches": {r["claim_id"]: r["mismatches"] for r in labelled if r["mismatches"]},
            "published": sum(r["official_output_published"] for r in rows),
            "l3_validated": sum(r["validation_status"] == "l3_validated" for r in rows),
            "evidence_store_schema_valid": sum(r["evidence_store_schema_valid"] for r in rows),
            "total_ms_mean": round(statistics.mean(lat), 3) if lat else None,
            "total_ms_max": round(lat[-1], 3) if lat else None,
        },
        "rows": rows,
    }
    if mode is RunMode.LIVE:
        calls = [c for r in rows for c in r["provider_calls"]]
        report["summary"]["live_execution"] = {
            "notice": "requested mode is live for every claim; this is what actually ran",
            **{
                s: sum(r["live_status"] == s for r in rows)
                for s in ("live_complete", "live_partial", "live_failed", "not_required")
            },
            "provider_calls": len(calls),
            "provider_calls_succeeded": sum(c["outcome"] == "success" for c in calls),
        }
    return report


def write(report: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    suffix = "-reevaluated" if report.get("reevaluated_from_handoffs") else ""
    path = out_dir / f"e2e-{report['mode']}{suffix}.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return path
