"""Safe custom claim import."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from vericlaim.pipeline import uploads
from vericlaim.pipeline.coordinator import REPO_ROOT, Coordinator
from vericlaim.pipeline.models import RunMode, RunStatus
from vericlaim.pipeline.uploads import UploadError, analyze_upload, staged_upload

SAMPLE = REPO_ROOT / "data" / "sample-claim"


def _claim(**overrides) -> bytes:
    claim = {
        "claim_id": "CLM-UP-001",
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {"date": "2026-11-17", "type": "collision", "description": "Side impact."},
        "estimated_amount_eur": 1850,
        "attachments": ["damage-left-side.svg", "repair-estimate.txt"],
        "reported_by": "policyholder",
    }
    claim.update(overrides)
    return json.dumps(claim).encode()


def _files() -> list[tuple[str, bytes]]:
    return [
        ("damage-left-side.svg", (SAMPLE / "damage-left-side.svg").read_bytes()),
        ("repair-estimate.txt", (SAMPLE / "repair-estimate.txt").read_bytes()),
    ]


def test_uploaded_claim_runs_through_the_pipeline(
    coordinator: Coordinator, no_network: None
) -> None:
    run = analyze_upload(coordinator, "claim.json", _claim(), _files(), mode=RunMode.SIMULATION)
    assert run.status is RunStatus.DECIDED
    assert run.published
    assert run.claim_id == "CLM-UP-001"
    assert run.marker == "SIMULATED"
    assert run.reasoning.decision.coverage_decision.value == "covered"
    assert run.reasoning.decision.eligible_amount_eur == 1550.0
    assert run.images
    assert run.images[0].labels_removed
    # The staging folder is gone, but the grounding image stays available in memory.
    assert run.images[0].inference_png.startswith(b"\x89PNG")
    refs = {e.source_ref for e in run.handoff.store.evidences if e.source_ref}
    assert not any(":\\" in r for r in refs)
    assert not any(r.startswith("/") for r in refs)


def test_staging_directory_is_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    with staged_upload("claim.json", _claim(), _files()) as path:
        root = path.parent
        assert root.is_dir()
        assert sorted(p.name for p in root.iterdir()) == [
            "claim.json",
            "damage-left-side.svg",
            "repair-estimate.txt",
        ]
    assert not root.exists()


@pytest.mark.parametrize(
    "name",
    [
        "../evil.svg",
        "..\\evil.svg",
        "/etc/passwd.txt",
        "C:evil.txt",
        "a/b.txt",
        "x.exe",
        ".hidden.txt",
    ],
)
def test_unsafe_attachment_names_are_rejected(name: str) -> None:
    with pytest.raises(UploadError), staged_upload("claim.json", _claim(), [(name, b"x")]):
        pass


def test_limits_and_duplicates_are_enforced(monkeypatch: pytest.MonkeyPatch) -> None:
    with (
        pytest.raises(UploadError, match="duplicate"),
        staged_upload("claim.json", _claim(), [("a.txt", b"1"), ("A.txt", b"2")]),
    ):
        pass
    too_many = [(f"f{i}.txt", b"x") for i in range(uploads.MAX_ATTACHMENTS + 1)]
    with (
        pytest.raises(UploadError, match="at most"),
        staged_upload("claim.json", _claim(), too_many),
    ):
        pass
    monkeypatch.setattr(uploads, "MAX_ATTACHMENT_BYTES", 10)
    with (
        pytest.raises(UploadError, match="larger"),
        staged_upload("claim.json", _claim(), [("big.txt", b"x" * 11)]),
    ):
        pass
    with (
        pytest.raises(UploadError, match="not valid UTF-8 JSON"),
        staged_upload("claim.json", b"{not json", []),
    ):
        pass


def test_references_outside_the_upload_are_never_read(
    coordinator: Coordinator, no_network: None
) -> None:
    claim = _claim(
        attachments=[
            "../../../data/sample-claim/repair-estimate.txt",
            "https://example.com/estimate.txt",
            str(SAMPLE / "repair-estimate.txt"),
        ]
    )
    run = analyze_upload(coordinator, "claim.json", claim, [], mode=RunMode.DETERMINISTIC)
    messages = " ".join(e.message for e in run.errors) + " ".join(
        m.description for m in run.missing_evidence
    )
    assert run.handoff is not None
    docs = [e for e in run.handoff.store.evidences if e.source_type.value == "pdf"]
    assert docs == []
    # The URL is refused at normalization; the ../ and absolute paths are refused by the
    # AttachmentLoader (outside the upload root) when the agents try to load them.
    assert [e.attachment_id for e in run.handoff.rejected_attachments] == ["att-2"]
    assert "never fetched" in messages
    loader_refusals = {e.attachment_id for e in run.handoff.store.agent_failures}
    assert {"att-1", "att-3"} <= loader_refusals
    assert run.reasoning.decision.route.value != "automatic"


def test_missing_attachment_routes_to_review(coordinator: Coordinator, no_network: None) -> None:
    run = analyze_upload(
        coordinator, "claim.json", _claim(), [_files()[0]], mode=RunMode.DETERMINISTIC
    )
    assert run.handoff is not None
    assert any("repair-estimate.txt" in e.message for e in run.errors)
    d = run.reasoning.decision
    assert d is not None
    assert d.route.value == "human_review"
    assert d.coverage_decision.value == "undetermined"


def test_invalid_claim_content_is_invalid_input(coordinator: Coordinator) -> None:
    run = analyze_upload(
        coordinator,
        "claim.json",
        json.dumps({"hello": "world"}).encode(),
        [],
        mode=RunMode.DETERMINISTIC,
    )
    assert run.status is RunStatus.INVALID_INPUT
    assert run.errors
    assert not run.published


def test_upload_temp_root_is_not_the_repository(tmp_path: Path) -> None:
    with staged_upload("claim.json", _claim(), []) as path:
        assert REPO_ROOT not in path.parents
