from __future__ import annotations

import json

from typer.testing import CliRunner

from stay_agent.cli import app


def _use_tmp_env(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("STAY_CACHE_DB_PATH", str(tmp_path / "ops.db"))
    monkeypatch.setenv("STAY_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STAY_OUTPUT_DIR", str(tmp_path / "outputs"))
    monkeypatch.setenv("STAY_TRACE_DIR", str(tmp_path / "traces"))


def _result_text(result) -> str:
    """Combine stdout and stderr across Click versions with/without mix_stderr."""
    text = result.output
    try:
        stderr = result.stderr
    except (AttributeError, ValueError):
        stderr = ""
    return text + (stderr or "")


def test_cache_stats_json(tmp_path, monkeypatch):
    _use_tmp_env(tmp_path, monkeypatch)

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


def test_cache_stats_unavailable_database(tmp_path, monkeypatch):
    _use_tmp_env(tmp_path, monkeypatch)
    bad_db = tmp_path / "bad.db"
    bad_db.write_bytes(b"not a sqlite database")
    monkeypatch.setenv("STAY_CACHE_DB_PATH", str(bad_db))

    result = CliRunner().invoke(app, ["cache", "stats", "--json"])

    assert result.exit_code == 1
    assert "cache stats unavailable" in _result_text(result)


def test_cache_stats_human_output(tmp_path, monkeypatch):
    _use_tmp_env(tmp_path, monkeypatch)

    result = CliRunner().invoke(app, ["cache", "stats"])

    assert result.exit_code == 0, _result_text(result)
    assert "cache entries=" in result.output
    assert "research today" in result.output
