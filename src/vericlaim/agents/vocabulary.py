"""M2 semantic evidence vocabulary (version ``m2.v1``).

Every evidence item produced by an M2 agent carries a machine-readable payload in
``Evidence.attributes`` so that M3 never has to parse the English ``claim`` text:

.. code-block:: text

    attributes = {
        "vocabulary_version": "m2.v1",
        "field":        <SemanticField value>,
        "value":        <canonical value or null>,
        "value_type":   <ValueType value>,
        "value_status": <ValueStatus value>,
        "quality":      <QualityState value>,
        "quality_reasons": [<str>, ...],
        "confidence_basis": <str>,
        "attachment_id": "att-2",            # attachment-derived evidence only
        ...field-specific keys...,
        "provenance": {<M1 Provenance>},
    }

The full specification is ``docs/M2_EVIDENCE_VOCABULARY.md``. Nothing in this
module decides coverage, fraud or contract applicability.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any

from vericlaim.core.base import EVIDENCE_ID_PATTERN
from vericlaim.core.enums import SourceType
from vericlaim.core.evidence import (
    PROVENANCE_KEY,
    Evidence,
    Provenance,
    application_evidence_issues,
)

VOCABULARY_VERSION = "m2.v1"
_EVIDENCE_ID_RE = re.compile(EVIDENCE_ID_PATTERN)


class SemanticField(StrEnum):
    # --- claim form ---------------------------------------------------------------------
    CLAIM_ID = "claim_id"
    INCIDENT_TYPE = "incident_type"
    INCIDENT_DATE = "incident_date"
    INCIDENT_DESCRIPTION = "incident_description"
    INCIDENT_LOCATION = "incident_location"
    DECLARED_AMOUNT = "declared_amount"
    DECLARED_AT = "declared_at"
    REPORTED_BY = "reported_by"
    DECLARED_DAMAGE_PARTS = "declared_damage_parts"
    DECLARED_DAMAGE_ZONES = "declared_damage_zones"
    DECLARED_DAMAGE_SEVERITY = "declared_damage_severity"
    # --- policy facts (embedded in the claim or from the policy register) ---------------
    POLICY_ID = "policy_id"
    POLICY_PRODUCT = "policy_product"
    POLICY_START_DATE = "policy_start_date"
    POLICY_END_DATE = "policy_end_date"
    POLICY_COVERAGES = "policy_coverages"
    POLICY_DEDUCTIBLE = "policy_deductible"
    # --- documents ----------------------------------------------------------------------
    DOCUMENT_TYPE = "document_type"
    ESTIMATE_REFERENCE = "estimate_reference"
    ESTIMATE_DATE = "estimate_date"
    REPAIR_AMOUNT = "repair_amount"
    REPAIR_PARTS = "repair_parts"
    REPAIR_OPERATIONS = "repair_operations"
    # --- images -------------------------------------------------------------------------
    IMAGE_QUALITY = "image_quality"
    VISIBLE_PARTS = "visible_parts"
    DAMAGE_OBSERVATION = "damage_observation"


class ValueType(StrEnum):
    IDENTIFIER = "identifier"
    TEXT = "text"
    ENUM = "enum"
    DATE = "date"
    """ISO 8601 calendar date string ``YYYY-MM-DD``."""
    DATETIME = "datetime"
    """ISO 8601 UTC datetime string ending in ``Z``."""
    MONEY = "money"
    """JSON number in ``value`` plus ISO 4217 code (or null) in ``currency``."""
    LIST = "list"
    """JSON array of canonical strings; ``raw_values`` keeps the source wording."""
    OBSERVATION = "observation"
    """Structured visual observation; see the ``damage_*`` keys."""


class ValueStatus(StrEnum):
    STATED = "stated"
    """The source explicitly states this value (not that it is true)."""
    OBSERVED = "observed"
    """A visual observation reported by an image analysis provider."""
    UNRECOGNIZED = "unrecognized"
    """The source states something outside the vocabulary: ``value`` is null, ``raw_value`` kept."""
    CONFLICTING = "conflicting"
    """The source states several different values: ``value`` is null, ``candidates`` listed."""


class QualityState(StrEnum):
    SUFFICIENT = "sufficient"
    """Valid, well-supported observation."""
    PARTIAL = "partial"
    """Usable, but incomplete, unverified or contested; see ``quality_reasons``."""
    LOW_QUALITY = "low_quality"
    """Produced from a degraded source (poor image, weak text)."""
    UNOBSERVABLE = "unobservable"
    """The information could not be observed (region not visible, inconclusive)."""


class ObservationStatus(StrEnum):
    """Visual observation outcomes. These four are never equivalent."""

    DAMAGE_VISIBLE = "damage_visible"
    """Confirmed visible damage on the part."""
    NO_DAMAGE_VISIBLE = "no_damage_visible"
    """The part is visible and no damage is observed on it."""
    REGION_NOT_VISIBLE = "region_not_visible"
    """The part is not visible in the image: nothing can be said about it."""
    INCONCLUSIVE = "inconclusive"
    """The part is (partly) visible but the image does not allow a conclusion."""


DAMAGE_PRESENCE: Mapping[ObservationStatus, bool | None] = {
    ObservationStatus.DAMAGE_VISIBLE: True,
    ObservationStatus.NO_DAMAGE_VISIBLE: False,
    ObservationStatus.REGION_NOT_VISIBLE: None,
    ObservationStatus.INCONCLUSIVE: None,
}

DAMAGE_TYPES = (
    "dent",
    "scratch",
    "crack",
    "broken_part",
    "deformation",
    "other",
    "unknown",
    "none",
)
SEVERITIES = ("minor", "moderate", "severe", "unknown", "none")
IMAGE_QUALITIES = ("good", "acceptable", "poor", "unusable")
IMAGE_VIEWS = (
    "front",
    "rear",
    "left_side",
    "right_side",
    "front_left",
    "front_right",
    "rear_left",
    "rear_right",
    "interior",
    "close_up",
    "unknown",
)
DOCUMENT_TYPES = (
    "repair_estimate",
    "repair_invoice",
    "expert_report",
    "accident_report",
    "other",
    "unknown",
)

CANONICAL_PARTS = (
    "front_bumper",
    "rear_bumper",
    "hood",
    "trunk",
    "roof",
    "windshield",
    "rear_window",
    "grille",
    "left_front_door",
    "right_front_door",
    "left_rear_door",
    "right_rear_door",
    "left_front_fender",
    "right_front_fender",
    "left_rear_fender",
    "right_rear_fender",
    "left_headlight",
    "right_headlight",
    "left_taillight",
    "right_taillight",
    "left_mirror",
    "right_mirror",
    "left_front_wheel",
    "right_front_wheel",
    "left_rear_wheel",
    "right_rear_wheel",
    "other",
)
CANONICAL_ZONES = ("front", "rear", "left_side", "right_side")
CANONICAL_OPERATIONS = (
    "replace",
    "repair",
    "paint",
    "dent_repair",
    "straighten",
    "labor",
    "diagnosis",
    "other",
)
CANONICAL_COVERAGES = ("collision_damage", "theft", "glass", "third_party_liability")

# --- text normalization ----------------------------------------------------------------------


def normalize_text(text: str) -> str:
    """Lowercase, strip accents, turn ``-``/``_``/``'`` into spaces and collapse whitespace."""
    decomposed = unicodedata.normalize("NFKD", text)
    no_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = no_accents.lower().replace("\u2019", "'")
    spaced = re.sub("[-_'\u2019]+", " ", lowered)
    return re.sub(r"\s+", " ", spaced).strip()


def slug(text: str) -> str:
    """``[a-z0-9-]`` slug used inside evidence and gap identifiers."""
    value = re.sub(r"[^a-z0-9]+", "-", normalize_text(text)).strip("-")
    if not value:
        raise ValueError(f"cannot build an identifier slug from {text!r}")
    return value


def make_evidence_id(*parts: str) -> str:
    """Stable evidence ID ``ev-<part>-<part>...``; raises if the result is invalid."""
    evidence_id = "ev-" + "-".join(slug(p) for p in parts)
    if not _EVIDENCE_ID_RE.match(evidence_id) or len(evidence_id) > 120:
        raise ValueError(f"invalid evidence id {evidence_id!r}")
    return evidence_id


# --- canonicalization tables -------------------------------------------------------------------

_PART_BASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rear_window", ("lunette arriere", "rear window", "back window")),
    ("windshield", ("pare brise", "parebrise", "windshield", "windscreen")),
    ("bumper", ("pare chocs", "pare choc", "parechocs", "parechoc", "bumper")),
    ("door", ("portiere", "porte", "door")),
    ("fender", ("aile", "fender", "wing", "quarter panel")),
    ("hood", ("capot", "hood", "bonnet")),
    ("trunk", ("coffre", "hayon", "trunk", "tailgate", "boot lid")),
    ("taillight", ("feu arriere", "feux arriere", "taillight", "tail light", "rear light")),
    ("headlight", ("phare", "optique avant", "headlight", "head light")),
    ("mirror", ("retroviseur", "mirror", "wing mirror")),
    ("roof", ("toit", "pavillon", "roof")),
    ("wheel", ("roue", "jante", "wheel", "rim")),
    ("grille", ("calandre", "grille")),
)
_LEFT = ("gauche", "left", "conducteur")
_RIGHT = ("droite", "droit", "right", "passager")
_FRONT = ("avant", "front", "av")
_REAR = ("arriere", "rear", "back", "ar")


def _has_word(text: str, words: Iterable[str]) -> bool:
    return any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) for w in words)


def canonical_part(text: str) -> str | None:
    """Map a free-text part phrase (French or English) to a canonical part, or ``None``.

    Returns ``None`` when the phrase is ambiguous (e.g. ``"portiere gauche"`` lacks the
    front/rear position): the caller keeps the original wording instead of guessing.
    """
    norm = normalize_text(text)
    base = next(
        (name for name, words in _PART_BASES if _has_word(norm, words)),
        None,
    )
    if base is None:
        return None
    remainder = norm
    for _, words in _PART_BASES:
        for word in words:
            remainder = re.sub(rf"(?<![a-z]){re.escape(word)}(?![a-z])", " ", remainder)
    left, right = _has_word(remainder, _LEFT), _has_word(remainder, _RIGHT)
    front, rear = _has_word(remainder, _FRONT), _has_word(remainder, _REAR)
    side = "left" if left and not right else "right" if right and not left else None
    position = "front" if front and not rear else "rear" if rear and not front else None
    if base in {"hood", "trunk", "roof", "windshield", "rear_window", "grille"}:
        return base
    if base == "bumper":
        return f"{position}_bumper" if position else None
    if base == "taillight":
        return f"{side}_taillight" if side else None
    if base in {"headlight", "mirror"}:
        return f"{side}_{base}" if side else None
    if base in {"door", "fender", "wheel"}:
        return f"{side}_{position}_{base}" if side and position else None
    return None  # pragma: no cover - every base is handled above


_ZONE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("left_side", ("lateral gauche", "cote gauche", "flanc gauche", "left side", "left hand side")),
    ("right_side", ("lateral droit", "cote droit", "flanc droit", "right side")),
    ("front", ("choc avant", "front impact", "frontal", "face avant", "avant du vehicule")),
    ("rear", ("choc arriere", "rear impact", "arriere du vehicule", "rear end")),
)


def declared_zones(text: str) -> list[tuple[str, str]]:
    """Coarse damage zones explicitly stated in a description: ``[(zone, matched_text)]``."""
    norm = normalize_text(text)
    found: list[tuple[str, str]] = []
    for zone, patterns in _ZONE_PATTERNS:
        for pattern in patterns:
            if re.search(rf"(?<![a-z]){re.escape(pattern)}(?![a-z])", norm):
                found.append((zone, pattern))
                break
    return found


_SEVERITY_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("severe", ("major", "majeur", "majeurs", "severe", "grave", "graves", "important", "lourd")),
    ("moderate", ("moderate", "modere", "moderes", "moyen", "moyens")),
    ("minor", ("minor", "mineur", "mineurs", "leger", "legers", "superficiel", "small")),
)


def declared_severity(text: str) -> tuple[str, str] | None:
    """Severity explicitly stated next to a damage word: ``(severity, matched_text)``."""
    norm = normalize_text(text)
    for severity, words in _SEVERITY_WORDS:
        for word in words:
            pattern = (
                rf"(?<![a-z]){word}s? (damage|damages|dommage|dommages|degat|degats|choc|impact)"
                rf"|(dommages?|degats?|chocs?) {word}s?(?![a-z])"
            )
            match = re.search(pattern, norm)
            if match:
                return severity, match.group(0)
    return None


_OPERATION_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("dent_repair", ("debosselage", "debosseler", "dent repair", "paintless dent")),
    ("straighten", ("redressage", "redresser", "straighten")),
    ("replace", ("remplacement", "remplacer", "replace", "replacement", "changement")),
    ("paint", ("peinture", "peindre", "paint", "painting", "vernis")),
    ("repair", ("reparation", "reparer", "repair")),
    ("labor", ("main d oeuvre", "main doeuvre", "labour", "labor")),
    ("diagnosis", ("diagnostic", "diagnosis", "controle")),
)


def canonical_operation(text: str) -> str | None:
    norm = normalize_text(text)
    for operation, words in _OPERATION_WORDS:
        if _has_word(norm, words):
            return operation
    return None


_COVERAGE_SYNONYMS = {
    "collision damage": "collision_damage",
    "dommages collision": "collision_damage",
    "dommage collision": "collision_damage",
    "collision": "collision_damage",
    "theft": "theft",
    "vol": "theft",
    "glass": "glass",
    "bris de glace": "glass",
    "third party liability": "third_party_liability",
    "responsabilite civile": "third_party_liability",
}


def canonical_coverage(text: str) -> str | None:
    return _COVERAGE_SYNONYMS.get(normalize_text(text))


_INCIDENT_TYPE_SYNONYMS = {
    "collision": "collision",
    "mechanical failure": "mechanical_failure",
    "panne mecanique": "mechanical_failure",
    "theft": "theft",
    "vol": "theft",
    "glass": "glass",
    "bris de glace": "glass",
    "other": "other",
    "autre": "other",
}


def canonical_incident_type(text: str) -> str | None:
    return _INCIDENT_TYPE_SYNONYMS.get(normalize_text(text))


# --- evidence construction ------------------------------------------------------------------

RESERVED_KEYS = frozenset(
    {
        "vocabulary_version",
        "field",
        "value",
        "value_type",
        "value_status",
        "quality",
        "quality_reasons",
        "confidence_basis",
        "attachment_id",
        PROVENANCE_KEY,
    }
)


class EvidenceBuildError(ValueError):
    """Raised when an agent tries to emit evidence that violates the M1/M2 contracts."""


def build_evidence(
    *,
    evidence_id: str,
    source_type: SourceType,
    claim: str,
    confidence: float,
    confidence_basis: str,
    source_ref: str,
    field: SemanticField,
    value: Any,
    value_type: ValueType,
    provenance: Provenance,
    value_status: ValueStatus = ValueStatus.STATED,
    quality: QualityState = QualityState.SUFFICIENT,
    quality_reasons: Iterable[str] = (),
    attachment_id: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Evidence:
    """Build one vocabulary-conformant evidence item or raise :class:`EvidenceBuildError`.

    Invalid evidence is rejected, never repaired.
    """
    reasons = list(quality_reasons)
    if quality is not QualityState.SUFFICIENT and not reasons:
        raise EvidenceBuildError(f"{evidence_id}: quality {quality.value} requires a reason")
    attributes: dict[str, Any] = {
        "vocabulary_version": VOCABULARY_VERSION,
        "field": field.value,
        "value": value,
        "value_type": value_type.value,
        "value_status": value_status.value,
        "quality": quality.value,
        "quality_reasons": reasons,
        "confidence_basis": confidence_basis,
    }
    if attachment_id is not None:
        attributes["attachment_id"] = attachment_id
    for key, item in (extra or {}).items():
        if key in RESERVED_KEYS:
            raise EvidenceBuildError(f"{evidence_id}: extra key {key!r} is reserved")
        attributes[key] = item
    attributes[PROVENANCE_KEY] = provenance.model_dump(mode="json", exclude_none=True)
    try:
        evidence = Evidence(
            evidence_id=evidence_id,
            source_type=source_type,
            claim=claim,
            confidence=confidence,
            source_ref=source_ref,
            attributes=attributes,
        )
    except ValueError as exc:
        raise EvidenceBuildError(f"{evidence_id}: {exc}") from exc
    issues = application_evidence_issues(evidence)
    if issues:
        raise EvidenceBuildError("; ".join(issues))
    return evidence


# --- accessors for M3 ----------------------------------------------------------------------


def evidence_field(evidence: Evidence) -> str | None:
    """The semantic field of an M2 evidence item, or ``None`` for non-M2 evidence."""
    if not evidence.attributes:
        return None
    value = evidence.attributes.get("field")
    return value if isinstance(value, str) else None


def evidence_value(evidence: Evidence) -> Any:
    return evidence.attributes.get("value") if evidence.attributes else None


def find_evidence(
    evidences: Iterable[Evidence],
    field: SemanticField | str,
    *,
    source_type: SourceType | None = None,
    attachment_id: str | None = None,
) -> tuple[Evidence, ...]:
    """All evidence for ``field``, optionally filtered by source type or attachment."""
    wanted = str(field)
    return tuple(
        e
        for e in evidences
        if evidence_field(e) == wanted
        and (source_type is None or e.source_type is source_type)
        and (attachment_id is None or (e.attributes or {}).get("attachment_id") == attachment_id)
    )
