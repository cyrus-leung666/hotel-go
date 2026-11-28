from __future__ import annotations

from ..config import Settings


def web_settings(base: Settings | None = None) -> Settings:
    """Derive product-research settings for the web app.

    Returns a copy so the caller's Settings (and `.env` values) are never
    mutated. Replay forces the deterministic template card; live defaults to
    the real LLM unless ``STAY_WEB_FAKE_LLM=true``.
    """
    settings = (base or Settings()).model_copy(deep=True)
    source = settings.web_data_source
    if source not in ("replay", "live"):
        raise ValueError("STAY_WEB_DATA_SOURCE must be replay or live")
    settings.data_source = source
    if source == "replay":
        settings.snapshot_id = settings.web_snapshot_id
        settings.fake_llm = True
    else:
        settings.snapshot_id = None
        settings.fake_llm = (
            settings.web_fake_llm if settings.web_fake_llm is not None else False
        )
    return settings


def cors_origins(settings: Settings) -> list[str]:
    return [item.strip() for item in settings.web_cors_origins.split(",") if item.strip()]
