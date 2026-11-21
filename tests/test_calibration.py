from __future__ import annotations

import json

import pytest

from stay_agent.calibration import (
    load_rows,
    load_trace_results,
    render_calibration_markdown,
    run_calibration,
    select_judge_samples,
    write_label_csv,
    write_pair_csv,
)
from stay_agent.judge import PairwiseJudge
from stay_agent.llm import LLMResponse
from stay_agent.models import Scenario


class StubPointwiseJudge:
    def __init__(self, scores: list[int]) -> None:
        self.scores = list(scores)

    def score(self, task: str, answer: str, reference: str | None = None) -> dict:
        return {"score": self.scores.pop(0), "rationale": "stub"}


class StubLLM:
    model = "stub"

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)

    def chat(self, messages, tools) -> LLMResponse:
        return LLMResponse(content=self.replies.pop(0))


def rows() -> list[dict[str, str]]:
    return [
        {"id": "s1", "task": "t1", "answer": "a1", "reference": "r1", "human_score": "5"},
        {"id": "s2", "task": "t2", "answer": "a2", "reference": "r2", "human_score": "4"},
        {"id": "s3", "task": "t3", "answer": "a3", "reference": "r3", "human_score": "3"},
        {"id": "s4", "task": "t4", "answer": "a4", "reference": "r4", "human_score": "2"},
    ]


def test_load_csv_and_jsonl(tmp_path):
    csv_path = tmp_path / "labels.csv"
    csv_path.write_text(
        "id,task,answer,reference,human_score\n"
        "s1,t1,a1,r1,5\n",
        encoding="utf-8-sig",
    )
    jsonl_path = tmp_path / "labels.jsonl"
    jsonl_path.write_text(
        json.dumps(rows()[0], ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    assert load_rows(csv_path)[0]["human_score"] == "5"
    assert load_rows(jsonl_path)[0]["id"] == "s1"


def test_run_calibration_computes_metrics_and_samples():
    result = run_calibration(rows(), StubPointwiseJudge([5, 4, 3, 2]))

    assert result["n"] == 4
    assert result["metrics"]["n"] == 4
    assert result["metrics"]["spearman"] == 1.0
    assert result["metrics"]["quadratic_weighted_kappa"] == 1.0
    assert result["samples"][0]["judge_score"] == 5
    assert result["samples"][0]["human_score"] == 5


def test_run_calibration_includes_position_bias():
    pairs = [{"task": "t", "answer_a": "a", "answer_b": "b"}]
    pair_judge = PairwiseJudge(StubLLM(['{"winner": "A"}', '{"winner": "B"}']))

    result = run_calibration(
        rows(),
        StubPointwiseJudge([5, 4, 3, 2]),
        pairs=pairs,
        pair_judge=pair_judge,
    )

    assert result["position_bias"]["n"] == 1
    assert result["position_bias"]["flip_rate"] == 0.0
    assert result["position_bias"]["human_agreement"] is None


def test_run_calibration_reports_pair_agreement():
    pairs = [{"task": "t", "answer_a": "a", "answer_b": "b", "human_choice": "A"}]
    pair_judge = PairwiseJudge(StubLLM(['{"winner": "A"}', '{"winner": "B"}']))

    result = run_calibration(
        rows(),
        StubPointwiseJudge([5, 4, 3, 2]),
        pairs=pairs,
        pair_judge=pair_judge,
    )

    assert result["position_bias"]["human_agreement"] == 1.0


def test_run_calibration_rejects_out_of_range_human_score():
    bad_rows = rows()
    bad_rows[0]["human_score"] = "9"

    with pytest.raises(ValueError, match="human_score"):
        run_calibration(bad_rows, StubPointwiseJudge([5, 4, 3, 2]))


def test_run_calibration_rejects_invalid_judge_score():
    with pytest.raises(ValueError, match="judge score"):
        run_calibration(rows(), StubPointwiseJudge([6, 4, 3, 2]))


def test_render_calibration_markdown():
    result = run_calibration(rows(), StubPointwiseJudge([5, 4, 3, 2]))
    text = render_calibration_markdown(result)

    assert "# stay-agent Judge 校准" in text
    assert "Spearman" in text
    assert "二次加权 kappa" in text
    assert "| s1 | 5 | 5 |" in text


def test_select_judge_samples_balances_passed_and_failed():
    scenarios = {
        "a": Scenario(id="a", category="normal", user="查 A", script=[{"final": "参考 A"}]),
        "b": Scenario(id="b", category="normal", user="查 B", script=[{"final": "参考 B"}]),
        "c": Scenario(id="c", category="normal", user="查 C", script=[{"final": "参考 C"}]),
    }
    results = [
        {"scenario_id": "a", "category": "normal", "passed": False, "answer": "真实 A"},
        {"scenario_id": "a", "category": "normal", "passed": False, "answer": "重复 A"},
        {"scenario_id": "b", "category": "normal", "passed": True, "answer": "真实 B"},
        {"scenario_id": "c", "category": "normal", "passed": True, "answer": "  "},
    ]

    samples = select_judge_samples(results, scenarios, n=2)

    assert {sample["id"] for sample in samples} == {"a", "b"}
    assert samples[0]["task"] == "查 A"
    assert samples[0]["reference"] == "参考 A"


def test_write_label_and_pair_csv(tmp_path):
    samples = [
        {"id": "a", "task": "查 A", "answer": "真实 A", "reference": "参考 A"},
        {"id": "b", "task": "查 B", "answer": "真实 B", "reference": "参考 B"},
    ]

    labels = write_label_csv(samples, tmp_path / "labels.csv")
    pairs = write_pair_csv(samples, tmp_path / "pairs.csv")

    label_text = labels.read_text(encoding="utf-8-sig")
    assert "human_score" in label_text
    assert "真实 A" in label_text

    pair_text = pairs.read_text(encoding="utf-8-sig")
    assert "human_choice" in pair_text
    assert "参考 A" in pair_text


def _write_trace(
    path,
    model: str,
    user: str,
    answer: str,
    ts: str = "2026-11-21T06:00:00+00:00",
) -> None:
    events = [
        {
            "ts": ts,
            "event": "start",
            "data": {
                "model": model,
                "messages": [{"role": "user", "content": user}],
            },
        },
        {"ts": ts, "event": "final", "data": {"answer": answer}},
    ]
    path.write_text(
        "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n",
        encoding="utf-8",
    )


def test_load_trace_results_matches_user_and_filters_model(tmp_path):
    scenarios = {
        "a": Scenario(id="a", category="normal", user="查 A", script=[{"final": "参考 A"}]),
    }
    traces = tmp_path / "traces"
    traces.mkdir()
    _write_trace(traces / "real.jsonl", "deepseek-chat", "查 A", "真实 A")
    _write_trace(traces / "fake.jsonl", "scripted", "查 A", "脚本 A")

    rows = load_trace_results(
        traces,
        scenarios,
        failure_ids={"a"},
        model="deepseek-chat",
    )

    assert len(rows) == 1
    assert rows[0]["scenario_id"] == "a"
    assert rows[0]["answer"] == "真实 A"
    assert rows[0]["passed"] is False


def test_load_trace_results_before_cutoff(tmp_path):
    scenarios = {
        "a": Scenario(id="a", category="normal", user="查 A", script=[{"final": "参考 A"}]),
    }
    traces = tmp_path / "traces"
    traces.mkdir()
    _write_trace(
        traces / "old.jsonl",
        "deepseek-chat",
        "查 A",
        "旧回答",
        ts="2026-11-21T06:00:00+00:00",
    )
    _write_trace(
        traces / "new.jsonl",
        "deepseek-chat",
        "查 A",
        "新回答",
        ts="2026-11-21T06:30:00+00:00",
    )

    rows = load_trace_results(
        traces,
        scenarios,
        model="deepseek-chat",
        before="2026-11-21T06:15:00+00:00",
    )

    assert len(rows) == 1
    assert rows[0]["answer"] == "旧回答"
