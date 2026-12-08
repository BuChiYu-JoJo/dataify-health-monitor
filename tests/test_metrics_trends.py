"""时序趋势聚合、30 次心跳条、告警分页与 SQLite/截图 TTL 自动清理测试。"""

from __future__ import annotations

import os
import time

from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, MODE_PAGE, SUCCESS, ProbeResult
from dataify_monitor.metrics import compute_check_heartbeats, compute_project_trends, query_alerts_history
from dataify_monitor.notify import Alert, OutboxSink
from dataify_monitor.storage import BudgetGuard, SqliteLedger, cleanup_expired_data


def test_trends_and_heartbeats_aggregation(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    now = 1_764_750_000.0  # 固定时间戳，确保桶对齐稳定
    led = SqliteLedger(db_path)
    try:
        guard = BudgetGuard(led.db)
        # 写入 24h 内的成功与失败样本
        samples = [
            ProbeResult("l1.home", "page", MODE_PAGE, now - 7200, SUCCESS, status=200, latency_ms=100.0, project_id="demo"),
            ProbeResult("l1.home", "page", MODE_PAGE, now - 7100, SUCCESS, status=200, latency_ms=200.0, project_id="demo"),
            ProbeResult("l1.home", "page", MODE_PAGE, now - 3600, FAILURE, status=502, latency_ms=500.0, error_class="http_5xx", project_id="demo"),
            ProbeResult("l2.api", "api", MODE_BUSINESS, now - 1800, SUCCESS, status=200, latency_ms=300.0, estimated_cost=0.05, project_id="demo"),
            # 另一项目数据不应混入 demo
            ProbeResult("l1.home", "page", MODE_PAGE, now - 1800, FAILURE, status=500, latency_ms=999.0, project_id="other"),
        ]
        led.extend(samples)
        guard.record(0.05, now=now, project_id="demo")
    finally:
        led.close()

    tr = compute_project_trends(db_path, "demo", range_key="24h", now=now)
    assert tr["summary"]["total_runs"] == 4
    assert tr["summary"]["success_runs"] == 3
    assert tr["summary"]["failure_runs"] == 1
    assert tr["summary"]["availability_pct"] == 75.0
    assert tr["summary"]["avg_latency_ms"] == 275.0
    assert len(tr["buckets"]) == 24
    assert len(tr["daily_spend"]) == 14
    assert tr["daily_spend"][-1]["spent_points"] == 0.05

    hb = compute_check_heartbeats(db_path, "demo", check_ids=["l1.home", "l2.api", "l1.empty"], now=now)
    assert len(hb["l1.home"]["bars"]) == 3
    assert [b["outcome"] for b in hb["l1.home"]["bars"]] == ["success", "success", "failure"]
    assert hb["l1.home"]["sla_24h_pct"] == 66.67
    assert hb["l2.api"]["sla_24h_pct"] == 100.0
    assert hb["l1.empty"]["bars"] == [] and hb["l1.empty"]["sla_24h_pct"] is None


def test_alerts_history_pagination_and_search(tmp_path):
    outbox = str(tmp_path / "outbox.sqlite")
    sink = OutboxSink(outbox)
    try:
        sink.emit(Alert("l1.home", "page", "page_consecutive_failures", "firing", 100.0,
                        "https://example.com/", {"project_id": "demo", "name": "官网首页", "line": "官网"}))
        sink.emit(Alert("l1.home", "page", "page_consecutive_failures", "resolved", 200.0,
                        "https://example.com/", {"project_id": "demo", "name": "官网首页", "line": "官网"}))
        sink.emit(Alert("l2.serp", "api", "api_success_rate", "firing", 300.0,
                        "https://api.example.com/", {"project_id": "demo", "name": "Google SERP", "line": "SERP"}))
        sink.emit(Alert("l1.other", "page", "page_consecutive_failures", "firing", 400.0,
                        "https://other.example.com/", {"project_id": "other", "name": "其他项目", "line": "其他"}))
    finally:
        sink.close()

    h_all = query_alerts_history(outbox, project_id="demo", limit=2, offset=0)
    assert h_all["total"] == 3 and len(h_all["items"]) == 2
    assert h_all["items"][0]["check_id"] == "l2.serp"

    h_p2 = query_alerts_history(outbox, project_id="demo", limit=2, offset=2)
    assert h_p2["total"] == 3 and len(h_p2["items"]) == 1

    h_firing = query_alerts_history(outbox, project_id="demo", event="firing")
    assert h_firing["total"] == 2

    h_kw = query_alerts_history(outbox, project_id="demo", q="SERP")
    assert h_kw["total"] == 1 and h_kw["items"][0]["check_id"] == "l2.serp"


def test_ttl_cleanup_prunes_old_records_and_screenshots(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    outbox = str(tmp_path / "outbox.sqlite")
    sdir = tmp_path / "screenshots" / "demo"
    sdir.mkdir(parents=True)

    now = time.time()
    old_ts = now - 45 * 86400.0
    fresh_ts = now - 2 * 86400.0

    led = SqliteLedger(db_path)
    try:
        led.extend([
            ProbeResult("c1", "page", MODE_PAGE, old_ts, SUCCESS, status=200, project_id="demo"),
            ProbeResult("c1", "page", MODE_PAGE, fresh_ts, SUCCESS, status=200, project_id="demo"),
        ])
    finally:
        led.close()

    sink = OutboxSink(outbox)
    try:
        sink.emit(Alert("c1", "page", "r1", "firing", now - 90 * 86400.0))
        sink.emit(Alert("c1", "page", "r1", "resolved", fresh_ts))
    finally:
        sink.close()

    old_png = sdir / "old_fail.png"
    fresh_png = sdir / "fresh_fail.png"
    old_png.write_bytes(b"\x89PNG\r\n")
    fresh_png.write_bytes(b"\x89PNG\r\n")
    os.utime(old_png, (now - 20 * 86400.0, now - 20 * 86400.0))

    stats = cleanup_expired_data(
        db_path=db_path,
        outbox_path=outbox,
        screenshot_dir=str(tmp_path / "screenshots"),
        retention_days=30,
        outbox_days=60,
        screenshot_days=14,
        now=now,
    )
    assert stats["probe_results_deleted"] == 1
    assert stats["outbox_deleted"] == 1
    assert stats["screenshots_deleted"] == 1
    assert not old_png.exists() and fresh_png.exists()
