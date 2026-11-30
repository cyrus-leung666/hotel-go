from __future__ import annotations

import unicodedata

from stay_agent.product.cache import CacheKey, canonical_args
from stay_agent.sources.base import snapshot_key


def test_canonical_args_ignore_dict_order_and_unicode_form():
    a = {"city": "Café", "dates": {"end": "2026-12-07", "start": "2026-12-05"}}
    b = {"dates": {"start": "2026-12-05", "end": "2026-12-07"}, "city": unicodedata.normalize("NFD", "Café")}
    assert canonical_args(a) == canonical_args(b)


def test_cache_key_is_stable_and_namespaced():
    args = {"city": "上海", "checkin": "2026-12-05", "checkout": "2026-12-07"}
    one = CacheKey.build("serpapi-google-hotels", "search", args)
    two = CacheKey.build("serpapi-google-hotels", "search", dict(args))
    assert one.digest == two.digest
    assert one.namespace == "stay-agent.provider-cache"
    assert one.version == 1


def test_cache_key_differs_by_provider_operation_and_version():
    args = {"query": "上海 酒店"}
    base = CacheKey.build("bocha", "web-search", args)
    assert base.digest != CacheKey.build("bocha", "web-search", args, version=2).digest
    assert base.digest != CacheKey.build("article", "web-search", args).digest
    assert base.digest != CacheKey.build("bocha", "fetch", args).digest


def test_cache_key_never_collides_with_snapshot_key():
    args = {"city": "上海", "checkin": "2026-12-05", "checkout": "2026-12-07"}
    assert CacheKey.build("open-meteo-weather", "forecast", args).digest != snapshot_key(
        "open-meteo-city", "forecast", args
    )
