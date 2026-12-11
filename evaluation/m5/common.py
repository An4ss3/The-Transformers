"""Shared helpers: offline coordinator, ratios with explicit denominators, metrics."""

from __future__ import annotations

import hashlib
import statistics
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from vericlaim.core.config import Settings
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator

RESULTS = REPO_ROOT / "results" / "m5"


def offline_settings() -> Settings:
    """Settings that ignore .env and the environment: no key, no model, never live."""
    return Settings(_env_file=None, gemini_api_key=None, gemini_model=None)  # type: ignore[call-arg]


def offline_coordinator() -> Coordinator:
    return Coordinator(settings_loader=offline_settings)


def ratio(num: int, den: int) -> dict[str, Any]:
    """``value`` is ``None`` (not 0) when the denominator is 0."""
    return {"value": round(num / den, 4) if den else None, "num": num, "den": den}


def sha256_lf(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def confusion(
    pairs: Iterable[tuple[str | None, str | None]], classes: Sequence[str]
) -> dict[str, Any]:
    """``pairs`` = (expected, predicted). ``None`` predictions are counted as 'none'."""
    pairs = list(pairs)
    cols = [*classes, "none"]
    matrix = {e: dict.fromkeys(cols, 0) for e in classes}
    for exp, pred in pairs:
        if exp in matrix:
            matrix[exp][pred if pred in classes else "none"] += 1
    per_class = {}
    for c in classes:
        tp = matrix[c][c]
        predicted = sum(matrix[e][c] for e in classes)
        actual = sum(matrix[c].values())
        per_class[c] = {
            "precision": ratio(tp, predicted),
            "recall": ratio(tp, actual),
            "support": actual,
        }
    return {
        "classes": list(classes),
        "matrix": matrix,
        "per_class": per_class,
        "accuracy": ratio(sum(matrix[c][c] for c in classes), len(pairs)),
    }


def binary(
    rows: Iterable[tuple[bool, str | None]],
) -> dict[str, Any]:
    """Fraud-investigation metrics. ``rows`` = (expected_positive, predicted_risk).

    Predicted positive = risk ``high``; ``low`` is a negative prediction; anything else
    (``unknown``, no decision) is an ABSTENTION. An abstention is never a correct prediction:

    * ``strict``: abstaining on a positive case is a false negative; abstaining on a
      negative case is NOT a true negative (it is reported as ``abstained_negatives``, and
      ``specificity_all_negatives`` counts it as a miss). ``false_positive_rate`` uses the
      negatives that were actually assessed.
    * ``excluding_abstentions``: the same metrics on assessed cases only.
    * ``three_way``: the full expected x {high, low, abstained} table.
    """
    rows = list(rows)
    scored = [(e, p) for e, p in rows if p in ("high", "low")]
    abst = [(e, p) for e, p in rows if p not in ("high", "low")]

    def counts(items: list[tuple[bool, str | None]]) -> dict[str, int]:
        return {
            "tp": sum(e and p == "high" for e, p in items),
            "fp": sum((not e) and p == "high" for e, p in items),
            "fn": sum(e and p != "high" for e, p in items),
            "tn": sum((not e) and p == "low" for e, p in items),
            "abstained_negatives": sum((not e) and p not in ("high", "low") for e, p in items),
        }

    def scores(c: dict[str, int]) -> dict[str, Any]:
        precision = ratio(c["tp"], c["tp"] + c["fp"])
        recall = ratio(c["tp"], c["tp"] + c["fn"])
        p, r = precision["value"], recall["value"]
        f1 = round(2 * p * r / (p + r), 4) if p is not None and r is not None and p + r else None
        return {
            "confusion": c,
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "false_positive_rate": ratio(c["fp"], c["fp"] + c["tn"]),
            "false_negative_rate": ratio(c["fn"], c["fn"] + c["tp"]),
            "specificity_all_negatives": ratio(
                c["tn"], c["tn"] + c["fp"] + c["abstained_negatives"]
            ),
        }

    def table(expected: bool) -> dict[str, int]:
        sel = [p for e, p in rows if e is expected]
        return {
            "high": sum(p == "high" for p in sel),
            "low": sum(p == "low" for p in sel),
            "abstained": sum(p not in ("high", "low") for p in sel),
        }

    return {
        "cases": len(rows),
        "positives": sum(e for e, _ in rows),
        "negatives": sum(not e for e, _ in rows),
        "abstentions": {
            "count": len(abst),
            "on_positive_cases": sum(e for e, _ in abst),
            "on_negative_cases": sum(not e for e, _ in abst),
        },
        "assessment_coverage": ratio(len(scored), len(rows)),
        "three_way": {"positive": table(True), "negative": table(False)},
        "strict": scores(counts(rows)),
        "excluding_abstentions": scores(counts(scored)),
    }


def latency(values: Iterable[float | None]) -> dict[str, Any]:
    v = sorted(x for x in values if x is not None)
    if not v:
        return {"n": 0, "mean": None, "median": None, "p95": None, "min": None, "max": None}
    return {
        "n": len(v),
        "mean": round(statistics.mean(v), 3),
        "median": round(statistics.median(v), 3),
        "p95": round(v[max(0, round(0.95 * len(v)) - 1)], 3),
        "min": round(v[0], 3),
        "max": round(v[-1], 3),
    }
