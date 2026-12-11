"""Brand colours and small presentation helpers (no user content is rendered as HTML)."""

from __future__ import annotations

import re
from typing import Any

import streamlit as st

NAVY = "#102A43"
BLUE = "#2563EB"
BACKGROUND = "#F5F7FA"
SUCCESS = "#059669"
HUMAN = "#D97706"
FRAUD = "#DC2626"
GRAY = "#64748B"

# Static CSS only (no interpolated user data).
_CSS = """
<style>
.block-container {padding-top: 1.6rem; max-width: 1400px;}
h1, h2, h3 {color: #102A43; letter-spacing: -0.01em;}
[data-testid="stSidebar"] {background-color: #102A43;}
[data-testid="stSidebar"] * {color: #F5F7FA;}
[data-testid="stMetric"] {background: #FFFFFF; border: 1px solid #E2E8F0;
  border-radius: 8px; padding: 0.6rem 0.8rem;}
</style>
"""

COVERAGE = {
    "covered": ("Covered", "green"),
    "not_covered": ("Not covered", "red"),
    "undetermined": ("Undetermined", "orange"),
}
ROUTE = {
    "automatic": ("Automatic", "green"),
    "human_review": ("Human review", "orange"),
    "fraud_review": ("Fraud review", "red"),
}
CONCERN = {
    "low": ("Low concern", "green"),
    "intermediate": ("Intermediate concern", "orange"),
    "high": ("High concern", "red"),
    "unknown": ("Unknown (assessment incomplete)", "gray"),
}
MARKER = {
    "DETERMINISTIC": ("Deterministic run", "blue"),
    "SIMULATED": ("SIMULATED evidence", "violet"),
    "LIVE": ("Live Gemini inference (all calls succeeded)", "green"),
    "LIVE-PARTIAL": ("Live Gemini: some calls failed or images not analysed", "orange"),
    "LIVE-DEGRADED": ("Live requested: required model inference failed", "orange"),
    "LIVE-NO-CALL": ("Live requested: no model inference needed", "blue"),
    # Historical name used by artifacts written before the unified status model.
    "LIVE-NOT-REQUIRED": ("Live requested: no model inference needed", "blue"),
}
RELATION_STYLE = {
    "SUPPORTS": (SUCCESS, "solid"),
    "CONTRADICTS": (FRAUD, "solid"),
    "DERIVED_FROM": (GRAY, "dot"),
    "GOVERNED_BY": (BLUE, "dash"),
}


def inject_css() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)


def badge(mapping: dict[str, tuple[str, str]], value: str | None, default: str = "n/a") -> None:
    label, color = mapping.get(value or "", (value or default, "gray"))
    st.badge(label, color=color)  # type: ignore[arg-type]


def markdown_text(value: object) -> str:
    """Render a dynamic value literally inside a Markdown component (alias of ``md``)."""
    return md(value)


def fmt_amount(value: Any, currency: str | None = "EUR") -> str:
    if value is None:
        return "Not available"
    try:
        return f"{float(value):,.2f} {currency or ''}".strip()
    except (TypeError, ValueError):
        return str(value)


def fmt_score(score: float | None) -> str:
    return "Unknown" if score is None else f"{score:.2f}"


def text(value: Any) -> str:
    """Stringify a value for a table cell (mixed types break Arrow columns)."""
    if value is None:
        return ""
    if isinstance(value, list | tuple):
        return ", ".join(str(v) for v in value)
    return str(value)


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~$:])")


def md(value: Any) -> str:
    """Escape untrusted or data-derived text before it reaches a Markdown element.

    Claim descriptions, document text, evidence statements and messages may contain
    Markdown (images that a browser would fetch, links), Streamlit directives (``:red[]``),
    LaTeX (``$``) or HTML. Every special character is backslash-escaped so it is displayed
    literally.
    """
    return _MD_SPECIAL.sub(r"\\\1", text(value))
