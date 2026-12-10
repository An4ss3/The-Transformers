"""M4 fixtures: a coordinator that never reads a local .env and fake live providers."""

from __future__ import annotations

import json
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from vericlaim.core.config import Settings
from vericlaim.core.enums import ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.pipeline.coordinator import REPO_ROOT, SIMULATION_RESPONSES, Coordinator
from vericlaim.providers.base import ExtractionRequest, ExtractionResponse, ProviderError

FAKE_SECRET = "fake-test-secret-" + "0123456789abcdef"


def offline_settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key=None, gemini_model=None)  # type: ignore[call-arg]


def configured_settings() -> Settings:
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        gemini_api_key=SecretStr(FAKE_SECRET),
        gemini_model="fake-live-model",
        ai_max_retries=1,
    )


class FakeLiveProvider:
    """Non-simulated test double for Gemini. Never touches the network.

    Answers vision requests with the hand-authored fields keyed by image digest (so the
    result is deterministic), or raises the configured failure.
    """

    name = "fake-live"
    model = "fake-live-model"
    simulated = False
    max_retries = 1

    def __init__(self, failure: ErrorCode | None = None, fail_on_call: int | None = None) -> None:
        self.failure = failure
        self.fail_on_call = fail_on_call
        self.calls: list[str] = []
        data = json.loads((REPO_ROOT / SIMULATION_RESPONSES).read_text(encoding="utf-8"))
        self._fields = {
            entry["file_hint"].rsplit("/", 1)[-1]: entry["fields"]
            for entry in data["responses"].values()
        }

    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse:
        self.calls.append(request.request_id)
        if self.failure is not None and (
            self.fail_on_call is None or len(self.calls) == self.fail_on_call
        ):
            raise ProviderError(
                StructuredError(
                    code=self.failure,
                    message="fake live failure",
                    component="provider-fake",
                    recoverable=True,
                )
            )
        fields = self._fields["damage-left-side.svg"]
        return ExtractionResponse(
            request_id=request.request_id,
            provider=self.name,
            model=self.model,
            simulated=False,
            fields=fields,
            self_reported_confidence=0.7,
            latency_ms=1.0,
        )


LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture
def no_external_network(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Fail on any non-loopback connection.

    Windows asyncio (used by FastAPI's TestClient and Streamlit's AppTest) creates its event
    loop with a loopback socket pair, so loopback stays allowed; anything else, such as a
    Gemini request, fails the test.
    """
    real_connect = socket.socket.connect
    attempts: list[object] = []

    def guarded(self: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) else address
        if host not in LOOPBACK:
            attempts.append(address)
            raise AssertionError(f"external network access attempted: {address!r}")
        real_connect(self, address)  # type: ignore[arg-type]

    def blocked(address: object, *_a: object, **_k: object) -> None:
        attempts.append(address)
        raise AssertionError(f"external network access attempted: {address!r}")

    monkeypatch.setattr(socket.socket, "connect", guarded)
    monkeypatch.setattr(socket, "create_connection", blocked)
    return attempts


@pytest.fixture(scope="session")
def coordinator() -> Coordinator:
    return Coordinator(settings_loader=offline_settings)


@pytest.fixture
def live_coordinator() -> Callable[..., tuple[Coordinator, list[FakeLiveProvider]]]:
    def make(failure: ErrorCode | None = None) -> tuple[Coordinator, list[FakeLiveProvider]]:
        made: list[FakeLiveProvider] = []

        def factory(_settings: Settings) -> FakeLiveProvider:
            provider = FakeLiveProvider(failure)
            made.append(provider)
            return provider

        return (
            Coordinator(settings_loader=configured_settings, live_provider_factory=factory),
            made,
        )

    return make


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
