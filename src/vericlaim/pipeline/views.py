"""Read-only views of an :class:`AnalysisRun` shared by the API and the Streamlit UI.

These functions only reshape data that M2/M3 already produced (evidence attributes,
CrossCheck findings, graph relations, clause assessments, FraudDNA breakdown). They
compute no score, no decision and no amount.
"""

from __future__ import annotations

from typing import Any

from vericlaim.core.enums import SourceType
from vericlaim.core.evidence import Evidence
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.reasoning.service import ReasoningResult
from vericlaim.retrieval.contract import Contract

SOURCE_ORDER = (SourceType.FORM, SourceType.PDF, SourceType.IMAGE, SourceType.CONTRACT)


def evidences(run: AnalysisRun) -> tuple[Evidence, ...]:
    r = run.reasoning
    if r and r.snapshot:
        return r.snapshot.store.evidences
    return run.handoff.store.evidences if run.handoff else ()


def _findings_by_evidence(run: AnalysisRun) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    r = run.reasoning
    if not r or not r.analysis:
        return out
    for f in r.analysis.crosscheck.findings:
        for eid in f.evidence_ids:
            out.setdefault(eid, []).append(
                {
                    "rule_id": f.rule_id,
                    "outcome": f.outcome.value,
                    "materiality": f.materiality.value,
                }
            )
    return out


def _relations_by_evidence(run: AnalysisRun) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    r = run.reasoning
    if not r or not r.graph:
        return out
    for rel in r.graph.relations:
        for eid in (rel.source_id, rel.target_id):
            out.setdefault(eid, set()).add(rel.relation_type.value)
    return out


def evidence_rows(run: AnalysisRun) -> list[dict[str, Any]]:
    findings = _findings_by_evidence(run)
    relations = _relations_by_evidence(run)
    cited = (
        set(run.reasoning.decision.citations) if run.reasoning and run.reasoning.decision else set()
    )
    rows = []
    for e in evidences(run):
        attrs = e.attributes or {}
        prov = e.provenance()
        rule_outcomes = findings.get(e.evidence_id, [])
        role = (
            "contradictory"
            if "CONTRADICTS" in relations.get(e.evidence_id, set())
            or any(f["outcome"] == "contradictory" for f in rule_outcomes)
            else "supporting"
            if "SUPPORTS" in relations.get(e.evidence_id, set())
            or any(f["outcome"] == "consistent" for f in rule_outcomes)
            else "neutral"
        )
        rows.append(
            {
                "evidence_id": e.evidence_id,
                "source_type": e.source_type.value,
                "field": attrs.get("field") or ("contract_clause" if e.clause_id else None),
                "value": attrs.get("value"),
                "value_status": attrs.get("value_status"),
                "quality": attrs.get("quality"),
                "attachment_id": attrs.get("attachment_id"),
                "observation_status": attrs.get("observation_status"),
                "clause_id": e.clause_id,
                "confidence": e.confidence,
                "confidence_basis": attrs.get("confidence_basis"),
                "extraction_method": prov.extraction_method.value if prov else None,
                "provider": prov.provider if prov else None,
                "model": prov.model if prov else None,
                "simulated": bool(prov and prov.simulated),
                "hypothetical": bool(attrs.get("hypothetical")),
                "source_ref": e.source_ref,
                "claim": e.claim,
                "role": role,
                "cited_by_decision": e.evidence_id in cited,
                "findings": rule_outcomes,
                "relations": sorted(relations.get(e.evidence_id, set())),
                "bbox": attrs.get("bbox"),
                "localization_status": attrs.get("localization_status"),
                "model_input_size": (attrs.get("preprocessing") or {}).get("model_input_size"),
                "provenance": prov.model_dump(mode="json") if prov else None,
            }
        )
    return rows


def graph_view(run: AnalysisRun) -> dict[str, Any]:
    """Nodes (real evidence IDs in at least one relation) and edges (real relations).

    Layout: one column per source type, nodes sorted by ID; deterministic, no physics.
    """
    r = run.reasoning
    relations = r.graph.relations if r and r.graph else ()
    by_id = {e.evidence_id: e for e in evidences(run)}
    ids = sorted({i for rel in relations for i in (rel.source_id, rel.target_id)})
    columns: dict[str, list[str]] = {}
    for i in ids:
        e = by_id.get(i)
        kind = e.source_type.value if e else "unknown"
        columns.setdefault(kind, []).append(i)
    order = [s.value for s in SOURCE_ORDER] + sorted(set(columns) - {s.value for s in SOURCE_ORDER})
    nodes = []
    for x, kind in enumerate(k for k in order if k in columns):
        items = columns[kind]
        for y, i in enumerate(items):
            e = by_id.get(i)
            nodes.append(
                {
                    "id": i,
                    "source_type": kind,
                    "x": float(x),
                    "y": float(len(items) - 1 - y) - (len(items) - 1) / 2,
                    "label": (e.claim[:120] if e else i),
                }
            )
    edges = [
        {
            "relation_id": rel.relation_id,
            "source": rel.source_id,
            "target": rel.target_id,
            "type": rel.relation_type.value,
            "rule_id": rel.rule_id,
            "severity": rel.severity.value if rel.severity else None,
            "explanation": rel.explanation,
        }
        for rel in relations
    ]
    return {"nodes": nodes, "edges": edges}


def clause_rows(run: AnalysisRun, contract: Contract) -> list[dict[str, Any]]:
    r = run.reasoning
    if not r or not r.analysis:
        return []
    texts = {c.clause_id: c for c in contract.clauses}
    cited: set[str] = set()
    if r.decision and r.snapshot:
        by_id = {e.evidence_id: e for e in r.snapshot.store.evidences}
        cited = {by_id[c].clause_id or "" for c in r.decision.citations if c in by_id}
    rows = []
    for a in sorted(r.analysis.clauses, key=lambda c: c.retrieval_rank):
        clause = texts.get(a.clause_id)
        rows.append(
            {
                "clause_id": a.clause_id,
                "title": clause.title if clause else None,
                "text": clause.text if clause else None,
                "evidence_id": a.evidence_id,
                "retrieval_rank": a.retrieval_rank,
                "retrieval_score": a.retrieval_score,
                "applicability": a.applicability.value,
                "effect": a.effect.value,
                "explanation": a.explanation,
                "case_evidence_ids": list(a.case_evidence_ids),
                "rule_ids": list(a.rule_ids),
                "missing": list(a.missing),
                "cited_by_decision": a.clause_id in cited,
            }
        )
    return rows


def finding_rows(run: AnalysisRun) -> list[dict[str, Any]]:
    return finding_rows_from(run.reasoning)


def finding_rows_from(r: ReasoningResult | None) -> list[dict[str, Any]]:
    """CrossCheck findings of any reasoning result (also What-If results)."""
    if not r or not r.analysis:
        return []
    return [
        {
            "rule_id": f.rule_id,
            "family": f.family.value,
            "outcome": f.outcome.value,
            "materiality": f.materiality.value,
            "blocking": f.blocking,
            "fraud_eligible": f.fraud_eligible,
            "fraud_category": f.fraud_category.value if f.fraud_category else None,
            "explanation": f.explanation,
            "evidence_ids": list(f.evidence_ids),
            "missing_prerequisites": list(f.missing_prerequisites),
            "limitations": list(f.limitations),
        }
        for f in r.analysis.crosscheck.findings
    ]


def fraud_view(run: AnalysisRun) -> dict[str, Any] | None:
    r = run.reasoning
    if not r or not r.analysis:
        return None
    b = r.analysis.fraud_breakdown
    stored = r.snapshot.store.fraud if r.snapshot else r.analysis.fraud
    return {
        "status": b.status.value,
        "score": b.score,
        "partial_score": b.partial_score,
        "concern_level": b.concern_level,
        "official_risk": stored.risk.value,
        "scoring_version": b.scoring_version,
        "thresholds": dict(b.thresholds),
        "weights": r.config.weights.model_dump(),
        "contributions": [c.model_dump(mode="json") for c in b.contributions],
        "suppressed": [s.model_dump(mode="json") for s in b.suppressed],
        "ineligible": [s.model_dump(mode="json") for s in b.ineligible],
        "missing_prerequisites": list(b.missing_prerequisites),
        "signals": [s.model_dump(mode="json") for s in stored.signals],
        "notice": b.notice,
    }


def summary(run: AnalysisRun) -> dict[str, Any]:
    """Compact run summary (API list views and the Decision Overview header)."""
    r = run.reasoning
    d = r.decision if r else None
    candidate = d or (r.rejected_decision if r else None)
    facts: dict[str, Any] = {}
    for e in evidences(run):
        attrs = e.attributes or {}
        field = attrs.get("field")
        if field in ("incident_type", "incident_date", "declared_amount") and field not in facts:
            facts[field] = attrs.get("value")
            if field == "declared_amount":
                facts["declared_currency"] = attrs.get("currency")
        if field == "repair_amount":
            facts.setdefault("documented_repair_amounts", []).append(
                {
                    "evidence_id": e.evidence_id,
                    "value": attrs.get("value"),
                    "currency": attrs.get("currency"),
                    "status": attrs.get("value_status"),
                }
            )
    return {
        "run_id": run.run_id,
        "claim_id": run.claim_id,
        "input_origin": run.input_origin,
        "created_at": run.created_at.isoformat(),
        "status": run.status.value,
        "marker": run.marker,
        "published": run.published,
        "validation_status": run.validation_status,
        "requested_mode": run.execution.requested_mode.value,
        "simulated": run.simulated,
        "live_inference": run.execution.live_inference,
        "coverage_decision": d.coverage_decision.value if d else None,
        "route": d.route.value if d else None,
        "fraud_risk": d.fraud_risk.value if d else None,
        "fraud_assessment_status": d.fraud_assessment_status.value if d else None,
        "fraud_score": d.fraud_score if d else None,
        "fraud_concern": r.fraud_concern if r else None,
        "eligible_amount_eur": d.eligible_amount_eur if d else None,
        "confidence": d.confidence if d else None,
        "rejected_candidate": bool(candidate and not d),
        "facts": facts,
        "modalities": [m.model_dump(mode="json") for m in run.modalities],
        "timings_ms": run.timings_ms,
        "errors": [f"{e.code.value}: {e.message}" for e in run.errors],
        "missing_evidence": [m.description for m in run.missing_evidence],
    }
