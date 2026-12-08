"""命令行入口：python -m dataify_monitor <command>

  catalog                         打印检查目录与阈值
  test [pytest args]              跑 pytest 验证
  probe --once --live-pages       对页面类关键路径做一次真实 GET（支持 --page-retries）
        [--live-api-reachability] 可选：对允许的接口入口做一次无凭证可达性探测
  evaluate                        用账本当前数据做一次判定并写 outbox
  outbox                          查看本地 outbox
  loop --cycles N --live-pages    有限次数的页面循环（保留 v0.1 兼容）
  ui [--port P]                   配置与预算控制前端（默认 127.0.0.1:8765）
  canary --dry-run                零请求输出全线金丝雀成本预估与当日预算余量
  canary --once --enable-canary   执行单轮受控金丝雀（支持 --tier sync|async|all）
  watch [--cycles N]              三轨调度守护：页面 + 同步金丝雀 + 独立异步线程金丝雀 + AI 摘要 + 通道触达
  ingest [--file F]               预留方案 A：接入服务端 1m/5m 聚合指标并走统一判定/AI/通知链路
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import asdict

from . import config as cfgmod
from . import policy as polmod
from . import projects as projmod
from .canary import CanaryRunner
from .catalog import API, LIVE_NONE, by_id
from .channels import channel_from_env, deliver_triage_report
from .engine import AlertEngine
from .ledger import FAILURE, MODE_BUSINESS, SUCCESS, Ledger, ProbeResult, SystemClock
from .notify import LogSink, OutboxSink
from .probe import probe_many, select
from .scheduler import evaluate_project, ingest_project_metrics, watch_projects_loop
from .storage import BudgetGuard, SqliteLedger, open_ledger
from .triage import triage_alerts

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAR = os.path.join(ROOT, "var")


def _paths(a) -> tuple[str, str, str]:
    ledger = getattr(a, "ledger", None) or os.path.join(VAR, "ledger.jsonl")
    outbox = getattr(a, "outbox", None) or os.path.join(VAR, "outbox.sqlite")
    state = os.path.join(os.path.dirname(os.path.abspath(outbox)), "alert_state.json")
    return ledger, outbox, state


def _db_path(a) -> str:
    explicit = getattr(a, "db", None)
    if explicit:
        return explicit
    outbox = getattr(a, "outbox", None)
    if outbox:
        return os.path.join(os.path.dirname(os.path.abspath(outbox)), "monitor.sqlite")
    return os.path.join(VAR, "monitor.sqlite")


def _config(a):
    """读有效配置；覆盖文件不合法则拒绝运行并说明原因（返回 None）。"""
    try:
        return cfgmod.load(getattr(a, "config", None))
    except cfgmod.ConfigError as e:
        print("有效配置不合法，拒绝运行：", file=sys.stderr)
        for x in e.errors:
            print("  " + x, file=sys.stderr)
        return None


def _policy(a):
    try:
        return polmod.load_policy(getattr(a, "policy", None))
    except polmod.PolicyError as e:
        print("金丝雀策略不合法，拒绝运行：", file=sys.stderr)
        for x in e.errors:
            print("  " + x, file=sys.stderr)
        return None


def _parse_base_urls(raw: str | None) -> dict[str, str] | None:
    if not raw:
        return None
    return json.loads(raw)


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


def _engine(a, clock, cfg, eval_policy=None, channel=None) -> AlertEngine:
    _, outbox, state = _paths(a)
    return AlertEngine([LogSink(), OutboxSink(outbox, channel=channel, clock=clock)],
                       clock, state_path=state, thresholds=cfg.thresholds,
                       eval_policy=eval_policy)


def _probe_round(a, ledger, clock, cfg) -> list:
    checks = select(cfg.active, pages=a.live_pages, reachability=a.live_api_reachability)
    retries = getattr(a, "page_retries", 0)
    results = probe_many(checks, clock=clock, workers=a.workers, page_retries=retries)
    ledger.extend(results)
    return results


def _print_results(results, as_json: str | None) -> None:
    for r in results:
        extra = ""
        if r.biz_code is not None:
            extra += f"  biz={r.biz_code}"
        if r.task_id:
            extra += f"  task_id={r.task_id}"
        if r.error:
            extra += f"  [{r.error}]"
        if r.location:
            extra += f"  -> {r.location}"
        print(f"{r.outcome:24} {str(r.status):5} {(r.latency_ms or 0.0):>8.1f}ms "
              f"{(r.method or ''):4} {r.url or r.check_id}{extra}")
    if as_json:
        os.makedirs(os.path.dirname(os.path.abspath(as_json)), exist_ok=True)
        with open(as_json, "w", encoding="utf-8") as f:
            json.dump([json.loads(r.to_json()) for r in results], f, ensure_ascii=False, indent=1)


def _dispatch_triage(emitted, ledger, clock, cfg, *, dry_run_notify: bool, window_s: int = 360) -> str | None:
    if not emitted:
        return None
    alerts = [al for al, _ in emitted]
    recent = ledger.recent_window(clock.now() - window_s, clock.now())
    report = triage_alerts(alerts, recent, checks_by_id=by_id(list(cfg.checks)))
    ch = None if dry_run_notify else channel_from_env()
    status = deliver_triage_report(report, ch, dry_run=dry_run_notify)
    print(f"triage_category={report.category} source={report.source} notify_status={status}")
    return status


def cmd_probe(a) -> int:
    if not a.once:
        print("probe 只支持 --once；循环请用 loop 或 watch", file=sys.stderr)
        return 2
    if not (a.live_pages or a.live_api_reachability):
        print("需要 --live-pages 和/或 --live-api-reachability", file=sys.stderr)
        return 2
    cfg = _config(a)
    if cfg is None:
        return 2
    print(cfg.summary())
    ledger_path, _, _ = _paths(a)
    ledger, clock = open_ledger(ledger_path), SystemClock()
    try:
        results = _probe_round(a, ledger, clock, cfg)
        _print_results(results, a.json)
        summary: dict[str, int] = {}
        for r in results:
            summary[f"{r.mode}:{r.outcome}"] = summary.get(f"{r.mode}:{r.outcome}", 0) + 1
        print("summary:", json.dumps(summary, ensure_ascii=False, sort_keys=True))
        emitted = _engine(a, clock, cfg).run(cfg.active, ledger)
        print(f"alerts_emitted={len(emitted)} (outbox 未配置通道 => unsent_no_channel)")
    finally:
        if isinstance(ledger, SqliteLedger):
            ledger.close()
    return 0


def cmd_evaluate(a) -> int:
    cfg = _config(a)
    if cfg is None:
        return 2
    print(cfg.summary())
    ledger_path, _, _ = _paths(a)
    ledger = open_ledger(ledger_path)
    clock = SystemClock()
    try:
        emitted = _engine(a, clock, cfg).run(cfg.active, ledger)
        for alert, st in emitted:
            print(alert.event, alert.check_id, alert.rule, st)
        print(f"alerts_emitted={len(emitted)}")
    finally:
        if isinstance(ledger, SqliteLedger):
            ledger.close()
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
    a.live_api_reachability = False
    ledger_path, _, _ = _paths(a)
    ledger, clock = open_ledger(ledger_path), SystemClock()
    try:
        for i in range(a.cycles):
            start = time.monotonic()
            cfg = _config(a)
            if cfg is None:
                return 2
            results = _probe_round(a, ledger, clock, cfg)
            emitted = _engine(a, clock, cfg).run(cfg.active, ledger)
            fails = sum(not r.ok for r in results)
            print(f"cycle={i + 1} probed={len(results)} failures={fails} alerts={len(emitted)} "
                  f"disabled={len(cfg.disabled)} interval_s={cfg.thresholds.page_interval_s}")
            if i + 1 < a.cycles:
                time.sleep(max(0.0, cfg.thresholds.page_interval_s - (time.monotonic() - start)))
    finally:
        if isinstance(ledger, SqliteLedger):
            ledger.close()
    return 0


def cmd_ui(a) -> int:
    from .ui import serve
    if _config(a) is None or _policy(a) is None:
        return 2
    _, outbox, state = _paths(a)
    auth_req = True if getattr(a, "auth_required", False) else None
    return serve(
        a.host, a.port,
        cfgmod.resolve_path(a.config), outbox, state,
        policy_path=polmod.resolve_policy_path(a.policy),
        db_path=_db_path(a),
        projects_path=projmod.resolve_projects_path(getattr(a, "projects", None)),
        allow_non_loopback=a.allow_non_loopback,
        auth_required=auth_req,
        retention_days=getattr(a, "retention_days", 30),
    )


def cmd_create_user(a) -> int:
    from .auth import AuthError, AuthStore
    store = AuthStore(_db_path(a))
    try:
        u = store.create_user(
            a.username,
            a.password,
            role=a.role,
            display_name=a.display_name or "",
        )
    except AuthError as exc:
        print(f"创建用户失败：{exc.message}", file=sys.stderr)
        return 2
    store.log_audit("cli", "admin", "user.create", u["username"], {"role": u["role"]})
    print(json.dumps({"ok": True, "user": u}, ensure_ascii=False))
    return 0


def cmd_watch_projects(a) -> int:
    stop_event = threading.Event()

    def _on_sig(signum, _frame):
        print(f"收到退出信号 {signum}，等待当前轮结束后优雅退出...", file=sys.stderr)
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_sig)
            except (ValueError, OSError):
                pass

    _, outbox, _ = _paths(a)
    return watch_projects_loop(
        projects_path=projmod.resolve_projects_path(a.projects),
        db_path=_db_path(a),
        outbox_path=outbox,
        enable_paid=a.enable_paid,
        enable_browser=a.enable_browser,
        dry_run_notify=a.dry_run_notify,
        cycles=a.cycles,
        tick_seconds=a.tick_seconds,
        stop_event=stop_event,
    )


def cmd_canary(a) -> int:
    cfg = _config(a)
    pol = _policy(a)
    if cfg is None or pol is None:
        return 2
    tier = None if a.tier == "all" else a.tier
    db_path = _db_path(a)
    ledger = SqliteLedger(db_path)
    guard = BudgetGuard(ledger.db)
    clock = SystemClock()
    try:
        runner = CanaryRunner(pol, guard, base_urls=_parse_base_urls(a.base_urls), clock=clock)
        if a.dry_run:
            info = runner.dry_run(tier=tier)
            print(json.dumps(info, ensure_ascii=False, indent=2))
            return 0
        if not a.once or not a.enable_canary:
            print("安全门禁：执行真实金丝雀必须显式同时传 --once 与 --enable-canary（预估请用 --dry-run）",
                  file=sys.stderr)
            return 2
        active_ids = {c.id for c in cfg.active}
        summary = runner.run_tier(tier=tier, enabled_ids=active_ids)
        ledger.extend(summary.results)
        _print_results(summary.results, a.json)
        print("canary_summary:", json.dumps({
            "probed": len(summary.results),
            "ok": sum(r.ok for r in summary.results),
            "skipped_budget": summary.skipped_budget,
            "skipped_no_token": summary.skipped_no_token,
            "spent_this_run": summary.spent_this_run,
            "budget_today": summary.budget_status,
        }, ensure_ascii=False))
        # 单条 outbox 落库（不重复外发），批次汇总走双层 AI Triage 推送一次
        emitted = _engine(a, clock, cfg, eval_policy=pol.eval_policy()).run(cfg.active, ledger)
        _dispatch_triage(emitted, ledger, clock, cfg, dry_run_notify=a.dry_run_notify)
        print(f"alerts_emitted={len(emitted)}")
        return 0
    finally:
        ledger.close()


def cmd_watch(a) -> int:
    """三轨调度守护：页面 + 同步金丝雀 + 独立异步线程金丝雀 + 双层 AI 摘要 + 优雅退出。"""
    stop_event = threading.Event()

    def _on_signal(signum, _frame):
        print(f"收到退出信号 {signum}，等待当前轮结束后优雅退出...", file=sys.stderr)
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_signal)
            except (ValueError, OSError):
                pass

    db_path = _db_path(a)
    ledger = SqliteLedger(db_path)
    clock = SystemClock()
    base_urls = _parse_base_urls(a.base_urls)

    last_sync_ts = -1e18
    last_async_ts = -1e18
    last_prune_ts = -1e18
    async_lock = threading.Lock()
    async_thread: threading.Thread | None = None
    async_pending: list[ProbeResult] = []
    async_pending_budget: list[float] = []

    def _run_async_worker(pol_snap, active_ids_snap):
        # 独立连接避免跨线程复用同一 sqlite3.Connection
        worker_db = SqliteLedger(db_path)
        try:
            runner = CanaryRunner(pol_snap, BudgetGuard(worker_db.db),
                                  base_urls=base_urls, clock=SystemClock())
            res = runner.run_tier(tier="async", enabled_ids=active_ids_snap)
            with async_lock:
                async_pending.extend(res.results)
                async_pending_budget.append(res.spent_this_run)
        finally:
            worker_db.close()

    cycle = 0
    try:
        while not stop_event.is_set():
            cycle += 1
            t0 = time.monotonic()
            cfg = _config(a)
            pol = _policy(a)
            if cfg is None or pol is None:
                return 2

            now = clock.now()
            # 1) 收割已完成异步金丝雀结果
            drained_async: list[ProbeResult] = []
            with async_lock:
                if async_pending:
                    drained_async = list(async_pending)
                    async_pending.clear()
            if drained_async:
                ledger.extend(drained_async)

            # 2) 页面探测（默认防抖重试 1 次）
            page_results: list[ProbeResult] = []
            if not a.skip_pages:
                checks = select(cfg.active, pages=True, reachability=False)
                page_results = probe_many(checks, clock=clock, workers=a.workers,
                                          page_retries=a.page_retries)
                ledger.extend(page_results)

            # 3) 同步金丝雀（按 canary_sync_interval_s 触发）
            sync_count = 0
            skipped_budget: list[str] = []
            if a.enable_canary and (now - last_sync_ts) >= pol.schedule["canary_sync_interval_s"]:
                guard = BudgetGuard(ledger.db)
                runner = CanaryRunner(pol, guard, base_urls=base_urls, clock=clock)
                s_res = runner.run_tier(tier="sync", enabled_ids={c.id for c in cfg.active})
                ledger.extend(s_res.results)
                sync_count = len(s_res.results)
                skipped_budget = s_res.skipped_budget
                last_sync_ts = now

            # 4) 异步采集金丝雀（独立非阻塞线程，按 canary_async_interval_s 触发）
            async_launched = False
            if (a.enable_canary and a.enable_async
                    and (now - last_async_ts) >= pol.schedule["canary_async_interval_s"]):
                if async_thread is None or not async_thread.is_alive():
                    async_thread = threading.Thread(
                        target=_run_async_worker,
                        args=(pol, {c.id for c in cfg.active}),
                        daemon=True,
                    )
                    async_thread.start()
                    last_async_ts = now
                    async_launched = True

            # 5) 统一判定 + 双层 AI 调查摘要 + 聚合通道投递
            emitted = _engine(a, clock, cfg, eval_policy=pol.eval_policy()).run(cfg.active, ledger)
            notify_st = _dispatch_triage(
                emitted, ledger, clock, cfg,
                dry_run_notify=a.dry_run_notify,
                window_s=max(360, cfg.thresholds.api_window_s + 60),
            )

            # 6) 每日清理过期账本记录
            pruned = 0
            if (now - last_prune_ts) >= 3600.0:
                pruned = ledger.prune(retention_days=pol.schedule["retention_days"], now=now)
                last_prune_ts = now

            print(json.dumps({
                "cycle": cycle,
                "pages_probed": len(page_results),
                "pages_failed": sum(not r.ok for r in page_results),
                "sync_canary_probed": sync_count,
                "async_launched": async_launched,
                "async_collected": len(drained_async),
                "skipped_budget": skipped_budget,
                "alerts_emitted": len(emitted),
                "notify_status": notify_st,
                "pruned_rows": pruned,
                "interval_s": pol.schedule["page_interval_s"],
            }, ensure_ascii=False))

            if a.cycles > 0 and cycle >= a.cycles:
                break
            wait_s = max(0.0, float(a.tick_seconds or pol.schedule["page_interval_s"]) - (time.monotonic() - t0))
            stop_event.wait(wait_s)
    finally:
        if async_thread is not None and async_thread.is_alive():
            async_thread.join(timeout=5.0)
        ledger.close()
    return 0


def ingest_metrics_items(items: list[dict], ledger, clock) -> list[ProbeResult]:
    """将服务端聚合指标（方案 A 预留格式）展开为账本业务记录。
    输入每项格式：
      {"check_id": "api.serp.request", "ts": 1700000000, "total": 100, "ok": 95,
       "http_5xx": 2, "biz_5xx": 1, "p90_ms": 1200, "quota_blocked": 0}
    """
    records: list[ProbeResult] = []
    for item in items:
        cid = str(item["check_id"])
        ts = float(item.get("ts") or clock.now())
        total = max(0, int(item.get("total", 0)))
        ok_n = max(0, min(total, int(item.get("ok", 0))))
        h5 = max(0, int(item.get("http_5xx", 0)))
        b5 = max(0, int(item.get("biz_5xx", 0)))
        qb = max(0, int(item.get("quota_blocked", 0)))
        p90 = item.get("p90_ms")
        lat = float(p90) if p90 is not None else None
        fail_n = max(0, total - ok_n)
        # 按比例采样展开，最多展开 200 条/批避免单条聚合爆炸
        scale = 1.0 if total <= 200 else (200.0 / total)
        s_ok = round(ok_n * scale)
        s_h5 = min(round(fail_n * scale), round(h5 * scale))
        s_b5 = min(max(0, round(fail_n * scale) - s_h5), round(b5 * scale))
        s_qb = min(max(0, round(fail_n * scale) - s_h5 - s_b5), round(qb * scale))
        s_other = max(0, round(fail_n * scale) - s_h5 - s_b5 - s_qb)

        seq = 0
        for _ in range(s_ok):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, SUCCESS,
                                       status=200, biz_code=200, latency_ms=lat, error_class="ok"))
            seq += 1
        for _ in range(s_h5):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=502, latency_ms=lat, error="ingested http_5xx",
                                       error_class="http_5xx"))
            seq += 1
        for _ in range(s_b5):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=200, biz_code=504, latency_ms=lat,
                                       error="ingested biz_5xx", error_class="biz_5xx"))
            seq += 1
        for _ in range(s_qb):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=402, biz_code=402, latency_ms=lat,
                                       error="ingested quota_blocked", error_class="auth_or_quota"))
            seq += 1
        for _ in range(s_other):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=200, biz_code=400, latency_ms=lat,
                                       error="ingested biz_failure", error_class="upstream"))
            seq += 1
    ledger.extend(records)
    return records


def cmd_ingest(a) -> int:
    if a.file:
        with open(a.file, encoding="utf-8") as f:
            raw = f.read()
    else:
        raw = sys.stdin.read()
    raw = raw.strip()
    if not raw:
        print("ingest 输入为空", file=sys.stderr)
        return 2
    parsed = json.loads(raw) if raw.startswith(("[", "{")) else [
        json.loads(line) for line in raw.splitlines() if line.strip()
    ]
    items = [parsed] if isinstance(parsed, dict) else list(parsed)
    ledger = SqliteLedger(_db_path(a))
    clock = SystemClock()
    try:
        if getattr(a, "project", None):
            proj = projmod.get_project(a.project, getattr(a, "projects", None))
            if not proj:
                print(f"项目不存在：{a.project}", file=sys.stderr)
                return 2
            recs = ingest_project_metrics(a.project, items, ledger, clock=clock)
            _, outbox, _ = _paths(a)
            emitted, _, _ = evaluate_project(
                proj, ledger, outbox, os.path.dirname(os.path.abspath(outbox)),
                clock=clock, dry_run_notify=a.dry_run_notify,
            )
            print(f"project={a.project} ingested_records={len(recs)} alerts_emitted={len(emitted)}")
            return 0
        cfg = _config(a)
        pol = _policy(a)
        if cfg is None or pol is None:
            return 2
        recs = ingest_metrics_items(items, ledger, clock)
        emitted = _engine(a, clock, cfg, eval_policy=pol.eval_policy()).run(cfg.active, ledger)
        _dispatch_triage(emitted, ledger, clock, cfg, dry_run_notify=a.dry_run_notify)
        print(f"ingested_records={len(recs)} alerts_emitted={len(emitted)}")
        return 0
    finally:
        ledger.close()


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    p = argparse.ArgumentParser(prog="dataify_monitor")
    sub = p.add_subparsers(dest="cmd", required=True)
    cfgp = argparse.ArgumentParser(add_help=False)
    cfgp.add_argument("--config", help="目录/阈值覆盖文件（缺省 var/config.json）")
    cfgp.add_argument("--policy", help="金丝雀预算与运行策略文件（缺省 var/canary_policy.json）")
    cfgp.add_argument("--projects", help="多项目配置文件（缺省 var/projects.json）")
    common = argparse.ArgumentParser(add_help=False, parents=[cfgp])
    common.add_argument("--ledger")
    common.add_argument("--outbox")
    common.add_argument("--db", help="SQLite WAL 账本路径（缺省 var/monitor.sqlite）")

    sub.add_parser("catalog", parents=[cfgp]).set_defaults(fn=cmd_catalog)
    t = sub.add_parser("test")
    t.add_argument("pytest_args", nargs=argparse.REMAINDER)
    t.set_defaults(fn=cmd_test)

    pr = sub.add_parser("probe", parents=[common])
    pr.add_argument("--once", action="store_true")
    pr.add_argument("--live-pages", action="store_true")
    pr.add_argument("--live-api-reachability", action="store_true")
    pr.add_argument("--workers", type=int, default=4)
    pr.add_argument("--page-retries", type=int, default=1, help="只读页面瞬时网络错重试次数（默认 1）")
    pr.add_argument("--json", help="把本次结果写到 JSON 文件")
    pr.set_defaults(fn=cmd_probe)

    sub.add_parser("evaluate", parents=[common]).set_defaults(fn=cmd_evaluate)
    sub.add_parser("outbox", parents=[common]).set_defaults(fn=cmd_outbox)

    lp = sub.add_parser("loop", parents=[common])
    lp.add_argument("--cycles", type=int, default=0)
    lp.add_argument("--live-pages", action="store_true")
    lp.add_argument("--workers", type=int, default=4)
    lp.add_argument("--page-retries", type=int, default=1)
    lp.set_defaults(fn=cmd_loop)

    ui = sub.add_parser("ui", parents=[common])
    ui.add_argument("--host", default="127.0.0.1", help="默认仅回环地址；Linux 内网反代可加 --allow-non-loopback")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--allow-non-loopback", action="store_true")
    ui.add_argument("--auth-required", action="store_true", help="开启多用户登录与 RBAC 鉴权（非回环默认强制开启）")
    ui.add_argument("--retention-days", type=int, default=30, help="SQLite 探针明细自动保留天数（默认 30 天）")
    ui.set_defaults(fn=cmd_ui)

    cu = sub.add_parser("create-user", parents=[common], help="通过 CLI 创建控制台登录账号（admin / viewer）")
    cu.add_argument("--username", required=True)
    cu.add_argument("--password", required=True)
    cu.add_argument("--role", choices=["admin", "viewer"], default="viewer")
    cu.add_argument("--display-name", default="")
    cu.set_defaults(fn=cmd_create_user)

    cn = sub.add_parser("canary", parents=[common])
    cn.add_argument("--dry-run", action="store_true", help="0 请求输出预算与日耗预估")
    cn.add_argument("--once", action="store_true")
    cn.add_argument("--enable-canary", action="store_true", help="显式确认发出带凭证金丝雀请求")
    cn.add_argument("--tier", choices=["all", "sync", "async"], default="all")
    cn.add_argument("--dry-run-notify", action="store_true", help="本地打印告警与 AI 摘要，不外发")
    cn.add_argument("--base-urls", help="可选 JSON 基址覆盖（仅用于本机 Mock 测试）")
    cn.add_argument("--json", help="把本次结果写到 JSON 文件")
    cn.set_defaults(fn=cmd_canary)

    wt = sub.add_parser("watch", parents=[common])
    wt.add_argument("--cycles", type=int, default=0, help="0=长期运行（Linux systemd），>0=有限轮次")
    wt.add_argument("--enable-canary", action="store_true", help="启用同步金丝雀")
    wt.add_argument("--enable-async", action="store_true", help="启用独立线程异步采集金丝雀（网页+视频）")
    wt.add_argument("--skip-pages", action="store_true", help="跳过页面探测（仅跑金丝雀）")
    wt.add_argument("--workers", type=int, default=4)
    wt.add_argument("--page-retries", type=int, default=1)
    wt.add_argument("--dry-run-notify", action="store_true")
    wt.add_argument("--tick-seconds", type=float, help="可选覆盖轮询间隔秒数（测试用）")
    wt.add_argument("--base-urls", help="可选 JSON 基址覆盖（仅用于本机 Mock 测试）")
    wt.set_defaults(fn=cmd_watch)

    ig = sub.add_parser("ingest", parents=[common])
    ig.add_argument("--file", help="服务端聚合指标 JSON/JSONL 文件（缺省从 stdin 读取）")
    ig.add_argument("--project", help="指定多项目 ID（L0 通用预留）")
    ig.add_argument("--dry-run-notify", action="store_true")
    ig.set_defaults(fn=cmd_ingest)

    wp = sub.add_parser("watch-projects", parents=[common])
    wp.add_argument("--cycles", type=int, default=0, help="0=长期守护，>0=有限轮次")
    wp.add_argument("--enable-paid", action="store_true", help="允许执行 estimated_cost>0 的付费 L2 探针")
    wp.add_argument("--enable-browser", action="store_true", help="允许执行 L3 Playwright 浏览器渲染探针")
    wp.add_argument("--dry-run-notify", action="store_true")
    wp.add_argument("--tick-seconds", type=float, default=15.0)
    wp.set_defaults(fn=cmd_watch_projects)

    a = p.parse_args(argv)
    return a.fn(a)
