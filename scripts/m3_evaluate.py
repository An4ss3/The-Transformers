"""Run the M3 evaluation offline and write ``results/m3/evaluation.json``.

Usage::

    uv run python scripts/m3_evaluate.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from evaluation.m3.runner import compact, evaluate  # noqa: E402


def _pct(r: dict) -> str:
    return "n/a" if r["value"] is None else f"{r['value']:.0%} ({r['num']}/{r['den']})"


def main() -> int:
    report = evaluate()
    out = REPO / "results" / "m3"
    out.mkdir(parents=True, exist_ok=True)
    (out / "evaluation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "benchmark.json").write_text(
        json.dumps(compact(report), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    for name in ("official", "m2_mock_simulated", "robustness"):
        m = report[name]["metrics"]
        f = m["fraud"]
        v = m["validation_failures"]
        print(
            f"== {name}: scenarios {_pct(m['scenario_success'])} | decisions "
            f"{_pct(m['decision_success'])}, coverage {_pct(m['coverage_accuracy'])}, route "
            f"{_pct(m['route_accuracy'])}, automatic {_pct(m['automatic_decision_accuracy'])}, "
            f"review rate {_pct(m['review_rate'])}, unknown fraud "
            f"{_pct(m['unknown_fraud_assessments'])} | fraud P/R/F1 {f['precision']}/"
            f"{f['recall']}/{f['f1']} {f['confusion']} | invalid citations "
            f"{_pct(m['invalid_citation_rate'])} | expected failures "
            f"{[(x['claim_id'], x['status'], x['rejected_at']) for x in v['expected']]}, "
            f"unexpected {v['unexpected_rejections'] + v['unexpected_errors']} | latency "
            f"mean/p95 {m['latency_ms']['mean']}/{m['latency_ms']['p95']} ms "
            f"(n={m['latency_ms']['n']})"
        )
        for row in report[name]["rows"]:
            mark = (
                ""
                if "expected" not in row
                else (" OK" if row.get("all_correct") else f" MISMATCH {row['checks']}")
            )
            print(
                f"   {row['claim_id']:13} {row['status']:8} {row['coverage']}/{row['route']}/"
                f"{row['risk']} ({row['concern']}) score={row['fraud_score']} "
                f"eligible={row['eligible']} clauses={row['cited_clauses']}{mark}"
            )
    print("== ablation (visual matching)")
    for mode, data in report["ablation_visual_matching"].items():
        print(
            f"   {mode:12} false contradictions {_pct(data['false_contradictions'])}, "
            f"material contradictions detected {_pct(data['detected_material_contradictions'])}"
            f", decisions correct {_pct(data['decisions_correct'])}"
        )
    print("== threshold sensitivity (official + robustness)")
    for s in report["threshold_sensitivity"]:
        print(
            f"   low<{s['low_below']:.2f} high>={s['high_at_or_above']:.2f}: route "
            f"{_pct(s['route_accuracy'])}, scenarios {_pct(s['scenario_success'])}, "
            f"fraud F1 {s['fraud_f1']}, FP {s['fraud_false_positives']}"
        )
    print("wrote results/m3/evaluation.json (full, local) and results/m3/benchmark.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
