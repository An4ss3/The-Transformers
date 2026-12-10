"""Decision Replay (M3.8): re-derive a decision from a frozen snapshot.

Reproducible: the same snapshot (digest), judge version, rules version, configuration
hash and contract hash always give the same decision (deterministic code, no clock,
randomness or network in the judge). Not reproducible: the M2 extraction itself (a Gemini
run may return different observations), and any replay under a different configuration,
which is reported as a new scenario.

Inputs compared: snapshot digest (all evidence, graph, issues, fraud assessment), clause
evidence digest, judge version, configuration hash, and, when supplied, the contract file
hash and the reference-index hash. The reference history itself is not needed to replay:
its effect is frozen in the snapshot (DOC-002 issue with its context).
"""

from __future__ import annotations

import hashlib
from typing import Literal

from vericlaim.consistency.crosscheck import ReferenceIndex
from vericlaim.core.base import ContractModel, NonEmptyStr
from vericlaim.core.decision import ClaimDecision
from vericlaim.core.enums import SourceType
from vericlaim.core.jsonutil import canonical_json, sha256_hex
from vericlaim.decision.blind_judge import RuleBasedBlindJudge
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.reasoning.config import ReasoningConfig
from vericlaim.retrieval.contract import Contract


class ReplayManifest(ContractModel):
    claim_id: NonEmptyStr
    snapshot_digest: NonEmptyStr
    judge_version: NonEmptyStr
    rules_version: NonEmptyStr
    scoring_version: NonEmptyStr
    config_hash: NonEmptyStr
    contract_file_sha256: NonEmptyStr | None = None
    clause_evidence_sha256: NonEmptyStr
    """Hash of the clause evidence inside the snapshot (what the judge actually read)."""
    reference_index_sha256: NonEmptyStr | None = None
    """Hash of the external reference history used for DOC-002 (None: no index)."""
    decision_digest: NonEmptyStr


class ReplayReport(ContractModel):
    claim_id: NonEmptyStr
    kind: Literal["identical_replay", "new_scenario"]
    identical: bool
    """True when the replayed decision is byte-identical to the recorded one."""
    decision_digest: NonEmptyStr
    differences: tuple[str, ...] = ()


def decision_digest(decision: ClaimDecision) -> str:
    return sha256_hex(canonical_json(decision.model_dump(mode="json")))


def clause_digest(snapshot: ValidatedEvidenceStore) -> str:
    clauses = sorted(
        (
            e.model_dump(mode="json")
            for e in snapshot.store.evidences
            if e.source_type is SourceType.CONTRACT
        ),
        key=lambda d: d["evidence_id"],
    )
    return hashlib.sha256(canonical_json(clauses).encode()).hexdigest()


def reference_index_digest(index: ReferenceIndex | None) -> str | None:
    return sha256_hex(canonical_json(index.model_dump(mode="json"))) if index else None


def build_manifest(
    snapshot: ValidatedEvidenceStore,
    decision: ClaimDecision,
    judge: RuleBasedBlindJudge,
    config: ReasoningConfig,
    contract: Contract | None,
    reference_index: ReferenceIndex | None = None,
) -> ReplayManifest:
    return ReplayManifest(
        claim_id=snapshot.claim_id,
        snapshot_digest=snapshot.content_digest,
        judge_version=judge.version,
        rules_version=config.rules_version,
        scoring_version=config.scoring_version,
        config_hash=config.config_hash(),
        contract_file_sha256=contract.sha256 if contract else None,
        clause_evidence_sha256=clause_digest(snapshot),
        reference_index_sha256=reference_index_digest(reference_index),
        decision_digest=decision_digest(decision),
    )


def replay(
    snapshot: ValidatedEvidenceStore,
    manifest: ReplayManifest,
    config: ReasoningConfig,
    *,
    contract: Contract | None = None,
    reference_index: ReferenceIndex | None = None,
    check_reference_index: bool = False,
) -> ReplayReport:
    """Re-run the judge on ``snapshot`` and compare with ``manifest``.

    ``contract`` (optional) is compared by file hash. ``reference_index`` is compared by
    hash when given or when ``check_reference_index`` is True (then ``None`` means "no
    index"). ``kind`` is ``identical_replay`` when every compared input matches;
    ``identical`` additionally requires the same decision digest.
    """
    differences = []
    if snapshot.claim_id != manifest.claim_id:
        differences.append("claim differs")
    if snapshot.content_digest != manifest.snapshot_digest or not snapshot.verify_digest():
        differences.append("snapshot digest differs")
    if clause_digest(snapshot) != manifest.clause_evidence_sha256:
        differences.append("contract clause evidence differs")
    judge = RuleBasedBlindJudge(config)
    if judge.version != manifest.judge_version:
        differences.append("judge version differs")
    if config.config_hash() != manifest.config_hash:
        differences.append("rule configuration differs")
    if contract is not None and contract.sha256 != manifest.contract_file_sha256:
        differences.append("contract file differs")
    if (reference_index is not None or check_reference_index) and reference_index_digest(
        reference_index
    ) != manifest.reference_index_sha256:
        differences.append("reference index differs")
    digest = decision_digest(judge.decide(snapshot))
    kind = "identical_replay" if not differences else "new_scenario"
    if digest != manifest.decision_digest:
        differences.append("decision differs")
    return ReplayReport(
        claim_id=snapshot.claim_id,
        kind=kind,
        identical=digest == manifest.decision_digest and not differences,
        decision_digest=digest,
        differences=tuple(differences),
    )
