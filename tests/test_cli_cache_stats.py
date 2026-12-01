from __future__ import annotations

import json

from typer.testing import CliRunner

from stay_agent.cli import app


def test_cache_stats_json(tmp_path, monkeypatch):
    monkeypatch.setenv("STAY_CACHE_DB_PATH", str(tmp_path / "ops.db"))
    monkeypatch.setenv("STAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STAY_OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("STAY_TRACE_DIR", str(tmp_path / "traces"))

    result = CliRunner().invoke(app, ["cache", "stats", "--json"])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["quota"]["period"]
    assert {item["provider"] for item in payload["quota"]["providers"]} >= {
        "serpapi",
        "bocha",
        "deepseek",
    }
    assert "entries" in payload["cache"]
