"""``ValidatedEvidenceStore``: the frozen snapshot BlindJudge is allowed to read.

Immutability strategy (Pydantic ``frozen=True`` alone is not enough):

1. every contract model is frozen, so attribute reassignment raises;
2. every collection is a ``tuple``, not a ``list``;
3. free-form JSON (``Evidence.attributes``, ``Provenance.extracted_value``) is
   converted to ``FrozenDict``/tuples on validation, so nested writes raise
   ``TypeError``;
4. a SHA-256 ``content_digest`` over canonical JSON is computed at creation and
   re-verified on every load, so an edited file or a bypass of the above
   (e.g. ``object.__setattr__``) is detected by :meth:`verify_digest`.

The digest provides **content-integrity verification only**: it detects
accidental or unsophisticated changes. It is not a signature. Anyone able to
edit a snapshot file can recompute the digest, so it gives no authentication
and no proof of origin.

The snapshot contains structured evidence only. Attachment references survive
as ``source_ref`` strings; no file is opened or embedded, so a snapshot can be
reloaded and replayed with the raw claim files absent.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from vericlaim.core.base import ContractModel, UtcDatetime
from vericlaim.core.enums import AnalysisStatus
from vericlaim.core.errors import ContractViolationError
from vericlaim.core.jsonutil import canonical_json, sha256_hex
from vericlaim.core.trace import utc_now
from vericlaim.evidence.internal import InternalEvidenceStore

SNAPSHOT_FORMAT_VERSION = "1"


def store_digest(store: InternalEvidenceStore) -> str:
    return sha256_hex(canonical_json(store.model_dump(mode="json")))


class ValidatedEvidenceStore(ContractModel):
    format_version: Literal["1"] = SNAPSHOT_FORMAT_VERSION
    store: InternalEvidenceStore
    content_digest: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _check(self) -> ValidatedEvidenceStore:
        if self.store.analysis_status is AnalysisStatus.IN_PROGRESS:
            raise ValueError("cannot snapshot a store whose analysis is still in progress")
        issues = self.store.integrity_issues()
        if issues:
            raise ContractViolationError(issues)
        if store_digest(self.store) != self.content_digest:
            raise ValueError("content_digest does not match the snapshot content")
        return self

    @classmethod
    def from_store(cls, store: InternalEvidenceStore) -> ValidatedEvidenceStore:
        """Freeze ``store``. Prefer ``TrustGate.create_snapshot`` which also runs L1."""
        issues = store.integrity_issues()
        if issues:
            raise ContractViolationError(issues)
        return cls(store=store, content_digest=store_digest(store), created_at=utc_now())

    @property
    def claim_id(self) -> str:
        return self.store.claim_id

    def verify_digest(self) -> bool:
        return store_digest(self.store) == self.content_digest

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, payload: str | bytes) -> ValidatedEvidenceStore:
        return cls.model_validate_json(payload)

    def to_jsonable(self) -> dict[str, Any]:
        return self.model_dump(mode="json")
