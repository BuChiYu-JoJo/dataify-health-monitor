"""命令行入口：python -m dataify_monitor <command>

  catalog                         打印检查目录
  test [pytest args]              跑 pytest 夹具验证
  probe --once --live-pages       对页面类关键路径做一次真实 GET
        [--live-api-reachability] 可选：对允许的接口入口做一次无凭证可达性探测
  evaluate                        用账本当前数据做一次判定并写 outbox
  outbox                          查看本地 outbox
  loop --cycles N --live-pages    有限次数的 1 分钟页面循环（验收不依赖它）
  ui [--port P]                   本机内部配置前端（只绑回环地址）

catalog/probe/evaluate/loop/ui 都读同一份有效配置：内置目录与已拍默认 + 覆盖文件
（--config，或环境变量 DATAIFY_MONITOR_CONFIG，缺省 var/config.json）。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
import time

from dataclasses import asdict

from . import config as cfgmod
from .catalog import LIVE_NONE
from .engine import AlertEngine
from .ledger import Ledger, SystemClock
from .notify import LogSink, OutboxSink
from .probe import probe_many, select

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAR = os.path.join(ROOT, "var")


def _paths(a) -> tuple[str, str, str]:
    return (a.ledger or os.path.join(VAR, "ledger.jsonl"),
            a.outbox or os.path.join(VAR, "outbox.sqlite"),
            os.path.join(os.path.dirname(a.outbox or os.path.join(VAR, "x")), "alert_state.json"))


def _config(a):
    """读有效配置；覆盖文件不合法则拒绝运行并说明原因（返回 None）。"""
    try:
        return cfgmod.load(getattr(a, "config", None))
    except cfgmod.ConfigError as e:
        print("有效配置不合法，拒绝运行：", file=sys.stderr)
        for x in e.errors:
            print("  " + x, file=sys.stderr)
        return None


def cmd_catalog(a) -> int:
    cfg = _config(a)
    if cfg is None:
        return 2
    checks = cfg.checks
    for c in checks:
        state = "off" if c.id in cfg.disabled else "on"
        print(f"{c.id:42} {state:3} {c.kind:4} {c.live:12} {c.method:4} "
              f"{c.url or '(未确认/不拼接)'}  {c.notes}")
    print(f"\ntotal={len(checks)} pages={sum(c.kind == 'page' for c in checks)} "
          f"api={sum(c.kind == 'api' for c in checks)} "
          f"fixture_only={sum(c.live == LIVE_NONE for c in checks)} "
          f"disabled={len(cfg.disabled)}")
    print(cfg.summary())
    print("thresholds=" + json.dumps(asdict(cfg.thresholds), sort_keys=True))
    return 0


def cmd_test(a) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", *a.pytest_args], cwd=ROOT)


def _engine(a, clock, cfg) -> AlertEngine:
    _, outbox, state = _paths(a)
    return AlertEngine([LogSink(), OutboxSink(outbox)], clock, state_path=state,
                       thresholds=cfg.thresholds)


def _probe_round(a, ledger: Ledger, clock, cfg) -> list:
    checks = select(cfg.active, pages=a.live_pages, reachability=a.live_api_reachability)
    results = probe_many(checks, clock=clock, workers=a.workers)
    ledger.extend(results)
    return results


def _print_results(results, as_json: str | None) -> None:
    for r in results:
        print(f"{r.outcome:24} {str(r.status):5} {r.latency_ms:>8.1f}ms "
              f"{r.method:4} {r.url}" + (f"  [{r.error}]" if r.error else "")
              + (f"  -> {r.location}" if r.location else ""))
    if as_json:
        os.makedirs(os.path.dirname(os.path.abspath(as_json)), exist_ok=True)
        with open(as_json, "w", encoding="utf-8") as f:
            json.dump([json.loads(r.to_json()) for r in results], f, ensure_ascii=False, indent=1)


def cmd_probe(a) -> int:
    if not a.once:
        print("probe 只支持 --once；循环请用 loop --cycles N", file=sys.stderr)
        return 2
    if not (a.live_pages or a.live_api_reachability):
        print("需要 --live-pages 和/或 --live-api-reachability", file=sys.stderr)
        return 2
    cfg = _config(a)
    if cfg is None:
        return 2
    print(cfg.summary())
    ledger_path, _, _ = _paths(a)
    ledger, clock = Ledger(ledger_path), SystemClock()
    results = _probe_round(a, ledger, clock, cfg)
    _print_results(results, a.json)
    summary: dict[str, int] = {}
    for r in results:
        summary[f"{r.mode}:{r.outcome}"] = summary.get(f"{r.mode}:{r.outcome}", 0) + 1
    print("summary:", json.dumps(summary, ensure_ascii=False, sort_keys=True))
    emitted = _engine(a, clock, cfg).run(cfg.active, ledger)
    print(f"alerts_emitted={len(emitted)} (outbox 未配置通道 => unsent_no_channel)")
    return 0


def cmd_evaluate(a) -> int:
    cfg = _config(a)
    if cfg is None:
        return 2
    print(cfg.summary())
    ledger_path, _, _ = _paths(a)
    emitted = _engine(a, SystemClock(), cfg).run(cfg.active, Ledger(ledger_path))
    for alert, st in emitted:
        print(alert.event, alert.check_id, alert.rule, st)
    print(f"alerts_emitted={len(emitted)}")
    return 0


def cmd_outbox(a) -> int:
    _, outbox, _ = _paths(a)
    for row in OutboxSink(outbox).rows():
        print(json.dumps(row, ensure_ascii=False))
    return 0


def cmd_loop(a) -> int:
    if a.cycles < 1 or not a.live_pages:
        print("loop 需要 --cycles N(>=1) 与 --live-pages", file=sys.stderr)
        return 2
    a.live_api_reachability = False  # 循环只跑页面；接口业务拨测本轮不 live
    ledger_path, _, _ = _paths(a)
    ledger, clock = Ledger(ledger_path), SystemClock()
    for i in range(a.cycles):
        start = time.monotonic()
        cfg = _config(a)  # 每轮重读：前端改配在随后一轮生效
        if cfg is None:
            return 2
        results = _probe_round(a, ledger, clock, cfg)
        emitted = _engine(a, clock, cfg).run(cfg.active, ledger)
        fails = sum(not r.ok for r in results)
        print(f"cycle={i + 1} probed={len(results)} failures={fails} alerts={len(emitted)} "
              f"disabled={len(cfg.disabled)} interval_s={cfg.thresholds.page_interval_s}")
        if i + 1 < a.cycles:
            time.sleep(max(0.0, cfg.thresholds.page_interval_s - (time.monotonic() - start)))
    return 0


def cmd_ui(a) -> int:
    from .ui import serve
    if _config(a) is None:
        return 2
    _, outbox, state = _paths(a)
    return serve(a.host, a.port, cfgmod.resolve_path(a.config), outbox, state)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser(prog="dataify_monitor")
    sub = p.add_subparsers(dest="cmd", required=True)
    cfgp = argparse.ArgumentParser(add_help=False)
    cfgp.add_argument("--config", help="覆盖文件路径（缺省 $DATAIFY_MONITOR_CONFIG 或 var/config.json）")
    common = argparse.ArgumentParser(add_help=False, parents=[cfgp])
    common.add_argument("--ledger")
    common.add_argument("--outbox")

    sub.add_parser("catalog", parents=[cfgp]).set_defaults(fn=cmd_catalog)
    t = sub.add_parser("test")
    t.add_argument("pytest_args", nargs=argparse.REMAINDER)
    t.set_defaults(fn=cmd_test)

    pr = sub.add_parser("probe", parents=[common])
    pr.add_argument("--once", action="store_true")
    pr.add_argument("--live-pages", action="store_true")
    pr.add_argument("--live-api-reachability", action="store_true")
    pr.add_argument("--workers", type=int, default=6)
    pr.add_argument("--json", help="把本次结果写到 JSON 文件")
    pr.set_defaults(fn=cmd_probe)

    sub.add_parser("evaluate", parents=[common]).set_defaults(fn=cmd_evaluate)
    sub.add_parser("outbox", parents=[common]).set_defaults(fn=cmd_outbox)

    lp = sub.add_parser("loop", parents=[common])
    lp.add_argument("--cycles", type=int, default=0)
    lp.add_argument("--live-pages", action="store_true")
    lp.add_argument("--workers", type=int, default=6)
    lp.set_defaults(fn=cmd_loop)

    ui = sub.add_parser("ui", parents=[common])
    ui.add_argument("--host", default="127.0.0.1", help="只允许回环地址")
    ui.add_argument("--port", type=int, default=8765)
    ui.set_defaults(fn=cmd_ui)

    a = p.parse_args(argv)
    return a.fn(a)
