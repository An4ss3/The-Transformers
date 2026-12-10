"""What-If and Replay on a stored run, through the M3 functions only (no provider call)."""

from __future__ import annotations

from vericlaim.pipeline.models import AnalysisRun
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.reasoning.replay import ReplayReport, replay
from vericlaim.reasoning.whatif import Change, WhatIfComparison, what_if
from vericlaim.retrieval.contract import Contract

MAX_CHANGES = 5


class ActionError(ValueError):
    pass


def run_what_if(
    run: AnalysisRun, changes: tuple[Change, ...], contract: Contract
) -> WhatIfComparison:
    """Re-run M3 on the run's snapshot evidence plus ``changes``.

    Uses the original reasoning configuration and reference index; M2 is not re-run, so
    no model request is made. The original run is immutable and is not modified.
    """
    r = run.reasoning
    if r is None or r.snapshot is None:
        raise ActionError("what-if needs a run with a reasoning snapshot")
    if not changes or len(changes) > MAX_CHANGES:
        raise ActionError(f"what-if needs 1 to {MAX_CHANGES} changes")
    return what_if(r, changes, contract=contract)


def run_replay(
    run: AnalysisRun, contract: Contract, config: ReasoningConfig | None = None
) -> ReplayReport:
    """Replay the decision from the frozen snapshot; a different config is a new scenario."""
    r = run.reasoning
    if r is None or r.snapshot is None or r.replay is None:
        raise ActionError("replay needs a run with a reasoning snapshot and manifest")
    return replay(
        r.snapshot,
        r.replay,
        config or r.config,
        contract=contract,
        reference_index=r.reference_index,
        check_reference_index=True,
    )
