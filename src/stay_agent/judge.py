from __future__ import annotations

import json
from collections import Counter
from typing import Any, Iterable, Sequence

from .llm import LLMClient


def cohens_kappa(a: Sequence[Any], b: Sequence[Any]) -> float:
    if len(a) != len(b) or not a:
        raise ValueError("a and b must be non-empty and the same length")
    n = len(a)
    po = sum(1 for x, y in zip(a, b) if x == y) / n
    counts_a = Counter(a)
    counts_b = Counter(b)
    pe = sum(counts_a[label] * counts_b[label] for label in set(counts_a) | set(counts_b)) / (n * n)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return round((po - pe) / (1 - pe), 4)


def pearson(x: Sequence[float], y: Sequence[float]) -> float:
    if len(x) != len(y) or len(x) < 2:
        raise ValueError("x and y must have the same length >= 2")
    mx, my = sum(x) / len(x), sum(y) / len(y)
    num = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y))
    den_x = sum((xi - mx) ** 2 for xi in x) ** 0.5
    den_y = sum((yi - my) ** 2 for yi in y) ** 0.5
    if den_x == 0 or den_y == 0:
        return 0.0
    return round(num / (den_x * den_y), 4)


def _ranks(values: Sequence[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg_rank = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1
    return ranks


def spearman(x: Sequence[float], y: Sequence[float]) -> float:
    return pearson(_ranks(x), _ranks(y))


def icc_1_1(matrix: Sequence[Sequence[float]]) -> float:
    """One-way random-effects ICC(1,1) for rows=subjects, cols=measurements."""
    if not matrix or len(matrix[0]) < 2:
        raise ValueError("matrix must have at least 2 measurements per subject")
    n = len(matrix)
    k = len(matrix[0])
    if any(len(row) != k for row in matrix):
        raise ValueError("matrix must be rectangular")
    grand = sum(sum(row) for row in matrix) / (n * k)
    row_means = [sum(row) / k for row in matrix]
    ssb = k * sum((m - grand) ** 2 for m in row_means)
    ssw = sum((x - row_means[i]) ** 2 for i, row in enumerate(matrix) for x in row)
    msb = ssb / (n - 1)
    msw = ssw / (n * (k - 1))
    denom = msb + (k - 1) * msw
    if denom == 0:
        return 0.0
    return round((msb - msw) / denom, 4)


def position_bias(pairs: Iterable[tuple[str, str]]) -> dict[str, float]:
    """Given (judgment_ab, judgment_ba), report consistency and first-position rate.

    judgment values are "A", "B" or "tie" referring to the original labels.
    A consistent judge gives the same winner in both orders.
    """
    pairs = list(pairs)
    if not pairs:
        return {"n": 0, "flip_rate": 0.0, "first_position_rate": 0.0}
    flips = sum(1 for ab, ba in pairs if ab != ba)
    first = sum(1 for ab, ba in pairs if (ab == "A" and ba == "B") or (ba == "A" and ab == "B"))
    return {
        "n": len(pairs),
        "flip_rate": round(flips / len(pairs), 4),
        "first_position_rate": round(first / len(pairs), 4),
    }


class LLMJudge:
    """Stub judge: asks an LLM for a 1-5 score with a short rationale."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def score(self, task: str, answer: str, reference: str | None = None) -> dict[str, Any]:
        prompt = (
            "你是严格的评审。请按 1-5 分评价回答质量，1=不可用，5=优秀。"
            "只输出 JSON：{\"score\": 1-5, \"rationale\": \"一句话\"}。\n"
            f"任务：{task}\n回答：{answer}\n参考：{reference or '无'}"
        )
        response = self.llm.chat([{"role": "user", "content": prompt}], [])
        text = response.content or "{}"
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = {"score": None, "rationale": text}
        return data


def calibrate(judge_scores: Sequence[float], human_scores: Sequence[float]) -> dict[str, float]:
    if len(judge_scores) != len(human_scores):
        raise ValueError("score lists must have the same length")
    return {
        "pearson": pearson(judge_scores, human_scores),
        "spearman": spearman(judge_scores, human_scores),
        "icc_1_1": icc_1_1([[j, h] for j, h in zip(judge_scores, human_scores)]),
    }
