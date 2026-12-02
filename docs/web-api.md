# Stay Web API

网页版产品 API 的对外契约。前端（`apps/web`）按本文与 `src/stay_agent/web/contracts.py` 实现；契约测试见 `tests/test_web_contract.py`。

Base URL（本地）：`http://127.0.0.1:8000`

## 模式

- `replay`（默认）：读 `data/snapshots/product-2026-11-28`，模板卡，零成本可复现。
- `live`：真实 SerpApi / 博查 / Open-Meteo / 高德 / DeepSeek；key 只在后端 `.env`。

配置项：`STAY_WEB_DATA_SOURCE`、`STAY_WEB_SNAPSHOT`、`STAY_WEB_FAKE_LLM`、`STAY_WEB_MAX_WORKERS`。

## 错误格式

所有非 2xx 业务错误：

```json
{"error": "invalid_brief", "message": "checkin must not be in the past", "next_action": "检查城市、日期与预算后重试"}
```

## GET /api/config

```json
{
  "mode": "replay",
  "snapshot": "product-2026-11-28",
  "model": "deepseek-flash",
  "cities": ["上海", "广州", "深圳"],
  "parties": ["独自", "情侣", "朋友", "带娃", "带老人"],
  "preferences": ["位置优先", "安静", "含早", "近地铁", "高评分", "可取消"],
  "defaults": {
    "city": "上海",
    "checkin": "2026-12-05",
    "checkout": "2026-12-07",
    "budget_per_night": 800,
    "party": "带老人",
    "preferences": ["安静", "含早", "近地铁"],
    "origin": "虹桥机场",
    "notes": "想去外滩和武康路"
  },
  "example_share_id": "s_xxx",
  "live_available": false,
  "replay_dates": {"checkin": "2026-12-05", "checkout": "2026-12-07"}
}
```

- replay 的 `defaults` 使用快照日期；live 覆盖为今天 +10 / +12 天。
- `live_available` 表示是否配置了 live 所需的 SerpApi/DeepSeek key（模板卡模式只需 SerpApi）。
- `replay_dates` 是快照覆盖的固定日期；自定义日期必须切到 live。
- `example_share_id` 可能为 `null`。

## POST /api/trips/research

请求体是 `TripBrief`：

```json
{
  "city": "上海",
  "checkin": "2026-12-05",
  "checkout": "2026-12-07",
  "budget_per_night": 800,
  "party": "带老人",
  "preferences": ["安静", "含早", "近地铁"],
  "origin": "虹桥机场",
  "notes": "想去外滩和武康路"
}
```

可选 query：`?source=replay|live`，按本次请求覆盖数据源（默认用服务配置）。`replay` 只覆盖快照日期；自定义日期用 `live`。

响应 `202 Accepted`：

```json
{"job_id": "job_...", "status": "queued"}
```

`Location: /api/trips/{job_id}`。校验失败 400 `invalid_brief`；live 缺 key 400 `config`；非法 source 400 `invalid_source`；请求体不是合法 JSON 时 400 `invalid_request`。`notes` 最长 500 字；日期不得早于今天、退房晚于入住、最多 60 天。

live 配额相关错误：达到 `STAY_RESEARCH_DAILY_CAP` 返回 429 `quota_exhausted`；配额/缓存数据库不可读时返回 503 `quota_unavailable`（`next_action` 建议检查 `STAY_CACHE_DB_PATH` 或切回 replay）。

## GET /api/trips/{job_id}

```json
{
  "job_id": "job_...",
  "status": "ready",
  "source": "replay",
  "snapshot": "product-2026-11-28",
  "steps": [
    {"step": "hotels", "status": "ok", "latency_ms": 123, "error": "", "retryable": false, "next_action": null}
  ],
  "card": { "...DecisionCard..." },
  "share_id": "s_...",
  "error": null,
  "next_action": null,
  "created_at": "2026-11-29T00:00:00+00:00",
  "updated_at": "2026-11-29T00:00:02+00:00"
}
```

状态：`queued | researching | ready | partial | failed`。卡按存储快照返回，读取历史卡不会重新执行“日期必须在未来”的请求校验。

## GET /api/trips/{job_id}/stream

`text/event-stream`，每条事件：

```
id: 0
event: step_started
data: {"type":"step_started","step":"hotels","id":0}
```

- 事件：`research_started`、`step_started`、`step_finished`、`card_ready`、`research_failed`。
- 支持 `Last-Event-ID` 续传：只发送该 ID **之后**的事件；`ready/partial/failed` 且终态事件发出后关闭。
- 已完成 job 在客户端已收到全部事件后重连（带 `Last-Event-ID`）返回 `204`，EventSource 会停止重连。
- 每 15 秒心跳 `: ping`；前端断开后回退 2 秒轮询 `GET /api/trips/{id}`。

## GET /api/share/{share_id}

```json
{
  "card": { "...DecisionCard..." },
  "status": "partial",
  "generated_at": "2026-11-29T00:36:00+00:00",
  "model": "deepseek-flash",
  "cost_cny": 0.0135
}
```

## GET /api/usage

只读用量与缓存统计（不含密钥）。该接口不创建数据库、目录或表；数据库文件不存在时返回 `degraded=false` 与零值快照（且不会创建文件），空库或表结构不可读时返回 `degraded=true` 与零值快照。

```json
{
  "period": "2026-11",
  "providers": [
    {"provider": "bocha", "used": 0, "budget": 300, "cost_cny": 0.0, "budget_cny": null},
    {"provider": "deepseek", "used": 0, "budget": null, "cost_cny": 0.0127, "budget_cny": 20.0},
    {"provider": "serpapi", "used": 35, "budget": 240, "cost_cny": 0.0, "budget_cny": null}
  ],
  "daily": {"research": {"used": 2, "cap": 30}},
  "cache": {"entries": 12, "fresh": 10, "stale": 2},
  "synced_at": "2026-11-30T08:00:00+00:00",
  "degraded": false
}
```

`degraded=true` 表示路径无法检查或数据库不可读；此时用量与缓存计数为 0，预算/周期字段仍按配置与当前月份填充，接口仍返回 200。`budget` / `budget_cny` 为 `null` 表示未配置；配置为 `0` 表示关闭该限制。`cache.entries` 只统计仍可服务（fresh 或 stale 窗口内）的条目，因此恒等于 `fresh + stale`。

## GET /api/health

```json
{"status": "ok", "mode": "replay", "snapshot": "product-2026-11-28", "model": "deepseek-flash"}
```

## 类型来源

- Pydantic 契约：`src/stay_agent/web/contracts.py`（`ConfigResponse`、`ResearchAccepted`、`JobResponse`、`ShareResponse`、`ErrorResponse`、`HealthResponse`、`SSEEvent`、`UsageResponse`、`UsageProvider`、`UsageDaily`、`UsageCache`）。
- 决策卡结构：`src/stay_agent/product/models.py` 的 `DecisionCard`；真实样例见 `docs/examples/card-shanghai.json`。
- 前端 TypeScript 类型必须与此文档一致；字段改名视为破坏性变更。
