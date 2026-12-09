from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from tests.builders import clause, form_evidence, make_store
from vericlaim.core.enums import ErrorCode, TraceStatus
from vericlaim.core.errors import ContractViolationError, StructuredError, ValidationIssue
from vericlaim.core.jsonutil import FrozenDict, canonical_json, freeze_json, thaw_json
from vericlaim.core.trace import TraceEvent, new_trace_id, utc_now
from vericlaim.evidence.clauses import (
    build_clause_evidence,
    cited_clause_ids,
    clause_evidence_id,
    clause_index,
)

T0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


# --- errors ---------------------------------------------------------------------------------


def test_official_error_states_are_preserved() -> None:
    official = {
        "invalid_input",
        "low_quality",
        "extraction_failed",
        "citation_invalid",
        "needs_human_review",
    }
    assert official <= {c.value for c in ErrorCode}


@pytest.mark.parametrize(
    ("code", "recoverable"),
    [
        (ErrorCode.INVALID_INPUT, True),
        (ErrorCode.CLAIM_ID_MISMATCH, True),
        (ErrorCode.PROVIDER_UNAVAILABLE, False),
        (ErrorCode.RATE_LIMIT_EXCEEDED, False),
    ],
)
def test_recoverability_boundary(code: ErrorCode, recoverable: bool) -> None:
    with pytest.raises(ValidationError):
        StructuredError(code=code, message="m", component="c", recoverable=recoverable)


def test_structured_error_fields() -> None:
    error = StructuredError(
        code=ErrorCode.MISSING_ATTACHMENT,
        message="estimate missing",
        component="document-agent",
        recoverable=True,
        evidence_ids=("ev-form-incident-date",),
        attachment_id="att-2",
    )
    assert error.model_dump(mode="json")["code"] == "missing_attachment"
    with pytest.raises(ValidationError):
        StructuredError(code="not_a_code", message="m", component="c", recoverable=True)


def test_contract_violation_error_summary() -> None:
    issues = [
        ValidationIssue(
            level="L2_referential",
            code="citation_invalid",
            path=f"citations[{i}]",
            message="unknown",
        )
        for i in range(7)
    ]
    exc = ContractViolationError(issues)
    assert "7 contract violation(s)" in str(exc)
    assert "(+2 more)" in str(exc)


# --- traces ---------------------------------------------------------------------------------


def _trace(**overrides: Any) -> TraceEvent:
    data: dict[str, Any] = {
        "trace_id": "trace-1",
        "claim_id": "CLM-1",
        "component": "document-agent",
        "status": "success",
        "started_at": T0,
        "finished_at": T0 + timedelta(milliseconds=250),
        "duration_ms": 250.0,
        "provider": "mock",
        "model": "mock-deterministic",
        "simulated": True,
    }
    data.update(overrides)
    return TraceEvent.model_validate(data)


def test_valid_trace_events() -> None:
    assert _trace().duration_ms == 250
    started = _trace(status="started", finished_at=None, duration_ms=None)
    assert started.status is TraceStatus.STARTED
    error = StructuredError(
        code=ErrorCode.EXTRACTION_FAILED, message="m", component="c", recoverable=True
    )
    assert _trace(status="failed", errors=(error,)).errors[0].code is ErrorCode.EXTRACTION_FAILED


def test_trace_timestamps_are_normalized_to_utc() -> None:
    event = _trace(
        started_at="2026-12-09T11:00:00+01:00",
        finished_at="2026-12-09T10:00:01Z",
        duration_ms=1000.0,
    )
    assert event.started_at == T0
    assert event.started_at.tzinfo is UTC
    assert utc_now().tzinfo is UTC
    assert new_trace_id().startswith("trace-")


@pytest.mark.parametrize(
    "overrides",
    [
        {"started_at": datetime(2026, 12, 9, 10, 0)},  # naive
        {"finished_at": None},
        {"finished_at": T0 - timedelta(seconds=1), "duration_ms": None},
        {"duration_ms": 999.0},
        {"status": "failed"},
        {"provider": None},
        {"status": "started"},
        {"duration_ms": -1.0},
    ],
)
def test_invalid_trace_events_rejected(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _trace(**overrides)


# --- JSON utilities -------------------------------------------------------------------------


def test_freeze_and_thaw_round_trip() -> None:
    data = {"a": [1, {"b": 2}], "c": None}
    frozen = freeze_json(data)
    assert isinstance(frozen, FrozenDict)
    assert frozen["a"] == (1, {"b": 2})
    assert thaw_json(frozen) == data
    for mutate in (
        lambda d: d.clear(),
        lambda d: d.pop("a"),
        lambda d: d.popitem(),
        lambda d: d.setdefault("z", 1),
        lambda d: d.__ior__({"z": 1}),
    ):
        with pytest.raises(TypeError):
            mutate(frozen)


def test_canonical_json_is_stable_and_rejects_nan() -> None:
    assert canonical_json({"b": 1, "a": [1.5, "é"]}) == '{"a":[1.5,"é"],"b":1}'
    with pytest.raises(ValueError, match="Out of range"):
        canonical_json({"x": float("nan")})


# --- contract clause mapping ----------------------------------------------------------------


def test_clause_id_mapping() -> None:
    assert clause_evidence_id("C-01") == "ev-contract-c-01"
    evidence = build_clause_evidence(
        "C-02",
        text="Mechanical failure is excluded.",
        source_ref="auto-policy-synthetic.md#clause-c-02",
        title="Mechanical failure",
    )
    assert evidence.source_type == "contract"
    assert evidence.clause_id == "C-02"
    assert evidence.source_ref == "auto-policy-synthetic.md#clause-c-02"
    assert "Mechanical failure" in evidence.claim


@pytest.mark.parametrize("bad", ["c-01", "C01", "C-", "Clause 1", "C-0001", ""])
def test_unsupported_clause_ids_rejected(bad: str) -> None:
    with pytest.raises(ValueError, match="unsupported clause identifier"):
        clause_evidence_id(bad)


def test_cited_clause_ids_derived_from_evidence_attributes() -> None:
    store = make_store()
    citations = ("ev-pdf-estimate-amount", "ev-contract-c-05", "ev-contract-c-01", "ev-unknown")
    assert cited_clause_ids(citations, store.evidences) == ("C-01", "C-05")
    assert clause_index(store.evidences) == {"C-01": "ev-contract-c-01", "C-05": "ev-contract-c-05"}


def test_clause_index_rejects_conflicting_entries() -> None:
    other = clause("C-01").model_copy(update={"evidence_id": "ev-contract-c-01-copy"})
    with pytest.raises(ValueError, match="more than one evidence entry"):
        clause_index((clause("C-01"), other, form_evidence()))
