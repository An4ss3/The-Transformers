"""Automotive part hierarchy for Hierarchical Evidence Matching (VIS-001).

Every canonical M2 part maps to ``(family, zone, side, position)``:

* family: door, fender, bumper, headlight, taillight, mirror, wheel, hood, trunk,
  roof, glass, grille;
* zone: ``front``, ``rear``, ``side`` (both flanks), ``top``;
* side: ``left``, ``right`` or ``center``;
* position: ``front``, ``rear`` or ``none`` (along the vehicle axis, for side parts).

Matching levels, from strongest to weakest:
``exact`` > ``orientation`` (same family and zone, side and/or position differ) >
``zone`` (same zone and side, different family) > ``cross_zone``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class PartInfo:
    family: str
    zone: str
    side: str
    position: str


def _side_parts() -> dict[str, PartInfo]:
    table: dict[str, PartInfo] = {}
    for side in ("left", "right"):
        for pos in ("front", "rear"):
            for family in ("door", "fender", "wheel"):
                table[f"{side}_{pos}_{family}"] = PartInfo(family, "side", side, pos)
        table[f"{side}_mirror"] = PartInfo("mirror", "side", side, "front")
        table[f"{side}_headlight"] = PartInfo("headlight", "front", side, "none")
        table[f"{side}_taillight"] = PartInfo("taillight", "rear", side, "none")
    return table


PART_HIERARCHY: dict[str, PartInfo] = {
    "front_bumper": PartInfo("bumper", "front", "center", "none"),
    "rear_bumper": PartInfo("bumper", "rear", "center", "none"),
    "hood": PartInfo("hood", "front", "center", "none"),
    "grille": PartInfo("grille", "front", "center", "none"),
    "windshield": PartInfo("glass", "front", "center", "none"),
    "trunk": PartInfo("trunk", "rear", "center", "none"),
    "rear_window": PartInfo("glass", "rear", "center", "none"),
    "roof": PartInfo("roof", "top", "center", "none"),
    **_side_parts(),
}

ZONE_INFO: dict[str, tuple[str, str]] = {
    "front": ("front", "center"),
    "rear": ("rear", "center"),
    "left_side": ("side", "left"),
    "right_side": ("side", "right"),
}

BODYWORK_FAMILIES = frozenset(
    {
        "door",
        "fender",
        "bumper",
        "hood",
        "trunk",
        "roof",
        "grille",
        "mirror",
        "headlight",
        "taillight",
        "glass",
        "wheel",
    }
)
GLASS_PARTS = frozenset(
    {
        "windshield",
        "rear_window",
        "left_headlight",
        "right_headlight",
        "left_taillight",
        "right_taillight",
        "left_mirror",
        "right_mirror",
    }
)


class MatchLevel(StrEnum):
    EXACT = "exact"
    ORIENTATION = "orientation"
    """Same part family in the same zone; left/right and/or front/rear differ."""
    ZONE = "zone"
    """Same zone (and side for flanks), different part family: adjacent damage."""
    CROSS_ZONE = "cross_zone"
    UNKNOWN = "unknown"


_ORDER = [
    MatchLevel.EXACT,
    MatchLevel.ORIENTATION,
    MatchLevel.ZONE,
    MatchLevel.CROSS_ZONE,
    MatchLevel.UNKNOWN,
]


def info(part: str) -> PartInfo | None:
    return PART_HIERARCHY.get(part)


def match_parts(observed: str, claimed: str) -> MatchLevel:
    a, b = info(observed), info(claimed)
    if a is None or b is None:
        return MatchLevel.UNKNOWN
    if observed == claimed:
        return MatchLevel.EXACT
    if a.family == b.family and a.zone == b.zone:
        return MatchLevel.ORIENTATION
    if a.zone == b.zone and (a.zone != "side" or a.side == b.side):
        return MatchLevel.ZONE
    return MatchLevel.CROSS_ZONE


def match_part_to_zone(observed: str, zone: str) -> MatchLevel:
    """Compare an observed part with a declared coarse zone (``left_side``...)."""
    a, z = info(observed), ZONE_INFO.get(zone)
    if a is None or z is None:
        return MatchLevel.UNKNOWN
    if a.zone != z[0]:
        return MatchLevel.CROSS_ZONE
    if a.zone == "side" and a.side != z[1]:
        return MatchLevel.ORIENTATION
    return MatchLevel.ZONE


def best(levels: list[MatchLevel]) -> MatchLevel:
    return min(levels, key=_ORDER.index) if levels else MatchLevel.UNKNOWN


def part_in_zone(part: str, zone: str) -> bool:
    """Whether a part belongs to a declared coarse zone (exact side for flanks)."""
    return match_part_to_zone(part, zone) is MatchLevel.ZONE


def zone_of(part: str) -> str | None:
    a = info(part)
    if a is None:
        return None
    if a.zone == "side":
        return f"{a.side}_side"
    return a.zone if a.zone in ("front", "rear") else None


SEVERITY_ORDER = {"minor": 1, "moderate": 2, "severe": 3}
