"""M5 offline evaluation using the normal M4 entry points."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from evaluation.m3.runner import ablation
from evaluation.m4.e2e import reevaluate, row, run_e2e
from evaluation.m5.dataset import load_cases, write_case
from evaluation.m5.metrics import decision_metrics, latency, rate
from evaluation.m5.validation import trustgate_ablation
from vericlaim.agents.vocabulary import SemanticField, evidence_value, find_evidence
from vericlaim.core.config import Settings
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRun, RunMode

OFFLINE_MODES = (RunMode.DETERMINISTIC, RunMode.SIMULATION)


def _offline_settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key=None, gemini_model=None)


def _with_citations(summary: dict[str, Any], run: AnalysisRun) -> dict[str, Any]:
    result = run.reasoning
    citations_valid = False
    if result and result.decision and result.snapshot:
        references = set(result.decision.citations)
        snapshot_ids = {evidence.evidence_id for evidence in result.snapshot.store.evidences}
        citations_valid = bool(references) and references <= snapshot_ids
    # Provider messages and file diagnostics can carry host or customer information.
    safe_summary = {
        name: value
        for name, value in summary.items()
        if name not in ("errors", "missing_information")
    }
    return {
        **safe_summary,
        "citations_valid": citations_valid,
        "error_codes": sorted({error.code.value for error in run.errors}),
        "missing_information_count": len(run.missing_evidence),
    }


def _extraction(case: dict[str, Any], run: AnalysisRun) -> dict[str, Any]:
    declaration, estimate = case["declaration"], case["estimate"]
    expected = {
        SemanticField.INCIDENT_DATE: declaration["date"],
        SemanticField.DECLARED_AMOUNT: declaration["amount"],
        SemanticField.ESTIMATE_DATE: estimate["date"] if estimate else None,
        SemanticField.REPAIR_AMOUNT: estimate["amount"] if estimate else None,
    }
    evidence = run.handoff.store.evidences if run.handoff else ()
    actual: dict[str, Any] = {}
    checks = {}
    for field, expected_value in expected.items():
        observations = find_evidence(evidence, field)
        values = [evidence_value(item) for item in observations]
        actual[field] = values
        checks[field] = values == ([] if expected_value is None else [expected_value])

    amounts = find_evidence(evidence, SemanticField.REPAIR_AMOUNT)
    currencies = [item.attributes.get("currency") for item in amounts if item.attributes]
    actual["repair_currency"] = currencies
    checks["repair_currency"] = currencies == ([estimate["currency"]] if estimate else [])
    return {
        "expected": {**expected, "repair_currency": estimate["currency"] if estimate else None},
        "actual": actual,
        "checks": checks,
    }


def _generalization(coordinator: Coordinator) -> tuple[dict[str, Any], list[AnalysisRun]]:
    cases, digest = load_cases()
    rows, runs = [], []
    with TemporaryDirectory(prefix="vericlaim-m5-") as directory:
        for case in cases:
            folder = Path(directory) / case["id"]
            source = write_case(case, folder)
            run = coordinator.analyze_file(
                source,
                claim_id=case["id"],
                roots=(folder,),
                display_root=folder,
                mode=RunMode.DETERMINISTIC,
            )
            runs.append(run)
            summary = _with_citations(row(run, None), run)
            expected = case["expected"]
            checks = {
                field: summary[field] == value
                for field, value in expected.items()
                if field != "required_clauses"
            }
            checks["required_clauses"] = set(expected["required_clauses"]) <= set(
                summary["cited_clauses"]
            )
            checks["release_contract"] = (
                summary["official_output_published"]
                and summary["validation_status"] == "l3_validated"
                and summary["official_output_keys_ok"]
                and summary["evidence_store_schema_valid"]
                and summary["citations_valid"]
                and summary["external_requests"] == 0
            )
            rows.append(
                {
                    **summary,
                    "scenario": case["scenario"],
                    "expected": expected,
                    "checks": checks,
                    "correct": all(checks.values()),
                    "extraction": _extraction(case, run),
                }
            )

    field_results = [ok for item in rows for ok in item["extraction"]["checks"].values()]
    absent_checks = [
        item["extraction"]["checks"][field]
        for item in rows
        for field, expected in item["extraction"]["expected"].items()
        if expected is None
    ]
    return {
        "dataset": "cases.json",
        "dataset_sha256": digest,
        "mode": RunMode.DETERMINISTIC.value,
        "metrics": decision_metrics(rows),
        "extraction_field_checks": rate(sum(field_results), len(field_results)),
        "unsupported_value_checks": rate(
            sum(not check for check in absent_checks), len(absent_checks)
        ),
        "rows": rows,
    }, runs


def _official(mode: RunMode, coordinator: Coordinator) -> tuple[dict[str, Any], list[AnalysisRun]]:
    report, runs = run_e2e(mode, coordinator=coordinator)
    rows = [
        _with_citations(summary, run) for summary, run in zip(report["rows"], runs, strict=True)
    ]
    return {**report, "rows": rows, "metrics": decision_metrics(rows)}, runs


def _performance(coordinator: Coordinator, repetitions: int) -> dict[str, Any]:
    results = {}
    for mode in OFFLINE_MODES:
        run_e2e(mode, coordinator=coordinator)  # warm-up pass, excluded
        rows = []
        for _ in range(repetitions):
            report, _ = run_e2e(mode, coordinator=coordinator)
            rows.extend(report["rows"])
        results[mode.value] = {
            field: latency([row[field] for row in rows if row[field] is not None])
            for field in ("extraction_ms", "reasoning_ms", "total_ms")
        }
        results[mode.value]["external_requests"] = sum(row["external_requests"] for row in rows)
        results[mode.value]["unpublished"] = sum(
            not row["official_output_published"] for row in rows
        )
    return {"warmup_passes": 1, "measured_passes": repetitions, "modes": results}


def evaluate(*, repetitions: int = 10, live_handoffs: Path | None = None) -> dict[str, Any]:
    if repetitions < 0:
        raise ValueError("repetitions must be nonnegative")
    coordinator = Coordinator(settings_loader=_offline_settings)
    official = {}
    for mode in OFFLINE_MODES:
        official[mode.value], _ = _official(mode, coordinator)
    generalization, runs = _generalization(coordinator)
    semantics = trustgate_ablation(runs)
    visuals = ablation()
    performance = _performance(coordinator, repetitions) if repetitions else None
    live: dict[str, Any] = {"status": "not_provided"}
    if live_handoffs is not None:
        replay, replayed = reevaluate(live_handoffs, coordinator=coordinator)
        if replay["mode"] != RunMode.LIVE.value:
            raise ValueError("expected saved live handoffs")
        if len({run.claim_id for run in replayed}) != len(replayed):
            raise ValueError("expected one saved handoff per claim")
        rows = [
            _with_citations(summary, run)
            for summary, run in zip(replay["rows"], replayed, strict=True)
        ]
        live = {
            "status": "replayed",
            "new_external_requests": 0,
            "original_recorded_external_requests": replay["external_requests"],
            "metrics": decision_metrics(rows),
            "rows": rows,
        }

    release_checks = {
        "official_modes": all(
            item["summary"]["correct"] == item["summary"]["labelled"] > 0
            and item["summary"]["published"] == item["summary"]["claims"]
            and item["summary"]["l3_validated"] == item["summary"]["claims"]
            and item["summary"]["evidence_store_schema_valid"] == item["summary"]["claims"]
            and item["metrics"]["invalid_citations"]["count"] == 0
            and item["external_requests"] == 0
            for item in official.values()
        ),
        "frozen_synthetic_cases": all(row["correct"] for row in generalization["rows"]),
        "extraction": generalization["extraction_field_checks"]["rate"] == 1.0,
        "trustgate": semantics["passed"],
        "latency_runs": (
            all(
                mode["external_requests"] == 0 and mode["unpublished"] == 0
                for mode in performance["modes"].values()
            )
            if performance is not None
            else None
        ),
    }
    return {
        "format": "vericlaim.m5.evaluation.v1",
        "scope": "Synthetic fixtures authored by the developers. Vision simulation uses fixtures.",
        "offline_passed": all(check is not False for check in release_checks.values()),
        "release_checks": release_checks,
        "official": official,
        "raw_synthetic": generalization,
        "trustgate_ablation": semantics,
        "visual_matching_ablation_m3": visuals,
        "local_performance": performance,
        "live_handoff_replay": live,
    }
