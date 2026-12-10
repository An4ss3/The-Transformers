"""End-to-end CLI, and static guarantees of the M4 production code."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

from vericlaim.pipeline.coordinator import REPO_ROOT

M4_CODE = [
    *(REPO_ROOT / "src" / "vericlaim" / "pipeline").glob("*.py"),
    *(REPO_ROOT / "src" / "vericlaim" / "api").glob("*.py"),
    *(REPO_ROOT / "app").rglob("*.py"),
]


def test_e2e_cli_deterministic(tmp_path: Path, no_network: None) -> None:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    try:
        import m4_e2e
    finally:
        sys.path.remove(str(REPO_ROOT / "scripts"))
    assert m4_e2e.main(["--mode", "deterministic", "--out", str(tmp_path)]) == 0
    report = json.loads((tmp_path / "e2e-deterministic.json").read_text(encoding="utf-8"))
    assert report["summary"]["correct"] == 4
    decisions = sorted(p.name for p in (tmp_path / "deterministic").iterdir())
    assert len(decisions) == 5
    assert all("_decision_DETERMINISTIC_" in n for n in decisions)


def _strings(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]


def test_m4_production_code_never_reads_labels_or_hardcodes_cases() -> None:
    for path in M4_CODE:
        text = " ".join(_strings(path))
        assert "expected-results" not in text, path
        assert "expected_results" not in text, path
        for case in ("CLM-SYN-001", "CLM-SYN-002", "CLM-SYN-003", "CLM-SYN-004"):
            assert case not in text, (path, case)


def test_ui_never_calls_the_judge_or_renders_untrusted_html() -> None:
    for path in (REPO_ROOT / "app").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "blind_judge" not in source, path
        assert "RuleBasedBlindJudge" not in source, path
        assert "unsafe_allow_html" not in source or path.name == "style.py", path
    style = (REPO_ROOT / "app" / "vc_workspace" / "style.py").read_text(encoding="utf-8")
    assert style.count("unsafe_allow_html=True") == 1  # static CSS only


def test_streamlit_and_api_default_to_localhost() -> None:
    config = (REPO_ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert 'address = "127.0.0.1"' in config
    main = (REPO_ROOT / "src" / "vericlaim" / "api" / "__main__.py").read_text(encoding="utf-8")
    assert 'host="127.0.0.1"' in main
