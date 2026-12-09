"""Shared Pydantic base model and constrained field types.

Every VeriClaim contract inherits from :class:`ContractModel`, which:

* forbids unknown fields (``extra="forbid"``) so typos never pass silently;
* is frozen, so attributes cannot be reassigned after validation;
* rejects ``NaN`` and ``Infinity`` for every float field.

Frozen models do *not* make nested ``dict`` values immutable. Collections are
declared as tuples wherever possible; free-form ``attributes`` dictionaries are
protected at the snapshot level (see ``vericlaim.evidence.snapshot``).
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field

EVIDENCE_ID_PATTERN = r"^ev-[a-z0-9-]+$"
"""Exact pattern from ``contracts/evidence-store.schema.json``."""

IDENTIFIER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]*$"
RULE_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]*$"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ContractModel(BaseModel):
    """Base class for all VeriClaim contracts."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        validate_default=True,
    )


def _reject_bool(value: Any) -> Any:
    # Pydantic's lax mode coerces True/False to 1.0/0.0; that is never intended here.
    if isinstance(value, bool):
        raise ValueError("booleans are not accepted as numeric values")
    return value


def _require_finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("value must be finite")
    return value


def _not_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("value must not be blank")
    return value


def _parse_iso_date(value: Any) -> Any:
    if isinstance(value, datetime):
        raise ValueError("expected a calendar date (YYYY-MM-DD), not a datetime")
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _ISO_DATE_RE.match(value):
        return date.fromisoformat(value)  # raises ValueError on e.g. 2026-13-01
    raise ValueError("expected an ISO calendar date string YYYY-MM-DD")


def _reject_non_datetime(value: Any) -> Any:
    if isinstance(value, datetime | str):
        return value
    raise ValueError("expected an ISO 8601 datetime string or datetime instance")


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC)


NonEmptyStr = Annotated[str, Field(min_length=1), AfterValidator(_not_blank)]
Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=IDENTIFIER_PATTERN)]
RuleId = Annotated[str, Field(min_length=1, max_length=128, pattern=RULE_ID_PATTERN)]
EvidenceId = Annotated[str, Field(pattern=EVIDENCE_ID_PATTERN)]

Probability = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=0.0, le=1.0, allow_inf_nan=False),
    AfterValidator(_require_finite),
]
"""A bounded value in [0, 1]. Not necessarily a calibrated probability."""

NonNegativeAmount = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=0.0, allow_inf_nan=False),
    AfterValidator(_require_finite),
]

NonNegativeDuration = Annotated[
    float,
    BeforeValidator(_reject_bool),
    Field(ge=0.0, allow_inf_nan=False),
    AfterValidator(_require_finite),
]

IsoDate = Annotated[date, BeforeValidator(_parse_iso_date)]
UtcDatetime = Annotated[datetime, BeforeValidator(_reject_non_datetime), AfterValidator(_to_utc)]
"""Timezone-aware datetime, normalized to UTC. Naive datetimes are rejected."""


def unique_or_raise(values: list[str] | tuple[str, ...], what: str) -> None:
    """Raise ``ValueError`` listing duplicated identifiers, in first-seen order."""
    seen: set[str] = set()
    duplicates: list[str] = []
    for value in values:
        if value in seen and value not in duplicates:
            duplicates.append(value)
        seen.add(value)
    if duplicates:
        raise ValueError(f"duplicate {what}: {', '.join(duplicates)}")
