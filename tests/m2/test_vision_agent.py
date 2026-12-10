from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from tests.m2.helpers import (
    DATA,
    jpeg_bytes,
    official_contexts,
    official_loader,
    png_bytes,
    tmp_loader,
    vision_fields,
    write_claim,
)
from vericlaim.agents.prompts import VISION_INSTRUCTIONS, VISION_TASK
from vericlaim.agents.vision import VisionAgent, validate_vision_fields
from vericlaim.agents.vocabulary import evidence_value, find_evidence
from vericlaim.core.enums import AgentStatus, ErrorCode
from vericlaim.core.evidence import application_evidence_issues
from vericlaim.ingestion.attachments import AttachmentLimits, FileKind, LoadedAttachment
from vericlaim.ingestion.images import ImageProcessingError, prepare_image, sanitize_svg
from vericlaim.providers.mock import MockFailure, MockProvider, MockResponse

LIMITS = AttachmentLimits()


class RecordingProvider(MockProvider):
    def __init__(self, fields: dict[str, Any]) -> None:
        super().__init__({VISION_TASK: MockResponse(fields)})
        self.seen: list[tuple[Any, bytes]] = []

    def extract(self, request: Any, content: bytes) -> Any:
        self.seen.append((request, content))
        return super().extract(request, content)


def _loaded(kind: FileKind, data: bytes, media: str) -> LoadedAttachment:
    return LoadedAttachment(
        attachment_id="att-1",
        source_ref="x",
        display_path="x",
        kind=kind,
        media_type=media,
        data=data,
        sha256="0" * 64,
    )


def _image_claim(tmp_path: Path, files: dict[str, bytes]) -> Any:
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    return write_claim(tmp_path, attachments=list(files))


# --- preprocessing --------------------------------------------------------------------------


def test_png_and_jpeg_are_decoded_and_bounded() -> None:
    big = prepare_image(_loaded(FileKind.PNG, png_bytes((4000, 2000)), "image/png"), LIMITS)
    assert (big.width, big.height) == (1600, 800)
    assert any(step.startswith("resized:4000x2000->1600x800") for step in big.steps)
    rotated = prepare_image(
        _loaded(FileKind.JPEG, jpeg_bytes((300, 200), orientation=6), "image/jpeg"), LIMITS
    )
    assert (rotated.width, rotated.height) == (200, 300)
    assert "exif_orientation_6_applied" in rotated.steps
    assert rotated.media_type == "image/jpeg"
    rgba = prepare_image(_loaded(FileKind.PNG, png_bytes(mode="RGBA"), "image/png"), LIMITS)
    assert "mode_RGBA_to_RGB" in rgba.steps
    assert rgba.synthetic_rendering is False


def _png_with_header_size(width: int, height: int) -> bytes:
    data = bytearray(png_bytes((8, 8)))
    ihdr = struct.pack(">II", width, height) + bytes(data[24:29])
    data[16:29] = ihdr
    data[29:33] = struct.pack(">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF)
    return bytes(data)


@pytest.mark.parametrize("size", [(8000, 8000), (60000, 60000)])
def test_decompression_bombs_are_rejected_before_decoding(size: tuple[int, int]) -> None:
    with pytest.raises(ImageProcessingError, match=r"pixel budget|decompression-bomb"):
        prepare_image(_loaded(FileKind.PNG, _png_with_header_size(*size), "image/png"), LIMITS)


def test_malformed_and_tiny_images() -> None:
    with pytest.raises(ImageProcessingError) as excinfo:
        prepare_image(_loaded(FileKind.PNG, b"\x89PNG\r\n\x1a\ntruncated", "image/png"), LIMITS)
    assert excinfo.value.code is ErrorCode.EXTRACTION_FAILED
    with pytest.raises(ImageProcessingError) as excinfo:
        prepare_image(_loaded(FileKind.PNG, png_bytes((10, 10)), "image/png"), LIMITS)
    assert excinfo.value.code is ErrorCode.LOW_QUALITY


def test_official_svg_is_rasterized_with_text_labels_removed() -> None:
    raw = (DATA / "sample-claim" / "damage-left-side.svg").read_bytes()
    prepared = prepare_image(_loaded(FileKind.SVG, raw, "image/svg+xml"), LIMITS)
    assert prepared.media_type == "image/png"
    assert (prepared.width, prepared.height) == (1200, 700)
    assert prepared.synthetic_rendering is True
    assert "svg_text_removed:4" in prepared.steps  # title, desc and two <text> labels
    assert Image.open(io.BytesIO(prepared.data)).format == "PNG"
    safe, _ = sanitize_svg(raw, LIMITS)
    assert b"DOMMAGE" not in safe
    assert b"portiere" not in safe
    assert b"#dc4b4b" in safe  # the drawn damage region is preserved
    kept, _ = sanitize_svg(raw, LIMITS, strip_text=False)
    assert b"DOMMAGE" in kept


SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="100" height="100">{}</svg>'
)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("<script>alert(1)</script>", "forbidden element <script>"),
        ('<image href="https://example.invalid/x.png" width="10" height="10"/>', "external"),
        ('<image xlink:href="file:///etc/passwd" width="10" height="10"/>', "external"),
        ('<rect width="10" height="10" onclick="x()"/>', "event handler"),
        ("<foreignObject><p>x</p></foreignObject>", "forbidden element <foreignobject>"),
        ('<rect style="fill:url(https://example.invalid/p)" width="1" height="1"/>', "external"),
        ("<style>@import url(https://example.invalid/a.css);</style>", "@import"),
        ('<a href="javascript:alert(1)"><rect width="1" height="1"/></a>', "external"),
    ],
)
def test_active_or_external_svg_content_is_rejected(body: str, message: str) -> None:
    with pytest.raises(ImageProcessingError, match=message):
        sanitize_svg(SVG.format(body).encode(), LIMITS)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b'<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>', "DOCTYPE"),
        (b"<svg><rect></svg>", "malformed SVG"),
        (b"<html><body/></html>", "not <svg>"),
        (
            SVG.format('<rect width="1" height="1"/>')
            .replace('width="100"', 'width="50000"')
            .encode(),
            "exceeds the limit",
        ),
    ],
)
def test_malformed_or_oversized_svg_is_rejected(data: bytes, message: str) -> None:
    with pytest.raises(ImageProcessingError, match=message):
        prepare_image(_loaded(FileKind.SVG, data, "image/svg+xml"), LIMITS)


def test_local_fragment_references_are_allowed() -> None:
    body = '<defs><linearGradient id="g"/></defs><rect fill="url(#g)" width="5" height="5"/>'
    safe, steps = sanitize_svg(SVG.format(body).encode(), LIMITS)
    assert steps[0] == "svg_validated"
    assert b"url(#g)" in safe


@pytest.mark.parametrize(
    ("body", "message"),
    [
        # local files, by relative path, file URI or Windows path
        ('<image href="secret.png" width="10" height="10"/>', "external or embedded"),
        ('<use href="other.svg#shape"/>', "external or embedded"),
        ('<image href="C:\\secret.png" width="1" height="1"/>', "external or embedded"),
        ('<rect fill="url(secret.png)" width="1" height="1"/>', "external or embedded"),
        (
            '<rect style="fill: url( \'file:///etc/passwd\' )" width="1" height="1"/>',
            "external or embedded",
        ),
        # embedded content bypassing raster limits
        (
            '<image href="data:image/png;base64,iVBORw0KGgo=" width="1" height="1"/>',
            "external or embedded",
        ),
        # CSS tricks
        (
            '<rect style="fill:u\\72l(https://example.invalid/x)" width="1" height="1"/>',
            "CSS escapes",
        ),
        (
            "<style>@font-face{font-family:x;src:url(https://example.invalid/f.woff)}</style>",
            "at-rules",
        ),
        ("<style>rect{fill:url(local.png)}</style>", "external or embedded"),
        ('<rect style="background:image-set(\'a.png\' 1x)" width="1" height="1"/>', "image-set"),
        ("<style><![CDATA[@import 'https://example.invalid/a.css';]]></style>", "at-rules"),
        # inclusion mechanisms
        (
            '<include xmlns="http://www.w3.org/2001/XInclude" href="secret.svg"/>',
            "forbidden element <include>",
        ),
        ('<link href="https://example.invalid/a.css"/>', "forbidden element <link>"),
    ],
)
def test_svg_cannot_reference_local_or_remote_resources(body: str, message: str) -> None:
    with pytest.raises(ImageProcessingError, match=message):
        sanitize_svg(SVG.format(body).encode(), LIMITS)


def test_svg_next_to_a_real_local_file_is_still_rejected(tmp_path: Path) -> None:
    (tmp_path / "secret.png").write_bytes(png_bytes())
    (tmp_path / "drawing.svg").write_text(
        SVG.format('<image href="secret.png" width="100" height="100"/>'), encoding="utf-8"
    )
    ctx = write_claim(tmp_path, attachments=["drawing.svg"])
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(vision_fields())).run_detailed(
        ctx.claim
    )
    assert run.result.evidences == ()
    assert run.result.errors[0].code is ErrorCode.INVALID_INPUT
    assert "external or embedded" in run.result.errors[0].message


@pytest.mark.usefixtures("no_network")
def test_official_svgs_render_with_network_blocked() -> None:
    for path in sorted((DATA / "sample-claim").glob("*.svg")):
        prepared = prepare_image(_loaded(FileKind.SVG, path.read_bytes(), "image/svg+xml"), LIMITS)
        assert prepared.media_type == "image/png"


# --- semantic validation of provider output --------------------------------------------------


def test_valid_vision_fields_pass() -> None:
    assert validate_vision_fields(vision_fields()) == []


@pytest.mark.parametrize(
    ("mutate", "fragment"),
    [
        (
            lambda o: o[0].update(bbox={"x_min": 0.6, "y_min": 0.4, "x_max": 0.5, "y_max": 0.5}),
            "not a valid rectangle",
        ),
        (
            lambda o: o[1].update(bbox={"x_min": 0.1, "y_min": 0.1, "x_max": 0.2, "y_max": 0.2}),
            "bbox only allowed",
        ),
        (lambda o: o[0].update(severity="none"), "requires a damage type and severity"),
        (lambda o: o[1].update(damage_type="dent"), "requires damage_type and severity 'none'"),
        (lambda o: o[2].update(severity="severe"), "cannot state a damage type or severity"),
        (
            lambda o: o.append(
                {
                    "part": "hood",
                    "status": "damage_visible",
                    "damage_type": "dent",
                    "severity": "minor",
                }
            ),
            "part not listed as visible",
        ),
        (lambda o: o.append(dict(o[0])), "duplicate observation"),
    ],
)
def test_inconsistent_vision_fields_are_rejected(mutate: Any, fragment: str) -> None:
    fields = vision_fields()
    mutate(fields["observations"])
    assert any(fragment in p for p in validate_vision_fields(fields))


def test_unusable_image_cannot_conclude() -> None:
    fields = vision_fields(image_quality="unusable")
    assert any("unusable image" in p for p in validate_vision_fields(fields))


# --- agent behaviour ------------------------------------------------------------------------


def test_vision_evidence_with_grounding_and_distinct_statuses(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"side.png": png_bytes()})
    provider = RecordingProvider(vision_fields())
    run = VisionAgent(ctx, tmp_loader(tmp_path), provider).run_detailed(ctx.claim)
    assert run.result.status is AgentStatus.SUCCESS
    evidences = run.result.evidences
    by_status = {
        e.attributes["observation_status"]: e
        for e in find_evidence(evidences, "damage_observation")
    }
    damaged = by_status["damage_visible"]
    assert damaged.evidence_id == "ev-image-att-1-obs-left-front-door"
    assert damaged.attributes["damage_presence"] is True
    assert (damaged.attributes["damage_type"], damaged.attributes["damage_severity"]) == (
        "dent",
        "moderate",
    )
    assert damaged.attributes["bbox"]["estimated_by"] == "model"
    assert damaged.confidence == 0.9  # model said 0.95: capped, not calibrated
    assert damaged.source_ref == "side.png#region=left_front_door"
    assert damaged.attributes["original_ref"] == "side.png"
    assert damaged.attributes["preprocessing"]["model_input_media_type"] == "image/png"
    assert by_status["no_damage_visible"].attributes["damage_presence"] is False
    not_visible = by_status["region_not_visible"]
    assert not_visible.attributes["damage_presence"] is None
    assert not_visible.attributes["quality"] == "unobservable"
    assert not_visible.attributes["bbox"] is None
    assert not_visible.attributes["localization_status"] == "not_provided"
    assert evidence_value(find_evidence(evidences, "visible_parts")[0]) == (
        "left_front_door",
        "left_front_wheel",
        "left_rear_door",
    )
    assert all(e.claim.startswith("[SIMULATED]") for e in evidences)
    assert all(e.attributes["provenance"]["simulated"] is True for e in evidences)
    assert all(application_evidence_issues(e) == [] for e in evidences)
    request, content = provider.seen[0]
    assert request.instructions == VISION_INSTRUCTIONS
    assert content.startswith(b"\x89PNG")


def test_multiple_images_do_not_overwrite_each_other(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"a.png": png_bytes(), "b.jpg": jpeg_bytes()})
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(vision_fields())).run_detailed(
        ctx.claim
    )
    ids = [e.evidence_id for e in run.result.evidences]
    assert len(ids) == len(set(ids)) == 10
    assert {e.attributes["attachment_id"] for e in run.result.evidences} == {"att-1", "att-2"}


def test_poor_quality_and_unknown_severity(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"blurry.png": png_bytes()})
    fields = vision_fields(
        image_quality="poor",
        quality_issues=["motion blur"],
        visible_parts=["front_bumper"],
        observations=[
            {
                "part": "front_bumper",
                "status": "inconclusive",
                "damage_type": "unknown",
                "severity": "unknown",
            }
        ],
    )
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(fields)).run_detailed(ctx.claim)
    quality = find_evidence(run.result.evidences, "image_quality")[0]
    assert quality.attributes["quality"] == "low_quality"
    assert "motion blur" in quality.attributes["quality_reasons"]
    obs = find_evidence(run.result.evidences, "damage_observation")[0]
    assert obs.attributes["damage_severity"] == "unknown"
    assert obs.attributes["damage_presence"] is None


def test_unusable_image_reports_low_quality(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"dark.png": png_bytes()})
    fields = vision_fields(
        image_quality="unusable", vehicle_visible=False, visible_parts=[], observations=[]
    )
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(fields)).run_detailed(ctx.claim)
    assert run.result.status is AgentStatus.PARTIAL
    assert run.result.errors[0].code is ErrorCode.LOW_QUALITY
    parts = find_evidence(run.result.evidences, "visible_parts")[0]
    assert parts.attributes["quality"] == "unobservable"


def test_invalid_provider_output_produces_no_evidence(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"a.png": png_bytes()})
    fields = vision_fields()
    fields["observations"][0]["bbox"] = {"x_min": 0.9, "y_min": 0.1, "x_max": 0.2, "y_max": 0.5}
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(fields)).run_detailed(ctx.claim)
    assert run.result.status is AgentStatus.FAILED
    assert run.result.evidences == ()
    assert run.result.errors[0].code is ErrorCode.SCHEMA_INVALID
    assert run.gaps[0].kind == "not_observed"


def test_provider_failure_and_no_provider(tmp_path: Path) -> None:
    ctx = _image_claim(tmp_path, {"a.png": png_bytes()})
    failing = MockProvider(failures={VISION_TASK: MockFailure(ErrorCode.PROVIDER_UNAVAILABLE)})
    run = VisionAgent(ctx, tmp_loader(tmp_path), failing).run_detailed(ctx.claim)
    assert run.result.status is AgentStatus.FAILED
    assert run.result.errors[0].attachment_id == "att-1"
    offline = VisionAgent(ctx, tmp_loader(tmp_path)).run_detailed(ctx.claim)
    assert offline.result.status is AgentStatus.FAILED
    assert offline.result.evidences == ()
    assert "no image analysis provider" in offline.result.errors[0].message
    assert offline.provider_calls == ()


def test_offline_mode_still_validates_official_svgs() -> None:
    ctx = official_contexts()["CLM-DEMO-001"]
    run = VisionAgent(ctx, official_loader()).run_detailed(ctx.claim)
    assert {e.code for e in run.result.errors} == {ErrorCode.PROVIDER_UNAVAILABLE}
    assert len(run.gaps) == 3


def test_missing_and_malformed_images(tmp_path: Path) -> None:
    (tmp_path / "broken.svg").write_text("<svg><rect></svg>", encoding="utf-8")
    ctx = write_claim(tmp_path, attachments=["absent.png", "broken.svg"])
    run = VisionAgent(ctx, tmp_loader(tmp_path), RecordingProvider(vision_fields())).run_detailed(
        ctx.claim
    )
    codes = [(e.attachment_id, e.code) for e in run.result.errors]
    assert codes == [
        ("att-1", ErrorCode.MISSING_ATTACHMENT),
        ("att-2", ErrorCode.EXTRACTION_FAILED),
    ]
    assert run.result.evidences == ()


def test_claim_without_images_is_skipped() -> None:
    ctx = official_contexts()["CLM-SYN-004"]
    result = VisionAgent(ctx, official_loader()).run(ctx.claim)
    assert result.status is AgentStatus.SKIPPED
