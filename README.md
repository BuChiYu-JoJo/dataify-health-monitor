# Universal Health Monitor（多项目通用合成监控与 AI 预警平台）

面向多项目稳定运行与即时预警的通用合成监控平台（当前 **v1.5**），内置 **Dataify** 完整预置项目，支持在独立 React Web 控制台可视化管理任意多个项目，覆盖金字塔分层探测、预算熔断、AI 双层归因、RBAC 安全治理、公开状态页与 PulseDeck 平滑迁移。

---

## 核心特性

### 1. 金字塔分层探测（7 种监控器类型）
- **L1 通用探活与站点巡检**：
  - `http_ping`：状态码区间、关键字/响应体积基线（`min_bytes`/`max_bytes`）、瞬时网络错防抖重试、**HTTPS TLS 证书到期天数预警**；
  - `sitemap_audit`：站点地图 XML 巡检与抽样校验；
  - `proxy_probe`：代理连通与批量并发采样（如 `20×5` 采样成功率 + 观察态防抖）。
- **L2 业务 API 与异步编排**：
  - `api_request`：JSON / Form 入参、`{{ENV:变量名}}` 环境变量/密钥库安全注入、控制台自动登录态（Session 缓存）、双重 JSON/SSE 解包、JSONPath 业务码与非空断言；
  - `api_async`：两步异步提交 + 轮询（提交严禁重试、自动记录 `task_id`、跨重启续查、按项目独立日预算硬熔断）。
- **L3 浏览器渲染与现场留证（可选 Playwright）**：
  - `browser_render`：抓 SPA 白屏、JS 运行时报错与静态资源/CDN 4xx-5xx，失败重试后自动留存现场 PNG（工作台直接预览；配置 `MONITOR_IMAGE_UPLOAD_URL` 后自动插图进钉钉 Markdown 卡片）。
- **L0 被动指标接入（预留兼容）**：
  - `metric_ingest`：支持 `POST /api/projects/{pid}/ingest` 与 `cli ingest --project <pid>`，可零改动接入服务端 1m/5m 聚合指标。

### 2. 判定、AI 归因与多通道升级告警
- **通用判定引擎**：连续失败、5 分钟窗口成功率、HTTP/业务 5xx 占比、小样本保护、慢响应、TLS 证书到期、L3 渲染失败、账号认证/额度隔离、恢复通知防抖。
- **双层 AI 调查摘要**：Layer 1 确定性规则归因 + Layer 2 可选 LLM 摘要（超时或未配置自动降级）。
- **通知与升级治理**：按项目路由的钉钉加签机器人（支持按技术负责人 `@userId`）、通用 JSON Webhook、Dry-Run 预览；内置**维护窗口静默**、**告警 Ack 认领**、重复提醒节流，以及默认关闭的双开关门禁**语音电话升级通道**。

### 3. 平台安全与协作治理
- **多用户认证与 RBAC**：`admin` / `viewer` 角色隔离、PBKDF2-HMAC-SHA256 密码哈希、HMAC-SHA256 HttpOnly Session Cookie、脱敏操作审计日志；非回环绑定或启用 `--auth-required` 时强制登录（首次访问引导初始化管理员）。
- **Fernet 加密密钥保险箱（Secrets Vault）**：密钥与普通配置严格分库，经 `cryptography.fernet` 静态加密落盘于 `var/secrets.json`（已被 `.gitignore` 忽略），前端与 GET 接口**只写不回显**；配置校验强拦截明文 Token / Bearer / Webhook。
- **实时控制台与公开状态页**：FastAPI + Uvicorn + SSE 实时推送 + OpenAPI（`/docs`）；独立 React 19 + TypeScript + Tailwind CSS 4 + ECharts 5 前端（总览趋势图、30 次心跳条、模板库与脱敏 JSON 批量导入导出、告警历史、成员与技术负责人管理）；支持按项目开启严格白名单脱敏的匿名公开状态页（`/status/{project_id}`）。

---

## 技术栈与核心模块

- **后端**：Python 3.10+、`FastAPI` + `Uvicorn`、`httpx`、`cryptography`（Fernet）、`SQLite (WAL)`，可选 `Playwright`（见 [requirements.txt](requirements.txt)）。
- **前端**：`React 19`、`TypeScript 5.8`、`Vite 6`、`Tailwind CSS 4`、`ECharts 5`、`Lucide`（见 [web/package.json](web/package.json)）。

| 模块 / 目录 | 职责说明 |
|---|---|
| `dataify_monitor/ui.py` & `ui_assets.py` | FastAPI ASGI 主应用（REST API、SSE `/api/events`、OpenAPI `/docs`、托管 `web/dist`，保留 v0.1~v0.3 兼容契约） |
| `dataify_monitor/projects.py` | 多项目注册表（`var/projects.json`），内置 Dataify 预置模板、明文凭据强拦截、按项目成本估算 |
| `dataify_monitor/runners.py` & `browser_probe.py` | L1/L2 通用执行器（`http_ping`/`sitemap_audit`/`proxy_probe`/`api_request`/`api_async`）与 L3 Playwright 浏览器探针 |
| `dataify_monitor/scheduler.py` | 多项目三轨隔离调度守护（同步 / 异步 / 浏览器单并发）、启动错峰防风暴、L0 `ingest` |
| `dataify_monitor/storage.py` & `metrics.py` | SQLite WAL 滚动账本（按 `project_id` 隔离）、按项目日预算闸门、过期数据自动清理、24h/7d/14d 趋势与 30 次心跳聚合 |
| `dataify_monitor/evaluator.py` & `triage.py` | 通用告警判定器与双层 AI 调查摘要生成 |
| `dataify_monitor/channels.py` & `voice_alerting.py` | 钉钉加签机器人 / 通用 JSON Webhook 路由与双开关门禁语音升级通道 |
| `dataify_monitor/auth.py` & `secrets_store.py` | 多用户 PBKDF2/Session RBAC、脱敏审计日志、Fernet 静态加密密钥库 |
| `dataify_monitor/owners.py`、`maintenance.py`、`public_status.py` | 技术负责人目录（`@userId` 与脱敏号码）、计划内维护窗口与告警 Ack、严格白名单公开状态页 |
| `dataify_monitor/templates_store.py` | 内置与自定义监控模板库、批量变更与脱敏 JSON 导入/导出 |
| `dataify_monitor/jsonpath_lite.py` & `cli.py` | 轻量 JSONPath 提取、`{{ENV:...}}` 模板渲染与统一 CLI 入口 |
| `web/src/` | React 控制台源码（`OverviewPage`、`MonitorsPage`、`AlertsPage`、`SettingsPage`、`AdminPage`、`PublicStatusPage`） |
| `tools/import_pulsedeck_catalog.py` | PulseDeck 监控目录离线迁移与分批切流打包工具 |

---

## 快速上手（本机开发与测试）

### 1. 安装依赖

```powershell
# 后端依赖
pip install -r requirements.txt

# 可选：启用 L3 真实浏览器渲染探针
pip install playwright
playwright install chromium

# 前端依赖与构建（构建产物 web/dist 会被后端自动托管）
cd web
npm ci
npm run build
cd ..
```

### 2. 运行自动化测试

```powershell
python -m pytest -q
```

> 说明：如本机未执行 `playwright install chromium`，可跳过真实浏览器测试：`python -m pytest -q -k "not real_playwright"`。

### 3. 启动 Web 控制台与前后端联调

```powershell
# 仅启动后端控制台（默认回环免登录，访问 http://127.0.0.1:8765/ ，API 文档 http://127.0.0.1:8765/docs ）
python -m dataify_monitor ui --host 127.0.0.1 --port 8765

# 开启多用户 RBAC 鉴权（首次访问在页面创建首位管理员，或通过 CLI 预建）
python -m dataify_monitor ui --host 127.0.0.1 --port 8765 --auth-required

# 可选：前端热更新开发模式（Vite 代理至后端 8765）
cd web && npm run dev
```

### 4. 常用 CLI 命令

```powershell
# 创建控制台登录用户（admin / viewer）
python -m dataify_monitor create-user --username ops --password "your-strong-pass" --role admin

# 多项目统一调度试跑（默认仅跑免费探针；按需加 --enable-paid / --enable-browser）
python -m dataify_monitor watch-projects --cycles 1 --dry-run-notify

# L0 被动聚合指标接入测试（CLI 或 POST /api/projects/<pid>/ingest）
python -m dataify_monitor ingest --project dataify --file metrics.json --dry-run-notify

# 兼容 v0.1/v0.2 的 Dataify 单项目命令
python -m dataify_monitor catalog
python -m dataify_monitor canary --dry-run
python -m dataify_monitor probe --once --live-pages
```

---

## 生产部署

### 方式一：Docker Compose（推荐）

内置多阶段构建 [Dockerfile](Dockerfile)（自动构建 React 前端并打包 Python 3.11 运行时）与 [docker-compose.yml](docker-compose.yml)：

```bash
# 如需在容器内运行 L3 Playwright，可将 docker-compose.yml 中 INSTALL_PLAYWRIGHT 改为 "true"
docker compose up -d --build
```

默认仅监听 `127.0.0.1:8765` 并强制启用 `--auth-required`，数据持久化到 `./var`。对外或团队内网访问建议配合 [deploy/nginx.conf.example](deploy/nginx.conf.example) 配置 HTTPS 反向代理（已包含 `/api/events` SSE 禁缓冲配置）。

### 方式二：Linux `systemd` 部署

1. 将仓库部署至 `/opt/dataify-health-monitor`，安装 `requirements.txt` 依赖并在 `web/` 下执行 `npm ci && npm run build`。
2. 初始化受保护环境变量文件：
   ```bash
   cd /opt/dataify-health-monitor
   mkdir -p var
   cp .env.example .env && chmod 600 .env
   ```
3. 按需调整 [deploy/dataify-monitor.service](deploy/dataify-monitor.service)（多项目模式可改用 `watch-projects --enable-paid --enable-browser`）与 [deploy/dataify-monitor-ui.service](deploy/dataify-monitor-ui.service) 并启用：
   ```bash
   sudo cp deploy/dataify-monitor.service deploy/dataify-monitor-ui.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now dataify-monitor dataify-monitor-ui
   ```
4. 本机可通过 SSH 端口转发安全访问：`ssh -L 8765:127.0.0.1:8765 user@your-linux-host`，或使用 Nginx 反代。

---

## 更多文档

- [docs/README.md](docs/README.md)：产品需求、实现规划、信号口盘点与行业调研索引
- [deploy/PULSEDECK_CUTOVER_GUIDE.md](deploy/PULSEDECK_CUTOVER_GUIDE.md)：PulseDeck → Universal Health Monitor 分批切流与退役操作手册
- [VERIFICATION.md](VERIFICATION.md)：v0.1/v0.2 阶段真机与夹具验证记录
