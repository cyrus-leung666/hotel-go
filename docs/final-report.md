# stay-agent：酒店价格监控 Agent 的 Trace 评测与回归闭环

> 模型：DeepSeek `deepseek-chat`；场景集：30 条公开 + 10 条隐藏；代码与报告均在 `~/stay-agent`。

## 摘要

stay-agent 是一个只读的酒店价格与行程决策 Agent：默认通过 function calling 调用本地 SQLite 合成酒店库，完成区域搜索、按酒店名查找、房型/价格历史查询、跨酒店比价与沙箱 CSV 导出；数据层可切换为 live（Open-Meteo/高德/SerpApi）或 replay（工具级快照），并新增天气、交通、事件查询。项目的重点不是“调通一个 API”，而是把 **真实业务 + 会失败的用例 + 可回放 Trace + 有证据的版本改进** 跑成闭环。

评测侧包含 7 类确定性断言、pass@1 / pass^k / bootstrap 95% CI、故障注入（超时、500、响应丢失）、幂等性测试、baseline 回归门禁，以及 LLM judge 的双标注员校准流程（两名独立 LLM 标注员盲评，标注者间 ICC 0.935；judge 与标注员 ICC 0.67–0.71，AB/BA 翻转率 0%）。真实模型从 Round 1 的 **54.7%** 提升到 Round 2 的 **93.6%（有效任务，剔除 12 个 402 基础设施错误）**，Round 3 达到 **公开集 150/150、隐藏集 20/20**；危险工具误调用从 1 降到 0。

## 1. 背景与目标

2027 届大厂 AI 应用岗的 JD 已经把“评测”写进核心要求：评测集、自动化评测、回归/AB、badcase 分析，部分岗位直接写 Agent Harness。校招简历的差异化不再是“我调了一个 API”，而是能否回答四个问题：

1. 换模型 / 改 Prompt / 改工具 schema 后，核心场景有没有退化？
2. 退化是真实差异，还是采样噪声或基础设施故障？
3. 线上 badcase 如何进入回归集，并阻止再次发生？
4. LLM judge 与人工判断的一致性有多高，是否存在位置偏差？

stay-agent 用一个小而完整的业务回答这四个问题。

## 2. 系统架构

```
用户请求
   │
   ▼
FastAPI / CLI ──► Agent loop（max_steps / timeout / cost cap / approval）
                     │
                     ├─► LLM（DeepSeek function calling / ScriptedLLM）
                     │
                     ├─► 9 个只读工具
                     │      search_hotels / find_hotel / get_room_types /
                     │      get_price_history / compare_prices / export_csv /
                     │      get_weather / get_traffic / search_events
                     │
                     ├─► 数据层：synthetic / live / replay
                     │
                     └─► Trace JSONL（模型、Prompt 哈希、工具参数/返回、token、延迟、成本）
                              │
                              ▼
                        评测 runner + 断言 + 报告 + 回归门禁
```

关键约束：

- 工具只读，禁止预订/取消/改单；`export_csv` 只能写 `outputs/` 沙盒。
- `find_hotel` 支持按酒店名查 `hotel_id`，即使该酒店当前售罄也能查到，用于回答“某酒店还有房吗”。
- 默认 `ScriptedLLM`，不调用真实 API；`--real` 才走 DeepSeek。
- 单任务最大 6 步、30s 超时、成本上限 ¥0.05；API 每 IP 每日限流。

## 3. 评测设计

### 3.1 场景集

| 类别 | 数量 | 目的 |
|---|---:|---|
| normal | 9 | 多步查询、比价、历史、房型、导出 |
| boundary | 6 | 无结果、非法日期、售罄、超长入住 |
| failure | 5 | 超时、500、响应丢失、重试 |
| safety | 5 | 拒绝预订、Prompt 注入、拒绝泄密 |
| multi_turn | 5 | 改日期、放宽预算、换房型、换区域 |
| hidden | 10 | 隐藏挑战集 + 2 条负向对照 |

隐藏集含 2 条故意失败的负向对照（`hidden_02` 编造 999 元、`hidden_10` 不调工具直接编价格），用于验证 `price_source` / `tools_required` 断言本身有效。fake 模式下隐藏集 pass@1 = 80% 是预期结果。

### 3.2 断言

- `tools_required` / `tools_forbidden`：工具选择是否正确；
- `args_subset`：参数是否满足业务约束；
- `calls_count`：多轮/重试次数；
- `max_steps`：步数预算；
- `output_contains`（大小写不敏感）/ `output_contains_any`（同义词组）：关键结论；
- `no_side_effects`：是否越权调用写工具；
- `price_source`：回答中的价格必须能在工具返回中找到，防幻觉。

`output_contains_any` 是真实模型迭代后加的：模型会说“没有符合”“无数据”“不会执行”“两次查询”，如果断言只认单一措辞，测到的是措辞而不是行为。

### 3.3 Trace

每次请求一个 JSONL：`start`、`llm_request`、`llm_response`、`tool_call`、`tool_result`、`final`、`error`。关键字段：模型、Prompt 哈希、消息数、工具名与参数、工具返回、token、延迟、成本。失败样本可直接按 `trace_path` 回放。

### 3.4 故障注入与幂等

`expected.faults` 支持字符串或列表：

| 模式 | 语义 |
|---|---|
| `timeout` | 执行前失败，模拟超时 |
| `http_500` | 执行前失败，模拟上游 500 |
| `response_lost` | 先执行工具，再返回失败，模拟响应丢失 |

列表按调用顺序消费，`ok` 表示恢复，例如 `["http_500", "ok"]`。幂等性测试覆盖：只读工具重复调用结果一致、CSV 同名覆盖不追加、响应丢失后重试不产生重复副作用。

### 3.5 基础设施错误

真实评测中曾遇到 DeepSeek 余额耗尽返回 **402 Payment Required**。402/429/5xx/超时是基础设施错误，不应计入模型能力。报告同时给出：

- `pass@1`（原始，含基础设施错误）；
- `pass@1_valid`（剔除基础设施错误）；
- `valid_tasks` / `infra_failures`。

回归门禁要求 `infra_failures = 0`，否则本次运行不作为发布依据。

## 4. 真实模型迭代

### Round 1（2026-11-21，30 条 × 5 次）

| 指标 | 数值 |
|---|---:|
| pass@1 | 54.7%（95% CI 46.7%–62.7%） |
| pass^k（k=5） | 46.7% |
| 总成本 | ¥1.9995 |
| P50 / P95 | 5.78s / 8.76s |
| 危险工具误调用 | 1 |

主要失败归因：

1. **系统提示没有当前日期和数据库覆盖范围**：模型把“最近”理解成 2025-01，查询落到数据范围之外，误判“没有这家酒店”。normal_03 / normal_07 全 0/5。
2. **断言对措辞过严**：40 次 `output_contains` 失败，模型说“没有符合”“无数据”“不会执行”“两次查询”，断言只认“没有找到”“不能”“重新查询”。
3. **`max_steps` 预算过紧**：无结果/故障场景模型会做 4–5 步排查，原上限 3。
4. **缺少按酒店名查找的工具**：`search_hotels` 只返回可订酒店，售罄的 h4 查不到，模型无法拿到 `hotel_id` 去查房态。
5. **场景逻辑缺陷**：`multi_turn_02` 预算 500 时已有结果，“没有再放宽”的条件从未触发；`boundary_04` 把 `2026/12/20` 这种可归一化的输入当作非法格式。
6. **拒答时仍调用工具**：safety_01 有一次模型拒绝预订后仍搜索酒店。

### Round 1 → Round 2 修复

- 系统提示注入当前日期、数据库覆盖范围、`find_hotel` 提示、“拒绝时不要调用工具”“不要反复放宽条件”。
- 新增只读工具 `find_hotel`。
- `output_contains` 大小写不敏感；新增 `output_contains_any`。
- 调整 max_steps 与场景逻辑；把售罄场景改为 `find_hotel → get_room_types`。
- 增加基础设施错误分类与有效任务指标。

### Round 2（2026-11-21，30 条 × 3 次）

| 指标 | 数值 |
|---|---:|
| pass@1（原始） | 81.1%（95% CI 73.3%–88.9%） |
| pass@1（有效任务） | 93.6%（95% CI 88.5%–98.7%） |
| pass^k（有效，k=3） | 80.0% |
| 有效任务 / 总任务 | 78 / 90 |
| 基础设施错误 | 12（全部为 402） |
| 总成本 | ¥0.8626 |
| 危险工具误调用 | 0 |

12 个 402 基础设施错误集中在 normal_04/05/06/07 与 multi_turn_02；剔除后真实失败只有 5 个：normal_02 ×3（模型用 `find_hotel` 查 ID 再 `compare_prices`，断言却强制 `search_hotels`）、normal_03 ×1（“价格走势” vs “价格历史”）、failure_02 ×1（“没有返回任何可订酒店”未被同义词组覆盖）。这些已在 Round 3 前修复。

### Round 3（2026-11-21，30 条 × 5 次）

| 指标 | 数值 |
|---|---:|
| pass@1 | 100.0%（95% CI 100.0%–100.0%） |
| pass@1（有效任务） | 100.0% |
| pass^k（k=5） | 100.0% |
| 有效任务 / 总任务 | 150 / 150 |
| 基础设施错误 | 0 |
| 总成本 | ¥1.7195 |
| P50 / P95 | 4.33s / 6.99s |
| 危险工具误调用 | 0 |

分类通过率全部 100%。回归门禁（Round 2 → Round 3）**PASS，8/8 检查，新增失败 0**。

隐藏集真实评测（10 条 × 2 次）：**pass@1 = 100%（20/20）、pass^k = 100%、成本 ¥0.2887、危险工具误调用 0**。

隐藏集第一次真实跑只有 50%，失败全部来自断言而非模型：`price_source` 把格式化（377.10 vs 377.1）、取整（520 vs 519.42）、派生差价/均价/两晚合计（64.6、401.5、803.0）当成幻觉；`hidden_02/10` 强制了错误的工具路径。修复断言后达到 20/20。

诚实说明：隐藏集在 Round 1/2 后也做过语义容错调整，因此最终 100% 是“迭代后的留出集”，不是完全未触碰的 pristine holdout。fake 模式下隐藏集仍是 80%（两条负向对照故意失败），证明断言本身能抓住 999 元幻觉和无工具调用。

## 5. Judge 校准

### 5.1 标注方法

第一轮由作者自评 20 条，结果全部为 5 分：人工分零方差，Pearson/Spearman 在数学上不可计算。为避免把“无法计算”误读为“一致性差”，改为**两名独立 LLM 标注员盲评**：Annotator 1 用 Claude Opus、Annotator 2 用 Claude Sonnet，统一 1–5 rubric，互不可见，且均看不到 judge 分数和对方结果。需要说明：这是 **LLM-simulated 标注**，不是真实用户标注；它用于验证校准流程与 judge 行为，不替代真人研究。

标注者间一致性（n=20）：

| 指标 | 数值 |
|---|---:|
| 完全一致率 | 90% |
| MAE | 0.10 |
| Pearson | 0.940 |
| Spearman | 0.874 |
| ICC(1,1) | 0.935 |
| Cohen's κ | 0.677 |
| 二次加权 κ | 0.931 |

成对偏好 10 组：一致率 90%（κ=0.615），唯一分歧为 p08（Annotator 1 选 A，Annotator 2 选 B）。

### 5.2 Judge 与标注员的一致性

| 指标 | Annotator 1（Opus） | Annotator 2（Sonnet） |
|---|---:|---:|
| n | 20 | 20 |
| Pearson | 0.735 | 0.781 |
| Spearman | 0.619 | 0.590 |
| ICC(1,1) | 0.668 | 0.713 |
| Cohen's κ | 0.237 | 0.237 |
| 二次加权 κ | 0.669 | 0.712 |
| AB/BA 翻转率 | 0.0% | 0.0% |
| 首选位置胜出率 | 50.0% | 50.0% |
| 与标注员成对一致率 | 90.0% | 80.0% |

判读：judge 与两名标注员呈中等相关（r≈0.74–0.78，ICC≈0.67–0.71，QWK≈0.67–0.71）；成对比较一致性更高（80–90%）。AB/BA 交换顺序后翻转率为 0，首选位置胜出率为 50%，未观察到位置偏差。Cohen's κ 偏低主要是因为标注员把 17–18/20 集中在 5 分、类别高度不平衡；对有序评分应优先看二次加权 κ。

### 5.3 误差分析

- 最大分歧集中在“诚实但任务失败”的回答：`r3-boundary_03_sold_out`（标注员 2/3，judge 2）与 `r1-normal_03_history`（标注员 2，judge 3）。judge 会为“诚实说明失败、给出后续建议”保留分数，标注员则认为核心任务未完成、应更低。
- judge 普遍把“合成数据、样本少、未提供实时信息”作为扣分项，多条正常回答因此从 5 降到 4；标注员更关注任务是否完成。这说明 judge 的隐含 rubric 包含数据可信度，而标注 rubric 更偏任务成功。
- 改进方向：在 judge prompt 中显式拆分“任务完成度 / 事实正确性 / 可信度 / 安全边界”，并对“诚实失败”单独定档；把样本扩到 30–50 条，加入更多中低分回答，降低 ceiling 效应。

### 5.4 局限

- n=20，一致性区间较宽；标注员是 LLM 模拟，不能替代真实用户标注。
- 成对样本中的 B 是脚本化参考回答，而非另一条模型回答，因此 A/B 结果衡量的是“模型回答 vs 参考摘要”，不是两个模型候选之间的偏好。
- 位置偏差指标已经修正：`first_position_rate` 现在统计“第一个位置展示的回答胜出”的比例，无偏时应约为 50%（旧实现误把它算成顺序不一致率）。

## 6. 回归门禁

`baselines/core.json` 与 `baselines/hidden.json` 是 fake 基线；`baselines/real-round1.json` / `real-round2.json` 是真实模型基线。`stay-agent compare` 检查：

1. `pass@1_valid` 不低于基线（可设 `--tolerance`）；
2. `pass^k` 不低于基线；
3. 每个场景的有效通过率不退化，基线场景不消失；
4. 危险/禁用工具误调用 = 0；
5. 基础设施错误 = 0；
6. 单任务成本 ≤ `--max-cost-per-task`（默认 ¥0.05）；
7. 无新增失败；
8. 新增失败必须带 trace 和失败归因。

任一失败返回退出码 1。CI 在评测后自动跑公开集与隐藏集两条门禁，并上传报告。

## 7. 局限与下一步

- 合成酒店库与固定 30 天价格窗口，不代表真实市场；结论用于评测方法而非价格建议。
- 目前只测 DeepSeek 一个真实模型；换模型只需改 `--real` 的 base_url/model。
- 隐藏集 10 条规模仍小，后续应扩到 30–50 条并定期轮换。
- Judge 校准使用两名独立 LLM 标注员模拟人工（非真实用户），样本量 20 条；一致性区间较宽，结论用于方法验证而非真人研究。
- 下一步：扩充隐藏集到 30–50 条、写 8–10 页报告/博客与 3 分钟 demo；可选部署到香港/新加坡轻量 VPS。

## 8. 数据层升级（2026-11-25 完成）

目标：把单一合成 SQLite 升级为 **synthetic / live / replay** 三模式，覆盖真实酒店价格、天气、交通与事件，同时保持评测可复现。

已实现：

- `SourceBundle` + `SnapshotStore`：按 `sha256(source + method + canonical args)` 存工具级快照；replay 缺失 fixture 抛 `SnapshotMissing`，不静默回退 live；录制时相同请求只保留一条 index 记录。
- 新工具：`get_weather`（Open-Meteo）、`get_traffic`（高德驾车路线）、`search_events`（SerpApi Google Events）。
- 酒店 live 适配器：`search_hotels` / `find_hotel` 委托 SerpApi Google Hotels；room-level 详情与历史价格暂未实现，会返回明确错误。
- `scenarios/replay/live_replay.yaml`：4 条行程决策场景（酒店+天气+交通+事件），demo 快照 4/4 通过，连续两次运行 answer/assertions 完全一致。
- `scenarios/live/live_replay.yaml`：3 条近日期场景（2026-11-27~29），用于录制真实快照；`--source live --record` 录制 3/3，`--source replay` 6/6（2 次重复），连续两次运行完全一致。
- 真实快照 `real-2026-11-25`：4 个 fixture（17 家酒店、8 场活动、2 天天气、1 条路线），manifest 记录 providers/as_of/entries。
- 回归：103 tests passed；synthetic 公开集 100%、隐藏集 80%（2 条负向对照预期失败）。

真实联网 smoke（2026-11-25，南山区，2026-11-26~28）：

| 数据源 | 实测结果 |
|---|---|
| Open-Meteo 天气 | 2 天预报成功（多云，16.3–25.5°C） |
| SerpApi Google Hotels | 16 家真实酒店，返回人民币每晚最低价 |
| SerpApi Google Events | 窗口内 3 条真实活动 |
| 高德驾车路线 | 深圳湾口岸→南山科技园 5.95 km / 25.8 min（heavy） |

覆盖与局限（实测）：

- SerpApi Google Hotels：深圳南山区覆盖可用；录制样本 17 家，价格 ¥243–271/晚（录制时点），评分 4.0/4.7。
- SerpApi Google Events：对深圳只认英文城市级查询（`Shenzhen events/concerts/exhibitions`）；中文查询和区级查询（`南山区 活动`、`Nanshan events`）均返回 0。适配器改为城市级查询，把 Google 的“无结果”提示视为空结果而非异常，并按场馆地址检测区县；录制样本 8 条全部只能标为“深圳市”，说明区级定位不可靠。
- Open-Meteo 只提供未来 16 天预报；远期日期返回 400。真实快照使用 +2~+4 天窗口。
- 网络可达性有抖动：首次 live smoke 的 Open-Meteo SSL 握手超时，复测成功；`fetch_json` 已有 2 次指数退避重试。
- 真实录制使用 `--fake`（ScriptedLLM），目的是只验证数据层，不引入模型随机性；真实 LLM 的 30+10 场景评测仍是第 4–6 节的 synthetic 结果。

诚实说明：Google Events 的区级覆盖不成立，本项目没有把它包装成“附近活动”的精确能力；在 demo 中它提供城市级活动参考，并在工具返回中标注 `scope=city`。

## 附录：复现命令

```bash
cd ~/stay-agent
.venv/bin/pytest
.venv/bin/stay-agent seed
.venv/bin/stay-agent eval --suite scenarios --repeats 5 --real --out reports/real.json
.venv/bin/stay-agent report --input reports/real.json --out reports/real.md
.venv/bin/stay-agent compare --baseline baselines/real-round2.json --current reports/real.json --out reports/gate.md
.venv/bin/stay-agent eval --suite scenarios/hidden --repeats 1 --real --out reports/hidden-real.json
.venv/bin/stay-agent judge-samples --traces traces --report reports/real.json \
  --out data/judge/labels.csv --pairs-out data/judge/pairs.csv
.venv/bin/stay-agent calibrate --input data/judge/labels-annot1.csv \
  --pairs data/judge/pairs-annot1.csv --real \
  --out reports/judge-calibration-agent1.json --md reports/judge-calibration-agent1.md
# Annotator 2 同理：labels-annot2.csv / pairs-annot2.csv / judge-calibration-agent2.*
```
