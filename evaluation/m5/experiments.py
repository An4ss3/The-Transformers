"""M5.5 / M5.7 experiments, all offline. Each receives identical evidence across arms."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from evaluation.m3.runner import ablation as m3_ablation
from evaluation.m3.runner import run_official as m3_run_official
from evaluation.m3.runner import run_scenarios as m3_run_scenarios
from evaluation.m4.e2e import labels as official_labels
from evaluation.m5.common import binary, latency, offline_coordinator, ratio
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import CoverageDecision, Route, ValidationLevel
from vericlaim.core.fraud import FraudAssessment
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRequest, AnalysisRun, RunMode
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig, Thresholds
from vericlaim.reasoning.service import reason_claim
from vericlaim.reasoning.whatif import AddRepairEstimate, what_if
from vericlaim.trust.gate import TrustGate
from vericlaim.trust.semantic import RuleSemanticValidator

OFFICIAL_IDS = ("CLM-DEMO-001", "CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004")
GENUINE_LOCATION_CONFLICTS: frozenset[str] = frozenset()
"""Generalization scenarios designed with a real cross-zone damage-location conflict (none)."""


# --- A. Hierarchical Evidence Matching -------------------------------------------------------


def hierarchical(gen_results: list[tuple[dict[str, Any], AnalysisRun]]) -> dict[str, Any]:
    """M3 tagged scenarios (unchanged) + generalization scenarios that have image evidence."""
    visual = [(s, run) for s, run in gen_results if s.get("images") and s["mode"] == "simulation"]
    arms: dict[str, Any] = {}
    for mode in ("exact", "hierarchical"):
        cfg = ReasoningConfig(visual_matching=mode, include_simulated_evidence=True)
        rows = []
        for s, run in visual:
            r = reason_claim(run.handoff, config=cfg, contract=offline_contract())
            d = r.decision
            vis = {
                f.rule_id: f.outcome.value
                for f in r.analysis.crosscheck.findings
                if f.rule_id.startswith("VIS")
            }
            exp = s["expected"]
            rows.append(
                {
                    "id": s["id"],
                    "expected_route": exp["route"],
                    "VIS-001": vis.get("VIS-001"),
                    "coverage": d.coverage_decision.value if d else None,
                    "route": d.route.value if d else None,
                    "risk": d.fraud_risk.value if d else None,
                    "correct": bool(d)
                    and d.coverage_decision.value == exp["coverage"]
                    and d.route.value == exp["route"],
                    # By design no generalization scenario has a genuine cross-zone location
                    # conflict (GENUINE_LOCATION_CONFLICTS is empty), so any VIS-001
                    # contradiction here is a false visual contradiction.
                    "false_visual_contradiction": vis.get("VIS-001") == "contradictory"
                    and s["id"] not in GENUINE_LOCATION_CONFLICTS,
                }
            )
        arms[mode] = {
            "generalization_visual_cases": len(rows),
            "decisions_correct": ratio(sum(r["correct"] for r in rows), len(rows)),
            "false_visual_contradictions": ratio(
                sum(r["false_visual_contradiction"] for r in rows), len(rows)
            ),
            "review_rate": ratio(sum(r["route"] != "automatic" for r in rows), len(rows)),
            "fraud_false_positives": sum(
                r["risk"] == "high" and r["expected_route"] != "fraud_review" for r in rows
            ),
            "rows": rows,
        }
    return {
        "m3_robustness_scenarios": m3_ablation(),
        "m5_generalization_visual": arms,
        "notice": "Both arms receive identical evidence (the same M2 handoffs). Image "
        "observations are SIMULATED (scripted); this measures the matching rule, not vision "
        "accuracy.",
    }


_CONTRACT = None


def offline_contract():  # type: ignore[no-untyped-def]
    global _CONTRACT
    if _CONTRACT is None:
        from vericlaim.retrieval.contract import load_contract

        _CONTRACT = load_contract()
    return _CONTRACT


# --- B. Multimodal contribution --------------------------------------------------------------


def multimodal(coordinator: Coordinator | None = None) -> dict[str, Any]:
    coord = coordinator or offline_coordinator()
    labels = official_labels()
    out: dict[str, Any] = {"arms": {}}
    for mode in (RunMode.DETERMINISTIC, RunMode.SIMULATION):
        rows = []
        for cid in OFFICIAL_IDS:
            run = coord.analyze(AnalysisRequest(claim_id=cid, mode=mode))
            r = run.reasoning
            d = r.decision if r else None
            store = r.snapshot.store if r and r.snapshot else None
            exp = labels.get(cid)
            rows.append(
                {
                    "claim_id": cid,
                    "coverage": d.coverage_decision.value if d else None,
                    "route": d.route.value if d else None,
                    "risk": d.fraud_risk.value if d else None,
                    "fraud_assessment": d.fraud_assessment_status.value if d else None,
                    "case_evidence": sum(e.source_type.value != "contract" for e in store.evidences)
                    if store
                    else 0,
                    "image_evidence": sum(e.source_type.value == "image" for e in store.evidences)
                    if store
                    else 0,
                    "visual_findings_evaluated": sum(
                        f.rule_id.startswith("VIS") and f.evaluated
                        for f in r.analysis.crosscheck.findings
                    ),
                    "contradictions": sorted(
                        f.rule_id
                        for f in r.analysis.crosscheck.findings
                        if f.outcome.value == "contradictory"
                    ),
                    "external_requests": run.execution.external_requests,
                    "extraction_ms": run.timings_ms.get("extraction_ms"),
                    "reasoning_ms": run.timings_ms.get("reasoning_ms"),
                    "matches_label": None
                    if exp is None
                    else (
                        d is not None
                        and d.coverage_decision.value == exp["coverage_decision"]
                        and d.route.value == exp["route"]
                        and d.fraud_risk.value == exp["fraud_risk"]
                    ),
                }
            )
        out["arms"][mode.value] = {
            "rows": rows,
            "labelled_correct": ratio(
                sum(bool(r["matches_label"]) for r in rows if r["matches_label"] is not None),
                sum(r["matches_label"] is not None for r in rows),
            ),
            "review_rate": ratio(sum(r["route"] != "automatic" for r in rows), len(rows)),
            "image_evidence_items": sum(r["image_evidence"] for r in rows),
            "visual_findings_evaluated": sum(r["visual_findings_evaluated"] for r in rows),
            "complete_fraud_assessments": ratio(
                sum(r["fraud_assessment"] == "evaluated" for r in rows), len(rows)
            ),
            "external_requests": sum(r["external_requests"] for r in rows),
        }
    out["arms"]["live"] = _live_arm()
    out["notice"] = (
        "Simulation adds SIMULATED image evidence (scripted responses). Differences show what "
        "the pipeline does with image evidence, not genuine vision accuracy."
    )
    return out


# --- C. TrustGate L3 contribution ------------------------------------------------------------


def _mutations(run: AnalysisRun) -> list[tuple[str, dict[str, Any], Any]]:
    """Semantically wrong candidates (decision payload, snapshot) built from a valid decision."""
    r = run.reasoning
    d, snap = r.decision, r.snapshot
    data = d.model_dump(mode="json")
    out: list[tuple[str, dict[str, Any], Any]] = []
    field_of = {e.evidence_id: (e.attributes or {}).get("field") for e in snap.store.evidences}
    unrelated = next(
        (i for i, f in field_of.items() if f == "reported_by"),
        next(i for i in field_of if i.startswith("ev-form-claim")),
    )
    m = json.loads(json.dumps(data))
    m["reasoning"][0]["evidence_ids"].append(unrelated)
    m["citations"] = list(dict.fromkeys([*m["citations"], unrelated]))
    out.append(("irrelevant_existing_citation", m, snap))
    if d.coverage_decision is CoverageDecision.COVERED:
        m = dict(data, eligible_amount_eur=round((d.eligible_amount_eur or 0) + 500, 2))
        out.append(("incorrect_eligible_amount", m, snap))
    else:
        has_repair = "repair_amount" in field_of.values()
        m = dict(
            data,
            coverage_decision="covered",
            route="human_review",
            needs_human_review=True,
            eligible_amount_eur=1000.0 if has_repair else None,
        )
        out.append(("unsupported_coverage", m, snap))
    if d.route is Route.FRAUD_REVIEW:
        out.append(("invalid_route", dict(data, route="human_review"), snap))
    elif d.route is Route.HUMAN_REVIEW:
        out.append(("invalid_route", dict(data, route="automatic", needs_human_review=False), snap))
    else:
        out.append(
            ("invalid_route", dict(data, route="fraud_review", needs_human_review=True), snap)
        )
    if snap.store.fraud.signals:
        sig = snap.store.fraud.signals[0]
        fraud = snap.store.fraud.model_copy(
            update={
                "signals": (
                    sig.model_copy(update={"contribution": 0.9}),
                    *snap.store.fraud.signals[1:],
                )
            }
        )
        fake = TrustGate().create_snapshot(
            snap.store.model_copy(
                update={"fraud": FraudAssessment.model_validate(fraud.model_dump())}
            )
        )
        out.append(("fabricated_fraud_contribution", data, fake))
    return out


def l3_ablation(
    gen_results: list[tuple[dict[str, Any], AnalysisRun]], coordinator: Coordinator | None = None
) -> dict[str, Any]:
    coord = coordinator or offline_coordinator()
    runs = [coord.analyze(AnalysisRequest(claim_id=c)) for c in OFFICIAL_IDS]
    runs += [run for _, run in gen_results]
    gate = TrustGate()
    candidates = []
    for run in runs:
        if not run.published:
            continue
        for kind, payload, snap in _mutations(run):
            try:
                cand = ClaimDecision.model_validate(payload)
            except ValueError as exc:
                # The decision contract itself (L1) refuses the candidate.
                candidates.append(
                    {
                        "source": run.claim_id,
                        "mutation": kind,
                        "rejected_l1_l2": True,
                        "rejected_l1_l2_l3": True,
                        "rejected_at": "L1_structural",
                        "issue": str(exc).splitlines()[-1][:200],
                    }
                )
                continue
            l12 = gate.validate_decision(cand, snap)
            l123 = gate.validate_decision(
                cand, snap, semantic_validator=RuleSemanticValidator(run.reasoning.config)
            )
            first = l123.issues[0].level.value if l123.issues else None
            candidates.append(
                {
                    "source": run.claim_id,
                    "mutation": kind,
                    "rejected_l1_l2": not l12.valid,
                    "rejected_l1_l2_l3": not l123.valid,
                    "rejected_at": first,
                    "issue": next(
                        (i.message for i in l123.issues if i.level is ValidationLevel.L3_SEMANTIC),
                        l123.issues[0].message if l123.issues else None,
                    ),
                }
            )
    kinds = sorted({c["mutation"] for c in candidates})
    per_kind = {
        k: {
            "candidates": sum(c["mutation"] == k for c in candidates),
            "rejected_l1_l2": sum(c["rejected_l1_l2"] for c in candidates if c["mutation"] == k),
            "rejected_only_by_l3": sum(
                c["rejected_l1_l2_l3"] and not c["rejected_l1_l2"]
                for c in candidates
                if c["mutation"] == k
            ),
            "rejected_l1_l2_l3": sum(
                c["rejected_l1_l2_l3"] for c in candidates if c["mutation"] == k
            ),
        }
        for k in kinds
    }
    originals_valid = sum(
        gate.validate_decision(
            r.reasoning.decision,
            r.reasoning.snapshot,
            semantic_validator=RuleSemanticValidator(r.reasoning.config),
        ).valid
        for r in runs
        if r.published
    )
    return {
        "source_decisions": sum(r.published for r in runs),
        "original_decisions_accepted_by_l3": originals_valid,
        "candidates": len(candidates),
        "rejected_by_l1_l2": ratio(sum(c["rejected_l1_l2"] for c in candidates), len(candidates)),
        "rejected_by_l1_l2_l3": ratio(
            sum(c["rejected_l1_l2_l3"] for c in candidates), len(candidates)
        ),
        "per_mutation": per_kind,
        "missed_by_l3": [c for c in candidates if not c["rejected_l1_l2_l3"]],
        "notice": "Isolated evaluation code: L1/L2-only validation is never available to the "
        "application, which always publishes through L1/L2/L3.",
    }


# --- D. Threshold sensitivity ----------------------------------------------------------------


def thresholds(gen_results: list[tuple[dict[str, Any], AnalysisRun]]) -> dict[str, Any]:
    """Same records under each threshold pair: generalization handoffs, official, robustness."""
    records = [(s, run.handoff) for s, run in gen_results if run.handoff is not None]
    out = []
    for low in (0.20, 0.30, 0.40):
        for high in (0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75):
            sim = ReasoningConfig(
                thresholds=Thresholds(low_below=low, high_at_or_above=high),
                include_simulated_evidence=True,
            )
            det = ReasoningConfig(thresholds=Thresholds(low_below=low, high_at_or_above=high))
            rows = []
            for s, h in records:
                cfg = sim if s["mode"] == "simulation" else det
                d = reason_claim(h, config=cfg, contract=offline_contract()).decision
                exp = s["expected"]
                rows.append((exp, d))
            autos = [(e, d) for e, d in rows if d and d.route is Route.AUTOMATIC]
            fraud = binary(
                (e["fraud_investigation"], d.fraud_risk.value if d else None) for e, d in rows
            )
            m3 = m3_run_official(det) + m3_run_scenarios(config=det)
            out.append(
                {
                    "low_below": low,
                    "high_at_or_above": high,
                    "generalization": {
                        "cases": len(rows),
                        "routing_accuracy": ratio(
                            sum(bool(d) and d.route.value == e["route"] for e, d in rows), len(rows)
                        ),
                        "review_rate": ratio(
                            sum(bool(d) and d.route is not Route.AUTOMATIC for e, d in rows),
                            len(rows),
                        ),
                        "automatic_decision_accuracy": ratio(
                            sum(
                                d.coverage_decision.value == e["coverage"]
                                and e["route"] == "automatic"
                                for e, d in autos
                            ),
                            len(autos),
                        ),
                        "fraud": {
                            k: fraud["strict"][k]
                            for k in ("confusion", "precision", "recall", "f1")
                        },
                    },
                    "m3_official_and_robustness_all_correct": ratio(
                        sum(bool(r.get("all_correct")) for r in m3 if "expected" in r),
                        sum("expected" in r for r in m3),
                    ),
                }
            )
    return {
        "default": DEFAULT_CONFIG.thresholds.model_dump(),
        "rationale": "0.30 / 0.65 were proposed by the supervisor in M3 and kept: 0.65 is the "
        "sum of the financial (0.35) and chronological (0.30) weights, i.e. two independent "
        "material "
        "anomalies of the strongest categories. They were set with the four official labels "
        "known and are experimental.",
        "grid": out,
    }


# --- E. Advisor / What-If ------------------------------------------------------------------


def advisor_whatif(gen_results: list[tuple[dict[str, Any], AnalysisRun]]) -> dict[str, Any]:
    """Supply exactly the evidence the advisor requests for 'missing estimate' blockers."""
    rows = []
    for s, run in gen_results:
        r = run.reasoning
        if r is None or r.decision is None:
            continue
        actions = [
            a for a in r.recommended_actions if "estimate" in a.requested_information.lower()
        ]
        if not actions or s["documents"]:
            continue
        c = s["claim"]
        change = AddRepairEstimate(amount=c["amount"], currency="EUR", estimate_date=c["date"])
        digest = r.snapshot.content_digest
        cmp = what_if(r, (change,), contract=offline_contract())
        before = {f.rule_id: f.outcome.value for f in r.analysis.crosscheck.findings}
        after = {f.rule_id: f.outcome.value for f in cmp.result.analysis.crosscheck.findings}
        rows.append(
            {
                "id": s["id"],
                "requested": [a.requested_information for a in actions],
                "hypothetical_change": change.model_dump(mode="json"),
                "original_route": cmp.original["route"],
                "hypothetical_route": cmp.hypothetical["route"],
                "original_coverage": cmp.original["coverage_decision"],
                "hypothetical_coverage": cmp.hypothetical["coverage_decision"],
                "changed_findings": sorted(k for k in after if before.get(k) != after[k]),
                "unchanged_findings": sorted(k for k in after if before.get(k) == after[k]),
                "remaining_contradictions": sorted(
                    k for k, v in after.items() if v == "contradictory"
                ),
                "original_snapshot_unchanged": r.snapshot.content_digest
                == digest
                == cmp.original_snapshot_digest,
                "hypothetical": cmp.result.hypothetical,
            }
        )
    return {
        "cases": len(rows),
        "rows": rows,
        "notice": "Hypothetical evidence only (no date or parts invented beyond what is listed). "
        "This shows which blockers the requested evidence can lift; it measures no "
        "processing time.",
    }


# --- Performance -----------------------------------------------------------------------------


def performance(coordinator: Coordinator | None = None, repeats: int = 10) -> dict[str, Any]:
    coord = coordinator or offline_coordinator()
    out: dict[str, Any] = {"repeats": repeats, "warmup_runs_per_claim": 1, "modes": {}}
    for mode in (RunMode.DETERMINISTIC, RunMode.SIMULATION):
        ext, rea, tot, failures, runs = [], [], [], 0, 0
        for cid in OFFICIAL_IDS:
            coord.analyze(AnalysisRequest(claim_id=cid, mode=mode))  # warm-up, not measured
            for _ in range(repeats):
                t0 = time.perf_counter()
                run = coord.analyze(AnalysisRequest(claim_id=cid, mode=mode))
                wall = (time.perf_counter() - t0) * 1000
                runs += 1
                failures += int(not run.published)
                ext.append(run.timings_ms.get("extraction_ms"))
                rea.append(run.timings_ms.get("reasoning_ms"))
                tot.append(wall)
        out["modes"][mode.value] = {
            "runs": runs,
            "published": runs - failures,
            "failures": failures,
            "external_requests": 0,
            "extraction_ms": latency(ext),
            "reasoning_ms": latency(rea),
            "end_to_end_ms": latency(tot),
        }
    out["live"] = _live_latency()
    out["billing"] = (
        "Local runs cost nothing. Live runs use the Gemini Developer API free tier as confirmed by "
        "the user in M2; no invoice exists and no cost is estimated."
    )
    out["environment_note"] = "Wall-clock on the developer laptop; values vary between runs."
    return out


# --- live arm / latency from the preserved genuine live baseline ------------------------------
_LIVE = Path(__file__).resolve().parents[2] / "results" / "m5" / "live-baseline" / "run-01"
_M2_SMOKE_MS = {
    "document_success": 6108.766,
    "vision_success": 13476.695,
    "vision_schema_rejected": 15680.346,
    "vision_503": 6482.831,
}


def _live_report() -> dict[str, Any] | None:
    path = _LIVE / "e2e-live.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _live_arm() -> dict[str, Any]:
    report = _live_report()
    if report is None:
        return {"available": False, "reason": "no preserved live baseline"}
    rows = [
        {
            "claim_id": r["claim_id"],
            "marker_recorded": r["marker"],
            "vision": r["agents"].get("vision-agent"),
            "image_evidence": r["evidence_counts"]["by_source"]["image"],
            "coverage": r["coverage"],
            "route": r["route"],
            "matches_label": r.get("correct"),
        }
        for r in report["rows"]
    ]
    labelled = [r for r in rows if r["matches_label"] is not None]
    return {
        "available": True,
        "source": "results/m5/live-baseline/run-01/e2e-live.json (genuine, executed once)",
        "rows": rows,
        "labelled_correct": ratio(sum(r["matches_label"] for r in labelled), len(labelled)),
        "image_evidence_items": sum(r["image_evidence"] for r in rows),
        "claims_with_live_vision": sum(r["vision"] == "success" for r in rows),
        "notice": "Only CLM-SYN-001 received a genuine image observation; the other image claims "
        "were decided without it (HTTP 503). Not comparable arm-to-arm with simulation.",
    }


def _live_latency() -> dict[str, Any]:
    report = _live_report()
    out: dict[str, Any] = {"recorded_m2_smoke_latency_ms": _M2_SMOKE_MS}
    if report is None:
        return {"available": False, **out, "notice": "No preserved live run."}
    calls = [c for r in report["rows"] for c in r["provider_calls"]]
    ok = [c["latency_ms"] for c in calls if c["outcome"] == "success"]
    failed = [c["latency_ms"] for c in calls if c["outcome"] != "success"]
    return {
        "available": True,
        **out,
        "source": "results/m5/live-baseline/run-01/e2e-live.json",
        "provider_calls": len(calls),
        "provider_call_failure_rate": ratio(len(failed), len(calls)),
        "successful_call_ms": latency(ok),
        "failed_call_ms": latency(failed),
        "extraction_ms": latency(r["extraction_ms"] for r in report["rows"]),
        "reasoning_ms": latency(r["reasoning_ms"] for r in report["rows"]),
        "end_to_end_ms": latency(r["total_ms"] for r in report["rows"]),
        "total_tokens": report["total_tokens"],
        "notice": "One live benchmark, 5 claims, 6 provider calls of which 1 succeeded: these are "
        "single observations, not latency distributions. The successful vision call took about "
        "13 s; failed calls returned HTTP 503 in 1.4-6.6 s.",
    }
