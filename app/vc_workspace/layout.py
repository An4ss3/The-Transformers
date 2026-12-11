"""Navigation, claim selection and analysis controls."""

from __future__ import annotations

import time

import streamlit as st

from vc_workspace import audit, evaluation, evidence, intelligence, overview, state, style
from vericlaim.pipeline.models import AnalysisRequest, AnalysisRun, RunMode, RunStatus
from vericlaim.pipeline.uploads import (
    ATTACHMENT_EXTENSIONS,
    MAX_ATTACHMENTS,
    UploadError,
    analyze_upload,
)

MODE_LABELS = {
    RunMode.DETERMINISTIC: "Deterministic (offline, no AI)",
    RunMode.SIMULATION: "Simulation (scripted mock vision)",
    RunMode.LIVE: "Live Gemini (opt-in)",
}
MODE_HELP = {
    RunMode.DETERMINISTIC: "Form and document evidence are extracted deterministically. Images "
    "are not analysed and are reported as not observed. No network access.",
    RunMode.SIMULATION: "Runs the real M2 agents with a scripted MockProvider for images. All "
    "image evidence is marked SIMULATED: it is not model inference and says nothing about "
    "computer-vision accuracy. No network access.",
    RunMode.LIVE: "Sends the claim's synthetic images (and documents when needed) to Gemini "
    "through a hard attempt budget. Requires GEMINI_API_KEY and GEMINI_MODEL in .env and an "
    "explicit confirmation. Never falls back to simulated evidence.",
}


def main() -> None:
    style.inject_css()
    with st.sidebar:
        st.markdown("## VeriClaim")
        st.caption("Insurance Intelligence Workspace")
        st.caption("The Transformers - AXA HackShield 2026")
        page = st.radio(
            "Navigation",
            ["Claims Workspace", "Evaluation Center", "About and limits"],
            key="nav",
        )
        _history()
    if page == "Claims Workspace":
        workspace()
    elif page == "Evaluation Center":
        evaluation.render()
    else:
        about()


def _history() -> None:
    runs = state.runs().list()
    if not runs:
        return
    st.divider()
    st.markdown("**Recent analyses (this session)**")
    labels = {r.run_id: f"{r.claim_id} - {r.marker} - {r.run_id[-6:]}" for r in runs}
    current = st.session_state.get("active_run_id")
    ids = list(labels)
    choice = st.selectbox(
        "Open analysis",
        ids,
        index=ids.index(current) if current in ids else 0,
        format_func=labels.get,
        key="history_select",
    )
    if choice != current:
        st.session_state["active_run_id"] = choice


def header() -> None:
    st.title("VeriClaim")
    st.markdown(
        "**Evidence-First Insurance Intelligence** - "
        "*Every decision has a proof. Every doubt has a reason.*"
    )


def workspace() -> None:
    header()
    official, upload = st.tabs(["Official claims", "Import a synthetic claim"])
    with official:
        _official_controls()
    with upload:
        _upload_controls()
    run = state.active_run()
    st.divider()
    if run is None:
        st.info("Select a claim and press **Analyze claim**. Nothing runs until you do.")
        return
    render_run(run)


def _mode_controls(prefix: str, claim_id: str | None) -> tuple[RunMode, bool, int | None]:
    mode = st.radio(
        "Execution mode",
        list(RunMode),
        format_func=MODE_LABELS.get,
        horizontal=True,
        key=f"{prefix}_mode",
    )
    st.caption(MODE_HELP[mode])
    confirm, max_attempts = False, None
    if mode is RunMode.LIVE:
        coord = state.coordinator()
        plan = coord.live_plan(claim_id) if claim_id else None
        if plan is not None:
            if not plan.gemini_configured:
                st.warning(
                    "Gemini is not configured (GEMINI_API_KEY and GEMINI_MODEL in .env). A live "
                    "run will extract form and document evidence only and report vision as "
                    "unavailable; no simulated evidence is used."
                )
            st.markdown(
                f"**Planned budget:** {plan.image_requests} image request(s), up to "
                f"{plan.document_requests_max} document request(s), "
                f"{plan.attempts_per_request} attempt(s) per request worst case, "
                f"hard cap **{plan.max_attempts}** outbound attempt(s); model "
                f"{style.markdown_text(plan.model or 'not set')}; "
                f"timeout {plan.timeout_seconds:.0f} s."
            )
            max_attempts = int(
                st.number_input(
                    "Attempt cap",
                    min_value=0,
                    max_value=50,
                    value=plan.max_attempts,
                    key=f"{prefix}_max_attempts",
                )
            )
        confirm = st.checkbox(
            "I confirm this is a free-tier Gemini project and only synthetic data is sent.",
            key=f"{prefix}_confirm_live",
        )
    return mode, confirm, max_attempts


def _official_controls() -> None:
    coord = state.coordinator()
    entries = {e.claim_id: e for e in coord.catalog()}

    def label(claim_id: str) -> str:
        e = entries[claim_id]
        kind = e.incident_type or "type not stated"
        return (
            f"{claim_id} - {kind} - {e.incident_date or 'no date'} - "
            f"{e.image_count} image(s), {e.document_count} document(s)"
        )

    claim_id = st.selectbox("Claim", list(entries), format_func=label, key="claim_select")
    mode, confirm, max_attempts = _mode_controls("official", claim_id)
    blocked = mode is RunMode.LIVE and not confirm
    if st.button(
        "Analyze claim",
        type="primary",
        key="analyze_official",
        disabled=blocked or st.session_state.get("busy", False),
    ):
        _run(
            lambda: coord.analyze(
                AnalysisRequest(
                    claim_id=claim_id,
                    mode=mode,
                    confirm_live_synthetic=confirm,
                    max_attempts=max_attempts,
                )
            ),
            f"Analyzing {claim_id} ({MODE_LABELS[mode]})",
        )


def _upload_controls() -> None:
    st.caption(
        "Import a claim JSON (same shape as data/synthetic-dataset/claims.json or "
        "data/sample-claim/claim.json) and the files it references by plain file name. Files "
        f"are staged in an isolated temporary folder, at most {MAX_ATTACHMENTS} attachments "
        f"({', '.join(sorted(ATTACHMENT_EXTENSIONS))}). Policies come from the official "
        "synthetic register. Use synthetic data only."
    )
    claim_file = st.file_uploader("Claim JSON", type=["json"], key="upload_claim")
    files = st.file_uploader(
        "Attachments",
        type=[e.lstrip(".") for e in sorted(ATTACHMENT_EXTENSIONS)],
        accept_multiple_files=True,
        key="upload_files",
    )
    claim_id = st.text_input(
        "Claim ID (optional, first claim in the file by default)", key="upload_id"
    )
    mode, confirm, max_attempts = _mode_controls("upload", None)
    blocked = claim_file is None or (mode is RunMode.LIVE and not confirm)
    if st.button("Analyze imported claim", key="analyze_upload", disabled=blocked):
        attachments = [(f.name, f.getvalue()) for f in files or []]

        def go() -> AnalysisRun:
            return analyze_upload(
                state.coordinator(),
                claim_file.name,
                claim_file.getvalue(),
                attachments,
                mode=mode,
                claim_id=claim_id.strip() or None,
                confirm_live_synthetic=confirm,
                max_attempts=max_attempts,
            )

        _run(go, f"Analyzing imported claim ({MODE_LABELS[mode]})")


def _run(job, message: str) -> None:  # type: ignore[no-untyped-def]
    st.session_state["busy"] = True
    t0 = time.perf_counter()
    try:
        with st.status(message, expanded=False) as status:
            st.write("Normalizing claim, extracting evidence, reasoning, validating (L1/L2/L3)...")
            try:
                run = job()
            except UploadError as exc:
                status.update(label="Import rejected: " + style.md(exc), state="error")
                return
            elapsed = (time.perf_counter() - t0) * 1000
            ok = run.status is RunStatus.DECIDED
            status.update(
                label=f"{run.claim_id}: {run.status.value} in {elapsed:.0f} ms",
                state="complete" if ok else "error",
            )
        state.set_active(run)
    finally:
        st.session_state["busy"] = False


def render_run(run: AnalysisRun) -> None:
    tabs = st.tabs(
        [
            "Decision Overview",
            "Evidence Explorer",
            "EvidenceGraph",
            "FraudDNA",
            "Contract Intelligence",
            "Advisor and What-If Lab",
            "Audit and Replay",
            "Exports",
        ]
    )
    with tabs[0]:
        overview.render(run)
    with tabs[1]:
        evidence.render_explorer(run)
    with tabs[2]:
        evidence.render_graph(run)
    with tabs[3]:
        intelligence.render_fraud(run)
    with tabs[4]:
        intelligence.render_contract(run)
    with tabs[5]:
        intelligence.render_advisor_whatif(run)
    with tabs[6]:
        audit.render_audit(run)
    with tabs[7]:
        audit.render_exports(run)


def about() -> None:
    header()
    st.subheader("What this prototype does")
    st.markdown(
        "- **M2 extraction**: form, repair document and image agents write structured, "
        "cited evidence into an EvidenceStore.\n"
        "- **M3 reasoning**: contract retrieval and applicability, CrossCheck rules with "
        "hierarchical visual matching, FraudDNA risk index, BlindJudge (reads only the frozen "
        "snapshot) and TrustGate L1/L2/L3 validation.\n"
        "- **M4 workspace**: this application, the REST API and the end-to-end CLI, all on the "
        "same coordinator."
    )
    st.subheader("Limits")
    st.markdown(
        "- Results on the four official cases and the robustness scenarios are development "
        "benchmarks with known labels, not real-world accuracy.\n"
        "- The FraudDNA index is a heuristic, not a calibrated probability. A fraud review is "
        "a request for investigation, never proof of fraud.\n"
        "- Simulation mode uses hand-authored scripted image responses; it demonstrates the "
        "pipeline, not computer-vision accuracy.\n"
        "- Deterministic mode does not analyse images.\n"
        "- Local, single-user prototype without authentication; runs are kept in memory."
    )
