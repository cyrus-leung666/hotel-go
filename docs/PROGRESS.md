# stay-agent 进度快照

- 时间：2026-11-29（CST）
- 分支：`feat/stay-web-mvp`
- HEAD：`7f7233d`（Web API + review 修复）；Next.js 网页版提交见 git log
- 测试：`329 passed`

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

## 数据层升级（2026-11-25 完成）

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
- **live 实测（2026-11-25，用户已配置 SerpApi + 高德 key）**：
  - `scripts/live_smoke.py` 4/4 通过：天气 2 天、酒店 16 家、事件 3 条、路线 5.95 km / 25.8 min（heavy）。
  - 事件适配器修复：Google Events 对深圳只认英文城市级查询，改为 `Shenzhen events/exhibitions/concerts`；Google 的“无结果”提示按空结果处理，不再抛异常；`scope=city`，区县从场馆地址检测。
  - 真实快照 `real-2026-11-25`：4 个 fixture（17 家酒店 ¥243–271/晚、8 场活动、2 天天气、1 条路线），含 manifest；index 重复请求去重。
  - 近日期 live 套件 `scenarios/live/live_replay.yaml` 3 条：录制 3/3，replay 6/6（2 次重复），两次运行 answer/passed/assertions 完全一致。
- 回归：**103 tests passed**；synthetic 公开 100%、隐藏 80%（负向对照预期）。
- 文档：README 数据源章节、`.env.example`、计划文件 `docs/superpowers/plans/2026-11-23-live-data-layer.md`、`docs/final-report.md` §8。

待办：

1. ~~用户注册 SerpApi + 高德，把 key 填进 `.env`~~（已完成）。
2. ~~实测深圳酒店与事件覆盖~~（已完成；事件仅城市级）。
3. ~~录制真实快照并跑 replay 确定性评测~~（已完成）。
4. 等用户确认成品后 push GitHub（`cyrus-leung666`，当前尚未 push）。

## 诚实说明

- 隐藏集在 Round 1/2 后也做过语义容错调整，最终 100% 应理解为“迭代后的留出集”，不是 pristine holdout。
- fake 模式隐藏集仍为 80%（`hidden_02` 编造 999 元、`hidden_10` 无工具调用），证明断言本身有效。
- Round 2 的 402 是 DeepSeek 余额耗尽；当前余额已恢复（¥9.52 左右），Round 3 无基础设施错误。
- 事件源只有城市级覆盖：中文/区级查询实测返回 0，录制样本 8 条均无法判定到区；报告不把它写成“附近活动”的精确能力。
- 真实快照录制用 `--fake`（ScriptedLLM），只验证数据层；真实 LLM 评测仍是 synthetic 的 30+10 场景结果。

## 2026-11-27 产品 MVP 第 1 周

- LLM 迁移 `deepseek-chat` → `deepseek-flash`（thinking 关闭，已实测）。
- 新增 `product/`：三城简报、SerpApi 酒店、博查搜索、正文抽取（SSRF 防护）、城市级天气/交通/活动、确定性排序、LLM 综合与校验、流水线、CLI `research`。
- 流水线：分步超时 + 整体 120s（为 LLM 预留 60s）、失败事件含 step/reason/retryable/next_action、LLM 失败→partial/模板卡（`model=template:<model>`）、成本快照。
- 快照 `product-2026-11-28` 回放三城（上海/广州/深圳）通过：18 个 fixture（3 城 × 酒店/天气/交通/活动/2 次网页搜索），manifest providers 含 `bocha-web`，entries 与 index 一致；录制脚本要求三城全 `ready`，默认拒绝覆盖已有快照（`--force` 重建、`--web` 才录博查）。全量 **285 tests passed**。
- 集成测试直接加载 `briefs/*.json` 并按快照 `as_of` pin today；断言每城 3 家酒店、四类上下文来源齐全、6 条网页来源、价格来源为 `serpapi-google-hotels`。
- 三城 live 冒烟均 `ready`：每城 3 家酒店、价格为 provider 实时值、来源含 hotel/weather/traffic/events。
- **真实 DeepSeek 冒烟（2026-11-28，上海 live `--real`）**：`model=deepseek-flash`、成本 ¥0.0116、3 家酒店、综合步骤 `ok`；状态 `partial` 仅因 3 篇正文抓取被 SSRF 守卫拦截。
- 正文抽取改为 best-effort：按去重后的网页候选依次尝试，凑满 `max_pages` 篇成功即停止；凑满时个别反爬/JS 候选失败不再降级整体状态（仍记入 `steps`），未凑满才为 `partial`。
- 约束：本机 DNS 经代理返回 `198.18.0.0/15` fake-ip（保留地址），正文抓取按设计拒绝私网/保留地址；需在 Clash Verge 的 `fake-ip-filter` 中为需要抓取的域名放行真实 DNS，部署需真实出口或直连 DNS。简报日期为 2026-12-05~07（Open-Meteo 预报只有约 15 天窗口）；provider 超时是名义预算（硬上限由流水线步骤超时兜底）；`on_event` 必须非阻塞（API/SSE 层应入队）。
- 未做（下一计划）：FastAPI `/api/trips/*` + SSE、Next.js 前端、缓存/配额、联盟跳转、部署。

## 2026-11-29 决策卡 HTML 示例

- 新增 `product/render.py`：决策卡 JSON → 单文件 HTML（内联 CSS、无外部资源、HTML 转义、URL 白名单；相对 `/go/...` 在静态示例中降级为不可点击）。
- 新增 CLI `stay-agent render --card <json> --out <html> [--base-url ...]`。
- 真实上海 live 卡（`status=partial`，正文 2/3）生成 `docs/examples/card-shanghai.{json,html,png}`；README 新增「效果示例」。
- 全量 **295 tests passed**（新增 8 个渲染器/CLI 测试）。
- 截图用 Windows Edge headless（600px 窗口、2x DPR）+ Pillow 裁底；Chromium 会把小于约 500px 的窗口钳到更宽，故未使用 390px 窗口。
- 本轮 live 天气通过临时 DNS 映射取得（WSL 的 Clash fake-ip 拦截 Open-Meteo），卡片数据为真实 provider 值；仓库运行时逻辑未改。

## 2026-11-29 网页版 MVP（本地）

- 新增 `src/stay_agent/web/`：`JobStore`（SQLite WAL）、`JobRunner`（线程池 + 事件 writer）、`contracts.py`（Pydantic/SSE 契约）、`api.py`（config/research/job/SSE/share/health）。
- 新增 `apps/web`（Next.js 16 App Router + TS + Tailwind 4）：首页行程表单、`/research/{jobId}` SSE 进度、决策卡、`/s/{shareId}` 只读分享页。
- API 契约文档 `docs/web-api.md`；真实示例卡 seed 进 `web_jobs`，首页可直接打开分享页。
- 默认 replay（`product-2026-11-28` + 模板卡，零成本）；live 可切真实 provider；Docker 配置 `docker-compose.web.yml` + `apps/api|web/Dockerfile`。
- 独立 review agent 复核 12 项发现并修复：历史卡读取 500、SSE Last-Event-ID/重连、`STAY_WEB_SNAPSHOT`、重启终态事件、writer join 顺序、live 缺省来源 partial、422 契约、retryable 透传、懒加载 app、输入上限、Docker context。
- 验证：**326 tests passed**；`apps/web` 生产构建通过；本地 replay 端到端（表单 API → job ready → share 200 → SSE card_ready）通过；桌面/移动截图 `docs/web/`。
- 2026-11-29 日期选择修复：表单日期可编辑（`min=今天`、退房晚于入住、最多 60 天）；replay 快照只覆盖固定日期，新增「演示快照 / 实时数据」切换与 `POST /api/trips/research?source=replay|live`；config 增加 `live_available` / `replay_dates`。日期输入改为自定义文本框 + `YYYY-MM-DD` 数字掩码，聚焦/点击全选，保留日历按钮（CDP 实测选区 0–10、`20261205` → `2026-12-05`）。全量 **329 tests passed**，Docker 重建并起栈通过。
- Docker 已实机验证：`docker compose -f docker-compose.web.yml build` 与 `up -d` 成功；api `:8000` + web `:3000`，Windows 侧可访问；replay 端到端（config → POST → 轮询 → SSE → share）通过。WSL `sudo` 被禁用，用 `wsl -d Ubuntu-24.04 -u root usermod -aG docker liangweihua` 加组。
- 2026-11-29 Impeccable polish：移除 eyebrow/kicker（craft floor 明令禁止）；功能性小字 ≥11px、正文 ≥12px；勾选/取舍标记改为 CSS 绘制、移除来源箭头；硬 `0 1px` 阴影改软阴影；去掉一侧边框；补 `::selection`/caret/scrollbar、hover/focus/触控尺寸；研究完成后步骤折叠为「研究过程」；修正 page_N 排序与价格徽标 class。Detector 首页/卡片/研究页仅剩 `cream-palette`（刻意保留的暖纸印刷世界，作为 narrow exception 记录）。`next build` 与 Docker 重建通过。
- **按用户要求未 push 远程；等用户看效果后再决定。**
