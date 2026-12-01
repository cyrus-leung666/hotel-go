from __future__ import annotations

import unicodedata

import pytest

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
    cache_key = CacheKey.build("serpapi-google-hotels", "search", args)
    assert cache_key.digest != snapshot_key("serpapi-google-hotels", "search", args)
    assert len(cache_key.digest) == 64


def test_numeric_normalization_is_stable():
    assert CacheKey.build("p", "op", {"n": 2}).digest == CacheKey.build(
        "p", "op", {"n": 2.0}
    ).digest
    assert CacheKey.build("p", "op", {"n": 1.0000000000001}).digest == CacheKey.build(
        "p", "op", {"n": 1}
    ).digest
    nested = {"x": {"n": 0.1}}
    assert CacheKey.build("p", "op", nested).digest == CacheKey.build(
        "p", "op", dict(nested)
    ).digest


def test_large_integral_float_collapses_to_exact_int():
    as_float = CacheKey.build("p", "op", {"n": 1234567890123.0})
    as_int = CacheKey.build("p", "op", {"n": 1234567890123})
    assert as_float.digest == as_int.digest
    assert as_float.args_json == as_int.args_json
    assert canonical_args({"n": 1234567890123.0}) == '{"n":1234567890123}'


def test_canonical_args_normalize_dict_keys():
    assert canonical_args({"café": 1}) == canonical_args(
        {unicodedata.normalize("NFD", "café"): 1}
    )


def test_canonical_args_reject_duplicate_normalized_keys():
    with pytest.raises(TypeError):
        canonical_args({1: "a", "1": "b"})
    with pytest.raises(TypeError):
        canonical_args({"café": 1, unicodedata.normalize("NFD", "café"): 2})


def test_canonical_args_reject_non_finite_floats():
    for value in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(TypeError):
            canonical_args({"n": value})


def test_cache_key_golden_digest():
    # Golden value pins the canonical preimage; changing canonicalization
    # requires bumping CACHE_SCHEMA_VERSION and updating this digest.
    key = CacheKey.build("bocha", "web-search", {"count": 5, "query": "上海 酒店"})
    assert (
        key.digest
        == "823e11d7ffaec19f021b56c4921dab45c2124e94329e2ca4db81f7523e578c6f"
    )
