"""告警引擎 + 通知：1 分钟节奏用 FakeClock 推进；未配置通道绝不标记已送达。"""

import logging

from conftest import T0, rec
from dataify_monitor.catalog import API, PAGE, Check
from dataify_monitor.engine import AlertEngine
from dataify_monitor.evaluator import PAGE_INTERVAL_S, RULE_API_RATE, RULE_PAGE_CONSEC
from dataify_monitor.ledger import Ledger
from dataify_monitor.notify import (STATUS_LOGGED_ONLY, STATUS_SEND_FAILED, STATUS_SENT,
                                    STATUS_UNSENT_NO_CHANNEL, Alert, LogSink, OutboxSink)

PAGE_CHECK = Check(id="page.t", kind=PAGE, line="t", name="t", url="https://x/", live="page_get")
API_CHECK = Check(id="api.t", kind=API, line="t", name="t", url=None)


def test_page_alert_fires_at_third_minute_and_resolves(clock, tmp_path):
    ledger = Ledger(str(tmp_path / "ledger.jsonl"))
    outbox = OutboxSink(str(tmp_path / "outbox.sqlite"))
    engine = AlertEngine([LogSink(), outbox], clock, state_path=str(tmp_path / "state.json"))
    timeline = []
    for ok in [True, False, False, False, False, True]:
        ledger.append(rec("page", clock.now(), ok, 200 if ok else None, check_id=PAGE_CHECK.id))
        emitted = engine.run([PAGE_CHECK], ledger)
        timeline.append([(a.event, a.rule) for a, _ in emitted])
        clock.advance(PAGE_INTERVAL_S)
    assert timeline == [[], [], [], [("firing", RULE_PAGE_CONSEC)], [],
                        [("resolved", RULE_PAGE_CONSEC)]]
    rows = outbox.rows()
    assert [r["event"] for r in rows] == ["firing", "resolved"]
    # 第一次失败在 T0+60，告警在 T0+180：约 3 分钟
    assert rows[0]["created_at"] == T0 + 180
    assert all(r["status"] == STATUS_UNSENT_NO_CHANNEL for r in rows)
    assert all(r["delivered_at"] is None and r["channel"] is None for r in rows)
    # 账本可从文件重放
    assert len(Ledger(str(tmp_path / "ledger.jsonl")).all()) == 6


def test_engine_state_persists_no_duplicate_firing(clock, tmp_path):
    state = str(tmp_path / "state.json")
    ledger = Ledger()
    for i in range(3):
        ledger.append(rec("page", T0 + 60 * i, False, None, check_id=PAGE_CHECK.id))
    clock.t = T0 + 120
    out1 = OutboxSink()
    assert len(AlertEngine([out1], clock, state).run([PAGE_CHECK], ledger)) == 1
    out2 = OutboxSink()
    assert AlertEngine([out2], clock, state).run([PAGE_CHECK], ledger) == []
    assert out2.rows() == []


def test_api_engine_uses_window_and_not_reachability(clock):
    ledger = Ledger()
    for i in range(10):  # 无凭证可达性失败不应触发任何业务告警
        ledger.append(rec("api", T0 + i, False, 503, check_id=API_CHECK.id, mode="reachability"))
    clock.t = T0 + 10
    assert AlertEngine([OutboxSink()], clock).run([API_CHECK], ledger) == []
    for i, ok in enumerate([True, False, True, False, True]):  # 60%
        ledger.append(rec("api", T0 + 20 + i, ok, 200 if ok else 429, check_id=API_CHECK.id))
    clock.t = T0 + 30
    engine = AlertEngine([OutboxSink()], clock)
    emitted = engine.run([API_CHECK], ledger)
    assert [(a.rule, a.event) for a, _ in emitted] == [(RULE_API_RATE, "firing")]
    # 时间推进 5 分钟以上，窗口内无数据 -> 成功率规则解除
    clock.advance(400)
    emitted = engine.run([API_CHECK], ledger)
    assert [(a.rule, a.event) for a, _ in emitted] == [(RULE_API_RATE, "resolved")]


def test_outbox_without_channel_never_marks_sent(tmp_path):
    ob = OutboxSink(str(tmp_path / "o.sqlite"))
    a = Alert("c", "page", RULE_PAGE_CONSEC, "firing", T0, "https://x/")
    assert ob.emit(a) == STATUS_UNSENT_NO_CHANNEL
    assert ob.emit(a) == STATUS_UNSENT_NO_CHANNEL
    rows = ob.rows()
    assert len(rows) == 2
    for r in rows:
        assert r["status"] != STATUS_SENT
        assert r["delivered_at"] is None
        assert r["channel"] is None


def test_outbox_channel_failure_is_not_sent():
    class Boom:
        name = "fake-test-channel"

        def send(self, payload):
            raise RuntimeError("down")

    class Falsy:
        name = "fake-test-channel-2"

        def send(self, payload):
            return None  # 非 True 一律不算送达

    a = Alert("c", "api", RULE_API_RATE, "firing", T0)
    for ch in (Boom(), Falsy()):
        ob = OutboxSink(channel=ch)
        assert ob.emit(a) == STATUS_SEND_FAILED
        assert ob.rows()[0]["delivered_at"] is None


def test_outbox_sent_only_when_channel_confirms():
    # 测试专用假通道（内存），证明「sent」只有在通道明确返回 True 时才出现
    sent = []

    class MemChannel:
        name = "in-memory-test-only"

        def send(self, payload):
            sent.append(payload)
            return True

    ob = OutboxSink(channel=MemChannel())
    assert ob.emit(Alert("c", "api", RULE_API_RATE, "firing", T0)) == STATUS_SENT
    row = ob.rows()[0]
    assert row["delivered_at"] == T0 and row["channel"] == "in-memory-test-only"
    assert len(sent) == 1


def test_log_sink_is_logged_only_not_delivered(caplog):
    with caplog.at_level(logging.WARNING):
        st = LogSink().emit(Alert("c", "page", RULE_PAGE_CONSEC, "firing", T0))
    assert st == STATUS_LOGGED_ONLY
    assert "ALERT firing c" in caplog.text


def test_no_real_channel_implementations_shipped():
    import dataify_monitor.notify as n
    src = open(n.__file__, encoding="utf-8").read().lower()
    for word in ("http://", "https://", "urlopen", "smtplib", "webhook_url", "requests."):
        assert word not in src
