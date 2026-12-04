# Hotel Go

> 仓库：[github.com/cyrus-leung666/hotel-go](https://github.com/cyrus-leung666/hotel-go)；CLI 命令仍为 `stay-agent`。

**行前酒店决策助手：把攻略、比价、天气、交通和周边活动，整理成一张能直接执行的决策卡。**

告诉它：去哪个城市、住几晚、预算多少、和谁出行、最在意什么。  
它返回：3 家候选酒店、逐家的推荐理由与取舍、不推荐谁及原因、价格来源、天气/通勤/活动提示，以及可核验的预订入口。

当前覆盖城市：**上海、广州、深圳**。

---

## 开发初衷

我自己就是那种在酒店列表里翻两个小时还下不了决心的人：每家的价格、位置、评价各有长短，越看越纠结。所以我做了 Hotel Go——一个 AI 小助手，帮和我一样有选择困难症的人挑选旅游酒店。它替你把攻略、比价、天气和交通整理成一张决策卡，告诉你住哪、为什么、有什么代价，把“挑酒店”从一整晚的纠结变成几分钟的决定。

---

## 为什么需要它

规划一次旅行，真正费时间的不是“搜酒店”，而是把这些信息拼起来：

- 酒店价格在不同平台、不同日期来回跳；
- 评价、位置、早餐、取消政策分散在多个页面；
- 带老人要少走路、带娃要方便、情侣要安静、朋友要位置；
- 天气、通勤时间、周边活动会直接影响住哪个区域；
- 攻略里的“必住”不一定符合你的预算和同行人。

Hotel Go 把这些步骤合并成一次研究，最终只给你一张卡：**住哪里、住哪家、为什么、有什么代价**。

| 传统方式 | Hotel Go |
|---|---|
| 开 5–10 个网页比价、看攻略、查地图 | 提交一份行程简报，等待一次研究 |
| 信息散落在收藏夹和截图里 | 输出一张结构化决策卡 |
| 价格可能来自记忆或估算 | 价格只来自 provider，并标注来源 |
| 难以向家人解释“为什么住这家” | 每家酒店都有推荐理由和取舍 |

---

## 一张决策卡包含什么

- **推荐酒店（默认 3 家）**：名称、价格、评分、区域、推荐理由、取舍；
- **备选与不推荐**：未入选酒店及具体原因（例如超预算、距离远、评分不足）；
- **行程建议**：预算优先/位置优先的选择，以及一句话总体建议；
- **上下文**：出行日期天气、从机场/车站到市中心的交通、城市级活动；
- **来源清单**：酒店、天气、交通、活动、网页攻略，每项都有来源标识；
- **风险提示**：价格会变、库存与取消政策以 OTA 为准。

示例（字段已简化）：

```json
{
  "status": "ready",
  "card": {
    "hotels": [
      {
        "name": "示例酒店",
        "price_cny": 468,
        "price_source": "serpapi-google-hotels",
        "reasons": ["每晚约 ¥468，在预算内", "评分 4.6，口碑较好"],
        "tradeoffs": ["距市中心约 3.2 km"],
        "booking_url": "/go/card_xxx/hotel_xxx"
      }
    ],
    "why_not": [
      {"name": "另一家候选酒店", "reason": "价格超出预算 ¥220/晚"}
    ],
    "recommendation": {"summary": "预算优先选 A；带老人更建议 B，步行更少。"},
    "sources": [
      {"id": "src_hotel", "kind": "hotel", "title": "SerpApi Google Hotels"},
      {"id": "src_weather", "kind": "weather", "title": "open-meteo"}
    ],
    "disclaimer": "价格为查询时点的参考价，可能随日期和库存变化，请以下单页为准。"
  }
}
```

---

## 效果示例

最新网页版 UI（影院感城市首页、研究进度与决策卡、只读分享页；`make web-api` + `make web-ui` 本地即可复现）：

| 首页 | 研究结果 | 分享页 |
|---|---|---|
| ![Hotel Go 首页](docs/web/home.png) | ![Hotel Go 决策卡](docs/web/research.png) | ![Hotel Go 分享页](docs/web/share.png) |

移动端截图：[首页](docs/web/home-mobile.png) · [研究结果](docs/web/research-mobile.png) · [分享页](docs/web/share-mobile.png)。

CLI 输出同一张决策卡（[完整页面](docs/examples/card-shanghai.html)）：

![Hotel Go 决策卡 CLI 示例](docs/examples/card-shanghai.png)

静态示例不提供预订跳转；部署后 `/go/...` 会记录点击并跳转。重新生成：

```bash
stay-agent research --brief briefs/shanghai.json --real --source live --out reports/card.json
stay-agent render --card reports/card.json --out docs/examples/card-shanghai.html
```

---

## 快速开始

### 环境要求

- Python 3.12
- 可访问外网（实时模式）
- 实时模式需要以下 key（离线演示不需要）：

| 能力 | 环境变量 | 用途 |
|---|---|---|
| 酒店价格 | `STAY_SERPAPI_API_KEY` | SerpApi Google Hotels |
| 交通 | `STAY_AMAP_API_KEY` | 高德驾车路线 |
| 网页攻略 | `STAY_BOCHA_API_KEY` | 博查网页搜索 |
| AI 综合 | `STAY_DEEPSEEK_API_KEY` | DeepSeek 生成决策卡 |

天气使用 Open-Meteo，不需要 key。

### 安装

```bash
git clone https://github.com/cyrus-leung666/hotel-go.git
cd hotel-go
python3 -m venv .venv
.venv/bin/pip install -e .
cp .env.example .env
# 按需填写 .env 中的 key
```

### 方式一：离线体验（不需要任何 key）

仓库自带录制好的三城快照，可以直接回放：

```bash
.venv/bin/stay-agent research \
  --brief briefs/shanghai.json \
  --source replay --snapshot product-2026-11-28 --fake \
  --out reports/card-shanghai.json
```

打开 `reports/card-shanghai.json` 即可查看决策卡。

### 方式二：实时数据 + 模板卡（不调用 LLM）

```bash
.venv/bin/stay-agent research \
  --brief briefs/shanghai.json \
  --source live --fake \
  --out reports/card-shanghai.json
```

需要 SerpApi + 高德 + 博查 key；生成确定性模板卡，便于核对数据。

### 方式三：实时数据 + AI 综合

```bash
.venv/bin/stay-agent research \
  --brief briefs/shanghai.json \
  --source live --real \
  --out reports/card-shanghai.json
```

需要全部 key。一次研究的模型成本约 **¥0.01–0.06**，通常在 10–40 秒内完成。

---

## 网页版（本地）

产品网页版由 FastAPI（`apps/api`）+ Next.js（`apps/web`）组成；默认 replay 演示，不需要任何 key。

```bash
# 终端 1：研究 API（默认 http://127.0.0.1:8000）
make web-api

# 终端 2：Web 前端（首次先 cd apps/web && npm install）
make web-ui
# 打开 http://localhost:3000
```

- `/`：行程简报表单；`/research/{job_id}`：SSE 进度 + 决策卡；`/s/{share_id}`：只读分享页。
- 默认 `STAY_WEB_DATA_SOURCE=replay`，演示快照只覆盖固定日期；表单里的日期可自定义，但需切到「实时数据」（配置 `.env` 中的 SerpApi/DeepSeek；博查/高德可选）。
- API 契约与字段说明见 [`docs/web-api.md`](docs/web-api.md)。
- Docker：`docker compose -f docker-compose.web.yml up --build`（需要当前用户加入 `docker` 组）；网页在 `:3000`，API 在 `:8000`。
- 本地截图：[首页](docs/web/home.png)、[研究结果](docs/web/research.png)、[分享页](docs/web/share.png)。

## API 费用由谁承担

- 默认 `replay` 演示：不调用外部 API，零 API 成本。
- 切到 `live`：SerpApi、高德、博查、DeepSeek 的调用费由**部署这个服务的人（服务运营方）**承担；终端用户不需要自备 key。
- 当前后端通过 `STAY_RESEARCH_DAILY_CAP`、`STAY_SERPAPI_MONTHLY_BUDGET`、`STAY_BOCHA_MONTHLY_BUDGET`、`STAY_DEEPSEEK_MONTHLY_BUDGET_CNY` 和缓存控制运营方成本；配置见 [`docs/deployment.md`](docs/deployment.md)。
- 如果要让用户自己付费，需要另外做 BYOK（用户填自己的 key）或账户 / 额度 / 订阅计费；当前版本未实现。

---

## 如何描述你的行程

把行程写成一个 JSON 文件（可参考 `briefs/` 下的三城示例）：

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

| 字段 | 必填 | 说明 |
|---|---|---|
| `city` | 是 | 当前支持上海、广州、深圳 |
| `checkin` / `checkout` | 是 | 入住/退房日期，需在未来 60 天内 |
| `budget_per_night` | 是 | 每晚预算（100–10000 元） |
| `party` | 否 | 独自 / 情侣 / 朋友 / 带娃 / 带老人 |
| `preferences` | 否 | 位置优先 / 安静 / 含早 / 近地铁 / 高评分 / 可取消 |
| `origin` | 否 | 机场、车站或具体出发地，用于估算通勤 |
| `notes` | 否 | 想去的地方、特殊要求 |

---

## 决策卡怎么看

| 字段 | 含义 |
|---|---|
| `status` | `ready` 信息完整；`partial` 有可选来源缺失，但卡片可用；`failed` 酒店价格不可用，命令退出码为 1 |
| `hotels` | 推荐酒店列表，含价格、评分、推荐理由、取舍、来源 |
| `why_not` | 未入选酒店及具体原因 |
| `recommendation` | 预算优先、位置优先与一句话建议 |
| `sources` | 酒店/天气/交通/活动/网页来源清单 |
| `steps` | 每个数据步骤的状态；`partial` 时可定位缺口 |
| `disclaimer` | 价格与库存提示 |

**价格只来自数据提供方，AI 不生成、不补全价格。** 如果 AI 输出与来源不一致，系统会校验并回退到确定性模板卡。

---

## 数据从哪里来

- **酒店价格**：SerpApi Google Hotels 实时报价；
- **天气**：Open-Meteo 每日预报（仅未来约 15–16 天）；
- **交通**：高德驾车路线与耗时；
- **活动**：SerpApi Google Events（城市级）；
- **网页攻略**：博查搜索 + 正文抽取（best-effort，遇到反爬/JS 页面会自动尝试其他候选）。

所有外部请求都有超时、重试和降级；单个来源失败不会让整张卡不可用，而是标记为 `partial` 并在 `steps` 中说明。

### 缓存与配额

- 缓存窗口：酒店 6 小时、网页搜索/正文 24 小时、天气 3 小时、交通 1 小时、活动 24 小时。
- 旧数据最长保留到写入后 7 天；配额不足、等待刷新超时或来源请求失败时，会降级使用旧数据并标记为 `stale`。
- 请求发出前的配置错误（例如缺少 API key）会退还预占配额；网络/HTTP 失败仍计入，避免低估来源实际用量。
- SerpApi 默认每月 240 次预算；预算设为 `0` 表示关闭该限制。用量、今日研究次数和缓存状态可用 `stay-agent cache stats` 查看。

---

## 价格与可信度

- 价格字段由 provider 回填，AI 不输出价格；
- 每家酒店标注 `price_source` 与抓取时间；
- 卡片附带免责声明：价格随日期和库存变化，下单前请以 OTA 页面为准；
- 同一份行程简报可在录制快照上重复回放，结果可核对、可复现。

---

## 隐私与合规

- 所有 key 只存放在本地 `.env`，不进入仓库；
- 快照只保存 provider 返回的必要字段，不含 key、账号或用户隐私；
- 系统只读：不代订、不修改订单、不发起支付；
- 仅调用官方/授权 API，遵守各 provider 的配额与 ToS；
- 正文抽取只访问搜索结果中的公开页面，并拒绝内网/保留地址（SSRF 防护）。

---

## 当前版本的能力边界

- 当前只覆盖上海、广州、深圳；
- 天气只有未来约 15–16 天，更远日期会缺少天气信息；
- 活动数据为城市级，无法精确到区县；
- 部分攻略站点有反爬或依赖 JavaScript，正文可能抽取不到；系统会用其他候选补足，并将缺口标记在 `steps`；
- 不提供实时库存、锁价、预订或支付；
- 提供 CLI + JSON 决策卡与网页版两种使用方式；
- 价格与库存以 OTA 下单页为准，决策卡仅作行前参考。

---

## 常见问题

**没有 API key 可以体验吗？**  
可以，使用 `--source replay --fake` 回放仓库内置快照。

**`status=partial` 是什么意思？**  
至少一个可选来源失败或被跳过（例如某个网页反爬），卡片仍然可用；查看 `steps` 可定位具体缺口。

**为什么某些网页抓不到正文？**  
站点可能返回反爬页、验证页或依赖 JavaScript；系统会继续尝试其他候选，抓不到的内容不会进入卡片。

**价格和 OTA 页面不一致？**  
价格是查询时点的参考价，会随日期、库存和促销变化；请以下单页为准。

**支持其他城市吗？**  
当前版本覆盖三城。扩展城市需要接入对应酒店、交通和活动数据源。

**如何反馈问题或合作？**  
通过 GitHub Issues 提交：https://github.com/cyrus-leung666/hotel-go/issues

---

> Hotel Go 提供行前决策支持，不替代 OTA 的实时库存与交易页面。请在预订前核对价格、房型、取消政策与入住人数限制。
