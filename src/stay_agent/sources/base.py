from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

import httpx


class SourceError(RuntimeError):
    """An external data source failed (network, auth, rate limit, bad payload)."""


class ConfigurationError(SourceError):
    """Local misconfiguration raised before any billable request is dispatched.

    Adapters raise this for missing credentials. Quota accounting treats it as
    a preflight failure: the reserved unit is refunded and the error surfaces.
    """


class SnapshotMissing(SourceError):
    """Replay mode has no fixture for the requested call."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot_key(source: str, method: str, args: dict[str, Any]) -> str:
    """Stable tool-level fixture key: source + method + canonical arguments."""
    payload = f"{source}.{method}:{canonical_json(args)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class SnapshotStore:
    """Record/replay store for external source responses.

    A snapshot is a directory with ``index.jsonl`` and JSON fixtures. Keys are
    hashes of ``(source, method, canonical args)`` so replay is independent of
    provider SDK details.
    """

    def __init__(
        self,
        root: Path | str,
        snapshot_id: str | None = None,
        *,
        record: bool = False,
    ) -> None:
        self.root = Path(root)
        self.snapshot_id = snapshot_id
        self.record = record
        self._index: dict[str, str] = {}
        if snapshot_id:
            index_path = self.dir / "index.jsonl"
            if not record or index_path.exists():
                self._load_index()

    @property
    def dir(self) -> Path:
        if not self.snapshot_id:
            raise SourceError("snapshot_id is required for record/replay")
        return self.root / self.snapshot_id

    @property
    def entries(self) -> int:
        return len(self._index)

    def _load_index(self) -> None:
        path = self.dir / "index.jsonl"
        if not path.exists():
            raise SnapshotMissing(f"snapshot index not found: {path}")
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self._index = {row["key"]: row["file"] for row in rows}

    def get(self, key: str) -> dict[str, Any]:
        if self.record:
            raise SourceError("cannot replay from a recording snapshot store")
        rel = self._index.get(key)
        if rel is None:
            raise SnapshotMissing(
                f"no fixture for key {key} in snapshot {self.snapshot_id}"
            )
        path = self.dir / rel
        if not path.exists():
            raise SnapshotMissing(f"fixture missing: {path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def put(self, key: str, payload: dict[str, Any]) -> Path:
        if not self.record:
            raise SourceError("snapshot store is not in record mode")
        rel = f"fixtures/{key}.json"
        path = self.dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        if key in self._index:
            return path
        self._index[key] = rel
        index = self.dir / "index.jsonl"
        with index.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"key": key, "file": rel}, ensure_ascii=False) + "\n")
        return path

    def write_manifest(
        self,
        providers: list[str],
        as_of: str,
        schema_version: int = 1,
    ) -> Path:
        path = self.dir / "manifest.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(
                {
                    "snapshot_id": self.snapshot_id,
                    "created_at": utc_now(),
                    "as_of": as_of,
                    "providers": providers,
                    "schema_version": schema_version,
                    "entries": len(self._index),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return path


class WeatherSource(Protocol):
    def forecast(self, district: str, checkin: str, checkout: str) -> dict[str, Any]: ...


class TrafficSource(Protocol):
    def route(
        self,
        district: str,
        origin: str | None = None,
        destination: str | None = None,
        depart_at: str | None = None,
    ) -> dict[str, Any]: ...


class EventSource(Protocol):
    def search(
        self,
        district: str,
        start: str,
        end: str,
        category: str | None = None,
    ) -> dict[str, Any]: ...


class HotelSource(Protocol):
    def search(self, **kwargs: Any) -> dict[str, Any]: ...


def fetch_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout_s: float = 20.0,
    retries: int = 2,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any]:
    """GET (or POST JSON when ``json_body`` is given) with bounded retries.

    Retries 429/5xx/timeouts; other 4xx responses fail immediately.
    ``transport`` is injectable for tests so no network call is needed.
    """
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            client_kwargs: dict[str, Any] = {"timeout": timeout_s}
            if transport is not None:
                client_kwargs["transport"] = transport
            with httpx.Client(**client_kwargs) as client:
                if json_body is not None:
                    response = client.post(
                        url, params=params, headers=headers, json=json_body
                    )
                else:
                    response = client.get(url, params=params, headers=headers)
            if response.status_code == 429:
                raise SourceError("rate limited (429)")
            if response.status_code >= 500:
                raise SourceError(f"upstream error ({response.status_code})")
            if response.status_code >= 400:
                raise SourceError(
                    f"request failed ({response.status_code}): {response.text[:200]}"
                )
            try:
                data = response.json()
            except ValueError as exc:
                raise SourceError("response is not valid JSON") from exc
            if not isinstance(data, dict):
                raise SourceError("response is not a JSON object")
            return data
        except httpx.HTTPError as exc:
            last_error = exc
        except SourceError as exc:
            message = str(exc)
            if "rate limited" not in message and "upstream error" not in message:
                raise
            last_error = exc
        if attempt < retries:
            time.sleep(0.5 * (2**attempt))
    raise SourceError(str(last_error) if last_error else "unknown source error")


def record_or_replay(
    store: SnapshotStore | None,
    key: str,
    fetch: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """Replay a fixture when available, otherwise fetch (and record if enabled)."""
    if store is not None and not store.record:
        return store.get(key)
    payload = fetch()
    if store is not None and store.record:
        store.put(key, payload)
    return payload
