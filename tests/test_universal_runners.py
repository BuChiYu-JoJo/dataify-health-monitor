"""通用 L1 http_ping（含 TLS 证书到期）与 L2 api_request / api_async 执行器测试。"""

from __future__ import annotations

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from conftest import T0
from dataify_monitor.evaluator import RULE_TLS_EXPIRING, evaluate_project_check
from dataify_monitor.ledger import FAILURE, SUCCESS, FakeClock
from dataify_monitor.notify import Alert
from dataify_monitor.probe import HttpResponse
from dataify_monitor.projects import DEFAULT_PROJECT_THRESHOLDS
from dataify_monitor.runners import run_api_async, run_api_request, run_http_ping, run_sitemap_audit
from dataify_monitor.triage import rule_triage


def _start_generic_mock():
    state = {"submits": 0, "polls": 0, "async_mode": "ok"}

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, body: str | dict, ctype="application/json"):
            raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/ping-ok":
                return self._send(200, "<html>Welcome GenericApp</html>", "text/html")
            if self.path == "/ping-404":
                return self._send(404, "not found", "text/plain")
            self._send(404, "nope")

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8")
            if self.path == "/api/search":
                assert self.headers.get("Authorization") == "Bearer my-env-tok"
                form = urllib.parse.parse_qs(raw)
                assert form.get("q") == ["ping"]
                return self._send(200, {"code": 200, "items": [{"id": 1}]})
            if self.path == "/api/auth-err":
                return self._send(200, {"code": 402, "message": "余额不足"})
            if self.path == "/jobs/submit":
                state["submits"] += 1
                if state["async_mode"] == "submit_fail":
                    return self._send(500, {"code": 500, "message": "queue down"})
                return self._send(200, {"code": 200, "data": {"task_id": "job-777"}})
            if self.path == "/jobs/poll":
                state["polls"] += 1
                body = json.loads(raw)
                assert body["task_ids"] == ["job-777"]
                if state["async_mode"] == "ok":
                    st = "Running" if state["polls"] == 1 else "Ready"
                    return self._send(200, {"code": 200, "data": [{"status": st}]})
                return self._send(200, {"code": 200, "data": [{"status": "Running"}]})
            self._send(404, {"code": 404})

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", state


def test_http_ping_keyword_and_tls_expiry():
    srv, base, _ = _start_generic_mock()
    clock = FakeClock(T0)
    try:
        chk_ok = {"id": "p1", "type": "http_ping", "config": {
            "url": base + "/ping-ok", "expected_status": [200, 299], "keyword": "GenericApp",
        }}
        r = run_http_ping("demo", chk_ok, clock=clock)
        assert r.ok and r.project_id == "demo"

        chk_bad_kw = {"id": "p2", "type": "http_ping", "config": {
            "url": base + "/ping-ok", "keyword": "MissingText",
        }}
        r2 = run_http_ping("demo", chk_bad_kw, clock=clock)
        assert not r2.ok and r2.error_class == "keyword_mismatch"

        # 模拟 HTTPS 证书剩余 5 天 < 阈值 14 天 -> 立即触发 RULE_TLS_EXPIRING 与对应 AI 归因
        chk_tls = {"id": "p3", "type": "http_ping", "config": {
            "url": "https://demo.example.com/", "check_tls_days": 14,
        }}
        r3 = run_http_ping(
            "demo", chk_tls, clock=clock,
            transport=lambda *a: type("R", (), {"status": 200, "location": None, "body": b"ok"})(),
            tls_checker=lambda *a: 5.2,
        )
        assert not r3.ok and r3.error_class == "tls_cert_expiring"
        firings = evaluate_project_check(chk_tls, [r3], T0, DEFAULT_PROJECT_THRESHOLDS)
        assert [f.rule for f in firings] == [RULE_TLS_EXPIRING]
        rep = rule_triage([Alert("p3", "page", RULE_TLS_EXPIRING, "firing", T0, detail=firings[0].detail)],
                          [r3], project_name="演示项目")
        assert rep.category == "tls_cert_expiring" and "5.2" in rep.likely_scope
    finally:
        srv.shutdown()
        srv.server_close()


def test_generic_api_request_and_async_workflow():
    srv, base, state = _start_generic_mock()
    clock = FakeClock(T0)
    try:
        chk_api = {
            "id": "a1", "type": "api_request", "estimated_cost": 0.01,
            "config": {
                "url": base + "/api/search", "method": "POST",
                "content_type": "application/x-www-form-urlencoded",
                "headers": {"Authorization": "Bearer {{ENV:DEMO_TOK}}"},
                "body": {"q": "ping"},
                "assertions": {"biz_code_path": "$.code", "biz_code_expect": [200], "non_empty_path": "$.items"},
            },
        }
        # 缺少环境变量时直接返回 missing_env，不发请求
        r_miss = run_api_request("demo", chk_api, env_map={}, clock=clock)
        assert not r_miss.ok and r_miss.error_class == "missing_env"

        r_ok = run_api_request("demo", chk_api, env_map={"DEMO_TOK": "my-env-tok"}, clock=clock)
        assert r_ok.ok and r_ok.result_count == 1 and r_ok.estimated_cost == 0.01

        chk_quota = {
            "id": "a2", "type": "api_request",
            "config": {
                "url": base + "/api/auth-err", "method": "POST",
                "assertions": {"biz_code_path": "$.code", "biz_code_expect": [200]},
            },
        }
        r_q = run_api_request("demo", chk_quota, env_map={}, clock=clock)
        assert not r_q.ok and r_q.error_class == "auth_or_quota"

        # 两步异步：正常收敛 + 提交失败绝不重试
        chk_async = {
            "id": "as1", "type": "api_async", "estimated_cost": 0.008,
            "config": {
                "submit": {"url": base + "/jobs/submit", "method": "POST", "task_id_path": "$.data.task_id"},
                "poll": {
                    "url": base + "/jobs/poll", "method": "POST",
                    "body_template": {"task_ids": ["{{task_id}}"]},
                    "status_path": "$.data[0].status",
                    "poll_interval_s": 5, "poll_timeout_s": 30,
                },
            },
        }
        r_as = run_api_async("demo", chk_async, env_map={}, clock=clock, sleep_fn=lambda s: clock.advance(s))
        assert r_as.ok and r_as.task_id == "job-777" and state["submits"] == 1

        state["async_mode"] = "submit_fail"
        r_sf = run_api_async("demo", chk_async, env_map={}, clock=clock, sleep_fn=lambda s: clock.advance(s))
        assert not r_sf.ok and r_sf.is_5xx and state["submits"] == 2  # 严禁重试提交
    finally:
        srv.shutdown()
        srv.server_close()


def test_sitemap_audit_xml_and_llms_dead_links():
    from dataify_monitor.runners import run_sitemap_audit
    import json

    xml_body = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b'<url><loc>https://site.test/ok</loc></url>'
        b'<url><loc>https://site.test/head405</loc></url>'
        b'<url><loc>https://site.test/dead</loc></url>'
        b'</urlset>'
    )

    def transport(method, url, body, headers, timeout):
        if url == "https://site.test/sitemap.xml":
            return HttpResponse(200, None, xml_body)
        if url == "https://site.test/ok":
            return HttpResponse(200, None, b"ok")
        if url == "https://site.test/head405":
            return HttpResponse(405 if method == "HEAD" else 200, None, b"ok")
        if url == "https://site.test/dead":
            return HttpResponse(404, None, b"not found")
        return HttpResponse(200, None, b"")

    chk = {
        "id": "l1.site.all", "name": "全站巡检", "type": "sitemap_audit",
        "config": {
            "index_url": "https://site.test/sitemap.xml",
            "index_type": "auto", "method": "HEAD", "concurrency": 3,
            "max_urls": 50, "expected_status": [200, 399], "max_failures_allowed": 0,
        },
    }
    res = run_sitemap_audit("p1", chk, transport=transport, clock=FakeClock(1000.0), sleep_fn=lambda _: None)
    assert res.outcome == FAILURE and res.error_class == "sitewide_dead_links"
    ev = json.loads(res.evidence_json)
    assert ev["checked"] == 3 and ev["passed"] == 2 and ev["failed_count"] == 1
    assert ev["failed_samples"][0]["url"] == "https://site.test/dead"

    # llms.txt 全绿场景
    llms_body = b"# Docs\n- [Home](https://site.test/ok)\n- [Fallback](https://site.test/head405)\n"

    def transport_llms(method, url, body, headers, timeout):
        if url == "https://site.test/llms.txt":
            return HttpResponse(200, None, llms_body)
        return transport(method, url, body, headers, timeout)

    chk2 = {
        "id": "l1.doc.all", "name": "文档全量", "type": "sitemap_audit",
        "config": {"index_url": "https://site.test/llms.txt", "index_type": "llms_txt", "method": "HEAD", "concurrency": 2},
    }
    res2 = run_sitemap_audit("p1", chk2, transport=transport_llms, clock=FakeClock(1000.0), sleep_fn=lambda _: None)
    assert res2.outcome == SUCCESS
    ev2 = json.loads(res2.evidence_json)
    assert ev2["checked"] == 2 and ev2["passed"] == 2 and ev2["failed_count"] == 0


def test_session_auth_login_cache_refresh_and_mfa():
    from dataify_monitor.runners import clear_session_cache

    clear_session_cache()
    state = {"logins": 0, "valid_tok": "jwt-v1", "mfa": False}

    def transport(method, url, body, headers, timeout):
        if url == "https://api.test/login":
            state["logins"] += 1
            if state["mfa"]:
                return HttpResponse(200, None, json.dumps({"code": 200, "data": {"mfa_required": True}}).encode())
            return HttpResponse(200, None, json.dumps({"code": 200, "data": {"token": state["valid_tok"]}}).encode())
        if headers.get("Authorization") != state["valid_tok"]:
            return HttpResponse(200, None, json.dumps({"code": 401, "message": "token未验证"}).encode())
        return HttpResponse(200, None, json.dumps({"code": 200, "data": {"user": "ok"}}).encode())

    chk = {
        "id": "dash.user", "type": "api_request", "estimated_cost": 0.0,
        "config": {
            "url": "https://api.test/user/info", "method": "POST", "body": {},
            "session_auth": {
                "login_url": "https://api.test/login", "method": "POST",
                "body": {"account": "{{ENV:ACC}}", "password": "{{ENV:PWD}}"},
                "token_path": "$.data.token", "mfa_flag_path": "$.data.mfa_required",
                "inject_header": "Authorization", "inject_prefix": "", "ttl_s": 3600,
            },
            "assertions": {"biz_code_path": "$.code", "biz_code_expect": [200], "non_empty_path": "$.data"},
        },
    }
    clock = FakeClock(T0)

    # 1) 未配凭据 -> missing_env
    r0 = run_api_request("p1", chk, env_map={}, transport=transport, clock=clock)
    assert not r0.ok and r0.error_class == "missing_env" and "ACC" in r0.error

    # 2) 首次登录成功 + 二次复用缓存（logins 仍为 1）
    r1 = run_api_request("p1", chk, env_map={"ACC": "u1", "PWD": "p1"}, transport=transport, clock=clock)
    r2 = run_api_request("p1", chk, env_map={"ACC": "u1", "PWD": "p1"}, transport=transport, clock=clock)
    assert r1.ok and r2.ok and state["logins"] == 1

    # 3) 服务端让旧 JWT 失效 -> 目标接口返 401 -> 自动重登拿到 jwt-v2 并一次成功
    state["valid_tok"] = "jwt-v2"
    r3 = run_api_request("p1", chk, env_map={"ACC": "u1", "PWD": "p1"}, transport=transport, clock=clock)
    assert r3.ok and state["logins"] == 2

    # 4) 触发 MFA -> 精准归类 auth_or_quota，绝不误报业务宕机
    clear_session_cache()
    state["mfa"] = True
    r4 = run_api_request("p1", chk, env_map={"ACC": "u1", "PWD": "p1"}, transport=transport, clock=clock)
    assert not r4.ok and r4.error_class == "auth_or_quota" and "MFA" in r4.error
    clear_session_cache()


def test_proxy_probe_formats_masking_and_407():
    from dataify_monitor.runners import parse_proxy_spec, run_proxy_probe

    # 1) 三种常见代理串解析 + 静态 IP 脱敏
    u1, lbl1, e1 = parse_proxy_spec("usr:p@ss@pr.dataify.top:6600")
    assert e1 is None and u1 == "http://usr:p%40ss@pr.dataify.top:6600" and lbl1 == "pr.dataify.top:6600"
    u2, lbl2, e2 = parse_proxy_spec("178.94.79.123:9888:myuser:mypwd")
    assert e2 is None and u2 == "http://myuser:mypwd@178.94.79.123:9888" and lbl2 == "178.94.*.*:9888"
    u3, lbl3, e3 = parse_proxy_spec("http://a:b@i860k68v.dataify.vip:4400")
    assert e3 is None and u3 == "http://a:b@i860k68v.dataify.vip:4400" and lbl3 == "i860k68v.dataify.vip:4400"

    chk = {
        "id": "p.res", "type": "proxy_probe",
        "config": {"proxy_url": "{{ENV:P_STR}}", "target_url": "https://ipinfo.dataify.cc"},
    }
    clock = FakeClock(T0)

    # 2) 未配环境变量 -> missing_env
    r0 = run_proxy_probe("dataify", chk, env_map={}, clock=clock)
    assert not r0.ok and r0.error_class == "missing_env"

    # 3) 转发成功且严格脱敏出口 IP，不泄露代理账密
    def fake_ok(proxy_uri, target_url, hdrs, timeout):
        assert "myuser:mypwd@" in proxy_uri
        return HttpResponse(200, None, json.dumps({"ip": "203.0.113.88", "country": "US"}).encode())

    r1 = run_proxy_probe("dataify", chk, env_map={"P_STR": "178.94.79.123:9888:myuser:mypwd"},
                         proxy_transport=fake_ok, clock=clock, sleep_fn=lambda _: None)
    assert r1.ok and "mypwd" not in (r1.response_head or "") and "203.0.113.88" not in (r1.response_head or "")
    ev = json.loads(r1.evidence_json)
    assert ev["proxy_node"] == "178.94.*.*:9888" and ev["exit_country"] == "US" and ev["exit_ip_masked"] == "203.0.*.*"

    # 4) HTTP 407 代理鉴权失败 -> 归类 auth_or_quota
    def fake_407(proxy_uri, target_url, hdrs, timeout):
        raise OSError("Tunnel connection failed: 407 Proxy Authentication Required")

    r2 = run_proxy_probe("dataify", chk, env_map={"P_STR": "u:p@pr.dataify.top:6600"},
                         proxy_transport=fake_407, clock=clock, sleep_fn=lambda _: None)
    assert not r2.ok and r2.status == 407 and r2.error_class == "auth_or_quota"
