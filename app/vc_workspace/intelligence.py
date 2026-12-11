"""FraudDNA, Contract Intelligence, Resolution Advisor and What-If Lab views."""

from __future__ import annotations

import json
from datetime import date

import plotly.graph_objects as go
import streamlit as st

from vc_workspace import state, style
from vericlaim.agents.vocabulary import CANONICAL_PARTS, DAMAGE_TYPES, IMAGE_QUALITIES, SEVERITIES
from vericlaim.pipeline import exports, views
from vericlaim.pipeline.actions import ActionError, run_what_if
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.reasoning.whatif import AddObservation, AddRepairEstimate, ReplaceValue

CATEGORY_COLOR = {
    "financial": "#2563EB",
    "temporal": "#7C3AED",
    "visual": "#D97706",
    "documentary": "#0891B2",
    "duplication": "#DC2626",
}


def render_fraud(run: AnalysisRun) -> None:
    f = views.fraud_view(run)
    if f is None:
        st.info("No fraud assessment: reasoning did not run for this analysis.")
        return
    cols = st.columns(4)
    cols[0].metric("FraudDNA index", style.fmt_score(f["score"]))
    with cols[1]:
        st.caption("Concern band")
        style.badge(style.CONCERN, f["concern_level"])
    cols[2].metric("Official risk", f["official_risk"])
    cols[3].metric("Assessment", f["status"])
    t = f["thresholds"]
    st.caption(
        f"{f['notice']} Scoring {f['scoring_version']}; thresholds: low below "
        f"{t['low_below']:.2f}, high at or above {t['high_at_or_above']:.2f} (experimental, set on "
        "the known synthetic cases). A low index does not mean automatic approval: coverage "
        "blockers and missing evidence still route to human review."
    )
    if f["status"] != "evaluated":
        st.warning(
            f"Assessment incomplete: the index is unknown (partial value {f['partial_score']:.2f} "
            "from the rules that could run). Unknown risk is not low risk."
        )
        for m in f["missing_prerequisites"]:
            st.markdown("- Missing prerequisite: " + style.md(m))

    st.markdown("#### Category contributions")
    if f["contributions"]:
        fig = go.Figure()
        for c in f["contributions"]:
            fig.add_trace(
                go.Bar(
                    x=[c["weight"]],
                    y=["index"],
                    orientation="h",
                    name=f"{c['rule_id']} ({c['category']})",
                    marker_color=CATEGORY_COLOR.get(c["category"], style.GRAY),
                    text=f"{c['rule_id']} {c['weight']:.2f}",
                    textposition="inside",
                )
            )
        for value, label, color in (
            (t["low_below"], "low / intermediate", style.HUMAN),
            (t["high_at_or_above"], "high", style.FRAUD),
        ):
            fig.add_vline(x=value, line_dash="dash", line_color=color, annotation_text=label)
        fig.update_layout(
            barmode="stack", height=180, xaxis={"range": [0, 1]}, margin={"t": 30, "b": 10}
        )
        st.plotly_chart(fig, width="stretch", key="fraud_bar")
    else:
        st.caption("No fraud-eligible contradiction contributed to the index.")
    st.dataframe(
        [
            {
                "rule": c["rule_id"],
                "category": c["category"],
                "contribution": c["weight"],
                "configured weight": f["weights"].get(c["category"]),
                "evidence": ", ".join(c["evidence_ids"]),
            }
            for c in f["contributions"]
        ],
        hide_index=True,
        width="stretch",
    )
    if f["signals"]:
        st.markdown("#### Signals (indicators to verify, not proof)")
        for s in f["signals"]:
            st.markdown(
                f"- **{style.md(s['rule_id'])}** ({s['category']}, {s['severity']}): "
                + style.md(s["explanation"])
            )
            st.caption("Evidence: " + style.md(", ".join(s["evidence_ids"])))
    left, right = st.columns(2)
    with left:
        st.markdown("#### Suppressed (anti-double-counting)")
        if f["suppressed"]:
            st.dataframe(f["suppressed"], hide_index=True, width="stretch")
        else:
            st.caption("None.")
    with right:
        st.markdown("#### Not scored, with reason")
        if f["ineligible"]:
            st.dataframe(f["ineligible"], hide_index=True, width="stretch")
        else:
            st.caption("None.")
    st.markdown("#### CrossCheck findings")
    st.dataframe(
        [
            {
                "rule": r["rule_id"],
                "family": r["family"],
                "outcome": r["outcome"],
                "materiality": r["materiality"],
                "blocking": r["blocking"],
                "fraud eligible": r["fraud_eligible"],
                "explanation": r["explanation"],
                "evidence": ", ".join(r["evidence_ids"]),
            }
            for r in views.finding_rows(run)
        ],
        hide_index=True,
        width="stretch",
    )


def render_contract(run: AnalysisRun) -> None:
    rows = views.clause_rows(run, state.coordinator().contract)
    if not rows:
        st.info("No clause assessment: reasoning did not run for this analysis.")
        return
    st.caption(
        "Retrieval relevance (BM25 rank and score) says how textually related a clause is to "
        "the claim. Applicability is decided separately by deterministic rules. A retrieved "
        "clause is not necessarily applied; only clauses cited by the decision support it."
    )
    st.dataframe(
        [
            {
                "clause": r["clause_id"],
                "title": style.text(r["title"]),
                "rank": r["retrieval_rank"],
                "BM25 score": round(r["retrieval_score"], 3),
                "applicability": r["applicability"],
                "effect": r["effect"],
                "cited by decision": r["cited_by_decision"],
            }
            for r in rows
        ],
        hide_index=True,
        width="stretch",
    )
    for r in rows:
        title = f"{r['clause_id']} - {r['title'] or ''} ({r['applicability']}, {r['effect']})"
        with st.expander(style.md(title)):
            st.markdown("**Clause text** (" + style.md(r["evidence_id"]) + ")")
            st.text(r["text"] or "")
            st.markdown("**Assessment**: " + style.md(r["explanation"]))
            if r["case_evidence_ids"]:
                st.markdown(
                    "**Conditions grounded in**: "
                    + ", ".join(f"`{i}`" for i in r["case_evidence_ids"])
                )
            if r["rule_ids"]:
                st.markdown("**Related rules**: " + ", ".join(r["rule_ids"]))
            if r["missing"]:
                st.markdown(
                    "**Unresolved / missing**: " + ", ".join(map(style.markdown_text, r["missing"]))
                )
    deductible = [e for e in views.evidence_rows(run) if e["field"] == "policy_deductible"]
    for e in deductible:
        st.caption(f"Policy deductible: {style.fmt_amount(e['value'])} (`{e['evidence_id']}`)")


def render_advisor_whatif(run: AnalysisRun) -> None:
    r = run.reasoning
    st.markdown("#### Resolution Advisor")
    if r is None or not r.recommended_actions:
        st.caption("No action recommended: nothing blocks this decision.")
    else:
        st.dataframe(
            [
                {
                    "priority": a.priority,
                    "requested information": a.requested_information,
                    "reason": a.reason,
                    "blocker (rule)": a.related_rule,
                    "could resolve": a.resolves,
                    "evidence": ", ".join(a.related_evidence_ids),
                }
                for a in r.recommended_actions
            ],
            hide_index=True,
            width="stretch",
        )
    st.divider()
    st.markdown("#### What-If Lab")
    st.warning(
        "HYPOTHETICAL SCENARIO. The full M3 engine is re-run on a copy of this run's evidence "
        "plus the values you enter. No model is called, nothing is invented, and the result is "
        "never a claim decision or an official export."
    )
    if r is None or r.snapshot is None:
        st.info("What-If needs a run with a reasoning snapshot.")
        return
    kind = st.radio(
        "Scenario",
        [
            "Add a hypothetical repair estimate",
            "Replace a recorded value",
            "Add a hypothetical image observation",
        ],
        key=f"wi_kind_{run.run_id}",
    )
    change = None
    if kind.startswith("Add a hypothetical repair"):
        c = st.columns(4)
        amount = c[0].number_input("Amount (required)", min_value=0.0, value=None, key="wi_amount")
        currency = c[1].selectbox("Currency", ["(not stated)", "EUR", "USD"], key="wi_currency")
        basis = c[2].selectbox("Amount basis", ["(not stated)", "TTC", "HT"], key="wi_basis")
        when = c[3].date_input("Estimate date", value=None, key="wi_date")
        parts = st.multiselect("Repair parts", CANONICAL_PARTS, key="wi_parts")
        st.caption("Fields you leave empty stay absent: they are not filled with defaults.")
        if amount is not None:
            change = AddRepairEstimate(
                amount=amount,
                currency=None if currency.startswith("(") else currency,
                amount_basis=None if basis.startswith("(") else basis,
                estimate_date=when.isoformat() if isinstance(when, date) else None,
                parts=tuple(parts),
            )
    elif kind.startswith("Replace"):
        editable = [
            e
            for e in views.evidence_rows(run)
            if e["source_type"] != "contract"
            and isinstance(e["value"], int | float | str)
            and e["field"]
            in (
                "declared_amount",
                "repair_amount",
                "incident_date",
                "estimate_date",
                "policy_deductible",
            )
        ]
        if not editable:
            st.caption("No replaceable amount or date in this run.")
        else:
            labels = {e["evidence_id"]: f"{e['evidence_id']} = {e['value']}" for e in editable}
            eid = st.selectbox(
                "Evidence to replace", list(labels), format_func=labels.get, key="wi_eid"
            )
            current = next(e for e in editable if e["evidence_id"] == eid)
            if isinstance(current["value"], int | float):
                value = st.number_input("New value", value=None, key="wi_num")
            else:
                raw = st.date_input("New date", value=None, key="wi_newdate")
                value = raw.isoformat() if isinstance(raw, date) else None
            if value is not None:
                change = ReplaceValue(evidence_id=eid, value=value)
    else:
        c = st.columns(5)
        part = c[0].selectbox("Part", CANONICAL_PARTS, key="wi_obs_part")
        status = c[1].selectbox(
            "Status",
            ["damage_visible", "no_damage_visible", "region_not_visible", "inconclusive"],
            key="wi_obs_status",
        )
        dtype = c[2].selectbox("Damage type", DAMAGE_TYPES, key="wi_obs_type")
        severity = c[3].selectbox("Severity", SEVERITIES, key="wi_obs_sev")
        quality = c[4].selectbox("Image quality", IMAGE_QUALITIES, key="wi_obs_q")
        change = AddObservation(
            part=part, status=status, damage_type=dtype, severity=severity, image_quality=quality
        )
    if st.button("Run hypothetical scenario", key=f"wi_run_{run.run_id}", disabled=change is None):
        try:
            comparison = run_what_if(run, (change,), state.coordinator().contract)
        except (ActionError, ValueError) as exc:
            st.error("Scenario refused: " + style.md(exc))
        else:
            state.per_run("whatif")[run.run_id] = comparison
    comparison = state.per_run("whatif").get(run.run_id)
    if comparison is None:
        return
    st.markdown("##### HYPOTHETICAL SCENARIO - comparison")
    keys = (
        "coverage_decision",
        "route",
        "fraud_risk",
        "fraud_score",
        "eligible_amount_eur",
        "status",
    )
    st.dataframe(
        [
            {
                "field": k,
                "original (validated run)": style.text(comparison.original.get(k)),
                "HYPOTHETICAL": style.text(comparison.hypothetical.get(k)),
                "changed": k in comparison.changed_fields,
            }
            for k in keys
        ],
        hide_index=True,
        width="stretch",
    )
    res = comparison.result
    cols = st.columns(3)
    cols[0].metric("Hypothetical concern", res.fraud_concern or "-")
    cols[1].metric(
        "Original snapshot unchanged",
        str(comparison.original_snapshot_digest == r.snapshot.content_digest),
    )
    cols[2].metric("Configuration changed", str(comparison.config_changed))
    if comparison.removed_material_findings:
        st.info(
            "Material findings no longer reported: "
            + style.md(", ".join(comparison.removed_material_findings))
        )
    blockers = [
        f for f in views.finding_rows_from(res) if f["blocking"] and f["outcome"] != "consistent"
    ]
    if blockers:
        st.markdown("**Remaining blockers in the scenario**")
        for b in blockers:
            st.markdown(
                f"- {style.md(b['rule_id'])} ({b['outcome']}): " + style.md(b["explanation"])
            )
    st.download_button(
        "Download hypothetical scenario (JSON)",
        data=json.dumps(exports.whatif_output(run, comparison), indent=2),
        file_name=exports.whatif_filename(run),
        mime="application/json",
        key=f"wi_dl_{run.run_id}",
    )
