"""7 条同步/异步金丝雀探针与页面防抖重试测试（全部通过本机 127.0.0.1 Mock Server，0 费用）。"""

from __future__ import annotations

import json
import ssl
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dataify_monitor import policy as polmod
from dataify_monitor.canary import CanaryRunner, probe_async_builder
from dataify_monitor.catalog import PAGE, Check
from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, SUCCESS, FakeClock
from dataify_monitor.probe import HttpResponse, probe_one
from dataify_monitor.storage import BudgetGuard


class _MockDataifyState:
    def __init__(self):
        self.calls: list[dict] = []
        self.serp_mode = "ok"         # ok | bing_double | biz_504 | auth_401
        self.unlocker_mode = "ok"     # ok | empty_html | biz_300
        self.webapi_mode = "ok"       # ok | invalid_str | rate_limited
        self.mcp_mode = "ok"          # ok | empty_tools
        self.watch_mode = "ok"        # ok | biz_500
        self.web_builder_mode = "ok"  # ok | failed | timeout | submit_500
        self.video_builder_mode = "ok"
        self.poll_counts: dict[str, int] = {}


def _start_mock_server(state: _MockDataifyState):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _reply(self, code: int, obj, ctype: str = "application/json; charset=utf-8"):
            body = obj.encode("utf-8") if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8", errors="replace")
            ctype = (self.headers.get("Content-Type") or "").lower()
            auth = self.headers.get("Authorization") or ""
            state.calls.append({"path": self.path, "ctype": ctype, "auth": auth, "body": raw})

            # 1) SERP /request (form-urlencoded)
            if self.path == "/serp/request":
                assert "application/x-www-form-urlencoded" in ctype
                form = urllib.parse.parse_qs(raw)
                assert form.get("no_cache") == ["true"]
                if state.serp_mode == "ok":
                    return self._reply(200, {"code": 200, "organic": [{"title": "Dataify"}]})
                if state.serp_mode == "bing_double":
                    inner = json.dumps({"search_metadata": {"status": "Success"}, "organic_results": [{"t": 1}]})
                    return self._reply(200, json.dumps(inner))
                if state.serp_mode == "biz_504":
                    return self._reply(200, {"code": 504, "message": "upstream timeout"})
                return self._reply(200, {"code": 401, "data": "API Key 无效 Bearer secret_abc123456"})

            # 2) Unlocker /request (JSON)
            if self.path == "/unlocker/request":
                assert "application/json" in ctype
                if state.unlocker_mode == "ok":
                    return self._reply(200, {"code": 200, "html": "<html>example</html>"})
                if state.unlocker_mode == "empty_html":
                    return self._reply(200, {"code": 200, "html": ""})
                return self._reply(200, {"code": 300, "message": "html too small"})

            # 3) Web API /search (form-urlencoded)
            if self.path == "/aiweb/search":
                assert "application/x-www-form-urlencoded" in ctype
                form = urllib.parse.parse_qs(raw)
                assert form.get("unique_id") == ["search_web"]
                if state.webapi_mode == "ok":
                    return self._reply(200, [{"position": 1, "title": "Dataify", "url": "https://www.dataify.com"}])
                if state.webapi_mode == "invalid_str":
                    return self._reply(400, {"code": "INVALID_REQUEST", "message": "参数错误", "success": False})
                return self._reply(200, {"code": "RATE_LIMITED", "message": "too many requests", "success": False})

            # 4) Watch jobs/list
            if self.path == "/aiweb/watch/jobs/list":
                if state.watch_mode == "ok":
                    return self._reply(200, {"code": 200, "data": {"list": []}})
                return self._reply(200, {"code": 500, "message": "db error"})

            # 5) MCP /mcp
            if self.path == "/mcp/mcp":
                req_doc = json.loads(raw)
                if req_doc.get("method") == "initialize":
                    return self._reply(200, {"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-03-26"}})
                if state.mcp_mode == "ok":
                    return self._reply(200, {"jsonrpc": "2.0", "id": 2, "result": {"tools": [{"name": "serp"}]}})
                return self._reply(200, {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}})

            # 6) 网页采集 /builder & 视频采集 /builder?platform=1
            if self.path in ("/serp/builder", "/serp/builder?platform=1"):
                assert "application/x-www-form-urlencoded" in ctype
                is_video = "platform=1" in self.path
                mode = state.video_builder_mode if is_video else state.web_builder_mode
                if mode == "submit_500":
                    return self._reply(500, {"code": 500, "message": "queue full"})
                tid = "vid-task-001" if is_video else "web-task-001"
                return self._reply(200, {"code": 200, "data": {"task_id": tid}})

            # 7) 公开异步状态轮询 /api/open/web_scraper/tasks_status
            if self.path == "/api/api/open/web_scraper/tasks_status":
                req_doc = json.loads(raw)
                tid = req_doc["task_ids"][0]
                state.poll_counts[tid] = state.poll_counts.get(tid, 0) + 1
                cnt = state.poll_counts[tid]
                mode = state.video_builder_mode if tid.startswith("vid") else state.web_builder_mode
                if mode == "ok":
                    st = "Running" if cnt == 1 else "Ready"
                    return self._reply(200, {"code": 200, "data": [{"task_id": tid, "status": st}]})
                if mode == "failed":
                    return self._reply(200, {"code": 200, "data": [{"task_id": tid, "status": "Failed"}]})
                return self._reply(200, {"code": 200, "data": [{"task_id": tid, "status": "Running"}]})

            # 8) 控制台数字状态轮询 /api/scraper/getTaskStatuses
            if self.path == "/api/api/scraper/getTaskStatuses":
                req_doc = json.loads(raw)
                tid = req_doc["task_ids"][0]
                state.poll_counts[tid] = state.poll_counts.get(tid, 0) + 1
                cnt = state.poll_counts[tid]
                st = -1 if cnt == 1 else 200
                return self._reply(200, {"code": 200, "data": {"list": [{"task_id": tid, "status": st}]}})

            self._reply(404, {"code": 404})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    base_urls = {
        "scraper": base + "/serp",
        "unlocker": base + "/unlocker",
        "aiwebapi": base + "/aiweb",
        "mcp": base + "/mcp",
        "api": base + "/api",
    }
    return srv, base_urls


def test_canary_all_7_lines_happy_path_and_budget(tmp_path):
    state = _MockDataifyState()
    srv, base_urls = _start_mock_server(state)
    clock = FakeClock()
    pol = polmod.load_policy(str(tmp_path / "p.json"))
    guard = BudgetGuard(str(tmp_path / "b.sqlite"))
    try:
        runner = CanaryRunner(pol, guard, token="tok-test-123", base_urls=base_urls,
                              clock=clock, sleep_fn=lambda s: clock.advance(s))
        # dry_run 零请求
        dr = runner.dry_run()
        assert len(state.calls) == 0 and dr["estimated_cost_this_run"] == 0.056

        # 全量跑 7 条（5 同步 + 2 异步）
        summary = runner.run_tier(tier=None)
        assert len(summary.results) == 7
        assert all(r.ok and r.mode == MODE_BUSINESS for r in summary.results)
        by_cid = {r.check_id: r for r in summary.results}
        assert by_cid["api.scraping.builder"].task_id == "web-task-001"
        assert by_cid["api.video.builder"].task_id == "vid-task-001"
        assert summary.spent_this_run == 0.056
        assert summary.budget_status["spent_points"] == 0.056
    finally:
        guard.close()
        srv.shutdown()
        srv.server_close()


def test_canary_failures_error_classes_and_no_submit_retry(tmp_path):
    state = _MockDataifyState()
    state.serp_mode = "auth_401"
    state.unlocker_mode = "empty_html"
    state.webapi_mode = "rate_limited"
    state.mcp_mode = "empty_tools"
    state.watch_mode = "biz_500"
    state.web_builder_mode = "submit_500"
    state.video_builder_mode = "timeout"

    srv, base_urls = _start_mock_server(state)
    clock = FakeClock()
    pol = polmod.update_policy({"schedule": {"async_poll_timeout_s": 30, "async_poll_interval_s": 10}},
                               str(tmp_path / "p.json"))
    guard = BudgetGuard(str(tmp_path / "b.sqlite"))
    try:
        runner = CanaryRunner(pol, guard, token="tok-test-123", base_urls=base_urls,
                              clock=clock, sleep_fn=lambda s: clock.advance(s))
        summary = runner.run_tier(tier=None)
        by_cid = {r.check_id: r for r in summary.results}

        assert by_cid["api.serp.request"].error_class == "auth_or_quota"
        # 验证脱敏：response_head 不得包含明文 secret
        assert "secret_abc123456" not in (by_cid["api.serp.request"].response_head or "")
        assert by_cid["api.unlocker.request"].error_class == "upstream"
        assert by_cid["api.webapi.search"].error_class == "rate_limited"
        assert by_cid["api.mcp.http"].error_class == "upstream"
        assert by_cid["api.watch.jobs_list"].is_5xx is True
        # 网页采集 submit 500：严禁自动重试，仅调用 1 次！
        web_submits = [c for c in state.calls if c["path"] == "/serp/builder"]
        assert len(web_submits) == 1
        assert by_cid["api.scraping.builder"].is_5xx is True
        # 视频采集轮询超时：保留 task_id 且标记 timeout / biz_code=504
        assert by_cid["api.video.builder"].task_id == "vid-task-001"
        assert by_cid["api.video.builder"].error_class == "timeout"
        assert by_cid["api.video.builder"].is_5xx is True
        # 全部失败时不应扣减日预算
        assert summary.spent_this_run == 0.0
    finally:
        guard.close()
        srv.shutdown()
        srv.server_close()


def test_canary_budget_circuit_breaker_keeps_free_targets(tmp_path):
    state = _MockDataifyState()
    srv, base_urls = _start_mock_server(state)
    clock = FakeClock()
    pol = polmod.update_policy({"budget": {"daily_budget_points": 0.012}}, str(tmp_path / "p.json"))
    guard = BudgetGuard(str(tmp_path / "b.sqlite"))
    try:
        runner = CanaryRunner(pol, guard, token="tok-test-123", base_urls=base_urls,
                              clock=clock, sleep_fn=lambda s: clock.advance(s))
        summary = runner.run_tier(tier="sync")
        # 预算 0.012 够跑 SERP(0.01)，不够跑 Unlocker(0.015) 和 WebAPI(0.015)，但免费 MCP & Watch 仍正常跑
        ran = {r.check_id for r in summary.results}
        assert ran == {"api.serp.request", "api.mcp.http", "api.watch.jobs_list"}
        assert set(summary.skipped_budget) == {"api.unlocker.request", "api.webapi.search"}
    finally:
        guard.close()
        srv.shutdown()
        srv.server_close()


def test_canary_async_dashboard_token_polling(tmp_path):
    state = _MockDataifyState()
    srv, base_urls = _start_mock_server(state)
    clock = FakeClock()
    try:
        r = probe_async_builder(
            "api.video.builder",
            polmod.DEFAULT_TARGETS["api.video.builder"]["params"],
            "tok", base_urls,
            CanaryRunner(polmod.load_policy(str(tmp_path / "p.json")),
                         BudgetGuard(str(tmp_path / "b.sqlite")),
                         token="tok").transport,
            clock, 0.008,
            poll_interval_s=5, poll_timeout_s=60,
            dashboard_token="dash-jwt-123",
            sleep_fn=lambda s: clock.advance(s),
        )
        assert r.ok and r.task_id == "vid-task-001"
        assert any(c["path"] == "/api/api/scraper/getTaskStatuses" for c in state.calls)
    finally:
        srv.shutdown()
        srv.server_close()


def test_page_probe_retry_only_on_transient_network_error():
    check = Check(id="page.www.home", kind=PAGE, line="官网", name="首页",
                  url="https://www.dataify.com/", live="page_get")
    calls = {"n": 0}

    def flaky_tls(*_args):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ssl.SSLEOFError("EOF occurred")
        return HttpResponse(200)

    r1 = probe_one(check, transport=flaky_tls, page_retries=1, retry_backoff_s=0.0, sleep_fn=lambda _: None)
    assert r1.ok and calls["n"] == 2

    # HTTP 500 不是瞬时建连错误，不应重试
    calls["n"] = 0

    def always_500(*_args):
        calls["n"] += 1
        return HttpResponse(500)

    r2 = probe_one(check, transport=always_500, page_retries=2, retry_backoff_s=0.0, sleep_fn=lambda _: None)
    assert not r2.ok and r2.status == 500 and calls["n"] == 1
