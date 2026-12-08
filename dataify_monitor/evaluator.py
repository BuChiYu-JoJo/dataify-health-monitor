"""阈值判定器（已拍默认阈值，所有「或」均为并列条件）。

页面类：每 1 分钟查一次；最近连续 3 次失败告警。百分比不作为页面告警依据，
        5xx 占比规则不适用于页面（页面 5xx 只计入连续失败）。
接口类：5 分钟窗口成功率 < 80% 告警；或 最近连续 3 次失败告警。
HTTP 5xx（与接口类一并适用）：最近连续 3 次 5xx；或 5 分钟窗口内 5xx 占比 > 1%。

窗口定义：(now - 300s, now]。百分比比较用精确有理数（Fraction），避免浮点边界误差。
只消费 mode=page / mode=business 的记录；mode=reachability（无凭证可达性）永不参与。

下面的模块常量就是已拍默认（出厂值）。实际判定用的数字由 Thresholds 注入：
只有这一套，不按线分别定数；页面类只看 page_* 两项，成功率与 5xx 占比只用于接口类。
没有响应时间、额度类阈值。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import json

from .catalog import API, PAGE, Check
from .ledger import MODE_BROWSER, MODE_BUSINESS, MODE_PAGE, ProbeResult
from .policy import EvalPolicy

PAGE_INTERVAL_S = 60
PAGE_CONSECUTIVE_FAILURES = 3

API_WINDOW_S = 300
API_MIN_SUCCESS_RATE_PCT = 80      # 成功率 < 80% 告警
API_CONSECUTIVE_FAILURES = 3

HTTP5XX_CONSECUTIVE = 3
HTTP5XX_MAX_RATIO_PCT = 1          # 占比 > 1% 告警

# 规则 id 是稳定标识（告警状态 / outbox 以它为键），实际数字见 Firing.detail。
RULE_PAGE_CONSEC = "page_consecutive_failures"
RULE_API_RATE = "api_success_rate_below_80pct_5m"
RULE_API_CONSEC = "api_consecutive_failures"
RULE_5XX_CONSEC = "http_5xx_consecutive"
RULE_5XX_RATIO = "http_5xx_ratio_above_1pct_5m"
# v0.2 增强规则（仅在传入 EvalPolicy 并启用对应项时触发，不改变 v0.1 默认行为）
RULE_PAGE_LATENCY = "page_latency_high"
RULE_API_LATENCY = "api_latency_high"
RULE_AUTH_QUOTA = "canary_auth_or_quota_error"
RULE_BATCH_SUCCESS_RATE = "batch_success_rate_below_threshold"
# v0.3 通用扩展规则
RULE_TLS_EXPIRING = "tls_cert_expiring"
RULE_BROWSER_RENDER = "browser_render_failed"

ASYNC_CHECK_IDS = {"api.scraping.builder", "api.video.builder"}


@dataclass(frozen=True)
class Thresholds:
    """一套阈值。字段即已拍默认里已有的全部数字，不多不少。"""
    page_interval_s: int = PAGE_INTERVAL_S
    page_consecutive_failures: int = PAGE_CONSECUTIVE_FAILURES
    api_window_s: int = API_WINDOW_S
    api_min_success_rate_pct: int | float = API_MIN_SUCCESS_RATE_PCT
    api_consecutive_failures: int = API_CONSECUTIVE_FAILURES
    http5xx_consecutive: int = HTTP5XX_CONSECUTIVE
    http5xx_max_ratio_pct: int | float = HTTP5XX_MAX_RATIO_PCT


DEFAULTS = Thresholds()


def _pct(x: int | float) -> Fraction:
    return Fraction(str(x))


@dataclass(frozen=True)
class Firing:
    rule: str
    detail: dict = field(default_factory=dict, compare=False, hash=False)


def _tail_all(records: list[ProbeResult], n: int, pred) -> bool:
    return len(records) >= n and all(pred(r) for r in records[-n:])


def _evidence_tail(records: list[ProbeResult], limit: int = 3) -> list[dict]:
    out = []
    for r in records[-limit:]:
        item = {
            "ts": r.ts, "outcome": r.outcome, "status": r.status,
            "biz_code": r.biz_code, "error_class": r.error_class,
            "latency_ms": r.latency_ms, "error": r.error,
        }
        if r.task_id:
            item["task_id"] = r.task_id
        if r.response_head:
            item["response_head"] = r.response_head[:200]
        out.append(item)
    return out


def evaluate_page(records: list[ProbeResult], th: Thresholds = DEFAULTS,
                  policy: EvalPolicy | None = None) -> list[Firing]:
    n = th.page_consecutive_failures
    rs = sorted((r for r in records if r.mode == MODE_PAGE), key=lambda r: r.ts)
    out: list[Firing] = []
    if _tail_all(rs, n, lambda r: not r.ok and r.error_class != "tls_cert_expiring"):
        last = rs[-n:]
        out.append(Firing(RULE_PAGE_CONSEC, {
            "consecutive": n,
            "started_at": last[0].ts,
            "statuses": [r.status for r in last],
            "errors": [r.error for r in last],
            "samples": _evidence_tail(last),
        }))
    # TLS 证书到期属于确定性预警，最新一次命中即立刻告警（无需等连续 3 次）
    if rs and rs[-1].error_class == "tls_cert_expiring":
        ev = {}
        if rs[-1].evidence_json:
            try:
                ev = json.loads(rs[-1].evidence_json)
            except ValueError:
                ev = {}
        out.append(Firing(RULE_TLS_EXPIRING, {
            "started_at": rs[-1].ts,
            "tls_days_left": ev.get("tls_days_left"),
            "errors": [rs[-1].error],
            "samples": _evidence_tail([rs[-1]]),
        }))
    if policy and policy.page_slow_ms > 0:
        slow = float(policy.page_slow_ms)
        if _tail_all(rs, n, lambda r: r.ok and r.latency_ms is not None and r.latency_ms > slow):
            last = rs[-n:]
            out.append(Firing(RULE_PAGE_LATENCY, {
                "consecutive": n,
                "threshold_ms": policy.page_slow_ms,
                "started_at": last[0].ts,
                "latencies_ms": [r.latency_ms for r in last],
            }))
    return out


def evaluate_api(records: list[ProbeResult], now: float,
                 th: Thresholds = DEFAULTS,
                 policy: EvalPolicy | None = None,
                 check_id: str | None = None) -> list[Firing]:
    rs = sorted((r for r in records if r.mode == MODE_BUSINESS and r.ts <= now),
                key=lambda r: r.ts)
    out: list[Firing] = []

    # 可选：隔离测试账号 401/402 鉴权或额度异常，避免误报为线上服务宕机
    service_rs = rs
    if policy and policy.isolate_auth_quota:
        auth_n = min(2, max(1, th.api_consecutive_failures))
        if _tail_all(rs, auth_n, lambda r: r.error_class == "auth_or_quota"):
            last_auth = rs[-auth_n:]
            out.append(Firing(RULE_AUTH_QUOTA, {
                "consecutive": auth_n,
                "started_at": last_auth[0].ts,
                "errors": [r.error for r in last_auth],
                "samples": _evidence_tail(last_auth),
            }))
        service_rs = [r for r in rs if r.error_class != "auth_or_quota"]

    window = [r for r in service_rs if r.ts > now - th.api_window_s]
    total = len(window)
    ok = sum(1 for r in window if r.ok)
    n5xx = sum(1 for r in window if r.is_5xx)
    min_samples = policy.api_min_samples_for_ratio if policy else 0
    stats = {
        "window_s": th.api_window_s, "total": total, "success": ok, "http_5xx": n5xx,
        "samples": _evidence_tail([r for r in window if not r.ok] or window),
    }
    first_fail = next((r.ts for r in window if not r.ok), None)
    if first_fail is not None:
        stats["started_at"] = first_fail

    # 成功率 < P%  <=>  ok/total < P/100  <=>  ok*100 < P*total
    if total > 0 and total >= min_samples and ok * 100 < _pct(th.api_min_success_rate_pct) * total:
        out.append(Firing(RULE_API_RATE, {**stats,
                                          "min_success_rate_pct": th.api_min_success_rate_pct}))
    if _tail_all(service_rs, th.api_consecutive_failures, lambda r: not r.ok):
        last_fail = service_rs[-th.api_consecutive_failures:]
        out.append(Firing(RULE_API_CONSEC, {
            "consecutive": th.api_consecutive_failures,
            "started_at": last_fail[0].ts,
            "task_ids": [r.task_id for r in last_fail if r.task_id],
            "samples": _evidence_tail(last_fail),
        }))
    if _tail_all(service_rs, th.http5xx_consecutive, lambda r: r.is_5xx):
        last_5xx = service_rs[-th.http5xx_consecutive:]
        out.append(Firing(RULE_5XX_CONSEC, {
            "consecutive": th.http5xx_consecutive,
            "started_at": last_5xx[0].ts,
            "statuses": [r.status for r in last_5xx],
            "biz_codes": [r.biz_code for r in last_5xx],
            "task_ids": [r.task_id for r in last_5xx if r.task_id],
            "samples": _evidence_tail(last_5xx),
        }))
    # 5xx 占比 > R%  <=>  n5xx*100 > R*total
    if total > 0 and total >= min_samples and n5xx * 100 > _pct(th.http5xx_max_ratio_pct) * total:
        out.append(Firing(RULE_5XX_RATIO, {**stats, "max_ratio_pct": th.http5xx_max_ratio_pct}))

    # 慢响应异常（按同步 / 异步阈值区分）
    if policy:
        slow_ms = policy.async_slow_ms if check_id in ASYNC_CHECK_IDS else policy.api_slow_ms
        if slow_ms > 0:
            n = th.api_consecutive_failures
            if _tail_all(service_rs, n,
                         lambda r: r.ok and r.latency_ms is not None and r.latency_ms > float(slow_ms)):
                last_slow = service_rs[-n:]
                out.append(Firing(RULE_API_LATENCY, {
                    "consecutive": n,
                    "threshold_ms": slow_ms,
                    "started_at": last_slow[0].ts,
                    "latencies_ms": [r.latency_ms for r in last_slow],
                    "task_ids": [r.task_id for r in last_slow if r.task_id],
                }))
    return out


def evaluate_browser(records: list[ProbeResult], consecutive_n: int = 1,
                     slow_ms: int = 0) -> list[Firing]:
    """L3 浏览器渲染巡检判定（内部已自带失败单次重试，默认连续 1 次即告警并附现场截图/Console/资源证据）。"""
    n = max(1, int(consecutive_n))
    rs = sorted((r for r in records if r.mode == MODE_BROWSER), key=lambda r: r.ts)
    out: list[Firing] = []
    if _tail_all(rs, n, lambda r: not r.ok and r.error_class != "playwright_not_installed"):
        last = rs[-n:]
        ev = {}
        if last[-1].evidence_json:
            try:
                ev = json.loads(last[-1].evidence_json)
            except ValueError:
                ev = {}
        out.append(Firing(RULE_BROWSER_RENDER, {
            "consecutive": n,
            "started_at": last[0].ts,
            "error_class": last[-1].error_class,
            "errors": [r.error for r in last],
            "screenshot_file": ev.get("screenshot_file"),
            "screenshot_url": ev.get("screenshot_url"),
            "console_errors": ev.get("console_errors") or [],
            "page_errors": ev.get("page_errors") or [],
            "failed_assets": ev.get("failed_assets") or [],
            "samples": _evidence_tail(last),
        }))
    if slow_ms > 0 and _tail_all(rs, max(2, n),
                                 lambda r: r.ok and r.latency_ms is not None and r.latency_ms > float(slow_ms)):
        last_s = rs[-max(2, n):]
        out.append(Firing(RULE_PAGE_LATENCY, {
            "consecutive": len(last_s),
            "threshold_ms": slow_ms,
            "started_at": last_s[0].ts,
            "latencies_ms": [r.latency_ms for r in last_s],
        }))
    return out


def evaluate_project_check_with_watching(
    check_dict: dict,
    records: list[ProbeResult],
    now: float,
    proj_thresholds: dict,
) -> tuple[list[Firing], list[dict]]:
    """通用多项目检查项判定（支持批量采样成功率与 watching 观察态防抖）。

    返回 (confirmed_firings, watching_list)：
    - 对于配置了 batch_count > 1 的探针（如代理批量 20×5 @ 80%），按 confirm_rounds（默认 2 轮）防抖：
      首轮低于阈值进入 watching 观察态（不发告警），连续 confirm_rounds 轮低于阈值才升级为 firing；
    - 其余探针沿用原规则，若显式配置了 confirm_rounds >= 2 同样支持 watching 观察态计数。
    """
    ctype = check_dict.get("type")
    cfg = check_dict.get("config") or {}
    batch_count = int(cfg.get("batch_count", 1) or 1)
    confirm_rounds = max(1, int(cfg.get("confirm_rounds") or check_dict.get("confirm_rounds") or (2 if batch_count > 1 else 1)))

    # 批量采样模式（proxy_probe / api_request 且 batch_count > 1）
    if ctype in ("proxy_probe", "api_request") and batch_count > 1:
        rs = sorted((r for r in records if r.mode == MODE_BUSINESS), key=lambda r: r.ts)
        if not rs:
            return [], []
        isolate_auth = bool(proj_thresholds.get("isolate_auth_quota", True))
        # 鉴权/407 优先隔离
        if isolate_auth and rs[-1].error_class == "auth_or_quota":
            return [Firing(RULE_AUTH_QUOTA, {
                "consecutive": 1,
                "started_at": rs[-1].ts,
                "error_class": "auth_or_quota",
                "errors": [rs[-1].error],
                "samples": _evidence_tail([rs[-1]]),
            })], []
        # 统计尾部连续不达标轮次
        consec_fail = 0
        for r in reversed(rs):
            if not r.ok and (not isolate_auth or r.error_class != "auth_or_quota"):
                consec_fail += 1
            else:
                break
        if consec_fail == 0:
            return [], []
        tail = rs[-consec_fail:]
        ev = {}
        if tail[-1].evidence_json:
            try:
                ev = json.loads(tail[-1].evidence_json)
            except ValueError:
                ev = {}
        detail = {
            "consecutive": consec_fail,
            "confirm_rounds": confirm_rounds,
            "started_at": tail[0].ts,
            "batch_count": ev.get("batch_count", batch_count),
            "batch_ok": ev.get("batch_ok"),
            "batch_fail": ev.get("batch_fail"),
            "batch_success_rate_pct": ev.get("batch_success_rate_pct"),
            "min_success_rate_pct": ev.get("min_success_rate_pct", cfg.get("min_success_rate_pct", 80)),
            "errors": [r.error for r in tail],
            "samples": _evidence_tail(tail),
        }
        if consec_fail < confirm_rounds:
            return [], [{"rule": RULE_BATCH_SUCCESS_RATE, "state": "watching", **detail}]
        return [Firing(RULE_BATCH_SUCCESS_RATE, detail)], []

    # 常规检查项
    firings = _evaluate_standard_project_check(check_dict, records, now, proj_thresholds)
    return firings, []


def _evaluate_standard_project_check(check_dict: dict, records: list[ProbeResult], now: float,
                                     proj_thresholds: dict) -> list[Firing]:
    ctype = check_dict.get("type")
    th = Thresholds(
        page_interval_s=int(check_dict.get("interval_s", 120)),
        page_consecutive_failures=int(proj_thresholds.get("consecutive_failures", 3)),
        api_window_s=int(proj_thresholds.get("api_window_s", 300)),
        api_min_success_rate_pct=proj_thresholds.get("api_min_success_rate_pct", 80),
        api_consecutive_failures=int(proj_thresholds.get("consecutive_failures", 3)),
        http5xx_consecutive=int(proj_thresholds.get("http5xx_consecutive", 3)),
        http5xx_max_ratio_pct=proj_thresholds.get("http5xx_max_ratio_pct", 1),
    )
    slow_ms = int(check_dict.get("slow_ms", 0) or 0)
    ep = EvalPolicy(
        api_min_samples_for_ratio=int(proj_thresholds.get("api_min_samples_for_ratio", 5)),
        page_slow_ms=slow_ms if ctype == "http_ping" else 0,
        api_slow_ms=slow_ms if ctype in ("api_request", "metric_ingest", "proxy_probe") else 0,
        async_slow_ms=slow_ms if ctype == "api_async" else 0,
        resolve_after_ok=int(proj_thresholds.get("resolve_after_ok", 2)),
        isolate_auth_quota=bool(proj_thresholds.get("isolate_auth_quota", True)),
    )
    if ctype == "http_ping":
        return evaluate_page(records, th, policy=ep)
    if ctype == "sitemap_audit":
        rs = sorted((r for r in records if r.mode == MODE_PAGE), key=lambda r: r.ts)
        if rs and not rs[-1].ok:
            ev = {}
            if rs[-1].evidence_json:
                try:
                    ev = json.loads(rs[-1].evidence_json)
                except ValueError:
                    ev = {}
            return [Firing(RULE_PAGE_CONSEC, {
                "consecutive": 1,
                "started_at": rs[-1].ts,
                "statuses": [rs[-1].status],
                "errors": [rs[-1].error],
                "failed_samples": ev.get("failed_samples") or [],
                "checked": ev.get("checked"),
                "failed_count": ev.get("failed_count"),
                "samples": _evidence_tail([rs[-1]]),
            })]
        return []
    if ctype == "browser_render":
        return evaluate_browser(
            records,
            consecutive_n=int(proj_thresholds.get("browser_consecutive_failures", 1)),
            slow_ms=slow_ms,
        )
    cid = check_dict["id"]
    if ctype == "api_async":
        ep = EvalPolicy(
            api_min_samples_for_ratio=ep.api_min_samples_for_ratio,
            page_slow_ms=0, api_slow_ms=slow_ms, async_slow_ms=slow_ms,
            resolve_after_ok=ep.resolve_after_ok, isolate_auth_quota=ep.isolate_auth_quota,
        )
    return evaluate_api(records, now, th, policy=ep, check_id=cid)


def evaluate_project_check(check_dict: dict, records: list[ProbeResult], now: float,
                           proj_thresholds: dict) -> list[Firing]:
    """通用多项目检查项判定入口（统一处理 L1 / L2 / L3 / L0 及批量采样）。"""
    firings, _ = evaluate_project_check_with_watching(check_dict, records, now, proj_thresholds)
    return firings


def evaluate(check: Check, records: list[ProbeResult], now: float,
             th: Thresholds = DEFAULTS,
             policy: EvalPolicy | None = None) -> list[Firing]:
    if check.kind == PAGE:
        return evaluate_page(records, th, policy=policy)
    if check.kind == API:
        return evaluate_api(records, now, th, policy=policy, check_id=check.id)
    raise ValueError(check.kind)
