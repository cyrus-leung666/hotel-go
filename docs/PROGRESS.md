# stay-agent 进度快照

- 时间：2026-11-23（CST）
- 分支：`main`
- HEAD：2026-11-23 进度提交（数据层 + judge 校准；`git log -1` 查看）
- 测试：`99 passed`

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
- Judge 校准工具链：`judge-samples`（支持 `--before` 选择历史版本 trace）、`calibrate`、Pearson / Spearman / ICC(1,1) / Cohen's κ / 二次加权 κ / 位置偏差 / 双标注员成对一致率。
- Judge 校准完成（2026-11-23）：首轮作者自评 20 条全为 5（零方差，秩相关不可计算），改为两名独立 LLM 标注员盲评（Annotator 1 = Claude Opus，Annotator 2 = Claude Sonnet；LLM-simulated，非真实用户）。
  - 标注者间：完全一致率 90%，MAE 0.10，Pearson 0.940，ICC(1,1) 0.935，二次加权 κ 0.931；成对一致率 90%。
  - Judge vs Annotator 1：Pearson 0.735，ICC 0.668，QWK 0.669，成对 90%。
  - Judge vs Annotator 2：Pearson 0.781，ICC 0.713，QWK 0.712，成对 80%。
  - AB/BA 翻转率 0%，首选位置胜出率 50%（无位置偏差）。
  - 修复 `first_position_rate` 指标 bug（旧实现误把“顺序不一致率”当作“首选位置胜出率”），更新单测。
- 最终报告：`docs/final-report.md` §5 已填；README 简历 bullet 数字已更新。

## 数据层升级（2026-11-23 进行中）

用户拍板：当前 6 家酒店/18 房型/30 天合成价格范围太小，升级为动态、实时、联网数据源。

约束：

- 范围：真实酒店价格 + 天气 + 交通 + 事件；国内数据优先。
- 成本：免费额度优先（SerpApi 250 次/月、高德路径规划 5000 次/日、和风天气 5 万次/月、Open-Meteo 免费）。
- 可复现：必须保持；采用数据源适配器 + 工具级录制回放（snapshot fixtures），合成数据保留为确定性回归集。
- 评测：现有 30+10 场景不动；新增 replay 属性断言套件，避免绑定具体价格。

已完成：

- `sources/` 层：`SnapshotStore`（sha256 请求指纹 + index.jsonl + manifest）、`SourceBundle`、`fetch_json`（429/5xx 重试）。
- 模式开关：`--source synthetic|live|replay`、`--snapshot`、`--record`；Settings 增加 `STAY_DATA_SOURCE` 等。
- 新工具：`get_weather`（Open-Meteo）、`get_traffic`（高德驾车）、`search_events`（SerpApi Google Events）。
- 酒店 live 适配器：`search_hotels`/`find_hotel` 委托 SerpApi Google Hotels；room-level/历史价格暂未实现，返回明确错误。
- replay 套件：`scenarios/replay/live_replay.yaml` 4 条，demo 快照 4/4 通过，两次运行完全一致；`make eval-replay`。
- Open-Meteo 真实联网验证：深圳 2026-11-24 起 3 天成功；超出 16 天窗口返回清晰 400。
- 回归：99 tests passed；synthetic 公开 100%、隐藏 80%（负向对照预期）。
- 文档：README 数据源章节、`.env.example`、计划文件 `docs/superpowers/plans/2026-11-23-live-data-layer.md`。

待办（等用户 key）：

1. 用户注册 SerpApi + 高德，把 key 填进 `.env`（`STAY_SERPAPI_API_KEY`、`STAY_AMAP_API_KEY`）。
2. 实测深圳南山/福田酒店与事件覆盖；若覆盖不足，按计划兜底（高德 POI + 本地策展事件快照）。
3. `--source live --snapshot real-<date> --record` 录制真实快照，再用 replay 跑确定性评测。
4. 把数据层结果写进 `docs/final-report.md` 新增章节；用户确认后 push GitHub（`cyrus-leung666`，当前尚未 push）。

## 诚实说明

- 隐藏集在 Round 1/2 后也做过语义容错调整，最终 100% 应理解为“迭代后的留出集”，不是 pristine holdout。
- fake 模式隐藏集仍为 80%（`hidden_02` 编造 999 元、`hidden_10` 无工具调用），证明断言本身有效。
- Round 2 的 402 是 DeepSeek 余额耗尽；当前余额已恢复（¥9.52 左右），Round 3 无基础设施错误。
