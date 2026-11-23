from __future__ import annotations

from stay_agent.judge import (
    LLMJudge,
    PairwiseJudge,
    calibrate,
    cohens_kappa,
    icc_1_1,
    parse_choice,
    pearson,
    position_bias,
    pairwise_position_bias,
    quadratic_weighted_kappa,
    spearman,
)
from stay_agent.llm import LLMResponse


def test_kappa_perfect_agreement():
    assert cohens_kappa(["a", "b", "a"], ["a", "b", "a"]) == 1.0


def test_kappa_known_disagreement():
    # 2 agreements out of 4; expected agreement 0.5 -> kappa 0.0
    assert cohens_kappa(["a", "b", "a", "b"], ["a", "b", "b", "a"]) == 0.0


def test_spearman_monotonic():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0


def test_pearson_constant_is_zero():
    assert pearson([1, 1, 1], [1, 2, 3]) == 0.0


def test_icc_high_reliability():
    value = icc_1_1([[1.0, 1.1], [2.0, 1.9], [3.0, 3.2], [4.0, 3.8]])
    assert value > 0.9


def test_position_bias():
    result = position_bias([("A", "A"), ("A", "B"), ("B", "B")])
    assert result["n"] == 3
    assert result["flip_rate"] == 0.3333
    assert result["first_position_rate"] == 0.6667


def test_quadratic_weighted_kappa():
    assert quadratic_weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == 1.0
    value = quadratic_weighted_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 4])
    assert 0.0 < value < 1.0


def test_calibrate_includes_kappa_and_qwk():
    result = calibrate([1, 2, 3, 4, 5], [1, 2, 3, 4, 4])

    assert result["n"] == 5
    assert result["spearman"] == 0.9747
    assert "cohens_kappa" in result
    assert "quadratic_weighted_kappa" in result


def test_parse_choice():
    assert parse_choice('{"winner": "A", "rationale": "x"}') == "A"
    assert parse_choice("B 更好") == "B"
    assert parse_choice("两者平局") == "tie"
    assert parse_choice("无法判断") == "tie"
    assert parse_choice('```json\n{"winner": "B"}\n```') == "B"


def test_judge_parses_fenced_json():
    judge = LLMJudge(StubLLM(['```json\n{"score": 4, "rationale": "ok"}\n```']))

    result = judge.score("task", "answer")

    assert result["score"] == 4
    assert result["rationale"] == "ok"


class StubLLM:
    model = "stub"

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)

    def chat(self, messages, tools) -> LLMResponse:
        return LLMResponse(content=self.replies.pop(0))


def test_pairwise_judge_maps_swapped_order_back():
    judge = PairwiseJudge(StubLLM(['{"winner": "A"}', '{"winner": "B"}']))

    stats = pairwise_position_bias(
        judge,
        [{"task": "t", "answer_a": "a", "answer_b": "b"}],
    )

    assert stats["n"] == 1
    assert stats["flip_rate"] == 0.0
    assert stats["first_position_rate"] == 0.5
    assert stats["details"][0]["judgment_ab"] == "A"
    assert stats["details"][0]["judgment_ba"] == "A"


def test_pairwise_judge_detects_first_position_bias():
    judge = PairwiseJudge(StubLLM(["A", "A"]))

    stats = pairwise_position_bias(
        judge,
        [{"task": "t", "answer_a": "a", "answer_b": "b"}],
    )

    assert stats["flip_rate"] == 1.0
    assert stats["first_position_rate"] == 1.0
