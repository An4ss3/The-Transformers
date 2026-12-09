"""Common ``EvidenceAgent`` protocol and small result helpers.

Every specialist (form, document, vision) implements::

    class SomeAgent:
        name = "document-agent"
        def run(self, claim: NormalizedClaim) -> AgentResult: ...

Rules for implementations (M2):

* ``run`` must not raise for expected failures (missing attachment, provider
  error, low quality): it returns ``failed``/``partial``/``skipped`` with
  structured errors. Unexpected exceptions are caught by the orchestrator.
* A failed extraction returns no evidence; nothing is fabricated.
* Agents read only the attachments matching their role; downstream components
  read only the EvidenceStore.
* Evidence from an AI provider records the provider, model and ``simulated``
  flag in ``attributes.provenance``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from vericlaim.core.agent_result import AgentResult, ExecutionMetadata
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import AgentStatus
from vericlaim.core.errors import StructuredError
from vericlaim.providers.base import ProviderError


@runtime_checkable
class EvidenceAgent(Protocol):
    @property
    def name(self) -> str: ...

    def run(self, claim: NormalizedClaim) -> AgentResult: ...


def skipped_result(agent_name: str, reason: str) -> AgentResult:
    return AgentResult(agent_name=agent_name, status=AgentStatus.SKIPPED, skip_reason=reason)


def failed_result(
    agent_name: str,
    *errors: StructuredError,
    metadata: ExecutionMetadata | None = None,
) -> AgentResult:
    return AgentResult(
        agent_name=agent_name,
        status=AgentStatus.FAILED,
        errors=errors,
        metadata=metadata or ExecutionMetadata(),
    )


def result_from_provider_error(
    agent_name: str, exc: ProviderError, *, provider: str, simulated: bool
) -> AgentResult:
    """Convert a provider failure into a ``failed`` result without evidence."""
    return failed_result(
        agent_name,
        exc.error,
        metadata=ExecutionMetadata(provider=provider, simulated=simulated),
    )
