import json
import re
from datetime import date, timedelta

import pytest
from typer.testing import CliRunner

import stay_agent.cli as cli_module
from stay_agent.cli import app
from stay_agent.config import Settings
from stay_agent.product.pipeline import STEP_TIMEOUTS, ResearchOutcome, StepResult
from stay_agent.product.service import (
    PROVIDER_TIMEOUTS,
    _snapshot_has_provider,
    build_snapshot_store,
)
from stay_agent.sources.base import SnapshotStore

TODAY = date.today()

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text: str) -> str:
    """Strip ANSI styles so assertions work with and without forced color."""
    return _ANSI.sub("", text)


def _brief_payload(city="上海"):
    return {
        "city": city,
        "checkin": (TODAY + timedelta(days=10)).isoformat(),
        "checkout": (TODAY + timedelta(days=12)).isoformat(),
        "budget_per_night": 800,
    }


def _write_brief(tmp_path, city="上海"):
    path = tmp_path / "brief.json"
    path.write_text(
        json.dumps(_brief_payload(city), ensure_ascii=False), encoding="utf-8"
    )
    return path


class FakeCard:
    card_id = "card_test"

    def model_dump(self, mode="json"):
        return {"card_id": self.card_id}


def _patch_service(monkeypatch, outcome):
    class _Service:
        def __init__(self, settings):
            self.settings = settings

        def research(self, brief):
            return outcome

    monkeypatch.setattr(cli_module, "ResearchService", _Service)


def test_research_rejects_unknown_city(tmp_path):
    path = _write_brief(tmp_path, city="北京")

    result = CliRunner().invoke(app, ["research", "--brief", str(path)])

    assert result.exit_code != 0
    assert "unsupported city" in _plain(result.output)


def test_research_failed_exits_nonzero_with_steps(tmp_path, monkeypatch):
    outcome = ResearchOutcome(
        status="failed",
        card=None,
        steps=[
            StepResult(
                step="hotels",
                status="failed",
                error="boom",
                retryable=True,
                next_action="稍后重试",
            )
        ],
        error="酒店价格不可用：boom",
        next_action="稍后重试",
    )
    _patch_service(monkeypatch, outcome)

    result = CliRunner().invoke(
        app, ["research", "--brief", str(_write_brief(tmp_path))]
    )

    assert result.exit_code == 1
    data = json.loads(result.output)
    assert data["status"] == "failed"
    assert data["card"] is None
    assert data["steps"][0]["step"] == "hotels"
    assert data["next_action"] == "稍后重试"


def test_research_partial_output_includes_status_and_steps(tmp_path, monkeypatch):
    outcome = ResearchOutcome(
        status="partial",
        card=FakeCard(),
        steps=[
            StepResult(step="hotels", status="ok"),
            StepResult(
                step="weather",
                status="failed",
                error="down",
                retryable=True,
                next_action="稍后重试",
            ),
        ],
    )
    _patch_service(monkeypatch, outcome)
    out = tmp_path / "card.json"

    result = CliRunner().invoke(
        app,
        ["research", "--brief", str(_write_brief(tmp_path)), "--out", str(out)],
    )

    assert result.exit_code == 0
    assert "status=partial" in _plain(result.output)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["status"] == "partial"
    assert data["card"]["card_id"] == "card_test"
    assert len(data["steps"]) == 2


def test_research_rejects_unknown_source(tmp_path):
    result = CliRunner().invoke(
        app,
        ["research", "--brief", str(_write_brief(tmp_path)), "--source", "synthetic"],
    )
    assert result.exit_code != 0
    assert "unsupported source" in _plain(result.output)


def test_research_requires_snapshot_for_replay(tmp_path):
    result = CliRunner().invoke(
        app, ["research", "--brief", str(_write_brief(tmp_path)), "--source", "replay"]
    )
    assert result.exit_code != 0
    assert "requires --snapshot" in _plain(result.output)


def test_research_requires_snapshot_for_record(tmp_path):
    result = CliRunner().invoke(
        app,
        ["research", "--brief", str(_write_brief(tmp_path)), "--record"],
    )
    assert result.exit_code != 0
    assert "requires --snapshot" in _plain(result.output)


def test_research_replay_rejects_real_llm(tmp_path):
    result = CliRunner().invoke(
        app,
        [
            "research",
            "--brief",
            str(_write_brief(tmp_path)),
            "--source",
            "replay",
            "--snapshot",
            "any",
            "--real",
        ],
    )
    assert result.exit_code != 0
    assert "only supports --fake" in _plain(result.output)


def test_research_real_requires_deepseek_key(tmp_path, monkeypatch):
    class StubSettings:
        deepseek_api_key = ""

    monkeypatch.setattr(cli_module, "Settings", StubSettings)
    result = CliRunner().invoke(
        app, ["research", "--brief", str(_write_brief(tmp_path)), "--real"]
    )
    assert result.exit_code != 0
    assert "requires STAY_DEEPSEEK_API_KEY" in _plain(result.output)


def test_research_reports_missing_brief(tmp_path):
    result = CliRunner().invoke(
        app, ["research", "--brief", str(tmp_path / "missing.json")]
    )
    assert result.exit_code != 0
    assert "cannot read brief" in _plain(result.output)


def test_research_reports_invalid_brief_json(tmp_path):
    path = tmp_path / "brief.json"
    path.write_text("not json", encoding="utf-8")
    result = CliRunner().invoke(app, ["research", "--brief", str(path)])
    assert result.exit_code != 0
    assert "invalid brief JSON" in _plain(result.output)


def test_build_snapshot_store_modes(tmp_path):
    with pytest.raises(ValueError, match="replay mode requires"):
        build_snapshot_store(Settings(data_source="replay", snapshot_dir=tmp_path))

    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "index.jsonl").write_text("", encoding="utf-8")
    store = build_snapshot_store(
        Settings(data_source="replay", snapshot_id="snap", snapshot_dir=tmp_path)
    )
    assert store is not None and store.record is False

    with pytest.raises(ValueError, match="record mode requires"):
        build_snapshot_store(
            Settings(data_source="live", record_snapshot=True, snapshot_dir=tmp_path)
        )
    store = build_snapshot_store(
        Settings(
            data_source="live",
            record_snapshot=True,
            snapshot_id="snap",
            snapshot_dir=tmp_path,
        )
    )
    assert store is not None and store.record is True

    assert (
        build_snapshot_store(Settings(data_source="live", record_snapshot=False))
        is None
    )


def test_snapshot_provider_gate_uses_manifest(tmp_path):
    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(
        json.dumps({"providers": ["serpapi-hotels"]}), encoding="utf-8"
    )
    store = build_snapshot_store(
        Settings(
            data_source="live",
            record_snapshot=True,
            snapshot_id="snap",
            snapshot_dir=tmp_path,
        )
    )
    assert store is not None
    assert _snapshot_has_provider(store, "serpapi-hotels") is True
    assert _snapshot_has_provider(store, "bocha-web") is False


@pytest.mark.parametrize(
    "payload",
    ["[]", "null", '{"providers": "not-a-list"}', "not json"],
)
def test_snapshot_provider_gate_tolerates_bad_manifest(tmp_path, payload):
    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "manifest.json").write_text(payload, encoding="utf-8")
    store = build_snapshot_store(
        Settings(
            data_source="live",
            record_snapshot=True,
            snapshot_id="snap",
            snapshot_dir=tmp_path,
        )
    )
    assert store is not None
    assert _snapshot_has_provider(store, "bocha-web") is True


def test_snapshot_store_record_dedupes_index(tmp_path):
    store = SnapshotStore(tmp_path, "snap", record=True)
    store.put("same-key", {"value": 1})
    store.put("same-key", {"value": 2})
    rows = (tmp_path / "snap" / "index.jsonl").read_text(encoding="utf-8")
    assert len([line for line in rows.splitlines() if line.strip()]) == 1
    assert store.entries == 1


def test_research_replay_pins_snapshot_date(tmp_path, monkeypatch):
    snapshot = tmp_path / "snap"
    snapshot.mkdir()
    (snapshot / "index.jsonl").write_text("", encoding="utf-8")
    (snapshot / "manifest.json").write_text(
        json.dumps({
            "as_of": "2019-12-31T00:00:00+00:00",
            "providers": ["serpapi-hotels"],
        }),
        encoding="utf-8",
    )
    brief = tmp_path / "brief.json"
    brief.write_text(
        json.dumps({
            "city": "上海",
            "checkin": "2020-01-10",
            "checkout": "2020-01-12",
            "budget_per_night": 800,
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    class StubSettings:
        deepseek_api_key = ""
        snapshot_dir = tmp_path

    monkeypatch.setattr(cli_module, "Settings", StubSettings)
    _patch_service(
        monkeypatch,
        ResearchOutcome(
            status="ready",
            card=FakeCard(),
            steps=[StepResult(step="hotels", status="ok")],
        ),
    )

    result = CliRunner().invoke(
        app,
        [
            "research",
            "--brief",
            str(brief),
            "--source",
            "replay",
            "--snapshot",
            "snap",
        ],
    )

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "ready"
    assert data["source"] == "replay"
    assert data["snapshot"] == "snap"


def test_provider_nominal_budgets_fit_step_budgets():
    assert 2 * PROVIDER_TIMEOUTS["hotels"] + 0.5 < STEP_TIMEOUTS["hotels"]
    assert 2 * PROVIDER_TIMEOUTS["weather"] + 0.5 < STEP_TIMEOUTS["weather"]
    assert 3 * (2 * PROVIDER_TIMEOUTS["traffic"] + 0.5) < STEP_TIMEOUTS["traffic"]
    assert 2 * PROVIDER_TIMEOUTS["events"] + 0.5 < STEP_TIMEOUTS["events"]
    assert 2 * PROVIDER_TIMEOUTS["web"] + 0.5 < STEP_TIMEOUTS["web"]
    assert 4 * PROVIDER_TIMEOUTS["page"] < STEP_TIMEOUTS["page"]
    assert 2 * (2 * PROVIDER_TIMEOUTS["synthesize"] + 0.5) < STEP_TIMEOUTS["synthesize"]
