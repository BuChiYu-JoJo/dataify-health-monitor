# 任务：修正无凭证可达性对「HTTP 200 + 业务 401/403 信封」的分类

你在 `/workspace/dataify-health-monitor` 继续改现有代码。不要新建项目，不要 git clone，不要换模型，不要写产品方案，不要接通知通道，不要配置 Webhook，不要向外发消息，不要对生产做写操作或带凭证请求。

## 要改什么

当前 `classify_reachability()` 只看 HTTP 状态码。live 已证实这三条在空/无凭证 POST 时返回 HTTP 200，但正文是鉴权或参数错误信封：

- `POST https://scraperapi.dataify.com/request` → 200，`{"code":401,"data":"API Key 不能为空"}`
- `POST https://scraperapi.dataify.com/builder` → 200，`{"code":401,"data":"参数错误"}`
- `POST https://webunlocker.dataify.com/request` → 200，`{"code":401,"data":"认证权限失效，需检查token有效性"}`

这些应记为 `reachable_auth_required`（入口可达、未持凭证），不能因为 HTTP 200 记成 `reachable`。它们仍是 `mode=reachability`，不得进入接口业务成功率或 HTTP 5xx 阈值判定。

## 分类规则（只用于 reachability，不要套到页面类）

1. 超时、连接失败、HTTP 5xx → `failure`
2. HTTP 状态码 401 或 403 → `reachable_auth_required`（保持现有行为）
3. 已读到响应体，且能解析为 JSON，业务码为 401 或 403（`code` 为数字或数字字符串均可）→ `reachable_auth_required`
4. 其他有 HTTP 响应（含 200 但正文不是上述信封、非 JSON、空正文、读体失败）→ `reachable`
5. 页面类分类一律不看正文。MCP `/sse` 仍只读响应头即关闭，不为此去读事件流正文。

读正文时只取前面一小段（例如最多 4KiB），不要把大包读完。探测请求本身不要改：仍无凭证、不增加会触发计费或写操作的请求体。禁止带 Authorization/Cookie/API Key。

为此需要让 transport / `HttpResponse` 能带回这一小段 body；改动保持最小。

## 验证

- 补 pytest：至少覆盖
  - HTTP 200 + `{"code":401,...}` → `reachable_auth_required`
  - HTTP 200 + `{"code":"403",...}` → `reachable_auth_required`
  - HTTP 200 + 普通成功 JSON 或非 JSON → `reachable`
  - HTTP 401 状态码（无/有正文）仍是 `reachable_auth_required`
  - HTTP 5xx 仍是 `failure`
  - 页面 200 且正文随便（甚至含 code 401）仍是页面 `success`，不走可达性信封规则
  - 可达性记录仍不进入业务阈值判定
- 跑通全部 pytest，把命令和结果写入 / 更新 `VERIFICATION.md`（不要删掉已有的两轮页面 live 记录）。
- 允许只对上述三条已证实的入口再做一次无凭证、空 body 的 live 复核，只读小段正文；不要扩大 live 范围，不要打 watch 写接口，不要猜未确认 Host，不要实连代理。
- 在 `VERIFICATION.md` 写清：改了什么、测试结果、若做了 live 则记录状态码/正文摘要/新分类。明确：告知通道仍未接线。

先改代码和测试，再跑验证，再更新 `VERIFICATION.md`。开始动手。
