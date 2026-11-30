"""Canonical cache keys for provider responses.

Canonicalization rules (JSON-compatible data only; pickle is never used):

- Strings are normalized to Unicode NFC; dict keys are stringified and then
  NFC-normalized too, so equivalent spellings map to one key.
- ``bool`` is handled before ``int``, so ``True``/``False`` are never coerced
  to ``1``/``0``.
- Integral floats collapse to ``int``; other floats are rounded to 12
  significant digits. Non-finite floats (``nan``/``inf``) raise ``TypeError``.
- Dicts are emitted sorted by normalized key; duplicate normalized keys
  (e.g. ``1`` and ``"1"``, or NFC/NFD spellings of the same string) raise
  ``TypeError`` instead of silently overwriting.
- Lists and tuples become lists; any other type raises ``TypeError``.

Serialization goes through ``stay_agent.sources.base.canonical_json``
(compact, UTF-8-preserving, sorted keys). Changing any of these rules must be
accompanied by a bump of ``CACHE_SCHEMA_VERSION``.
"""

from __future__ import annotations

import hashlib
import math
import unicodedata
from dataclasses import dataclass
from typing import Any

from ..sources.base import canonical_json

CACHE_NAMESPACE = "stay-agent.provider-cache"
CACHE_SCHEMA_VERSION = 1


def _canonical_value(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"non-finite cache arg is not supported: {value!r}")
        rounded = float(format(value, ".12g"))
        return int(rounded) if rounded.is_integer() else rounded
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            norm_key = unicodedata.normalize("NFC", str(key))
            if norm_key in normalized:
                raise TypeError(
                    f"duplicate cache arg key after normalization: {norm_key!r}"
                )
            normalized[norm_key] = _canonical_value(item)
        return {key: normalized[key] for key in sorted(normalized)}
    raise TypeError(f"unsupported cache arg type: {type(value).__name__}")


def canonical_args(args: dict[str, Any]) -> str:
    return canonical_json(_canonical_value(args))


@dataclass(frozen=True)
class CacheKey:
    provider: str
    operation: str
    version: int
    args_json: str
    digest: str

    @property
    def namespace(self) -> str:
        return CACHE_NAMESPACE

    @classmethod
    def build(
        cls,
        provider: str,
        operation: str,
        args: dict[str, Any],
        version: int = CACHE_SCHEMA_VERSION,
    ) -> "CacheKey":
        normalized_args = _canonical_value(args)
        args_json = canonical_json(normalized_args)
        preimage = canonical_json(
            {
                "args": normalized_args,
                "ns": CACHE_NAMESPACE,
                "op": operation,
                "provider": provider,
                "v": version,
            }
        )
        digest = hashlib.sha256(preimage.encode("utf-8")).hexdigest()
        return cls(
            provider=provider,
            operation=operation,
            version=version,
            args_json=args_json,
            digest=digest,
        )
