# 部署（Phase 2，第 5 周）

## 目标形态

```
用户 → Streamlit/Next.js 前端（只读 Demo）
          ↓
       FastAPI（API Key 代理、限流、超时、成本上限）
          ↓
       Agent Runtime（DeepSeek + 状态机）
          ↓
       只读工具 + 合成酒店库
          ↓
       SQLite（Trace、请求日志、badcase）
          ↓
       cron（每日监控 + 回归 smoke）
```

## 最小部署

```bash
docker compose up --build
# http://127.0.0.1:8000/health
```

生产建议：

- 香港/新加坡轻量 VPS（学生机约 ¥10–30/月），Caddy/Nginx + Let's Encrypt；
- 或 Hugging Face Spaces / Render 免费层；
- **不建议**内地服务器公网 Demo（ICP 备案成本高）。

## 安全与成本

- `STAY_DEEPSEEK_API_KEY` 只放后端环境变量，前端永不接触；
- 每 IP 每日限流（默认 20 次）；
- 单任务最大步数 6、超时 30s、成本上限 ¥0.05；
- 只读工具白名单，禁止预订/写操作；
- `export_csv` 只能写 `outputs/`；
- 日志脱敏，不记录密钥、Cookie、个人信息。

## 可观测性

- `/metrics`：请求数、错误数、P95 延迟、累计成本；
- Trace JSONL：每次请求的模型、Prompt 哈希、工具参数/返回、token、延迟；
- 前端“报告问题”按钮：把 trace_id 写入 badcase 表；
- 每周导出 badcase，人工确认后加入回归集。

## 验收

- 公网 HTTPS 可访问；
- 限流生效；
- `/metrics` 有数据；
- badcase 能回流到回归集；
- 面试时能在 2 分钟内讲清“线上 trace → 离线用例 → CI 门禁”。

## 合规

- 默认合成数据；
- 如接真实公开页面：低频、只采公开字段、不存 PII、遵守 robots/ToS；
- README 明确学习用途，不提供预订/交易能力。
