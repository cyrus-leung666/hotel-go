from __future__ import annotations

from stay_agent.judge import cohens_kappa, icc_1_1, pearson, position_bias, spearman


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
    assert result["first_position_rate"] == 0.3333
