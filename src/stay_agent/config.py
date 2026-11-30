from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="STAY_",
        extra="ignore",
    )

    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"

    # Safe default: deterministic scripted LLM, no network calls.
    fake_llm: bool = True

    max_steps: int = 6
    timeout_s: float = 30.0
    cost_cap_cny: float = 0.05
    rate_limit_per_day: int = 20

    data_dir: Path = Path("data")
    output_dir: Path = Path("outputs")
    trace_dir: Path = Path("traces")
    db_path: Path | None = None

    # Data source: synthetic (default), live (real APIs), replay (snapshots).
    data_source: str = "synthetic"
    snapshot_dir: Path = Path("data/snapshots")
    snapshot_id: str | None = None
    record_snapshot: bool = False
    synthetic_context_path: Path = Path("data/synthetic_context.json")

    # Free-tier provider keys. Never commit .env.
    serpapi_api_key: str = ""
    amap_api_key: str = ""
    qweather_api_key: str = ""
    weather_provider: str = "open_meteo"

    # Product MVP: Bocha web search + research pipeline settings.
    bocha_api_key: str = ""
    bocha_base_url: str = "https://api.bocha.cn"
    hotel_price_provider: str = "serpapi"
    product_web_results: int = 6
    product_max_pages: int = 3

    # Web MVP (FastAPI + Next.js).
    web_data_source: str = "replay"
    web_snapshot: str = "product-2026-11-28"
    web_fake_llm: bool | None = None
    web_db_path: Path | None = None
    web_max_workers: int = 2
    web_example_card: Path = Path("docs/examples/card-shanghai.json")
    web_default_brief: Path = Path("briefs/shanghai.json")
    web_cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Provider cache + quota guardrails (live mode only).
    cache_db_path: Path = Path("data/cache.db")
    cache_enabled: bool = True
    serpapi_monthly_budget: int = 240
    bocha_monthly_budget: int = 300
    deepseek_monthly_budget_cny: float = 20.0
    research_daily_cap: int = 30
    cache_lease_wait_s: float = 10.0
    serpapi_quota_sync: bool = True

    @property
    def database_path(self) -> Path:
        return self.db_path or (self.data_dir / "stay.db")

    @property
    def web_database_path(self) -> Path:
        return self.web_db_path or (self.data_dir / "web.db")

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.output_dir, self.trace_dir):
            path.mkdir(parents=True, exist_ok=True)
