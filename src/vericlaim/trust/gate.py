"""TrustGate: L1 structural and L2 referential validation, plus the L3 interface.

* **L1 (implemented)**: Pydantic contract validation (types, enums, numeric
  bounds, required fields, decision invariants) and validation of the official
  projection against ``contracts/evidence-store.schema.json``.
* **L2 (implemented)**: unique identifiers, existing citations, graph and fraud
  signal references, reasoning references and claim-ID consistency.
* **L3 (interface only)**: rule-based semantic justification, i.e. "does the
  cited evidence actually support this statement under rule X". Planned for M3.
  No L3 check runs unless a ``SemanticValidator`` is supplied, and
  :attr:`ValidationResult.levels_checked` never lists L3 otherwise.

Invalid input is rejected with machine-readable issues. Nothing is repaired,
dropped or rewritten.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from pydantic import ValidationError

from vericlaim.core.base import ContractModel
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import ErrorCode, ValidationLevel
from vericlaim.core.errors import ContractViolationError, StructuredError, ValidationIssue
from vericlaim.evidence.integrity import decision_reference_issues
from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.evidence.official import OfficialEvidenceStore, official_schema_issues
from vericlaim.evidence.snapshot import ValidatedEvidenceStore

L1 = ValidationLevel.L1_STRUCTURAL
L2 = ValidationLevel.L2_REFERENTIAL
L3 = ValidationLevel.L3_SEMANTIC

L3_IMPLEMENTED = False
"""Semantic justification validation is not implemented in M1."""


class ValidationResult(ContractModel):
    subject: str
    levels_checked: tuple[ValidationLevel, ...]
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.issues

    def codes(self) -> frozenset[ErrorCode]:
        return frozenset(i.code for i in self.issues)

    def issues_at(self, level: ValidationLevel) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.level is level)

    def to_structured_errors(self, component: str = "trustgate") -> tuple[StructuredError, ...]:
        """Validation failures are fatal for the validated artifact (not for the pipeline)."""
        return tuple(
            StructuredError(
                code=i.code,
                message=f"{i.path}: {i.message}",
                component=component,
                recoverable=False,
                evidence_ids=tuple(r for r in i.refs if r.startswith("ev-")),
            )
            for i in self.issues
        )

    def raise_if_invalid(self) -> None:
        if self.issues:
            raise ContractViolationError(self.issues)


@runtime_checkable
class SemanticValidator(Protocol):
    """L3 contract (M3): verify that each reasoning item is justified by its evidence."""

    def validate(
        self, decision: ClaimDecision, snapshot: ValidatedEvidenceStore
    ) -> tuple[ValidationIssue, ...]: ...


def pydantic_issues(exc: ValidationError) -> list[ValidationIssue]:
    issues = []
    for error in exc.errors(include_url=False, include_input=False):
        path = "$" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in error["loc"])
        message = str(error["msg"])
        code = (
            ErrorCode.DUPLICATE_IDENTIFIER
            if "duplicate" in message.lower()
            else ErrorCode.SCHEMA_INVALID
        )
        issues.append(ValidationIssue(level=L1, code=code, path=path, message=message))
    return issues


def _parse[T: ContractModel](
    model: type[T], payload: T | Mapping[str, Any]
) -> tuple[T | None, list[ValidationIssue]]:
    if isinstance(payload, model):
        return payload, []
    try:
        return model.model_validate(payload), []
    except ValidationError as exc:
        return None, pydantic_issues(exc)


class TrustGate:
    """Stateless validator. All methods are pure with respect to their inputs."""

    def validate_official(self, payload: Mapping[str, Any]) -> ValidationResult:
        """L1 for a payload in the official AXA format (e.g. the official fixture).

        Covers the official JSON Schema and the compatibility model, which also
        rejects duplicate evidence IDs (reported as ``duplicate_identifier``).
        """
        issues = official_schema_issues(payload)
        _, model_issues = _parse(OfficialEvidenceStore, payload)
        issues += model_issues
        return ValidationResult(
            subject="official_evidence_store", levels_checked=(L1,), issues=tuple(issues)
        )

    def validate_store(
        self, payload: InternalEvidenceStore | Mapping[str, Any]
    ) -> ValidationResult:
        store, issues = _parse(InternalEvidenceStore, payload)
        if store is None:
            return ValidationResult(
                subject="internal_evidence_store", levels_checked=(L1,), issues=tuple(issues)
            )
        integrity = store.integrity_issues()
        # The projection needs unique evidence IDs; only project once L2 duplicates are absent.
        if not any(i.code is ErrorCode.DUPLICATE_IDENTIFIER for i in integrity):
            issues += store.to_official().schema_issues()
        return ValidationResult(
            subject="internal_evidence_store",
            levels_checked=(L1, L2),
            issues=tuple(issues + integrity),
        )

    def create_snapshot(self, store: InternalEvidenceStore) -> ValidatedEvidenceStore:
        """Freeze ``store`` after L1+L2 pass; raises ``ContractViolationError`` otherwise."""
        self.validate_store(store).raise_if_invalid()
        return ValidatedEvidenceStore.from_store(store)

    def validate_decision(
        self,
        payload: ClaimDecision | Mapping[str, Any],
        snapshot: ValidatedEvidenceStore,
        *,
        semantic_validator: SemanticValidator | None = None,
    ) -> ValidationResult:
        decision, issues = _parse(ClaimDecision, payload)
        if decision is None:
            return ValidationResult(
                subject="claim_decision", levels_checked=(L1,), issues=tuple(issues)
            )
        issues += decision_reference_issues(decision, snapshot.store)
        levels: tuple[ValidationLevel, ...] = (L1, L2)
        if semantic_validator is not None and not issues:
            issues += semantic_validator.validate(decision, snapshot)
            levels = (L1, L2, L3)
        return ValidationResult(
            subject="claim_decision", levels_checked=levels, issues=tuple(issues)
        )
