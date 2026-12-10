"""Decision Overview: the validated outcome, or an explicit explanation of why there is none."""

from __future__ import annotations

import streamlit as st

from vc_workspace import style
from vericlaim.pipeline import views
from vericlaim.pipeline.models import AnalysisRun, RunStatus

STATUS_TEXT = {
    RunStatus.DECIDED: "Decision validated by TrustGate L1, L2 and L3.",
    RunStatus.DECISION_REJECTED: "A candidate decision was REJECTED by TrustGate. It is not "
    "published and must not be used.",
    RunStatus.REASONING_ERROR: "No decision could be built from the evidence.",
    RunStatus.EXTRACTION_INVALID: "The extraction handoff failed validation; "
    "reasoning did not run.",
    RunStatus.INVALID_INPUT: "The claim could not be normalized.",
    RunStatus.LIVE_NOT_AUTHORIZED: "Live mode was not confirmed; nothing was sent.",
}


def render(run: AnalysisRun) -> None:
    s = views.summary(run)
    facts = s["facts"]
    top = st.columns([3, 2])
    with top[0]:
        st.subheader(f"Claim {run.claim_id}")
        st.caption(f"Run {run.run_id} - source {style.markdown_text(run.claim_source)}")
    with top[1]:
        style.badge(style.MARKER, run.marker)
        if run.simulated:
            st.warning(
                "SIMULATED: image evidence in this run comes from scripted mock responses, not "
                "model inference. The decision is reproducible but must not be read as a "
                "computer-vision result."
            )

    if run.status is RunStatus.DECIDED and run.published:
        st.success(STATUS_TEXT[run.status])
    else:
        st.error(STATUS_TEXT.get(run.status, run.status.value))

    facts_cols = st.columns(4)
    facts_cols[0].metric("Incident type", facts.get("incident_type") or "Not stated")
    facts_cols[1].metric("Incident date", facts.get("incident_date") or "Not stated")
    facts_cols[2].metric(
        "Declared amount",
        style.fmt_amount(facts.get("declared_amount"), facts.get("declared_currency")),
    )
    repairs = facts.get("documented_repair_amounts") or []
    facts_cols[3].metric(
        "Documented repair amount",
        ", ".join(style.fmt_amount(r["value"], r["currency"]) for r in repairs)
        if repairs
        else "No repair document",
    )

    if not run.published:
        _no_decision(run)
        _modalities(run)
        return

    d = run.reasoning.decision
    st.markdown("#### Outcome")
    cols = st.columns(5)
    with cols[0]:
        st.caption("Coverage decision")
        style.badge(style.COVERAGE, s["coverage_decision"])
    with cols[1]:
        st.caption("Routing")
        style.badge(style.ROUTE, s["route"])
    with cols[2]:
        st.caption("Fraud concern band")
        style.badge(style.CONCERN, s["fraud_concern"])
    cols[3].metric(
        "FraudDNA index",
        style.fmt_score(s["fraud_score"]),
        help="Heuristic risk index in [0, 1], not a probability. 'Unknown' means the "
        "assessment is incomplete; it is never shown as zero.",
    )
    cols[4].metric(
        "Eligible amount",
        style.fmt_amount(s["eligible_amount_eur"]) if s["eligible_amount_eur"] is not None else "-",
        help="Computed by M3 (min(declared, documented) - deductible) and recomputed by L3; "
        "shown only for a covered decision.",
    )
    if s["route"] == "fraud_review":
        st.info(
            "Fraud review means material contradictions need a human investigation. It is not "
            "a finding of fraud."
        )
    elif s["fraud_concern"] == "intermediate":
        st.info(
            "Intermediate concern: official risk is reported as 'low', but a human "
            "review is required."
        )
    elif s["fraud_concern"] == "unknown":
        st.info("The fraud assessment is incomplete, so the risk is unknown (not low).")

    st.markdown("#### Explanation")
    st.text(d.explanation)
    st.markdown("#### Reasoning and cited evidence")
    by_id = {e.evidence_id: e for e in views.evidences(run)}
    for item in d.reasoning:
        with st.expander(f"{item.rule_id}: {style.markdown_text(item.statement[:110])}"):
            st.text(item.statement)
            for eid in item.evidence_ids:
                e = by_id.get(eid)
                if e is None:
                    st.error(f"{eid}: not in the EvidenceStore")
                    continue
                st.markdown(
                    f"- `{eid}` ({e.source_type.value}) - "
                    f"{style.markdown_text(e.source_ref or 'no source ref')}"
                )
                st.caption(style.markdown_text(e.claim))
    _validation(run)
    _modalities(run)
    metrics = st.columns(4)
    t = run.timings_ms
    metrics[0].metric("Extraction", f"{t.get('extraction_ms', 0):.0f} ms")
    metrics[1].metric("Reasoning", f"{t.get('reasoning_ms', 0):.0f} ms")
    metrics[2].metric("Total", f"{t.get('total_ms', 0):.0f} ms")
    metrics[3].metric(
        "Decision confidence", f"{d.confidence:.2f}" if d.confidence is not None else "-"
    )
    if run.missing_evidence:
        with st.expander(f"Missing or unobserved information ({len(run.missing_evidence)})"):
            for m in run.missing_evidence:
                st.markdown(
                    f"- {style.markdown_text(m.description)}"
                    + (f" (rule {m.rule_id})" if m.rule_id else "")
                )


def _validation(run: AnalysisRun) -> None:
    r = run.reasoning
    if r is None or r.validation is None:
        return
    st.markdown("#### TrustGate validation")
    cols = st.columns(4)
    levels = {lvl.value for lvl in r.validation.levels_checked}
    for col, (key, label) in zip(
        cols[:3],
        (
            ("L1_structural", "L1 structural"),
            ("L2_referential", "L2 referential"),
            ("L3_semantic", "L3 semantic"),
        ),
        strict=True,
    ):
        failed = any(i.level.value == key for i in r.validation.issues)
        col.metric(label, "Failed" if failed else ("Passed" if key in levels else "Not run"))
    cols[3].metric("Validation status", run.validation_status)


def _no_decision(run: AnalysisRun) -> None:
    r = run.reasoning
    if r and r.rejected_decision is not None:
        st.markdown("#### Rejected candidate (diagnostic only)")
        _validation(run)
        for i in r.validation.issues if r.validation else ():
            st.markdown(
                f"- **{i.level.value}** `{i.code.value}` at {style.markdown_text(i.path)}: "
                f"{style.markdown_text(i.message)}"
            )
    if run.errors:
        st.markdown("#### Errors")
        for e in run.errors:
            st.markdown(f"- `{e.code.value}` ({e.component}): {style.markdown_text(e.message)}")


def _modalities(run: AnalysisRun) -> None:
    if not run.modalities:
        return
    st.markdown("#### Modalities")
    cols = st.columns(len(run.modalities))
    for col, m in zip(cols, run.modalities, strict=True):
        label = m.modality.capitalize()
        if m.observed:
            state = (
                "observed (SIMULATED)"
                if m.simulated
                else ("observed (live model)" if m.live else "observed")
            )
        elif m.status == "skipped":
            state = "not applicable"
        else:
            state = "not observed"
        col.metric(label, state, help=f"agent {m.agent}: {m.status}, {m.evidence_count} evidence")
        if m.skip_reason:
            col.caption(style.markdown_text(m.skip_reason))
    agent_errors = list(run.handoff.store.agent_failures) if run.handoff else []
    for e in agent_errors:
        st.caption(f"{e.code.value}: {style.markdown_text(e.message)}")
