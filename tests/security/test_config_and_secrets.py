from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.builders import REPO_ROOT
from vericlaim.core.config import Settings, load_settings
from vericlaim.core.enums import ErrorCode
from vericlaim.core.errors import REDACTED, StructuredError, redact_secrets

FAKE_KEY = "AIza" + "X" * 35  # shape of a Google API key; not a real credential
AI_VARS = ("AI_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "AI_TIMEOUT_SECONDS", "AI_MAX_RETRIES")


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in AI_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.usefixtures("clean_env")
def test_settings_load_without_api_key() -> None:
    settings = load_settings(env_file=None)
    assert settings.ai_provider == "gemini"
    assert settings.gemini_api_key is None
    assert settings.gemini_model is None  # no model name is invented
    assert settings.ai_timeout_seconds == 30
    assert settings.ai_max_retries == 1
    assert not settings.gemini_configured


@pytest.mark.usefixtures("clean_env")
def test_env_example_loads_offline() -> None:
    settings = Settings(_env_file=str(REPO_ROOT / ".env.example"))  # type: ignore[call-arg]
    assert settings.gemini_api_key is None
    assert not settings.gemini_configured


@pytest.mark.usefixtures("clean_env")
def test_api_key_is_never_printed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    monkeypatch.setenv("GEMINI_MODEL", "team-chosen-model")
    settings = load_settings(env_file=None)
    assert settings.gemini_configured
    assert settings.gemini_api_key is not None
    for rendering in (
        repr(settings),
        str(settings),
        settings.model_dump_json(),
        str(settings.model_dump()),
    ):
        assert FAKE_KEY not in rendering


@pytest.mark.usefixtures("clean_env")
@pytest.mark.parametrize(
    ("name", "value"),
    [("AI_TIMEOUT_SECONDS", "0"), ("AI_MAX_RETRIES", "-1"), ("AI_PROVIDER", "openai")],
)
def test_invalid_settings_rejected(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    monkeypatch.setenv(name, value)
    with pytest.raises(ValidationError):
        load_settings(env_file=None)


def test_error_messages_redact_secrets() -> None:
    error = StructuredError(
        code=ErrorCode.PROVIDER_UNAVAILABLE,
        message=f"request failed with key {FAKE_KEY}; api_key=abc123; Bearer tok.en-1",
        component="provider-gemini",
        recoverable=True,
    )
    assert FAKE_KEY not in error.message
    assert "abc123" not in error.message
    assert "tok.en-1" not in error.message
    assert error.message.count(REDACTED) == 3
    assert redact_secrets("nothing secret here") == "nothing secret here"


def test_long_messages_are_truncated() -> None:
    error = StructuredError(
        code=ErrorCode.EXTRACTION_FAILED,
        message="x" * 5000,
        component="document-agent",
        recoverable=True,
    )
    assert len(error.message) == 500


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout


def test_no_env_file_is_tracked_or_staged() -> None:
    tracked = _git("ls-files", "--cached").splitlines()
    env_files = [p for p in tracked if Path(p).name.startswith(".env") and p != ".env.example"]
    assert env_files == []


def test_env_and_vehide_data_are_ignored() -> None:
    ignored = _git(
        "check-ignore", ".env", ".env.local", "data/vehide/image/x.jpg", "models/w.safetensors"
    ).splitlines()
    assert len(ignored) == 4
    result = subprocess.run(
        ["git", "check-ignore", "data/vehide/README.md", ".env.example"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout == ""  # official README and the example file stay tracked


RUNTIME_ARTIFACTS = (
    "runs/2026-12-10/trace.jsonl",
    "traces/CLM-SYN-001.jsonl",
    "logs/pipeline.jsonl",
    "tmp/scratch.jsonl",
    "results/runs/run-01.jsonl",
    "results/tmp/partial.json",
    "evaluation/audit.runtime.jsonl",
    "evaluation/cache.tmp.jsonl",
    "pipeline.log",
    ".venv/pyvenv.cfg",
    "src/vericlaim/__pycache__/x.pyc",
    "kaggle.json",
    "models/gemma.gguf",
)
VERSIONED_ARTIFACTS = (
    "evaluation/fixtures/perturbations.jsonl",
    "tests/fixtures/cases.jsonl",
    "results/example-decision.json",
    "results/evaluation-summary.json",
    "results/decisions.jsonl",
    "data/vehide/README.md",
)


@pytest.mark.parametrize("path", RUNTIME_ARTIFACTS)
def test_runtime_artifacts_are_ignored(path: str) -> None:
    assert _git("check-ignore", path).strip() == path


@pytest.mark.parametrize("path", VERSIONED_ARTIFACTS)
def test_fixtures_and_results_can_be_versioned(path: str) -> None:
    result = subprocess.run(
        ["git", "check-ignore", path], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    assert result.returncode == 1, f"{path} should not be ignored"


def test_repository_sources_contain_no_api_keys() -> None:
    """Scan tracked and untracked (non-ignored) text files for Google-API-key-shaped strings."""
    key_shape = re.compile("AI" + r"za[0-9A-Za-z_\-]{35}")  # split so this file never matches
    files = _git("ls-files", "--cached", "--others", "--exclude-standard").splitlines()
    offenders = []
    for name in files:
        path = REPO_ROOT / name
        if path.suffix not in {".py", ".md", ".toml", ".json", ".example", ".txt", ".yml"}:
            continue
        if path.is_file() and key_shape.search(path.read_text(encoding="utf-8", errors="ignore")):
            offenders.append(name)
    assert offenders == []
