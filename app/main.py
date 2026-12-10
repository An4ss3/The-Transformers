"""VeriClaim Insurance Intelligence Workspace (Streamlit entry point).

Run from the repository root::

    uv run streamlit run app/main.py

All results come from ``vericlaim.pipeline.coordinator.Coordinator`` (the same service as
the API and the CLI). The UI computes no decision, score or amount.
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import streamlit as st  # noqa: E402
from vc_workspace import layout  # noqa: E402

st.set_page_config(
    page_title="VeriClaim - Insurance Intelligence Workspace",
    page_icon=":material/verified_user:",
    layout="wide",
)
layout.main()
