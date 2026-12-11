"""M5 visual negative controls (frozen): does the visual reasoning separate a genuine
orientation uncertainty from real contradictions, absence, unobservable regions, low
quality and multiple anomalies?

Cases are built with the M3 scenario builder (scripted evidence, same contracts as M2)
and reasoned with the production ``reason_claim`` and TrustGate L1/L2/L3. Labels come
from ``evaluation/m5/controls/controls.json`` and are checked against ``freeze.json``
before any run. They test conformity to the documented policy, not independent truth.
"""

from __future__ import annotations

import json
from typing import Any

from evaluation.m3.runner import case_row
from evaluation.m3.scenarios import base_collision
from evaluation.m5.common import ratio, sha256_lf
from vericlaim.pipeline.coordinator import REPO_ROOT
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig
from vericlaim.reasoning.service import reason_claim
from vericlaim.retrieval.contract import load_contract

FOLDER = REPO_ROOT / "evaluation" / "m5" / "controls"
SPEC = FOLDER / "controls.json"
FREEZE = FOLDER / "freeze.json"


class FrozenControlsError(RuntimeError):
    pass


def load_spec() -> dict[str, Any]:
    frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
    if sha256_lf(SPEC) != frozen["sha256_lf"]:
        raise FrozenControlsError("controls.json differs from the frozen hash in freeze.json")
    return json.loads(SPEC.read_text(encoding="utf-8"))


def build(c: dict[str, Any]) -> Any:
    b = base_collision(
        c["id"],
        incident_date="2026-11-17",
        declared=c.get("declared", 1850),
        zones=c.get("zones") or None,
        deductible=300,
        doc_amount=1850,
        doc_date=c.get("doc_date", "2026-11-18"),
        doc_parts=c["doc_parts"],
        severity=c.get("severity"),
    )
    img = c["image"]
    b.image("att-2", img["quality"], img["visible"], [tuple(o) for o in img["observations"]])
    return b.store()


def _visual(result: Any) -> dict[str, str]:
    a = result.analysis
    if a is None:
        return {}
    return {
        f.rule_id: f"{f.outcome.value}{' (blocking)' if f.blocking else ''}"
        for f in a.crosscheck.findings
        if f.rule_id.startswith("VIS")
    }


def evaluate(config: ReasoningConfig = DEFAULT_CONFIG) -> dict[str, Any]:
    spec = load_spec()
    contract = load_contract()
    rows = []
    for c in spec["controls"]:
        exp = c["expected"]
        expected = {
            "coverage": exp["coverage"],
            "route": exp["route"],
            "fraud_risk": exp["fraud_risk"],
            "eligible": None
            if exp["eligible_amount_eur"] is None
            else float(exp["eligible_amount_eur"]),
            "required_citations": exp["required_clauses"],
        }
        result = reason_claim(build(c), config=config, contract=contract)
        r = case_row(result, expected)
        rows.append(
            {
                "id": c["id"],
                "category": c["category"],
                "title": c["title"],
                "coverage": r["coverage"],
                "route": r["route"],
                "fraud_risk": r["risk"],
                "fraud_score": r["fraud_score"],
                "signals": r["signals"],
                "eligible_amount_eur": r["eligible"],
                "cited_clauses": r["cited_clauses"],
                "validation_status": r["validation_status"],
                "visual_findings": _visual(result),
                "expected": exp,
                "mismatches": [k for k, ok in r["checks"].items() if not ok],
                "correct": r["all_correct"],
            }
        )
    legit = [
        r
        for r in rows
        if r["category"].startswith("orientation") and r["expected"]["route"] == "automatic"
    ]
    contra = [
        r
        for r in rows
        if r["category"]
        in ("cross_zone_contradiction", "visible_absence", "document_image_contradiction")
    ]
    return {
        "dataset": spec["dataset"],
        "version": spec["version"],
        "provenance": spec["provenance"],
        "sha256_lf": sha256_lf(SPEC),
        "frozen": json.loads(FREEZE.read_text(encoding="utf-8")),
        "matching": config.visual_matching,
        "controls": len(rows),
        "correct": ratio(sum(r["correct"] for r in rows), len(rows)),
        "legitimate_orientation_auto_decided": ratio(
            sum(r["route"] == "automatic" for r in legit), len(legit)
        ),
        "contradictions_not_auto_approved": ratio(
            sum(r["route"] != "automatic" for r in contra), len(contra)
        ),
        "orientation_never_fraud_signal": all(
            "VIS-001" not in r["signals"] for r in rows if r["category"].startswith("orientation")
        ),
        "mismatches": {r["id"]: r["mismatches"] for r in rows if r["mismatches"]},
        "rows": rows,
    }
