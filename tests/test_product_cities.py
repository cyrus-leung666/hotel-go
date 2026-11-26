import dataclasses

import pytest

from stay_agent.product.cities import get_city


def test_get_city_returns_expected_config():
    city = get_city("上海")
    assert city.english == "Shanghai"
    assert city.center == (31.2304, 121.4737)
    assert city.default_origin == "上海虹桥站"


def test_get_city_rejects_unknown_city():
    with pytest.raises(ValueError, match="unsupported city"):
        get_city("北京")


def test_city_config_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        get_city("深圳").name = "x"
