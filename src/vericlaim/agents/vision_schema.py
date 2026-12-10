"""Provider-facing (generation) Vision schema and its adapter to the strict schema.

Dual-schema design (M2.1 patch):

* ``VISION_OUTPUT_SCHEMA`` (``prompts.py``, version ``vision-schema-v1``) stays the
  **strict internal contract**. ``ExtractionRequest.output_schema`` carries it, and
  ``MockProvider`` and the fixtures keep using it.
* ``VISION_GENERATION_SCHEMA`` (``vision-gen-v1``) is what is sent to Gemini for
  constrained decoding. It is shallow and has no optional properties, no
  ``minItems``/``maxItems``, no numeric bounds and no large enums. Rules removed from
  the grammar move into descriptions and are enforced locally afterwards.
* :func:`vision_generation_to_internal` maps a generation response to the strict
  shape **explicitly**. It refuses unknown or missing keys and malformed boxes, and
  fills in nothing. Its output is then validated against the strict schema, the
  semantic checks (``validate_vision_fields``) and the evidence contracts, exactly
  as before.

Gemini API guidance followed: "Simplifying complex schemas"
(https://ai.google.dev/gemini-api/docs/structured-output).
"""

from __future__ import annotations

import re
from typing import Any

from vericlaim.agents.vocabulary import (
    CANONICAL_PARTS,
    DAMAGE_TYPES,
    IMAGE_QUALITIES,
    IMAGE_VIEWS,
    SEVERITIES,
    ObservationStatus,
)

VISION_GENERATION_SCHEMA_VERSION = "vision-gen-v1"

_PARTS = ", ".join(CANONICAL_PARTS)
_TOP_KEYS = (
    "image_quality",
    "quality_issues",
    "vehicle_visible",
    "view",
    "visible_parts",
    "observations",
)
_OBS_KEYS = ("part", "status", "damage_type", "severity", "confidence", "bbox")
_BBOX_KEYS = ("x_min", "y_min", "x_max", "y_max")

VISION_GENERATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "image_quality": {"type": "string", "enum": list(IMAGE_QUALITIES)},
        "quality_issues": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Short reasons if quality is poor or unusable, else [].",
        },
        "vehicle_visible": {"type": "boolean"},
        "view": {"type": "string", "description": f"One of: {', '.join(IMAGE_VIEWS)}."},
        "visible_parts": {
            "type": "array",
            "items": {"type": "string"},
            "description": f"Vehicle parts actually visible. Codes: {_PARTS}.",
        },
        "observations": {
            "type": "array",
            "description": "One entry per relevant part (at most 20).",
            "items": {
                "type": "object",
                "properties": {
                    "part": {"type": "string", "description": "A part code (see visible_parts)."},
                    "status": {"type": "string", "enum": [s.value for s in ObservationStatus]},
                    "damage_type": {"type": "string", "enum": list(DAMAGE_TYPES)},
                    "severity": {"type": "string", "enum": list(SEVERITIES)},
                    "confidence": {"type": "number", "description": "Your estimate, 0 to 1."},
                    "bbox": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "[] if unknown, else [x_min, y_min, x_max, y_max] "
                        "normalized 0-1 with min < max. Only for damage_visible or "
                        "inconclusive.",
                    },
                },
                "required": list(_OBS_KEYS),
            },
        },
    },
    "required": list(_TOP_KEYS),
}


class VisionAdapterError(ValueError):
    """A generation response cannot be mapped to the strict internal shape."""


def _code(value: Any, where: str) -> str:
    """Explicit formatting normalization of a code string: trim, lowercase, and
    turn spaces/hyphens into underscores. No synonym mapping is attempted."""
    if not isinstance(value, str):
        raise VisionAdapterError(f"{where}: expected a string")
    return re.sub(r"[\s-]+", "_", value.strip().lower())


def _exact_keys(obj: Any, keys: tuple[str, ...], where: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise VisionAdapterError(f"{where}: expected an object")
    missing = [k for k in keys if k not in obj]
    extra = sorted(set(obj) - set(keys))
    if missing:
        raise VisionAdapterError(f"{where}: missing {', '.join(missing)}")
    if extra:
        raise VisionAdapterError(f"{where}: unexpected {', '.join(extra)}")
    return obj


def vision_generation_to_internal(raw: Any) -> dict[str, Any]:
    """Map a ``vision-gen-v1`` response to the strict ``vision-schema-v1`` shape."""
    top = _exact_keys(raw, _TOP_KEYS, "$")
    for key in ("quality_issues", "visible_parts", "observations"):
        if not isinstance(top[key], list):
            raise VisionAdapterError(f"$.{key}: expected an array")
    observations = []
    for index, item in enumerate(top["observations"]):
        where = f"$.observations[{index}]"
        obs = _exact_keys(item, _OBS_KEYS, where)
        mapped: dict[str, Any] = {
            "part": _code(obs["part"], f"{where}.part"),
            "status": obs["status"],
            "damage_type": obs["damage_type"],
            "severity": obs["severity"],
            "confidence": obs["confidence"],
        }
        box = obs["bbox"]
        if not isinstance(box, list):
            raise VisionAdapterError(f"{where}.bbox: expected an array")
        if len(box) == 4:
            mapped["bbox"] = dict(zip(_BBOX_KEYS, box, strict=True))
        elif box:
            raise VisionAdapterError(f"{where}.bbox: expected [] or 4 numbers, got {len(box)}")
        observations.append(mapped)
    return {
        "image_quality": top["image_quality"],
        "quality_issues": list(top["quality_issues"]),
        "vehicle_visible": top["vehicle_visible"],
        "view": _code(top["view"], "$.view"),
        "visible_parts": [
            _code(p, f"$.visible_parts[{i}]") for i, p in enumerate(top["visible_parts"])
        ],
        "observations": observations,
    }
