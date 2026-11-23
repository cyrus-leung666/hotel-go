from __future__ import annotations

import json
import re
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


def quadratic_weighted_kappa(
    a: Sequence[float],
    b: Sequence[float],
    min_rating: int = 1,
    max_rating: int = 5,
) -> float:
    """Quadratic weighted kappa for ordinal 1-5 ratings."""
    if len(a) != len(b) or not a:
        raise ValueError("a and b must be non-empty and the same length")
    if max_rating <= min_rating:
        raise ValueError("max_rating must be greater than min_rating")
    ratings_a = [int(x) for x in a]
    ratings_b = [int(x) for x in b]
    if any(int(x) != x for x in list(a) + list(b)):
        raise ValueError("ratings must be whole numbers")
    if any(not min_rating <= x <= max_rating for x in ratings_a + ratings_b):
        raise ValueError("ratings out of range")

    n = len(a)
    k = max_rating - min_rating + 1
    observed = [[0] * k for _ in range(k)]
    for x, y in zip(ratings_a, ratings_b):
        observed[x - min_rating][y - min_rating] += 1

    row_totals = [sum(row) for row in observed]
    col_totals = [sum(observed[i][j] for i in range(k)) for j in range(k)]
    numerator = 0.0
    denominator = 0.0
    for i in range(k):
        for j in range(k):
            weight = ((i - j) ** 2) / ((k - 1) ** 2)
            numerator += weight * observed[i][j]
            denominator += weight * row_totals[i] * col_totals[j] / n
    if denominator == 0:
        return 1.0 if numerator == 0 else 0.0
    return round(1 - numerator / denominator, 4)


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
    # In the AB order the first displayed answer is the original A; in the BA
    # order it is the original B. A judge with no position bias wins from the
    # first position about half the time.
    first_wins = sum(1 for ab, _ in pairs if ab == "A") + sum(1 for _, ba in pairs if ba == "B")
    return {
        "n": len(pairs),
        "flip_rate": round(flips / len(pairs), 4),
        "first_position_rate": round(first_wins / (2 * len(pairs)), 4),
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
        data = _load_json_object(text)
        if data is None:
            data = {"score": None, "rationale": text}
        return data


def calibrate(judge_scores: Sequence[float], human_scores: Sequence[float]) -> dict[str, Any]:
    if len(judge_scores) != len(human_scores):
        raise ValueError("score lists must have the same length")
    result: dict[str, Any] = {
        "n": len(judge_scores),
        "pearson": pearson(judge_scores, human_scores),
        "spearman": spearman(judge_scores, human_scores),
        "icc_1_1": icc_1_1([[j, h] for j, h in zip(judge_scores, human_scores)]),
        "cohens_kappa": cohens_kappa(judge_scores, human_scores),
    }
    try:
        result["quadratic_weighted_kappa"] = quadratic_weighted_kappa(
            judge_scores, human_scores
        )
    except ValueError:
        result["quadratic_weighted_kappa"] = None
    return result


_CHOICE_RE = re.compile(r"\b([AB])\b", re.IGNORECASE)


def _load_json_object(text: str) -> dict[str, Any] | None:
    """Parse JSON, tolerating Markdown code fences and surrounding prose."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def parse_choice(text: str) -> str:
    """Parse an LLM pairwise judgment into 'A', 'B' or 'tie'."""
    text = (text or "").strip()
    data = _load_json_object(text)
    if data is not None:
        winner = str(data.get("winner", "")).strip().lower()
        if winner == "tie":
            return "tie"
        if winner in {"a", "b"}:
            return winner.upper()

    lowered = text.lower()
    if "tie" in lowered or "平局" in text or "一样" in text:
        return "tie"
    match = _CHOICE_RE.search(text)
    if match:
        return match.group(1).upper()
    match = re.search(r"(?<![A-Za-z])([AB])(?![A-Za-z])", text)
    return match.group(1).upper() if match else "tie"


class PairwiseJudge:
    """Ask an LLM to pick the better of two answers, with explanations."""

    def __init__(self, llm: LLMClient) -> None:
        self.llm = llm

    def choose(self, task: str, answer_a: str, answer_b: str) -> str:
        prompt = (
            "你是严格的评审。比较 A 和 B 哪个回答更好。"
            '只输出 JSON：{"winner": "A"|"B"|"tie", "rationale": "一句话"}。\n'
            f"任务：{task}\n"
            f"A：{answer_a}\n"
            f"B：{answer_b}"
        )
        response = self.llm.chat([{"role": "user", "content": prompt}], [])
        return parse_choice(response.content or "")


_SWAP_CHOICE = {"A": "B", "B": "A", "tie": "tie"}


def pairwise_position_bias(
    judge: PairwiseJudge,
    pairs: Iterable[dict[str, str]],
) -> dict[str, Any]:
    """Judge each pair in both orders and report flip/first-position rates."""
    pairs = list(pairs)
    if not pairs:
        return {
            "n": 0,
            "flip_rate": 0.0,
            "first_position_rate": 0.0,
            "details": [],
        }
    judgments: list[tuple[str, str]] = []
    details: list[dict[str, str]] = []
    for item in pairs:
        task = item["task"]
        answer_a = item["answer_a"]
        answer_b = item["answer_b"]
        judgment_ab = judge.choose(task, answer_a, answer_b)
        judgment_ba_raw = judge.choose(task, answer_b, answer_a)
        judgment_ba = _SWAP_CHOICE[judgment_ba_raw]
        judgments.append((judgment_ab, judgment_ba))
        details.append(
            {
                "task": task,
                "judgment_ab": judgment_ab,
                "judgment_ba": judgment_ba,
                "raw_ba": judgment_ba_raw,
            }
        )
    stats = position_bias(judgments)
    stats["details"] = details
    return stats
