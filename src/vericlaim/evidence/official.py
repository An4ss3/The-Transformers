"""Official AXA EvidenceStore compatibility model and JSON Schema validation.

``contracts/evidence-store.schema.json`` is the authority for field names, types
and required fields. It is read, never written. :class:`OfficialEvidenceStore`
mirrors it exactly (root: ``claim_id``, ``domain``, ``evidences``, ``fraud``,
``consistency``) and adds stricter checks (unique evidence IDs, non-blank text,
finite numbers). Serialized output is always re-validated with ``jsonschema``.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import model_validator

from vericlaim.core.base import ContractModel, NonEmptyStr, Probability, unique_or_raise
from vericlaim.core.enums import ConsistencyStatus, Domain, ErrorCode, ValidationLevel
from vericlaim.core.errors import ValidationIssue
from vericlaim.core.evidence import Evidence

OFFICIAL_SCHEMA_RELATIVE_PATH = Path("contracts") / "evidence-store.schema.json"


def default_schema_path() -> Path:
    """Locate the official schema from the repository root (src layout, editable install)."""
    # src/vericlaim/evidence/official.py -> parents[3] is the repository root.
    return Path(__file__).resolve().parents[3] / OFFICIAL_SCHEMA_RELATIVE_PATH


@lru_cache(maxsize=4)
def _load_schema(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        schema = json.load(handle)
    Draft202012Validator.check_schema(schema)
    return schema


def load_official_schema(path: Path | None = None) -> dict[str, Any]:
    """Return the parsed official schema (cached, read-only usage expected)."""
    return _load_schema(str((path or default_schema_path()).resolve()))


def official_schema_issues(
    payload: Any, *, schema_path: Path | None = None
) -> list[ValidationIssue]:
    """Validate a JSON-compatible payload against the official schema (TrustGate L1)."""
    validator = Draft202012Validator(load_official_schema(schema_path))
    issues = []
    for error in sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path)):
        path = "$" + "".join(
            f"[{p}]" if isinstance(p, int) else f".{p}" for p in error.absolute_path
        )
        issues.append(
            ValidationIssue(
                level=ValidationLevel.L1_STRUCTURAL,
                code=ErrorCode.SCHEMA_INVALID,
                path=path,
                message=f"official schema: {error.message}",
            )
        )
    return issues


class OfficialFraud(ContractModel):
    score: Probability
    signals: tuple[NonEmptyStr, ...]


class OfficialConsistency(ContractModel):
    status: ConsistencyStatus
    issues: tuple[NonEmptyStr, ...]


class OfficialEvidenceStore(ContractModel):
    claim_id: NonEmptyStr
    domain: Domain
    evidences: tuple[Evidence, ...]
    fraud: OfficialFraud
    consistency: OfficialConsistency

    @model_validator(mode="after")
    def _unique_evidence_ids(self) -> OfficialEvidenceStore:
        unique_or_raise([e.evidence_id for e in self.evidences], "evidence_id")
        return self

    def to_official_dict(self) -> dict[str, Any]:
        """JSON-mode dict without ``null`` optional fields (the schema forbids them)."""
        return {
            "claim_id": self.claim_id,
            "domain": self.domain.value,
            "evidences": [e.to_official_dict() for e in self.evidences],
            "fraud": self.fraud.model_dump(mode="json"),
            "consistency": self.consistency.model_dump(mode="json"),
        }

    def to_official_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(
            self.to_official_dict(), ensure_ascii=False, indent=indent, allow_nan=False
        )

    def schema_issues(self, *, schema_path: Path | None = None) -> list[ValidationIssue]:
        return official_schema_issues(self.to_official_dict(), schema_path=schema_path)
