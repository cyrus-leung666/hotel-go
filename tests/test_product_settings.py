from __future__ import annotations

from pathlib import Path

from stay_agent.config import Settings


def test_product_settings_defaults():
    settings = Settings(_env_file=None)
    assert settings.bocha_api_key == ""
    assert settings.bocha_base_url == "https://api.bocha.cn"
    assert settings.hotel_price_provider == "serpapi"
    assert settings.product_web_results == 6
    assert settings.product_max_pages == 3


def test_cache_quota_settings_defaults():
    settings = Settings(_env_file=None)
    assert settings.cache_db_path == Path("data/cache.db")
    assert settings.cache_enabled is True
    assert settings.serpapi_monthly_budget == 240
    assert settings.bocha_monthly_budget == 300
    assert settings.deepseek_monthly_budget_cny == 20.0
    assert settings.research_daily_cap == 30
    assert settings.cache_lease_wait_s == 10.0
    assert settings.serpapi_quota_sync is True


def test_cache_quota_settings_env_override(monkeypatch):
    monkeypatch.setenv("STAY_CACHE_ENABLED", "false")
    monkeypatch.setenv("STAY_CACHE_DB_PATH", "/tmp/custom.db")
    settings = Settings(_env_file=None)
    assert settings.cache_enabled is False
    assert settings.cache_db_path == Path("/tmp/custom.db")
