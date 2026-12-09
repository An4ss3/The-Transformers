"""BlindJudge interface. The decision algorithm itself is M3.

BlindJudge receives exactly one argument: a :class:`ValidatedEvidenceStore`.
It never receives the claim, raw attachments, file paths to open, provider
clients or unvalidated agent output. :func:`require_blind_input` is the guard
every implementation and the orchestrator call before deciding.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from vericlaim.core.decision import ClaimDecision
from vericlaim.evidence.snapshot import ValidatedEvidenceStore


@runtime_checkable
class BlindJudge(Protocol):
    @property
    def version(self) -> str: ...

    def decide(self, snapshot: ValidatedEvidenceStore) -> ClaimDecision:
        """Deterministically derive a decision from the validated snapshot only."""
        ...


def require_blind_input(snapshot: Any) -> ValidatedEvidenceStore:
    """Reject anything that is not an intact validated snapshot."""
    if not isinstance(snapshot, ValidatedEvidenceStore):
        raise TypeError(
            f"BlindJudge only accepts a ValidatedEvidenceStore, got {type(snapshot).__name__}"
        )
    if not snapshot.verify_digest():
        raise ValueError("snapshot content does not match its digest (possible tampering)")
    return snapshot
