# stay-agent

酒店价格监控 Agent + 基于 Trace 的评测与回归门禁。默认使用 **ScriptedLLM**，不调用真实 API、不需要 key，`pytest` 和 `stay-agent eval` 可以直接跑。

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
                     ├─► 6 个只读工具（SQLite 合成酒店库）
                     │      search_hotels / find_hotel / get_room_types /
                     │      get_price_history / compare_prices / export_csv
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

3. 人工填写 `labels.csv` 的 `human_score`（1–5）和 `pairs.csv` 的 `human_choice`（A/B/tie）。
4. 运行校准（会调用 DeepSeek 作为 judge）：

```bash
.venv/bin/stay-agent calibrate --input data/judge/labels.csv --pairs data/judge/pairs.csv \
  --real --out reports/judge-calibration.json --md reports/judge-calibration.md
```

输出 Pearson、Spearman、ICC(1,1)、Cohen's κ、二次加权 κ，以及 A/B 交换顺序后的翻转率与首选位置胜出率。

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
│   ├── tools.py        # 6 个工具 + 沙盒 CSV
│   └── trace.py        # JSONL Trace
├── scenarios/          # 30 条公开场景
│   └── hidden/         # 10 条隐藏挑战场景（含 2 条负向对照）
├── baselines/          # 锁定的基线报告（core / hidden）
├── tests/              # 工具、断言、runner、gate、report、API、judge
├── data/seed_hotels.json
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

## 合规

- 测试默认使用 **本地合成酒店库**，不访问真实网站；
- 工具只读，禁止预订/修改订单；
- `export_csv` 只能写入 `outputs/`；
- 如果接真实公开页面做 demo：低频、只采公开字段、不存 PII、遵守 robots/ToS，README 明确学习用途。

## 简历 bullet（数字跑出来后替换）

> 独立设计酒店价格监控 Agent（DeepSeek 工具调用 + 状态机 + 最大步数/超时/只读白名单 + checkpoint/resume），支持多步查询、价格对比与 CSV 报告；40 条场景任务成功率【X%】、危险工具误调用 0、pass^5【Y%】。
>
> 构建 Trace + 确定性断言 + LLM-judge 的评测闭环：JSONL 记录模型/Prompt 哈希/工具参数与返回；用 20 条人工标注校准 judge，测得位置偏差翻转率【Z%】、与人工 ICC【.XX】；CI 对 Prompt/模型版本做回归门禁，阻断【N】次高风险退化。
>
> 注入超时/空返回/响应丢失等故障，验证幂等与恢复；修复后核心场景通过率从【A%】提升到【B%】，P95 延迟【C】s，单任务成本【¥D】。
