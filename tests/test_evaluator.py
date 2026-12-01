"""阈值判定器：夹具场景 + 每条必测分支的显式测试（全部使用注入时钟，不等 wall-clock）。"""

import pytest

from conftest import T0, expand, load_scenarios, rec
from dataify_monitor.catalog import API, PAGE, Check
from dataify_monitor.evaluator import (API_WINDOW_S, RULE_5XX_CONSEC, RULE_5XX_RATIO,
                                       RULE_API_CONSEC, RULE_API_RATE, RULE_PAGE_CONSEC,
                                       evaluate, evaluate_api, evaluate_page)
from dataify_monitor.ledger import MODE_REACHABILITY

PAGE_CHECK = Check(id="p", kind=PAGE, line="t", name="t", url="https://x/", live="page_get")
API_CHECK = Check(id="a", kind=API, line="t", name="t", url=None)


def rules(firings):
    return sorted(f.rule for f in firings)


@pytest.mark.parametrize("sc", load_scenarios(), ids=lambda s: s["name"])
def test_fixture_scenarios(sc):
    records = expand(sc["kind"], sc["segments"])
    now = T0 + sc["now"] if "now" in sc else records[-1].ts
    check = PAGE_CHECK if sc["kind"] == "page" else API_CHECK
    assert rules(evaluate(check, records, now)) == sorted(sc["expect"])


# ---------- 页面类 ----------

def test_page_two_failures_no_alert_third_alerts(clock):
    rs = []
    for i in range(3):
        rs.append(rec("page", clock.now(), False, None))
        fired = rules(evaluate_page(rs))
        if i < 2:
            assert fired == [], f"不应在第 {i + 1} 次失败告警"
        else:
            assert fired == [RULE_PAGE_CONSEC]
        clock.advance(60)


def test_page_success_breaks_consecutive(clock):
    seq = [False, False, True, False, False]
    rs = [rec("page", T0 + 60 * i, ok, None if ok is False else 200) for i, ok in enumerate(seq)]
    assert evaluate_page(rs) == []
    rs.append(rec("page", T0 + 300, False, 500))
    assert rules(evaluate_page(rs)) == [RULE_PAGE_CONSEC]


def test_page_high_failure_ratio_no_percentage_alert():
    # 5 分钟内 10 条里 8 条失败（且全是 5xx），但没有连续 3 次
    seq = [False, False, True, False, False, True, False, False, True, False]
    rs = [rec("page", T0 + 30 * i, ok, 200 if ok else 503) for i, ok in enumerate(seq)]
    assert evaluate(PAGE_CHECK, rs, T0 + 300) == []


def test_5xx_ratio_rule_not_applied_to_pages():
    # 页面：100 条中 50 条 5xx（远超 1%），交替出现无连续 3 次 -> 不告警；
    # 同样数据若是接口类，5xx 占比规则必须触发。
    rs_page = [rec("page", T0 + i, i % 2 == 0, 200 if i % 2 == 0 else 500) for i in range(100)]
    assert evaluate(PAGE_CHECK, rs_page, T0 + 99) == []
    rs_api = [rec("api", r.ts, r.ok, r.status) for r in rs_page]
    fired = rules(evaluate(API_CHECK, rs_api, T0 + 99))
    assert RULE_5XX_RATIO in fired
    assert RULE_5XX_RATIO not in rules(evaluate(PAGE_CHECK, rs_page, T0 + 99))


def test_page_5xx_counts_only_as_consecutive_failure():
    rs = [rec("page", T0 + 60 * i, False, 502) for i in range(3)]
    assert rules(evaluate(PAGE_CHECK, rs, T0 + 120)) == [RULE_PAGE_CONSEC]


# ---------- 接口类 ----------

def _api_series(n_ok, n_fail_spread, now=T0 + 290):
    """在窗口内均匀铺开：失败（非 5xx）彼此不相邻。"""
    rs, t = [], T0
    fails = n_fail_spread
    for i in range(n_ok + n_fail_spread):
        ok = not (fails and i % 3 == 1)
        if not ok:
            fails -= 1
        rs.append(rec("api", t, ok, 200 if ok else 429))
        t += 10
    return rs


def test_api_success_rate_below_80_alerts():
    rs = _api_series(7, 3)  # 70%
    fired = rules(evaluate_api(rs, rs[-1].ts))
    assert fired == [RULE_API_RATE]


def test_api_success_rate_at_or_above_80_no_rate_alert():
    rs = _api_series(8, 2)  # 恰好 80%
    assert evaluate_api(rs, rs[-1].ts) == []
    rs = _api_series(9, 1)  # 90%
    assert evaluate_api(rs, rs[-1].ts) == []


def test_api_high_rate_but_three_consecutive_failures_alerts():
    rs = [rec("api", T0 + 10 * i, True, 200) for i in range(27)]
    rs += [rec("api", T0 + 270 + 10 * i, False, None) for i in range(3)]  # 90% 成功
    fired = rules(evaluate_api(rs, rs[-1].ts))
    assert RULE_API_RATE not in fired
    assert fired == [RULE_API_CONSEC]
    # 只有 2 次连续失败则不告警
    assert evaluate_api(rs[:-1], rs[-2].ts) == []


def test_api_window_boundary_is_open_at_now_minus_300():
    # ts == now-300 的记录不在窗口内
    now = T0 + 1000
    rs = [rec("api", now - API_WINDOW_S, False, 429), rec("api", now - 10, True, 200)]
    assert evaluate_api(rs, now) == []
    rs = [rec("api", now - API_WINDOW_S + 1, False, 429), rec("api", now - 10, True, 200)]
    assert rules(evaluate_api(rs, now)) == [RULE_API_RATE]  # 1/2 = 50%


def test_api_future_records_ignored():
    now = T0 + 100
    rs = [rec("api", T0, True, 200), rec("api", now + 5, False, 500)]
    assert evaluate_api(rs, now) == []


# ---------- HTTP 5xx（接口类） ----------

def test_5xx_three_consecutive_alerts_even_when_ratio_le_1pct():
    rs = [rec("api", T0 + i, True, 200) for i in range(297)]
    rs += [rec("api", T0 + 297 + i, False, 503) for i in range(3)]  # 3/300 = 1%
    fired = rules(evaluate_api(rs, rs[-1].ts))
    assert RULE_5XX_CONSEC in fired
    assert RULE_5XX_RATIO not in fired
    # 两次连续 5xx 不触发连续规则
    rs2 = rs[:-1] + [rec("api", T0 + 299, True, 200)]
    assert RULE_5XX_CONSEC not in rules(evaluate_api(rs2, T0 + 299))


def test_5xx_ratio_above_1pct_alerts_without_consecutive():
    rs = [rec("api", T0 + 2 * i, True, 200) for i in range(100)]
    rs[10] = rec("api", rs[10].ts, False, 500)
    rs[50] = rec("api", rs[50].ts, False, 504)  # 2/100 = 2%
    fired = rules(evaluate_api(rs, rs[-1].ts))
    assert fired == [RULE_5XX_RATIO]


def test_5xx_ratio_exactly_1pct_does_not_alert():
    rs = [rec("api", T0 + 2 * i, True, 200) for i in range(100)]
    rs[10] = rec("api", rs[10].ts, False, 500)
    assert evaluate_api(rs, rs[-1].ts) == []


def test_5xx_conditions_are_or_not_and():
    # 只满足连续 -> 触发；只满足占比 -> 触发；两者都满足 -> 两条都触发
    only_consec = [rec("api", T0 + i, True, 200) for i in range(297)] + \
                  [rec("api", T0 + 297 + i, False, 500) for i in range(3)]
    only_ratio = [rec("api", T0 + i, i not in (5, 50), 200 if i not in (5, 50) else 500)
                  for i in range(100)]
    both = [rec("api", T0 + i, True, 200) for i in range(7)] + \
           [rec("api", T0 + 7 + i, False, 502) for i in range(3)]
    assert RULE_5XX_CONSEC in rules(evaluate_api(only_consec, T0 + 299))
    assert rules(evaluate_api(only_ratio, T0 + 99)) == [RULE_5XX_RATIO]
    fired = rules(evaluate_api(both, T0 + 9))
    assert RULE_5XX_CONSEC in fired and RULE_5XX_RATIO in fired


def test_reachability_records_never_feed_business_rules():
    rs = [rec("api", T0 + i, False, 503, mode=MODE_REACHABILITY) for i in range(10)]
    assert evaluate_api(rs, T0 + 10) == []
