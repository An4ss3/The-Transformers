"""JSON compatibility checks and canonical serialization.

Canonical JSON (sorted keys, compact separators, ``allow_nan=False``) gives a
stable byte representation used for snapshot digests and replay.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def ensure_json_compatible(value: Any, path: str = "$") -> None:
    """Raise ``ValueError`` unless ``value`` is plain, finite JSON data.

    Accepted: ``None``, ``bool``, ``int``, finite ``float``, ``str``, lists/tuples
    of accepted values and dicts with ``str`` keys. Rejected: NaN, Infinity,
    bytes, sets, datetimes and arbitrary objects.
    """
    if value is None or isinstance(value, bool | int | str):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path}: non-finite number is not JSON-compatible")
        return
    if isinstance(value, list | tuple):
        for index, item in enumerate(value):
            ensure_json_compatible(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError(f"{path}: object keys must be strings, got {type(key).__name__}")
            ensure_json_compatible(item, f"{path}.{key}")
        return
    raise ValueError(f"{path}: type {type(value).__name__} is not JSON-compatible")


class FrozenDict(dict[str, Any]):
    """A read-only ``dict``.

    Subclassing ``dict`` keeps Pydantic and ``json`` serialization unchanged while
    every mutating method raises ``TypeError``. ``copy.deepcopy`` and pickling
    rebuild a new ``FrozenDict`` through ``__reduce__``.
    """

    def _readonly(self, *_args: Any, **_kwargs: Any) -> None:
        raise TypeError("this mapping is read-only (VeriClaim evidence data is immutable)")

    __setitem__ = _readonly
    __delitem__ = _readonly
    __ior__ = _readonly  # type: ignore[assignment]
    clear = _readonly
    pop = _readonly  # type: ignore[assignment]
    popitem = _readonly  # type: ignore[assignment]
    setdefault = _readonly  # type: ignore[assignment]
    update = _readonly  # type: ignore[assignment]

    def __reduce__(self) -> tuple[Any, ...]:
        return (FrozenDict, (dict(self),))


def freeze_json(value: Any) -> Any:
    """Return a deeply immutable copy: dicts become ``FrozenDict``, lists become tuples."""
    if isinstance(value, dict):
        return FrozenDict({key: freeze_json(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(freeze_json(item) for item in value)
    return value


def thaw_json(value: Any) -> Any:
    """Inverse of :func:`freeze_json`: plain, mutable ``dict``/``list`` copies."""
    if isinstance(value, dict):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [thaw_json(item) for item in value]
    return value


def canonical_json(data: Any) -> str:
    """Serialize ``data`` deterministically. Raises ``ValueError`` on NaN/Infinity."""
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
