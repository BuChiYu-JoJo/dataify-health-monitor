# 任务：做出 Dataify 先自用监控第一版，并对着真实产物验证

你是在本目录实现代码的编码代理。不要写给宋涛看的产品方案，不要改需求说明 Canvas，不要打开或编辑 `/workspace` 下与本项目无关的目录。做完必须跑测试和一次真实探测，把验证结果写进 `VERIFICATION.md`。

工作目录：`/workspace/dataify-health-monitor`（新建项目，不要 git clone 任何仓库）。已有仓库 `BuChiYu-JoJo/Tongyong-Monitoring` 只作概念参考，不要克隆；那里的 F01/F02 是 15 分钟一次的 Playwright 功能检查，是旧节奏，绝不能当作本监控阈值。本项目是运行健康拨测：页面 1 分钟、接口 5 分钟窗口，不能绑 Playwright 子进程。

## 目标

先自用第一版：对草案已列的客户可感知关键路径做发现，并按已拍默认阈值做告警判定。先不向客户露出。开发接收告知的具体通道未指定：只留通知接口/Outbox，禁止编造飞书/钉钉/企微/邮件通道，禁止配置真实 Webhook，禁止向外发送任何消息。

## 已拍阈值（必须精确实现，「或」是并列条件，不是同时满足）

1. 页面类（官网、文档站、仪表盘、数据集商店等）：每 1 分钟查一次，连续 3 次失败再告警（大约 3 分钟）。百分比不作为页面类告警依据。不要把成功率 80% 或 HTTP 5xx 占比 1% 套到页面类上。
2. 接口类（Web API、SERP API、网页采集 API、视频采集 API、通用采集 / Unlocker、代理、MCP、网页监控 API）：时间窗口 5 分钟，成功率低于 80% 告警；或连续 3 次失败也告警。
3. HTTP 5xx：连续 3 次，或 5 分钟内占比超过 1%。与接口类一并适用。占比 1% 不套到页面类。

不要使用文档里的 timeout_ms、wait、任务周期、节点轮换间隔、用量预警、积分预警等功能配置数字当本监控阈值。不要另定一套每条线不同的数字。

## 检查目录（只做这些，不扩覆盖、不编造未确认路径）

只把「关键路径」写成检查项。背景对照（新闻/法律/深页、全量接口、管理/计费/用量预警配置口、内部口）不要做成检查。`网页监控 API` 是被监控的对外产品，不是观测底座，不要用它去拨测官网或其他产品。已有 Uptime 探活本轮不接入。不要把 `/zh/` 或裸域 SSL 写成已确认故障去「验证故障」。测试环境 `*.dataify-dev.com` 不在范围。

### 页面类（HTTP GET，不登录、不提交表单、不点获取验证码）

成功：完成 HTTP 且状态码为 2xx 或 3xx。失败：超时、连接失败、4xx、5xx。页面类 5xx 只计入该条的连续失败，不用 5xx 占比规则。

官网（https://www.dataify.com）：
- `/` 首页
- `/products` 产品枢纽
- 各产品页：`/products/search`、`/products/extract`、`/products/map`、`/products/serp-api`、`/products/web-scraper`、`/products/scrapers`、`/products/universal-scraping`、`/products/video-scraping`、`/products/video-search`、`/products/proxies`
- 数据集商店：`/products/dataset`、`/products/dataset/store`
- 定价：`/pricing`
- MCP：`/mcp`
不要做新闻、招聘、法律页、数据集深页、scrapers/store 深页、全部定价子页。

文档站：
- https://doc.dataify.com/
- https://doc.dataify.com/llms.txt
- 各产品线简介入口（中文页）：Web API `https://doc.dataify.com/9576930m0`；SERP `8551317m0`；网页采集 `8850525m0`；视频 `8826827m0`；Unlocker `8541042m0`；网页监控 `9748777m0`；MCP `9299688m0`；新手指南 / Token `8824839m0`；公共 API `8826798m0`
不要做返回字段长表、MCP 客户端配置页、FAQ、SKILLS。

仪表盘（只探测页面能否打开，不登录）：
- https://dashboard.dataify.com/
- https://dashboard.dataify.com/login
- https://dashboard.dataify.com/register
- 两种 Quick Start 写法都列为检查，但标注路径未确认为同一页：`/quick-start` 与 `/dashboard/quick-start`
- https://dashboard.dataify.com/mcp-config
- https://dashboard.dataify.com/web-api?tool=search
- https://dashboard.dataify.com/dashboard/api-store
- https://dashboard.dataify.com/video-api/collect
不要编造网页监控菜单的精确路由，不要编造未确认的 Token 管理 / 账单路径（`/settings` 与 `/dashboard/settings` 未确认，先不做）。

### 接口类（目录必须登记，live 探测必须无副作用）

登记这些关键路径：
- Web API：POST https://aiwebapi.dataify.com/search、/extract、/map
- SERP：POST https://scraperapi.dataify.com/request
- 网页采集：POST https://scraperapi.dataify.com/builder；以及 tasks_status、tasks_list、tasks_download、get_latest_task_status。完整 Host 仅 download 页给出 `api.dataify.com`，其余三个 Host 未确认：目录里要标明 Host 未确认，live 不要对未确认 Host 乱猜去打。
- 视频采集：POST https://scraperapi.dataify.com/builder（可标注文档另有 `?platform=1`）；不要把未确认的任务查询复用写成已确认。
- Unlocker：POST https://webunlocker.dataify.com/request
- MCP：https://mcp.dataify.com/mcp ，以及按需 `/sse`；协议方法 tools/list、tools/call。live 只做无副作用可达性（例如 MCP initialize/tools/list 或 HTTP 可达），不要用客户 Token 真去 tools/call 业务工具，不要打账户/统计类工具。
- 代理：目录登记「客户发流量所依赖的入口连通」，文档示例为 dataify.top / dataify.vip / 静态 ip:port。这些示例不是保证不变的唯一入口。本轮未购买、禁止实连付费代理。代理线只做夹具/阈值验证，不做真实代理连接。
- 网页监控 API：POST https://aiwebapi.dataify.com/watch/jobs/create、/delete、/resume、/pause、/list、/update，以及 /watch/checks/list。禁止对 create/delete/resume/pause/update 做 live 写入。list 类若做 live，只能无凭证探可达性，不能创建任务。

无凭证 live 探测的判定（只用于 reachability，不要把它当成客户业务成功率）：
- 超时、连接失败、HTTP 5xx = 失败
- HTTP 401/403 = 入口可达（未持凭证），记为 reachable_auth_required，不计入业务失败
- 不要发送会创建任务、采集、搜索计费、解锁、下单、发验证码的请求体。若必须 POST 才能打到路由，只用空或明显非法的最小请求，预期 4xx/401，且不得产生任务。
- 业务成功率（5 分钟 80%、连续 3 次失败）和 HTTP 5xx 占比，必须用夹具/记录数据验证，不要靠对生产乱打来凑样本。

## 实现要求

- 用 Python 3 标准库 + pytest。少依赖，代码要严，不要大而全框架。
- 核心要有：检查目录、探测执行、带时间戳的结果账本、阈值判定器、通知接口。
- 阈值判定必须可注入时钟（fake clock），用夹具样本验证，不要靠 wall-clock 等 3 或 5 分钟。
- 通知：定义 `AlertSink`（或同等接口），实现日志 sink 和本地 outbox（写文件/sqlite）。未配置通道时绝对不要把记录标成已送达（禁止假 sent）。未配置就是未发送。
- 提供 CLI，至少：
  - 跑 pytest 夹具验证
  - `probe --once --live-pages`：对页面类关键路径做一次真实 GET
  - 可选对无副作用的接口入口做一次可达性探测（严格遵守上面的安全规则）
- 判定器要用测试覆盖这些分支（每条都要真正跑过）：
  - 页面：连续 2 次失败不告警，第 3 次失败告警
  - 页面：中间一次成功会打断连续失败
  - 页面：即使 5 分钟内失败占比很高，只要不是连续 3 次，也不按百分比告警
  - 接口：5 分钟窗口成功率 <80% 告警；>=80% 且连续失败 <3 不因成功率告警
  - 接口：成功率仍高但连续 3 次失败也告警
  - HTTP 5xx：连续 3 次告警；窗口内 5xx 占比 >1% 告警；两个条件是「或」
  - HTTP 5xx 占比规则不应用到页面类检查
  - 未配置通知通道时 outbox 不得写已送达
- 不要启动长期后台守护还声称完成；循环调度可以有，但验收以一次探测 + 夹具判定为准。
- 不要 git init 后强制推远程，不要申请 GitHub 仓库，不要发外部请求除上述只读探测外。
- 不要读取或打印任何密钥。本项目不需要 Dataify Token。
- 用户代理字符串用明确的内部拨测标识，例如 `DataifyHealthMonitor/0.1`。超时要短而合理（例如页面 15s 量级），这是探测超时，不是产品功能 timeout_ms。

## 验证与交付

1. 实现并跑通全部 pytest，把命令和结果写入 `VERIFICATION.md`。
2. 对页面类关键路径跑一次真实 GET（`--live-pages`），记录每条 URL、状态码、耗时、成败。这是只读探测。
3. 在 `VERIFICATION.md` 写清：验证了什么、结果如何、哪些检查只做了夹具没有 live、告知通道未接线、未完成项。
4. 不要把「已接好具体通道」写成完成。不要把 live 401 当成产品故障。

先写可跑的最小完整实现，再验证，再补 `VERIFICATION.md`。开始动手。
