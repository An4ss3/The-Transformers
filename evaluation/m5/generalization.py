"""M5.4 generalization benchmark: 44 frozen, developer-authored scenarios through the RAW path.

Each scenario is turned into real input files (claim JSON, policy register, repair
documents as text, official SVG drawings copied byte-for-byte) in a temporary folder, then
analyzed by ``Coordinator.analyze_file``: normalization, M2 extraction, M3 reasoning and
TrustGate L1/L2/L3, exactly like an imported claim. Image observations exist only in
``simulation`` scenarios (scripted MockProvider, content-keyed): they are SIMULATED.

Labels come from ``evaluation/m5/generalization/scenarios.json`` and are checked against
``freeze.json`` (hash) before any run.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from evaluation.m5.common import binary, confusion, offline_coordinator, ratio, sha256_lf
from vericlaim.agents.extraction import ExtractionHandoff
from vericlaim.evidence.clauses import cited_clause_ids
from vericlaim.ingestion.normalizer import load_policy_register
from vericlaim.pipeline import exports
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import AnalysisRun, RunMode

DATASET = REPO_ROOT / "evaluation" / "m5" / "generalization"
SPEC = DATASET / "scenarios.json"
FREEZE = DATASET / "freeze.json"
OFFICIAL_IMAGES = REPO_ROOT / "data" / "sample-claim"
COVERAGE = ("covered", "not_covered", "undetermined")
ROUTES = ("automatic", "human_review", "fraud_review")
_KIND_HEADING = {
    "devis": "DOCUMENT SYNTHETIQUE - DEVIS DE REPARATION",
    "facture": "DOCUMENT SYNTHETIQUE - FACTURE DE REPARATION",
}


class FrozenSpecError(RuntimeError):
    pass


def load_spec(verify: bool = True) -> dict[str, Any]:
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    if verify:
        frozen = json.loads(FREEZE.read_text(encoding="utf-8"))
        if sha256_lf(SPEC) != frozen["sha256_lf"]:
            raise FrozenSpecError("scenarios.json differs from the frozen hash in freeze.json")
    return spec


def document_lines(doc: dict[str, Any], n: int) -> list[str]:
    """Repair document text; only the stated fields are written (nothing defaulted)."""
    lines = [
        _KIND_HEADING[doc["kind"]],
        f"Reference: {doc['ref']}",
        f"Vehicule: modele fictif VC-{n:02d}",
    ]
    if doc.get("parts"):
        lines.append(f"Zone: {doc['parts']}")
    if doc.get("ops"):
        lines.append(f"Operations: {doc['ops']}")
    if doc.get("amount") is not None:
        amount = int(doc["amount"]) if float(doc["amount"]).is_integer() else doc["amount"]
        lines.append(f"Montant total {doc['basis']}: {amount} {doc['currency']}")
    if doc.get("date"):
        lines.append(f"Date du devis: {doc['date']}")
    return lines


def document_name(scenario: dict[str, Any], index: int) -> str:
    suffix = "-copy" if scenario["documents"][index].get("copy") else ""
    return f"{scenario['id'].lower()}-doc{index + 1}{suffix}.txt"


def claim_record(scenario: dict[str, Any]) -> dict[str, Any]:
    c = scenario["claim"]
    attachments = [document_name(scenario, i) for i in range(len(scenario["documents"]))]
    attachments += list(scenario.get("images", []))
    return {
        "claim_id": f"CLM-{scenario['id']}",
        "policy_id": c["policy_id"],
        "incident": {"date": c["date"], "type": c["type"], "description": c["description"]},
        "estimated_amount_eur": c["amount"],
        "attachments": attachments,
        "reported_by": "policyholder",
    }


@contextmanager
def materialize(spec: dict[str, Any]) -> Iterator[Path]:
    """Write every scenario as raw files in a temporary folder (deleted afterwards)."""
    with tempfile.TemporaryDirectory(prefix="vericlaim-m5-gen-") as tmp:
        root = Path(tmp)
        (root / "policies.json").write_text(json.dumps(spec["policies"], indent=2), "utf-8")
        for n, s in enumerate(spec["scenarios"], start=1):
            folder = root / s["id"]
            folder.mkdir()
            for i, doc in enumerate(s["documents"]):
                text = "\n".join(document_lines(doc, n)) + "\n"
                (folder / document_name(s, i)).write_text(text, encoding="utf-8", newline="\n")
            for image in s.get("images", []):
                shutil.copyfile(OFFICIAL_IMAGES / image, folder / image)
            (folder / "claim.json").write_text(json.dumps(claim_record(s), indent=2), "utf-8")
        yield root


def run_scenarios(
    spec: dict[str, Any] | None = None, coordinator: Coordinator | None = None
) -> list[tuple[dict[str, Any], AnalysisRun]]:
    spec = spec or load_spec()
    coord = coordinator or offline_coordinator()
    out = []
    with materialize(spec) as root:
        policies = load_policy_register(root / "policies.json", display_root=root)
        for s in spec["scenarios"]:
            folder = root / s["id"]
            run = coord.analyze_file(
                folder / "claim.json",
                claim_id=None,
                roots=(folder,),
                display_root=root,
                mode=RunMode(s["mode"]),
                policies=policies,
            )
            out.append((s, run))
    return out


def row(scenario: dict[str, Any], run: AnalysisRun) -> dict[str, Any]:
    r = run.reasoning
    d = r.decision if r else None
    cand = d or (r.rejected_decision if r else None)
    clauses = (
        sorted(cited_clause_ids(cand.citations, r.snapshot.store.evidences))
        if cand and r and r.snapshot
        else []
    )
    exp = scenario["expected"]
    out = {
        "id": scenario["id"],
        "split": scenario["split"],
        "category": scenario["category"],
        "mode": scenario["mode"],
        "title": scenario["title"],
        "run_status": run.status.value,
        "marker": run.marker,
        "validation_status": run.validation_status,
        "coverage": d.coverage_decision.value if d else None,
        "route": d.route.value if d else None,
        "fraud_risk": d.fraud_risk.value if d else None,
        "fraud_score": d.fraud_score if d else None,
        "fraud_concern": r.fraud_concern if r else None,
        "signals": [s.rule_id for s in r.snapshot.store.fraud.signals] if r and r.snapshot else [],
        "eligible_amount_eur": d.eligible_amount_eur if d else None,
        "cited_clauses": clauses,
        "published": exports.decision_output(run) is not None,
        "expected": exp,
    }
    checks = {
        "coverage": out["coverage"] == exp["coverage"],
        "route": out["route"] == exp["route"],
        "fraud_risk": out["fraud_risk"] == exp["fraud_risk"],
        "citations": set(exp["required_clauses"]) <= set(clauses),
        "l3_validated": out["validation_status"] == "l3_validated",
    }
    if exp["eligible_amount_eur"] is not None:
        checks["eligible_amount"] = out["eligible_amount_eur"] == float(exp["eligible_amount_eur"])
    out["checks"] = checks
    out["mismatches"] = [k for k, ok in checks.items() if not ok]
    out["correct"] = not out["mismatches"]
    return out


def metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    decided = [r for r in rows if r["coverage"] is not None]
    autos = [r for r in decided if r["route"] == "automatic"]
    with_amount = [r for r in rows if r["expected"]["eligible_amount_eur"] is not None]
    return {
        "scenarios": len(rows),
        "fraud_positive_cases": sum(r["expected"]["fraud_investigation"] for r in rows),
        "pipeline_completed": ratio(len(decided), len(rows)),
        "full_success": ratio(sum(r["correct"] for r in rows), len(rows)),
        "coverage_accuracy_all": ratio(sum(r["checks"]["coverage"] for r in rows), len(rows)),
        "routing_accuracy_all": ratio(sum(r["checks"]["route"] for r in rows), len(rows)),
        "coverage_confusion": confusion(
            ((r["expected"]["coverage"], r["coverage"]) for r in rows), COVERAGE
        ),
        "routing_confusion": confusion(
            ((r["expected"]["route"], r["route"]) for r in rows), ROUTES
        ),
        "automatic_processing_rate": ratio(len(autos), len(rows)),
        "automatic_decision_accuracy": ratio(
            sum(r["checks"]["coverage"] and r["checks"]["route"] for r in autos), len(autos)
        ),
        "human_review_rate": ratio(sum(r["route"] == "human_review" for r in rows), len(rows)),
        "fraud_review_rate": ratio(sum(r["route"] == "fraud_review" for r in rows), len(rows)),
        "review_rate": ratio(
            sum(r["route"] in ("human_review", "fraud_review") for r in rows), len(rows)
        ),
        "fraud": binary((r["expected"]["fraud_investigation"], r["fraud_risk"]) for r in rows),
        "fraud_risk_label_accuracy": ratio(sum(r["checks"]["fraud_risk"] for r in rows), len(rows)),
        "eligible_amount_accuracy": ratio(
            sum(r["checks"].get("eligible_amount", False) for r in with_amount), len(with_amount)
        ),
        "required_citations_present": ratio(sum(r["checks"]["citations"] for r in rows), len(rows)),
        "l3_validated": ratio(sum(r["checks"]["l3_validated"] for r in rows), len(rows)),
        "mismatches": {r["id"]: r["mismatches"] for r in rows if r["mismatches"]},
    }


def evaluate(coordinator: Coordinator | None = None) -> dict[str, Any]:
    spec = load_spec()
    results = run_scenarios(spec, coordinator)
    rows = [row(s, run) for s, run in results]
    return {
        "dataset": spec["dataset"],
        "version": spec["version"],
        "provenance": spec["provenance"],
        "sha256_lf": sha256_lf(SPEC),
        "frozen": json.loads(FREEZE.read_text(encoding="utf-8")),
        "all": metrics(rows),
        "holdout": metrics([r for r in rows if r["split"] == "holdout"]),
        "dev": metrics([r for r in rows if r["split"] == "dev"]),
        "rows": rows,
        "_runs": results,
    }


def handoffs(results: list[tuple[dict[str, Any], AnalysisRun]]) -> dict[str, ExtractionHandoff]:
    return {s["id"]: run.handoff for s, run in results if run.handoff is not None}
