"""The M4 handoff example in docs/M3_HANDOFF.md must run as written."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_handoff_example_runs(monkeypatch: pytest.MonkeyPatch, no_network: None) -> None:
    text = (REPO / "docs" / "M3_HANDOFF.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", text, flags=re.DOTALL)
    example = next(b for b in blocks if "reason_claim(handoffs" in b)
    monkeypatch.chdir(REPO)
    code = compile(example, "M3_HANDOFF.md", "exec")
    exec(code, {"__name__": "m3_handoff_example"})  # noqa: S102 - repository-owned doc
