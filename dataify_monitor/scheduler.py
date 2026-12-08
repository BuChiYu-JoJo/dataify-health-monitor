"""多项目统一判定与调度引擎（v1.5）。

职责：
- 按 project_id 独立评估 L1 / L2 / L3 / L0 及批量采样监控项，支持 watching 观察态防抖；
- 集成维护窗口静默、活跃故障 Ack 认领、重复提醒（off / each_run / interval）、发前状态复核、
  技术负责人钉钉 @（仅故障与重复提醒，恢复与测试绝不 @）及可选语音电话升级；
- 大规模错峰调度（启动按 (project_id, check_type) 均匀打散，杜绝开机并发风暴）、
  分类型最大在途并发槽位限流、以及 SQLite inflight_tasks 跨重启续查与失败重试链。
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import threading
import time
from typing import Any, Callable, Mapping

from .browser_probe import DEFAULT_SCREENSHOT_DIR
from .catalog import API, PAGE, Check
from .channels import channel_from_env, deliver_triage_report
from .evaluator import evaluate_project_check_with_watching
from .ledger import (FAILURE, MODE_BROWSER, MODE_BUSINESS, MODE_PAGE, SUCCESS, Clock, ProbeResult,
                     SystemClock)
from .maintenance import MaintenanceStore
from .notify import Alert, LogSink, OutboxSink
from .owners import OwnerStore
from .projects import load_store
from .runners import poll_api_async_task, run_api_async, run_generic_check
from .secrets_store import DEFAULT_SECRETS_PATH, resolve_env_for_project
from .storage import BudgetGuard, InflightTaskStore, SqliteLedger, cleanup_expired_data
from .triage import TriageReport, triage_alerts
from .voice_alerting import VoiceAlertEngine


def _state_file(state_dir: str, project_id: str) -> str:
    if project_id == "dataify":
        return os.path.join(state_dir, "alert_state.json")
    return os.path.join(state_dir, f"alert_state_{project_id}.json")


def _watching_file(state_dir: str, project_id: str) -> str:
    if project_id == "dataify":
        return os.path.join(state_dir, "watching_state.json")
    return os.path.join(state_dir, f"watching_state_{project_id}.json")


def compute_staggered_schedule(
    store: dict[str, Any],
    now: float,
    *,
    max_stagger_s: float = 300.0,
) -> dict[tuple[str, str], float]:
    """按 (project_id, check_type) 对启动首轮执行时间做确定性均匀错峰，返回虚拟 last_run 映射。"""
    buckets: dict[tuple[str, str], list[tuple[str, str, int]]] = {}
    for proj in store.get("projects", []):
        if not proj.get("enabled", True):
            continue
        pid = proj["id"]
        for chk in proj.get("checks", []):
            if not chk.get("enabled", True) or chk.get("type") == "metric_ingest":
                continue
            ctype = str(chk.get("type") or "http_ping")
            interval = max(10, int(chk.get("interval_s", 120)))
            buckets.setdefault((pid, ctype), []).append((pid, chk["id"], interval))

    last_run: dict[tuple[str, str], float] = {}
    for _key, items in buckets.items():
        n = len(items)
        if n <= 1:
            continue
        for idx, (pid, cid, interval) in enumerate(items):
            span = min(float(interval), float(max_stagger_s))
            delay = (span * idx) / n
            # 目标：首次到期时间 = now + delay  =>  last_run = now + delay - interval
            last_run[(pid, cid)] = now + delay - interval
    return last_run


def resume_inflight_tasks(
    db_path: str,
    secrets_path: str | None = None,
    *,
    transport=None,
    clock: Clock | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> list[ProbeResult]:
    """进程重启后恢复所有未完结的异步 task_id 轮询（绝不重复提交计费请求）。"""
    clock = clock or SystemClock()
    now_ts = clock.now()
    store = InflightTaskStore(db_path)
    store.expire_stale(max_age_s=3600.0, now=now_ts)
    pending = store.list_pending(max_age_s=3600.0, now=now_ts)
    if not pending:
        return []
    results: list[ProbeResult] = []
    ledger = SqliteLedger(db_path)
    try:
        for item in pending:
            pid = item["project_id"]
            chk = item["check_snapshot"]
            tid = item["task_id"]
            if not chk or not isinstance(chk.get("config"), dict):
                store.mark_done(item["id"], "failed")
                continue
            eff_env = resolve_env_for_project(pid, secrets_path)
            kwargs: dict[str, Any] = {
                "env_map": eff_env,
                "clock": clock,
                "sleep_fn": sleep_fn,
                "started_ts": item["created_at"],
                "extra_evidence": {
                    "resumed_after_restart": True,
                    "attempt": item["attempt"],
                    **({"parent_task_id": item["parent_task_id"]} if item["parent_task_id"] else {}),
                },
            }
            if transport is not None:
                kwargs["transport"] = transport
            res = poll_api_async_task(pid, chk, tid, **kwargs)
            ledger.append(res)
            results.append(res)
            store.mark_done(item["id"], "completed" if res.ok else "failed")
    finally:
        ledger.close()
    return results


def _run_async_with_recovery_and_retry(
    pid: str,
    chk: dict[str, Any],
    *,
    db_path: str,
    budget_limit: float,
    env_map: Mapping[str, str],
    clock: Clock | None = None,
    transport=None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ProbeResult:
    """执行 api_async：提交即落盘 inflight_tasks，失败时按 async_retry_count 执行重试链并保留 parent_task_id。"""
    inflight = InflightTaskStore(db_path)
    max_retries = max(0, min(3, int(chk.get("async_retry_count", 0) or 0)))
    cost = float(chk.get("estimated_cost", 0.0))
    parent_tid: str | None = None
    last_res: ProbeResult | None = None

    for attempt in range(1, max_retries + 2):
        if attempt > 1 and cost > 0:
            wdb = SqliteLedger(db_path)
            try:
                ok_budget, _ = BudgetGuard(wdb.db).can_spend(cost, budget_limit, project_id=pid)
                if not ok_budget:
                    break
            finally:
                wdb.close()

        row_holder: dict[str, int] = {}

        def _on_sub(tid: str) -> None:
            row_holder["id"] = inflight.record_pending(
                pid, chk["id"], tid, chk, attempt=attempt, parent_task_id=parent_tid,
            )

        kwargs: dict[str, Any] = {
            "env_map": env_map,
            "clock": clock,
            "sleep_fn": sleep_fn,
            "on_submitted": _on_sub,
        }
        if transport is not None:
            kwargs["transport"] = transport
        res = run_api_async(pid, chk, **kwargs)
        if "id" in row_holder:
            inflight.mark_done(row_holder["id"], "completed" if res.ok else "failed")
        if res.estimated_cost > 0:
            wdb = SqliteLedger(db_path)
            try:
                BudgetGuard(wdb.db).record(res.estimated_cost, project_id=pid)
            finally:
                wdb.close()

        if attempt > 1 and parent_tid:
            ev: dict[str, Any] = {}
            if res.evidence_json:
                try:
                    ev = json.loads(res.evidence_json)
                except ValueError:
                    ev = {}
            ev["attempt"] = attempt
            ev["parent_task_id"] = parent_tid
            res = ProbeResult(
                res.check_id, res.kind, res.mode, res.ts, res.outcome,
                status=res.status, latency_ms=res.latency_ms, error=res.error,
                url=res.url, method=res.method, location=res.location,
                biz_code=res.biz_code, error_class=res.error_class,
                response_head=res.response_head, result_count=res.result_count,
                task_id=res.task_id, estimated_cost=res.estimated_cost,
                project_id=res.project_id,
                evidence_json=json.dumps(ev, ensure_ascii=False),
            )
        last_res = res
        if res.ok or res.error_class in ("missing_env", "auth_or_quota"):
            break
        parent_tid = res.task_id or parent_tid
    assert last_res is not None
    return last_res


def evaluate_project(project: dict[str, Any], ledger: SqliteLedger,
                     outbox_path: str, state_dir: str,
                     *, clock: Clock | None = None,
                     dry_run_notify: bool = False,
                     secrets_path: str | None = None,
                     env_map: Mapping[str, str] | None = None,
                     channel_override=None,
                     voice_engine: VoiceAlertEngine | None = None) -> tuple[list[Alert], TriageReport | None, str | None]:
    """对单个项目全部启用监控项执行判定（含 watching、维护窗口、Ack、重复提醒、@负责人与语音升级）。"""
    clock = clock or SystemClock()
    now = clock.now()
    pid = project["id"]
    th = project.get("thresholds") or {}
    resolve_need = max(1, int(th.get("resolve_after_ok", 2)))

    db_path = getattr(ledger, "path", None)
    maint_store = MaintenanceStore(db_path) if (db_path and db_path != ":memory:") else None
    owner_store = OwnerStore(db_path) if (db_path and db_path != ":memory:") else None
    v_engine = voice_engine or (VoiceAlertEngine(db_path) if (db_path and db_path != ":memory:") else None)

    st_path = _state_file(state_dir, pid)
    watch_path = _watching_file(state_dir, pid)
    streak_path = st_path + ".streaks"
    active: dict[str, set[str]] = {}
    streaks: dict[str, dict[str, int]] = {}
    if os.path.exists(st_path):
        try:
            with open(st_path, encoding="utf-8") as f:
                active = {k: set(v) for k, v in json.load(f).items()}
        except (OSError, ValueError):
            active = {}
    if os.path.exists(streak_path):
        try:
            with open(streak_path, encoding="utf-8") as f:
                streaks = json.load(f)
        except (OSError, ValueError):
            streaks = {}

    log_sink = LogSink()
    outbox_sink = OutboxSink(outbox_path, clock=clock)
    emitted: list[Alert] = []
    outbox_ids: list[int] = []
    checks_meta: dict[str, Check] = {}
    checks_by_id: dict[str, dict[str, Any]] = {}
    watching_state: dict[str, list[dict[str, Any]]] = {}
    mention_owner_ids: list[str] = []
    voice_candidates: list[tuple[dict[str, Any], str, float]] = []

    try:
        for chk in project.get("checks", []):
            if not chk.get("enabled", True):
                continue
            cid = chk["id"]
            checks_by_id[cid] = chk
            ctype = chk.get("type")
            grp = chk.get("group") or project["name"]
            kind = PAGE if ctype in ("http_ping", "browser_render", "sitemap_audit") else API
            cfg_c = chk.get("config") or {}
            url = cfg_c.get("url") or cfg_c.get("index_url") or cfg_c.get("target_url") or (cfg_c.get("submit") or {}).get("url")
            checks_meta[cid] = Check(id=cid, kind=kind, line=grp, name=chk["name"], url=url)

            recs = ledger.for_check(cid, (MODE_PAGE, MODE_BUSINESS, MODE_BROWSER), project_id=pid)
            firings_list, watching_list = evaluate_project_check_with_watching(chk, recs, now, th)
            if watching_list:
                watching_state[cid] = watching_list
            firing = {f.rule: f for f in firings_list}
            prev = set(active.get(cid, set()))
            st_map = streaks.setdefault(cid, {})

            in_maint = (
                maint_store.is_in_maintenance(pid, group_name=grp, check_id=cid, now=now)
                if maint_store is not None else None
            )

            for rule in firing:
                st_map.pop(rule, None)

            # 1) 新触发故障（维护窗口内仅记状态不外发）
            for rule in sorted(set(firing) - prev):
                detail = dict(firing[rule].detail)
                detail.setdefault("project_id", pid)
                detail.setdefault("line", grp)
                detail.setdefault("name", chk["name"])
                if chk.get("owner_id"):
                    detail["owner_id"] = chk["owner_id"]
                if in_maint is not None:
                    continue
                al = Alert(cid, kind, rule, "firing", now, url, detail)
                log_sink.emit(al)
                outbox_sink.emit(al)
                if outbox_sink.last_row_id is not None:
                    outbox_ids.append(outbox_sink.last_row_id)
                emitted.append(al)
                if chk.get("owner_id"):
                    mention_owner_ids.append(str(chk["owner_id"]))
                if maint_store is not None:
                    dst = maint_store.record_notified(pid, cid, rule, now)
                    voice_candidates.append((chk, rule, dst["first_fired_at"]))

            # 2) 持续故障的重复提醒（未 Ack 且不在维护窗口）
            repeat_mode = str(chk.get("repeat_mode") or "off")
            repeat_interval_s = int(chk.get("repeat_interval_s") or 1800)
            for rule in sorted(set(firing) & prev):
                if in_maint is not None or maint_store is None:
                    continue
                if maint_store.should_send_repeat(
                    pid, cid, rule,
                    repeat_mode=repeat_mode,
                    repeat_interval_s=repeat_interval_s,
                    now=now,
                ):
                    detail = dict(firing[rule].detail)
                    detail.setdefault("project_id", pid)
                    detail.setdefault("line", grp)
                    detail.setdefault("name", chk["name"])
                    detail["repeat_reminder"] = True
                    al = Alert(cid, kind, rule, "firing", now, url, detail)
                    log_sink.emit(al)
                    outbox_sink.emit(al)
                    if outbox_sink.last_row_id is not None:
                        outbox_ids.append(outbox_sink.last_row_id)
                    emitted.append(al)
                    if chk.get("owner_id"):
                        mention_owner_ids.append(str(chk["owner_id"]))
                    dst = maint_store.record_notified(pid, cid, rule, now)
                    voice_candidates.append((chk, rule, dst["first_fired_at"]))
                else:
                    # 即使本次不发重复文字提醒，如果未 Ack 也检查是否满足语音升级时长门槛
                    if maint_store.get_ack(pid, cid, rule) is None:
                        dst = maint_store.get_delivery_state(pid, cid, rule)
                        if dst is not None:
                            voice_candidates.append((chk, rule, dst["first_fired_at"]))

            # 3) 恢复防抖（恢复通知绝不 @ 负责人，并自动清理 Ack 与重复提醒状态）
            next_active = set(firing)
            for rule in sorted(prev - set(firing)):
                cnt = int(st_map.get(rule, 0)) + 1
                if cnt >= resolve_need:
                    st_map.pop(rule, None)
                    if maint_store is not None:
                        maint_store.clear_delivery_state(pid, cid, rule)
                    if in_maint is None:
                        al = Alert(cid, kind, rule, "resolved", now, url,
                                   {"project_id": pid, "line": grp,
                                    "name": chk["name"], "resolved_after_ok": cnt})
                        log_sink.emit(al)
                        outbox_sink.emit(al)
                        if outbox_sink.last_row_id is not None:
                            outbox_ids.append(outbox_sink.last_row_id)
                        emitted.append(al)
                else:
                    st_map[rule] = cnt
                    next_active.add(rule)
            active[cid] = next_active

        os.makedirs(state_dir, exist_ok=True)
        with open(st_path, "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in active.items() if v}, f, ensure_ascii=False, indent=1)
        if watching_state:
            with open(watch_path, "w", encoding="utf-8") as f:
                json.dump(watching_state, f, ensure_ascii=False, indent=1)
        elif os.path.exists(watch_path):
            try:
                os.unlink(watch_path)
            except OSError:
                pass
        clean_streaks = {k: v for k, v in streaks.items() if v}
        if clean_streaks:
            with open(streak_path, "w", encoding="utf-8") as f:
                json.dump(clean_streaks, f, ensure_ascii=False, indent=1)
        elif os.path.exists(streak_path):
            try:
                os.unlink(streak_path)
            except OSError:
                pass

        eff_env = dict(env_map) if env_map is not None else resolve_env_for_project(pid, secrets_path)

        # 可选语音电话升级（双开关 + 时长门槛 + 冷却，与文字告警解耦）
        if v_engine is not None and not dry_run_notify and voice_candidates:
            for chk_v, rule_v, first_at in voice_candidates:
                owner_obj = owner_store.get_owner(str(chk_v.get("owner_id") or "")) if owner_store else None
                v_engine.maybe_escalate(
                    project_id=pid,
                    project_name=project["name"],
                    check=chk_v,
                    rule=rule_v,
                    first_fired_at=first_at,
                    owner=owner_obj,
                    env_map=eff_env,
                    now=now,
                )

        if not emitted:
            return [], None, None

        # 发前状态复核：剔除已被维护窗口覆盖或陈旧的 firing（防止延迟发过期告警）
        final_emitted: list[Alert] = []
        for al in emitted:
            if al.event == "firing" and maint_store is not None:
                chk_m = checks_by_id.get(al.check_id)
                grp_m = (chk_m.get("group") if chk_m else "") or project["name"]
                if maint_store.is_in_maintenance(pid, group_name=grp_m, check_id=al.check_id, now=clock.now()):
                    continue
            final_emitted.append(al)

        if not final_emitted:
            outbox_sink.update_batch_delivery(outbox_ids, "suppressed_maintenance")
            return [], None, "suppressed_maintenance"

        win_s = max(360, int(th.get("api_window_s", 300)) + 60)
        recent = ledger.recent_window(now - win_s, now, project_id=pid)
        report = triage_alerts(final_emitted, recent, checks_by_id=checks_meta,
                               project_name=project["name"], env_map=eff_env)

        # 仅当本批次含 firing 时才 @ 对应技术负责人；纯恢复批次严禁 @
        has_firing = any(a.event == "firing" for a in final_emitted)
        at_user_ids = (
            owner_store.resolve_dingtalk_user_ids(mention_owner_ids)
            if (has_firing and owner_store is not None and mention_owner_ids)
            else []
        )

        ch = None if dry_run_notify else (
            channel_override if channel_override is not None else channel_from_env(
                prefix=project.get("notify_env_prefix", "DATAIFY_ALERT_"), env_map=eff_env,
            )
        )
        notify_st = deliver_triage_report(report, ch, dry_run=dry_run_notify, at_user_ids=at_user_ids or None)
        ch_name = "dry_run" if dry_run_notify else (getattr(ch, "name", None) if ch is not None else None)
        err_msg = None
        if notify_st == "send_failed":
            err_msg = getattr(ch, "last_response", None) or "通道发送返回失败"
        outbox_sink.update_batch_delivery(
            outbox_ids,
            notify_st,
            channel_name=ch_name,
            delivered_at=(now if notify_st == "sent" else None),
            error=err_msg,
        )
        return final_emitted, report, notify_st
    finally:
        outbox_sink.close()


def ingest_project_metrics(project_id: str, items: list[dict[str, Any]],
                           ledger: SqliteLedger, clock: Clock | None = None) -> list[ProbeResult]:
    """L0 预留兼容入口：把服务端 1m/5m 聚合指标按 project_id 写入统一账本。"""
    clock = clock or SystemClock()
    records: list[ProbeResult] = []
    for item in items:
        cid = str(item["check_id"])
        ts = float(item.get("ts") or clock.now())
        total = max(0, int(item.get("total", 0)))
        ok_n = max(0, min(total, int(item.get("ok", 0))))
        h5 = max(0, int(item.get("http_5xx", 0)))
        b5 = max(0, int(item.get("biz_5xx", 0)))
        qb = max(0, int(item.get("quota_blocked", 0)))
        lat = float(item["p90_ms"]) if item.get("p90_ms") is not None else None
        fail_n = max(0, total - ok_n)
        scale = 1.0 if total <= 200 else (200.0 / total)
        s_ok = round(ok_n * scale)
        s_h5 = min(round(fail_n * scale), round(h5 * scale))
        s_b5 = min(max(0, round(fail_n * scale) - s_h5), round(b5 * scale))
        s_qb = min(max(0, round(fail_n * scale) - s_h5 - s_b5), round(qb * scale))
        s_other = max(0, round(fail_n * scale) - s_h5 - s_b5 - s_qb)
        seq = 0
        for _ in range(s_ok):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, SUCCESS,
                                       status=200, biz_code=200, latency_ms=lat,
                                       error_class="ok", project_id=project_id))
            seq += 1
        for _ in range(s_h5):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=502, latency_ms=lat, error="ingested http_5xx",
                                       error_class="http_5xx", project_id=project_id))
            seq += 1
        for _ in range(s_b5):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=200, biz_code=504, latency_ms=lat,
                                       error="ingested biz_5xx", error_class="biz_5xx",
                                       project_id=project_id))
            seq += 1
        for _ in range(s_qb):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=402, biz_code=402, latency_ms=lat,
                                       error="ingested quota_blocked", error_class="auth_or_quota",
                                       project_id=project_id))
            seq += 1
        for _ in range(s_other):
            records.append(ProbeResult(cid, API, MODE_BUSINESS, ts - 0.001 * seq, FAILURE,
                                       status=200, biz_code=400, latency_ms=lat,
                                       error="ingested biz_failure", error_class="upstream",
                                       project_id=project_id))
            seq += 1
    ledger.extend(records)
    return records


def watch_projects_loop(*, projects_path: str | None, db_path: str, outbox_path: str,
                        screenshot_dir: str | None = None,
                        secrets_path: str | None = None,
                        enable_paid: bool = False, enable_browser: bool = False,
                        dry_run_notify: bool = False, cycles: int = 0,
                        tick_seconds: float = 15.0,
                        retention_days: int = 30,
                        screenshot_days: int = 14,
                        stagger: bool | None = None,
                        async_max_inflight: int = 6,
                        batch_max_inflight: int = 3,
                        stop_event: threading.Event | None = None,
                        on_cycle: Callable[[dict[str, Any]], None] | None = None,
                        quiet: bool = False) -> int:
    """多项目四轨隔离调度守护：同步 + 异步池(含跨重启续查) + 批量代理池 + L3 单并发浏览器池。"""
    stop_event = stop_event or threading.Event()
    state_dir = os.path.dirname(os.path.abspath(outbox_path))
    sdir = screenshot_dir or DEFAULT_SCREENSHOT_DIR
    sec_path = secrets_path or (
        os.path.join(os.path.dirname(os.path.abspath(projects_path)), "secrets.json")
        if projects_path else DEFAULT_SECRETS_PATH
    )
    ledger = SqliteLedger(db_path)
    clock = SystemClock()

    # 1) 启动时先恢复上次进程意外退出遗留的在途异步 task_id（绝不重交）
    try:
        resume_inflight_tasks(db_path, sec_path, clock=clock)
    except Exception:  # noqa: BLE001
        pass

    # 2) 长期守护默认开启开机错峰打散；有限轮次（如单测 cycles=1）默认不错峰
    use_stagger = (cycles == 0) if stagger is None else bool(stagger)
    last_run: dict[tuple[str, str], float] = {}
    if use_stagger:
        try:
            init_store = load_store(projects_path)
            last_run = compute_staggered_schedule(init_store, clock.now())
        except Exception:  # noqa: BLE001
            last_run = {}

    bg_lock = threading.Lock()
    bg_results: list[ProbeResult] = []
    async_pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(async_max_inflight)))
    batch_pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(batch_max_inflight)))
    browser_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    inflight_keys: set[tuple[str, str]] = set()

    def _submit_bg(pool: concurrent.futures.ThreadPoolExecutor, proj: dict, chk: dict) -> None:
        key = (proj["id"], chk["id"])
        with bg_lock:
            if key in inflight_keys:
                return
            inflight_keys.add(key)

        def _job() -> None:
            pid = proj["id"]
            cost = float(chk.get("estimated_cost", 0.0))
            limit = float(proj.get("daily_budget_points", 0.0))
            try:
                if cost > 0:
                    wdb = SqliteLedger(db_path)
                    try:
                        ok, _ = BudgetGuard(wdb.db).can_spend(cost, limit, project_id=pid)
                        if not ok:
                            return
                    finally:
                        wdb.close()
                penv = resolve_env_for_project(pid, sec_path)
                if chk.get("type") == "api_async":
                    res = _run_async_with_recovery_and_retry(
                        pid, chk, db_path=db_path, budget_limit=limit, env_map=penv,
                    )
                else:
                    res = run_generic_check(pid, chk, env_map=penv, screenshot_dir=sdir)
                    if res.estimated_cost > 0:
                        wdb = SqliteLedger(db_path)
                        try:
                            BudgetGuard(wdb.db).record(res.estimated_cost, project_id=pid)
                        finally:
                            wdb.close()
                with bg_lock:
                    bg_results.append(res)
            finally:
                with bg_lock:
                    inflight_keys.discard(key)

        pool.submit(_job)

    cycle = 0
    last_cleanup_at = 0.0
    try:
        while not stop_event.is_set():
            cycle += 1
            t0 = time.monotonic()
            store = load_store(projects_path)
            now = clock.now()

            if retention_days > 0 and (now - last_cleanup_at) >= 86400.0:
                try:
                    cleanup_expired_data(
                        db_path=db_path,
                        outbox_path=outbox_path,
                        screenshot_dir=sdir,
                        retention_days=retention_days,
                        screenshot_days=screenshot_days,
                        now=now,
                    )
                except Exception:  # noqa: BLE001
                    pass
                last_cleanup_at = now

            with bg_lock:
                if bg_results:
                    ledger.extend(bg_results)
                    bg_results.clear()

            guard = BudgetGuard(ledger.db)
            sync_probed = 0
            async_dispatched = 0
            batch_dispatched = 0
            browser_dispatched = 0
            alerts_total = 0

            for proj in store["projects"]:
                if stop_event.is_set():
                    break
                if not proj.get("enabled", True):
                    continue
                pid = proj["id"]
                budget_limit = float(proj.get("daily_budget_points", 0.0))
                for chk in proj.get("checks", []):
                    if stop_event.is_set():
                        break
                    if not chk.get("enabled", True):
                        continue
                    ctype = chk.get("type")
                    if ctype == "metric_ingest":
                        continue
                    cost = float(chk.get("estimated_cost", 0.0))
                    if cost > 0 and not enable_paid:
                        continue
                    key = (pid, chk["id"])
                    interval = max(10, int(chk.get("interval_s", 120)))
                    if (now - last_run.get(key, -1e18)) < interval:
                        continue

                    batch_n = int((chk.get("config") or {}).get("batch_count", 1) or 1)
                    if ctype in ("api_async", "sitemap_audit"):
                        _submit_bg(async_pool, proj, chk)
                        last_run[key] = now
                        async_dispatched += 1
                    elif batch_n > 1:
                        _submit_bg(batch_pool, proj, chk)
                        last_run[key] = now
                        batch_dispatched += 1
                    elif ctype == "browser_render":
                        if enable_browser:
                            _submit_bg(browser_pool, proj, chk)
                            last_run[key] = now
                            browser_dispatched += 1
                    else:
                        if cost > 0:
                            ok, _ = guard.can_spend(cost, budget_limit, now=now, project_id=pid)
                            if not ok:
                                last_run[key] = now
                                continue
                        penv = resolve_env_for_project(pid, sec_path)
                        res = run_generic_check(pid, chk, env_map=penv, clock=clock)
                        ledger.append(res)
                        if res.estimated_cost > 0:
                            guard.record(res.estimated_cost, now=now, project_id=pid)
                        last_run[key] = now
                        sync_probed += 1

                emitted, _, _ = evaluate_project(
                    proj, ledger, outbox_path, state_dir,
                    clock=clock, dry_run_notify=dry_run_notify,
                    secrets_path=sec_path,
                )
                alerts_total += len(emitted)

            summary = {
                "cycle": cycle,
                "ts": clock.now(),
                "projects": len([p for p in store["projects"] if p.get("enabled", True)]),
                "sync_probed": sync_probed,
                "async_dispatched": async_dispatched,
                "batch_dispatched": batch_dispatched,
                "browser_dispatched": browser_dispatched,
                "alerts_emitted": alerts_total,
            }
            if not quiet:
                print(json.dumps(summary, ensure_ascii=False))
            if on_cycle is not None:
                try:
                    on_cycle(summary)
                except Exception:  # noqa: BLE001
                    pass

            if cycles > 0 and cycle >= cycles:
                break
            wait_s = max(0.0, float(tick_seconds) - (time.monotonic() - t0))
            stop_event.wait(wait_s)
    finally:
        async_pool.shutdown(wait=False, cancel_futures=True)
        batch_pool.shutdown(wait=False, cancel_futures=True)
        browser_pool.shutdown(wait=False, cancel_futures=True)
        with bg_lock:
            if bg_results:
                ledger.extend(bg_results)
                bg_results.clear()
        ledger.close()
    return 0


class SchedulerController:
    """Web 控制台内嵌的线程安全后台定时巡检控制器（默认停止，前端一键启停）。"""

    def __init__(self, *, projects_path: str, db_path: str, outbox_path: str,
                 screenshot_dir: str, secrets_path: str,
                 retention_days: int = 30, screenshot_days: int = 14,
                 on_event: Callable[[dict[str, Any]], None] | None = None):
        self.projects_path = projects_path
        self.db_path = db_path
        self.outbox_path = outbox_path
        self.screenshot_dir = screenshot_dir
        self.secrets_path = secrets_path
        self.retention_days = max(1, int(retention_days))
        self.screenshot_days = max(1, int(screenshot_days))
        self._on_event = on_event
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event: threading.Event | None = None
        self._state: dict[str, Any] = {
            "running": False,
            "stopping": False,
            "started_at": None,
            "stopped_at": None,
            "enable_paid": False,
            "enable_browser": False,
            "dry_run_notify": False,
            "tick_seconds": 15.0,
            "cycle_count": 0,
            "last_cycle_at": None,
            "last_summary": None,
            "last_error": None,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            if not alive and self._state["running"]:
                self._state["running"] = False
                self._state["stopping"] = False
            return dict(self._state)

    def start(self, *, enable_paid: bool = False, enable_browser: bool = False,
              dry_run_notify: bool = False, tick_seconds: float = 15.0) -> tuple[bool, dict[str, Any]]:
        tick = max(5.0, min(300.0, float(tick_seconds)))
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False, dict(self._state)
            ev = threading.Event()
            self._stop_event = ev
            now_ts = time.time()
            self._state.update({
                "running": True,
                "stopping": False,
                "started_at": now_ts,
                "stopped_at": None,
                "enable_paid": bool(enable_paid),
                "enable_browser": bool(enable_browser),
                "dry_run_notify": bool(dry_run_notify),
                "tick_seconds": tick,
                "cycle_count": 0,
                "last_cycle_at": None,
                "last_summary": None,
                "last_error": None,
            })

            def _on_cycle(summary: dict[str, Any]) -> None:
                with self._lock:
                    self._state["cycle_count"] = int(summary.get("cycle", 0))
                    self._state["last_cycle_at"] = summary.get("ts") or time.time()
                    self._state["last_summary"] = dict(summary)
                if self._on_event is not None:
                    try:
                        self._on_event({"type": "scheduler_cycle", "summary": dict(summary)})
                    except Exception:  # noqa: BLE001
                        pass

            def _worker() -> None:
                try:
                    watch_projects_loop(
                        projects_path=self.projects_path,
                        db_path=self.db_path,
                        outbox_path=self.outbox_path,
                        screenshot_dir=self.screenshot_dir,
                        secrets_path=self.secrets_path,
                        enable_paid=bool(enable_paid),
                        enable_browser=bool(enable_browser),
                        dry_run_notify=bool(dry_run_notify),
                        cycles=0,
                        tick_seconds=tick,
                        retention_days=self.retention_days,
                        screenshot_days=self.screenshot_days,
                        stop_event=ev,
                        on_cycle=_on_cycle,
                        quiet=True,
                    )
                except Exception as exc:  # noqa: BLE001
                    with self._lock:
                        self._state["last_error"] = f"{type(exc).__name__}: {exc}"
                finally:
                    with self._lock:
                        self._state["running"] = False
                        self._state["stopping"] = False
                        self._state["stopped_at"] = time.time()

            th = threading.Thread(target=_worker, name="monitor-scheduler", daemon=True)
            self._thread = th
            th.start()
            return True, dict(self._state)

    def stop(self, wait_timeout: float = 2.0) -> dict[str, Any]:
        with self._lock:
            ev = self._stop_event
            th = self._thread
            if ev is not None:
                ev.set()
            if th is not None and th.is_alive():
                self._state["stopping"] = True
        if th is not None and th.is_alive():
            th.join(timeout=max(0.1, float(wait_timeout)))
        with self._lock:
            if th is None or not th.is_alive():
                self._state["running"] = False
                self._state["stopping"] = False
                if self._state["stopped_at"] is None:
                    self._state["stopped_at"] = time.time()
            return dict(self._state)
