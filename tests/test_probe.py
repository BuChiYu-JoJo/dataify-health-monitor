"""探测执行：分类、安全约束、真实 urllib 传输（只对本机 127.0.0.1 测试服务器）。"""

import http.server
import socket
import ssl
import threading
import urllib.error

import pytest

from dataify_monitor import USER_AGENT
from dataify_monitor.catalog import CATALOG, LIVE_NONE, LIVE_REACHABILITY, Check, by_id
from dataify_monitor.ledger import (FAILURE, MODE_PAGE, MODE_REACHABILITY, REACHABLE,
                                    REACHABLE_AUTH_REQUIRED, SUCCESS)
from dataify_monitor.probe import (FORBIDDEN_HEADERS, MAX_BODY_BYTES, HttpResponse,
                                   UnsafeProbe, envelope_code,
                                   classify_page, classify_reachability, probe_many,
                                   probe_one, select, urllib_transport)


@pytest.mark.parametrize("status,expected", [
    (200, SUCCESS), (204, SUCCESS), (301, SUCCESS), (302, SUCCESS), (399, SUCCESS),
    (400, FAILURE), (401, FAILURE), (403, FAILURE), (404, FAILURE),
    (500, FAILURE), (503, FAILURE), (None, FAILURE),
])
def test_classify_page(status, expected):
    assert classify_page(status) == expected


@pytest.mark.parametrize("status,expected", [
    (401, REACHABLE_AUTH_REQUIRED), (403, REACHABLE_AUTH_REQUIRED),
    (400, REACHABLE), (404, REACHABLE), (405, REACHABLE), (422, REACHABLE), (200, REACHABLE),
    (500, FAILURE), (502, FAILURE), (504, FAILURE), (None, FAILURE),
])
def test_classify_reachability(status, expected):
    assert classify_reachability(status) == expected


class FakeTransport:
    def __init__(self, status=None, exc=None, body=None):
        self.status, self.exc, self.body, self.calls = status, exc, body, []
        self.max_bodies = []

    def __call__(self, method, url, body, headers, timeout, max_body=0):
        self.calls.append((method, url, body, dict(headers), timeout))
        self.max_bodies.append(max_body)
        if self.exc:
            raise self.exc
        # 模拟真实 transport：只回前 max_body 字节，max_body=0 不回正文
        rb = self.body[:max_body] if (self.body is not None and max_body > 0) else None
        return HttpResponse(self.status, None, rb)


def test_page_probe_get_with_ua_no_auth(clock):
    t = FakeTransport(200)
    r = probe_one(by_id()["page.www.home"], transport=t, clock=clock)
    assert (r.mode, r.outcome, r.status, r.ts) == (MODE_PAGE, SUCCESS, 200, clock.now())
    method, url, body, headers, timeout = t.calls[0]
    assert (method, url, body) == ("GET", "https://www.dataify.com/", None)
    assert headers["User-Agent"] == USER_AGENT == "DataifyHealthMonitor/0.1"
    assert not FORBIDDEN_HEADERS & {k.lower() for k in headers}
    assert timeout == 15.0


@pytest.mark.parametrize("exc,prefix", [
    (socket.timeout("timed out"), "timeout"),
    (urllib.error.URLError(socket.timeout("timed out")), "timeout"),
    (urllib.error.URLError(ConnectionRefusedError("refused")), "connect_error"),
    (ConnectionResetError("reset"), "connect_error"),
    (urllib.error.URLError(ssl.SSLError("UNEXPECTED_EOF_WHILE_READING")), "tls_error"),
    (ssl.SSLEOFError("eof"), "tls_error"),
])
def test_page_probe_network_errors_are_failures(exc, prefix, clock):
    r = probe_one(by_id()["page.doc.home"], transport=FakeTransport(exc=exc), clock=clock)
    assert r.outcome == FAILURE and r.status is None and r.error.startswith(prefix)


def test_reachability_401_is_not_business_failure(clock):
    t = FakeTransport(401)
    r = probe_one(by_id()["api.webapi.search"], transport=t, clock=clock)
    assert (r.mode, r.outcome) == (MODE_REACHABILITY, REACHABLE_AUTH_REQUIRED)
    method, url, body, headers, _ = t.calls[0]
    assert method == "POST" and body == b""
    assert not FORBIDDEN_HEADERS & {k.lower() for k in headers}


def test_mcp_reachability_only_initialize(clock):
    t = FakeTransport(401)
    probe_one(by_id()["api.mcp.http"], transport=t, clock=clock)
    body = t.calls[0][2]
    assert b'"method":"initialize"' in body
    assert b"tools/call" not in body and b"tools/list" not in body


@pytest.mark.parametrize("cid", [
    "api.watch.jobs_create", "api.watch.jobs_delete", "api.watch.jobs_resume",
    "api.watch.jobs_pause", "api.watch.jobs_update",
    "api.scraping.tasks_status", "api.scraping.tasks_list",
    "api.scraping.get_latest_task_status", "api.scraping.tasks_download",
    "api.proxy.ingress", "api.video.builder",
])
def test_fixture_only_checks_refuse_live(cid, clock):
    t = FakeTransport(200)
    with pytest.raises(UnsafeProbe):
        probe_one(by_id()[cid], transport=t, clock=clock)
    assert t.calls == []


def test_unsafe_check_rejected_even_if_misconfigured(clock):
    bad = Check(id="bad", kind="api", line="t", name="t", url="https://x/watch/jobs/create",
                method="POST", live=LIVE_REACHABILITY, writes=True)
    with pytest.raises(UnsafeProbe):
        probe_one(bad, transport=FakeTransport(401), clock=clock)
    leak = Check(id="leak", kind="api", line="t", name="t", url="https://x/",
                 method="POST", live=LIVE_REACHABILITY,
                 reach_headers=(("Authorization", "Bearer x"),))
    with pytest.raises(UnsafeProbe):
        probe_one(leak, transport=FakeTransport(401), clock=clock)


def test_select_never_includes_writes_or_unconfirmed():
    sel = select(CATALOG, pages=True, reachability=True)
    assert all(c.live != LIVE_NONE and not c.writes and c.host_confirmed and c.url for c in sel)
    pages_only = select(CATALOG, pages=True, reachability=False)
    assert all(c.kind == "page" for c in pages_only) and len(pages_only) == 36


def test_probe_many_all_pages_with_fake(clock):
    t = FakeTransport(200)
    rs = probe_many(select(CATALOG, pages=True, reachability=False), transport=t, clock=clock)
    assert len(rs) == 36 and all(r.ok for r in rs)
    assert {c[0] for c in t.calls} == {"GET"}


# ---- 真实 urllib 传输，对本机测试服务器 ----

class _H(http.server.BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        _H.seen.append((self.path, dict(self.headers)))
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/target")
        elif self.path == "/missing":
            self.send_response(404)
        elif self.path == "/boom":
            self.send_response(503)
        else:
            self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()


@pytest.fixture(scope="module")
def local_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_urllib_transport_does_not_follow_redirect(local_server):
    _H.seen.clear()
    r = urllib_transport("GET", local_server + "/redir", None, {"User-Agent": USER_AGENT}, 5)
    assert r.status == 302 and r.location == "/target"
    assert [p for p, _ in _H.seen] == ["/redir"]
    assert _H.seen[0][1]["User-Agent"] == USER_AGENT


def test_urllib_transport_status_codes(local_server):
    assert urllib_transport("GET", local_server + "/", None, {}, 5).status == 200
    assert urllib_transport("GET", local_server + "/missing", None, {}, 5).status == 404
    assert urllib_transport("GET", local_server + "/boom", None, {}, 5).status == 503


def test_urllib_transport_connection_refused():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(OSError):
        urllib_transport("GET", f"http://127.0.0.1:{port}/", None, {}, 2)


# ---- HTTP 200 + 业务 401/403 信封（仅可达性） ----

ENV_401_KEY = '{"code":401,"data":"API Key 不能为空"}'.encode()
ENV_401_PARAM = '{"code":401,"data":"参数错误"}'.encode()
ENV_401_TOKEN = '{"code":401,"data":"认证权限失效，需检查token有效性"}'.encode()


@pytest.mark.parametrize("status,body,expected", [
    (200, ENV_401_KEY, REACHABLE_AUTH_REQUIRED),
    (200, ENV_401_PARAM, REACHABLE_AUTH_REQUIRED),
    (200, ENV_401_TOKEN, REACHABLE_AUTH_REQUIRED),
    (200, b'{"code":"403","msg":"forbidden"}', REACHABLE_AUTH_REQUIRED),
    (200, b'{"code":403}', REACHABLE_AUTH_REQUIRED),
    (200, b'{"code":" 401 "}', REACHABLE_AUTH_REQUIRED),
    (400, b'{"code":401}', REACHABLE_AUTH_REQUIRED),   # 有响应 + 信封 401
    (200, b'{"code":0,"data":{"ok":true}}', REACHABLE),
    (200, b'{"code":200,"data":"ok"}', REACHABLE),
    (200, b'{"code":"abc"}', REACHABLE),
    (200, b'{"code":true}', REACHABLE),
    (200, b'{"code":4010}', REACHABLE),
    (200, b'{"status":401}', REACHABLE),              # 只认 code 字段
    (200, b'[401]', REACHABLE),
    (200, b'<html>401 Unauthorized</html>', REACHABLE),
    (200, b'{"code":401', REACHABLE),                 # 截断/坏 JSON
    (200, b'\xff\xfe\x00', REACHABLE),                # 非 UTF-8
    (200, b'', REACHABLE),
    (200, None, REACHABLE),                           # 未读/读体失败
    (401, None, REACHABLE_AUTH_REQUIRED),
    (401, b'', REACHABLE_AUTH_REQUIRED),
    (401, b'{"code":0}', REACHABLE_AUTH_REQUIRED),
    (403, b'<html>forbidden</html>', REACHABLE_AUTH_REQUIRED),
    (500, ENV_401_KEY, FAILURE),                      # 5xx 优先，正文不救
    (502, None, FAILURE), (503, b'{"code":403}', FAILURE),
    (None, ENV_401_KEY, FAILURE),
])
def test_classify_reachability_envelope(status, body, expected):
    assert classify_reachability(status, body) == expected


@pytest.mark.parametrize("body,code", [
    (ENV_401_KEY, 401), (b'{"code":"403"}', 403), (b'{"code":0}', 0),
    (b'{"x":1}', None), (b'nope', None), (b'', None), (None, None),
])
def test_envelope_code(body, code):
    assert envelope_code(body) == code


@pytest.mark.parametrize("cid,body", [
    ("api.serp.request", ENV_401_KEY),
    ("api.scraping.builder", ENV_401_PARAM),
    ("api.unlocker.request", ENV_401_TOKEN),
])
def test_probe_http200_auth_envelope_is_auth_required(cid, body, clock):
    t = FakeTransport(200, body=body)
    r = probe_one(by_id()[cid], transport=t, clock=clock)
    assert (r.mode, r.outcome, r.status, r.biz_code) == (
        MODE_REACHABILITY, REACHABLE_AUTH_REQUIRED, 200, 401)
    method, _, req_body, headers, _ = t.calls[0]
    # 探测请求本身不变：无凭证、空 body
    assert method == "POST" and req_body == b""
    assert not FORBIDDEN_HEADERS & {k.lower() for k in headers}
    assert t.max_bodies == [MAX_BODY_BYTES] and MAX_BODY_BYTES == 4096


def test_probe_http200_string_403_envelope(clock):
    r = probe_one(by_id()["api.serp.request"],
                  transport=FakeTransport(200, body=b'{"code":"403","data":"x"}'), clock=clock)
    assert r.outcome == REACHABLE_AUTH_REQUIRED and r.biz_code == 403


@pytest.mark.parametrize("body", [b'{"code":0,"data":"ok"}', b"plain text", b"", None])
def test_probe_http200_other_body_is_reachable(body, clock):
    r = probe_one(by_id()["api.serp.request"], transport=FakeTransport(200, body=body),
                  clock=clock)
    assert r.outcome == REACHABLE and r.mode == MODE_REACHABILITY


def test_probe_reachability_only_reads_small_head(clock):
    big = b'{"code":200,"data":"' + b"x" * 100_000 + b'"}'
    r = probe_one(by_id()["api.serp.request"], transport=FakeTransport(200, body=big),
                  clock=clock)
    assert r.outcome == REACHABLE  # 截断后不是合法 JSON → 可达


@pytest.mark.parametrize("body", [None, b"", ENV_401_KEY])
def test_probe_http401_still_auth_required(body, clock):
    r = probe_one(by_id()["api.webapi.search"], transport=FakeTransport(401, body=body),
                  clock=clock)
    assert r.outcome == REACHABLE_AUTH_REQUIRED


@pytest.mark.parametrize("status", [500, 502, 503, 504])
def test_probe_reachability_5xx_still_failure(status, clock):
    r = probe_one(by_id()["api.serp.request"], transport=FakeTransport(status, body=ENV_401_KEY),
                  clock=clock)
    assert r.outcome == FAILURE and r.is_5xx


@pytest.mark.parametrize("body", [ENV_401_KEY, b'{"code":"403"}', b"<html>whatever</html>"])
def test_page_ignores_body_even_with_auth_envelope(body, clock):
    t = FakeTransport(200, body=body)
    r = probe_one(by_id()["page.www.home"], transport=t, clock=clock)
    assert (r.mode, r.outcome, r.biz_code) == (MODE_PAGE, SUCCESS, None)
    assert t.max_bodies == [0]  # 页面不请求正文


def test_page_classifier_has_no_body_parameter():
    import inspect
    assert list(inspect.signature(classify_page).parameters) == ["status"]


def test_mcp_sse_never_reads_body(clock):
    t = FakeTransport(200, body=b'{"code":401}')
    r = probe_one(by_id()["api.mcp.sse"], transport=t, clock=clock)
    assert t.max_bodies == [0] and r.outcome == REACHABLE and r.biz_code is None


def test_envelope_reachability_records_excluded_from_thresholds(clock):
    from dataify_monitor.evaluator import evaluate
    from dataify_monitor.ledger import FakeClock
    c = by_id()["api.serp.request"]
    fc = FakeClock(clock.now())
    rs = []
    for i in range(20):
        rs.append(probe_one(c, transport=FakeTransport(200, body=ENV_401_KEY), clock=fc))
        rs.append(probe_one(c, transport=FakeTransport(503), clock=fc))
        fc.advance(10)
    assert {r.mode for r in rs} == {MODE_REACHABILITY}
    assert sum(r.outcome == REACHABLE_AUTH_REQUIRED for r in rs) == 20
    assert sum(r.is_5xx for r in rs) == 20
    # 全是 reachability：既不触发成功率 <80%，也不触发 5xx 连续/占比
    assert evaluate(c, rs, fc.now()) == []


# ---- 真实 urllib 传输：正文前段读取 ----

class _BodyH(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, ctype="application/json; charset=utf-8"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        if self.path == "/env401":
            self._send(200, ENV_401_KEY)
        elif self.path == "/big":
            self._send(200, b"a" * 50_000, "text/plain")
        elif self.path == "/http401":
            self._send(401, b'{"code":401}')
        else:
            self._send(200, b'{"code":0}')

    def do_GET(self):  # 模拟 SSE：发头后不结束
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(b"event: endpoint\ndata: /x\n\n")
        self.wfile.flush()


@pytest.fixture(scope="module")
def body_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _BodyH)
    srv.daemon_threads = True
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_urllib_transport_reads_body_head(body_server):
    r = urllib_transport("POST", body_server + "/env401", b"", {}, 5, MAX_BODY_BYTES)
    assert r.status == 200 and r.body == ENV_401_KEY
    assert classify_reachability(r.status, r.body) == REACHABLE_AUTH_REQUIRED
    big = urllib_transport("POST", body_server + "/big", b"", {}, 5, MAX_BODY_BYTES)
    assert len(big.body) == MAX_BODY_BYTES
    e = urllib_transport("POST", body_server + "/http401", b"", {}, 5, MAX_BODY_BYTES)
    assert e.status == 401 and e.body == b'{"code":401}'


def test_urllib_transport_default_reads_no_body(body_server):
    assert urllib_transport("POST", body_server + "/env401", b"", {}, 5).body is None


def test_urllib_transport_never_reads_event_stream(body_server):
    r = urllib_transport("GET", body_server + "/sse", None, {}, 5, MAX_BODY_BYTES)
    assert r.status == 200 and r.body is None
