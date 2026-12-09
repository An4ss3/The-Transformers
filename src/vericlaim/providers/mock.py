"""Deterministic, offline ``MockProvider`` for tests and demos without credentials.

* Makes no network request and needs no API key or model download.
* Every response has ``simulated=True``, ``provider="mock"`` and model
  ``"mock-deterministic"``; it is scripted data, not AI inference.
* Responses are looked up by ``request_id`` first, then by ``task``.
* Scripted failures raise :class:`ProviderError` with the chosen code.
* Scripted output is checked against the request's ``output_schema``; a
  mismatch raises ``schema_invalid`` (useful to test invalid-output handling).
* An unscripted request raises ``extraction_failed``; nothing is invented.
* Calls are recorded as ``(request_id, sha256(content))``; content itself is not kept.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from vericlaim.core.enums import ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.core.jsonutil import thaw_json
from vericlaim.providers.base import (
    PROVIDER_ERROR_CODES,
    ExtractionRequest,
    ExtractionResponse,
    ProviderError,
)

MOCK_PROVIDER_NAME = "mock"
MOCK_MODEL_NAME = "mock-deterministic"


@dataclass(frozen=True)
class MockResponse:
    fields: Mapping[str, Any]
    self_reported_confidence: float | None = None


@dataclass(frozen=True)
class MockFailure:
    code: ErrorCode
    message: str = "simulated provider failure"


class MockProvider:
    def __init__(
        self,
        responses: Mapping[str, MockResponse] | None = None,
        failures: Mapping[str, MockFailure] | None = None,
    ) -> None:
        for key, failure in (failures or {}).items():
            if failure.code not in PROVIDER_ERROR_CODES:
                raise ValueError(f"failure for {key!r} uses non-provider code {failure.code}")
        self._responses = dict(responses or {})
        self._failures = dict(failures or {})
        self.calls: list[tuple[str, str]] = []

    @property
    def name(self) -> str:
        return MOCK_PROVIDER_NAME

    @property
    def simulated(self) -> bool:
        return True

    def _error(self, code: ErrorCode, message: str) -> ProviderError:
        return ProviderError(
            StructuredError(code=code, message=message, component="provider-mock", recoverable=True)
        )

    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse:
        self.calls.append((request.request_id, hashlib.sha256(content).hexdigest()))
        key = (
            request.request_id
            if (request.request_id in self._failures or request.request_id in self._responses)
            else request.task
        )

        failure = self._failures.get(key)
        if failure is not None:
            raise self._error(failure.code, f"[simulated] {failure.message}")

        scripted = self._responses.get(key)
        if scripted is None:
            raise self._error(
                ErrorCode.EXTRACTION_FAILED,
                f"[simulated] no scripted response for task {request.task!r}",
            )

        fields = dict(scripted.fields)
        validator = Draft202012Validator(thaw_json(request.output_schema))
        errors = sorted(validator.iter_errors(fields), key=lambda e: list(e.absolute_path))
        if errors:
            raise self._error(
                ErrorCode.SCHEMA_INVALID,
                f"[simulated] output does not match output_schema: {errors[0].message}",
            )
        return ExtractionResponse(
            request_id=request.request_id,
            provider=MOCK_PROVIDER_NAME,
            model=MOCK_MODEL_NAME,
            simulated=True,
            fields=fields,
            self_reported_confidence=scripted.self_reported_confidence,
            latency_ms=0.0,
        )
