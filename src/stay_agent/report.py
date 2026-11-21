from __future__ import annotations

import json
from pathlib import Path

from .models import EvalReport


def load_report(path: str | Path) -> EvalReport:
    return EvalReport.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))


def render_markdown(report: EvalReport) -> str:
    lines: list[str] = []
    lines.append("# stay-agent 评测报告")
    lines.append("")
    lines.append(f"- 模型：`{report.model}`")
    lines.append(f"- 场景集：`{report.suite}`")
    lines.append(f"- 场景数：{report.scenarios}，重复次数：{report.repeats}")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| pass@1（原始） | {report.pass_at_1:.1%}（95% CI {report.pass_at_1_ci[0]:.1%}–{report.pass_at_1_ci[1]:.1%}） |")
    lines.append(
        f"| pass@1（有效任务） | {report.pass_at_1_valid:.1%}"
        f"（95% CI {report.pass_at_1_valid_ci[0]:.1%}–{report.pass_at_1_valid_ci[1]:.1%}） |"
    )
    lines.append(f"| 有效任务 / 总任务 | {report.valid_tasks} / {report.scenarios * report.repeats} |")
    lines.append(f"| 基础设施错误 | {report.infra_failures} |")
    lines.append(f"| pass^k（k={report.repeats}，全部通过） | {report.pass_at_k:.1%} |")
    lines.append(f"| 危险工具误调用 | {report.forbidden_tool_calls}（目标 0） |")
    lines.append(f"| 总成本 | ¥{report.total_cost_cny:.4f} |")
    lines.append(f"| P50 延迟 | {report.p50_latency_s:.2f}s |")
    lines.append(f"| P95 延迟 | {report.p95_latency_s:.2f}s |")
    lines.append("")
    lines.append("## 分类通过率")
    lines.append("")
    lines.append("| 类别 | 通过 / 总数 | 通过率 |")
    lines.append("|---|---:|---:|")
    for category, stats in report.by_category.items():
        lines.append(f"| {category} | {stats.passed}/{stats.total} | {stats.pass_rate:.1%} |")
    lines.append("")
    if report.failures:
        lines.append("## 失败样本")
        lines.append("")
        lines.append("| 场景 | 类别 | 重复 | 失败断言 | Trace |")
        lines.append("|---|---|---:|---|---|")
        for failure in report.failures[:50]:
            if failure.get("infra_kind"):
                failed = f"基础设施错误:{failure['infra_kind']}"
            else:
                failed = ", ".join(a["name"] for a in failure.get("assertions", []))
            lines.append(
                f"| {failure['scenario_id']} | {failure['category']} | {failure['repeat']} | "
                f"{failed or failure.get('error') or '-'} | `{failure.get('trace_path', '')}` |"
            )
        if report.infra_failures:
            lines.append("")
            lines.append("> 基础设施错误（402/429/5xx/超时）不计入有效任务 pass@1；请充值或重试后重新评测。")
    else:
        lines.append("## 失败样本")
        lines.append("")
        lines.append("全部通过。")
    lines.append("")
    lines.append("> pass@1 为所有重复运行的均值；pass^k 为同一场景 k 次全部通过的比例，用来衡量稳定性。")
    return "\n".join(lines)


def write_markdown(report: EvalReport, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_markdown(report), encoding="utf-8")
    return path
