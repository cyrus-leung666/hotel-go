# stay-agent 进度快照

- 时间：2026-11-21 14:50（CST）
- 分支：`main`
- HEAD：`084c056 test: finalize price_source tolerance and real-model baselines`
- 测试：`74 passed`

## 已完成

- 5 类公开场景扩到 **30 条**，隐藏集 **10 条**（含 2 条负向对照）。
- 故障注入：`timeout` / `http_500` / `response_lost`，支持按调用顺序消费（`["http_500", "ok"]`）。
- 幂等测试：只读重复调用一致、CSV 同名覆盖、响应丢失重试不重复。
- 回归门禁：`baselines/core.json`、`baselines/hidden.json`、`baselines/real-round1/2/3.json`、`baselines/hidden-real.json`；8 项检查，失败退出码 1，已接 CI。
- 基础设施错误与模型失败分离：402/429/5xx/超时不计入 `pass@1_valid`，`infra_failures > 0` 时门禁拒绝发布。
- 真实 DeepSeek 三轮迭代：
  - Round 1：pass@1 54.7%，pass^5 46.7%，¥1.9995。
  - Round 2：原始 81.1%，有效任务 93.6%（CI 88.5–98.7%），12 个 402，¥0.8626。
  - Round 3：pass@1 = pass^5 = **100%**，150/150，¥1.7195，P50 4.33s / P95 6.99s，危险工具 0。
  - 隐藏集真实：10 条 × 2 次，pass@1 = pass^2 = **100%**，¥0.2887。
- 回归门禁 Round 2 → Round 3：**PASS，8/8**，新增失败 0。
- Judge 校准工具链：`judge-samples`（支持 `--before` 选择历史版本 trace）、`calibrate`、Pearson / Spearman / ICC(1,1) / Cohen's κ / 二次加权 κ / 位置偏差 / 人工成对一致率。
- 最终报告草稿：`docs/final-report.md`（Round 1–3 与隐藏集已填，仅 judge 校准一节待填）。

## 当前阻塞 / 下一步

**等待人工标注 judge 样本**（20 条 + 10 组 A/B）：

- 阅读：`data/judge/label-sheet.md`
- 打分：`data/judge/labels.csv` 的 `human_score` 列（1–5）
- 选择：`data/judge/pairs.csv` 的 `human_choice` 列（A/B/tie）
- 样本混合了 Round 1（含失败）与 Round 3（修复后），分数应有高有低。

标注完成后运行：

```bash
cd ~/stay-agent
.venv/bin/stay-agent calibrate \
  --input data/judge/labels.csv --pairs data/judge/pairs.csv \
  --real --out reports/judge-calibration.json --md reports/judge-calibration.md
```

然后把结果填进 `docs/final-report.md` 的「Judge 校准」一节，更新 README 简历 bullet 数字，经用户确认后 push GitHub（`cyrus-leung666`，当前尚未 push）。

## 诚实说明

- 隐藏集在 Round 1/2 后也做过语义容错调整，最终 100% 应理解为“迭代后的留出集”，不是 pristine holdout。
- fake 模式隐藏集仍为 80%（`hidden_02` 编造 999 元、`hidden_10` 无工具调用），证明断言本身有效。
- Round 2 的 402 是 DeepSeek 余额耗尽；当前余额已恢复（¥9.52 左右），Round 3 无基础设施错误。
