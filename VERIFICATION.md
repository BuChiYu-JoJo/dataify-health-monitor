# 验证说明（Dataify 先自用监控第一版）

验证时间均为上海时间。实现由 `agy --model claude-opus-5-5-high` 写出。写本文件时，agy 已因 Claude/GPT 五小时额度用尽退出（约 2026-12-01 00:02），未再换模型续跑。下列结果是对着目录里真实产物复核后的记录，不是额度耗尽前的未完成草稿。

## 1. pytest 夹具验证

命令（在 `/workspace/dataify-health-monitor`）：

```bash
.venv/bin/pytest -q
```

结果：95 项全部通过，退出码 0（2026-12-01 00:02 复核再跑一次，同样全部通过）。

> 2026-12-01 14:21 修正「HTTP 200 + 业务 401/403 信封」分类后重跑：**154 passed**，退出码 0。详见第 6 节。

已拍阈值相关分支都用 fake clock / 夹具跑过，包括：

- 页面：连续 2 次失败不告警，第 3 次失败告警
- 页面：中间一次成功打断连续失败
- 页面：5 分钟内失败占比很高，但不是连续 3 次，不按百分比告警
- 页面：HTTP 5xx 只计入连续失败，不套 5xx 占比 1%
- 接口：5 分钟窗口成功率 <80% 告警；恰好 80% 且连续失败不足 3 次，不因成功率告警
- 接口：成功率仍高但连续 3 次失败也告警
- HTTP 5xx：连续 3 次告警；窗口内占比 >1% 告警；恰好 1% 不告警；两个条件是「或」
- 无凭证可达性记录（`mode=reachability`）不进入业务成功率 / 5xx 判定
- 未配置通知通道时 outbox 状态为 `unsent_no_channel`，`delivered_at` 为空，不标记 `sent`

接口类业务成功率与 HTTP 5xx 占比只做了夹具验证，没有对生产打业务请求凑样本。

## 2. 页面类真实 GET（`--live-pages`）

跑了两次只读 GET，36 条页面关键路径全部打到。成功条件：HTTP 2xx/3xx。失败多为 TLS EOF 或握手超时，两次失败集合不完全重叠，更像探测侧偶发，不能据此断定页面已持续故障。

第一次：2026-11-30 22:58，成功 31，失败 5。失败项：

- `https://www.dataify.com/products/extract` SSL EOF
- `https://www.dataify.com/products/serp-api` SSL EOF
- `https://www.dataify.com/products/web-scraper` SSL EOF
- `https://www.dataify.com/pricing` SSL EOF
- `https://dashboard.dataify.com/video-api/collect` 握手超时（约 15s）

第二次：2026-11-30 23:04，成功 28，失败 8。失败项：

- `https://www.dataify.com/products/serp-api` SSL EOF（两次都失败，仅此一条）
- `https://www.dataify.com/products/universal-scraping` SSL EOF
- `https://www.dataify.com/mcp` SSL EOF
- `https://dashboard.dataify.com/` 握手超时
- `https://dashboard.dataify.com/register` SSL EOF
- `https://dashboard.dataify.com/quick-start` 握手超时
- `https://dashboard.dataify.com/mcp-config` SSL EOF
- `https://dashboard.dataify.com/dashboard/api-store` SSL EOF

判定：没有任何一条达到连续 3 次失败，未发出告警。两次探测的 `alerts_emitted=0`。原始记录在 `verification/live_pages_run1.txt`、`verification/live_pages_run2.txt` 和对应 `.json`。

## 3. 无凭证接口可达性（可选 live）

时间：2026-12-01 00:01。只打目录允许的可达性入口，空或最小请求体，不带凭证，不对写操作和未确认 Host 发请求。

| 入口 | HTTP | 当时分类 | 说明 |
|---|---|---|---|
| POST aiwebapi `/search` `/extract` `/map` | 401 | `reachable_auth_required` | 入口可达，未持凭证，不计入业务失败 |
| POST scraperapi `/request` | 200 | `reachable` | 见下方正文复核；已修正为 `reachable_auth_required`（第 6 节） |
| POST scraperapi `/builder` | 200 | `reachable` | 见下方正文复核；空 body，未见创任务；已修正（第 6 节） |
| POST webunlocker `/request` | 200 | `reachable` | 见下方正文复核；已修正（第 6 节） |
| POST mcp.dataify.com `/mcp` | 无状态码 | `failure` | TLS EOF |
| GET mcp.dataify.com `/sse` | 200 | `reachable` | 只读头 |
| POST aiwebapi `/watch/jobs/list`、`/watch/checks/list` | 401 | `reachable_auth_required` | 未创建监控任务 |

汇总：`reachable_auth_required` 5，`reachable` 4，`failure` 1。可达性记录不进入 5 分钟成功率 / 5xx 判定，本次无告警。

正文复核（2026-12-01 00:01:51，只读前数百字节，见 `verification/http200_body_check.txt`）：

- `/request`：HTTP 200，body `{"code":401,"data":"API Key 不能为空"}`
- `/builder`：HTTP 200，body `{"code":401,"data":"参数错误"}`
- webunlocker `/request`：HTTP 200，body `{"code":401,"data":"认证权限失效，需检查token有效性"}`

这三条当时（00:01）按 HTTP 状态被记成 `reachable`。**此问题已在 2026-12-01 14:21 修正**，见第 6 节；本节表格保留为当时的原始记录。

未做 live 的接口项（目录已登记，`live=none`）：网页采集任务查询（Host 未确认或路径未拼）、视频 builder 与网页采集同 URL 不重复打、代理入口（禁止实连付费代理）、watch 的 create/delete/resume/pause/update（禁止 live 写入）。

## 4. 通知通道

未接线，也没有实现飞书 / 钉钉 / 企微 / 邮件 / Webhook。`AlertSink` 只有日志和本地 outbox。未配置通道时状态为 `unsent_no_channel`，不写 `sent`。本次 live 没有触发告警，`var/outbox.sqlite` 为 0 行，`var/alert_state.json` 为空对象。

不要把「已接好具体通道」写成完成。

## 5. 未完成项

- 开发接收告知的具体通道仍未指定，通知只留了接口和 outbox
- ~~三条接口 HTTP 200 但 body 为鉴权/参数错误信封，可达性分类仍按状态码记为 `reachable`~~ → 已修正（第 6 节）
- `VERIFICATION.md` 不是 agy 自己写完的：Claude/GPT 五小时额度在约 2026-12-01 00:02 耗尽（提示约 3 小时 49 分后重置，对应窗口到 12-01 03:51），已按要求停止，没有改用其他模型
- 已有 Uptime、向客户露出、业务成功率的 live 样本，本轮按范围不做

## 6. 修正：可达性对「HTTP 200 + 业务 401/403 信封」的分类（2026-12-01 14:21）

### 改了什么

- `dataify_monitor/probe.py`
  - `HttpResponse` 新增 `body: bytes | None`（正文前段；未读 / 读失败为 `None`）。
  - `Transport` 多一个参数 `max_body`；`urllib_transport(..., max_body=0)` 默认不读正文。`max_body>0` 时只 `read(max_body)`，即最多 4KiB（`MAX_BODY_BYTES = 4096`）。2xx 与 HTTPError（4xx/5xx）都适用。响应 `Content-Type` 为 `text/event-stream` 时一律不读。读体时出异常则 `body=None`，不影响按状态码分类。
  - 新增 `envelope_code(body)`：解析 JSON 对象的 `code` 字段，数字或数字字符串都认（`401` / `"403"`）。不是 JSON、截断、非 UTF-8、不是对象、`code` 为布尔或非数字时，返回 `None`。
  - `classify_reachability(status, body=None)` 的规则，按顺序：
    1. 无状态码（超时 / 连接失败 / TLS）或 HTTP 5xx → `failure`（5xx 时不看正文）
    2. HTTP 401/403 → `reachable_auth_required`
    3. 正文信封 `code` 为 401/403 → `reachable_auth_required`
    4. 其他有响应 → `reachable`
  - `probe_one`：页面 `max_body=0`，`classify_page(status)` 不变，不看正文。可达性里 GET（即 MCP `/sse`）也是 `max_body=0`，读完头就关。只有非 GET 的可达性探测才读 4KiB 正文前段。**探测请求本身不变**：照旧无凭证、空 body（MCP `/mcp` 仍只发 initialize），`FORBIDDEN_HEADERS` 校验不变。
- `dataify_monitor/ledger.py`：`ProbeResult` 新增可选字段 `biz_code`，只作记录。旧 JSONL 读取兼容，缺这个字段时为 `None`。evaluator **未改**，照旧只消费 `mode=page` / `mode=business`。
- `tests/test_probe.py`：`FakeTransport` 支持 `body` 和 `max_body`，会按 `max_body` 截断。新增用例：
  - HTTP 200 + `{"code":401,...}`，用了三条 live 实际正文 → `reachable_auth_required`，`biz_code=401`
  - HTTP 200 + `{"code":"403",...}` → `reachable_auth_required`
  - HTTP 200 + 普通成功 JSON / 非 JSON / 空正文 / 未读正文 / 坏 JSON / 非 UTF-8 / 大包截断 → `reachable`
  - HTTP 401 状态码，无正文、空正文、有正文三种 → 仍是 `reachable_auth_required`
  - HTTP 5xx，即使正文带 `code:401` → 仍是 `failure`
  - 页面 200，正文含 `code 401` 或随便什么 → 仍是页面 `success`；页面请求的 `max_body=0`；`classify_page` 只有 `status` 一个参数
  - MCP `/sse`：`max_body=0`，不读正文
  - 20 条信封 401 + 20 条 503 的可达性记录喂给 `evaluate`，结果为 `[]`，即不进业务成功率 / 5xx 阈值
  - 用本机 127.0.0.1 服务器测真实 urllib：只读前 4096 字节；HTTP 401 时读到正文；默认不读；`text/event-stream` 不读且不阻塞

### 测试结果

```bash
cd /workspace/dataify-health-monitor && .venv/bin/pytest -o addopts="" -q
```

结果：`154 passed in 1.17s`，退出码 0。之前 95 项全部保留，都通过。

### live 复核（只打三条已证实入口）

时间：2026-12-01 14:21:18（上海）。经 `probe_one` + `urllib_transport` 发出，只打下面三条：POST、空 body、请求头只有 `User-Agent: DataifyHealthMonitor/0.1` 和 `Content-Type: application/json`，没有 Authorization / Cookie / API Key。正文最多读 4096 字节。没打其他入口，没打 watch 写接口，没猜 Host，没实连代理。这次复核没写 `var/ledger.jsonl`，也没跑判定或告警。原始输出在 `verification/http200_envelope_recheck.txt`。

| 入口 | HTTP | 正文摘要 | 业务码 | 新分类（mode=reachability） |
|---|---|---|---|---|
| POST `https://scraperapi.dataify.com/request` | 200 | `{"code":401,"data":"API Key 不能为空"}` | 401 | `reachable_auth_required` |
| POST `https://scraperapi.dataify.com/builder` | 200 | `{"code":401,"data":"参数错误"}` | 401 | `reachable_auth_required` |
| POST `https://webunlocker.dataify.com/request` | 200 | `{"code":401,"data":"认证权限失效，需检查token有效性"}` | 401 | `reachable_auth_required` |

这三条现在都记为「入口可达、未持凭证」，不进接口业务成功率，也不进 HTTP 5xx 阈值判定。

### 仍未完成

- **告知通道仍未接线**：没接飞书 / 钉钉 / 企微 / 邮件 / Webhook，告警只到日志和本地 outbox（`unsent_no_channel`）。这次没改通知相关代码，也没对外发消息。
- 第 3 节里其余入口（aiwebapi、MCP 等）这次没重新 live；MCP `/sse` 的 `reachable`（只读头）判定不变。

## 7. 先自用配置前端（2026-12-01）

验证时间均为 Asia/Singapore（UTC+8，与上海时间同时钟）。

实现由 `agy --model claude-opus-5-5-high --effort high` 写出（2026-12-01 15:28:55 启动，工作目录 `/workspace/dataify-health-monitor`）。agy 在声称测试已通过、准备做真实闭环之前，于 15:36:34 因第三方额度耗尽退出（`RESOURCE_EXHAUSTED` / HTTP 429：`Third-party quota reached... Resets in 151h15m2s`，约 2026-12-07 22:51 刷新）。未换模型。下列结果是额度耗尽后，对着已落盘产物独立复核并补做闭环的记录，不是 agy 的口头结论。本文件第 1–6 节历史未改写。

### 做了什么

在已有 CLI 之上加了一层只给内部用的配置前端，不替代 CLI，不向客户露出。

- 内置 57 项目录（`catalog.py`）和已拍默认常量（`evaluator.py`）保留为上限 / 出厂值。
- 新增 `dataify_monitor/config.py`：有效配置 = 内置 + 覆盖文件（只存差异）。可调范围仅限已登记项的启停、已确认 Host 内的 URL、备注，以及这一套已拍阈值数字。
- `evaluate()` / `AlertEngine` / CLI 的 `catalog|probe|evaluate|loop` 都读同一份有效配置；停用项不参与随后的探测与判定。
- 新增 `dataify_monitor/ui.py` 与 CLI 子命令 `ui`：标准库 `http.server` + 一页 HTML，默认只绑 `127.0.0.1:8765`。可查看有效目录与阈值，提交允许的修改，只读展示与当前目录相关的最近 firing / resolved。非法改配返回 400 且不落盘。
- 安全约束继续由目录与配置校验共同守住：不能把 `live=none` 项改成可 live，不能把 URL 改到未确认 Host 或 `dataify-dev.com`，不携带凭证，不探测试环境，不实连付费代理。

### pytest

```bash
cd /workspace/dataify-health-monitor && .venv/bin/pytest -q
```

结果：**230 passed in 6.41s**，退出码 0（原有约 154 项全部保留并通过，新增覆盖层 / 校验 /「CLI 读到前端改配」/ UI 测试约 76 项）。

### 真实闭环

独立脚本：`verification/frontend/run_closed_loop.py`。使用隔离的覆盖文件、账本和 outbox，**没有改写** `var/ledger.jsonl`、`var/outbox.sqlite`、`var/alert_state.json`，也没有生成 `var/config.json`。前端在 `127.0.0.1:18765` 启动，经本机 HTTP API 改配，再用 CLI 读同一份文件。时间：2026-12-01 15:39:02–15:39:03。

1. `GET /` 与 `GET /api/config`：页上有「部署位置与访问入口、访问控制仍未拍，本刀不定」；已拍默认数字与常量一致（60 / 3 / 300 / 80 / 3 / 3 / 1）；已登记 57，停用 0。
2. `POST /api/config` 停用 `page.www.home` 后：
   - `.venv/bin/python -m dataify_monitor catalog --config verification/frontend/config.json` 显示该行为 `off`，`page.www.mcp` 为 `on`，`disabled=1`。
   - `probe.select()`（CLI `probe` 的同一选择函数）结果 45 项，不含 `page.www.home`，仍含 `page.www.mcp`。
   - 夹具账本对 home 与 mcp 各写 3 条页面失败，再跑 `evaluate --ledger verification/frontend/ledger_disable.jsonl`：只发出 `page.www.mcp` 的 `firing`（`alerts_emitted=1`），输出中没有 home。
   - 对照：经前端重新启用 home，同一账本、空状态再 evaluate：home 与 mcp 都 firing（`alerts_emitted=2`），说明不是碰巧。随后再次停用 home。
3. 阈值对照（先改回只停用 home、阈值仍为已拍默认）：
   - `page.www.mcp` 只有 2 次连续失败时，`evaluate` 为 `alerts_emitted=0`。
   - 经前端把 `page_consecutive_failures` 改为 2，同一账本变为 mcp firing；告警 detail 里 `consecutive` 为 2。
   - 接口夹具 4 次成功 + 1 次失败（HTTP 400，成功率恰好 80%，无 5xx）：默认下限 80% 时不因成功率告警；经前端把 `api_min_success_rate_pct` 改为 90 后，同一账本发出 `api.webapi.search` 的 `api_success_rate_below_80pct_5m`（规则 id 保持稳定，detail 中 `min_success_rate_pct` 为 90）。
4. 经前端尝试非法改配，全部 HTTP 400、`rejected=true`，且 `verification/frontend/config.json` 内容与 SHA 不变：
   - 给页面套用成功率 80% / 5xx 占比 1%
   - 按「官网」分别定数
   - 给写操作项 `api.watch.jobs_create`（内置 `live=none`）开 live
   - 新增未登记项 `page.www.blog`
   - 把 `page.www.dataset` 的 line 改成「数据集」
   - 把 `page.www.home` 的 URL 改到 `https://www.dataify-dev.com/`
5. 停掉前端、端口已关闭后，同一 `--config` 再跑 `catalog` 与 `evaluate`：home 仍为 `off`，阈值仍是连续失败 2 / 成功率 90，2 次失败账本仍发出 mcp firing。CLI 不启前端也能读同一份有效配置并独立运行。

原始输出在 `verification/frontend/`（含 `closed_loop.log`、`config.json`、各次 catalog/evaluate 文本、`illegal_rejects.json`）。闭环留下的覆盖文件是验证用差异，不是正式环境默认；日常不带 `--config` 且没有 `var/config.json` 时，CLI 仍走内置目录与已拍默认。

### 如何启动前端

```bash
cd /workspace/dataify-health-monitor
.venv/bin/python -m dataify_monitor ui                # 默认 http://127.0.0.1:8765/
# 或指定覆盖文件 / 端口：
.venv/bin/python -m dataify_monitor ui --host 127.0.0.1 --port 8765 --config var/config.json
```

只允许绑回环地址。部署位置与访问入口、访问控制仍未拍，本刀不定。

### 刻意未做

向客户露出或客户仪表盘；替代 CLI；通用监控平台 / 告警降噪 / RUM / 全量调用链；Uptime 接入；开发告知通道（仍是 `unsent_no_channel`）；改写已拍默认或另定响应时间 / 额度阈值；按 12 条线分别定数；把成功率或 5xx 占比套到页面类；扩大目录或改写第一版与草案的归属差异；业务拨测凭证管理；完整运维控制台；访问控制与部署方案（方案已留白，未编造）。
