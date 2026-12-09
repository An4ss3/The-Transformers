"""Snapshot integrity: serialization, reload, immutability, raw-file independence."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from pydantic import ValidationError

from tests.builders import form_evidence, make_store
from vericlaim.core.claim import NormalizedClaim
from vericlaim.core.enums import AnalysisStatus
from vericlaim.decision.judge import BlindJudge, require_blind_input
from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.evidence.snapshot import ValidatedEvidenceStore
from vericlaim.trust.gate import TrustGate


def test_snapshot_serializes_and_reloads(snapshot: ValidatedEvidenceStore) -> None:
    text = snapshot.to_json()
    reloaded = ValidatedEvidenceStore.from_json(text)
    assert reloaded == snapshot
    assert reloaded.verify_digest()
    assert reloaded.to_json() == text  # byte-stable replay input


def test_snapshot_digest_is_deterministic(gate: TrustGate) -> None:
    one = gate.create_snapshot(make_store())
    two = gate.create_snapshot(make_store())
    assert one.content_digest == two.content_digest


def test_nested_data_cannot_be_mutated(snapshot: ValidatedEvidenceStore) -> None:
    evidence = snapshot.store.evidences[0]
    assert evidence.attributes is not None
    with pytest.raises(TypeError):
        evidence.attributes["incident_date"] = "2020-01-01"
    with pytest.raises(TypeError):
        evidence.attributes["provenance"]["extracted_value"] = "x"
    with pytest.raises(TypeError):
        evidence.attributes.update({"x": 1})
    with pytest.raises(TypeError):
        del evidence.attributes["incident_date"]
    with pytest.raises(AttributeError):
        snapshot.store.evidences.append(form_evidence("ev-new"))  # type: ignore[attr-defined]
    with pytest.raises(ValidationError):
        snapshot.store.evidences[0].confidence = 0.0  # type: ignore[misc]
    with pytest.raises(ValidationError):
        snapshot.store = make_store()  # type: ignore[misc]
    assert snapshot.verify_digest()


def test_deep_copy_stays_frozen(snapshot: ValidatedEvidenceStore) -> None:
    clone = copy.deepcopy(snapshot)
    assert clone == snapshot
    with pytest.raises(TypeError):
        clone.store.evidences[0].attributes["x"] = 1  # type: ignore[index]


def test_tampering_is_detected(snapshot: ValidatedEvidenceStore) -> None:
    payload = json.loads(snapshot.to_json())
    payload["store"]["evidences"][0]["confidence"] = 0.5
    with pytest.raises(ValidationError, match="content_digest"):
        ValidatedEvidenceStore.model_validate(payload)

    bypass = snapshot.model_copy()
    object.__setattr__(bypass, "store", make_store(claim_id="CLM-TAMPERED"))
    assert not bypass.verify_digest()
    with pytest.raises(ValueError, match="tampering"):
        require_blind_input(bypass)


def test_reload_rejects_dangling_references(snapshot: ValidatedEvidenceStore) -> None:
    payload = json.loads(snapshot.to_json())
    payload["store"]["graph"]["relations"][0]["target_id"] = "ev-ghost"
    with pytest.raises(ValidationError, match="reference"):
        ValidatedEvidenceStore.model_validate(payload)


def test_reload_rejects_duplicate_evidence_ids(snapshot: ValidatedEvidenceStore) -> None:
    payload = json.loads(snapshot.to_json())
    payload["store"]["evidences"].append(payload["store"]["evidences"][0])
    with pytest.raises(ValidationError, match="duplicate"):
        ValidatedEvidenceStore.model_validate(payload)


def test_in_progress_store_cannot_be_snapshotted(gate: TrustGate) -> None:
    with pytest.raises(ValidationError, match="in progress"):
        gate.create_snapshot(make_store(analysis_status=AnalysisStatus.IN_PROGRESS))


def test_snapshot_does_not_need_raw_attachment_files(
    snapshot: ValidatedEvidenceStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reload in an empty directory where no claim file exists, with file opening blocked."""
    text = snapshot.to_json()
    monkeypatch.chdir(tmp_path)
    assert os.listdir(tmp_path) == []

    def _no_files(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("snapshot reload tried to open a file")

    monkeypatch.setattr("builtins.open", _no_files)
    monkeypatch.setattr(Path, "open", _no_files)
    reloaded = ValidatedEvidenceStore.from_json(text)
    assert require_blind_input(reloaded) is reloaded
    # The snapshot contract has no attachment or claim fields at all.
    assert "attachments" not in InternalEvidenceStore.model_fields
    assert set(ValidatedEvidenceStore.model_fields) == {
        "format_version",
        "store",
        "content_digest",
        "created_at",
    }


def test_blind_judge_rejects_anything_but_a_snapshot(snapshot: ValidatedEvidenceStore) -> None:
    from tests.builders import canonical_claim

    for raw in (canonical_claim(), make_store(), snapshot.to_jsonable(), b"raw bytes"):
        with pytest.raises(TypeError, match="only accepts a ValidatedEvidenceStore"):
            require_blind_input(raw)


def test_blind_judge_protocol_signature() -> None:
    from tests.builders import build_decision

    class FixedJudge:
        version = "test"

        def decide(self, snapshot: ValidatedEvidenceStore):
            require_blind_input(snapshot)
            return build_decision()

    judge = FixedJudge()
    assert isinstance(judge, BlindJudge)
    params = BlindJudge.decide.__annotations__
    assert params["snapshot"] in ("ValidatedEvidenceStore", ValidatedEvidenceStore)
    assert NormalizedClaim.__name__ not in str(params)
