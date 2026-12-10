"""M2.1 dual-schema regressions: compact Gemini vision schema, strict local validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from jsonschema import Draft202012Validator

from tests.m2.helpers import generation_fields, png_bytes, tmp_loader, write_claim
from tests.m2.test_gemini_provider import MODEL, FakeClient, _provider, _response
from vericlaim.agents.prompts import (
    DOCUMENT_INSTRUCTIONS,
    DOCUMENT_OUTPUT_SCHEMA,
    VISION_OUTPUT_SCHEMA,
    VISION_TASK,
)
from vericlaim.agents.vision import VisionAgent, validate_vision_fields
from vericlaim.agents.vision_schema import (
    VISION_GENERATION_SCHEMA,
    VisionAdapterError,
    vision_generation_to_internal,
)
from vericlaim.agents.vocabulary import find_evidence
from vericlaim.core.enums import AgentStatus, ErrorCode
from vericlaim.core.evidence import application_evidence_issues
from vericlaim.core.jsonutil import canonical_json, sha256_hex
from vericlaim.evidence.internal import InternalEvidenceStore
from vericlaim.providers.base import ExtractionRequest, ProviderError
from vericlaim.providers.budget import BudgetedProvider
from vericlaim.providers.gemini import GeminiProvider
from vericlaim.trust.gate import TrustGate

# Canonical digest of the strict schema as committed in 6982560: it must not change.
STRICT_VISION_SCHEMA_SHA256 = "42d2abdee78087ad54cc872a910f3c8b9bc6039a0892a684fed4a76462c4fc82"
STRICT = Draft202012Validator(VISION_OUTPUT_SCHEMA)


def _walk(schema: dict[str, Any], path: str = "$") -> list[tuple[str, dict[str, Any]]]:
    nodes = [(path, schema)]
    for key, sub in schema.get("properties", {}).items():
        nodes += _walk(sub, f"{path}.{key}")
    if "items" in schema:
        nodes += _walk(schema["items"], f"{path}[]")
    return nodes


# --- schema shape -----------------------------------------------------------------------------


def test_generation_schema_is_compact() -> None:
    nodes = _walk(VISION_GENERATION_SCHEMA)
    forbidden = {
        "minItems",
        "maxItems",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "maxLength",
        "minLength",
        "pattern",
        "anyOf",
        "oneOf",
        "allOf",
        "$ref",
        "$defs",
        "additionalProperties",
    }
    assert [(p, sorted(set(n) & forbidden)) for p, n in nodes if set(n) & forbidden] == []
    for path, node in nodes:
        if "properties" in node:
            assert set(node["required"]) == set(node["properties"]), f"optional props at {path}"
        assert not isinstance(node.get("type"), list), f"union type at {path}"
        assert len(node.get("enum", [])) <= 8, f"large enum at {path}"
    assert sum(len(n.get("enum", [])) for _, n in nodes) == 21
    assert sum(1 for _, n in nodes if "properties" in n) == 2  # root + observation; bbox flat


def test_strict_internal_schema_is_unchanged() -> None:
    assert sha256_hex(canonical_json(VISION_OUTPUT_SCHEMA)) == STRICT_VISION_SCHEMA_SHA256
    enums = sum(len(n.get("enum", [])) for _, n in _walk(VISION_OUTPUT_SCHEMA))
    assert enums == 86


def test_document_schema_is_sent_unchanged() -> None:
    body = {
        "document_type": "unknown",
        "estimate_reference": None,
        "estimate_date": None,
        "repair_amount": None,
        "repair_parts": [],
        "repair_operations": [],
    }
    provider, client, _ = _provider(_response(json.dumps(body)))
    provider.extract(
        ExtractionRequest(
            request_id="req-doc",
            task="document_fields",
            modality="pdf",
            media_type="text/plain",
            output_schema=DOCUMENT_OUTPUT_SCHEMA,
            instructions=DOCUMENT_INSTRUCTIONS,
        ),
        b"text",
    )
    assert client.calls[0]["config"].response_json_schema == DOCUMENT_OUTPUT_SCHEMA


# --- adapter mapping --------------------------------------------------------------------------


def test_valid_response_maps_to_strict_and_semantic_contracts() -> None:
    internal = vision_generation_to_internal(generation_fields())
    assert list(STRICT.iter_errors(internal)) == []
    assert validate_vision_fields(internal) == []
    obs = {o["part"]: o for o in internal["observations"]}
    assert obs["left_front_door"]["bbox"] == {
        "x_min": 0.38,
        "y_min": 0.4,
        "x_max": 0.52,
        "y_max": 0.57,
    }
    assert "bbox" not in obs["left_rear_door"]
    assert obs["right_front_door"]["status"] == "region_not_visible"


def test_code_formatting_is_normalized_but_not_guessed() -> None:
    raw = generation_fields(view="Left Side", visible_parts=["Left-Front-Door", " left_rear_door"])
    raw["observations"] = [{**raw["observations"][0], "part": "LEFT FRONT DOOR"}]
    internal = vision_generation_to_internal(raw)
    assert internal["view"] == "left_side"
    assert internal["visible_parts"] == ["left_front_door", "left_rear_door"]
    assert internal["observations"][0]["part"] == "left_front_door"
    synonym = generation_fields(visible_parts=["portiere avant gauche"])
    assert list(STRICT.iter_errors(vision_generation_to_internal(synonym)))  # not mapped


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda r: r.pop("observations"), "missing observations"),
        (lambda r: r["observations"][0].pop("severity"), "missing severity"),
        (lambda r: r.update(extra=1), "unexpected extra"),
        (lambda r: r["observations"][0].update(notes="x"), "unexpected notes"),
        (lambda r: r["observations"][0].update(bbox=[0.1, 0.2, 0.3]), "expected [] or 4"),
        (lambda r: r["observations"][0].update(bbox={"x_min": 0}), "bbox: expected an array"),
        (lambda r: r.update(observations={}), "expected an array"),
        (lambda r: r["observations"][0].update(part=7), "part: expected a string"),
    ],
)
def test_incomplete_or_unknown_shapes_are_rejected(mutate: Any, fragment: str) -> None:
    raw = copy.deepcopy(generation_fields())
    mutate(raw)
    with pytest.raises(VisionAdapterError, match=fragment.replace("[", r"\[")):
        vision_generation_to_internal(raw)


# --- full provider path: generation schema -> adapter -> strict schema ------------------------


def _vision_request() -> ExtractionRequest:
    from vericlaim.agents.prompts import VISION_INSTRUCTIONS

    return ExtractionRequest(
        request_id="req-v",
        task=VISION_TASK,
        modality="image",
        media_type="image/png",
        output_schema=VISION_OUTPUT_SCHEMA,
        instructions=VISION_INSTRUCTIONS,
    )


def _expect_rejected(raw: dict[str, Any], fragment: str) -> None:
    provider, client, sleeps = _provider(_response(json.dumps(raw)), retries=3)
    with pytest.raises(ProviderError) as excinfo:
        provider.extract(_vision_request(), b"img")
    assert excinfo.value.error.code is ErrorCode.SCHEMA_INVALID
    assert fragment in excinfo.value.error.message
    assert len(client.calls) == 1  # invalid output is never retried
    assert sleeps == []


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (lambda o: o.update(damage_type="smashed"), "generation schema"),
        (lambda o: o.update(status="damaged"), "generation schema"),
        (lambda o: o.update(severity="catastrophic"), "generation schema"),
        (lambda o: o.update(confidence="high"), "generation schema"),
        (lambda o: o.update(confidence=1.4), "violates the schema"),
        (lambda o: o.update(bbox=[0.1, 0.2, 1.5, 0.4]), "violates the schema"),
        (lambda o: o.update(bbox=[-0.1, 0.2, 0.5, 0.4]), "violates the schema"),
        (lambda o: o.update(part="flux_capacitor"), "violates the schema"),
    ],
)
def test_invalid_values_are_rejected_after_generation(mutate: Any, fragment: str) -> None:
    raw = copy.deepcopy(generation_fields())
    mutate(raw["observations"][0])
    _expect_rejected(raw, fragment)


def test_invalid_view_and_visible_part_codes_rejected() -> None:
    _expect_rejected(generation_fields(view="bird_eye"), "violates the schema")
    _expect_rejected(generation_fields(visible_parts=["wing"]), "violates the schema")
    _expect_rejected(generation_fields(image_quality="excellent"), "generation schema")


def _agent_run(tmp_path: Path, raw: dict[str, Any] | Exception, *more: Any) -> Any:
    (tmp_path / "a.png").write_bytes(png_bytes())
    ctx = write_claim(tmp_path, attachments=["a.png"])
    outcome = raw if isinstance(raw, Exception) else _response(json.dumps(raw))
    gemini = GeminiProvider(
        api_key="AIza" + "T" * 35, model=MODEL, max_retries=0, client=FakeClient(outcome, *more)
    )
    return VisionAgent(ctx, tmp_loader(tmp_path), gemini).run_detailed(ctx.claim), gemini


@pytest.mark.usefixtures("no_network")
def test_end_to_end_live_shaped_response_becomes_valid_evidence(tmp_path: Path) -> None:
    run, gemini = _agent_run(tmp_path, generation_fields())
    assert run.result.status is AgentStatus.SUCCESS
    evidences = run.result.evidences
    assert all(application_evidence_issues(e) == [] for e in evidences)
    store = InternalEvidenceStore(claim_id="CLM-TEST-M2", evidences=evidences)
    assert TrustGate().validate_store(store).valid
    obs = {e.attributes["damage_part"]: e for e in find_evidence(evidences, "damage_observation")}
    assert obs["left_front_door"].attributes["bbox"]["estimated_by"] == "model"
    assert obs["left_rear_door"].attributes["bbox"] is None
    assert obs["right_front_door"].attributes["damage_presence"] is None
    for e in evidences:  # live-shaped evidence: not simulated, real provider metadata
        assert e.attributes["provenance"]["simulated"] is False
        assert e.attributes["provenance"]["provider"] == "gemini"
        assert e.attributes["provenance"]["model"] == MODEL
        assert e.attributes["observation_method"] == "ai_vision"
        assert not e.claim.startswith("[SIMULATED]")
    assert gemini.call_records[0].outcome == "success"


def test_unknown_and_unobservable_are_preserved(tmp_path: Path) -> None:
    raw = generation_fields(
        image_quality="poor",
        quality_issues=["blurry"],
        visible_parts=["front_bumper"],
        observations=[
            {
                "part": "front_bumper",
                "status": "inconclusive",
                "damage_type": "unknown",
                "severity": "unknown",
                "confidence": 0.3,
                "bbox": [0.2, 0.5, 0.8, 0.9],
            },
            {
                "part": "rear_bumper",
                "status": "region_not_visible",
                "damage_type": "unknown",
                "severity": "unknown",
                "confidence": 0.9,
                "bbox": [],
            },
        ],
    )
    run, _ = _agent_run(tmp_path, raw)
    obs = {
        e.attributes["damage_part"]: e.attributes
        for e in find_evidence(run.result.evidences, "damage_observation")
    }
    assert obs["front_bumper"]["observation_status"] == "inconclusive"
    assert obs["front_bumper"]["damage_severity"] == "unknown"
    assert obs["front_bumper"]["quality"] == "unobservable"
    assert obs["rear_bumper"]["observation_status"] == "region_not_visible"
    assert obs["rear_bumper"]["damage_presence"] is None
    quality = find_evidence(run.result.evidences, "image_quality")[0].attributes
    assert quality["quality"] == "low_quality"


def test_semantic_violations_reject_the_whole_image(tmp_path: Path) -> None:
    raw = generation_fields()
    raw["observations"][0]["bbox"] = [0.6, 0.4, 0.5, 0.5]  # x_min > x_max
    run, _ = _agent_run(tmp_path, raw)
    assert run.result.status is AgentStatus.FAILED
    assert run.result.evidences == ()
    assert "not a valid rectangle" in run.result.errors[0].message
    assert run.gaps[0].kind == "not_observed"


def test_schema_invalid_output_produces_no_evidence(tmp_path: Path) -> None:
    raw = generation_fields()
    del raw["observations"][2]["confidence"]
    run, _ = _agent_run(tmp_path, raw)
    assert run.result.evidences == ()
    assert run.result.errors[0].code is ErrorCode.SCHEMA_INVALID


def test_mock_provider_keeps_using_the_strict_contract(tmp_path: Path) -> None:
    from tests.m2.helpers import vision_fields
    from vericlaim.providers.mock import MockProvider, MockResponse

    mock = MockProvider({VISION_TASK: MockResponse(generation_fields())})  # compact shape
    (tmp_path / "a.png").write_bytes(png_bytes())
    ctx = write_claim(tmp_path, attachments=["a.png"])
    run = VisionAgent(ctx, tmp_loader(tmp_path), mock).run_detailed(ctx.claim)
    assert run.result.errors[0].code is ErrorCode.SCHEMA_INVALID  # strict schema enforced
    strict = MockProvider({VISION_TASK: MockResponse(vision_fields())})
    assert (
        VisionAgent(ctx, tmp_loader(tmp_path), strict).run(ctx.claim).status is AgentStatus.SUCCESS
    )


def test_budget_accounting_is_preserved_with_the_adapter() -> None:
    ok = _response(json.dumps(generation_fields()))
    bad = _response(json.dumps(generation_fields(view="bird_eye")))
    provider, client, _ = _provider(httpx2.ReadTimeout("t"), ok, bad, ok, retries=1)
    budget = BudgetedProvider(provider, max_attempts=4)
    budget.extract(_vision_request(), b"img")  # timeout + success = 2 attempts
    with pytest.raises(ProviderError):
        budget.extract(_vision_request(), b"img")  # invalid output, not retried = 1
    assert budget.used_attempts == 3 == len(client.calls)
    with pytest.raises(ProviderError) as excinfo:
        budget.extract(_vision_request(), b"img")  # would need up to 2, only 1 left
    assert "not sent" in excinfo.value.error.message
    assert len(client.calls) == 3


@pytest.mark.usefixtures("no_network")
def test_smoke_script_vision_only_sends_exactly_one_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.util

    from vericlaim.core.config import Settings

    path = Path(__file__).resolve().parents[2] / "scripts" / "m2_live_smoke.py"
    spec = importlib.util.spec_from_file_location("m2_live_smoke", path)
    assert spec is not None
    assert spec.loader is not None
    smoke = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(smoke)
    client = FakeClient(_response(json.dumps(generation_fields())))
    fake_key = "AIza" + "Q" * 35
    settings = Settings(
        _env_file=None, gemini_api_key=fake_key, gemini_model=MODEL, ai_max_retries=0
    )  # type: ignore[call-arg]
    monkeypatch.setattr(smoke, "load_settings", lambda: settings)
    real = GeminiProvider.from_settings
    monkeypatch.setattr(smoke.GeminiProvider, "from_settings", lambda s: real(s, client=client))
    code = smoke.main(["--i-confirm-free-tier-and-synthetic-data", "--only", "vision"])
    out = capsys.readouterr().out
    assert code == 0
    assert len(client.calls) == 1
    assert client.calls[0]["config"].response_json_schema == VISION_GENERATION_SCHEMA
    assert "at most 1 outbound attempt(s)" in out
    assert "outbound attempts: 1/1" in out
    assert "semantic_problems=[]" in out
    assert "LIVE GEMINI VERIFIED" in out
    assert fake_key not in out


def test_live_vision_evidence_records_both_schema_versions(tmp_path: Path) -> None:
    run, _ = _agent_run(tmp_path, generation_fields())
    assert run.result.evidences
    for evidence in run.result.evidences:
        assert evidence.attributes["generation_schema_version"] == "vision-gen-v1"
        assert evidence.attributes["schema_version"] == "vision-schema-v1"


def test_mock_and_document_paths_record_no_generation_schema(tmp_path: Path) -> None:
    from tests.m2.helpers import vision_fields
    from vericlaim.providers.mock import MockProvider, MockResponse

    (tmp_path / "a.png").write_bytes(png_bytes())
    ctx = write_claim(tmp_path, attachments=["a.png"])
    mock = MockProvider({VISION_TASK: MockResponse(vision_fields())})
    evidences = VisionAgent(ctx, tmp_loader(tmp_path), mock).run(ctx.claim).evidences
    assert evidences
    assert all("generation_schema_version" not in e.attributes for e in evidences)
    assert all(e.attributes["schema_version"] == "vision-schema-v1" for e in evidences)
    gemini = GeminiProvider(api_key="AIza" + "U" * 35, model=MODEL)
    assert gemini.generation_schema_version(VISION_TASK) == "vision-gen-v1"
    assert gemini.generation_schema_version("document_fields") is None


def test_budget_wrapper_exposes_the_generation_schema_version(tmp_path: Path) -> None:
    (tmp_path / "a.png").write_bytes(png_bytes())
    ctx = write_claim(tmp_path, attachments=["a.png"])
    gemini = GeminiProvider(
        api_key="AIza" + "V" * 35,
        model=MODEL,
        max_retries=0,
        client=FakeClient(_response(json.dumps(generation_fields()))),
    )
    budget = BudgetedProvider(gemini, max_attempts=1)
    assert budget.generation_schema_version(VISION_TASK) == "vision-gen-v1"
    evidences = VisionAgent(ctx, tmp_loader(tmp_path), budget).run(ctx.claim).evidences
    assert {e.attributes["generation_schema_version"] for e in evidences} == {"vision-gen-v1"}
    assert budget.used_attempts == 1
