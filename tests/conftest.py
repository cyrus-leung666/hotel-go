from __future__ import annotations

from pathlib import Path

import pytest

from stay_agent.config import Settings
from stay_agent.db import connect, seed

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_FILE = REPO_ROOT / "data" / "seed_hotels.json"


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    s = Settings(
        data_dir=tmp_path / "data",
        output_dir=tmp_path / "outputs",
        trace_dir=tmp_path / "traces",
        db_path=tmp_path / "data" / "stay.db",
        fake_llm=True,
    )
    s.ensure_dirs()
    conn = connect(s.database_path)
    seed(conn, SEED_FILE)
    conn.close()
    return s


@pytest.fixture
def conn(settings: Settings):
    connection = connect(settings.database_path)
    yield connection
    connection.close()
