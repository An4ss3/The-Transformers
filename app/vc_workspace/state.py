"""Shared resources and per-session state.

* The coordinator is cached once per process (it holds only the contract and the policy
  register); runs are stored per browser session, so sessions never see each other's runs.
* Analyses run only when a button is pressed; page reruns and tab switches never start a
  new analysis or a new provider call.
* ``VERICLAIM_IGNORE_DOTENV=1`` makes the app ignore a local ``.env`` (used by tests).
"""

from __future__ import annotations

import os
from typing import Any

import streamlit as st

from vericlaim.core.config import Settings, load_settings
from vericlaim.pipeline.coordinator import Coordinator
from vericlaim.pipeline.models import AnalysisRun
from vericlaim.pipeline.runs import RunStore

SESSION_RUN_CAPACITY = 10


def settings() -> Settings:
    if os.environ.get("VERICLAIM_IGNORE_DOTENV") == "1":
        return load_settings(env_file=None)
    return load_settings()


@st.cache_resource(show_spinner=False)
def coordinator() -> Coordinator:
    return Coordinator(settings_loader=settings)


def runs() -> RunStore:
    if "runs" not in st.session_state:
        st.session_state["runs"] = RunStore(capacity=SESSION_RUN_CAPACITY)
    return st.session_state["runs"]


def active_run() -> AnalysisRun | None:
    run_id = st.session_state.get("active_run_id")
    return runs().get(run_id) if run_id else None


def set_active(run: AnalysisRun) -> None:
    runs().add(run)
    st.session_state["active_run_id"] = run.run_id


def per_run(name: str) -> dict[str, Any]:
    """Per-run storage (What-If results, replay reports), keyed by run ID."""
    key = f"per_run_{name}"
    if key not in st.session_state:
        st.session_state[key] = {}
    return st.session_state[key]
