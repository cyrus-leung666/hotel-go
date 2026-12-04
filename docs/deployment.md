# 部署与配置（Hotel Go）

Hotel Go 由两部分组成：

- **研究 API**：FastAPI，代码在 `src/stay_agent/web/`，默认端口 `8000`；
- **Web 前端**：Next.js，代码在 `apps/web/`，默认端口 `3000`，通过 Next rewrite 代理 `/api/*` 到 API。

默认使用 `replay` 演示快照，不调用外部 API，不需要任何 key；切到 `live` 才会调用 SerpApi、高德、博查、DeepSeek 等外部服务。

## 1. 本地启动

```bash
git clone https://github.com/cyrus-leung666/hotel-go.git
cd hotel-go
python3 -m venv .venv
.venv/bin/pip install -e .
cp .env.example .env
```

终端 1（研究 API）：

```bash
make web-api
# 或：.venv/bin/stay-agent web --host 127.0.0.1 --port 8000
```

终端 2（Web 前端）：

```bash
cd apps/web
npm install
cd ../..
make web-ui
# 或：cd apps/web && npm run dev
```

打开 `http://localhost:3000`。API 健康检查：`curl http://127.0.0.1:8000/api/config`。

Docker 方式：

```bash
docker compose -f docker-compose.web.yml up --build
# Web: http://127.0.0.1:3000
# API: http://127.0.0.1:8000
```

## 2. 配置项

所有配置放在项目根目录 `.env`，**不要提交 `.env`**。参考 `.env.example`。

### 数据模式与快照

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAY_WEB_DATA_SOURCE` | `replay` | `replay` 读录制快照，零外部调用；`live` 调真实 provider |
| `STAY_WEB_SNAPSHOT` | `product-2026-11-28` | replay 使用的快照目录名 |
| `STAY_WEB_FAKE_LLM` | 未设置 | `true` 时用模板卡，不调用 DeepSeek |
| `STAY_WEB_MAX_WORKERS` | `2` | 研究任务线程池大小 |
| `STAY_WEB_CORS_ORIGINS` | 本机地址 | 允许的前端来源，逗号分隔 |

### 外部服务 key

| 能力 | 变量 | 用途 |
|---|---|---|
| 酒店价格 / 活动 | `STAY_SERPAPI_API_KEY` | SerpApi Google Hotels / Google Events |
| 交通 | `STAY_AMAP_API_KEY` | 高德驾车路线 |
| 网页攻略 | `STAY_BOCHA_API_KEY` | 博查网页搜索 + 正文抽取 |
| AI 综合 | `STAY_DEEPSEEK_API_KEY` | DeepSeek 生成决策卡 |
| 模型名 | `STAY_MODEL` | 默认 `deepseek-flash` |

天气使用 Open-Meteo，不需要 key。

### 成本与配额

| 变量 | 默认 | 说明 |
|---|---|---|
| `STAY_RESEARCH_DAILY_CAP` | `30` | Web 每日 live 研究次数上限 |
| `STAY_RATE_LIMIT_PER_DAY` | `20` | CLI / Agent 侧每日限流 |
| `STAY_COST_CAP_CNY` | `0.05` | 单个研究任务的模型成本上限 |
| `STAY_SERPAPI_MONTHLY_BUDGET` | `240` | SerpApi 月预算；`0` 表示关闭限制 |
| `STAY_BOCHA_MONTHLY_BUDGET` | `300` | 博查月预算 |
| `STAY_DEEPSEEK_MONTHLY_BUDGET_CNY` | `20` | DeepSeek 月预算（元） |
| `STAY_CACHE_DB_PATH` | `data/cache.db` | provider 缓存 / 配额 SQLite |
| `STAY_CACHE_ENABLED` | `true` | 是否启用 provider 缓存 |
| `STAY_CACHE_LEASE_WAIT_S` | `10` | 单飞等待上限 |

### 前端连接 API

Next.js 通过 `API_BASE_URL` 代理到 API，默认 `http://127.0.0.1:8000`：

```bash
API_BASE_URL=http://127.0.0.1:8000
```

Docker Compose 已按服务名配置，不需要额外设置。

## 3. API 费用由谁承担

**当前实现是“本地部署者（客户）自备 key、自付费用”模式：**

- `replay` 模式：不调用任何外部 API，零 API 成本。
- `live` 模式：SerpApi、高德、博查、DeepSeek 的调用费由**本地部署者（也就是客户自己）**承担；仓库不附带任何 key，`.env` 里的 key 默认留空，部署时由客户自行申请并填写。
- key 只放在部署者本机的后端 `.env`，前端和终端用户接触不到。
- 部署者成本由 `STAY_RESEARCH_DAILY_CAP`、各 provider 月预算、单任务成本上限和缓存共同限制。
- 如果把 `live` 直接暴露在公网，任何访问者都可能消耗部署者的配额；公开演示建议：
  - 默认保持 `replay`；
  - live 放在登录 / 邀请码 / IP allowlist 后面。
- 如果要让终端用户各自付费，需要另外实现账户 / 额度 / 订阅计费；当前版本没有这些功能。

参考量级：一次 DeepSeek 研究的模型成本约 ¥0.01–0.06；SerpApi 免费额度约 250 次/月；高德、博查、Open-Meteo 的配额以各 provider 控制台为准。具体价格随 provider 调整，请以官方账单为准。

## 4. 生产部署建议

- 香港 / 新加坡轻量 VPS 或 Render/Hugging Face Spaces；HTTPS 用 Caddy/Nginx + Let's Encrypt。
- Web 与 API 分成两个进程/容器；只暴露 Web 的 `3000`，API `8000` 只给 Web 或内网访问。
- 持久化 `data/`（SQLite、快照、缓存）和上传/示例目录；重新部署时保留快照与 `cache.db`。
- 设置 `STAY_WEB_DATA_SOURCE=replay` 作为公开默认；需要 live 时限制访问并设置日上限 / 月预算。
- 配置 `STAY_WEB_CORS_ORIGINS` 为实际域名，不要使用通配符。
- 日志不记录 key、Cookie、个人信息；`.env` 不进入镜像/仓库。

## 5. 安全与合规

- 所有 key 只放后端环境变量；前端永不接触。
- 系统只读：不代订、不修改订单、不发起支付。
- 正文抽取只访问搜索结果中的公开页面，并拒绝内网 / 保留地址（SSRF 防护）。
- 只调用官方/授权 API，遵守各 provider 的配额与 ToS。
- 价格与库存以 OTA 下单页为准；部署方需自行确认素材、数据与商标授权。

## 6. 常见问题

**首页显示“研究服务未连接”**  
确认 API 已在 `127.0.0.1:8000` 启动，且 Web 的 `API_BASE_URL` 指向它。

**replay 提示日期不匹配**  
replay 只覆盖快照固定日期；改用快照日期，或切到 live。

**live 提示缺少配置**  
检查 `.env` 中对应 provider key；`/api/config` 的 `live_available` 应为 `true`。

**live 返回 429**  
达到 `STAY_RESEARCH_DAILY_CAP` 或 provider 月预算；等待次日/次月，或调高预算（注意成本）。

**SSE 断开**  
前端会自动回退 2 秒轮询；检查反向代理是否缓冲了 `text/event-stream`。

API 契约与字段说明见 [`docs/web-api.md`](web-api.md)。
