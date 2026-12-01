# Dataify 先自用运行健康拨测 v0.1

内部自用，不向客户露出。只依赖 Python 3 标准库；测试用 pytest。

## 结构

| 模块 | 作用 |
|---|---|
| `dataify_monitor/catalog.py` | 内置检查目录（36 个页面关键路径 + 21 个接口登记项，以及每项允许的 live 方式）。出厂默认，不从源码删除。 |
| `dataify_monitor/config.py` | 有效配置 = 内置目录 / 已拍默认 + 覆盖文件（只存差异）。前端与 CLI 读同一份。 |
| `dataify_monitor/probe.py` | 探测执行：页面 GET、无凭证可达性；安全约束在代码里强制执行 |
| `dataify_monitor/ledger.py` | 带时间戳的结果账本（JSONL）+ 可注入时钟 `FakeClock` |
| `dataify_monitor/evaluator.py` | 阈值判定（已拍默认见模块常量；实际数字可由覆盖文件注入） |
| `dataify_monitor/notify.py` | `AlertSink` 接口、`LogSink`、`OutboxSink`（sqlite）；**没有任何外部通道实现** |
| `dataify_monitor/engine.py` | 逐条判定，只在 firing/resolved 状态变化时投递 |
| `dataify_monitor/ui.py` | 本机内部配置前端（标准库 HTTP + 一页 HTML，默认只绑回环地址） |
| `tests/` | pytest；`tests/fixtures/scenarios.json` 为阈值夹具 |

## 阈值（evaluator.py 已拍默认 / 出厂值）

- 页面类：1 分钟一次；最近连续 3 次失败告警。不看百分比，不套 5xx 占比。
- 接口类：5 分钟窗口 `(now-300s, now]` 成功率 < 80% **或** 最近连续 3 次失败。
- HTTP 5xx（接口类）：最近连续 3 次 5xx **或** 5 分钟窗口 5xx 占比 > 1%。
- 无凭证可达性记录（`mode=reachability`）永不进入上述判定。
- 覆盖文件可在这一套已拍数字上调整；不按线分别定数；页面类仍不套用成功率 / 5xx 占比。

## 用法

```bash
python3 -m venv .venv && .venv/bin/pip install pytest
.venv/bin/python -m dataify_monitor test                       # pytest 夹具验证
.venv/bin/python -m dataify_monitor catalog                    # 打印有效目录与阈值
.venv/bin/python -m dataify_monitor probe --once --live-pages  # 页面类一次真实 GET
.venv/bin/python -m dataify_monitor probe --once --live-api-reachability  # 可选：无凭证可达性
.venv/bin/python -m dataify_monitor evaluate                   # 用账本判定并写 outbox
.venv/bin/python -m dataify_monitor outbox                     # 看 outbox（未接通道 => unsent_no_channel）
.venv/bin/python -m dataify_monitor loop --cycles 3 --live-pages  # 有限次数 1 分钟循环（非守护进程）
.venv/bin/python -m dataify_monitor ui                         # 本机配置前端（默认 http://127.0.0.1:8765/）
```

账本、outbox 和告警状态默认写到 `var/`。有效配置的覆盖文件默认是 `var/config.json`（也可 `--config` 或环境变量 `DATAIFY_MONITOR_CONFIG`）。没有覆盖文件时就是内置目录与已拍默认。改配后不必开着前端，CLI 会读同一份文件。

启动前端只绑定回环地址（默认 `127.0.0.1:8765`）。**部署位置与访问入口、访问控制仍未拍，本刀不定**；这里不做登录、账号或权限模型，也不作为正式内部入口或部署方案。
