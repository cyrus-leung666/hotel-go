from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import dataclass
from typing import Any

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
        return int(value) if value.is_integer() else float(format(value, ".12g"))
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _canonical_value(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    raise TypeError(f"unsupported cache arg type: {type(value).__name__}")


def canonical_args(args: dict[str, Any]) -> str:
    return json.dumps(
        _canonical_value(args),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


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
        args_json = canonical_args(args)
        preimage = json.dumps(
            {
                "args": json.loads(args_json),
                "ns": CACHE_NAMESPACE,
                "op": operation,
                "provider": provider,
                "v": version,
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(preimage.encode("utf-8")).hexdigest()
        return cls(
            provider=provider,
            operation=operation,
            version=version,
            args_json=args_json,
            digest=digest,
        )
