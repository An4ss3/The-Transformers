"""Referential integrity checks (the logic behind TrustGate L2).

Pure functions over already-parsed contracts. They return machine-readable
``ValidationIssue`` lists and never repair or drop anything.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode, FraudCategory, RelationType, SourceType, ValidationLevel
from vericlaim.core.errors import ValidationIssue
from vericlaim.core.evidence import Evidence

if TYPE_CHECKING:
    from vericlaim.evidence.internal import InternalEvidenceStore

L2 = ValidationLevel.L2_REFERENTIAL


def _issue(code: ErrorCode, path: str, message: str, *refs: str) -> ValidationIssue:
    return ValidationIssue(level=L2, code=code, path=path, message=message, refs=refs)


def duplicate_issues(ids: Sequence[str], path: str, what: str) -> list[ValidationIssue]:
    counts = Counter(ids)
    return [
        _issue(ErrorCode.DUPLICATE_IDENTIFIER, path, f"duplicate {what} {value!r}", value)
        for value, count in counts.items()
        if count > 1
    ]


def _dangling(
    refs: Iterable[str], known: set[str], path: str, owner: str, code: ErrorCode
) -> list[ValidationIssue]:
    return [
        _issue(code, path, f"{owner} references unknown evidence {ref!r}", ref)
        for ref in refs
        if ref not in known
    ]


def store_integrity_issues(store: InternalEvidenceStore) -> list[ValidationIssue]:
    """All referential problems inside one internal evidence store."""
    issues: list[ValidationIssue] = []
    evidences: tuple[Evidence, ...] = store.evidences
    issues += duplicate_issues([e.evidence_id for e in evidences], "evidences", "evidence_id")
    by_id = {e.evidence_id: e for e in evidences}
    known = set(by_id)
    ref = ErrorCode.REFERENCE_INVALID

    for i, evidence in enumerate(evidences):
        try:
            provenance = evidence.provenance()
        except ValueError:
            issues.append(
                _issue(
                    ErrorCode.SCHEMA_INVALID,
                    f"evidences[{i}].attributes.provenance",
                    "malformed provenance",
                    evidence.evidence_id,
                )
            )
            continue
        if provenance is not None:
            issues += _dangling(
                provenance.derived_from,
                known,
                f"evidences[{i}].attributes.provenance.derived_from",
                evidence.evidence_id,
                ref,
            )

    for i, relation in enumerate(store.graph.relations):
        path = f"graph.relations[{i}]"
        issues += _dangling(
            (relation.source_id, relation.target_id), known, path, relation.relation_id, ref
        )
        target = by_id.get(relation.target_id)
        if (
            relation.relation_type is RelationType.GOVERNED_BY
            and target is not None
            and target.source_type is not SourceType.CONTRACT
        ):
            issues.append(
                _issue(
                    ref,
                    path,
                    f"{relation.relation_id}: GOVERNED_BY target must be contract evidence",
                    relation.relation_id,
                    relation.target_id,
                )
            )

    for i, signal in enumerate(store.fraud.signals):
        path = f"fraud.signals[{i}]"
        issues += _dangling(signal.evidence_ids, known, path, signal.signal_id, ref)
        if signal.category is FraudCategory.CONTRACTUAL:
            non_contract = [
                e
                for e in signal.evidence_ids
                if e in by_id and by_id[e].source_type is not SourceType.CONTRACT
            ]
            if not non_contract:
                issues.append(
                    _issue(
                        ref,
                        path,
                        f"{signal.signal_id}: a contractual signal must "
                        "cite non-contract evidence (an exclusion alone is not "
                        "fraud)",
                        signal.signal_id,
                    )
                )

    issues += duplicate_issues(
        [c.issue_id for c in store.consistency_issues], "consistency_issues", "issue_id"
    )
    for i, item in enumerate(store.consistency_issues):
        issues += _dangling(
            item.evidence_ids, known, f"consistency_issues[{i}]", item.issue_id, ref
        )

    issues += duplicate_issues(
        [m.requirement_id for m in store.missing_evidence], "missing_evidence", "requirement_id"
    )
    for i, error in enumerate(store.agent_failures):
        issues += _dangling(error.evidence_ids, known, f"agent_failures[{i}]", error.component, ref)
    return issues


def decision_reference_issues(
    decision: ClaimDecision, store: InternalEvidenceStore
) -> list[ValidationIssue]:
    """Problems between a decision and the evidence store it claims to be based on."""
    issues: list[ValidationIssue] = []
    if decision.claim_id != store.claim_id:
        issues.append(
            _issue(
                ErrorCode.CLAIM_ID_MISMATCH,
                "claim_id",
                f"decision claim_id {decision.claim_id!r} != store claim_id {store.claim_id!r}",
                decision.claim_id,
                store.claim_id,
            )
        )
    known = {e.evidence_id for e in store.evidences}
    for i, citation in enumerate(decision.citations):
        if citation not in known:
            issues.append(
                _issue(
                    ErrorCode.CITATION_INVALID,
                    f"citations[{i}]",
                    f"cited evidence {citation!r} does not exist in the store",
                    citation,
                )
            )
    for i, item in enumerate(decision.reasoning):
        issues += _dangling(
            item.evidence_ids,
            known,
            f"reasoning[{i}]",
            f"reasoning {item.rule_id}",
            ErrorCode.CITATION_INVALID,
        )

    fraud = store.fraud
    if (decision.fraud_assessment_status, decision.fraud_risk, decision.fraud_score) != (
        fraud.status,
        fraud.risk,
        fraud.score,
    ):
        issues.append(
            _issue(
                ErrorCode.REFERENCE_INVALID,
                "fraud_risk",
                "decision fraud fields do not match the store's fraud assessment",
            )
        )
    return issues
