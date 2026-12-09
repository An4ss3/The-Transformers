from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import canonical_claim, pdf_evidence
from vericlaim.agents.base import (
    EvidenceAgent,
    failed_result,
    result_from_provider_error,
    skipped_result,
)
from vericlaim.core.agent_result import AgentResult, ExecutionMetadata
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import AgentStatus, ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.providers.base import (
    ExtractionRequest,
    ProviderError,
    StructuredExtractionProvider,
)
from vericlaim.providers.mock import MOCK_MODEL_NAME, MockFailure, MockProvider, MockResponse

SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["total_amount_eur"],
    "properties": {"total_amount_eur": {"type": "number", "minimum": 0}},
    "additionalProperties": False,
}


def request(**overrides: Any) -> ExtractionRequest:
    data: dict[str, Any] = {
        "request_id": "req-1",
        "task": "document_fields",
        "modality": "pdf",
        "attachment_id": "att-2",
        "media_type": "text/plain",
        "output_schema": SCHEMA,
    }
    data.update(overrides)
    return ExtractionRequest.model_validate(data)


def error(code: ErrorCode = ErrorCode.EXTRACTION_FAILED, **kw: Any) -> StructuredError:
    return StructuredError(
        code=code,
        message="boom",
        component="document-agent",
        recoverable=kw.pop("recoverable", True),
        **kw,
    )


# --- MockProvider -------------------------------------------------------------------------


@pytest.mark.usefixtures("no_network")
def test_offline_mock_extraction_succeeds_and_is_simulated() -> None:
    provider = MockProvider({"document_fields": MockResponse({"total_amount_eur": 1850}, 0.8)})
    assert isinstance(provider, StructuredExtractionProvider)
    response = provider.extract(request(), b"Montant total TTC: 1850 EUR")
    assert response.fields == {"total_amount_eur": 1850}
    assert response.simulated is True
    assert response.provider == "mock"
    assert response.model == MOCK_MODEL_NAME
    assert response.self_reported_confidence == 0.8
    # Only a digest of the content is recorded, never the content itself.
    assert provider.calls[0][0] == "req-1"
    assert len(provider.calls[0][1]) == 64


def test_request_id_takes_precedence_over_task() -> None:
    provider = MockProvider(
        {
            "document_fields": MockResponse({"total_amount_eur": 1}),
            "req-2": MockResponse({"total_amount_eur": 2}),
        }
    )
    assert provider.extract(request(request_id="req-2"), b"").fields["total_amount_eur"] == 2
    assert provider.extract(request(), b"").fields["total_amount_eur"] == 1


@pytest.mark.usefixtures("no_network")
@pytest.mark.parametrize(
    "code",
    [ErrorCode.PROVIDER_UNAVAILABLE, ErrorCode.RATE_LIMIT_EXCEEDED, ErrorCode.LOW_QUALITY],
)
def test_simulated_failure_produces_structured_error(code: ErrorCode) -> None:
    provider = MockProvider(failures={"document_fields": MockFailure(code)})
    with pytest.raises(ProviderError) as excinfo:
        provider.extract(request(), b"")
    assert excinfo.value.error.code is code
    assert excinfo.value.error.recoverable is True
    assert excinfo.value.error.message.startswith("[simulated]")


def test_schema_mismatch_raises_schema_invalid() -> None:
    provider = MockProvider({"document_fields": MockResponse({"total_amount_eur": "1850"})})
    with pytest.raises(ProviderError) as excinfo:
        provider.extract(request(), b"")
    assert excinfo.value.error.code is ErrorCode.SCHEMA_INVALID


def test_unscripted_request_fails_instead_of_inventing() -> None:
    with pytest.raises(ProviderError) as excinfo:
        MockProvider().extract(request(), b"")
    assert excinfo.value.error.code is ErrorCode.EXTRACTION_FAILED


def test_mock_rejects_non_provider_failure_codes() -> None:
    with pytest.raises(ValueError, match="non-provider code"):
        MockProvider(failures={"x": MockFailure(ErrorCode.CITATION_INVALID)})
    with pytest.raises(ValueError, match="not a provider error code"):
        ProviderError(error(ErrorCode.CITATION_INVALID))


def test_request_and_response_payloads_are_frozen() -> None:
    req = request()
    with pytest.raises(TypeError):
        req.output_schema["type"] = "array"
    response = MockProvider({"document_fields": MockResponse({"total_amount_eur": 3})}).extract(
        req, b""
    )
    with pytest.raises(TypeError):
        response.fields["total_amount_eur"] = 4


# --- EvidenceAgent protocol and AgentResult invariants ---------------------------------------


class ScriptedDocumentAgent:
    """Minimal test double showing how an M2 agent maps provider output to evidence."""

    def __init__(self, provider: MockProvider) -> None:
        self._provider = provider

    @property
    def name(self) -> str:
        return "document-agent"

    def run(self, claim: NormalizedClaim) -> AgentResult:
        try:
            self._provider.extract(request(), b"")
        except ProviderError as exc:
            return result_from_provider_error(self.name, exc, provider="mock", simulated=True)
        return AgentResult(
            agent_name=self.name,
            status=AgentStatus.SUCCESS,
            evidences=(pdf_evidence(),),
            metadata=ExecutionMetadata(
                provider="mock", model=MOCK_MODEL_NAME, simulated=True, latency_ms=0.0
            ),
        )


@pytest.mark.usefixtures("no_network")
def test_agent_protocol_success_and_failure_paths() -> None:
    ok = ScriptedDocumentAgent(
        MockProvider({"document_fields": MockResponse({"total_amount_eur": 1850})})
    )
    assert isinstance(ok, EvidenceAgent)
    result = ok.run(canonical_claim())
    assert result.status is AgentStatus.SUCCESS
    assert result.metadata.simulated

    down = ScriptedDocumentAgent(
        MockProvider(failures={"document_fields": MockFailure(ErrorCode.PROVIDER_UNAVAILABLE)})
    )
    failed = down.run(canonical_claim())
    assert failed.status is AgentStatus.FAILED
    assert failed.evidences == ()
    assert failed.errors[0].code is ErrorCode.PROVIDER_UNAVAILABLE


def test_failed_result_cannot_carry_evidence() -> None:
    with pytest.raises(ValidationError, match="must not carry evidence"):
        AgentResult(agent_name="a", status="failed", evidences=(pdf_evidence(),), errors=(error(),))
    with pytest.raises(ValidationError):
        AgentResult(agent_name="a", status="failed")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"status": "success"},
        {"status": "success", "evidences": (pdf_evidence(),), "errors": (error(),)},
        {"status": "partial", "evidences": (pdf_evidence(),)},
        {"status": "partial", "errors": (error(),)},
        {"status": "skipped"},
        {"status": "skipped", "skip_reason": "x", "errors": (error(),)},
        {"status": "failed", "errors": (error(),), "skip_reason": "x"},
        {"status": "success", "evidences": (pdf_evidence(), pdf_evidence())},
    ],
)
def test_agent_status_invariants(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AgentResult(agent_name="a", **kwargs)


def test_partial_and_helper_results() -> None:
    partial = AgentResult(
        agent_name="a", status="partial", evidences=(pdf_evidence(),), errors=(error(),)
    )
    assert partial.status is AgentStatus.PARTIAL
    assert skipped_result("vision-agent", "no image attachment").skip_reason
    assert failed_result("a", error()).errors[0].code is ErrorCode.EXTRACTION_FAILED


@pytest.mark.parametrize(
    "kwargs",
    [
        {"model": "m"},
        {"simulated": True},
        {"attempts": 0},
        {"started_at": "2026-12-09T10:00:01Z", "finished_at": "2026-12-09T10:00:00Z"},
    ],
)
def test_execution_metadata_invariants(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ExecutionMetadata.model_validate(kwargs)
