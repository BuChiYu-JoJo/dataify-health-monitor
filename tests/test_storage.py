"""SQLite WAL 账本、14 天滚动裁剪与 Asia/Shanghai 自然日预算闸门测试。"""

from __future__ import annotations

import datetime

from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, MODE_PAGE, SUCCESS, Ledger, ProbeResult
from dataify_monitor.storage import (SHANGHAI_TZ, BudgetGuard, SqliteLedger, open_ledger,
                                     read_budget_readonly, shanghai_day)


def test_sqlite_ledger_crud_window_and_prune(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    led = SqliteLedger(db_path)
    try:
        base = 1_750_000_000.0
        old_rec = ProbeResult("api.serp.request", "api", MODE_BUSINESS, base - 15 * 86400,
                              SUCCESS, status=200, biz_code=200, latency_ms=320.5,
                              error_class="ok", result_count=10, estimated_cost=0.01)
        new_rec = ProbeResult("api.serp.request", "api", MODE_BUSINESS, base - 30,
                              FAILURE, status=200, biz_code=504, latency_ms=1500.0,
                              error="upstream timeout", error_class="biz_5xx",
                              response_head='{"code":504}', task_id="tid-123")
        page_rec = ProbeResult("page.www.home", "page", MODE_PAGE, base - 10,
                               SUCCESS, status=200, latency_ms=120.0, error_class="ok")
        led.extend([old_rec, new_rec, page_rec])

        got = led.for_check("api.serp.request", (MODE_BUSINESS,))
        assert len(got) == 2
        assert got[1].is_5xx is True
        assert got[1].task_id == "tid-123"
        assert got[1].error_class == "biz_5xx"

        win = led.recent_window(base - 60, base)
        assert [r.check_id for r in win] == ["api.serp.request", "page.www.home"]

        deleted = led.prune(retention_days=14, now=base)
        assert deleted == 1
        assert len(led.all()) == 2
    finally:
        led.close()


def test_open_ledger_dispatches_by_extension(tmp_path):
    s = open_ledger(str(tmp_path / "a.sqlite"))
    j = open_ledger(str(tmp_path / "a.jsonl"))
    try:
        assert isinstance(s, SqliteLedger)
        assert isinstance(j, Ledger)
    finally:
        s.close()


def test_budget_guard_cap_and_shanghai_day_rollover(tmp_path):
    db_path = str(tmp_path / "b.sqlite")
    # 2026-12-01 23:59:00 CST 与 2026-12-02 00:01:00 CST 跨自然日
    t_before = datetime.datetime(2026, 12, 1, 23, 59, 0, tzinfo=SHANGHAI_TZ).timestamp()
    t_after = datetime.datetime(2026, 12, 2, 0, 1, 0, tzinfo=SHANGHAI_TZ).timestamp()
    assert shanghai_day(t_before) == "2026-12-01"
    assert shanghai_day(t_after) == "2026-12-02"

    # 库不存在时只读查看不建库
    ro0 = read_budget_readonly(db_path, 5.0, now=t_before)
    assert ro0["spent_points"] == 0.0 and not (tmp_path / "b.sqlite").exists()

    g = BudgetGuard(db_path)
    try:
        ok, _ = g.can_spend(0.04, 0.05, now=t_before)
        assert ok is True
        g.record(0.04, now=t_before)

        # 再花 0.02 超 0.05 上限 -> 拒绝；免费 0.0 仍允许
        ok2, st2 = g.can_spend(0.02, 0.05, now=t_before)
        assert ok2 is False and st2["spent_points"] == 0.04
        ok_free, _ = g.can_spend(0.0, 0.05, now=t_before)
        assert ok_free is True

        # daily_limit=0 时禁止所有付费项
        assert g.can_spend(0.008, 0.0, now=t_before)[0] is False

        # 跨自然日后自动归零
        ok_next, st_next = g.can_spend(0.04, 0.05, now=t_after)
        assert ok_next is True and st_next["spent_points"] == 0.0
    finally:
        g.close()

    ro = read_budget_readonly(db_path, 0.05, now=t_before)
    assert ro["spent_points"] == 0.04 and ro["remaining_points"] == 0.01
