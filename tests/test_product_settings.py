from __future__ import annotations

from stay_agent.config import Settings


def test_product_settings_defaults():
    settings = Settings(_env_file=None)
    assert settings.bocha_api_key == ""
    assert settings.bocha_base_url == "https://api.bocha.cn"
    assert settings.hotel_price_provider == "serpapi"
    assert settings.product_web_results == 6
    assert settings.product_max_pages == 3
