"""Pytest fixtures. Plain builders live in ``tests/builders.py``."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from tests.builders import OFFICIAL_FIXTURE_PATH, load_json, make_store
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.trust.gate import TrustGate


@pytest.fixture
def official_fixture() -> dict[str, Any]:
    return load_json(OFFICIAL_FIXTURE_PATH)


@pytest.fixture
def gate() -> TrustGate:
    return TrustGate()


@pytest.fixture
def snapshot(gate: TrustGate) -> ValidatedEvidenceStore:
    return gate.create_snapshot(make_store())


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any socket connection attempt fail loudly."""

    def _blocked(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("network access attempted during an offline test")

    monkeypatch.setattr(socket.socket, "connect", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
