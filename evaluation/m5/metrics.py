"""Metrics with explicit denominators for abstentions and unpublished decisions."""

from __future__ import annotations

import math
from statistics import median
from typing import Any

RISKS = ("low", "high", "unknown")
ROUTES = ("automatic", "human_review", "fraud_review")
COVERAGES = ("covered", "not_covered", "undetermined")


def rate(count: int, total: int) -> dict[str, int | float | None]:
    return {"count": count, "total": total, "rate": round(count / total, 6) if total else None}


def confusion(
    rows: list[dict[str, Any]], field: str, classes: tuple[str, ...]
) -> dict[str, dict[str, int]]:
    matrix = {label: dict.fromkeys((*classes, "unpublished"), 0) for label in classes}
    for row in rows:
        expected = row["expected"][field]
        actual = row[field] if row["official_output_published"] else "unpublished"
        matrix[expected][actual] += 1
    return matrix


def decision_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    labelled = [row for row in rows if "expected" in row]
    fraud = confusion(labelled, "fraud_risk", RISKS)
    tp, fp, fn, tn = (
        fraud["high"]["high"],
        fraud["low"]["high"],
        fraud["high"]["low"],
        fraud["low"]["low"],
    )
    evaluated = tp + tn + fp + fn
    known = sum(sum(fraud[label].values()) for label in ("low", "high"))
    abstained = fraud["low"]["unknown"] + fraud["high"]["unknown"]
    unpublished = fraud["low"]["unpublished"] + fraud["high"]["unpublished"]
    automatic = [
        row for row in labelled if row["route"] == "automatic" and row["official_output_published"]
    ]
    published = [row for row in rows if row["official_output_published"]]
    return {
        "labelled": len(labelled),
        "unlabelled": len(rows) - len(labelled),
        "complete_match": rate(sum(row["correct"] for row in labelled), len(labelled)),
        "automatic": rate(len(automatic), len(labelled)),
        "automatic_complete_match": rate(sum(row["correct"] for row in automatic), len(automatic)),
        "published": rate(len(published), len(rows)),
        "human_review": rate(sum(row["route"] == "human_review" for row in published), len(rows)),
        "fraud_review": rate(sum(row["route"] == "fraud_review" for row in published), len(rows)),
        "invalid_citations": rate(
            sum(not row["citations_valid"] for row in published), len(published)
        ),
        "coverage": confusion(labelled, "coverage", COVERAGES),
        "routing": confusion(labelled, "route", ROUTES),
        "fraud": {
            "confusion": fraud,
            "known_references": known,
            "risk_assessment_coverage": rate(evaluated, known),
            "abstained_on_known_references": abstained,
            "unpublished_on_known_references": unpublished,
            "conditional_accuracy": rate(tp + tn, evaluated),
            "accuracy_over_known_references": rate(tp + tn, known),
            "precision_on_known_references": rate(tp, tp + fp),
            "recall_over_known_positives": rate(tp, sum(fraud["high"].values())),
            "f1_over_known_references": rate(2 * tp, tp + fp + sum(fraud["high"].values())),
        },
    }


def latency(values: list[float]) -> dict[str, float | int | None]:
    ordered = sorted(values)
    if not ordered:
        return {"count": 0, "median_ms": None, "p95_ms": None}
    return {
        "count": len(ordered),
        "median_ms": round(median(ordered), 3),
        "p95_ms": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 3),
    }
