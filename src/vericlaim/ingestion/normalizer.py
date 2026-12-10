"""Normalize both official claim formats into ``ClaimContext`` (M2.1).

Supported shapes (see ``docs/SHARED_CONTRACTS.md`` section 2 for the field table):

* ``sample_claim`` (``data/sample-claim/claim.json``): embedded ``policy`` object,
  nested ``incident.estimated_amount_eur``, typed attachments, ``declared_at``.
* ``synthetic_dataset`` (``data/synthetic-dataset/claims.json``): top-level
  ``policy_id`` and ``estimated_amount_eur``, ``incident.type``, path-string attachments.

Rules:

* **Malformed input** (wrong JSON types, impossible dates, negative or non-numeric
  amounts, unsupported domain, duplicate JSON keys, NaN literals, naive
  timestamps, conflicting duplicate fields) raises :class:`IngestionError` with
  fatal ``invalid_input`` errors. Nothing is guessed.
* **Incomplete input** (absent optional fields, unknown incident type, unresolved
  policy reference, unsupported attachment) stays processable and is recorded as
  explicit :class:`IngestionGap` entries. Raw values are preserved.
* Every mapped value keeps its JSON pointer in ``ClaimContext.field_sources``.
* No coverage or fraud classification happens here.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import ValidationError

from vericlaim.agents.vocabulary import canonical_incident_type, slug
from vericlaim.core.base import IDENTIFIER_PATTERN
from vericlaim.core.claim import InputFormat, NormalizedClaim
from vericlaim.core.enums import AttachmentType, ErrorCode, SourceType
from vericlaim.core.errors import StructuredError
from vericlaim.ingestion.models import (
    AppliedDefault,
    ClaimContext,
    FieldSource,
    GapKind,
    IngestionError,
    IngestionGap,
    PolicyRecord,
    invalid_input,
)

MAX_CLAIM_FILE_BYTES = 5 * 1024 * 1024
COMPONENT = "claim-normalizer"

EXTENSION_MEDIA_TYPES: Mapping[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".ogg": "audio/ogg",
}
EXTENSION_TYPES: Mapping[str, AttachmentType] = {
    ".png": AttachmentType.IMAGE,
    ".jpg": AttachmentType.IMAGE,
    ".jpeg": AttachmentType.IMAGE,
    ".svg": AttachmentType.IMAGE,
    ".pdf": AttachmentType.PDF,
    ".txt": AttachmentType.PDF,  # the official sample types its .txt estimate as "pdf"
    ".wav": AttachmentType.AUDIO,
    ".mp3": AttachmentType.AUDIO,
    ".m4a": AttachmentType.AUDIO,
    ".ogg": AttachmentType.AUDIO,
}
_URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://|^(data|file|javascript|mailto):", re.I)
_IDENTIFIER_RE = re.compile(IDENTIFIER_PATTERN)


# --- safe JSON loading ------------------------------------------------------------------------


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON number {name} is not allowed")


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def load_json_file(path: Path, *, max_bytes: int = MAX_CLAIM_FILE_BYTES) -> Any:
    """Parse a JSON input file strictly (size-limited, no NaN, no duplicate keys)."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise IngestionError([invalid_input(f"cannot read input file {path.name}: {exc}")]) from exc
    if size > max_bytes:
        raise IngestionError([invalid_input(f"input file {path.name} exceeds {max_bytes} bytes")])
    try:
        text = path.read_text(encoding="utf-8-sig")
        return json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise IngestionError([invalid_input(f"{path.name} is not valid JSON: {exc}")]) from exc


def display_path(path: Path, root: Path | None) -> str:
    """Repository-relative POSIX path, or the bare file name (never a local absolute path)."""
    resolved = path.resolve()
    if root is not None:
        try:
            return resolved.relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return resolved.name


# --- pointer-tracking reader --------------------------------------------------------------------


def _escape(token: str | int) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


@dataclass
class _Collector:
    prefix: str
    errors: list[StructuredError] = field(default_factory=list)
    sources: list[FieldSource] = field(default_factory=list)
    gaps: list[IngestionGap] = field(default_factory=list)
    rejected: list[StructuredError] = field(default_factory=list)
    defaults: list[AppliedDefault] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)

    def pointer(self, *tokens: str | int) -> str:
        return self.prefix + "".join("/" + _escape(t) for t in tokens)

    def error(self, pointer: str, message: str) -> None:
        self.errors.append(invalid_input(f"{pointer or '/'}: {message}"))

    def source(self, canonical: str, pointer: str, raw: Any) -> None:
        self.sources.append(FieldSource(field=canonical, pointer=pointer, raw_value=raw))

    def gap(
        self,
        kind: GapKind,
        canonical: str,
        description: str,
        *,
        attachment_id: str | None = None,
        expected: SourceType | None = None,
        location: str | None = None,
        raw: Any = None,
    ) -> None:
        parts = [canonical, kind.value] + ([attachment_id] if attachment_id else [])
        gap_id = "gap-" + "-".join(slug(p) for p in parts)
        if any(g.gap_id == gap_id for g in self.gaps):
            return
        self.gaps.append(
            IngestionGap(
                gap_id=gap_id,
                kind=kind,
                field=canonical,
                description=description,
                attachment_id=attachment_id,
                expected_source_type=expected,
                source_location=location,
                raw_value=raw,
            )
        )


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _optional_text(c: _Collector, obj: Mapping[str, Any], key: str, canonical: str, *tokens: str):
    """Return a stripped string or ``None``; non-strings are malformed, blanks are gaps."""
    if key not in obj or obj[key] is None:
        return None
    pointer = c.pointer(*tokens, key)
    value = obj[key]
    if not isinstance(value, str):
        c.error(pointer, f"expected a string, got {type(value).__name__}")
        return None
    if not value.strip():
        c.gap(GapKind.NOT_PROVIDED, canonical, f"{canonical} is blank", location=pointer, raw=value)
        return None
    c.source(canonical, pointer, value)
    return value.strip()


def _amount(c: _Collector, value: Any, pointer: str, canonical: str) -> float | None:
    if value is None:
        return None
    if not _is_number(value) or not math.isfinite(value):
        c.error(pointer, f"amount must be a finite JSON number, got {value!r}")
        return None
    if value < 0:
        c.error(pointer, f"amount must not be negative, got {value!r}")
        return None
    c.source(canonical, pointer, value)
    return float(value)


def _date(c: _Collector, value: Any, pointer: str, canonical: str) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        c.error(pointer, f"expected an ISO date YYYY-MM-DD, got {value!r}")
        return None
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        c.error(pointer, f"impossible calendar date {value!r}")
        return None
    c.source(canonical, pointer, value)
    return parsed


def _datetime(c: _Collector, value: Any, pointer: str, canonical: str) -> datetime | None:
    if not isinstance(value, str):
        c.error(pointer, f"expected an ISO 8601 timestamp string, got {type(value).__name__}")
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        c.error(pointer, f"invalid ISO 8601 timestamp {value!r}")
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        c.error(pointer, f"timestamp {value!r} has no timezone; refusing to assume one")
        return None
    c.source(canonical, pointer, value)
    return parsed.astimezone(UTC)


# --- attachments --------------------------------------------------------------------------------

_TYPE_EXTENSIONS: Mapping[AttachmentType, frozenset[str]] = {
    t: frozenset(ext for ext, kind in EXTENSION_TYPES.items() if kind is t) for t in AttachmentType
}


def _reject_attachment(c: _Collector, attachment_id: str, pointer: str, reason: str, raw: Any):
    c.rejected.append(
        StructuredError(
            code=ErrorCode.INVALID_INPUT,
            message=f"{pointer}: attachment rejected: {reason}",
            component=COMPONENT,
            recoverable=False,
            attachment_id=attachment_id,
        )
    )
    c.gap(
        GapKind.ATTACHMENT_REJECTED,
        "attachments",
        f"attachment {attachment_id} rejected: {reason}",
        attachment_id=attachment_id,
        location=pointer,
        raw=raw if isinstance(raw, str | dict) else None,
    )


def _attachments(c: _Collector, raw: Any) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        c.error(c.pointer("attachments"), "attachments must be a JSON array")
        return []
    result: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        attachment_id = f"att-{index + 1}"
        pointer = c.pointer("attachments", index)
        declared: str | None = None
        if isinstance(item, str):
            path = item
        elif isinstance(item, dict):
            path = item.get("path")
            declared = item.get("type")
            extra = sorted(set(item) - {"path", "type"})
            c.unmapped.extend(f"{pointer}/{_escape(k)}" for k in extra)
        else:
            _reject_attachment(
                c, attachment_id, pointer, "entry is neither a path nor an object", None
            )
            continue
        if not isinstance(path, str) or not path.strip():
            _reject_attachment(c, attachment_id, pointer, "missing or blank path", item)
            continue
        if any(ord(ch) < 32 for ch in path) or len(path) > 512:
            _reject_attachment(
                c, attachment_id, pointer, "path has control characters or is too long", None
            )
            continue
        if _URL_RE.match(path.strip()):
            _reject_attachment(
                c, attachment_id, pointer, "remote or URI attachments are never fetched", path
            )
            continue
        extension = PurePosixPath(path.replace("\\", "/")).suffix.lower()
        if declared is not None:
            if declared not in {t.value for t in AttachmentType}:
                _reject_attachment(
                    c, attachment_id, pointer, f"unsupported attachment type {declared!r}", item
                )
                continue
            attachment_type = AttachmentType(declared)
            if extension not in _TYPE_EXTENSIONS[attachment_type]:
                _reject_attachment(
                    c,
                    attachment_id,
                    pointer,
                    f"declared type {declared!r} does not match extension "
                    f"{extension or '(none)'!r}",
                    item,
                )
                continue
            origin = "declared"
        else:
            if extension not in EXTENSION_TYPES:
                _reject_attachment(
                    c,
                    attachment_id,
                    pointer,
                    f"unsupported file extension {extension or '(none)'!r}",
                    item,
                )
                continue
            attachment_type = EXTENSION_TYPES[extension]
            origin = "inferred_from_extension"
        c.source(f"attachments.{attachment_id}", pointer, item)
        result.append(
            {
                "attachment_id": attachment_id,
                "attachment_type": attachment_type.value,
                "type_origin": origin,
                "source_ref": path,
                "media_type": EXTENSION_MEDIA_TYPES.get(extension),
            }
        )
    return result


# --- policy register ----------------------------------------------------------------------------


@dataclass(frozen=True)
class PolicyRegister:
    source_file: str
    records: Mapping[str, PolicyRecord]

    def get(self, policy_id: str) -> PolicyRecord | None:
        return self.records.get(policy_id)


_POLICY_KEYS = {
    "policy_id",
    "product",
    "effective_from",
    "effective_to",
    "coverage",
    "deductible_eur",
}


def load_policy_register(path: Path, *, display_root: Path | None = None) -> PolicyRegister:
    """Load a policy register (``policies.json``). Malformed records raise ``IngestionError``."""
    raw = load_json_file(path)
    source_file = display_path(path, display_root)
    if not isinstance(raw, list):
        raise IngestionError([invalid_input(f"{source_file}: expected a JSON array of policies")])
    records: dict[str, PolicyRecord] = {}
    errors: list[StructuredError] = []
    for index, item in enumerate(raw):
        pointer = f"/{index}"
        if not isinstance(item, dict):
            errors.append(invalid_input(f"{source_file}#{pointer}: policy must be an object"))
            continue
        coverage = item.get("coverage", [])
        if not isinstance(coverage, list) or not all(isinstance(x, str) for x in coverage):
            errors.append(invalid_input(f"{source_file}#{pointer}/coverage: expected strings"))
            continue
        try:
            record = PolicyRecord(
                policy_id=item.get("policy_id"),
                product=item.get("product"),
                effective_from=item.get("effective_from"),
                effective_to=item.get("effective_to"),
                coverages=tuple(coverage),
                deductible_eur=item.get("deductible_eur"),
                source_file=source_file,
                pointer=pointer,
                unmapped_fields=tuple(sorted(set(item) - _POLICY_KEYS)),
            )
        except ValidationError as exc:
            errors.extend(_pydantic_errors(exc, f"{source_file}#{pointer}"))
            continue
        if (
            record.effective_from
            and record.effective_to
            and record.effective_from > record.effective_to
        ):
            errors.append(
                invalid_input(f"{source_file}#{pointer}: effective_from is after effective_to")
            )
            continue
        if record.policy_id in records:
            errors.append(
                invalid_input(f"{source_file}#{pointer}: duplicate policy_id {record.policy_id}")
            )
            continue
        records[record.policy_id] = record
    if errors:
        raise IngestionError(errors)
    return PolicyRegister(source_file=source_file, records=records)


def _pydantic_errors(exc: ValidationError, where: str) -> list[StructuredError]:
    return [
        invalid_input(f"{where}: {'.'.join(str(p) for p in e['loc'])}: {e['msg']}")
        for e in exc.errors(include_url=False, include_input=False)
    ]


# --- claim normalization ------------------------------------------------------------------------

_SAMPLE_TOP = {
    "claim_id",
    "domain",
    "declared_at",
    "incident",
    "policy",
    "attachments",
    "reported_by",
    "estimated_amount_eur",
}
_SYNTH_TOP = {
    "claim_id",
    "domain",
    "declared_at",
    "incident",
    "policy_id",
    "attachments",
    "reported_by",
    "estimated_amount_eur",
}
_INCIDENT_KEYS = {"date", "type", "description", "location", "estimated_amount_eur"}


def detect_format(raw: Mapping[str, Any]) -> InputFormat:
    has_policy_obj = isinstance(raw.get("policy"), dict)
    has_policy_id = "policy_id" in raw
    if has_policy_obj and has_policy_id:
        raise IngestionError(
            [invalid_input("ambiguous format: both 'policy' and 'policy_id' present")]
        )
    if has_policy_obj:
        return InputFormat.SAMPLE_CLAIM
    if has_policy_id:
        return InputFormat.SYNTHETIC_DATASET
    raise IngestionError([invalid_input("no policy reference ('policy' object or 'policy_id')")])


def normalize_claim_record(
    raw: Any,
    *,
    source_file: str,
    record_pointer: str = "",
    base_dir: Path | None = None,
    policies: PolicyRegister | None = None,
) -> ClaimContext:
    """Normalize one raw claim record. Raises :class:`IngestionError` if malformed."""
    if not isinstance(raw, dict):
        raise IngestionError(
            [invalid_input(f"{record_pointer or '/'}: claim must be a JSON object")]
        )
    input_format = detect_format(raw)
    c = _Collector(prefix=record_pointer)
    top_keys = _SAMPLE_TOP if input_format is InputFormat.SAMPLE_CLAIM else _SYNTH_TOP
    c.unmapped.extend(c.pointer(k) for k in sorted(set(raw) - top_keys))

    claim_id = raw.get("claim_id")
    if not isinstance(claim_id, str) or not _IDENTIFIER_RE.match(claim_id) or len(claim_id) > 128:
        c.error(c.pointer("claim_id"), f"missing or invalid claim_id {claim_id!r}")
    else:
        c.source("claim_id", c.pointer("claim_id"), claim_id)

    if "domain" in raw:
        if raw["domain"] != "auto":
            c.error(c.pointer("domain"), f"unsupported domain {raw['domain']!r} (only 'auto')")
        else:
            c.source("domain", c.pointer("domain"), raw["domain"])
    else:
        c.defaults.append(
            AppliedDefault(
                field="domain",
                value="auto",
                reason="input format has no domain field; 'auto' is the "
                "only domain of the official schema",
            )
        )

    declared_at = None
    if raw.get("declared_at") is not None:
        declared_at = _datetime(c, raw["declared_at"], c.pointer("declared_at"), "declared_at")
    else:
        c.gap(GapKind.NOT_PROVIDED, "declared_at", "declaration timestamp not provided")

    incident = raw.get("incident")
    incident_data: dict[str, Any] = {}
    declared_amount: float | None = None
    if not isinstance(incident, dict):
        c.error(c.pointer("incident"), "incident must be a JSON object")
    else:
        c.unmapped.extend(c.pointer("incident", k) for k in sorted(set(incident) - _INCIDENT_KEYS))
        if "date" not in incident:
            c.error(c.pointer("incident", "date"), "incident date is required")
        else:
            incident_data["date"] = _date(
                c, incident["date"], c.pointer("incident", "date"), "incident.date"
            )
        raw_type = incident.get("type")
        if raw_type is None:
            c.gap(GapKind.NOT_PROVIDED, "incident.incident_type", "incident type not provided")
        elif not isinstance(raw_type, str):
            c.error(c.pointer("incident", "type"), "incident type must be a string")
        else:
            canonical = canonical_incident_type(raw_type)
            pointer = c.pointer("incident", "type")
            c.source("incident.incident_type", pointer, raw_type)
            if canonical is None:
                c.gap(
                    GapKind.UNRECOGNIZED_VALUE,
                    "incident.incident_type",
                    f"incident type {raw_type!r} is not in the canonical vocabulary",
                    location=pointer,
                    raw=raw_type,
                )
            incident_data["incident_type"] = canonical
        incident_data["description"] = _optional_text(
            c, incident, "description", "incident.description", "incident"
        )
        if incident_data["description"] is None and "description" not in incident:
            c.gap(GapKind.NOT_PROVIDED, "incident.description", "incident description not provided")
        incident_data["location"] = _optional_text(
            c, incident, "location", "incident.location", "incident"
        )
        if incident_data["location"] is None and "location" not in incident:
            c.gap(GapKind.NOT_PROVIDED, "incident.location", "incident location not provided")
        nested = incident.get("estimated_amount_eur")
        top = raw.get("estimated_amount_eur")
        if nested is not None and top is not None and nested != top:
            c.error(
                c.pointer("estimated_amount_eur"),
                f"conflicting declared amounts {nested!r} (incident) and {top!r} (top level)",
            )
        elif nested is not None:
            declared_amount = _amount(
                c,
                nested,
                c.pointer("incident", "estimated_amount_eur"),
                "financials.declared_amount",
            )
        elif top is not None:
            declared_amount = _amount(
                c, top, c.pointer("estimated_amount_eur"), "financials.declared_amount"
            )
        else:
            c.gap(
                GapKind.NOT_PROVIDED, "financials.declared_amount", "declared amount not provided"
            )

    policy_data: dict[str, Any] = {}
    if input_format is InputFormat.SAMPLE_CLAIM:
        policy = raw["policy"]
        c.unmapped.extend(
            c.pointer("policy", k)
            for k in sorted(set(policy) - {"policy_id", "coverage", "deductible_eur"})
        )
        policy_id = policy.get("policy_id")
        policy_pointer = c.pointer("policy", "policy_id")
        coverage = _optional_text(c, policy, "coverage", "policy.coverage_label", "policy")
        if coverage is not None:
            policy_data["coverage_label"] = coverage
        if policy.get("deductible_eur") is not None:
            policy_data["deductible_eur"] = _amount(
                c,
                policy["deductible_eur"],
                c.pointer("policy", "deductible_eur"),
                "policy.deductible_eur",
            )
    else:
        policy_id = raw.get("policy_id")
        policy_pointer = c.pointer("policy_id")
    if not isinstance(policy_id, str) or not _IDENTIFIER_RE.match(policy_id):
        c.error(policy_pointer, f"missing or invalid policy_id {policy_id!r}")
    else:
        c.source("policy.policy_id", policy_pointer, policy_id)
        policy_data["policy_id"] = policy_id

    reported_by = _optional_text(c, raw, "reported_by", "reported_by")
    attachments = _attachments(c, raw.get("attachments"))
    if raw.get("attachments") is None:
        c.gap(GapKind.NOT_PROVIDED, "attachments", "no attachment list provided")

    if c.errors:
        raise IngestionError(c.errors)
    try:
        claim = NormalizedClaim.model_validate(
            {
                "claim_id": claim_id,
                "domain": "auto",
                "input_format": input_format,
                "policy": policy_data,
                "incident": {k: v for k, v in incident_data.items() if v is not None},
                "financials": {"declared_amount": declared_amount, "currency": "EUR"},
                "attachments": attachments,
                "declared_at": declared_at,
                "reported_by": reported_by,
            }
        )
    except ValidationError as exc:
        raise IngestionError(_pydantic_errors(exc, record_pointer or "/")) from exc

    for kind, expected, label in (
        (AttachmentType.IMAGE, SourceType.IMAGE, "image"),
        (AttachmentType.PDF, SourceType.PDF, "document"),
    ):
        if not claim.attachments_of(kind):
            c.gap(
                GapKind.NO_ATTACHMENT_OF_TYPE,
                f"attachments.{label}",
                f"the claim provides no {label} attachment",
                expected=expected,
            )

    policy_record = None
    resolution = "not_attempted"
    if policies is None:
        c.gap(
            GapKind.UNRESOLVED_REFERENCE,
            "policy.record",
            "no policy register supplied; policy terms not resolved",
        )
    else:
        policy_record = policies.get(claim.policy.policy_id)
        resolution = "resolved" if policy_record else "unresolved"
        if policy_record is None:
            c.gap(
                GapKind.UNRESOLVED_REFERENCE,
                "policy.record",
                f"policy {claim.policy.policy_id} not found in {policies.source_file}",
                location=policy_pointer,
                raw=claim.policy.policy_id,
            )

    return ClaimContext(
        claim=claim,
        source_file=source_file,
        record_pointer=record_pointer,
        base_dir=base_dir,
        field_sources=tuple(c.sources),
        defaults_applied=tuple(c.defaults),
        policy_record=policy_record,
        policy_resolution=resolution,
        gaps=tuple(c.gaps),
        rejected_attachments=tuple(c.rejected),
        unmapped_fields=tuple(c.unmapped),
    )


@dataclass(frozen=True)
class FileNormalization:
    """Result of normalizing a claim file: successes and per-record failures."""

    contexts: tuple[ClaimContext, ...]
    failures: tuple[tuple[str, IngestionError], ...]


def normalize_claim_file(
    path: Path,
    *,
    policies: PolicyRegister | None = None,
    display_root: Path | None = None,
) -> FileNormalization:
    """Normalize a claim file holding one claim object or an array of claims.

    A malformed record does not prevent other records from being normalized; each
    failure is returned with its pointer.
    """
    raw = load_json_file(path)
    source_file = display_path(path, display_root)
    base_dir = path.resolve().parent
    records: Sequence[tuple[str, Any]] = (
        [(f"/{i}", item) for i, item in enumerate(raw)] if isinstance(raw, list) else [("", raw)]
    )
    contexts: list[ClaimContext] = []
    failures: list[tuple[str, IngestionError]] = []
    for pointer, record in records:
        try:
            contexts.append(
                normalize_claim_record(
                    record,
                    source_file=source_file,
                    record_pointer=pointer,
                    base_dir=base_dir,
                    policies=policies,
                )
            )
        except IngestionError as exc:
            failures.append((pointer or "/", exc))
    return FileNormalization(contexts=tuple(contexts), failures=tuple(failures))
