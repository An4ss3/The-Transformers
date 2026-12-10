"""M2 test helpers: genuine synthetic files generated at test time (never official data)."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image

from vericlaim.ingestion.attachments import AttachmentLoader
from vericlaim.ingestion.models import ClaimContext
from vericlaim.ingestion.normalizer import (
    PolicyRegister,
    load_policy_register,
    normalize_claim_file,
)

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"
SAMPLE_CLAIM = DATA / "sample-claim" / "claim.json"
SYNTHETIC_CLAIMS = DATA / "synthetic-dataset" / "claims.json"
POLICIES = DATA / "synthetic-dataset" / "policies.json"


def policy_register() -> PolicyRegister:
    return load_policy_register(POLICIES, display_root=REPO)


def official_loader() -> AttachmentLoader:
    return AttachmentLoader([DATA], display_root=REPO)


def official_contexts() -> dict[str, ClaimContext]:
    register = policy_register()
    contexts: dict[str, ClaimContext] = {}
    for path in (SAMPLE_CLAIM, SYNTHETIC_CLAIMS):
        result = normalize_claim_file(path, policies=register, display_root=REPO)
        assert result.failures == ()
        contexts.update({c.claim.claim_id: c for c in result.contexts})
    return contexts


def text_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        page.insert_text((72, 72), text, fontsize=11)
    data = doc.tobytes()
    doc.close()
    return data


def scanned_pdf() -> bytes:
    """A PDF whose only content is an embedded image (no text layer)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(72, 72, 372, 272), stream=png_bytes((300, 200)))
    data = doc.tobytes()
    doc.close()
    return data


def png_bytes(
    size: tuple[int, int] = (320, 200),
    color: tuple[int, int, int] = (200, 30, 30),
    mode: str = "RGB",
) -> bytes:
    buffer = io.BytesIO()
    Image.new(mode, size, color if mode == "RGB" else (*color, 255)).save(buffer, format="PNG")
    return buffer.getvalue()


def jpeg_bytes(size: tuple[int, int] = (320, 200), orientation: int | None = None) -> bytes:
    image = Image.new("RGB", size, (40, 90, 160))
    buffer = io.BytesIO()
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        image.save(buffer, format="JPEG", exif=exif)
    else:
        image.save(buffer, format="JPEG")
    return buffer.getvalue()


def write_claim(
    tmp: Path,
    *,
    attachments: list[Any],
    record: dict[str, Any] | None = None,
    policies: PolicyRegister | None = None,
) -> ClaimContext:
    """Write a synthetic-format claim into ``tmp`` and normalize it (root = ``tmp``)."""
    data = {
        "claim_id": "CLM-TEST-M2",
        "policy_id": "POL-SYN-AUTO-001",
        "incident": {
            "date": "2026-11-17",
            "type": "collision",
            "description": "Lateral impact while parking.",
        },
        "estimated_amount_eur": 1850,
        "attachments": attachments,
        "reported_by": "policyholder",
    }
    data.update(record or {})
    path = tmp / "claim.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    result = normalize_claim_file(path, policies=policies, display_root=tmp)
    assert result.failures == (), result.failures
    return result.contexts[0]


def tmp_loader(tmp: Path, **kwargs: Any) -> AttachmentLoader:
    return AttachmentLoader([tmp], display_root=tmp, **kwargs)


def vision_fields(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "image_quality": "good",
        "vehicle_visible": True,
        "view": "left_side",
        "visible_parts": ["left_front_door", "left_rear_door", "left_front_wheel"],
        "observations": [
            {
                "part": "left_front_door",
                "status": "damage_visible",
                "damage_type": "dent",
                "severity": "moderate",
                "confidence": 0.95,
                "bbox": {"x_min": 0.38, "y_min": 0.4, "x_max": 0.52, "y_max": 0.57},
            },
            {
                "part": "left_rear_door",
                "status": "no_damage_visible",
                "damage_type": "none",
                "severity": "none",
            },
            {
                "part": "right_front_door",
                "status": "region_not_visible",
                "damage_type": "unknown",
                "severity": "unknown",
            },
        ],
    }
    data.update(overrides)
    return data


def generation_fields(**overrides: Any) -> dict[str, Any]:
    """``vision_fields()`` expressed in the provider-facing ``vision-gen-v1`` shape."""
    data: dict[str, Any] = {
        "image_quality": "good",
        "quality_issues": [],
        "vehicle_visible": True,
        "view": "left_side",
        "visible_parts": ["left_front_door", "left_rear_door", "left_front_wheel"],
        "observations": [
            {
                "part": "left_front_door",
                "status": "damage_visible",
                "damage_type": "dent",
                "severity": "moderate",
                "confidence": 0.95,
                "bbox": [0.38, 0.4, 0.52, 0.57],
            },
            {
                "part": "left_rear_door",
                "status": "no_damage_visible",
                "damage_type": "none",
                "severity": "none",
                "confidence": 0.8,
                "bbox": [],
            },
            {
                "part": "right_front_door",
                "status": "region_not_visible",
                "damage_type": "unknown",
                "severity": "unknown",
                "confidence": 0.5,
                "bbox": [],
            },
        ],
    }
    data.update(overrides)
    return data
