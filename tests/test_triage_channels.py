"""双层 AI 调查摘要（Layer 1 确定性归因 + Layer 2 LLM 超时降级）与钉钉/Webhook 通道测试。"""

from __future__ import annotations

import io
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import T0
from dataify_monitor import cli
from dataify_monitor.catalog import API, PAGE, by_id
from dataify_monitor.channels import (DingTalkChannel, DryRunChannel, WebhookChannel,
                                      channel_from_env, deliver_triage_report, sign_dingtalk_url)
from dataify_monitor.evaluator import (RULE_5XX_CONSEC, RULE_API_CONSEC, RULE_API_LATENCY,
                                       RULE_AUTH_QUOTA, RULE_PAGE_CONSEC)
from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, MODE_PAGE, ProbeResult
from dataify_monitor.notify import Alert
from dataify_monitor.triage import DISCLAIMER, LLMTriage, rule_triage, triage_alerts


def test_rule_triage_classifies_all_key_scenarios():
    c_map = by_id()

    # 1) 探测侧网络抖动（3 个不同域名同时 TLS/超时）
    recs_jitter = [
        ProbeResult("page.www.home", PAGE, MODE_PAGE, T0, FAILURE, error="tls_error: EOF",
                    error_class="tls", url="https://www.dataify.com/"),
        ProbeResult("page.doc.home", PAGE, MODE_PAGE, T0, FAILURE, error="timeout: x",
                    error_class="timeout", url="https://doc.dataify.com/"),
        ProbeResult("page.dash.home", PAGE, MODE_PAGE, T0, FAILURE, error="tls_error: EOF",
                    error_class="tls", url="https://dashboard.dataify.com/"),
    ]
    a_jitter = [Alert("page.www.home", PAGE, RULE_PAGE_CONSEC, "firing", T0,
                      "https://www.dataify.com/", {"started_at": T0 - 120})]
    r1 = rule_triage(a_jitter, recs_jitter, c_map)
    assert r1.category == "probe_network_jitter" and r1.severity == "P2"

    # 2) 测试账号鉴权/额度异常隔离
    a_auth = [Alert("api.serp.request", API, RULE_AUTH_QUOTA, "firing", T0,
                    "https://scraperapi.dataify.com/request", {"started_at": T0 - 60})]
    r2 = rule_triage(a_auth, [], c_map)
    assert r2.category == "canary_auth_or_quota" and r2.severity == "P2"

    # 3) 异步采集队列卡死（必须带上 task_id）
    a_async = [Alert("api.video.builder", API, RULE_API_CONSEC, "firing", T0,
                     "https://scraperapi.dataify.com/builder?platform=1",
                     {"started_at": T0 - 300, "task_ids": ["vid-999"],
                      "samples": [{"task_id": "vid-999", "error": "timeout", "biz_code": 504}]})]
    r3 = rule_triage(a_async, [], c_map)
    assert r3.category == "async_queue_stuck" and "vid-999" in r3.render_markdown()

    # 4) 单产品 HTTP 200 + 业务错误
    recs_biz = [ProbeResult("api.serp.request", API, MODE_BUSINESS, T0, FAILURE,
                            status=200, biz_code=300, error_class="upstream",
                            url="https://scraperapi.dataify.com/request")]
    a_biz = [Alert("api.serp.request", API, RULE_API_CONSEC, "firing", T0,
                   "https://scraperapi.dataify.com/request", {"started_at": T0 - 60})]
    r4 = rule_triage(a_biz, recs_biz, c_map)
    assert r4.category == "single_api_upstream_error"

    # 5) 慢响应劣化
    a_lat = [Alert("api.unlocker.request", API, RULE_API_LATENCY, "firing", T0,
                   "https://webunlocker.dataify.com/request")]
    r5 = rule_triage(a_lat, [], c_map)
    assert r5.category == "latency_degradation"

    # 6) 纯恢复
    a_res = [Alert("page.www.home", PAGE, RULE_PAGE_CONSEC, "resolved", T0, "https://www.dataify.com/")]
    r6 = rule_triage(a_res, [], c_map)
    assert r6.category == "service_recovered" and r6.severity == "INFO"

    # 7) 证据不足明说
    a_unk = [Alert("api.mcp.http", API, RULE_API_CONSEC, "firing", T0, "https://mcp.dataify.com/mcp")]
    r7 = rule_triage(a_unk, [], c_map)
    assert r7.category == "insufficient_evidence" and "证据不足" in r7.likely_scope
    assert DISCLAIMER in r7.render_markdown()


def test_llm_triage_enriches_and_falls_back_on_error():
    alerts = [Alert("api.serp.request", API, RULE_5XX_CONSEC, "firing", T0,
                    "https://scraperapi.dataify.com/request")]

    def ok_llm(url, body, headers, timeout):
        assert url.endswith("/chat/completions")
        assert headers["Authorization"] == "Bearer llm-k"
        return 200, json.dumps({"choices": [{"message": {"content": "1) SERP 连续 5xx；2) 建议先看网关与上游日志。"}}]}).encode()

    rep_ok = triage_alerts(alerts, [], llm=LLMTriage("https://mock.llm/v1", "llm-k", "gpt-test", transport=ok_llm))
    assert rep_ok.source == "llm" and "SERP 连续 5xx" in rep_ok.render_markdown()

    def timeout_llm(*_args):
        raise TimeoutError("llm timed out")

    rep_fb = triage_alerts(alerts, [], llm=LLMTriage("https://mock.llm/v1", "llm-k", "gpt-test", transport=timeout_llm))
    assert rep_fb.source == "rule_fallback" and "TimeoutError" in (rep_fb.fallback_reason or "")
    assert DISCLAIMER in rep_fb.render_markdown()


def test_dingtalk_webhook_and_dry_run_channels(monkeypatch):
    # 加签 URL 校验
    signed = sign_dingtalk_url("https://oapi.dingtalk.com/robot/send?access_token=abc", "SECtest", now_ms=1700000000000)
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(signed).query)
    assert qs["timestamp"] == ["1700000000000"] and len(qs["sign"][0]) > 10

    received = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            received.append((self.path, body))
            resp = json.dumps({"errcode": 0, "errmsg": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    try:
        dt = DingTalkChannel(f"http://127.0.0.1:{port}/ding", secret="SECdemo")
        assert dt.send('{"title":"测试","markdown":"### 内容"}') is True
        assert received[-1][1]["msgtype"] == "markdown"
        assert "timestamp=" in received[-1][0] and "sign=" in received[-1][0]

        wh = WebhookChannel(f"http://127.0.0.1:{port}/hook")
        assert wh.send('{"title":"测试2","markdown":"### 内容2"}') is True
        assert received[-1][1]["source"] == "dataify-health-monitor"

        # 环境变量未配置 => None => unsent_no_channel
        monkeypatch.delenv("DATAIFY_ALERT_DINGTALK_WEBHOOK", raising=False)
        monkeypatch.delenv("DATAIFY_ALERT_WEBHOOK_URL", raising=False)
        assert channel_from_env() is None

        rep = rule_triage([Alert("page.www.home", PAGE, RULE_PAGE_CONSEC, "firing", T0)], [])
        assert deliver_triage_report(rep, None, dry_run=False) == "unsent_no_channel"
        buf = io.StringIO()
        assert deliver_triage_report(rep, None, dry_run=True, stream=buf) == "dry_run_previewed"
        assert "DRY-RUN ALERT PREVIEW" in buf.getvalue()
        assert DryRunChannel(stream=io.StringIO()).send("hi") is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_watch_end_to_end_closed_loop_with_mock_server(tmp_path, _isolated_config, monkeypatch, capsys):
    """完整本机闭环：策略控制频次与预算 -> watch 跑 3 轮 -> 触发 SERP 连续失败告警 -> 输出 AI 摘要。"""
    from test_canary import _MockDataifyState, _start_mock_server

    state = _MockDataifyState()
    state.serp_mode = "biz_504"
    srv, base_urls = _start_mock_server(state)
    monkeypatch.setenv("DATAIFY_CANARY_TOKEN", "tok-e2e")

    pol_path = tmp_path / "pol.json"
    pol_path.write_text(json.dumps({
        "version": 1,
        "budget": {"daily_budget_points": 5.0},
        "schedule": {"canary_sync_interval_s": 60, "canary_async_interval_s": 300,
                     "async_poll_interval_s": 2, "async_poll_timeout_s": 30},
        "evaluation": {"api_min_samples_for_ratio": 5},
        "targets": {
            "api.unlocker.request": {"enabled": False},
            "api.webapi.search": {"enabled": False},
        },
    }), encoding="utf-8")
    db = str(tmp_path / "m.sqlite")
    ob = str(tmp_path / "o.sqlite")
    try:
        # 连续 3 轮 canary --once --enable-canary（同步），第 3 轮触发 SERP 连续 3 次 504 告警 + AI 摘要
        for i in range(3):
            rc = cli.main([
                "canary", "--once", "--enable-canary", "--tier", "sync",
                "--policy", str(pol_path), "--db", db, "--outbox", ob,
                "--base-urls", json.dumps(base_urls), "--dry-run-notify",
            ])
            assert rc == 0
        out = capsys.readouterr().out
        assert "DRY-RUN ALERT PREVIEW" in out
        assert "triage_category=single_api_upstream_error" in out
        assert "api.serp.request" in out

        # 再跑 1 轮 watch（包含独立线程异步网页+视频采集）验证不报错
        rc_w = cli.main([
            "watch", "--cycles", "1", "--skip-pages", "--enable-canary", "--enable-async",
            "--tick-seconds", "0.1", "--policy", str(pol_path), "--db", db, "--outbox", ob,
            "--base-urls", json.dumps(base_urls), "--dry-run-notify",
        ])
        assert rc_w == 0
    finally:
        srv.shutdown()
        srv.server_close()
