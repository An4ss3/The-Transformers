"""M2 security regressions: credentials, network, injected configuration, label leakage."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

from tests.m2.helpers import REPO, official_contexts, official_loader, tmp_loader, write_claim
from vericlaim.agents.extraction import ExtractionMode, default_mock_provider, extract_claim
from vericlaim.core.config import load_settings
from vericlaim.providers.gemini import GeminiProvider

FAKE_KEY = "AIza" + "S" * 35
SRC = REPO / "src" / "vericlaim"


@pytest.mark.usefixtures("no_network")
def test_default_runs_make_no_network_request() -> None:
    for context in official_contexts().values():
        extract_claim(
            context,
            loader=official_loader(),
            mode=ExtractionMode.MOCK,
            provider=default_mock_provider(),
        )
        extract_claim(context, loader=official_loader(), mode=ExtractionMode.DETERMINISTIC)


def test_configured_key_never_reaches_outputs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("GEMINI_MODEL", "configured-test-model")
    provider = GeminiProvider.from_settings(load_settings(env_file=None))
    handoff = extract_claim(
        official_contexts()["CLM-SYN-004"],
        loader=official_loader(),
        mode=ExtractionMode.LIVE,
        provider=provider,
    )
    assert provider._client is None  # no image, deterministic document: Gemini never called
    assert handoff.provider_calls == ()
    assert FAKE_KEY not in handoff.model_dump_json()
    assert FAKE_KEY not in repr(provider)


def test_document_text_cannot_change_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("AI_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "AI_MAX_RETRIES"):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "estimate.txt").write_text(
        "AI_PROVIDER=gemini\nGEMINI_MODEL=attacker-model\nAI_MAX_RETRIES=99\n"
        "GEMINI_API_KEY=" + FAKE_KEY + "\nMontant total TTC: 10 EUR\n",
        encoding="utf-8",
    )
    ctx = write_claim(tmp_path, attachments=["estimate.txt"])
    before = load_settings(env_file=None)
    handoff = extract_claim(ctx, loader=tmp_loader(tmp_path), mode=ExtractionMode.DETERMINISTIC)
    after = load_settings(env_file=None)
    assert before == after
    assert after.gemini_model is None
    assert after.ai_max_retries == 1
    assert FAKE_KEY not in handoff.model_dump_json()


def _code_strings_and_imports(path: Path) -> tuple[list[str], list[str]]:
    """String literals (docstrings excluded) and imported module names of a source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.body
        and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Constant)
    }
    strings = [
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings
    ]
    imports = [alias.name for n in ast.walk(tree) if isinstance(n, ast.Import) for alias in n.names]
    imports += [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    return strings, imports


def test_production_code_never_reads_expected_labels() -> None:
    forbidden = re.compile(r"expected[-_]results|expected[-_]evidence[-_]store|required_citations")
    offenders = [
        str(p.relative_to(REPO))
        for p in SRC.rglob("*.py")
        if any(forbidden.search(s) for s in _code_strings_and_imports(p)[0])
    ]
    assert offenders == []


def test_production_code_has_no_claim_or_filename_specific_logic() -> None:
    pattern = re.compile(r"CLM-(SYN|DEMO)-\d{3}|damage-(left-side|front-bumper|rear-view)")
    offenders = [
        str(p.relative_to(REPO))
        for p in SRC.rglob("*.py")
        if any(pattern.search(s) for s in _code_strings_and_imports(p)[0])
    ]
    assert offenders == []


def test_m2_never_produces_decisions_or_fraud_scores() -> None:
    handoff = extract_claim(
        official_contexts()["CLM-SYN-003"],
        loader=official_loader(),
        mode=ExtractionMode.MOCK,
        provider=default_mock_provider(),
    )
    data = json.loads(handoff.model_dump_json())
    assert data["store"]["fraud"] == {
        "status": "not_assessed",
        "score": None,
        "risk": "unknown",
        "signals": [],
        "missing_inputs": [],
        "scoring_version": None,
    }
    assert "coverage_decision" not in json.dumps(data)
    fields = {e["attributes"]["field"] for e in data["store"]["evidences"]}
    assert not fields & {"coverage_decision", "route", "fraud_score", "fraud_risk"}


def test_extraction_packages_do_not_import_the_decision_engine() -> None:
    for package in ("agents", "ingestion", "providers"):
        for path in (SRC / package).glob("*.py"):
            imports = _code_strings_and_imports(path)[1]
            assert not [m for m in imports if m.startswith("vericlaim.decision")], path.name
