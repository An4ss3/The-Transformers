"""Claim-derived display strings remain literal in the Streamlit workspace."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest

from vericlaim.pipeline.coordinator import REPO_ROOT


@pytest.mark.acceptance
def test_dynamic_markdown_is_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(REPO_ROOT / "app"))
    app = AppTest.from_string(
        "import streamlit as st\n"
        "from vc_workspace.style import markdown_text\n"
        "st.caption(markdown_text('Report ![diagram](picture.png) and `field`'))\n"
    ).run()
    assert not app.exception
    assert app.caption[0].value == r"Report \!\[diagram\]\(picture.png\) and \`field\`"
