"""Regression tests: CLI commands must initialize a fresh SQLite database.

CI checks out a clean tree without ``data/stay.db``. The eval/run commands used
to query the ``hotels`` table before ``init_db`` created it, so they crashed
with ``sqlite3.OperationalError: no such table: hotels``.
"""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

import stay_agent.cli as cli_module
from stay_agent.cli import app
from stay_agent.db import connect

REPO_ROOT = Path(__file__).resolve().parents[1]


class _StubReport:
    pass_at_1 = 1.0
    pass_at_1_ci = (1.0, 1.0)
    pass_at_k = 1.0
    total_cost_cny = 0.0


def _prepare_fresh_data_dir(tmp_path: Path) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    seed_file = REPO_ROOT / "data" / "seed_hotels.json"
    (data_dir / "seed_hotels.json").write_bytes(seed_file.read_bytes())
    return data_dir


def _use_temp_paths(tmp_path: Path, monkeypatch, data_dir: Path) -> Path:
    db_path = data_dir / "fresh.db"
    monkeypatch.setenv("STAY_DATA_DIR", str(data_dir))
    monkeypatch.setenv("STAY_OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("STAY_TRACE_DIR", str(tmp_path / "traces"))
    monkeypatch.setenv("STAY_DB_PATH", str(db_path))
    assert not db_path.exists()
    return db_path


def test_eval_initializes_fresh_database(tmp_path, monkeypatch):
    data_dir = _prepare_fresh_data_dir(tmp_path)
    db_path = _use_temp_paths(tmp_path, monkeypatch, data_dir)

    def fake_run_suite(factory, suite, **kwargs):
        return _StubReport(), []

    monkeypatch.setattr(cli_module, "run_suite", fake_run_suite)

    result = CliRunner().invoke(
        app, ["eval", "--suite", "scenarios", "--out", str(tmp_path / "eval.json")]
    )

    assert result.exit_code == 0, result.output
    conn = connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]
    finally:
        conn.close()
    assert count > 0
