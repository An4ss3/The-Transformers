"""M5 views of the Evaluation Center. Reads results/m5/*.json only (no metric in code)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import plotly.graph_objects as go
import streamlit as st

from vc_workspace import style
from vericlaim.pipeline.coordinator import REPO_ROOT

M5 = REPO_ROOT / "results" / "m5"
FIGURES = M5 / "figures"


def _load(name: str) -> dict[str, Any] | None:
    path = M5 / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _r(x: Any) -> str:
    if not isinstance(x, dict) or "den" not in x:
        return style.text(x)
    if not x["den"]:
        return "unavailable (0 cases)"
    return f"{x['num']}/{x['den']} ({x['value']:.0%})"


def _heatmap(conf: dict[str, Any], title: str, key: str) -> None:
    rows = conf["classes"]
    cols = [*rows, "none"]
    z = [[conf["matrix"][r].get(c, 0) for c in cols] for r in rows]
    colors = [[0, "#F5F7FA"], [1, style.BLUE]]
    fig = go.Figure(
        go.Heatmap(
            z=z, x=cols, y=rows, colorscale=colors, text=z, texttemplate="%{text}", showscale=False
        )
    )
    fig.update_layout(
        title=title,
        height=320,
        margin={"t": 40, "b": 10},
        xaxis_title="predicted",
        yaxis_title="expected",
        yaxis_autorange="reversed",
    )
    st.plotly_chart(fig, width="stretch", key=key)


def render() -> None:
    summary = _load("benchmark-summary.json")
    if summary is None:
        st.info("No M5 artifact yet. Run: uv run python scripts/m5_benchmark.py (offline).")
        return
    manifest = _load("experiment-manifest.json") or {}
    st.caption(style.md(summary["notice"]))
    st.caption(
        style.md(
            f"Generated {manifest.get('timestamp_utc')} from commit "
            f"{(manifest.get('source_commit') or '')[:7]}"
            + (" (working tree modified)" if manifest.get("working_tree_modified") else "")
            + f"; external Gemini requests: {manifest.get('external_gemini_requests')}."
        )
    )
    tabs = st.tabs(
        [
            "Benchmarks",
            "Generalization",
            "Extraction",
            "Ablations",
            "Security",
            "Performance",
            "Acceptance",
            "Live",
        ]
    )
    with tabs[0]:
        _benchmarks(summary)
    with tabs[1]:
        _generalization(summary)
    with tabs[2]:
        _extraction()
    with tabs[3]:
        _ablations()
    with tabs[4]:
        _security()
    with tabs[5]:
        _performance()
    with tabs[6]:
        _acceptance()
    with tabs[7]:
        _live(summary)


def _benchmarks(s: dict[str, Any]) -> None:
    rows = []
    for key, label, provenance in (
        ("official_deterministic", "Official (deterministic)", "4 known labels + 1 unlabelled"),
        ("official_simulation", "Official (simulated vision)", "same claims, SIMULATED images"),
    ):
        o = s[key]
        rows.append(
            {
                "benchmark": label,
                "provenance": provenance,
                "cases": o["claims"],
                "fraud positives": o["fraud"]["positives"],
                "decision success": _r(o["correct"]),
                "L3 validated": _r(o["l3_validated"]),
                "external requests": o["external_requests"],
            }
        )
    rb = s["robustness_m3"]
    rows.append(
        {
            "benchmark": "Robustness (M3)",
            "provenance": "developer-authored scenarios",
            "cases": rb["counts"]["labelled"],
            "fraud positives": rb["fraud"]["label_counts"]["high"],
            "decision success": _r(rb["decision_success"]),
            "L3 validated": _r(rb["l3_validated_decisions"]),
            "external requests": 0,
        }
    )
    for key, label in (
        ("generalization_holdout", "Generalization holdout (M5)"),
        ("generalization_dev", "Generalization dev (M5)"),
    ):
        g = s[key]
        rows.append(
            {
                "benchmark": label,
                "provenance": "developer-authored, frozen labels",
                "cases": g["scenarios"],
                "fraud positives": g["fraud"]["positives"],
                "decision success": _r(g["full_success"]),
                "L3 validated": _r(g["l3_validated"]),
                "external requests": 0,
            }
        )
    live = s["live"]
    available = live.get("available")
    rows.append(
        {
            "benchmark": "Genuine live (Gemini, one run)",
            "provenance": "official claims; vision on 1 of 4 image claims"
            if available
            else "pending",
            "cases": 5 if available else "unavailable",
            "fraud positives": 1 if available else "unavailable",
            "decision success": _r(live["official_decision_conformity"])
            if available
            else "unavailable",
            "L3 validated": _r(live["l3_validated"]) if available else "unavailable",
            "external requests": 6 if available else "unavailable",
        }
    )
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption("Benchmarks are never merged into one headline accuracy.")
    path = FIGURES / "fraud-prf.png"
    if path.exists():
        st.image(
            str(path), caption="Fraud-investigation routing per benchmark (results/m5/figures)"
        )


def _generalization(s: dict[str, Any]) -> None:
    g, d = s["generalization_holdout"], s["generalization_dev"]
    ba = s["before_after_corrections"]
    cols = st.columns(4)
    cols[0].metric("Holdout full success", _r(g["full_success"]))
    cols[1].metric("Holdout routing", _r(g["routing_accuracy_all"]))
    cols[2].metric("Dev full success", _r(d["full_success"]))
    cols[3].metric("Fraud positives (holdout)", g["fraud"]["positives"])
    st.caption(
        style.md(
            f"First run before corrections: holdout {_r(ba['first_run']['holdout'])}, dev "
            f"{_r(ba['first_run']['dev'])}. Dataset hash "
            f"{s['generalization_dataset']['sha256_lf'][:12]}, "
            f"frozen {s['generalization_dataset']['frozen']['frozen_at_utc']}."
        )
    )
    conf = _load("coverage-confusion-matrix.json")
    routing = _load("routing-confusion-matrix.json")
    left, right = st.columns(2)
    with left:
        _heatmap(conf["generalization_holdout"], "Coverage (holdout)", "m5_cov")
    with right:
        _heatmap(routing["generalization_holdout"], "Routing (holdout)", "m5_route")
    fraud = g["fraud"]["strict"]
    c = fraud["confusion"]
    st.markdown(
        style.md(
            f"Fraud (holdout, strict): TP {c['tp']}, FP {c['fp']}, FN {c['fn']} (includes "
            f"abstentions on positives), TN {c['tn']}, abstained negatives "
            f"{c.get('abstained_negatives', 'n/a')} (not counted as TN); precision "
            f"{_r(fraud['precision'])}, recall {_r(fraud['recall'])}; abstentions "
            f"{g['fraud']['abstentions']['count']}."
        )
    )
    if s["generalization_all"]["mismatches"]:
        st.warning(
            style.md("Remaining mismatches: " + json.dumps(s["generalization_all"]["mismatches"]))
        )
    cases = _load("per-case-results.json")
    if cases:
        st.dataframe(
            [
                {
                    "id": r["id"],
                    "split": r["split"],
                    "category": r["category"],
                    "mode": r["mode"],
                    "expected": "/".join(
                        r["expected"][k] for k in ("coverage", "route", "fraud_risk")
                    ),
                    "actual": f"{r['coverage']}/{r['route']}/{r['fraud_risk']}",
                    "score": style.text(r["fraud_score"]),
                    "correct": r["correct"],
                    "mismatches": style.text(r["mismatches"]),
                }
                for r in cases["generalization"]
            ],
            hide_index=True,
            width="stretch",
        )


def _extraction() -> None:
    e = _load("extraction-metrics.json")
    if not e:
        st.info("unavailable")
        return
    for key, label in (
        ("official", "Official claims (deterministic M2)"),
        ("generalization", "Generalization raw files (deterministic M2)"),
    ):
        o = e[key]["summary"]["overall"]
        st.markdown(f"**{label}**")
        cols = st.columns(5)
        cols[0].metric("Exact match", _r(o["exact_match_accuracy"]))
        cols[1].metric("Precision", _r(o["precision"]))
        cols[2].metric("Recall", _r(o["recall"]))
        cols[3].metric("Unsupported values", _r(o["unsupported_value_rate"]))
        cols[4].metric("Citation lines correct", _r(o["citation_support_rate"]))
    v = e["vision_genuine"]
    st.markdown("**Genuine vision (Gemini: M2 smoke test + M5 live benchmark, same drawing)**")
    if v.get("available"):
        st.dataframe(
            [
                {"check": k, **{r["sample"]: r["checks"][k] for r in v["rows"]}}
                for k in v["per_field"]
            ],
            hide_index=True,
        )
        st.caption(
            style.md(
                f"Samples: {v['samples']} (distinct images: {v['distinct_images']}); bbox IoU "
                f"{v['bbox_iou']}; repeatability {v['repeatability']}. {v['notice']}"
            )
        )
    st.caption(style.md(e["vision_simulated_excluded"]))


def _ablations() -> None:
    a = _load("ablation-results.json")
    if not a:
        st.info("unavailable")
        return
    for name, caption in (
        ("l3-ablation.png", "TrustGate L3 ablation"),
        ("hierarchical-ablation.png", "Hierarchical Evidence Matching"),
        ("threshold-sensitivity.png", "Threshold sensitivity"),
        ("multimodal.png", "Execution modes"),
    ):
        if (FIGURES / name).exists():
            st.image(str(FIGURES / name), caption=caption)
    l3 = a["l3"]
    st.dataframe([{"mutation": k, **v} for k, v in l3["per_mutation"].items()], hide_index=True)
    st.caption(style.md(l3["notice"]))
    st.markdown("**Resolution Advisor + What-If (hypothetical)**")
    st.dataframe(
        [
            {
                k: style.text(r[k])
                for k in (
                    "id",
                    "original_route",
                    "hypothetical_route",
                    "hypothetical_coverage",
                    "remaining_contradictions",
                )
            }
            for r in a["advisor_whatif"]["rows"]
        ],
        hide_index=True,
    )


def _security() -> None:
    sec = _load("security-report.json")
    if not sec:
        st.info("unavailable")
        return
    st.metric("Threats with passing tests", f"{sec['passed']}/{sec['threats']}")
    st.caption(style.md(sec["scope"]))
    st.dataframe(
        [
            {
                "area": r["area"],
                "threat": r["threat"],
                "mitigation": r["mitigation"],
                "tests": len(r["tests"]),
                "status": r["status"],
            }
            for r in sec["rows"]
        ],
        hide_index=True,
        width="stretch",
    )


def _performance() -> None:
    p = _load("performance-metrics.json")
    if not p:
        st.info("unavailable")
        return
    if (FIGURES / "latency.png").exists():
        st.image(str(FIGURES / "latency.png"))
    st.dataframe(
        [
            {
                "mode": m,
                "runs": v["runs"],
                "failures": v["failures"],
                "extraction mean ms": v["extraction_ms"]["mean"],
                "reasoning mean ms": v["reasoning_ms"]["mean"],
                "end-to-end median ms": v["end_to_end_ms"]["median"],
                "end-to-end p95 ms": v["end_to_end_ms"]["p95"],
            }
            for m, v in p["modes"].items()
        ],
        hide_index=True,
    )
    st.caption(style.md(p["billing"] + " " + p["live"]["notice"]))


def _acceptance() -> None:
    acc = _load("acceptance-report.json")
    if not acc:
        st.info("unavailable")
        return
    st.caption(style.md(f"Counts: {acc['counts']}. Run: {acc['command']}"))
    st.dataframe(
        [
            {
                k: style.text(r[k])
                for k in ("id", "capability", "mode", "kind", "status", "limitation")
            }
            for r in acc["rows"]
        ],
        hide_index=True,
        width="stretch",
    )


def _live(s: dict[str, Any]) -> None:
    live = s["live"]
    if not live.get("available"):
        st.warning(style.md("Genuine live end-to-end benchmark: not run. No live metric is shown."))
        return
    report = _load("live-benchmark.json") or {}
    st.info(style.md(live["notice"]))
    cols = st.columns(4)
    cols[0].metric("Official labels matched", _r(live["official_decision_conformity"]))
    cols[1].metric("Fully live multimodal", live["fully_live_text"])
    cols[2].metric("Provider calls succeeded", _r(live["provider_call_success"]))
    cols[3].metric("Tokens (one successful call)", live["tokens"]["total_tokens"])
    st.dataframe(
        [
            {"execution": k, "claims": ", ".join(v) or "-"}
            for k, v in live["live_execution"].items()
        ],
        hide_index=True,
    )
    diag = report.get("provider_diagnosis") or {}
    if diag:
        st.markdown("**Provider calls (recorded, not re-sent)**")
        st.dataframe(
            [
                {
                    k: style.text(r[k])
                    for k in (
                        "claim_id",
                        "attachment",
                        "http_status",
                        "category",
                        "latency_ms",
                        "attempts",
                        "total_tokens",
                    )
                }
                for r in diag["rows"]
            ],
            hide_index=True,
            width="stretch",
        )
        for line in diag["findings"]:
            st.caption(style.md(line))
    syn = report.get("syn001") or {}
    if syn:
        st.markdown(
            style.md(
                f"**{syn.get('claim_id', 'Live mismatch')}: why the genuine live decision "
                "differs from the label**"
            )
        )
        for line in syn["decision_chain"]:
            st.markdown(style.md(f"- {line}"))
        st.caption(style.md(syn["assessment"]))
    replay = report.get("replay") or {}
    if replay:
        st.caption(
            style.md(
                "Offline replay of the saved live evidence with the current code (not a new live "
                f"extraction): decision changes {replay['decision_changes']}, classification "
                f"changes {replay['classification_changes']}."
            )
        )
    controls = s.get("visual_controls")
    if controls:
        st.caption(
            style.md(
                f"Visual negative controls (frozen, developer-authored): {_r(controls['correct'])}"
                f" correct; mismatches {controls['mismatches']}."
            )
        )


__all__ = ["Path", "render"]
