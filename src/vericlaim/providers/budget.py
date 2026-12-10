"""Local outbound-attempt budget for live providers (quota protection).

The budget counts **outbound HTTP attempts, retries included**, not ``extract()``
calls. Before each call it reserves the worst case (``1 + inner.max_retries``)
and refuses the call if that could exceed the cap, so the cap can never be
crossed even when the provider retries internally. After the call, only the
attempts actually made (from the provider's ``call_records``) are charged.
Providers without ``call_records`` are charged one attempt per call.
"""

from __future__ import annotations

from vericlaim.core.enums import ErrorCode
from vericlaim.core.errors import StructuredError
from vericlaim.providers.base import (
    ExtractionRequest,
    ExtractionResponse,
    ProviderError,
    StructuredExtractionProvider,
)
from vericlaim.providers.records import ProviderCallRecord


class BudgetedProvider:
    """Wraps a provider and enforces a hard cap on outbound attempts.

    Refused calls raise ``rate_limit_exceeded`` without contacting the provider.
    """

    def __init__(self, inner: StructuredExtractionProvider, max_attempts: int) -> None:
        if max_attempts < 0:
            raise ValueError("max_attempts must be >= 0")
        self.inner = inner
        self.max_attempts = max_attempts
        self.used_attempts = 0
        self.refused_calls = 0

    @property
    def name(self) -> str:
        return self.inner.name

    @property
    def simulated(self) -> bool:
        return self.inner.simulated

    @property
    def model(self) -> str | None:
        return getattr(self.inner, "model", None)

    @property
    def call_records(self) -> list[ProviderCallRecord]:
        return getattr(self.inner, "call_records", [])

    def generation_schema_version(self, task: str) -> str | None:
        inner = getattr(self.inner, "generation_schema_version", None)
        return inner(task) if callable(inner) else None

    @property
    def worst_case_attempts(self) -> int:
        return 1 + max(0, int(getattr(self.inner, "max_retries", 0)))

    def extract(self, request: ExtractionRequest, content: bytes) -> ExtractionResponse:
        needed = self.worst_case_attempts
        if self.used_attempts + needed > self.max_attempts:
            self.refused_calls += 1
            raise ProviderError(
                StructuredError(
                    code=ErrorCode.RATE_LIMIT_EXCEEDED,
                    message=(
                        f"local budget: {self.used_attempts}/{self.max_attempts} outbound "
                        f"attempts used, this call may need up to {needed}; request not sent"
                    ),
                    component="provider-budget",
                    recoverable=True,
                )
            )
        records = getattr(self.inner, "call_records", None)
        before = len(records) if records is not None else 0
        try:
            return self.inner.extract(request, content)
        finally:
            if records is None:
                self.used_attempts += 1
            else:
                self.used_attempts += sum(r.attempts for r in records[before:])
