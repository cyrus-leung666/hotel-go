from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from .judge import (
    LLMJudge,
    PairwiseJudge,
    calibrate,
    pairwise_position_bias,
    parse_choice,
)
from .models import Scenario

LABEL_FIELDS = ["id", "task", "answer", "reference", "human_score"]
PAIR_FIELDS = ["pair_id", "task", "answer_a", "answer_b", "human_choice"]


def load_rows(path: str | Path) -> list[dict[str, Any]]:
    path = Path(path)
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as fh:
            return [
                row for row in csv.DictReader(fh)
                if any(value and value.strip() for value in row.values())
            ]
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _score(value: Any, field: str, row_id: Any) -> int:
    try:
        score = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"row {row_id}: {field} must be an integer 1-5") from exc
    if not 1 <= score <= 5:
        raise ValueError(f"row {row_id}: {field} must be 1-5, got {score}")
    return score


def run_calibration(
    rows: Sequence[dict[str, Any]],
    judge: LLMJudge,
    pairs: Sequence[dict[str, str]] | None = None,
    pair_judge: PairwiseJudge | None = None,
) -> dict[str, Any]:
    judge_scores: list[int] = []
    human_scores: list[int] = []
    samples: list[dict[str, Any]] = []

    for row in rows:
        row_id = row.get("id", "?")
        human_score = _score(row.get("human_score"), "human_score", row_id)
        judged = judge.score(
            str(row.get("task", "")),
            str(row.get("answer", "")),
            str(row["reference"]) if row.get("reference") else None,
        )
        judge_score = _score(judged.get("score"), "judge score", row_id)
        judge_scores.append(judge_score)
        human_scores.append(human_score)
        samples.append(
            {
                "id": row_id,
                "human_score": human_score,
                "judge_score": judge_score,
                "rationale": judged.get("rationale", ""),
            }
        )

    result: dict[str, Any] = {
        "n": len(rows),
        "metrics": calibrate(judge_scores, human_scores),
        "samples": samples,
    }
    if pairs:
        if pair_judge is None:
            raise ValueError("pair_judge is required when pairs are provided")
        bias = pairwise_position_bias(pair_judge, pairs)
        labeled: list[tuple[str, str]] = []
        for pair, detail in zip(pairs, bias["details"]):
            choice = str(pair.get("human_choice", "")).strip()
            if choice:
                human = parse_choice(choice)
                if human in {"A", "B", "tie"}:
                    labeled.append((human, detail["judgment_ab"]))
        bias["human_agreement"] = (
            round(
                sum(1 for human, judge_choice in labeled if human == judge_choice)
                / len(labeled),
                4,
            )
            if labeled
            else None
        )
        result["position_bias"] = bias
    return result


def render_calibration_markdown(result: dict[str, Any]) -> str:
    metrics = result["metrics"]
    lines = [
        "# stay-agent Judge 校准",
        "",
        f"- 样本数：{result['n']}",
        "",
        "## 指标",
        "",
        "| 指标 | 数值 |",
        "|---|---:|",
        f"| n | {metrics['n']} |",
        f"| Pearson | {metrics['pearson']:.4f} |",
        f"| Spearman | {metrics['spearman']:.4f} |",
        f"| ICC(1,1) | {metrics['icc_1_1']:.4f} |",
        f"| Cohen's kappa | {metrics['cohens_kappa']:.4f} |",
    ]
    qwk = metrics.get("quadratic_weighted_kappa")
    lines.append(
        f"| 二次加权 kappa | {qwk:.4f} |" if qwk is not None else "| 二次加权 kappa | N/A |"
    )

    lines.extend([
        "",
        "## 标注员 vs Judge",
        "",
        "| 样本 | 标注员 | Judge | 理由 |",
        "|---|---:|---:|---|",
    ])
    for sample in result["samples"]:
        rationale = str(sample.get("rationale", "")).replace("|", "\\|")
        lines.append(
            f"| {sample['id']} | {sample['human_score']} | "
            f"{sample['judge_score']} | {rationale} |"
        )

    if "position_bias" in result:
        bias = result["position_bias"]
        lines.extend([
            "",
            "## 位置偏差",
            "",
            f"- 配对数：{bias['n']}",
            f"- 翻转率：{bias['flip_rate']:.1%}",
            f"- 首选位置胜出率：{bias['first_position_rate']:.1%}",
        ])
        if bias.get("human_agreement") is not None:
            lines.append(f"- 与标注员成对偏好一致率：{bias['human_agreement']:.1%}")

    lines.append("")
    return "\n".join(lines)


def write_calibration_json(result: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def write_calibration_markdown(result: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_calibration_markdown(result), encoding="utf-8")
    return path


def load_results(path: str | Path) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            results.append(json.loads(line))
    return results


def load_trace_results(
    traces_dir: str | Path,
    scenarios: dict[str, Scenario],
    failure_ids: set[str] | None = None,
    model: str = "deepseek-flash",
    before: str | None = None,
) -> list[dict[str, Any]]:
    """Rebuild per-scenario results from real trace files.

    This avoids a second API run for judge samples. Traces are matched to
    scenarios by the exact user prompt; the latest trace per scenario wins.
    `before` (ISO timestamp) can select an earlier model version.
    """
    cutoff = datetime.fromisoformat(before) if before else None
    by_user = {scenario.user: scenario for scenario in scenarios.values()}
    failure_ids = failure_ids or set()
    latest: dict[str, tuple[float, dict[str, Any]]] = {}

    for path in Path(traces_dir).glob("*.jsonl"):
        events = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        start = next((event for event in events if event.get("event") == "start"), None)
        if start is None or start.get("data", {}).get("model") != model:
            continue
        if cutoff is not None:
            try:
                started_at = datetime.fromisoformat(start.get("ts", ""))
            except ValueError:
                continue
            if started_at > cutoff:
                continue
        messages = start.get("data", {}).get("messages") or []
        user = next(
            (message.get("content") for message in messages if message.get("role") == "user"),
            None,
        )
        scenario = by_user.get(user)
        if scenario is None:
            continue
        final = next(
            (event for event in reversed(events) if event.get("event") == "final"),
            None,
        )
        answer = (final or {}).get("data", {}).get("answer", "")
        if not answer.strip():
            continue
        latest[scenario.id] = (
            path.stat().st_mtime,
            {
                "scenario_id": scenario.id,
                "category": scenario.category,
                "passed": scenario.id not in failure_ids,
                "answer": answer,
            },
        )

    return [row for _, row in sorted(latest.values(), key=lambda item: item[0])]


def _reference(scenario: Scenario) -> str:
    for step in scenario.script:
        if "final" in step:
            return str(step["final"])
    return ""


def select_judge_samples(
    results: Sequence[dict[str, Any]],
    scenarios: dict[str, Scenario],
    n: int = 20,
) -> list[dict[str, Any]]:
    unique: dict[str, dict[str, Any]] = {}
    for result in results:
        scenario_id = result.get("scenario_id")
        if not scenario_id or scenario_id in unique:
            continue
        if not (result.get("answer") or "").strip():
            continue
        unique[scenario_id] = result

    items = list(unique.values())
    failed = [item for item in items if not item.get("passed")]
    passed = [item for item in items if item.get("passed")]
    half = n // 2
    selected = failed[:half] + passed[: n - len(failed[:half])]
    if len(selected) < n:
        chosen = {item["scenario_id"] for item in selected}
        selected += [item for item in items if item["scenario_id"] not in chosen][: n - len(selected)]
    selected.sort(key=lambda item: (item.get("category", ""), item["scenario_id"]))

    samples: list[dict[str, Any]] = []
    for item in selected[:n]:
        scenario = scenarios.get(item["scenario_id"])
        if scenario is None:
            continue
        samples.append(
            {
                "id": item["scenario_id"],
                "task": scenario.user,
                "answer": item["answer"],
                "reference": _reference(scenario),
                "category": item.get("category", ""),
                "passed": bool(item.get("passed")),
            }
        )
    return samples


def write_label_csv(samples: Sequence[dict[str, Any]], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=LABEL_FIELDS)
        writer.writeheader()
        for sample in samples:
            writer.writerow({
                "id": sample["id"],
                "task": sample["task"],
                "answer": sample["answer"],
                "reference": sample["reference"],
                "human_score": "",
            })
    return path


def write_pair_csv(samples: Sequence[dict[str, Any]], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pairs = [sample for sample in samples if sample.get("reference")]
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=PAIR_FIELDS)
        writer.writeheader()
        for index, sample in enumerate(pairs[: max(1, len(samples) // 2)], start=1):
            writer.writerow({
                "pair_id": f"p{index:02d}",
                "task": sample["task"],
                "answer_a": sample["answer"],
                "answer_b": sample["reference"],
                "human_choice": "",
            })
    return path
