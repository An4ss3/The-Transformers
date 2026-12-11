"""Evaluation Center: committed benchmark artifact and local end-to-end runs, kept separate."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import streamlit as st

from vc_workspace import evaluation_m5, style
from vericlaim.pipeline.coordinator import REPO_ROOT

BENCHMARK = REPO_ROOT / "results" / "m3" / "benchmark.json"
E2E_DIR = REPO_ROOT / "results" / "m4"
SECTIONS = {
    "official": "Official synthetic claims (M2 deterministic extraction)",
    "m2_mock_simulated": "M2 handoff fixtures with SIMULATED image evidence",
    "robustness": "Developer-authored robustness scenarios",
}


def _ratio(r: dict[str, Any] | None) -> str:
    if not r or r.get("den") in (None, 0):
        return "n/a (0 cases)"
    return f"{r['num']}/{r['den']} ({r['value']:.0%})"


def render() -> None:
    st.title("Evaluation Center")
    st.warning(
        "Development benchmarks: the four official cases have known labels, and the robustness "
        "scenarios were written by the team. These numbers show that the rules behave as "
        "specified on these cases; they are not independent or real-world validation. No live "
        "end-to-end benchmark is reported unless a genuine live artifact exists."
    )
    if not BENCHMARK.exists():
        st.error("results/m3/benchmark.json not found. Run: uv run python scripts/m3_evaluate.py")
        return
    data = json.loads(BENCHMARK.read_text(encoding="utf-8"))
    tabs = st.tabs(
        [
            "M5 evaluation",
            *SECTIONS.values(),
            "Visual matching ablation",
            "Threshold sensitivity",
            "End-to-end runs",
        ]
    )
    with tabs[0]:
        evaluation_m5.render()
    tabs = tabs[1:]
    for tab, key in zip(tabs[:3], SECTIONS, strict=True):
        with tab:
            _benchmark(data[key])
    with tabs[3]:
        _ablation(data["ablation_visual_matching"])
    with tabs[4]:
        _sensitivity(data["threshold_sensitivity"])
    with tabs[5]:
        _e2e()


def _benchmark(section: dict[str, Any]) -> None:
    if section.get("notice"):
        st.caption(style.md(section["notice"]))
    m = section["metrics"]
    counts = m["counts"]
    cols = st.columns(4)
    cols[0].metric("Scenario success", _ratio(m["scenario_success"]))
    cols[1].metric("Decision scenarios", counts["decision_scenarios"])
    cols[2].metric("Pipeline (expected error) scenarios", counts["pipeline_scenarios"])
    cols[3].metric("Invalid citations", _ratio(m["invalid_citation_rate"]))
    cols = st.columns(4)
    cols[0].metric("Coverage accuracy", _ratio(m["coverage_accuracy"]))
    cols[1].metric("Routing accuracy", _ratio(m["route_accuracy"]))
    cols[2].metric("Automatic decisions correct", _ratio(m["automatic_decision_accuracy"]))
    cols[3].metric("Review rate", _ratio(m["review_rate"]))
    fraud = m["fraud"]
    cols = st.columns(4)
    cols[0].metric("Fraud precision", style.text(fraud["precision"]))
    cols[1].metric("Fraud recall", style.text(fraud["recall"]))
    cols[2].metric("Fraud F1", style.text(fraud["f1"]))
    cols[3].metric("Unknown fraud assessments", _ratio(m["unknown_fraud_assessments"]))
    labels = fraud["label_counts"]
    st.caption(
        f"Fraud labels: {labels['high']} high, {labels['low']} low, {labels['unknown_excluded']} "
        f"unknown (excluded). Confusion TP {fraud['confusion']['tp']}, "
        f"FP {fraud['confusion']['fp']}, "
        f"FN {fraud['confusion']['fn']}, TN {fraud['confusion']['tn']}. With a single positive "
        "case these figures carry no statistical weight."
    )
    left, right = st.columns(2)
    with left:
        st.markdown("**Coverage confusion matrix** (rows expected, columns predicted)")
        _matrix(m["coverage_confusion"], ("covered", "not_covered", "undetermined"))
    with right:
        st.markdown("**Route confusion matrix** (rows expected, columns predicted)")
        _matrix(m["route_confusion"], ("automatic", "human_review", "fraud_review"))
    failures = m["validation_failures"]
    if failures["expected"]:
        st.markdown("**Expected validation failures (pipeline scenarios, not decision accuracy)**")
        st.dataframe(
            [
                {
                    "scenario": f["claim_id"],
                    "expected": f["expected_status"],
                    "actual": f["status"],
                    "rejected at": style.text(f["rejected_at"]),
                    "matched": f["matched"],
                }
                for f in failures["expected"]
            ],
            hide_index=True,
        )
    st.caption(
        f"Unexpected rejections: {failures['unexpected_rejections'] or 'none'}; unexpected errors: "
        f"{failures['unexpected_errors'] or 'none'}."
    )
    st.markdown("**Per-case outcomes**")
    st.dataframe(
        [
            {
                "case": c["claim_id"],
                "description": style.text(c.get("description")),
                "status": c["status"],
                "coverage": style.text(c.get("coverage")),
                "route": style.text(c.get("route")),
                "risk": style.text(c.get("risk")),
                "concern": style.text(c.get("concern")),
                "score": style.text(c.get("fraud_score")),
                "expected": style.text(
                    ", ".join(f"{k}={v}" for k, v in (c.get("expected") or {}).items())
                ),
                "correct": c.get("all_correct"),
            }
            for c in section["cases"]
        ],
        hide_index=True,
        width="stretch",
    )


def _matrix(confusion: dict[str, Any], classes: tuple[str, ...]) -> None:
    matrix = confusion["matrix"]
    rows = [
        {
            "expected": e,
            **{p: matrix.get(e, {}).get(p, 0) for p in classes},
            "count": confusion["expected_counts"].get(e, 0),
        }
        for e in classes
    ]
    st.dataframe(rows, hide_index=True)


def _ablation(data: dict[str, Any]) -> None:
    st.caption(
        "Same visual scenarios under naive exact part matching and Hierarchical Evidence "
        "Matching (part, orientation, zone)."
    )
    st.dataframe(
        [
            {
                "matching": mode,
                "false contradictions": _ratio(v["false_contradictions"]),
                "material contradictions detected": _ratio(v["detected_material_contradictions"]),
                "decisions correct": _ratio(v["decisions_correct"]),
            }
            for mode, v in data.items()
        ],
        hide_index=True,
    )
    for mode, v in data.items():
        with st.expander(f"{mode}: per-scenario"):
            st.dataframe(v["cases"], hide_index=True, width="stretch")


def _sensitivity(rows: list[dict[str, Any]]) -> None:
    st.caption("Official plus robustness scenarios under alternative thresholds.")
    fig = go.Figure()
    for low in sorted({r["low_below"] for r in rows}):
        sub = [r for r in rows if r["low_below"] == low]
        fig.add_trace(
            go.Scatter(
                x=[r["high_at_or_above"] for r in sub],
                y=[r["scenario_success"]["value"] for r in sub],
                mode="lines+markers",
                name=f"low below {low:.2f}",
            )
        )
    fig.add_vline(x=0.65, line_dash="dash", line_color=style.FRAUD, annotation_text="current high")
    fig.update_layout(
        height=320,
        yaxis={"title": "scenario success", "range": [0.9, 1.01]},
        xaxis={"title": "high threshold"},
    )
    st.plotly_chart(fig, width="stretch", key="sensitivity")
    st.dataframe(
        [
            {
                "low below": r["low_below"],
                "high at or above": r["high_at_or_above"],
                "scenarios": _ratio(r["scenario_success"]),
                "route": _ratio(r["route_accuracy"]),
                "fraud F1": style.text(r["fraud_f1"]),
                "false positives": r["fraud_false_positives"],
            }
            for r in rows
        ],
        hide_index=True,
        width="stretch",
    )


def _e2e() -> None:
    st.caption(
        "Local end-to-end runs written by `uv run python scripts/m4_e2e.py --mode <mode>` "
        "(raw claim -> M2 -> M3 -> TrustGate). Each mode is shown separately."
    )
    files = sorted(Path(E2E_DIR).glob("e2e-*.json")) if E2E_DIR.exists() else []
    if not files:
        st.info("No end-to-end artifact yet. Run the CLI above.")
        return
    for path in files:
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("mode") == "live" and not any(
            r.get("live_inference") for r in report["rows"]
        ):
            title = "live (requested, no successful live inference: not a live benchmark)"
        else:
            title = report.get("mode", path.stem)
        s = report["summary"]
        with st.expander(
            f"{title}: {s['correct']}/{s['labelled']} labelled claims correct", expanded=True
        ):
            st.caption(
                style.md(f"{report['notice']} Image evidence: {report['image_evidence_source']}.")
            )
            st.dataframe(
                [
                    {
                        "claim": r["claim_id"],
                        "marker": r["marker"],
                        "coverage": style.text(r["coverage"]),
                        "route": style.text(r["route"]),
                        "risk": style.text(r["fraud_risk"]),
                        "score": style.text(r["fraud_score"]),
                        "eligible": style.text(r["eligible_amount_eur"]),
                        "validation": r["validation_status"],
                        "extraction ms": r["extraction_ms"],
                        "reasoning ms": r["reasoning_ms"],
                        "mismatches": style.text(r.get("mismatches")),
                    }
                    for r in report["rows"]
                ],
                hide_index=True,
                width="stretch",
            )
