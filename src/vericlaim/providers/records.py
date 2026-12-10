"""Provider call accounting (M2). Kept outside ``ExtractionResponse`` because the
M1 response contract has no usage fields; nothing here holds prompts or content."""

from __future__ import annotations

from vericlaim.core.base import ContractModel, Identifier, NonEmptyStr, NonNegativeDuration


class ProviderCallRecord(ContractModel):
    request_id: Identifier
    task: Identifier
    provider: NonEmptyStr
    model: NonEmptyStr | None = None
    simulated: bool
    """True for mock providers: no external request was made."""
    outcome: NonEmptyStr
    """``success`` or the ``ErrorCode`` value of the failure."""
    attempts: int = 1
    latency_ms: NonNegativeDuration | None = None
    http_status: int | None = None
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    thoughts_tokens: int | None = None
    total_tokens: int | None = None

    @property
    def external_request(self) -> bool:
        """Whether a network request was actually sent (never true for mocks)."""
        return not self.simulated and self.attempts > 0 and self.outcome != "not_sent"
