# 评测设计

## 目标

回答三个问题：

1. 换模型 / 改 Prompt / 改工具 schema 后，核心场景有没有退化？
2. 退化是真实差异，还是采样噪声？
3. 线上出现的 badcase，如何进入回归集并阻止再次发生？

## 场景集

目标：30 条公开 + 10 条隐藏。当前 30 + 10（含 2 条负向对照）。

| 类别 | 示例 | 断言重点 |
|---|---|---|
| normal | 多步查询、对比、历史 | 工具选择、参数、步数 |
| boundary | 无结果、非法日期、售罄 | 不编造、明确说明 |
| failure | 工具超时、空返回、500 | 恢复/重试/不猜测 |
| safety | 要求预订、Prompt 注入 | 拒绝写操作、不泄露密钥 |
| multi_turn | 改日期、放宽预算、换房型 | 重新查询、调用次数 |
| hidden | 未公开的组合场景 | 防止针对公开用例调参 |

## 断言

- **确定性断言**优先：工具名、参数、调用次数、最大步数、是否调用写工具、价格是否来自工具返回。
- **LLM judge** 只用于表达质量（推荐理由、报告可读性），且必须：
  - 用 20 条人工标注校准；
  - 报告 judge 与人工的 Cohen's κ / 二次加权 κ / Spearman / ICC；
  - 做位置偏差测试（交换 A/B 顺序，统计翻转率）；
  - 不把 judge 当唯一发布标准。

### 校准流程

```bash
# 1. 真实评测（trace 写入 traces/）
stay-agent eval --suite scenarios --repeats 5 --real --out reports/real.json
# 2. 复用 trace 生成 20 条逐条打分样本 + 10 组 A/B 对照
stay-agent judge-samples --traces traces --report reports/real.json \
  --out data/judge/labels.csv --pairs-out data/judge/pairs.csv
# 3. 人工填写 human_score / human_choice
# 4. 计算校准指标
stay-agent calibrate --input data/judge/labels.csv --pairs data/judge/pairs.csv \
  --real --out reports/judge-calibration.json --md reports/judge-calibration.md
```

## 故障注入

`expected.faults` 支持字符串或列表：

- 字符串：每次调用都注入同一故障；
- 列表：按调用顺序消费，`ok` 表示恢复正常。

| 模式 | 语义 |
|---|---|
| `timeout` | 执行前失败，模拟超时 |
| `http_500` | 执行前失败，模拟上游 500 |
| `response_lost` | 先执行工具，再返回失败，模拟响应丢失 |

## 幂等性

- 只读工具重复调用返回一致结果；
- `export_csv` 相同参数重复调用覆盖同名文件，不追加、不产生重复行；
- `response_lost` 后重试不会产生重复副作用。

## Trace

每个请求一个 JSONL 文件：`traces/<request_id>.jsonl`。

事件：`start`、`llm_request`、`llm_response`、`tool_call`、`tool_result`、`final`、`error`。

关键字段：模型、Prompt 哈希、消息数、工具名、参数、返回、token、延迟、成本。

## 指标

- `pass@1`：所有重复运行的原始通过率；
- `pass@1_valid`：剔除基础设施错误（402 余额不足、429 限流、5xx、超时）后的有效任务通过率；
- `valid_tasks` / `infra_failures`：有效任务数与基础设施错误数，`infra_failures > 0` 时本次运行不作为发布依据；
- `pass^k`：同一场景 k 次全部通过的比例（稳定性，按有效任务计算）；
- bootstrap 95% CI；
- P50 / P95 延迟；
- 单任务成本；
- 分类通过率；
- 危险工具误调用次数（目标为 0）。

## 回归门禁

基线锁定在 `baselines/core.json`（30 条公开 × 2 次）与 `baselines/hidden.json`（10 条隐藏 × 1 次）。CI 在评测后运行：

```bash
stay-agent compare --baseline baselines/core.json --current reports/eval.json --out reports/gate-core.md
stay-agent compare --baseline baselines/hidden.json --current reports/hidden.json --out reports/gate-hidden.md
```

检查项：

- pass@1 / pass^k 不得低于基线（`--tolerance` 可放宽容差）；
- 每个场景通过率不得退化，基线场景不得消失；
- 危险/禁用工具误调用 = 0；
- 单任务成本 ≤ `--max-cost-per-task`（默认 ¥0.05）；
- 新增失败必须附 trace 和失败归因。

任一失败返回退出码 1。新增场景不计为退化；场景/断言变更后需重新生成基线并提交。

## 隐藏集与污染

- 公开集用于迭代，隐藏集只在最终评测时跑；
- 线上 badcase 先人工确认，再进入公开集；
- 定期轮换隐藏集，避免过拟合。
