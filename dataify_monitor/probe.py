"""探测执行：页面 GET 与无凭证可达性探测。

安全约束在代码里强制，而不是只写在文档里：
- 只执行目录中 live 字段允许的方式；
- 永不携带 Authorization / Cookie；
- 写操作、Host 未确认、无 URL 的检查一律拒绝 live；
- 不跟随重定向（3xx 本身即判页面成功），读响应头后即关闭；
- 例外：非 GET 的可达性探测最多读前 MAX_BODY_BYTES 字节正文，只用于识别
  「HTTP 200 + 业务 401/403 信封」；页面与 MCP /sse（GET）永不读正文。
"""

from __future__ import annotations

import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

try:
    import httpx as _httpx
except ImportError:  # pragma: no cover
    _httpx = None  # type: ignore[assignment]

from . import USER_AGENT
from .catalog import LIVE_PAGE_GET, LIVE_REACHABILITY, PAGE, Check
from .ledger import (FAILURE, MODE_PAGE, MODE_REACHABILITY, REACHABLE,
                     REACHABLE_AUTH_REQUIRED, SUCCESS, Clock, ProbeResult,
                     SystemClock)

PAGE_TIMEOUT_S = 15.0   # 探测超时（不是产品功能 timeout_ms）
REACH_TIMEOUT_S = 10.0
MAX_BODY_BYTES = 4096  # 可达性只读正文前 4KiB，不读完大包
MAX_HEAD_CHARS = 512   # 落盘/AI 摘要保留脱敏响应前段上限
FORBIDDEN_HEADERS = {"authorization", "cookie", "proxy-authorization", "x-api-key", "token"}

_SECRET_RE = re.compile(
    r"(?i)(bearer\s+[a-z0-9._\-]{8,}|(?:api[_-]?key|token|password|secret|signature|sig)\s*[:=]\s*['\"]?[^\s'\"&,;}{]{6,})"
)


def sanitize_head(raw: bytes | str | None, limit: int = MAX_HEAD_CHARS) -> str | None:
    """截取并脱敏响应前段文本，严禁凭据进入账本、日志或 AI 摘要。"""
    if raw is None:
        return None
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    else:
        text = str(raw)
    text = text.strip()
    if not text:
        return None
    cleaned = _SECRET_RE.sub("[REDACTED]", text)
    cleaned = re.sub(r"https?://[^/\s:@]+:[^/\s:@]+@", "https://[REDACTED]@", cleaned)
    return cleaned[:limit]


class UnsafeProbe(Exception):
    pass


@dataclass(frozen=True)
class HttpResponse:
    status: int
    location: str | None = None
    body: bytes | None = None  # 最多前 max_body 字节；未读/读失败为 None
    headers: tuple[tuple[str, str], ...] = ()

    def header(self, name: str) -> str | None:
        target = name.lower()
        for k, v in self.headers:
            if k.lower() == target:
                return v
        return None


# transport(method, url, body, headers, timeout, max_body) -> HttpResponse；网络错误抛异常
# max_body=0 表示不读正文（页面、SSE）。
Transport = Callable[[str, str, bytes | None, dict, float, int], HttpResponse]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # 让 3xx 以 HTTPError 形式返回，由调用方记录状态码


_OPENER = urllib.request.build_opener(_NoRedirect)
_HTTPX_LOCK = threading.Lock()
_HTTPX_CLIENTS: dict[bool, object] = {}


def get_httpx_client(*, follow_redirects: bool = False):
    """获取进程级复用的 httpx 连接池客户端（Keep-Alive 复用，线程安全）。"""
    if _httpx is None:
        return None
    cli = _HTTPX_CLIENTS.get(follow_redirects)
    if cli is not None:
        return cli
    with _HTTPX_LOCK:
        cli = _HTTPX_CLIENTS.get(follow_redirects)
        if cli is None:
            cli = _httpx.Client(
                follow_redirects=follow_redirects,
                limits=_httpx.Limits(max_connections=100, max_keepalive_connections=30, keepalive_expiry=30.0),
                http2=False,
            )
            _HTTPX_CLIENTS[follow_redirects] = cli
        return cli


def httpx_transport(
    method: str,
    url: str,
    body: bytes | None,
    headers: dict,
    timeout: float,
    max_body: int = 0,
    *,
    follow_redirects: bool = False,
) -> HttpResponse:
    """基于 httpx 连接池的 HTTP 传输实现（流式截断读体，避免大包撑爆内存）。"""
    cli = get_httpx_client(follow_redirects=follow_redirects)
    if cli is None:
        return _urllib_raw_transport(method, url, body, headers, timeout, max_body)
    try:
        with cli.stream(method, url, content=body, headers=headers, timeout=timeout) as resp:
            loc = resp.headers.get("location")
            hdrs = tuple((k, v) for k, v in resp.headers.items())
            raw: bytes | None = None
            ctype = (resp.headers.get("content-type") or "").lower()
            if max_body > 0 and not ctype.startswith("text/event-stream"):
                chunks: list[bytes] = []
                got = 0
                try:
                    for chunk in resp.iter_bytes():
                        if not chunk:
                            continue
                        need = max_body - got
                        if len(chunk) >= need:
                            chunks.append(chunk[:need])
                            got += need
                            break
                        chunks.append(chunk)
                        got += len(chunk)
                    raw = b"".join(chunks)
                except Exception:  # noqa: BLE001 - 读体失败仍按「有响应」处理
                    raw = b"".join(chunks) if chunks else None
            return HttpResponse(resp.status_code, loc, raw, hdrs)
    except _httpx.TimeoutException as exc:
        raise TimeoutError(str(exc)) from exc
    except _httpx.HTTPError as exc:
        msg = str(exc)
        low = msg.lower()
        if "ssl" in low or "certificate" in low or "tls" in low:
            raise ssl.SSLError(msg) from exc
        raise OSError(msg) from exc


def _read_head(fp, headers, max_body: int) -> bytes | None:
    """只读前 max_body 字节；事件流不读；读失败返回 None（不影响状态码判定）。"""
    if max_body <= 0 or fp is None:
        return None
    ctype = (headers.get("Content-Type") or "") if headers else ""
    if ctype.lower().startswith("text/event-stream"):
        return None
    try:
        return fp.read(max_body)
    except Exception:  # noqa: BLE001 - 读体失败按「有响应」处理
        return None


def _urllib_raw_transport(method: str, url: str, body: bytes | None, headers: dict,
                          timeout: float, max_body: int = 0) -> HttpResponse:
    req = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            hdrs = tuple((k, v) for k, v in resp.headers.items()) if resp.headers else ()
            return HttpResponse(resp.status, resp.headers.get("Location"),
                                _read_head(resp, resp.headers, max_body), hdrs)
    except urllib.error.HTTPError as e:
        try:
            loc = e.headers.get("Location") if e.headers else None
            hdrs = tuple((k, v) for k, v in e.headers.items()) if e.headers else ()
            head = _read_head(e, e.headers, max_body)
        finally:
            e.close()
        return HttpResponse(e.code, loc, head, hdrs)


def urllib_transport(method: str, url: str, body: bytes | None, headers: dict,
                     timeout: float, max_body: int = 0) -> HttpResponse:
    """默认 HTTP 传输（优先走 httpx 连接池，无 httpx 时回退 urllib）。"""
    return httpx_transport(method, url, body, headers, timeout, max_body, follow_redirects=False)


def classify_page(status: int | None) -> str:
    """页面：2xx/3xx 成功；4xx/5xx/超时/连接失败均为失败。"""
    if status is not None and 200 <= status <= 399:
        return SUCCESS
    return FAILURE


def envelope_code(body: bytes | None) -> int | None:
    """从正文前段解析业务码 {"code": 401} / {"code": "403"}；解析不了返回 None。"""
    if not body:
        return None
    try:
        doc = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    code = doc.get("code")
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return code
    if isinstance(code, str) and code.strip().isdigit():
        return int(code.strip())
    return None


def classify_reachability(status: int | None, body: bytes | None = None) -> str:
    """无凭证可达性：超时/连接失败/5xx 失败；HTTP 401/403 或业务信封 code 401/403
    可达需凭证；其他有响应（含非 JSON、空正文、读体失败）即可达。"""
    if status is None or 500 <= status <= 599:
        return FAILURE
    if status in (401, 403):
        return REACHABLE_AUTH_REQUIRED
    if envelope_code(body) in (401, 403):
        return REACHABLE_AUTH_REQUIRED
    return REACHABLE


def _headers(check: Check) -> dict:
    h = {"User-Agent": USER_AGENT}
    for k, v in check.reach_headers:
        h[k] = v
    bad = FORBIDDEN_HEADERS & {k.lower() for k in h}
    if bad:
        raise UnsafeProbe(f"{check.id}: forbidden headers {bad}")
    return h


def _assert_safe(check: Check, mode: str) -> None:
    if not check.url or not check.host_confirmed or check.writes:
        raise UnsafeProbe(f"{check.id}: live not allowed (url/host/writes)")
    if check.live != mode:
        raise UnsafeProbe(f"{check.id}: live mode {check.live!r} != requested {mode!r}")
    if "dataify-dev.com" in check.url:
        raise UnsafeProbe(f"{check.id}: test env out of scope")


def _classify_error_class(status: int | None, err: str | None, outcome: str) -> str:
    if outcome in (SUCCESS, REACHABLE, REACHABLE_AUTH_REQUIRED):
        return "ok"
    if err:
        if err.startswith("timeout:"):
            return "timeout"
        if err.startswith("tls_error:"):
            return "tls"
        return "transport"
    if status is not None:
        if 500 <= status <= 599:
            return "http_5xx"
        if status == 429:
            return "rate_limited"
        if 400 <= status <= 499:
            return "http_4xx"
    return "transport"


def _do_transport(transport: Transport, method: str, url: str, body: bytes | None,
                  headers: dict, timeout: float, max_body: int
                  ) -> tuple[int | None, str | None, bytes | None, str | None]:
    try:
        resp = transport(method, url, body, headers, timeout, max_body)
        return resp.status, resp.location, resp.body, None
    except (socket.timeout, TimeoutError) as e:
        return None, None, None, f"timeout: {e}"
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return None, None, None, f"timeout: {reason}"
        if isinstance(reason, ssl.SSLError):
            return None, None, None, f"tls_error: {reason}"
        return None, None, None, f"connect_error: {reason}"
    except ssl.SSLError as e:
        return None, None, None, f"tls_error: {e}"
    except OSError as e:
        return None, None, None, f"connect_error: {e}"


def probe_one(check: Check, *, transport: Transport = urllib_transport,
              clock: Clock | None = None, timeout: float | None = None,
              page_retries: int = 0, retry_backoff_s: float = 0.8,
              sleep_fn: Callable[[float], None] = time.sleep) -> ProbeResult:
    clock = clock or SystemClock()
    if check.live == LIVE_PAGE_GET:
        _assert_safe(check, LIVE_PAGE_GET)
        method, body, mode = "GET", None, MODE_PAGE
        headers = {"User-Agent": USER_AGENT}
        timeout = timeout or PAGE_TIMEOUT_S
        max_body = 0  # 页面一律不看正文
        retries = max(0, int(page_retries))
    elif check.live == LIVE_REACHABILITY:
        _assert_safe(check, LIVE_REACHABILITY)
        method, body, mode = check.method, check.reach_body, MODE_REACHABILITY
        headers = _headers(check)
        timeout = timeout or REACH_TIMEOUT_S
        # GET（MCP /sse）只读响应头即关闭，不读事件流正文
        max_body = 0 if method.upper() == "GET" else MAX_BODY_BYTES
        retries = 0
    else:
        raise UnsafeProbe(f"{check.id}: live={check.live!r} has no live probe")

    ts = clock.now()
    t0 = time.monotonic()
    status, loc, rbody, err = _do_transport(transport, method, check.url, body, headers,
                                            timeout, max_body)
    # 仅对只读页面 GET 的瞬时网络/TLS 抖动做有限重试（HTTP 4xx/5xx 不重试，POST 永不重试）
    attempts = 0
    while mode == MODE_PAGE and status is None and err is not None and attempts < retries:
        attempts += 1
        if retry_backoff_s > 0:
            sleep_fn(retry_backoff_s)
        status, loc, rbody, err = _do_transport(transport, method, check.url, body, headers,
                                                timeout, max_body)
    latency = round((time.monotonic() - t0) * 1000, 1)
    if mode == MODE_PAGE:
        outcome, biz = classify_page(status), None
    else:
        outcome = classify_reachability(status, rbody)
        biz = envelope_code(rbody) if status is not None else None
    err_cls = _classify_error_class(status, err, outcome)
    head = sanitize_head(rbody) if rbody is not None else None
    return ProbeResult(check_id=check.id, kind=check.kind, mode=mode, ts=ts,
                       outcome=outcome, status=status, latency_ms=latency, error=err,
                       url=check.url, method=method, location=loc, biz_code=biz,
                       error_class=err_cls, response_head=head)


def select(checks: list[Check], *, pages: bool, reachability: bool) -> list[Check]:
    out = []
    for c in checks:
        if pages and c.kind == PAGE and c.live == LIVE_PAGE_GET:
            out.append(c)
        elif reachability and c.live == LIVE_REACHABILITY:
            out.append(c)
    return out


def probe_many(checks: list[Check], *, transport: Transport = urllib_transport,
               clock: Clock | None = None, workers: int = 4,
               page_retries: int = 0, retry_backoff_s: float = 0.8) -> list[ProbeResult]:
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        return list(ex.map(
            lambda c: probe_one(c, transport=transport, clock=clock,
                                page_retries=page_retries, retry_backoff_s=retry_backoff_s),
            checks,
        ))
