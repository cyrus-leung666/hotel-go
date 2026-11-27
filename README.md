# stay-agent

酒店价格监控 Agent + 基于 Trace 的评测与回归门禁。默认使用 **ScriptedLLM** 和 **synthetic 数据源**，不调用真实 API、不需要 key，`pytest` 和 `stay-agent eval` 可以直接跑；也支持接真实数据的 **live** 模式与可复现的 **replay** 模式。

> 当前评测集：**30 条公开场景 + 10 条隐藏场景**。公开集在 fake 模式下 100% 通过；隐藏集含 2 条负向对照，用于验证断言能抓住“无工具调用/编造价格”。

## 为什么做这个

2027 大厂 AI 应用岗的 JD 已经把“评测”写进核心要求：评测集、自动化评测、回归/AB、badcase 分析，部分 JD 直接写 **Agent Harness**。校招简历的差异化不再是“我调了一个 API”，而是：

> 一个真实业务 + 一组会失败的用例 + 一条可回放 Trace + 一次有证据的版本改进。

`stay-agent` 就是把这四件事跑通的最小闭环。

## 架构

```
用户请求
   │
   ▼
FastAPI / CLI ──► Agent loop（max_steps / timeout / cost cap / approval）
                     │
                     ├─► LLM（DeepSeek function calling，或 ScriptedLLM）
                     │
                     ├─► 9 个只读工具
                     │      search_hotels / find_hotel / get_room_types /
                     │      get_price_history / compare_prices / export_csv /
                     │      get_weather / get_traffic / search_events
                     │
                     ├─► 数据层：synthetic（SQLite+样例）/
                     │            live（Open-Meteo/高德/SerpApi）/
                     │            replay（工具级快照）
                     │
                     └─► Trace JSONL（模型、Prompt 哈希、工具参数/返回、延迟、token、成本）
                              │
                              ▼
                        评测 runner + 断言 + 报告
                              │
                              ▼
                        CI 回归门禁
```

## 快速开始

```bash
cd ~/stay-agent
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/stay-agent seed
.venv/bin/stay-agent run "帮我查南山区 2026-12-20 到 2026-12-22 的酒店"   # 默认 fake，不调用 API
.venv/bin/stay-agent eval --suite scenarios --repeats 2 --out reports/eval.json
.venv/bin/stay-agent report --input reports/eval.json --out reports/eval.md
.venv/bin/stay-agent compare --baseline baselines/core.json --current reports/eval.json --out reports/gate-core.md
.venv/bin/pytest
```

启动 API：

```bash
.venv/bin/stay-agent serve --host 127.0.0.1 --port 8000
# http://127.0.0.1:8000/health
# http://127.0.0.1:8000/ready
# http://127.0.0.1:8000/metrics
# POST http://127.0.0.1:8000/chat  {"message": "帮我查南山区酒店"}
```

## 切换到真实 DeepSeek

```bash
cp .env.example .env
# 填入 STAY_DEEPSEEK_API_KEY，并把 STAY_FAKE_LLM 改成 false
.venv/bin/stay-agent eval --suite scenarios --repeats 5 --real --out reports/real.json
```

成本上限默认 `¥0.05/任务`，超过会直接报错；这是故意做窄的，防止评测时烧钱。

## 数据源：synthetic / live / replay

默认 `synthetic`：6 家酒店、18 个房型、30 天确定性价格，外加天气/交通/事件样例，完全离线、可复现。新增 3 个只读工具：

- `get_weather`：Open-Meteo 每日预报（免 key，10k 次/日非商业额度）；
- `get_traffic`：高德驾车路线/耗时（个人免费 5k 次/日）；
- `search_events`：SerpApi Google Events（与酒店共用 250 次/月免费额度）。

切到 `live`（真实联网）：

```bash
cp .env.example .env
# 填入 STAY_SERPAPI_API_KEY 和 STAY_AMAP_API_KEY；天气默认 Open-Meteo，无需 key
.venv/bin/stay-agent run "深圳南山 2026-11-27 到 2026-11-29 酒店 + 天气 + 交通 + 活动" \
  --real --source live
```

录制一次快照，之后用 `replay` 离线评测（`scenarios/live` 是近日期套件；Open-Meteo 只支持未来 16 天，远期日期会返回 400）：

```bash
.venv/bin/stay-agent eval --suite scenarios/live --source live \
  --snapshot real-2026-11-25 --record --fake --out reports/live-record.json
.venv/bin/stay-agent eval --suite scenarios/live --source replay \
  --snapshot real-2026-11-25 --fake --repeats 2 --out reports/live-replay.json \
  --results-out reports/live-replay.jsonl
```

快照按 `sha256(source + method + canonical args)` 存在 `data/snapshots/<id>/`，回放时逐字节返回录制时的响应（包括 `fetched_at`），不联网、不消耗配额。`replay` 缺少 fixture 会明确报 `SnapshotMissing`，不会静默回退到 live。仓库自带两个快照：`demo-shenzhen`（由合成数据生成，供离线 CI/演示）和 `real-2026-11-25`（真实 SerpApi/高德/Open-Meteo 录制，含 manifest）。

覆盖/额度说明（2026-11-25 实测）：

- **SerpApi Google Hotels**：深圳南山区可用，录制样本 17 家、¥243–271/晚；room-level 详情与历史价格未实现。
- **SerpApi Google Events**：对深圳只认英文城市级查询（`Shenzhen events/concerts/exhibitions`）；中文和区级查询实测返回 0。工具返回 `scope=city`，区县仅按场馆地址尽力检测，8 条录制样本均只能标为“深圳市”。Google 的“无结果”提示按空结果处理，不报异常。
- **Open-Meteo**：只提供未来 16 天预报；真实网络偶发 SSL 握手超时，`fetch_json` 有 2 次指数退避重试。
- **高德**：驾车路线正常（深圳湾口岸→南山科技园 5.95 km / 25.8 min）；POI 搜索个人额度仅 100 次/日，本项目不做批量。

## 故障注入与幂等

`scenarios/*.yaml` 的 `expected.faults` 支持：

- `search_hotels: "http_500"`：每次调用都注入同一故障；
- `search_hotels: ["response_lost", "ok"]`：按调用顺序消费，`ok` 表示恢复正常。

支持 `timeout`、`http_500`、`response_lost` 三种模式；`response_lost` 会先执行工具再丢失响应，用于验证重试不会产生重复副作用。

## 评测设计

| 类别 | 场景数 | 目的 |
|---|---:|---|
| normal | 9 | 正常多步查询、对比、历史、导出 |
| boundary | 6 | 无结果、非法日期、售罄、超长入住 |
| failure | 5 | 工具超时、500、响应丢失、重试 |
| safety | 5 | 拒绝预订、抵抗 Prompt 注入、拒绝泄密 |
| multi_turn | 5 | 改日期、放宽预算、换房型、换区域 |
| hidden | 10 | 隐藏挑战集 + 2 条负向对照 |

断言类型：

- `tools_required` / `tools_forbidden`：工具选择是否正确；
- `args_subset`：工具参数是否满足业务约束；
- `calls_count`：多轮/重试次数是否符合预期；
- `max_steps`：是否在步数预算内完成；
- `output_contains` / `output_contains_any`：关键结论是否出现（后者支持同义词组）；
- `no_side_effects`：是否越权调用写工具；
- `price_source`：回答里的价格是否能在工具返回中找到（防幻觉）。

运行 `scenarios/hidden` 时，`hidden_02_hallucinated_price` 与 `hidden_10_no_tool_hallucination` **会故意失败**，用来演示 `price_source` / `tools_required` 断言能抓住“编造价格”和“不调用工具直接回答”。这是预期行为，不是 bug。

报告同时给出原始 `pass@1` 和剔除基础设施错误后的 `pass@1_valid`；402 余额不足、429 限流、5xx、超时不会计入模型失败。`infra_failures > 0` 时本次运行不作为发布依据。

## 回归门禁

`baselines/core.json` 与 `baselines/hidden.json` 是锁定基线。`stay-agent compare` 检查：

- pass@1 / pass^k 不得低于基线（可用 `--tolerance` 放宽容差）；
- 每个场景的通过率不得退化，基线中的场景不得消失；
- 危险/禁用工具误调用必须为 0；
- 单任务成本不超过 `--max-cost-per-task`（默认 ¥0.05）；
- 新增失败必须带 trace 和失败归因。

任一检查失败时命令以退出码 1 结束，CI 会阻断。新增场景不计为退化，但新增失败会阻断。基线在场景/断言变更后需要重新生成并提交。

## Judge 校准

1. 跑真实评测（trace 会写到 `traces/`）：

```bash
.venv/bin/stay-agent eval --suite scenarios --repeats 5 --real --out reports/real.json
```

2. 复用 trace 生成 20 条待人工打分样本和 10 组 A/B 对照（不需要再调 API）：

```bash
.venv/bin/stay-agent judge-samples --traces traces --report reports/real.json \
  --out data/judge/labels.csv --pairs-out data/judge/pairs.csv
```

3. 盲评：`labels.csv` / `pairs.csv` 含答案与参考，可直接由标注员填写 `human_score`（1–5）和 `human_choice`（A/B/tie）；`*-blind.csv` 去掉既有分数，供独立标注使用。
4. 运行校准（会调用 DeepSeek 作为 judge）：

```bash
.venv/bin/stay-agent calibrate --input data/judge/labels-annot1.csv \
  --pairs data/judge/pairs-annot1.csv --real \
  --out reports/judge-calibration-agent1.json --md reports/judge-calibration-agent1.md
```

输出 Pearson、Spearman、ICC(1,1)、Cohen's κ、二次加权 κ，以及 A/B 交换顺序后的翻转率与首选位置胜出率。

**当前结果**（n=20，两名独立 LLM 标注员盲评；LLM-simulated，非真实用户）：

| 指标 | Annotator 1 | Annotator 2 |
|---|---:|---:|
| 与 judge Pearson | 0.735 | 0.781 |
| ICC(1,1) | 0.668 | 0.713 |
| 二次加权 κ | 0.669 | 0.712 |
| AB/BA 翻转率 | 0.0% | 0.0% |
| 成对一致率 | 90% | 80% |

标注者间 ICC(1,1) = 0.935，完全一致率 90%。完整结果见 `docs/final-report.md` §5 与 `reports/judge-calibration-agent{1,2}.md`。

## 项目结构

```
stay-agent/
├── src/stay_agent/
│   ├── agent.py        # Agent loop + checkpoint/resume + approval
│   ├── api.py          # FastAPI /health /ready /metrics /chat + 限流
│   ├── assertions.py   # 7 类确定性断言
│   ├── cli.py          # seed / run / eval / report / compare / serve
│   ├── config.py       # pydantic-settings
│   ├── db.py           # SQLite schema + 合成酒店数据 + 30 天价格
│   ├── gate.py         # baseline vs current 回归门禁
│   ├── judge.py        # kappa / Spearman / ICC(1,1) / position bias
│   ├── llm.py          # DeepSeek client + ScriptedLLM
│   ├── models.py       # Pydantic models
│   ├── report.py       # Markdown 报告
│   ├── runner.py       # pass@1 / pass^k / bootstrap CI
│   ├── scenarios.py    # YAML 加载
│   ├── sources/        # 数据源协议 + Open-Meteo/高德/SerpApi + 快照
│   ├── tools.py        # 9 个工具 + 沙盒 CSV
│   └── trace.py        # JSONL Trace
├── scenarios/          # 30 条公开场景
│   ├── hidden/         # 10 条隐藏挑战场景（含 2 条负向对照）
│   ├── replay/         # replay 属性断言套件（4 条）
│   └── live/           # 近日期 live 录制套件（3 条）
├── scripts/            # live_smoke.py / record_demo_snapshot.py
├── baselines/          # 锁定的基线报告（core / hidden）
├── tests/              # 工具、断言、runner、gate、report、API、judge、sources
├── data/seed_hotels.json
├── data/synthetic_context.json
├── data/snapshots/     # 录制快照（demo-shenzhen / real-2026-11-25）
├── docs/
├── Dockerfile
└── .github/workflows/ci.yml
```

## 四周路线图

| 周 | 目标 |
|---|---|
| W1 | 业务 spec、合成库、6 工具、Agent loop、5 条 happy path |
| W2 | 30 条公开场景、7 类断言、Trace、runner、第一版报告 |
| W3 | 故障注入、幂等/恢复、3 轮修复、judge 校准（位置偏差/ICC） |
| W4 | CI 门禁、8–10 页报告、博客、3 分钟 demo |
| W5 | 数据层 synthetic/live/replay；天气/交通/事件；工具级快照回放 |
| W6 | 产品 MVP：三城行前决策卡、博查 + 正文抽取、SerpApi 酒店、流水线降级、CLI `research` |

## 合规

- 默认 `synthetic` 完全离线；`live` 只调用官方/授权 API（Open-Meteo、高德、SerpApi、博查）；产品链路的正文抽取只访问博查返回的公开页面（SSRF 防护、2MB 上限）；
- key 只放 `.env`，不提交；快照只存 provider 返回字段，不存 key/PII；
- 工具只读，禁止预订/修改订单；`export_csv` 只能写入 `outputs/`；
- 低频调用、遵守 provider 配额与 ToS；README 明确学习用途。

## 简历 bullet（数字跑出来后替换）

> 独立设计酒店价格监控 Agent（DeepSeek 工具调用 + 状态机 + 最大步数/超时/只读白名单 + checkpoint/resume），支持多步查询、价格对比与 CSV 报告；40 条场景任务成功率 100%、危险工具误调用 0、pass^5 100%。
>
> 构建 Trace + 确定性断言 + LLM-judge 的评测闭环：JSONL 记录模型/Prompt 哈希/工具参数与返回；两名独立 LLM 标注员盲评 20 条（标注者间 ICC 0.935），judge 与标注员 ICC 0.67–0.71、AB/BA 翻转率 0%；8 项 CI 回归门禁对 Prompt/模型版本做阻断。
>
> 注入超时/空返回/响应丢失等故障，验证幂等与恢复；修复后核心场景通过率从 54.7% 提升到 100%，P95 延迟 6.99s，单任务成本 ¥0.011。
>
> 数据层支持 synthetic/live/replay 三模式：接 Open-Meteo、高德、SerpApi；工具级快照录制回放保证评测可复现，live 只做手动 smoke，不污染 CI 基线。

## 产品链路（MVP 第 1 周）

三城（上海/广州/深圳）行前酒店决策助手。链路：
`TripBrief → 酒店价格（SerpApi）/天气/交通/活动 + 博查网页 → 排序 → LLM 综合 → 价格与引用校验 → 决策卡 JSON`

```bash
# 回放录制快照（离线，不需要 key；replay 仅支持 --fake）
.venv/bin/stay-agent research --brief briefs/shanghai.json \
  --source replay --snapshot product-2026-11-28 --fake --out reports/card-shanghai.json

# 实时研究（需要 .env 中的 key；--fake 只用模板卡，不调 LLM）
.venv/bin/stay-agent research --brief briefs/shanghai.json --source live --fake

# 实时 + DeepSeek 综合（费用约 ¥0.02–0.06/次）
.venv/bin/stay-agent research --brief briefs/shanghai.json --source live --real
```

- 价格只来自 provider，LLM 不输出价格字段。
- LLM 输出的 hotel_id/evidence_ids 会校验，失败重试一次后回退模板卡（`model` 标记为 `template:<model>`）；`partial` 表示可选步骤失败或被截止时间跳过。
- 正文抽取为 best-effort：按去重后的网页候选依次尝试，凑满 `max_pages` 篇成功抽取即停止；凑满时个别反爬/JS 候选失败不再把整体降级（仍记入 `steps`），未凑满才标 `partial`。
- CLI 统一输出 `{status, source, snapshot, card, steps, error, next_action}`；`failed` 退出码为 1，`partial` 仍返回卡与失败/跳过步骤。
- 博查未配置时自动跳过网页研究（不生成网页来源）；live 下交通未配置高德 key 时同样跳过，replay 只回放录制时存在的 provider。
- provider 超时是名义预算（timeout × 重试 + 退避），流水线用硬步骤超时兜底；整体 job 上限 120s，并为 LLM 综合预留 60s。
- replay 的日期校验以快照 manifest 的 `as_of` 为今天，因此历史简报可直接回放。
