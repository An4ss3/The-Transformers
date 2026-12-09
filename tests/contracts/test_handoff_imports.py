"""The import blocks in docs/HANDOFF.md must stay valid."""

from __future__ import annotations

import re

import pytest

from tests.builders import REPO_ROOT

HANDOFF = REPO_ROOT / "docs" / "HANDOFF.md"
_BLOCK = re.compile(r"```python\n(.*?)```", re.DOTALL)


def _blocks() -> list[str]:
    return _BLOCK.findall(HANDOFF.read_text(encoding="utf-8"))


def test_handoff_has_m2_and_m3_import_blocks() -> None:
    assert len(_blocks()) == 2


@pytest.mark.parametrize("index", [0, 1])
def test_handoff_imports_resolve(index: int) -> None:
    block = _blocks()[index]
    assert all(line.startswith(("from ", "    ", ")")) for line in block.splitlines() if line)
    exec(compile(block, f"HANDOFF.md block {index}", "exec"), {})  # noqa: S102
