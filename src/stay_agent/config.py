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
    model: str = "deepseek-chat"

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

    @property
    def database_path(self) -> Path:
        return self.db_path or (self.data_dir / "stay.db")

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.output_dir, self.trace_dir):
            path.mkdir(parents=True, exist_ok=True)
