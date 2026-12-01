# Dataify 12 条产品线接口与主要 UI 业务场景盘点清单

- **盘点日期**：2026-11-30（Asia/Shanghai）
- **盘点性质**：严格只读对照，不是开工测试，也不是改草案页。
- **本轮未做**：未登录正式仪表盘 `https://dashboard.dataify.com`；未向任何产品 API 发送 POST/写入请求；未创建任务、搜索、采集、开启预警、购买/续费代理、付款或注销会话；未访问测试环境 `*.dataify-dev.com`（该环境不是本轮覆盖项）；未改任何配置、Canvas 或 Teambition。
- **数字口径**：下文出现的秒数、天数、端口、结果条数等，均直接摘自现网文档或历史观察记录；没有在文档里看到的默认告警阈值或时间窗口，一律不补猜。11-17 英文化测试时账号写入的预警数值（如 1、10000、「-- / 10,000min」）**不是产品默认阈值**，只作为当时页面曾出现过的填写痕迹提及（如需）。

## 来源范围

1. **正式文档站（本轮逐页拉取并核对路径/方法的主源）**
   - 整站清单：https://doc.dataify.com/llms.txt（中文，201 条文档链接）、https://doc.dataify.com/en/llms.txt（英文，200 条）
   - 中文核心文档 126 篇 `.md` 全文已拉取（不含 49 篇搜索引擎「请求参数说明 / 返回字段说明」里的字段对照表；该 49 篇中的「请求参数说明」后另拉 26 篇中文 + 1 篇英文 Google Light，用于核对 `engine` 值）
   - 文档站点本身：https://doc.dataify.com/ 、https://doc.dataify.com/en
2. **官网公开页（本轮 GET）**
   - 现网 sitemap：https://www.dataify.com/sitemap.xml（2026-11-30 拉取，约 899 条 `<loc>`）
   - 已打开：https://www.dataify.com/ 、`/pricing`、`/mcp`、`/products/dataset`、`/products/dataset/store`、`/dataset/store`、若干产品页入口
   - 本地对照：`/workspace/dataify-mkt-recon/prod-sitemap-paths.txt`（文件日期 2026-11-26，路径较少，未含本轮现网 sitemap 中的 `/en/*` 与大量 dataset store 深页）
3. **本地历史取证（仅观察所见，不得写成本轮现网确认）**
   - `/workspace/en-regression-2026-11-19/NOTES.md`（2026-11-19，测试仪表盘 EN 侧栏）
   - `/workspace/l10n-credit-2026-11-17/`（web-api-flows.md、alerts-wallet-proxy.md 等，2026-11-17）
   - `/workspace/serp-alert-inspect/NOTES.md`
   - `/workspace/Dataify-EN-l10n-report-2026-11-17.md` 及 `/workspace/l10n-full-2026-11-17/`
   - `/workspace/2837-monitor-api-tutorial-2026-11-26/`（网页监控 API 文档既有盘点；本轮用现网 `.md` 复核接口，不把当时文档缺陷当作本轮新产出）
4. **组织记忆（只作环境名对照，测试环境不写入覆盖项）**：`/bot/organization/dataify` 记录正式仪表盘、文档站与监控 API Host。

## 本轮不覆盖

- 未点名的产品线或能力：AI Assistant、Affiliate Program、SKILLS（文档站有独立目录，仅在「文档站 / 仪表盘」中作为相邻入口提及，不升格为第 13 条线）
- 测试环境 `*.dataify-dev.com` 不得写成覆盖项
- 网页监控 API 只作为对外产品自身运行健康，不当作观测底座；本轮不展开 Uptime 接入细节
- WebPulse AI PRD 只作参考，不吸收成 RUM / 全量调用链 / 告警降噪平台
- 未登录故看不到的控制台内部 XHR、未打开的文档页：标「未确认」或「目录可见但本轮未打开」，不编造

## 文档中明确写出的官方 Host（只记写过的，不补全 Host 地图）

| Host | 文档/官网中的用途 | 信心 |
| --- | --- | --- |
| `https://aiwebapi.dataify.com` | Web API（`/search`、`/extract`、`/map`）与网页监控 API（`/watch/...`） | 确认（公共 API 页与第一次请求示例，监控接口页） |
| `https://scraperapi.dataify.com` | SERP `POST /request`；网页/视频采集 `POST /builder` | 确认（公共 API / 第一次请求；绝大多数 SERP 参数页） |
| `https://webunlocker.dataify.com` | 通用采集 / Unlocker `POST /request`；SDK 默认 Unlocker 基址 | 确认 |
| `https://api.dataify.com` | 公共 API（账户、地理、白名单、代理用户、静态节点、高带宽、部分使用统计与网页采集任务管理） | 确认（多数公共 API 页写出完整 URL；少数任务页只写路径） |
| `https://mcp.dataify.com` | MCP：`/mcp`（HTTP）、`/sse`（SSE） | 确认 |
| `https://dashboard.dataify.com` | 正式仪表盘 / 登录 / Token / MCP 配置等入口 | 确认（文档与官网 CTA） |
| `https://www.dataify.com`、`https://dataify.com` | 官网 | 确认（本轮 `www` 可打开；裸域 `dataify.com` GET 出现 SSL EOF，见文末） |
| `https://doc.dataify.com` | 文档站（Apifox 托管痕迹：配图走 `api.apifox.com`） | 确认 |
| `https://ipinfo.dataify.cc` | 代理快速入门里用于验证连通性的探测目标，不是产品业务 API | 确认（文档示例） |
| `dataify.top`、`*.dataify.vip` | 动态住宅 / 高带宽入口示例 | 确认（文档 curl 示例；高带宽主机名为示例节点，不一定是固定通用入口） |
| `https://webscraper-data.dataify.com` | 视频采集快速入门中的结果文件示例域名 | 仅作为文档示例出现 |
| `https://serp.dataify.com/request` | 仅出现在「谷歌轻量级 json」中文页的「获取代码」示例 | **与主流 Host 不一致，未确认是否为有效官方入口** |
| `https://scraper.dataify.net/builder` | 出现在网页/视频「第一次请求」部分语言示例中 | **与 `scraperapi.dataify.com` 不一致，未确认** |

鉴权（文档所写，未实跑）：

- Web API、SERP、网页/视频采集创建、Unlocker、网页监控：请求头 `Authorization: Bearer <token>`；文档多次写「不支持自定义 token 请求头」。
- 部分公共 API 使用统计页：Header `ApiKey: {your_api_key}`（与 Bearer 并存于不同页面，网页采集使用统计页正文与 curl 示例还互相矛盾，见文末）。
- 账户 / 地理 / 白名单 / 代理用户等多数公共 API 页**未写鉴权方式** → 鉴权细节未确认。
- MCP：推荐 `Authorization: Bearer`；不支持自定义头的客户端可用 URL 查询参数 `token=`；二者同时存在时 Header 优先。
- Token 获取：仪表盘 → 设置 → Token 管理。文档中的直达 URL 写法不统一，见「跨线共享能力」。

---

# 1. Web API

## 1.1 接口清单

同一 Host：`https://aiwebapi.dataify.com`。均为 `POST`，鉴权 `Authorization: Bearer`。`Content-Type` 第一次请求示例为 `application/x-www-form-urlencoded`。

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `https://aiwebapi.dataify.com/search` | 网页搜索（Search）：按关键词检索实时网页，可选提取正文 | 公共 API：https://doc.dataify.com/9577955m0.md ；第一次请求：https://doc.dataify.com/9577270m0.md ；参数：https://doc.dataify.com/9577728m0.md |
| POST | `https://aiwebapi.dataify.com/extract` | 内容提取（Extract）：把指定 URL 转为 Markdown / HTML / links 等 | 公共 API：https://doc.dataify.com/9577959m0.md ；第一次请求：https://doc.dataify.com/9577279m0.md |
| POST | `https://aiwebapi.dataify.com/map` | 站点发现（Map）：发现站点内页面 URL | 公共 API：https://doc.dataify.com/9577968m0.md ；第一次请求：https://doc.dataify.com/9577294m0.md ；参数：https://doc.dataify.com/9577673m0.md |

文档写出的关键调用约定（不是独立接口）：

- Search 示例：`unique_id=search_web`，另有 `query`、`max_results`、`source`、`country`、`language`、`extract_content`、`extract_options` 等（https://doc.dataify.com/9577270m0.md）。
- MCP 工具页补充 Search 模式与固定标识（https://doc.dataify.com/9299705m0.md）：`search_web` / `search_news` / `search_shopping` / `search_scholar`。这些是同一 `/search` 接口的 `unique_id`，不是新路径。
- Extract 示例：`unique_id=extract`。Map 示例：`unique_id=map`。
- 计费说明（https://doc.dataify.com/9577780m0.md）：以响应体 `code=200` 为计费依据；**HTTP 层状态码恒为 200**，不能作为计费或重试判断。Search 未开内容采集时按搜索请求次数计费，且写明「每次请求最多返回 10 条搜索结果」。Extract 按成功获取的结果详情数量；Map 按成功发现的 URL 数量。
- 响应代码页（https://doc.dataify.com/9577848m0.md）：业务码 200/400/401/404/405/413/415/429/500。这是对照表，不是接口。
- SDK（https://doc.dataify.com/9299192m0.md 等）把上述三个调用封装为 `POST /search|extract|map`；Python/JS 文档用环境变量 `AI_WEB_API_BASE_URL`，**未在 SDK 页写死** `aiwebapi.dataify.com`（第一次请求页已写死该 Host）。

**未在正式文档中看到、因此不写入接口清单的：** 独立的 Batch / Export HTTP 路径。历史 Playground 有 Batch 内容提取与 Markdown/JSON 下载，见 UI 场景，不上升为已确认 API。

文档缺陷（对照用，不改正文接口）：「内容提取 · 参数说明」页示例 curl 误写为 `https://aiwebapi.dataify.com/search`（https://doc.dataify.com/9577750m0.md 第 181 行），与第一次请求和公共 API 页的 `/extract` 不一致。

## 1.2 关键路径 vs 背景对照

- **建议作为客户可感知关键路径**：`POST /search`、`POST /extract`、`POST /map`。这是完成产品主能（搜、抽、发现）必须直接调用的三条接口。获取 Token、打开文档/官网/仪表盘登录是使用入口，见跨线节。
- **背景对照**：计费规则与响应码文档；用量预警配置（跨线，非本产品调用 API）；仪表盘内部 XHR（本轮未登录，未确认）；SDK/MCP 是同一组能力的封装，不另计新的 REST 路径。
- **区分理由**：客户集成时必须打到的是这三条 POST；计费/预警/控制台配置不构成「发起一次 Web API 调用」本身。

## 1.3 主要 UI 业务场景

- **官网（本轮确认）**：产品页 `/products/search`、`/products/extract`、`/products/map`（https://www.dataify.com/sitemap.xml）。首页 CTA 含 `https://dashboard.dataify.com/web-api?tool=search`、`https://dashboard.dataify.com/mcp-config`（https://www.dataify.com/ 本轮 HTML）。定价总页 `/pricing` CTA 含 `https://dashboard.dataify.com/login`、`/register`、`/quick-start`。
- **文档站**：简介 https://doc.dataify.com/9576930m0.md 、快速入门 https://doc.dataify.com/9577008m0.md 、三次「第一次请求」、参数说明、计费、响应代码；公共 API 三页。快速入门/简介引导注册登录 `https://dashboard.dataify.com/login`。
- **仪表盘（文档已写入口，控制台页本轮未打开）**：登录后使用 Web API。官网已给出 `/web-api?tool=search`。
- **仪表盘 Playground（仅观察所见，2026-11-17，测试仪表盘，路径 `/web-api`）**：Search / Extract / Batch 内容提取；结果区有 Markdown / JSON 下载；当时 Map 未打开。见 `/workspace/l10n-credit-2026-11-17/web-api-flows.md`。Developer Integration 与 `pip install dataify-sdk` 的耦合未完全确认。上述为历史 UI，不是本轮现网确认。

## 1.4 信心与来源

- **确认**：三条 POST 路径、Host、Bearer、Search/Extract/Map 的 `unique_id` 示例、计费口径中的「每请求最多 10 条」——来自本轮拉取的正式文档。
- **仅观察所见**：Playground 的 Search/Extract/Batch/导出菜单——2026-11-17 测试仪表盘。
- **未确认**：Batch 是否存在独立 HTTP API；Map 在现网 Playground 的完整交互；SDK 默认 AI Web 基址是否等于 `aiwebapi.dataify.com`；登录后仪表盘内部接口。

---

# 2. SERP API（搜索引擎 API）

## 2.1 接口清单

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `https://scraperapi.dataify.com/request` | 按 `engine` 调用各搜索引擎，返回 JSON/HTML 等搜索结果 | 第一次请求：https://doc.dataify.com/8551412m0.md ；公共 API：谷歌 https://doc.dataify.com/8531423m0.md 、Bing https://doc.dataify.com/8532113m0.md 、Yandex https://doc.dataify.com/8532130m0.md 、DuckDuckGo https://doc.dataify.com/8532143m0.md ；各「请求参数说明」页示例均为同一 URL |
| POST | `https://api.dataify.com/api/open/serp_use_stat` | 查询 SERP 使用统计（按小时/天等，页内有说明） | https://doc.dataify.com/8537538m0.md |

这是**同一条采集入口**，用 Body 参数 `engine` 区分引擎，而不是多条路径。本轮从中文「请求参数说明」页（及英文 Google Light）核对到的 `engine` 值如下（均为 `POST /request`）：

- Google：`google`、`google_ai_mode`、`google_news`、`google_images`、`google_maps`、`google_flights`、`google_jobs`、`google_local`、`google_videos`、`google_shopping`、`google_lens`、`google_trends`、`google_play`、`google_scholar`、`google_finance`、`google_hotels`、`google_patents`、`google_light`
- Bing：`bing`、`bing_news`、`bing_images`、`bing_videos`、`bing_maps`、`bing_shopping`
- 其他：`yandex`、`duckduckgo`

对应中文参数页见 llms.txt「数据服务 > 搜索引擎 API > 请求参数说明」。`google_light` 中文页：https://doc.dataify.com/9714958m0.md ；英文页：https://doc.dataify.com/en/9714962m0.md 。

补充约定（摘自文档，不是新接口）：

- 公共 API「谷歌搜索」写 `engine` 固定为 `google`，并注明传 `tbm=isch/shop/nws/vid` 时在 Google 引擎内路由到对应子引擎（https://doc.dataify.com/8531423m0.md）。这与参数页把图片/新闻等写成独立 `engine=google_images` 等并存，属于文档两种写法，本轮未实跑验证哪一种是唯一正确用法。
- 输出 `json`：参数页常见 1=JSON、2=JSON+HTML、3=HTML、4=Light JSON（精简字段）。
- 「谷歌轻量级 json」页存在严重自相矛盾：路由参数写 `engine=google_light`，表格「默认值/固定值」却写 `google`；调用示例 Host 为 `https://serp.dataify.com/request`；英文 Light 页甚至**没有写出请求 Host**。主流 SERP 页均为 `scraperapi.dataify.com`。**不把 `serp.dataify.com` 列为已确认官方 Host。**
- 使用统计页鉴权写 Header `ApiKey:{your_api_key}`。

计费说明：https://doc.dataify.com/8551409m0.md（本轮已打开，未把其中未核对的数字当作阈值写入）。响应代码：https://doc.dataify.com/8551411m0.md 。简介 / 快速入门 / FAQ：https://doc.dataify.com/8551317m0.md 、https://doc.dataify.com/8551408m0.md 、https://doc.dataify.com/8551326m0.md 。

「返回字段说明」下 Google/Bing/Yandex 共 23 篇中文页 + 对应英文页：目录可见，本轮未逐页打开（只为核对引擎值打开了请求参数页）。

## 2.2 关键路径 vs 背景对照

- **关键路径**：`POST https://scraperapi.dataify.com/request`（含各 `engine`）。这是客户完成一次 SERP 查询的唯一文档化产品入口。
- **背景对照**：`POST /api/open/serp_use_stat`（用量统计，不发起搜索）；用量预警页（跨线）；返回字段对照表；计费/响应码文档。
- **区分理由**：主能是「发出搜索并拿到结果」；统计与预警是用量治理，不是搜索本身。

## 2.3 主要 UI 业务场景

- **官网（确认）**：https://www.dataify.com/products/serp-api 、https://www.dataify.com/pricing/serp-api 。
- **文档站**：简介 → 快速入门 → 第一次请求 → 参数/字段/计费/FAQ；公共 API 四个引擎任务页 + 使用统计。快速入门引导 `https://dashboard.dataify.com/login`。
- **仪表盘（仅观察所见，2026-11-17/19）**：侧栏「SERP API」；用量预警路由 `/serp-api/alert`（`/workspace/l10n-credit-2026-11-17/alerts-wallet-proxy.md`）。参数抽屉、任务表等为历史观察。本轮未打开正式控制台。

## 2.4 信心与来源

- **确认**：`POST /request` 与上述 `engine` 字符串、公共 API 四引擎页、使用统计路径——本轮文档。
- **仅观察所见**：仪表盘 SERP 入口与 `/serp-api/alert`——2026-11 历史走查（测试仪表盘）。
- **未确认**：`serp.dataify.com` 是否可用；`tbm=` 与独立 `engine=` 的权威关系；登录后 SERP Playground 内部接口；返回字段页是否还引入新路径（按已读结构，预期仍是同一 `/request`，但未逐页打开故不假装已核对）。

---

# 3. 网页采集 API

## 3.1 接口清单

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `https://scraperapi.dataify.com/builder` | 创建网页采集任务（按 `spider_name` / `spider_id` / `spider_parameters` 等） | 第一次请求：https://doc.dataify.com/8577814m0.md ；快速入门：https://doc.dataify.com/8577751m0.md ；公共 API 创建任务：https://doc.dataify.com/8540481m0.md |
| POST | `/api/open/web_scraper/tasks_status` | 按任务 ID 数组查询运行状态（Running/Ready/Failed） | https://doc.dataify.com/8854542m0.md 。该页**未写完整 Host** |
| POST | `/api/open/web_scraper/tasks_list` | 分页获取任务列表 | https://doc.dataify.com/8854544m0.md 。未写完整 Host |
| POST | `/api/open/web_scraper/tasks_download` | 按任务 ID 获取结果下载地址（`type`: json / csv） | https://doc.dataify.com/8854546m0.md 。页内同时写「请求地址 `https://api.dataify.com/`」+ 上述路径 |
| POST | `/api/open/web_scraper/get_latest_task_status` | 获取最新任务状态 | https://doc.dataify.com/8854547m0.md 。未写完整 Host |
| POST | `/api/open/scraper_use_stat`（页内示例写成 `https://api.example.com/api/open/scraper_use_stat`） | 网页采集使用统计 | https://doc.dataify.com/8854558m0.md 。**Host 为占位域，不能当作已确认官方 Host** |

创建任务 Body 要点（https://doc.dataify.com/8540481m0.md 、第一次请求）：`spider_name`（如 amazon.com）、`spider_id`（如 `amazon_product_by-asin`）、`spider_parameters`、`spider_errors`、`file_name`。鉴权在创建页为 Bearer。任务查询/下载页写「ApiKey 认证（通过 Header 传递）」，未给出 Header 名的统一示例。

下载页注意：返回的是「相对域名地址（无协议头），需拼接 `https://`」；URL 可能含 `api_key` 查询参数，文档要求勿外泄。本轮未请求、未保存任何真实下载链。

站点专用参数页（本轮已打开）：亚马逊 https://doc.dataify.com/8577821m0.md 、Walmart https://doc.dataify.com/8742187m0.md 、eBay https://doc.dataify.com/8743315m0.md ，示例仍指向 `POST https://scraperapi.dataify.com/builder`。

API 请求配置：https://doc.dataify.com/8577820m0.md 。简介：https://doc.dataify.com/8850525m0.md 。

部分第一次请求语言示例出现 `https://scraper.dataify.net/builder`，与主流 `scraperapi.dataify.com` 不一致，**未确认**。

官网采集工具商店（是产品目录页，不是另写一套 API Host）：`/products/scrapers`、`/products/scrapers/store` 及多条工具详情（sitemap）。这些页对应的调用仍应回到 `/builder` + `spider_id`，本轮未把商店页 HTML 逐条对成接口清单。

## 3.2 关键路径 vs 背景对照

- **关键路径**：`POST /builder`（创建采集）；以及客户取回结果所依赖的 `tasks_status`、`tasks_list`、`tasks_download`、`get_latest_task_status`（路径已写，Host 仅 download 页给出 `api.dataify.com`）。
- **背景对照**：`scraper_use_stat`（统计；且 Host 为 example.com 占位）；用量预警（`/api-alert` 等，跨线）；云交付与 Webhook **配置**（控制台能力，见跨线节）。Webhook/云交付是结果投递通道，但文档未给出客户可调用的独立「配置 API」。
- **区分理由**：主能是创建任务并取回/投递结果；统计与预警是用量治理；配置口若只存在于控制台则不当作产品调用关键路径。

## 3.3 主要 UI 业务场景

- **官网（确认）**：https://www.dataify.com/products/web-scraper 、https://www.dataify.com/pricing/web-scraper 、https://www.dataify.com/products/scrapers 、https://www.dataify.com/products/scrapers/store 。
- **文档站**：简介 / 快速入门 / 第一次请求 / 请求配置 / 三家电商参数；公共 API 创建 + 四个任务接口 + 使用统计。快速入门出现控制台路径 `https://dashboard.dataify.com/dashboard/api-store` 与登录页（https://doc.dataify.com/8577751m0.md）。
- **云交付教程（跨线，但与本产品强相关）**：https://doc.dataify.com/9596353m0.md 。适用「网页数据采集和视频数据采集」。控制台入口：设置 → 云交付；或「网页/视频数据采集」→「任务与交付」→ 云交付配置。支持 S3 / 阿里云 OSS / 腾讯云 COS。一次最多补交付 10 个历史任务（文档数字，不是告警阈值）。
- **仪表盘（仅观察所见，2026-11-17/19）**：侧栏 Web Scraper API；`/api-store`；用量预警 `/api-alert`（另有 `/api-store/alert` 曾被记录为会强制中文，历史缺陷，不是新接口）；任务与投递 `/tasks`、统计 `/usage`、计价 `/pricing` 等出现在历史报告的网页采集语境中。本轮未打开正式控制台，路径是否仍完全一致未确认。

## 3.4 信心与来源

- **确认**：`POST /builder` 及创建参数、四个任务路径与 download 页给出的 `api.dataify.com`、参数页仍用同一 builder——本轮文档。
- **仅观察所见**：`/api-store`、`/api-alert` 等控制台路由——2026-11 历史走查。
- **未确认**：三个只写路径的任务接口的完整 Host（虽可合理推测为 `api.dataify.com`，但页上没写，不写成已确认）；`scraper_use_stat` 的真实 Host；`scraper.dataify.net`；任务接口鉴权头究竟是 `ApiKey` 还是 Bearer；视频任务是否复用这组 `web_scraper` 路径。

---

# 4. 视频采集 API

## 4.1 接口清单

文档站**没有**独立的「公共 API > 视频采集 API」目录。现网写出的调用入口与网页采集同一 Host/路径，用平台或 `spider_id` 区分：

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `https://scraperapi.dataify.com/builder?platform=1` | 快速入门给出的视频采集请求地址（`platform=1` 出现在快速入门） | https://doc.dataify.com/8577485m0.md |
| POST | `https://scraperapi.dataify.com/builder` | 「发送您第一个请求」与请求参数说明中的创建地址；公共 API 创建任务页亦写「YouTube 音频/视频请求地址」为同一 URL | https://doc.dataify.com/8577486m0.md 、https://doc.dataify.com/8593021m0.md 、https://doc.dataify.com/8540481m0.md |

创建页举例的视频 `spider_id`：`youtube_video_by-url`、`youtube_audio_by-url` 等。结果文件示例域名：`https://webscraper-data.dataify.com/...`（快速入门，示例而非独立 API）。

部分语言示例同样出现 `https://scraper.dataify.net/builder`，未确认。

**未在文档中看到**：独立的视频任务列表 / 下载 / 使用统计公共 API 目录。是否复用「公共 API > 网页采集API > 任务接口API」，**未确认**。

简介：https://doc.dataify.com/8826827m0.md 。API 请求构建器：https://doc.dataify.com/8582775m0.md （本轮已打开，内容很短，未另给新路径）。请求参数说明篇幅很长：https://doc.dataify.com/8593021m0.md ，示例仍指向 `/builder`。

## 4.2 关键路径 vs 背景对照

- **关键路径**：`POST /builder`（含文档中的 `?platform=1` 写法）。这是文档给出的发起视频采集的产品入口。
- **背景对照**：用量预警、云交付/Webhook 配置、积分消耗记录；若存在与网页采集共用的任务查询接口，在未确认复用前只作背景假设，不写入已确认清单。
- **区分理由**：客户完成「开始一次视频采集」直接打的是 builder；统计与预警不是采集本身。

## 4.3 主要 UI 业务场景

- **官网（确认）**：https://www.dataify.com/products/video-scraping 、https://www.dataify.com/products/video-search 、https://www.dataify.com/pricing/video-scraping 。本轮未把 `video-search` 与 `video-scraping` 的页面差异展开为两条产品线（覆盖名单只有「视频采集 API」）。
- **文档站**：简介 / 快速入门 / 第一次请求 / 构建器 / 参数说明。快速入门写出控制台路径 `https://dashboard.dataify.com/video-api/collect` 与登录页，并提到工具页「用量预警」「云交付」「Webhook 通知」「任务与交付」。
- **仪表盘（文档已写 `/video-api/collect`；其余为仅观察所见，2026-11-17/19）**：`/video-api/collect`、`/video-api/search`、`/video-api/enterprise`、`/video-api/price`、`/video-api/tasks`、`/video-api/usage`、`/video-api/alert`、`/video-api/cloud-delivery`（历史走查，测试仪表盘）。本轮未打开正式控制台。

## 4.4 信心与来源

- **确认**：`POST /builder` 与快速入门中的 `?platform=1`、文档中的 `/video-api/collect` 入口——本轮文档。
- **仅观察所见**：上述其余 `/video-api/*` 控制台路由——2026-11 历史走查。
- **未确认**：视频是否共享 `web_scraper` 任务/统计接口；`platform=1` 是否在所有调用中都需要；`scraper.dataify.net`。

---

# 5. 通用采集 / Unlocker

## 5.1 接口清单

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `https://webunlocker.dataify.com/request` | 对目标 URL 发起通用解锁/采集请求（JS 渲染、验证码等场景，文档称为通用采集 API / Web Unlocker） | 第一次请求：https://doc.dataify.com/8541107m0.md ；参数：https://doc.dataify.com/8541108m0.md ；公共 API「获取任务接口API」：https://doc.dataify.com/8540474m0.md |
| POST | `https://api.dataify.com/api/open/unlocker_use_stat` | Unlocker 使用统计 | https://doc.dataify.com/8545633m0.md |

简介 / 快速入门 / 计费 / 响应代码：https://doc.dataify.com/8541042m0.md 、https://doc.dataify.com/8541077m0.md 、https://doc.dataify.com/8541109m0.md 、https://doc.dataify.com/8541110m0.md 。

鉴权：Bearer。SDK 默认 Unlocker 基址写为 `https://webunlocker.dataify.com`（如 https://doc.dataify.com/9299195m0.md ）。MCP 对应工具名 `request_web_unlocker`，分类名常见 `web_unlocker`（https://doc.dataify.com/9299705m0.md ）。

## 5.2 关键路径 vs 背景对照

- **关键路径**：`POST /request`。客户完成一次解锁/通用采集只依赖这条。
- **背景对照**：`unlocker_use_stat`；用量预警 `/universal-scraping/alert`（历史观察，跨线）；计费与响应码文档。
- **区分理由**：主能是对 URL 发出解锁请求；统计与预警是用量治理。

## 5.3 主要 UI 业务场景

- **官网（确认）**：https://www.dataify.com/products/universal-scraping 、https://www.dataify.com/pricing/universal-scraping 。现网 sitemap **没有**独立的「网页监控」或「monitor」产品页。
- **文档站**：简介 → 快速入门 → 第一次请求 → 参数 / 计费 / 响应代码；公共 API 获取任务 + 使用统计。登录 CTA：`https://dashboard.dataify.com/login`。
- **仪表盘（仅观察所见，2026-11）**：侧栏「Web Unlocker API」；用量预警 `/universal-scraping/alert`。本轮未打开正式控制台。无证据表明 Unlocker 另有一套与 `/request` 不同的客户调用路径。

## 5.4 信心与来源

- **确认**：`POST https://webunlocker.dataify.com/request` 与统计路径——本轮文档。
- **仅观察所见**：控制台侧栏名与 `/universal-scraping/alert`——2026-11 历史走查。
- **未确认**：控制台 playground 内部 XHR；公共 API 页标题「获取任务接口API」与实际路径 `/request` 的语义是否还隐含「查询历史任务」的其它路径（页上只看到 `/request`）。

---

# 6. 数据集市场

## 6.1 接口清单

**正式文档站 llms.txt 中没有「数据集市场」的公共 API 目录，本轮也未在已拉取的核心文档中发现创建订单、下载完整数据集或检索市场的客户 REST 路径。不编造接口。**

与数据集相关的公开页面 / 入口（不是产品 API）：

| 类型 | 路径或入口 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| 文档入口 | 文档概览卡片指向 `https://www.dataify.com/dataset/store` | 从文档站跳到官网数据集商店 | https://doc.dataify.com/9012689m0.md |
| 文档入口 | 新手指南「仪表盘--数据集市场」链到登录页 | 引导登录后查看市场 | https://doc.dataify.com/8824839m0.md （href 为 `https://dashboard.dataify.com/login`，**未给出市场本身的仪表盘路径**） |
| FAQ | 常见问题「数据集」一节 | 说明类型、样本、交付格式、定价需联系客服等 | https://doc.dataify.com/9012751m0.md |
| 官网产品/商店 | `/products/dataset`、`/products/dataset/store`、`/products/dataset/store/dataset-*`、专题页如 `/products/amazon-dataset` 等；英文镜像 `/en/products/dataset/...`；另有大量 `/products/dataset/store/datamall/AUD-*` 深页 | 公开目录与数据集详情 | 本轮 https://www.dataify.com/sitemap.xml ；本轮已 GET `/products/dataset`、`/products/dataset/store`、`/dataset/store` |
| 文档概览表述 | 「多模态、多行业、可定制的高质量数据集」 | 产品能力描述，无 API | https://doc.dataify.com/9012689m0.md |

FAQ 已写明的业务事实（不是接口）：交付格式支持 CSV、JSON、Parquet、TXT、HTML、图片、视频等；更新频率按数据集而异（每日到每周，以市场页为准）；多数提供样本，完整数据需采购；报价联系客服；可定制。数量「请以仪表盘数据集市场的当前收录量为准」（本轮未登录，收录量未确认）。FAQ 中「250+ 行业/领域」为文档宣传语句，未在本轮打开的市场页上复核数字。

## 6.2 关键路径 vs 背景对照

- **关键路径（使用入口，而非调用 API）**：官网数据集商店与专题页；文档/新手指南引导的登录后「仪表盘数据集市场」（仪表盘具体路由未在文档写明）。客户主能是浏览、看样本、采购/定制、下载交付件——这些步骤在公开文档里走的是站点与客服，而不是一组已公布的 REST 接口。
- **背景对照**：无已确认的内部下载 API 可列；计费为「联系客服报价」，不是积分按次调用模型（至少文档如此描述）。
- **区分理由**：没有公开客户 API 就不能把臆测的下载接口写成关键路径。

## 6.3 主要 UI 业务场景

- **官网（确认）**：数据集总览、商店、多条垂直数据集专题；本轮 sitemap 比 11-26 本地清单多出 `/en/*` 与大量 `datamall` 详情页。
- **文档站**：概览卡片、新手指南、FAQ「数据集」；无独立「数据集 API」教程。
- **仪表盘**：文档只说到「仪表盘的数据集市场」，未给路径。**仅观察所见（2026-11-19 测试仪表盘 EN 侧栏）** 有 “Dataset Marketplace”。具体浏览/下单/下载步骤本轮未登录，**未确认**。

## 6.4 信心与来源

- **确认**：官网商店与专题页存在；文档无公开数据集 REST API 目录；FAQ 中的交付格式与「联系客服」采购路径——本轮文档与 sitemap / 页面 GET。
- **仅观察所见**：侧栏 Dataset Marketplace——2026-11-19 NOTES.md。
- **未确认**：仪表盘市场精确路由、登录后的下载/下单接口、是否存在未写入文档的客户 API；FAQ「250+」是否与现网商店一致。

---

# 7. MCP

## 7.1 接口清单

MCP 的客户入口是 **MCP 协议端点**，不是一组 REST 资源路径。文档写出的服务地址：

| 方法/协议 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| HTTP（Streamable HTTP / 文档称 HTTP 模式） | `https://mcp.dataify.com/mcp` | 远程 MCP 服务主入口；可用查询参数 `tools=` 限制可见工具，兼容参数 `token=` | 概述：https://doc.dataify.com/9299688m0.md ；远程模式快速入门：https://doc.dataify.com/9299699m0.md |
| SSE | `https://mcp.dataify.com/sse` | SSE 传输入口；文档写 Codex **仅支持 HTTP、不支持 SSE** | https://doc.dataify.com/9299699m0.md 、https://doc.dataify.com/9299703m0.md |
| MCP 协议方法 | `tools/list`、`tools/call` | 列出工具 / 按注册名调用工具（`name` 必须是 `tools/list` 返回的具体名） | https://doc.dataify.com/9299705m0.md |

鉴权：推荐 `Authorization: Bearer <token>`；URL `token` 仅兼容；同时存在时 Header 优先。`tools` 不传时「仅暴露免费工具」，调用付费工具会返回「当前工具不可用」（概述页）。免费工具清单的具体名单**未在概述页逐条列出**，未确认。

工具页称当前通过 `tools/list` 返回 **127** 个具体工具、分 5 大服务组（https://doc.dataify.com/9299705m0.md ，本轮已打开）：

1. 用户与账户工具 12 个（含 `query_user_balance`、`query_user_api_keys`、`scraper_task_status` 等）
2. 搜索引擎工具 25 个（Google 系列 17 + Bing 6 + `yandex_search` + `duckduckgo_search`）
3. 网页解锁工具 1 个：`request_web_unlocker`
4. Web API 工具 3 个：`ai_web_search`、`ai_web_extract`、`ai_web_map`
5. 电商、社媒、开发者与商业采集工具 86 个

`tools` 查询参数推荐填**分类名**（如 `google_serp`、`amazon`、`youtube`、`ai_web`、`web_unlocker`），与 `tools/call` 的具体注册名不是同一概念。完整工具表见该页，此处不复述全部 127 个名字。

控制台配置入口（文档写明）：`https://dashboard.dataify.com/mcp-config` ；Token：`https://dashboard.dataify.com/settings?tab=tokens`（概述页；与其他页的 `/dashboard/settings?tab=tokens` 写法并存）。

其它文档：数据服务「MCP教程配置」https://doc.dataify.com/9142554m0.md ；使用示例 / 输出格式 / FAQ：https://doc.dataify.com/9299706m0.md 、https://doc.dataify.com/9299707m0.md 、https://doc.dataify.com/9299709m0.md ；远程进阶 https://doc.dataify.com/9299703m0.md ；Agent 工具配置 17 个客户端页（目录可见，本轮未逐页打开，预期只是同一端点的客户端配法）；CLI：https://doc.dataify.com/9299672m0.md 等，亦引用 `https://mcp.dataify.com/mcp`，npm 包 `dataify-mcp-cli`，仓库 `https://github.com/dataify-server/cli`。

SKILLS（https://doc.dataify.com/9302652m0.md ）是相邻能力，**不纳入本条覆盖清单的新产品线**。官网 `/mcp` 页亦链到 SKILLS 文档，仅作入口观察。

## 7.2 关键路径 vs 背景对照

- **关键路径**：`https://mcp.dataify.com/mcp`（及按客户端需要的 `/sse`）；协议方法 `tools/list` / `tools/call`；获取 Token 与打开 `mcp-config`。这是客户把 Dataify 接到 Agent 并真正调用工具的路径。
- **背景对照**：账户/统计类 MCP 工具（`query_user_*`、使用统计等）是通过 MCP 暴露的治理能力，建议作背景对照，以免和「发起一次采集/搜索」混为同一类信号口；17 个 Agent 配置页是接入说明书。
- **区分理由**：主能是连上 MCP 并调用数据采集/搜索/解锁/Web API 工具；余额与统计工具服务于账户观察。

## 7.3 主要 UI 业务场景

- **官网（确认）**：https://www.dataify.com/mcp 、https://www.dataify.com/en/mcp 。CTA：`https://dashboard.dataify.com/login`、`https://dashboard.dataify.com/mcp-config`，并链到文档概述。另有 `/playground-chat`（sitemap 有，本轮未深读页面功能，不猜是否即 MCP 演示）。
- **文档站**：MCP 概述 / 工具 / 示例 / 远程模式 / 各客户端配置 / CLI。
- **仪表盘（文档已写 `/mcp-config`；侧栏 “MCP” 为仅观察所见，2026-11-19）**。历史报告写「MCP 页框为英文（未展开 Token）」，本轮未打开。

## 7.4 信心与来源

- **确认**：`/mcp`、`/sse`、Bearer / query token 优先级、工具页 127 及五组分类、`mcp-config` 入口——本轮文档与官网 `/mcp`。
- **仅观察所见**：仪表盘侧栏 MCP——2026-11-19。
- **未确认**：不传 `tools` 时「免费工具」的准确名单；17 个客户端配置页是否还有额外端点（未逐页打开）；`/playground-chat` 的准确产品归属；MCP 与 SDK 的运行时耦合。

---

# 8. 代理（网络基础设施）

## 8.1 接口清单

代理的**主使用方式是连接代理入口（账密或白名单）**，不是先打一条「发起代理请求」的 REST。文档用 `curl -x` 示例，探测目标为 `https://ipinfo.dataify.cc`（验证用，非业务 API）。

**A. 入口连接示例（文档原文，示例值不是保证不变的全局唯一入口）**

| 场景 | 文档示例 | 来源 |
| --- | --- | --- |
| 动态住宅 · 账密认证 | `curl -x "USERNAME:Password@dataify.top:6600" "https://ipinfo.dataify.cc"`；输出格式「账号 : 密码 : 地址 : 端口」；黏性会话可选 1–90 分钟 | https://doc.dataify.com/8799812m0.md |
| 动态住宅 · 白名单 | `curl -x "dataify.top:9999" "https://ipinfo.dataify.cc"`；格式「地址:端口」；白名单仅 IPv4，**总数上限 10 个** | https://doc.dataify.com/8804869m0.md |
| 高带宽 · 账户认证 | 示例 `Username:Password@qsef25o7.dataify.vip:4400`（主机名像节点示例，不一定是通用入口） | https://doc.dataify.com/8874653m0.md |
| 高带宽 · 白名单 | 示例 `dataify.vip:20000`；白名单上限同样写 10 个 IPv4 | https://doc.dataify.com/8874654m0.md |
| 静态 ISP | 验证示例：`curl -x ip:port -U user:pwd ipinfo.dataify.cc`；**未在正文写出通用域名**，节点地址在购买后的列表里查看 | https://doc.dataify.com/8811629m0.md |
| 静态数据中心 | 同样：`curl -x ip:port -U user:pwd ipinfo.dataify.cc`；购买成功后 30 分钟内可更换新节点（文档数字） | https://doc.dataify.com/8822229m0.md |

端点的国家/端口/域名，地理公共 API 描述为返回「国家名称、国家代码、端口范围和网络域名」（https://doc.dataify.com/8827017m0.md ）。国家/地区列表页 https://doc.dataify.com/8822414m0.md 已打开，是地区列表而非新的 REST 路径。

**B. 公共 API（`https://api.dataify.com`，均为文档所写 POST；多数页未写鉴权）**

账户（跨线也可归入计费，这里按文档归「公共API > 账户」列出，关键/背景划分见 8.2 与跨线节）：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/account/wallet_balance` | 查询积分/钱包余额 | https://doc.dataify.com/8826965m0.md |
| POST | `/api/open/account/flow_balance` | 查询流量余额及过期时间 | https://doc.dataify.com/8826954m0.md |
| POST | `/api/open/account/flow_stat` | 查询流量使用记录 | https://doc.dataify.com/8827012m0.md |

地理位置：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/geo/countries` | 国家列表（含端口范围、网络域名） | https://doc.dataify.com/8827017m0.md |
| POST | `/api/open/geo/states` | 州列表 | https://doc.dataify.com/8827030m0.md |
| POST | `/api/open/geo/cities` | 城市列表 | https://doc.dataify.com/8827035m0.md |
| POST | `/api/open/geo/asns` | ASN 列表 | https://doc.dataify.com/8827071m0.md |

网络服务用户（文档介绍声称支持列表/创建/编辑/删除，但 llms 目录里本轮只看到如下页）：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/proxy_users/update` | 更新网络服务用户（type：1 住宅，2 高带宽） | https://doc.dataify.com/8827432m0.md |
| POST | `/api/open/proxy_users/delete` | 删除网络服务用户 | https://doc.dataify.com/8827484m0.md |
| POST | `/api/open/proxy_users/flow_stat_daily` | 按天查询某用户流量 | https://doc.dataify.com/8827546m0.md |
| POST | `/api/open/proxy_users/flow_stat_hourly` | 按小时查询某用户流量 | https://doc.dataify.com/8827550m0.md |

白名单：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/white_list/list` | 读取白名单 | https://doc.dataify.com/8830984m0.md |
| POST | `/api/open/white_list/create` | 创建白名单 | https://doc.dataify.com/8831264m0.md |
| POST | `/api/open/white_list/delete` | 删除白名单 | https://doc.dataify.com/8831265m0.md |

静态 ISP / 数据中心：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/static/list` | 获取已购网络节点列表 | https://doc.dataify.com/8835866m0.md |
| POST | `/api/open/static/expire_time` | 查询节点过期时间 | https://doc.dataify.com/8844615m0.md |

动态高带宽：

| 方法 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| POST | `/api/open/unlimited/list` | 服务器列表 | https://doc.dataify.com/8844684m0.md |
| POST | `/api/open/unlimited/reboot` | 重启服务器 | https://doc.dataify.com/8844693m0.md |
| POST | `/api/open/unlimited/renew` | 续费（文档写自动使用账户余额支付） | https://doc.dataify.com/8844698m0.md |
| POST | `/api/open/unlimited/upgrade` | 升级 | https://doc.dataify.com/8846009m0.md |
| POST | `/api/open/unlimited/white_list/list` | 子账户白名单列表 | https://doc.dataify.com/8846011m0.md |
| POST | `/api/open/unlimited/white_list/create` | 添加子账户到白名单 | https://doc.dataify.com/8846699m0.md |
| POST | `/api/open/unlimited/white_list/delete` | 从白名单删除子账户 | https://doc.dataify.com/8846895m0.md |

公共 API 介绍：https://doc.dataify.com/8826798m0.md 。获取 token：https://doc.dataify.com/8826848m0.md 。集成页（AdsPower、BitBrowser、Puppeteer 等 8 篇）目录可见，本轮未逐页打开，预期是把上述入口填进浏览器/脚本，不预期新 Host。

## 8.2 关键路径 vs 背景对照

- **关键路径**：客户实际发流量所依赖的代理入口（住宅 `dataify.top` 示例端口、高带宽 `dataify.vip` 示例、静态节点 ip:port）；为生成/选择入口所需的地理列表 API；白名单与网络服务用户的管理（否则账密/白名单模式无法用）；静态节点 list、高带宽 list / reboot / 子账户白名单。这些直接决定「代理能不能连上、连到哪」。
- **背景对照**：`wallet_balance` / `flow_balance` / `flow_stat`（账户与用量）；高带宽 `renew` / `upgrade`（计费动作，文档写自动扣余额，本轮严禁调用）；用户流量统计。
- **区分理由**：主能是连通并使用网络节点；余额与续费是计费侧。介绍页声称存在的「查询用户列表 / 创建账号」接口在 llms 中**没有对应文档页**，不能当作已确认关键路径。

## 8.3 主要 UI 业务场景

文档写出的控制台导航（菜单用词以文档为准，本轮未登录验证是否与现网侧栏完全一致）：

- 动态住宅：网络服务 → 动态住宅网络 → 定价 / 网络设置 → 账户 / 端点生成器 / 白名单（https://doc.dataify.com/8799812m0.md 、https://doc.dataify.com/8804869m0.md）
- 高带宽：动态网络 → 高带宽网络 → 设置 → 账户 / 端点生成器 / 白名单；官网报价页 https://www.dataify.com/products/high-bandwidth
- 静态 ISP：静态网络 → 静态 isp 网络 → 定价；列表中查看账户/密码/端口/到期；改默认账密；加白名单（https://doc.dataify.com/8811629m0.md）
- 静态数据中心：静态网络 → 静态数据中心网络 → 定价；购买后 30 分钟内可更换节点（https://doc.dataify.com/8822229m0.md）

**官网（确认）**：`/products/proxies`、`/products/residential`、`/products/high-bandwidth`、`/products/isp`、`/products/datacenter`；定价 `/pricing/residential`、`/pricing/isp`、`/pricing/datacenter`。简介页另出现过 `https://www.dataify.com/zh/products/isp-proxies`（https://doc.dataify.com/8759756m0.md ）；本轮 GET `https://www.dataify.com/zh/` 返回 HTTP 500，该中文产品路径现网是否有效**未确认**。

**仪表盘（仅观察所见，2026-11-17/19，测试仪表盘）**：侧栏 Rotating Proxies、Static Proxies；`/dynamic-residential/users`、`/dynamic-residential/price`；`/datacenter/proxy-list`、`/datacenter/price`；`/static-isp/price`、`/static-isp/proxy-list`；当时 `/static-isp/users` 为英文 404。历史内部 XHR 曾见 `POST /api/childUser/getList`（仅观察所见，**背景对照**，不是客户面向产品 API）。本轮未购买、未打开正式控制台。

## 8.4 信心与来源

- **确认**：上表 REST 路径与文档 curl 示例中的入口格式、白名单上限 10、黏性 1–90 分钟、静态购买后 30 分钟可换节点——本轮文档。
- **仅观察所见**：侧栏与 `/dynamic-residential/*`、`/datacenter/*`、`/static-isp/*`——2026-11 历史走查。
- **未确认**：高带宽通用入口是否固定为 `dataify.vip`；静态产品的通用域名（文档只写 ip:port）；`proxy_users` 的创建/列表接口；多数公共 API 的鉴权头；文档菜单名与现网侧栏（Rotating / Static Proxies）的对应关系。

---

# 9. 官网

## 9.1 接口清单（公开页面 / 关键资源，不是虚构的监控 API）

本条按「公开页面与关键入口」盘点。本轮来源：2026-11-30 现网 https://www.dataify.com/sitemap.xml（约 899 条）+ 已 GET 的首页、定价、MCP、数据集页。登录/仪表盘/文档站不在 sitemap 的 `<loc>` 里，但出现在页面 CTA。

**关键公开路径（中文站，英文镜像多为 `/en` + 同路径）：**

- 首页：`/` （本轮打开 https://www.dataify.com/ ，title「Dataify - Agent 实时数据与 AI 训练数据平台」）
- 产品枢纽：`/products`
- Web API：`/products/search`、`/products/extract`、`/products/map`
- SERP：`/products/serp-api`
- 网页采集：`/products/web-scraper`、`/products/scrapers`、`/products/scrapers/store`、`/products/scrapers/store/*`、`/products/scrapers/categories`
- 通用采集：`/products/universal-scraping`
- 视频：`/products/video-scraping`、`/products/video-search`
- 数据集：`/products/dataset`、`/products/dataset/store`、`/products/dataset/store/dataset-*`、`/products/dataset/store/datamall/*`、以及 `/products/*-dataset` 专题
- 代理：`/products/proxies`、`/products/residential`、`/products/high-bandwidth`、`/products/isp`、`/products/datacenter`
- 定价：`/pricing`、`/pricing/serp-api`、`/pricing/web-scraper`、`/pricing/universal-scraping`、`/pricing/video-scraping`、`/pricing/residential`、`/pricing/isp`、`/pricing/datacenter`
- MCP：`/mcp`（及 `/en/mcp`）
- 其它公开页：`/about`、`/careers`、`/solutions/*`、`/playground-chat`、`/initiative`、`/security-compliance`、法律页（`/privacy-policy`、`/terms-of-service`、`/dpa`、`/refund-policy` 等）、`/news`、`/announcement`
- 静态资源（页面中出现，非业务 API）：`https://dataify-web.oss-cn-shanghai.aliyuncs.com/...` 视频；客服 `https://dataify.soboten.com`

**CTA / 使用入口（本轮从页面 HTML 抽出，确认出现，未跟进登录）：**

- `https://dashboard.dataify.com`、`/login`、`/register`、`/quick-start`
- `https://dashboard.dataify.com/web-api?tool=search`（首页）
- `https://dashboard.dataify.com/mcp-config`（首页与 `/mcp`）
- `https://doc.dataify.com` 及若干文档深链（`/mcp`、定价页等）

**本轮拉取失败或异常（如实记录）：**

- `https://dataify.com/`（无 www）：SSL `UNEXPECTED_EOF_WHILE_READING`，未拿到首页正文
- `https://www.dataify.com/zh/`：HTTP 500
- 现网 sitemap **没有**网页监控 API 的独立产品营销页（无 `/products/monitor` 或类似路径）

本地 11-26 清单 `/workspace/dataify-mkt-recon/prod-sitemap-paths.txt` 共 412 行，可作为历史对照，但本轮以现网 sitemap 为准。

## 9.2 关键路径 vs 背景对照

- **关键路径（客户使用入口页）**：首页、各产品页、定价、MCP 页、数据集商店、登录/注册/Quick Start CTA、文档站出口。这些直接影响「能不能找到产品并开始用」。
- **背景对照**：新闻/公告、招聘、法律与合规长页、sitemap 中的大量数据集深页与 datamall 详情（目录存在，本轮未逐页打开）；OSS 营销视频、第三方客服脚本。
- **区分理由**：关键路径是获客与进入产品的页面；内容营销与法律页不构成产品主能调用。

## 9.3 主要 UI 业务场景

客户会操作的步骤：打开官网 → 选择产品或定价 → 点击进入仪表盘登录/注册或文档 → 从 MCP 页进入 `mcp-config` → 在数据集商店浏览条目。在线客服（文档写网站右下角，24/7）。本轮未点击登录，未提交表单。

## 9.4 信心与来源

- **确认**：上列 sitemap 路径与已打开页面上的 CTA——2026-11-30 GET。
- **未确认**：裸域 `dataify.com` 当前是否稳定可用；`/zh/` 中文镜像；`/playground-chat` 的具体功能；未打开的数百条新闻与 datamall 详情内容。

---

# 10. 文档站

## 10.1 接口清单（公开页面 / 关键资源）

| 资源 | 路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| 中文文档首页 | https://doc.dataify.com/ | 概览（本轮 GET，title「概览 - Dataify」） | 本轮打开 |
| 英文文档首页 | https://doc.dataify.com/en | 英文 Overview | llms 与站内结构；本轮拉了 `/en/llms.txt` |
| 整站机器可读目录 | https://doc.dataify.com/llms.txt 、https://doc.dataify.com/en/llms.txt | 列出全部文档页 | 本轮完整拉取（中文 201 条、英文 200 条文档链接） |
| Markdown 源 | 任意文档 URL 后加 `.md`，如 https://doc.dataify.com/9012689m0.md | 供只读获取正文 | 本轮大量成功 GET，无缺页（已请求的核心页 126/126 成功；SERP 参数页 27/27 成功） |
| 产品线教程入口（中文页 ID，均可加 `.md`） | Web API `9576930m0`；SERP `8551317m0`；网页采集 `8850525m0`；视频 `8826827m0`；Unlocker `8541042m0`；网页监控 `9748777m0`；MCP `9299688m0`；新手指南 `8824839m0`；云交付 `9596353m0`；公共 API 介绍 `8826798m0`；支持 `9012698m0` | 各线文档起点 | llms.txt |
| 配图 / 托管 | `https://api.apifox.com/api/v1/projects/8095847/resources/.../image-preview` | 文档配图（Apifox 托管痕迹） | 多篇教程正文。本轮未把配图可达性当作接口盘点；2026-11-26 监控文档审计曾记录配图裂图，不作为本轮新产出 |
| 支持渠道 | 在线客服（官网或仪表盘右下角）；邮箱 `service@dataify.com` | 联系团队 | https://doc.dataify.com/9012698m0.md |
| 新用户积分宣传 | 「新用户注册免费获得 50 积分」链到登录页 | 概览页活动语，本轮未验证到账 | https://doc.dataify.com/9012689m0.md |

英文目录与中文大体对应；英文 SERP 参数中有 Google Light（`9714962m0`），中文对应「谷歌轻量级 json」（`9714958m0`）。SKILLS 两页在目录中，不升格为覆盖线。

## 10.2 关键路径 vs 背景对照

- **关键路径**：文档首页、llms.txt、各产品线简介/快速入门/第一次请求/公共 API 页、Token 获取说明。客户「对着文档发出第一个请求」依赖这些页。
- **背景对照**：返回字段长表、17 个 MCP 客户端配置页、8 个浏览器集成页、FAQ/支付问题、SKILLS。目录可见但不是发出主调用所必需。
- **区分理由**：关键路径是学会调用与找到 Host/路径；字段词典和客户端菜谱是辅助。

## 10.3 主要 UI 业务场景

打开 doc.dataify.com → 按产品选教程 → 复制示例、替换 Token → 从页内链到仪表盘登录 / Token 管理 / 官网。语言切换：存在 `/en` 镜像。2026-11-26 监控文档审计曾记录「从中文教程切换 English 落到英文 Overview 而非对应译文」（历史观察，本轮未重测语言切换）。

## 10.4 信心与来源

- **确认**：llms 目录、已拉取页的路径与 `.md` 可用性、支持邮箱与 50 积分文案——本轮。
- **仅观察所见**：部分配图历史裂图、监控文档语言切换问题——2026-11-26 审计，本轮未复测。
- **未确认**：未打开的返回字段页、MCP 各客户端页、集成页；英文除 Google Light 与目录外未全文核对。

---

# 11. 仪表盘

口径：本条只记**登录后的平台能力与入口**，各产品线自身的调用 API 归入对应产品线，不在此重复堆满。

## 11.1 接口清单（平台入口与文档已写路径；不是把全部产品 API 再抄一遍）

**文档或官网已写出的正式环境入口（确认出现在公开材料中；本轮未登录，页面内容未确认）：**

| 入口 | URL 或文档路径 | 用途 | 来源 |
| --- | --- | --- | --- |
| 登录 | `https://dashboard.dataify.com/login` | 注册/登录（监控快速入门写手机号验证码或手机号密码） | 多篇文档；监控快速入门 https://doc.dataify.com/9748898m0.md |
| 注册 | `https://dashboard.dataify.com/register` | 官网定价 CTA | 本轮 https://www.dataify.com/pricing HTML |
| Quick Start | 文档：`https://dashboard.dataify.com/dashboard/quick-start` ；官网定价 CTA：`https://dashboard.dataify.com/quick-start`（**是否与带 `/dashboard` 前缀的为同一页，未登录故未确认**） | 新手起点 / 获取 API Key | https://doc.dataify.com/8824839m0.md ；官网定价页 |
| Token 管理 | 见跨线节，存在 `/dashboard/settings?tab=tokens` 与 `/settings?tab=tokens` 两种写法 | 获取 Token | 公共 API 获取 token 页、MCP 概述等 |
| 设置页签（云交付教程） | 设置共 5 个标签：账户管理、Token 管理、云交付、Webhook 管理、用量预警 | 平台配置 | https://doc.dataify.com/9596353m0.md |
| MCP 配置 | `https://dashboard.dataify.com/mcp-config` | 生成/复制 MCP 接入配置 | MCP 概述、官网 |
| Web API 入口 | `https://dashboard.dataify.com/web-api?tool=search` | 官网首页 CTA | 本轮首页 HTML |
| 网页采集商店 | `https://dashboard.dataify.com/dashboard/api-store` | 网页采集快速入门 | https://doc.dataify.com/8577751m0.md |
| 视频采集 | `https://dashboard.dataify.com/video-api/collect` | 视频快速入门 | https://doc.dataify.com/8577485m0.md |
| 网页监控 | 文档：「左侧菜单栏的【网页监控 API】」；「仪表盘 - 获取代码」；「仪表盘 - 积分账户 - 消耗记录」 | 创建/查看监控任务、查错误码与扣费 | https://doc.dataify.com/9748898m0.md |
| 数据集市场 | 文档只写「仪表盘的数据集市场」，href 却指向登录页 | 浏览数据集 | https://doc.dataify.com/8824839m0.md 、https://doc.dataify.com/9012751m0.md |

**未把下列内容写成客户产品关键路径（若列出，仅背景对照）：** 仪表盘内部 XHR。历史曾见 `POST /api/user/collect_quota/list`、`POST /api/childUser/getList`（2026-11 测试仪表盘，仅观察所见）。本轮未登录、未抓正式站 XHR。

## 11.2 关键路径 vs 背景对照

- **关键路径（平台使用入口）**：登录/注册、Quick Start、Token 管理、各产品 playground / 采集页入口（Web API、api-store、video-api/collect、网页监控菜单、MCP 配置、数据集市场）、账单充值入口（文档与历史均表明客户在此获取积分才能调用付费 API）。
- **背景对照**：用量预警配置页、Webhook / 云交付配置、通知、发票与自动续费、支付记录、内部 XHR、Affiliate、AI Assistant（后两者不在 12 条覆盖名单，仅当侧栏历史出现时提及）。
- **区分理由**：仪表盘线的「主能」是让客户登录并拿到凭证、进入各产品操作面；预警与通知是治理配置。

## 11.3 主要 UI 业务场景

客户典型步骤（综合文档）：注册登录 → Quick Start / 获取 Token → 进入对应产品页发请求或建任务 → 在设置中管理 Token、云交付、Webhook、用量预警 → 在钱包/积分账户查看余额与消耗。

**侧栏（仅观察所见，2026-11-19，测试仪表盘 EN，见 `/workspace/en-regression-2026-11-19/NOTES.md`）：**  
Quick Start; Web API; SERP API; Web Scraper API; Video Scraper; Web Unlocker API; Dataset Marketplace; MCP; **AI Assistant（不在本轮覆盖）**; Rotating Proxies; Static Proxies; Billing; Payment History; **Affiliate Program（不在本轮覆盖）**; Notifications; Settings。

**其它历史路由（仅观察所见，2026-11-17，测试仪表盘，见 alerts-wallet-proxy.md 等）：**

- 用量预警：`/settings/alert`（积分预警）、`/serp-api/alert`、`/api-alert`（网页采集）、`/universal-scraping/alert`、`/video-api/alert`；另有 `/api-store/alert` 历史记录会强制中文
- 钱包：`/wallet`、`/wallet/invoice`、`/wallet/auto-renewal`、`/wallet/consumption-records`
- 支付记录：`/records/online-payment`、`/records/credit-payment`
- 代理：见第 8 条
- Web API：`/web-api`
- 视频：见第 4 条

这些路径来自测试仪表盘历史观察，**不能自动等同于正式站现网**，正式站对应关系未确认。

## 11.4 信心与来源

- **确认**：上表中出现在正式文档或官网 CTA 的 URL 字符串——本轮公开材料。设置五页签的名称——云交付教程。
- **仅观察所见**：完整侧栏、大量 `/wallet` 与预警路由、内部 XHR——2026-11 测试仪表盘。
- **未确认**：正式站登录后信息架构是否与 11 月测试站一致；`/quick-start` 与 `/dashboard/quick-start`、`/settings` 与 `/dashboard/settings` 的规范写法；Notifications 页的重试间隔等数字（历史曾打开过 Webhook / 通知页但**未记录数字，不补猜**）。

---

# 12. 网页监控 API

当作对外产品自身运行健康，不当作观测底座；不展开 Uptime 接入细节。文档将其放在「数据服务 / 公共 API」下，并写明与 Web API 同 Host。

## 12.1 接口清单

Host：`https://aiwebapi.dataify.com`。全部为 `POST`，`Authorization: Bearer`，创建页要求 `Content-Type: application/json`。

| 方法 | 路径 | 用途（一句话） | 来源 |
| --- | --- | --- | --- |
| POST | `/watch/jobs/create` | 创建监控任务；文档写创建成功后立即执行第一次采集建立基线，该次正常计费 | https://doc.dataify.com/9749448m0.md |
| POST | `/watch/jobs/delete` | 删除监控任务 | https://doc.dataify.com/9749450m0.md |
| POST | `/watch/jobs/resume` | 开启/恢复监控任务 | https://doc.dataify.com/9749451m0.md |
| POST | `/watch/jobs/pause` | 暂停监控任务 | https://doc.dataify.com/9749452m0.md |
| POST | `/watch/jobs/list` | 查询监控任务 | https://doc.dataify.com/9749455m0.md |
| POST | `/watch/jobs/update` | 编辑监控任务 | https://doc.dataify.com/9749461m0.md |
| POST | `/watch/checks/list` | 查询监控记录 | https://doc.dataify.com/9749456m0.md |

教程页（本轮均已打开）：简介 https://doc.dataify.com/9748777m0.md ；快速入门 https://doc.dataify.com/9748898m0.md ；第一次请求 https://doc.dataify.com/9748928m0.md ；参数说明 https://doc.dataify.com/9749355m0.md ；响应代码 https://doc.dataify.com/9749380m0.md ；计费 https://doc.dataify.com/9749377m0.md 。

文档约定（任务周期与留存，**不是用量告警阈值**）：

- 公共 API 创建页：`schedule_type`：`1`=固定间隔，`2`=Cron；`interval_seconds` 在 type=1 时必填，范围 **60～2592000**（秒）；`cron_expr` 在 type=2 时必填（五字段 Cron）；`timezone` 默认 UTC；`retention_days` 0～365，默认 30，`0` 表示永久保留（创建页与参数页「不按用户配置自动清理」表述并存，以各页原文为准，不在此裁决）。
- 参数说明页（https://doc.dataify.com/9749355m0.md ）仍使用嵌套字段名 `schedule` / `schedule.interval_seconds` / `schedule.cron` / `mask`，与接口页的 `schedule_type` / `interval_seconds` / `cron_expr` / `mask_enabled` **字段名不一致**（2026-11-26 审计已记录，本轮现网文档仍在）。
- 第一次请求页中文示例仍为 `http://接口地址/watch/jobs/create`，**未写正式 HTTPS Host**；接口页已写 `https://aiwebapi.dataify.com`。不要把占位符当成 Host。
- `webhook_url` 为选填，用于接收网页变化通知（合法 HTTP(S)，最长 2048，仅 80/443）。这是监控产品的交付通道；Webhook **管理配置页**见跨线节。
- 创建页错误码包括 HTTP 400/401/402/403/500 等；响应代码教程页历史存在「HTTP 恒为 200」与表格列出 400+ 的矛盾（2026-11-26 审计，本轮打开了 9749380m0.md，不在此把未复核的全文矛盾当新结论展开）。
- 快速入门还写：创建前需完成个人或企业认证；访问环境符合网页监控 IP 使用规则；创建接口 403 文案含 `CERT_REQUIRED` / `CN_IP_RESTRICTED`（未实跑）。

## 12.2 关键路径 vs 背景对照

- **关键路径**：上表 7 个 `/watch/*` 接口（创建/删/开/停/改/列表任务，以及查询记录）。客户完成「监控一个 URL 并查看是否变化」必须用它们。`webhook_url` 作为任务字段属于交付通道，附着在创建/更新上，不是独立配置 API。
- **背景对照**：用量/积分预警（跨线，不是网页变化告警）；仪表盘「获取代码」、消耗记录；参数页与第一次请求页的过时/矛盾字段；Webhook 管理控制台页。
- **区分理由**：主能是任务生命周期与取回检查记录；平台预警与通知配置是另一套能力。`schedule_*` 是任务执行周期，不要写成告警阈值。

## 12.3 主要 UI 业务场景

- **官网**：现网 sitemap **无**独立监控产品营销页。入口主要在文档站与仪表盘菜单。
- **文档站**：教程 6 页 + 公共 API 7 页。快速入门步骤：登录 → Token 管理 → 左侧「网页监控 API」创建任务或调创建接口 → 在同一产品页查看状态/下次执行/累计消耗。
- **仪表盘（文档已写菜单名；具体路由未写出）**：创建任务、查看监控记录。本轮未登录，控制台路由**未确认**。不要把监控 UI 当成全站观测底座。

## 12.4 信心与来源

- **确认**：7 个 POST 路径与 Host、Bearer、`schedule_type` 1/2、间隔 60–2592000 秒——本轮公共 API 页与创建页。与 2026-11-26 文档盘点一致的部分已用现网 `.md` 复核。
- **仅观察所见**：2026-11-26 文档缺陷（字段名两套、第一次请求 Host 占位、配图裂图等）——当时审计；本轮抽查仍可见字段名两套与第一次请求占位 Host。
- **未确认**：仪表盘监控页精确路由；实跑错误码与「HTTP 恒为 200」的最终关系（本轮不打 API）；Webhook 重试间隔等数字（文档/历史均未给出可引用的官方数字，不补猜）。

---

# 跨线共享能力

避免在各线重复堆码。各线只需一句话引回本节。

## Token

- 客户获取位置：仪表盘 → 设置 → Token 管理。
- 文档直达 URL 并存：`https://dashboard.dataify.com/dashboard/settings?tab=tokens`（如 https://doc.dataify.com/8826848m0.md ）与 `https://dashboard.dataify.com/settings?tab=tokens`（如 https://doc.dataify.com/9299688m0.md ）。本轮未登录，规范路径未确认。
- 获取 token 页写「token 参数：您的 Dataify 账户唯一标识，**无法更换**」（https://doc.dataify.com/8826848m0.md ）；MCP 概述又写「如发现 Token 泄露，请及时在控制台**重新生成**」（https://doc.dataify.com/9299688m0.md ）。两处表述冲突，**未确认**以哪份为准。
- 产品调用普遍要求 `Authorization: Bearer`，并写不支持自定义 token 请求头。部分公共 API 统计页改用 `ApiKey` 头。
- 新手指南还使用「API Key」一词，与 Token 混用。

## 积分 / 计费

- 查询余额公共 API：`POST https://api.dataify.com/api/open/account/wallet_balance`（返回 `wallet_balance`，文档称精确到 0.01）。流量余额/流量记录见代理节，主要用于网络产品。
- 概览页宣传新用户注册免费 50 积分（未在本轮验证发放）。
- 各数据 API 计费规则见各线计费页；Web API 明确 HTTP 恒为 200、按业务 `code=200` 计费，Search 每请求最多 10 条结果。
- 官网/仪表盘充值入口：定价 CTA、历史观察的 `/wallet` 与「Top up」。本轮未付款。
- 消耗记录：监控快速入门写「仪表盘 - 积分账户 - 消耗记录」；历史路由 `/wallet/consumption-records`。

## 用量预警（客户面向，跨线，背景对照）

这是控制台配置能力，**不是**客户调用的产品主 API，也**不是**网页监控的变化通知。

- 文档：云交付教程将「用量预警」列为设置五标签之一；视频采集快速入门提到工具右上角「用量预警」可查看当前周期用量、下次重置时间并设置使用上限（https://doc.dataify.com/8577485m0.md ）。文档**没有**给出默认阈值数字。
- **仅观察所见（2026-11-17，测试仪表盘）**：`/settings/alert`（积分余额短信阈值，当时试验填写过 1，**不是默认值**）；`/serp-api/alert`；`/api-alert`（Web Scraper）；`/universal-scraping/alert`；`/video-api/alert`。内部 XHR 曾见 `POST /api/user/collect_quota/list`（背景对照）。当时填写过的 10000 等上限不得当作产品默认阈值。

## 通知与 Webhook

- 网页监控：任务字段 `webhook_url` 接收变化通知（产品交付通道，见第 12 条）。记录里有 `webhook_status` 枚举 0–4（查询记录页）。
- 网页/视频采集：快速入门写任务完成后可 Webhook 通知，到「管理 Webhook 配置」维护 URL；云交付教程写设置页有「Webhook 管理」标签。
- **未确认、不补猜**：Webhook 重试间隔、超时、签名方式等数字或算法（公开文档本轮未给出可引用值；历史打开过相关页但未记录数字）。
- 历史侧栏有 Notifications（仅观察所见）。邮件支持地址 `service@dataify.com`。

## 云交付

- 教程：https://doc.dataify.com/9596353m0.md 。适用于网页/视频采集结果自动上传到客户自己的 S3 / OSS / 腾讯云 COS。补交付一次最多 10 个任务。无独立客户 REST「云交付 API」出现在 llms 公共 API 目录。属控制台配置 + 任务选项。

## SDK / CLI（跨线封装，不另开产品线）

- Python / JS / TS / Go SDK 文档：默认采集基址 `https://scraperapi.dataify.com`，Unlocker `https://webunlocker.dataify.com`；Web API 通过 `AI_WEB_API_BASE_URL` 等配置。仓库如 `dataify-sdk-python`、`dataify-sdk-ts`、`dataify-sdk-go`。
- CLI 主要面向 MCP（`dataify-mcp-cli`），端点仍是 `mcp.dataify.com`。

---

# 冗余、未打开页、文档与历史不一致之处

## 目录可见但本轮未（或未全文）打开的页

- 搜索引擎「返回字段说明」中英约 23+ 篇；除核对 `engine` 外，未把每张字段表抄进本清单。
- MCP「Agent 工具配置」17 篇客户端页 + SKILLS WorkBuddy；集成 8 篇（AdsPower、BitBrowser、Puppeteer 等）。
- 英文文档除 llms 目录与 Google Light、以及与中文对应关系外，未逐页全文核对。
- 官网大量 `/news`、`/announcement`、数据集 `datamall` 深页、scrapers store 各工具详情。
- 两个只读 Canvas（信号口草案、产品认知说明）本轮未打开：公开文档与历史取证已足够做接口盘点；草案页按要求不修改。

## 登录后才能看到、因而本轮标未确认的

- 正式仪表盘全部登录后页面与内部 XHR。
- 数据集市场的仪表盘精确路由、下单与下载。
- 各产品 playground 现网交互（Map、Batch 是否仍在、监控控制台路由等）。
- Token 能否更换/重新生成的最终产品行为。
- 公共 API 中账户/地理/白名单等页未写明的鉴权方式，以及 `proxy_users` 创建/列表是否真实存在。
- 不传 `tools` 时 MCP「免费工具」名单。

## 文档与文档、文档与历史观察的不一致（只记录，不裁决未验证项）

1. Web API Extract **参数页**示例 Host 路径误作 `/search`；第一次请求与公共 API 为 `/extract`。
2. SERP：`tbm=` 子引擎 vs 独立 `engine=google_images` 等两套写法；`google_light` 页 Host 写成 `serp.dataify.com`，且 engine 固定值自相矛盾；英文 Light 页缺 Host。
3. 网页/视频第一次请求部分示例使用 `scraper.dataify.net`，与 `scraperapi.dataify.com` 并存。
4. 网页采集使用统计：Host 写成 `api.example.com`；正文鉴权 `ApiKey`，同页 curl 又写 `Authorization: Bearer`。
5. 网页采集任务接口多数缺 Host，仅 download 页写 `https://api.dataify.com/`。
6. 监控：参数页 `schedule` / `mask` vs 接口页 `schedule_type` / `cron_expr` / `mask_enabled`；第一次请求仍用 `http://接口地址`。
7. Token URL 有无 `/dashboard` 前缀；Quick Start 同样两种写法。
8. Token「无法更换」vs「请重新生成」。
9. 公共 API 介绍声称可「查询网络服务用户列表、创建账号」，llms 却只有 update/delete 与流量统计页。
10. 仪表盘路径：文档常用「网络服务 / 动态住宅网络」，历史 EN 侧栏是 Rotating Proxies / Static Proxies；文档 `/dashboard/api-store` vs 历史 `/api-store`。只能并列记录。
11. 官网 `www.dataify.com/zh/` 本轮 500，与文档中部分 `/zh/products/...` 链接可能冲突。
12. 历史内部接口（`/api/user/collect_quota/list` 等）不得升格为客户产品关键路径。

## 本轮拉取失败

- `https://dataify.com/`（无 www）SSL EOF
- `https://www.dataify.com/zh/` HTTP 500
- 已请求的 doc `.md`（核心 126 + SERP 参数 27）全部成功，无缺页
- 未对正式仪表盘发起认证请求（按约束有意为之）

---

# 盘点结束说明

本清单自包含：接口均带方法、路径（或明确写「页上无 Host」）、一句话用途与文档 URL；关键路径与背景已分开并给出理由；UI 场景区分了本轮确认的官网/文档与「仅观察所见」的历史控制台；没有数字的地方没有补猜。测试环境未写入覆盖项。
