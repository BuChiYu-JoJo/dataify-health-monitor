# 先自用配置前端（agy 开工说明）

日期：2026-12-01 15:25（Asia/Shanghai）
模型：必须用 `--model claude-opus-5-5-high --effort high`。选不到该模型则停止，写明原因，禁止换 Gemini / Sonnet / GPT / OpenCode / DeepSeek 或其他模型。
工作目录：`/workspace/dataify-health-monitor`（已是受信任工作区）。不要动 tmux 会话 `agy-login`，不要进 `/tmp/agy-workspace`。

宋涛已于 2026-12-01 15:24（Asia/Shanghai）拍板。按方案页实现，不要改任何已有方案页（包括本方案、需求说明、实现规划、信号口与阈值草案）。

方案页（只读，以该页为准）：
https://cursor.com/canvas/store-43b619fa-1520-472a-bf44-fdd69f710cc7/61b44bce-716c-4989-8796-e184931a09be

## 目标

在已落地命令行工具之上，补一层只给内部用的配置前端。不替代 CLI，不向客户露出。

本刀只切两类配置：

1. **目录**：查看已登记项；启停单项；在已写入的客户可感知关键路径上限内调整登记（如已确认的 URL、备注）。
2. **阈值**：查看当前生效的一套已拍默认，并允许在同一套默认上调整。页上默认数字必须与已拍一致。

改完的配置必须被现有命令行工具读到，并在随后的探测与判定中生效。这是硬验收。

账本 / outbox 不是主切面。前端可以展示当前生效配置，以及与本次配置相关的最近 firing / resolved。不要做账本浏览、趋势图、告警历史分析，不要扩成运维控制台。

## 明确不做

- 向客户露出、客户仪表盘或状态页
- 替代 CLI，或把第一版重做一遍
- 通用监控平台、告警降噪、RUM/全量调用链
- Uptime 探活接入
- 开发告知通道配置（不编造通道，不向任何人要通道；保持 AlertSink / 未配置时 `unsent_no_channel`）
- 改写已拍阈值默认值，或另定响应时间 / 额度等阈值（第一版判定器没有这两类可配项）
- 按 12 条线分别定数
- 把成功率 80% 或 5xx 占比 1% 套到页面类
- 扩大覆盖，或把全量接口、内部 / 管理 / 计费配置口、未点名产品线加进目录
- 不改写第一版目录与草案的归属差异（例如数据集商店页挂在「官网」），也不自动补未登记项
- 业务拨测凭证管理，或对生产打带凭证的业务请求
- 完整运维控制台
- **访问控制（谁可以打开、谁可以改）**：方案已留白，不要编造鉴权 / 登录 / 权限模型
- **前端部在哪、怎么被内部访问**：方案已留白，不要编造部署方案或对外入口。只做本机可启动的内部界面即可（例如 CLI 子命令在本机监听），并在 README / VERIFICATION 写明「部署位置与访问入口、访问控制仍未拍，本刀不定」
- 探测超时、`--workers`、账本路径：不是已拍监控阈值，不纳入本刀产品配置
- 不要改方案页，不要做产品决策

无凭证可达性记录（`mode=reachability`）仍不进入业务成功率或 HTTP 5xx 判定。

## 现有产物（不要破坏）

Python 3 + pytest，尽量继续用标准库。已有 `.venv`。

- `dataify_monitor/catalog.py`：57 项写死目录（36 page + 21 api）。`Check` 字段：`id, kind, line, name, url, method, live, host_confirmed, writes, reach_body, reach_headers, notes, extra`。`live` 为 `page_get` | `reachability` | `none`。`CATALOG` / `by_id` / `build_catalog`。
- `dataify_monitor/evaluator.py`：已拍默认写死为模块常量：
  - `PAGE_INTERVAL_S=60`，`PAGE_CONSECUTIVE_FAILURES=3`
  - `API_WINDOW_S=300`，`API_MIN_SUCCESS_RATE_PCT=80`，`API_CONSECUTIVE_FAILURES=3`
  - `HTTP5XX_CONSECUTIVE=3`，`HTTP5XX_MAX_RATIO_PCT=1`
  - 「或」是并列条件。80% 与 1% 都不套到页面类。先一套默认，不按线分别定数。
- `dataify_monitor/cli.py`：`catalog|test|probe|evaluate|outbox|loop`。目前直接用 `CATALOG` 和模块常量，**改不了目录项和阈值**。
- `engine.py` 对传入的 `checks` 调 `evaluate()`。`probe.select()` 按 `live` 过滤。
- 安全约束（必须继续守住，前端不能绕过）：
  - 写操作、Host 未确认或无 URL 的项禁止 live
  - 不携带凭证
  - 不探测 `dataify-dev.com`
  - 不实连付费代理
  - 不能通过前端把 built-in `live=none` 的项（写操作 / 未确认 Host 等）改成可 live
- 通知通道未接线，保持原样。
- 已有测试约 154 个，必须继续通过。不要削弱已有夹具。

## 实现要求（落地方式由你定，但必须满足这些）

1. **内置目录与已拍默认常量保留为上限 / 出厂默认**，不要把 57 项从源码里删掉当唯一来源。覆盖文件或覆盖层叠在其上。
2. **有效配置**必须同时被：前端、`python -m dataify_monitor catalog|probe|evaluate|loop` 读到。改配置后，不改源码，随后的探测选择与判定数字要按新配置走。
3. 目录可调范围仅限已登记项：
   - 启停单项（停用的项不参与随后的探测与判定）
   - 已确认 URL、备注这类已写入项上的调整
   - 不得新增目录项，不得删除内置项（停用即可），不得改 `id` / `kind` / `line` 归属，不得把未登记项补进来
   - 不得把写操作、未确认 Host、无 URL、凭证、`dataify-dev.com`、实连付费代理变成可 live
   - URL 调整不得改到未确认 Host 或测试环境
4. 阈值：
   - 前端展示的默认数字必须与上面已拍常量一致
   - 只允许调这一套默认里已有的数字（页面连续失败次数 / 页面间隔、接口窗口与成功率阈值与连续失败、5xx 连续与占比）
   - 拒绝：按线分别定数；把 `API_MIN_SUCCESS_RATE_PCT` 或 `HTTP5XX_MAX_RATIO_PCT` 应用到页面类；增加响应时间或额度阈值字段
   - 调整后 `evaluate()` / engine / CLI evaluate 必须用新数字（建议阈值改为可注入的配置对象，模块常量仍表示已拍默认）
5. 前端：
   - 内部自用，本机可打开。建议用标准库做小 HTTP 服务 + 简单 HTML，用新 CLI 子命令启动（例如 `ui`），默认只绑本机。
   - 不要做登录、账号、权限模型，不要写「这就是正式内部入口/部署方案」。
   - 页面能查看有效目录与有效阈值，能提交上述允许的修改，能看到与配置相关的最近 firing / resolved（可从 `var/alert_state.json` / outbox 读，点到为止）。
   - 非法改配必须被拒绝并说明原因，不能写进有效配置。
6. 保持项目风格：少写、写严、标准库优先，不要引入重框架。不要加通知通道实现。

## 验证（做完必须对着真实产物验证）

独立跑并留下记录（建议追加 `VERIFICATION.md` 新章节，不要改写已有第 1–6 节历史）：

1. 现有 pytest 全绿，并补上覆盖层 / 校验 / 「CLI 读到前端改配」的测试。
2. **真实闭环**（不要只靠口头）：
   - 用前端（或其本机 HTTP API）把某一已登记项停用，然后 `python -m dataify_monitor catalog` 和一次 probe/evaluate 证明该项不再被探测/判定。
   - 再用前端把某一阈值改掉（例如把页面连续失败从 3 改成 2，或把接口成功率阈值改成 90），用夹具账本或受控记录跑 `evaluate`，证明判定按新数字走；再改回或另做对照，证明不是碰巧。
   - 尝试非法操作并确认被拒绝：给页面套用 80%/1%、按线分别定数、给 `live=none` 的写操作项开 live、新增未登记项、改 line 归属、把 URL 改到 `dataify-dev.com`。
   - CLI 不启前端时也能读同一份有效配置并独立运行。
3. 把产物路径、怎么启动前端、验证命令与结果写进 `VERIFICATION.md` 新节，并视需要更新 `README.md`（保持短）。
4. 若中途额度耗尽（RESOURCE_EXHAUSTED / 429）：停止，不要换模型，已落盘的代码和验证留下，写明做到哪、缺哪。

完成后在工作目录留下简短自检摘要（完成了什么、验证了什么、产物路径、刻意未做项）。
