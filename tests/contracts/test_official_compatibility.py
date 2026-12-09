"""Official AXA compatibility: schema untouched, fixture valid, projection valid."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from tests.builders import REPO_ROOT, SCHEMA_PATH, make_store, sample_signal
from vericlaim.core.fraud import FraudAssessment
from vericlaim.evidence.internal import (
    UNASSESSED_CONSISTENCY_MARKER,
    UNASSESSED_FRAUD_MARKER,
    UNASSESSED_FRAUD_SCORE_PLACEHOLDER,
    InternalEvidenceStore,
)
from vericlaim.evidence.official import (
    OfficialEvidenceStore,
    default_schema_path,
    load_official_schema,
    official_schema_issues,
)

# SHA-256 of each official file at upstream commit 0209b9e, with CRLF normalized to LF
# (core.autocrlf rewrites line endings in the Windows working tree).
SCHEMA_DIR = "contracts/"
SAMPLE = "data/sample-claim/"
SYNTH = "data/synthetic-dataset/"
OFFICIAL_FILE_DIGESTS = {
    SCHEMA_DIR + "evidence-store.schema.json": (
        "c252d4614f893ea1b71175ae8aec88ee7716b9c899d1dab1c6a9e42198d6da10"
    ),
    SAMPLE + "claim.json": "e345e750fb10ed9ae181556b4783579332fd4bac61dd51318cc88df6202d6c33",
    SAMPLE + "expected-evidence-store.json": (
        "1fd666e342f43c30bdf03e1829d8a7bc98d6f16a3dd7cffd843abcfb1aa8497a"
    ),
    SYNTH + "claims.json": "abf0fbf41e38f6eba860abaaf157424973486b9ff0c406152d469b4ccfaeac28",
    SYNTH + "policies.json": "4736d865aeca8514da997436f7613849780348d4d497a7ea11f43578da4efac1",
    SYNTH + "expected-results.json": (
        "ed787fa5ef29187e6369baffd7e64d05acc213adc229f1b7645e6ba4f864b7b6"
    ),
    SYNTH + "contracts/auto-policy-synthetic.md": (
        "b6cbb4cb10a143c7ccc60ef38c4979aba9ba069db5145b78f89c76cc9235aaed"
    ),
}


@pytest.mark.parametrize(("relative_path", "expected"), OFFICIAL_FILE_DIGESTS.items())
def test_official_files_are_unchanged(relative_path: str, expected: str) -> None:
    data = (REPO_ROOT / relative_path).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(data).hexdigest() == expected


def test_schema_is_a_valid_draft_2020_12_schema_and_is_the_default() -> None:
    assert default_schema_path() == SCHEMA_PATH
    schema = load_official_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["required"] == ["claim_id", "domain", "evidences", "fraud", "consistency"]


def test_official_fixture_validates_against_schema(official_fixture: dict[str, Any]) -> None:
    assert official_schema_issues(official_fixture) == []


def test_official_fixture_loads_and_round_trips(official_fixture: dict[str, Any]) -> None:
    store = OfficialEvidenceStore.model_validate(official_fixture)
    assert store.claim_id == "CLM-DEMO-001"
    assert len(store.evidences) == 6
    assert store.to_official_dict() == official_fixture
    reloaded = OfficialEvidenceStore.model_validate_json(store.to_official_json())
    assert reloaded == store


def test_fixture_does_not_need_provenance(official_fixture: dict[str, Any]) -> None:
    store = OfficialEvidenceStore.model_validate(official_fixture)
    assert all(e.provenance() is None for e in store.evidences)


def test_evaluated_projection_passes_schema() -> None:
    store = make_store(
        fraud=FraudAssessment(
            status="evaluated",
            score=0.72,
            risk="high",
            signals=(sample_signal(),),
            scoring_version="test-v0",
        )
    )
    official = store.to_official()
    payload = official.to_official_dict()
    assert official_schema_issues(payload) == []
    assert payload["fraud"]["score"] == 0.72
    assert "sig-estimate-before-incident" in payload["fraud"]["signals"][0]
    assert payload["consistency"] == {"status": "consistent", "issues": []}
    # No null optional fields leak into the official payload.
    assert "null" not in json.dumps(payload)


def test_unassessed_projection_is_explicitly_marked() -> None:
    store = InternalEvidenceStore(claim_id="CLM-X")
    payload = store.to_official().to_official_dict()
    assert official_schema_issues(payload) == []
    assert payload["fraud"]["score"] == UNASSESSED_FRAUD_SCORE_PLACEHOLDER
    assert payload["fraud"]["signals"][0].startswith(UNASSESSED_FRAUD_MARKER)
    assert payload["consistency"]["status"] == "ambiguous"
    assert payload["consistency"]["issues"][0].startswith(UNASSESSED_CONSISTENCY_MARKER)


def test_incomplete_projection_lists_missing_inputs() -> None:
    store = InternalEvidenceStore(
        claim_id="CLM-X",
        fraud=FraudAssessment(status="incomplete", missing_inputs=("repair estimate",)),
    )
    signal = store.to_official().fraud.signals[0]
    assert signal.startswith(UNASSESSED_FRAUD_MARKER)
    assert "incomplete" in signal
    assert "repair estimate" in signal


def test_schema_rejects_what_the_model_rejects(official_fixture: dict[str, Any]) -> None:
    broken = json.loads(json.dumps(official_fixture))
    broken["evidences"][0]["evidence_id"] = "EV_BAD"
    broken["fraud"]["score"] = 1.5
    paths = {i.path for i in official_schema_issues(broken)}
    assert paths == {"$.evidences[0].evidence_id", "$.fraud.score"}
