"""Groq assistant adapter regressions. The provider is stubbed in this suite."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from vericlaim.assistant import service
from vericlaim.assistant.service import Assistant, AssistantError, AssistantRequest
from vericlaim.core.config import Settings
from vericlaim.providers.base import ProviderError
from vericlaim.providers.gemini import GeminiProvider

FAKE_GROQ = "gsk_test-only"


def _settings(**options: Any) -> Settings:
    return Settings(_env_file=None, vericlaim_assistant_enabled=True, **options)


def test_groq_uses_selected_key_and_strict_action_plan(
    monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    settings = _settings(vericlaim_assistant_provider="groq", groq_api_key=FAKE_GROQ)

    def fake_completion(url, *, headers, json: dict, timeout, follow_redirects):
        assert url == "https://api.groq.com/openai/v1/chat/completions"
        assert headers["Authorization"] == f"Bearer {FAKE_GROQ}"
        assert json["model"] == "openai/gpt-oss-120b"
        assert json["response_format"]["json_schema"]["strict"]
        assert json["response_format"]["json_schema"]["schema"]["additionalProperties"] is False
        assert {item["role"] for item in json["messages"]} == {"system", "user"}
        assert timeout == settings.ai_timeout_seconds
        assert follow_redirects is False
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {
                        "message": {
                            "content": (
                                '{"action":"answer","answer_scope":"general","answer":"TrustGate."}'
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(service, "post", fake_completion)
    assistant = Assistant(settings_loader=lambda: settings)
    assert assistant.status() == {
        "configured": True,
        "provider": "groq",
        "model": "openai/gpt-oss-120b",
    }
    request = AssistantRequest(question="Explique TrustGate", confirm_synthetic=True)
    assert assistant.plan(request, None, ()).answer == "TrustGate."


def test_misplaced_groq_key_disables_gemini_before_a_request(no_network: None) -> None:
    settings = _settings(gemini_api_key=FAKE_GROQ, gemini_model="gemini-4-hydrogen")
    assistant = Assistant(settings_loader=lambda: settings)
    assert not settings.gemini_configured
    assert not assistant.status()["configured"]
    request = AssistantRequest(question="Explique TrustGate", confirm_synthetic=True)
    with pytest.raises(AssistantError, match="Configurez") as failure:
        assistant.plan(request, None, ())
    assert failure.value.status == 503
    with pytest.raises(ProviderError, match="A Groq key cannot be used with Gemini"):
        GeminiProvider.from_settings(settings)


def test_groq_rate_limit_is_reported_without_credentials(
    monkeypatch: pytest.MonkeyPatch, no_network: None
) -> None:
    settings = _settings(vericlaim_assistant_provider="groq", groq_api_key=FAKE_GROQ)

    def refused(url, **_options):
        return httpx.Response(429, request=httpx.Request("POST", url), text=FAKE_GROQ)

    monkeypatch.setattr(service, "post", refused)
    request = AssistantRequest(question="Explique TrustGate", confirm_synthetic=True)
    with pytest.raises(AssistantError, match="Quota") as failure:
        Assistant(settings_loader=lambda: settings).plan(request, None, ())
    assert failure.value.status == 429
    assert FAKE_GROQ not in str(failure.value)
