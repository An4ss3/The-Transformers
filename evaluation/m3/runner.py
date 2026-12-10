"""M3 evaluation runner (offline, no API call). Expected labels are read ONLY here.

Benchmarks are kept separate and never merged into one accuracy number:

1. ``official``: the four official synthetic claims (+ CLM-DEMO-001 unlabeled), real M2
   deterministic extraction (form + document; images not analysed offline). A known
   development benchmark, NOT a blind test.
2. ``m2_mock``: the committed M2 handoff fixtures, whose image evidence is hand-authored
   SIMULATED data (reasoning run with ``include_simulated_evidence=True``). Labelled as such.
3. ``robustness``: developer-authored synthetic scenarios with frozen expectations.
4. Live extracted evidence: no live handoff artifact exists (M2 kept only a sanitized smoke
   record); the live vision observation is reproduced as scenario RB-14 instead.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from evaluation.m3.scenarios import EXPECTATIONS, Scenario, scenarios
from vericlaim.agents.extraction import ExtractionHandoff, ExtractionMode, extract_claim
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode
from vericlaim.evidence.clauses import cited_clause_ids
from vericlaim.ingestion.attachments import AttachmentLoader
from vericlaim.ingestion.normalizer import load_policy_register, normalize_claim_file
from vericlaim.reasoning.config import DEFAULT_CONFIG, ReasoningConfig, Thresholds
from vericlaim.reasoning.service import ReasoningResult, reason_claim
from vericlaim.retrieval.contract import load_contract
from vericlaim.trust.gate import TrustGate
from vericlaim.trust.semantic import RuleSemanticValidator

REPO = Path(__file__).resolve().parents[2]
OFFICIAL_LABELS = REPO / "data" / "synthetic-dataset" / "expected-results.json"
FIXTURES = REPO / "tests" / "fixtures" / "m2" / "handoff"


# --- inputs ---------------------------------------------------------------------------------


def official_handoffs() -> dict[str, ExtractionHandoff]:
    register = load_policy_register(
        REPO / "data/synthetic-dataset/policies.json", display_root=REPO
    )
    loader = AttachmentLoader([REPO / "data"], display_root=REPO)
    out = {}
    for path in (
        REPO / "data/sample-claim/claim.json",
        REPO / "data/synthetic-dataset/claims.json",
    ):
        for ctx in normalize_claim_file(path, policies=register, display_root=REPO).contexts:
            out[ctx.claim.claim_id] = extract_claim(
                ctx, loader=loader, mode=ExtractionMode.DETERMINISTIC
            )
    return out


def fixture_handoffs() -> dict[str, ExtractionHandoff]:
    out = {}
    for path in sorted(FIXTURES.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw.pop("_fixture_notice", None)
        out[path.stem] = ExtractionHandoff.model_validate(raw)
    return out


def official_labels() -> dict[str, dict[str, Any]]:
    return {e["claim_id"]: e for e in json.loads(OFFICIAL_LABELS.read_text(encoding="utf-8"))}


def robustness_expectations() -> dict[str, dict[str, Any]]:
    return json.loads(EXPECTATIONS.read_text(encoding="utf-8"))["scenarios"]


# --- scoring --------------------------------------------------------------------------------


def _decision(result: ReasoningResult) -> ClaimDecision | None:
    return result.decision or result.rejected_decision


def _ratio(num: int, den: int) -> dict[str, Any]:
    return {"value": round(num / den, 4) if den else None, "num": num, "den": den}


def case_row(result: ReasoningResult, expected: dict[str, Any] | None) -> dict[str, Any]:
    d = _decision(result)
    clauses = (
        list(cited_clause_ids(d.citations, result.snapshot.store.evidences))
        if d is not None and result.snapshot is not None
        else []
    )
    analysis = result.analysis
    row: dict[str, Any] = {
        "claim_id": result.claim_id,
        "status": result.status,
        "coverage": d.coverage_decision.value if d else None,
        "route": d.route.value if d else None,
        "risk": d.fraud_risk.value if d else None,
        "fraud_status": d.fraud_assessment_status.value if d else None,
        "fraud_score": d.fraud_score if d else None,
        "concern": result.fraud_concern,
        "eligible": d.eligible_amount_eur if d else None,
        "cited_clauses": clauses,
        "signals": [s.rule_id for s in result.snapshot.store.fraud.signals]
        if result.snapshot
        else [],
        "suppressed": [f"{s.rule_id}: {s.reason}" for s in analysis.fraud_breakdown.suppressed]
        if analysis
        else [],
        "ineligible": [f"{s.rule_id}: {s.reason}" for s in analysis.fraud_breakdown.ineligible]
        if analysis
        else [],
        "applied_clauses": [f"{c.clause_id}:{c.applicability.value}" for c in analysis.clauses]
        if analysis
        else [],
        "validation_valid": result.validation.valid if result.validation else None,
        "validation_status": result.validation_status,
        "issue_levels": sorted({i.level.value for i in result.validation.issues})
        if result.validation
        else [],
        "validation_issues": [i.message for i in result.validation.issues]
        if result.validation
        else [],
        "citation_issues": sum(
            1 for i in result.validation.issues if i.code is ErrorCode.CITATION_INVALID
        )
        if result.validation
        else 0,
        "latency_ms": result.latency_ms,
        "errors": [e.message for e in result.errors],
    }
    if expected:
        row["expected"] = expected
        checks = {}
        for key, exp_key in (
            ("coverage", "coverage"),
            ("route", "route"),
            ("risk", "risk"),
            ("coverage", "coverage_decision"),
            ("risk", "fraud_risk"),
        ):
            if exp_key in expected:
                checks[key] = row[key] == expected[exp_key]
        if "eligible" in expected:
            checks["eligible"] = row["eligible"] == expected["eligible"]
        if "required_citations" in expected:
            checks["citations"] = set(expected["required_citations"]) <= set(clauses)
        if "expected_status" in expected:
            checks["status"] = row["status"] == expected["expected_status"]
        row["checks"] = checks
        row["all_correct"] = all(checks.values())
    return row


PIPELINE_STATUSES = ("rejected", "error")
COVERAGE_CLASSES = ("covered", "not_covered", "undetermined")
ROUTE_CLASSES = ("automatic", "human_review", "fraud_review")


def _confusion(rows: list[dict[str, Any]], key: str, classes: tuple[str, ...]) -> dict[str, Any]:
    """Confusion matrix ``expected -> predicted -> count`` with class counts."""
    exp_key = {"coverage": ("coverage", "coverage_decision"), "route": ("route",)}[key]

    def expected(r: dict[str, Any]) -> str | None:
        return next((r["expected"][k] for k in exp_key if k in r["expected"]), None)

    matrix = {e: dict.fromkeys((*classes, None), 0) for e in classes}
    for r in rows:
        matrix[expected(r)][r[key]] += 1
    return {
        "matrix": {e: {str(p): n for p, n in row.items() if n} for e, row in matrix.items()},
        "expected_counts": {c: sum(1 for r in rows if expected(r) == c) for c in classes},
        "predicted_counts": {c: sum(1 for r in rows if r[key] == c) for c in classes},
    }


def _fraud_label(r: dict[str, Any]) -> str | None:
    return r["expected"].get("fraud_label") or r["expected"].get("fraud_risk")


def metrics(rows: list[dict[str, Any]], *, with_latency: bool = True) -> dict[str, Any]:
    """Benchmark metrics with exact denominators.

    Rows are split into **decision scenarios** (an insurance outcome is expected) and
    **pipeline scenarios** (a rejection or an error is the expected outcome). Decision
    accuracy is computed on decision scenarios only; pipeline scenarios are reported
    separately and are not insurance-decision accuracy.
    """
    labelled = [r for r in rows if "expected" in r]
    pipeline = [r for r in labelled if r["expected"].get("expected_status") in PIPELINE_STATUSES]
    decisions = [r for r in labelled if r not in pipeline]
    m: dict[str, Any] = {
        "counts": {
            "rows": len(rows),
            "labelled": len(labelled),
            "decision_scenarios": len(decisions),
            "pipeline_scenarios": len(pipeline),
            "unlabelled": len(rows) - len(labelled),
            "status": {
                s: sum(1 for r in labelled if r["status"] == s)
                for s in ("decided", "rejected", "error")
            },
        }
    }
    m["scenario_success"] = _ratio(sum(bool(r.get("all_correct")) for r in labelled), len(labelled))
    m["decision_success"] = _ratio(
        sum(bool(r.get("all_correct")) for r in decisions), len(decisions)
    )
    m["coverage_accuracy"] = _ratio(sum(r["checks"]["coverage"] for r in decisions), len(decisions))
    m["route_accuracy"] = _ratio(sum(r["checks"]["route"] for r in decisions), len(decisions))
    with_amount = [r for r in decisions if "eligible" in r["checks"]]
    m["eligible_amount_accuracy"] = _ratio(
        sum(r["checks"]["eligible"] for r in with_amount), len(with_amount)
    )
    m["coverage_confusion"] = _confusion(decisions, "coverage", COVERAGE_CLASSES)
    m["route_confusion"] = _confusion(decisions, "route", ROUTE_CLASSES)
    autos = [r for r in decisions if r["route"] == "automatic"]
    m["automatic_decision_accuracy"] = _ratio(
        sum(r["checks"]["coverage"] and r["checks"]["route"] for r in autos), len(autos)
    )
    """Of the decisions the engine finalized automatically, how many had the expected
    coverage and route."""
    m["review_rate"] = _ratio(sum(r["route"] != "automatic" for r in decisions), len(decisions))

    scored = [r for r in decisions if _fraud_label(r) in ("high", "low")]
    tp = sum(_fraud_label(r) == "high" and r["risk"] == "high" for r in scored)
    fp = sum(_fraud_label(r) == "low" and r["risk"] == "high" for r in scored)
    fn = sum(_fraud_label(r) == "high" and r["risk"] != "high" for r in scored)
    tn = sum(_fraud_label(r) == "low" and r["risk"] != "high" for r in scored)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision is not None and recall is not None and precision + recall
        else None
    )
    m["fraud"] = {
        "positive_class": "high (fraud review expected)",
        "scored_cases": len(scored),
        "label_counts": {
            "high": sum(_fraud_label(r) == "high" for r in scored),
            "low": sum(_fraud_label(r) == "low" for r in scored),
            "unknown_excluded": len(decisions) - len(scored),
        },
        "confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_positive_cases": [
            r["claim_id"] for r in scored if _fraud_label(r) == "low" and r["risk"] == "high"
        ],
        "false_negative_cases": [
            r["claim_id"] for r in scored if _fraud_label(r) == "high" and r["risk"] != "high"
        ],
    }
    m["unknown_fraud_assessments"] = _ratio(
        sum(r["fraud_status"] == "incomplete" for r in decisions), len(decisions)
    )
    m["intermediate_concern_cases"] = [
        r["claim_id"] for r in decisions if r["concern"] == "intermediate"
    ]

    candidates = [r for r in decisions if r["status"] in ("decided", "rejected")]
    m["invalid_citation_rate"] = _ratio(
        sum(r["citation_issues"] > 0 for r in candidates), len(candidates)
    )
    """Over candidate decisions the engine produced for decision scenarios. Pipeline
    scenarios (deliberately corrupted candidates, empty input) are excluded."""
    m["l3_validated_decisions"] = _ratio(
        sum(r["validation_status"] == "l3_validated" for r in decisions), len(decisions)
    )
    m["validation_failures"] = {
        "expected": [
            {
                "claim_id": r["claim_id"],
                "expected_status": r["expected"]["expected_status"],
                "status": r["status"],
                "rejected_at": r["issue_levels"],
                "matched": r["status"] == r["expected"]["expected_status"],
            }
            for r in pipeline
        ],
        "unexpected_rejections": [r["claim_id"] for r in decisions if r["status"] == "rejected"],
        "unexpected_errors": [r["claim_id"] for r in decisions if r["status"] == "error"],
        "rejected_by_level": {
            level: sum(1 for r in labelled if level in r["issue_levels"])
            for level in ("L1_structural", "L2_referential", "L3_semantic")
        },
    }
    if with_latency:
        lat = sorted(r["latency_ms"] for r in rows)
        m["latency_ms"] = {
            "mean": round(statistics.mean(lat), 3) if lat else None,
            "p95": round(lat[max(0, round(0.95 * len(lat)) - 1)], 3) if lat else None,
            "max": round(lat[-1], 3) if lat else None,
            "n": len(lat),
            "note": "wall-clock per reasoning run on the developer machine; varies between runs",
        }
    return m


# --- runs -----------------------------------------------------------------------------------


def _mutate(result: ReasoningResult, how: str) -> ReasoningResult:
    """Corrupt a valid decision (pipeline robustness scenarios) and re-validate it."""
    d, snap = result.decision, result.snapshot
    if d is None or snap is None:
        return result
    data = d.model_dump(mode="json")
    if how == "invent_citation":
        data["citations"] = [*data["citations"], "ev-pdf-att-9-repair-amount"]
        data["reasoning"][0]["evidence_ids"].append("ev-pdf-att-9-repair-amount")
    elif how == "wrong_amount":
        data["eligible_amount_eur"] = (data["eligible_amount_eur"] or 0) + 500
    bad = ClaimDecision.model_validate(data)
    validation = TrustGate().validate_decision(
        bad, snap, semantic_validator=RuleSemanticValidator()
    )
    status = "decided" if validation.valid else "rejected"
    return result.model_copy(
        update={
            "status": status,
            "decision": bad if validation.valid else None,
            "rejected_decision": None if validation.valid else bad,
            "validation": validation,
        }
    )


def run_official(config: ReasoningConfig = DEFAULT_CONFIG) -> list[dict[str, Any]]:
    labels = official_labels()
    contract = load_contract()
    return [
        case_row(reason_claim(h, config=config, contract=contract), labels.get(cid))
        for cid, h in official_handoffs().items()
    ]


def run_fixtures() -> list[dict[str, Any]]:
    labels = official_labels()
    contract = load_contract()
    cfg = DEFAULT_CONFIG.model_copy(update={"include_simulated_evidence": True})
    cfg = type(DEFAULT_CONFIG).model_validate(cfg.model_dump())
    return [
        case_row(reason_claim(h, config=cfg, contract=contract), labels.get(cid))
        for cid, h in fixture_handoffs().items()
    ]


def run_scenarios(
    items: Iterable[Scenario] | None = None, config: ReasoningConfig = DEFAULT_CONFIG
) -> list[dict[str, Any]]:
    expectations = robustness_expectations()
    contract = load_contract()
    rows = []
    for s in items or scenarios():
        result = reason_claim(
            s.build(), config=config, contract=contract, reference_index=s.reference_index
        )
        if s.mutation:
            result = _mutate(result, s.mutation)
        row = case_row(result, expectations.get(s.scenario_id))
        row["description"] = s.description
        row["tags"] = list(s.tags)
        rows.append(row)
    return rows


def ablation() -> dict[str, Any]:
    """Naive exact part matching vs hierarchical matching on tagged visual scenarios."""
    tagged = [
        s for s in scenarios() if set(s.tags) & {"orientation_only", "cross_zone", "visual_exact"}
    ]
    out: dict[str, Any] = {}
    for mode in ("exact", "hierarchical"):
        cfg = ReasoningConfig(visual_matching=mode)
        rows = run_scenarios(tagged, cfg)
        contract = load_contract()
        false_contra = true_contra = 0
        details = []
        for s, row in zip(tagged, rows, strict=True):
            res = reason_claim(s.build(), config=cfg, contract=contract)
            vis = res.analysis.crosscheck.get("VIS-001") if res.analysis else None
            contradiction = vis is not None and vis.outcome.value == "contradictory"
            if "orientation_only" in s.tags or "visual_exact" in s.tags:
                false_contra += contradiction
            if "cross_zone" in s.tags:
                true_contra += contradiction or any(
                    f.rule_id == "VIS-002" and f.outcome.value == "contradictory"
                    for f in res.analysis.crosscheck.findings
                )
            details.append(
                {
                    "scenario": s.scenario_id,
                    "tags": list(s.tags),
                    "VIS-001": vis.outcome.value if vis else None,
                    "coverage": row["coverage"],
                    "route": row["route"],
                    "correct": row.get("all_correct"),
                }
            )
        n_false = sum(1 for s in tagged if set(s.tags) & {"orientation_only", "visual_exact"})
        n_true = sum(1 for s in tagged if "cross_zone" in s.tags)
        out[mode] = {
            "false_contradictions": _ratio(false_contra, n_false),
            "detected_material_contradictions": _ratio(true_contra, n_true),
            "decisions_correct": _ratio(sum(bool(r.get("all_correct")) for r in rows), len(rows)),
            "cases": details,
        }
    return out


def sensitivity() -> list[dict[str, Any]]:
    out = []
    for low in (0.20, 0.30, 0.40):
        for high in (0.50, 0.55, 0.60, 0.65, 0.70, 0.75):
            if low >= high:
                continue
            cfg = ReasoningConfig(thresholds=Thresholds(low_below=low, high_at_or_above=high))
            rows = run_official(cfg) + run_scenarios(config=cfg)
            m = metrics(rows, with_latency=False)
            out.append(
                {
                    "low_below": low,
                    "high_at_or_above": high,
                    "route_accuracy": m["route_accuracy"],
                    "scenario_success": m["scenario_success"],
                    "fraud_f1": m["fraud"]["f1"],
                    "fraud_false_positives": m["fraud"]["confusion"]["fp"],
                }
            )
    return out


def evaluate() -> dict[str, Any]:
    official, fixtures, robust = run_official(), run_fixtures(), run_scenarios()
    labelled_official = [r for r in official if "expected" in r]
    return {
        "notice": "Development benchmark (known labels) and developer-authored synthetic "
        "scenarios. Not evidence of real-world accuracy. No API call was made.",
        "config": {
            "rules_version": DEFAULT_CONFIG.rules_version,
            "scoring_version": DEFAULT_CONFIG.scoring_version,
            "config_hash": DEFAULT_CONFIG.config_hash(),
            "weights": DEFAULT_CONFIG.weights.model_dump(),
            "thresholds": DEFAULT_CONFIG.thresholds.model_dump(),
        },
        "official": {
            "notice": "official synthetic claims with known labels (development benchmark); "
            "CLM-DEMO-001 is unlabelled and reported only",
            "rows": official,
            "metrics": metrics(labelled_official),
        },
        "m2_mock_simulated": {
            "notice": "image evidence is hand-authored SIMULATED data",
            "rows": fixtures,
            "metrics": metrics([r for r in fixtures if "expected" in r]),
        },
        "robustness": {
            "notice": "developer-authored scenarios; expectations frozen before the first run",
            "rows": robust,
            "metrics": metrics(robust),
        },
        "live_extracted": {
            "available": False,
            "note": "no live handoff artifact; live observation reproduced as scenario RB-14",
        },
        "ablation_visual_matching": ablation(),
        "threshold_sensitivity": sensitivity(),
        "external_api_calls": 0,
    }


_ROW_KEYS = (
    "claim_id",
    "description",
    "status",
    "coverage",
    "route",
    "risk",
    "concern",
    "fraud_status",
    "fraud_score",
    "eligible",
    "cited_clauses",
    "signals",
    "validation_status",
    "issue_levels",
    "expected",
    "checks",
    "all_correct",
)


def compact(report: dict[str, Any]) -> dict[str, Any]:
    """Sanitized, deterministic benchmark artifact (committed as results/m3/benchmark.json).

    Keeps per-case outcomes and aggregate metrics; drops snapshots, evidence text,
    validation messages and wall-clock latency (which varies between runs).
    """

    def rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{k: r[k] for k in _ROW_KEYS if k in r} for r in items]

    def bench(name: str) -> dict[str, Any]:
        part = report[name]
        m = {k: v for k, v in part["metrics"].items() if k != "latency_ms"}
        return {"notice": part.get("notice"), "metrics": m, "cases": rows(part["rows"])}

    return {
        "notice": report["notice"],
        "regenerate": "uv run python scripts/m3_evaluate.py",
        "config": report["config"],
        "official": bench("official"),
        "m2_mock_simulated": bench("m2_mock_simulated"),
        "robustness": bench("robustness"),
        "live_extracted": report["live_extracted"],
        "ablation_visual_matching": report["ablation_visual_matching"],
        "threshold_sensitivity": report["threshold_sensitivity"],
        "external_api_calls": report["external_api_calls"],
    }
