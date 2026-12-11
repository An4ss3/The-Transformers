"""Audit trail, Decision Replay and exports."""

from __future__ import annotations

import json

import streamlit as st

from vc_workspace import state, style
from vericlaim.pipeline import exports
from vericlaim.pipeline.actions import ActionError, run_replay
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.reasoning.config import Thresholds


def render_audit(run: AnalysisRun) -> None:
    audit = exports.audit_output(run)
    cols = st.columns(4)
    cols[0].metric("Run", run.run_id)
    cols[1].metric("Status", run.status.value)
    cols[2].metric("Requested mode", run.execution.requested_mode.value)
    cols[3].metric("External requests", run.execution.external_requests)
    e = run.execution
    if e.live_unavailable_reason:
        st.warning(style.md(e.live_unavailable_reason))
    if e.attempt_budget is not None:
        st.caption(
            f"Attempt budget {e.attempt_budget}; used {e.attempts_used}; "
            f"refused calls {e.refused_calls}."
        )
    st.markdown("#### Execution stages (recorded)")
    st.dataframe(
        [
            {
                "stage": s["stage"],
                "status": s["status"],
                "duration ms": style.text(s["duration_ms"]),
                "detail": style.text(s["detail"]),
            }
            for s in audit["stages"]
        ],
        hide_index=True,
        width="stretch",
    )
    st.markdown("#### Agents")
    st.dataframe(
        [
            {
                "agent": a["agent"],
                "status": a["status"],
                "evidence": a["evidence"],
                "provider": style.text(a["provider"]),
                "model": style.text(a["model"]),
                "simulated": a["simulated"],
                "errors": style.text(a["errors"]),
            }
            for a in audit["agents"]
        ],
        hide_index=True,
        width="stretch",
    )
    if audit["provider_calls"]:
        st.markdown("#### Provider calls")
        st.dataframe(audit["provider_calls"], hide_index=True, width="stretch")
    st.markdown("#### Integrity")
    cfg = audit["reasoning_config"] or {}
    manifest = audit["replay_manifest"] or {}
    st.markdown(
        f"- Snapshot digest: `{audit['snapshot_digest']}`\n"
        f"- Contract file SHA-256: `{manifest.get('contract_file_sha256')}`\n"
        f"- Rules `{cfg.get('rules_version')}`, scoring `{cfg.get('scoring_version')}`, "
        f"configuration hash `{cfg.get('config_hash')}`\n"
        f"- Judge `{manifest.get('judge_version')}`; "
        f"decision digest `{manifest.get('decision_digest')}`\n"
        f"- Schema versions: "
        f"{', '.join(audit['schema_versions']) or 'none recorded (no AI extraction)'}"
    )
    st.markdown("#### Decision Replay")
    st.caption(audit["limits"])
    if run.reasoning is None or run.reasoning.replay is None:
        st.info("Replay needs a run with a reasoning snapshot.")
        return
    alt = st.toggle("Replay under alternative thresholds", key=f"replay_alt_{run.run_id}")
    config = None
    if alt:
        base = run.reasoning.config
        c = st.columns(2)
        low = c[0].number_input(
            "Low below", 0.0, 1.0, base.thresholds.low_below, 0.05, key="rp_low"
        )
        high = c[1].number_input(
            "High at or above", 0.0, 1.0, base.thresholds.high_at_or_above, 0.05, key="rp_high"
        )
        config = base.model_copy(
            update={"thresholds": Thresholds(low_below=low, high_at_or_above=high)}
        )
    if st.button("Replay decision from snapshot", key=f"replay_{run.run_id}"):
        try:
            state.per_run("replay")[run.run_id] = run_replay(
                run, state.coordinator().contract, config
            )
        except ActionError as exc:
            st.error(style.md(exc))
    report = state.per_run("replay").get(run.run_id)
    if report is not None:
        if report.kind == "identical_replay" and report.identical:
            st.success(
                "Identical replay: same snapshot, contract, configuration and decision digest."
            )
        else:
            st.warning(
                "New scenario: " + style.md(", ".join(report.differences) or "decision differs")
            )
        st.json(report.model_dump(mode="json"))


def render_exports(run: AnalysisRun) -> None:
    st.caption(
        "File names carry the provenance marker (DETERMINISTIC, SIMULATED, LIVE, LIVE-PARTIAL, "
        "LIVE-DEGRADED, LIVE-NOT-REQUIRED). "
        "The official decision file is produced only for an L3-validated run; otherwise a "
        "diagnostic file explains why there is no decision."
    )
    decision = exports.decision_output(run)
    if decision is not None:
        st.download_button(
            "Official decision (RESULTS_EXPECTATIONS format)",
            data=json.dumps(decision, indent=2),
            file_name=exports.filename(run, "decision"),
            mime="application/json",
            key="dl_decision",
            type="primary",
        )
        st.json(decision)
    else:
        st.error("No validated decision: only diagnostic information can be exported.")
        st.download_button(
            "Diagnostic (no decision)",
            data=json.dumps(exports.diagnostic_output(run), indent=2),
            file_name=exports.filename(run, "diagnostic"),
            mime="application/json",
            key="dl_diagnostic",
        )
    try:
        store = exports.evidence_store_output(run)
    except exports.ExportError as exc:
        st.error("EvidenceStore export unavailable: " + style.md(exc))
    else:
        st.download_button(
            "Official EvidenceStore (validated against contracts/evidence-store.schema.json)",
            data=json.dumps(store, indent=2),
            file_name=exports.filename(run, "evidence-store"),
            mime="application/json",
            key="dl_store",
        )
    st.download_button(
        "Application analysis (envelope and markers)",
        data=json.dumps(exports.analysis_output(run), indent=2),
        file_name=exports.filename(run, "analysis"),
        mime="application/json",
        key="dl_analysis",
    )
    st.download_button(
        "Audit trail and replay manifest",
        data=json.dumps(exports.audit_output(run), indent=2),
        file_name=exports.filename(run, "audit"),
        mime="application/json",
        key="dl_audit",
    )
    graph = exports.graph_output(run)
    if graph is not None:
        st.download_button(
            "EvidenceGraph",
            data=json.dumps(graph, indent=2),
            file_name=exports.filename(run, "graph"),
            mime="application/json",
            key="dl_graph",
        )
