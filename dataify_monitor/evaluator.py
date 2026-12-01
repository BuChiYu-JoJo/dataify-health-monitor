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

from .catalog import API, PAGE, Check
from .ledger import MODE_BUSINESS, MODE_PAGE, ProbeResult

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


def evaluate_page(records: list[ProbeResult], th: Thresholds = DEFAULTS) -> list[Firing]:
    n = th.page_consecutive_failures
    rs = sorted((r for r in records if r.mode == MODE_PAGE), key=lambda r: r.ts)
    if _tail_all(rs, n, lambda r: not r.ok):
        last = rs[-n:]
        return [Firing(RULE_PAGE_CONSEC, {
            "consecutive": n,
            "statuses": [r.status for r in last],
            "errors": [r.error for r in last],
        })]
    return []


def evaluate_api(records: list[ProbeResult], now: float,
                 th: Thresholds = DEFAULTS) -> list[Firing]:
    rs = sorted((r for r in records if r.mode == MODE_BUSINESS and r.ts <= now),
                key=lambda r: r.ts)
    window = [r for r in rs if r.ts > now - th.api_window_s]
    total = len(window)
    ok = sum(1 for r in window if r.ok)
    n5xx = sum(1 for r in window if r.is_5xx)
    stats = {"window_s": th.api_window_s, "total": total, "success": ok, "http_5xx": n5xx}
    out: list[Firing] = []
    # 成功率 < P%  <=>  ok/total < P/100  <=>  ok*100 < P*total
    if total > 0 and ok * 100 < _pct(th.api_min_success_rate_pct) * total:
        out.append(Firing(RULE_API_RATE, {**stats,
                                          "min_success_rate_pct": th.api_min_success_rate_pct}))
    if _tail_all(rs, th.api_consecutive_failures, lambda r: not r.ok):
        out.append(Firing(RULE_API_CONSEC, {"consecutive": th.api_consecutive_failures}))
    if _tail_all(rs, th.http5xx_consecutive, lambda r: r.is_5xx):
        out.append(Firing(RULE_5XX_CONSEC, {
            "consecutive": th.http5xx_consecutive,
            "statuses": [r.status for r in rs[-th.http5xx_consecutive:]]}))
    # 5xx 占比 > R%  <=>  n5xx*100 > R*total
    if total > 0 and n5xx * 100 > _pct(th.http5xx_max_ratio_pct) * total:
        out.append(Firing(RULE_5XX_RATIO, {**stats, "max_ratio_pct": th.http5xx_max_ratio_pct}))
    return out


def evaluate(check: Check, records: list[ProbeResult], now: float,
             th: Thresholds = DEFAULTS) -> list[Firing]:
    if check.kind == PAGE:
        return evaluate_page(records, th)
    if check.kind == API:
        return evaluate_api(records, now, th)
    raise ValueError(check.kind)
