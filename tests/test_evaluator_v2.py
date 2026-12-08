"""v0.2 判定器与告警引擎增强：业务层 5xx、小样本保护、慢响应、账号隔离、恢复防抖与 ingest。"""

from __future__ import annotations

import json

from conftest import T0
from dataify_monitor import cli
from dataify_monitor.catalog import API, PAGE, Check
from dataify_monitor.engine import AlertEngine
from dataify_monitor.evaluator import (RULE_5XX_CONSEC, RULE_5XX_RATIO, RULE_API_CONSEC,
                                       RULE_API_LATENCY, RULE_API_RATE, RULE_AUTH_QUOTA,
                                       RULE_PAGE_CONSEC, RULE_PAGE_LATENCY, evaluate)
from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, MODE_PAGE, SUCCESS, FakeClock, Ledger, ProbeResult
from dataify_monitor.notify import OutboxSink
from dataify_monitor.policy import EvalPolicy

PAGE_CHECK = Check(id="page.www.home", kind=PAGE, line="官网", name="首页",
                   url="https://www.dataify.com/", live="page_get")
API_CHECK = Check(id="api.serp.request", kind=API, line="SERP API", name="request",
                  url="https://scraperapi.dataify.com/request")
ASYNC_CHECK = Check(id="api.scraping.builder", kind=API, line="网页采集 API", name="builder",
                    url="https://scraperapi.dataify.com/builder")


def _rules(fs):
    return sorted(f.rule for f in fs)


def test_business_biz_code_504_on_http200_counts_as_5xx():
    rs = [
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 10 * i, FAILURE,
                    status=200, biz_code=504, error_class="biz_5xx")
        for i in range(3)
    ]
    fired = _rules(evaluate(API_CHECK, rs, T0 + 20))
    assert RULE_5XX_CONSEC in fired and RULE_5XX_RATIO in fired

    # 页面类不把 biz_code=504 当 5xx 占比
    rs_page = [
        ProbeResult(PAGE_CHECK.id, PAGE, MODE_PAGE, T0 + 10 * i, SUCCESS,
                    status=200, biz_code=504)
        for i in range(3)
    ]
    assert evaluate(PAGE_CHECK, rs_page, T0 + 20) == []


def test_min_samples_guards_small_sample_ratio_false_positive():
    pol = EvalPolicy(api_min_samples_for_ratio=5)
    # 4 条样本中偶发 1 条 502（25%）：不足 5 条样本，不触发 5xx 占比和成功率规则
    rs = [
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 10, SUCCESS, status=200, biz_code=200),
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 20, FAILURE, status=502),
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 30, SUCCESS, status=200, biz_code=200),
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 40, SUCCESS, status=200, biz_code=200),
    ]
    assert evaluate(API_CHECK, rs, T0 + 45, policy=pol) == []

    # 凑满 5 条（1/5 = 20% 5xx > 1%）-> 触发 5xx 占比规则
    rs.append(ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 42, SUCCESS, status=200, biz_code=200))
    assert _rules(evaluate(API_CHECK, rs, T0 + 45, policy=pol)) == [RULE_5XX_RATIO]


def test_latency_and_async_latency_rules():
    pol = EvalPolicy(page_slow_ms=3000, api_slow_ms=10000, async_slow_ms=90000)
    page_slow = [
        ProbeResult(PAGE_CHECK.id, PAGE, MODE_PAGE, T0 + 60 * i, SUCCESS, status=200, latency_ms=4200.0)
        for i in range(3)
    ]
    assert _rules(evaluate(PAGE_CHECK, page_slow, T0 + 120, policy=pol)) == [RULE_PAGE_LATENCY]

    # 异步采集 50s 不超 async_slow_ms(90s)，不告警；100s 连续 3 次则告警
    async_ok = [
        ProbeResult(ASYNC_CHECK.id, API, MODE_BUSINESS, T0 + 60 * i, SUCCESS,
                    status=200, biz_code=200, latency_ms=50000.0, task_id=f"t{i}")
        for i in range(3)
    ]
    assert evaluate(ASYNC_CHECK, async_ok, T0 + 120, policy=pol) == []
    async_slow = [
        ProbeResult(ASYNC_CHECK.id, API, MODE_BUSINESS, T0 + 60 * i, SUCCESS,
                    status=200, biz_code=200, latency_ms=100000.0, task_id=f"t{i}")
        for i in range(3)
    ]
    assert _rules(evaluate(ASYNC_CHECK, async_slow, T0 + 120, policy=pol)) == [RULE_API_LATENCY]


def test_auth_or_quota_isolated_from_service_failures():
    pol = EvalPolicy(isolate_auth_quota=True)
    rs = [
        ProbeResult(API_CHECK.id, API, MODE_BUSINESS, T0 + 10 * i, FAILURE,
                    status=401, biz_code=401, error="余额不足", error_class="auth_or_quota")
        for i in range(3)
    ]
    fired = _rules(evaluate(API_CHECK, rs, T0 + 30, policy=pol))
    assert fired == [RULE_AUTH_QUOTA]
    assert RULE_API_CONSEC not in fired and RULE_API_RATE not in fired


def test_engine_resolve_debounce_requires_two_consecutive_ok(tmp_path):
    clock = FakeClock(T0)
    led = Ledger()
    out = OutboxSink()
    eng = AlertEngine([out], clock, state_path=str(tmp_path / "st.json"),
                      eval_policy=EvalPolicy(resolve_after_ok=2))
    # 3 次失败触发 firing
    for _ in range(3):
        led.append(ProbeResult(PAGE_CHECK.id, PAGE, MODE_PAGE, clock.now(), FAILURE, status=503))
        emitted = eng.run([PAGE_CHECK], led)
        clock.advance(60)
    assert [(a.event, a.rule) for a, _ in emitted] == [("firing", RULE_PAGE_CONSEC)]

    # 第 1 次成功：防抖拦截，暂不发 resolved
    led.append(ProbeResult(PAGE_CHECK.id, PAGE, MODE_PAGE, clock.now(), SUCCESS, status=200))
    assert eng.run([PAGE_CHECK], led) == []
    clock.advance(60)

    # 第 2 次连续成功：发出 resolved
    led.append(ProbeResult(PAGE_CHECK.id, PAGE, MODE_PAGE, clock.now(), SUCCESS, status=200))
    emitted2 = eng.run([PAGE_CHECK], led)
    assert [(a.event, a.rule) for a, _ in emitted2] == [("resolved", RULE_PAGE_CONSEC)]


def test_ingest_option_a_metrics_triggers_alert_pipeline(tmp_path, _isolated_config, capsys):
    metrics_file = tmp_path / "metrics.json"
    metrics_file.write_text(json.dumps([
        {
            "check_id": "api.serp.request",
            "total": 100,
            "ok": 70,
            "http_5xx": 2,
            "biz_5xx": 5,
            "p90_ms": 2300,
            "quota_blocked": 0,
        }
    ]), encoding="utf-8")
    db = str(tmp_path / "m.sqlite")
    ob = str(tmp_path / "o.sqlite")
    rc = cli.main(["ingest", "--file", str(metrics_file), "--db", db, "--outbox", ob, "--dry-run-notify"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ingested_records=100" in out
    assert "alerts_emitted=" in out
    assert "DRY-RUN ALERT PREVIEW" in out
