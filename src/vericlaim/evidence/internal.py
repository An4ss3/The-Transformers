"""Internal, enriched EvidenceStore and its explicit official projection.

``InternalEvidenceStore`` is the working state written by the pipeline. It is
an immutable value (each step returns a new store) and is checked structurally
on construction. Referential integrity (duplicates, dangling references) is
reported by TrustGate L2 rather than raised here, so a faulty draft can still
be inspected and its problems reported with precise, machine-readable codes.

Unknown values in the official projection
-----------------------------------------
The official schema requires ``fraud.score`` (number) and ``consistency.status``.

* If the fraud assessment is not ``evaluated``, the projection writes
  ``fraud.score = 0.0`` (:data:`UNASSESSED_FRAUD_SCORE_PLACEHOLDER`) **and** the
  first signal string starts with :data:`UNASSESSED_FRAUD_MARKER`. The 0.0 is a
  placeholder required by the schema, not a measured low risk.
* If consistency has not been analysed, the projection writes
  ``status = "ambiguous"`` with an issue starting with
  :data:`UNASSESSED_CONSISTENCY_MARKER`.

Decision logic never reads the projection: BlindJudge consumes a
``ValidatedEvidenceStore`` whose ``fraud.status`` keeps the real state, and
``ClaimDecision`` forbids ``low`` risk without an ``evaluated`` assessment and
forbids an ``automatic`` route unless the assessment is ``evaluated``.
Dashboards and evaluation metrics must call :func:`official_fraud_score_is_measured`
before using an official ``fraud.score``.
The projection is one-way; there is no conversion from official back to internal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field

from vericlaim.core.agent_result import ExecutionMetadata
from vericlaim.core.base import (
    ContractModel,
    EvidenceId,
    Identifier,
    NonEmptyStr,
    RuleId,
)
from vericlaim.core.enums import AgentStatus, AnalysisStatus, ConsistencyStatus, Domain, Severity
from vericlaim.core.errors import StructuredError, ValidationIssue
from vericlaim.core.evidence import Evidence, MissingEvidence
from vericlaim.core.fraud import FraudAssessment
from vericlaim.core.relations import EvidenceGraph
from vericlaim.evidence.integrity import store_integrity_issues
from vericlaim.evidence.official import OfficialConsistency, OfficialEvidenceStore, OfficialFraud

UNASSESSED_FRAUD_SCORE_PLACEHOLDER = 0.0
UNASSESSED_FRAUD_MARKER = "FRAUD_RISK_NOT_EVALUATED"
UNASSESSED_CONSISTENCY_MARKER = "CONSISTENCY_NOT_ASSESSED"

ISSUE_ID_PATTERN = r"^iss-[a-z0-9-]+$"


def official_fraud_score_is_measured(official: OfficialEvidenceStore | Mapping[str, Any]) -> bool:
    """``False`` when an official ``fraud.score`` is the not-evaluated placeholder.

    Detection relies on the marker, not on the value: an evaluated score of 0.0
    is a measured score, and a placeholder is always marked. Evaluated signal
    strings start with ``[sig-...]`` and can never start with the marker.
    """
    if isinstance(official, OfficialEvidenceStore):
        signals: Any = official.fraud.signals
    else:
        signals = official.get("fraud", {}).get("signals", ())
    return not (
        signals and isinstance(signals[0], str) and signals[0].startswith(UNASSESSED_FRAUD_MARKER)
    )


class ConsistencyIssue(ContractModel):
    """A CrossCheck finding (detection logic is M3)."""

    issue_id: Annotated[str, Field(pattern=ISSUE_ID_PATTERN)]
    description: NonEmptyStr
    evidence_ids: tuple[EvidenceId, ...] = ()
    rule_id: RuleId | None = None
    severity: Severity | None = None

    def to_official_string(self) -> str:
        refs = f" [evidence: {', '.join(self.evidence_ids)}]" if self.evidence_ids else ""
        return f"[{self.issue_id}] {self.description}{refs}"


class AgentExecution(ContractModel):
    agent_name: Identifier
    status: AgentStatus
    metadata: ExecutionMetadata = ExecutionMetadata()


class InternalEvidenceStore(ContractModel):
    claim_id: Identifier
    domain: Domain = Domain.AUTO
    analysis_status: AnalysisStatus = AnalysisStatus.IN_PROGRESS
    evidences: tuple[Evidence, ...] = ()
    graph: EvidenceGraph = EvidenceGraph()
    fraud: FraudAssessment = FraudAssessment()
    consistency_status: ConsistencyStatus | None = None
    """``None`` until CrossCheck has run."""
    consistency_issues: tuple[ConsistencyIssue, ...] = ()
    missing_evidence: tuple[MissingEvidence, ...] = ()
    agent_failures: tuple[StructuredError, ...] = ()
    executions: tuple[AgentExecution, ...] = ()

    # --- inspection -----------------------------------------------------------------
    def evidence_ids(self) -> frozenset[str]:
        return frozenset(e.evidence_id for e in self.evidences)

    def get_evidence(self, evidence_id: str) -> Evidence | None:
        return next((e for e in self.evidences if e.evidence_id == evidence_id), None)

    def integrity_issues(self) -> list[ValidationIssue]:
        return store_integrity_issues(self)

    # --- official projection --------------------------------------------------------
    def to_official(self) -> OfficialEvidenceStore:
        """Explicit projection onto the official AXA schema (see module docstring)."""
        if self.fraud.score is not None:
            score = self.fraud.score
            signals = [s.to_official_string() for s in self.fraud.signals]
        else:
            score = UNASSESSED_FRAUD_SCORE_PLACEHOLDER
            missing = (
                f" Missing inputs: {', '.join(self.fraud.missing_inputs)}."
                if (self.fraud.missing_inputs)
                else ""
            )
            signals = [
                f"{UNASSESSED_FRAUD_MARKER}: assessment status is '{self.fraud.status.value}' "
                f"and risk is '{self.fraud.risk.value}'; score {score} is a schema placeholder, "
                f"not a measured low risk.{missing}",
                *(s.to_official_string() for s in self.fraud.signals),
            ]
        if self.consistency_status is None:
            consistency = OfficialConsistency(
                status=ConsistencyStatus.AMBIGUOUS,
                issues=(
                    f"{UNASSESSED_CONSISTENCY_MARKER}: cross-modal consistency has not been "
                    "analysed; status 'ambiguous' is a placeholder.",
                    *(c.to_official_string() for c in self.consistency_issues),
                ),
            )
        else:
            consistency = OfficialConsistency(
                status=self.consistency_status,
                issues=tuple(c.to_official_string() for c in self.consistency_issues),
            )
        return OfficialEvidenceStore(
            claim_id=self.claim_id,
            domain=self.domain,
            evidences=self.evidences,
            fraud=OfficialFraud(score=score, signals=tuple(signals)),
            consistency=consistency,
        )
