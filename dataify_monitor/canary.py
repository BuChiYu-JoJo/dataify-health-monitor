"""受控业务金丝雀探针（覆盖全部 5 条采集 API + MCP + 网页监控只读）。

严格遵循 Dataify 实测契约与计费安全红线：
1. 默认绝不自动发出付费请求：必须显式开启 enable_canary 且提供环境变量 DATAIFY_CANARY_TOKEN；
2. 每条付费探针发出前必过 BudgetGuard 硬预算闸门，超额自动跳过并产出熔断事件；
3. 付费探针（同步 & 异步 POST /builder）严禁自动重试提交，杜绝重复扣费；
4. 异步采集（网页采集 / 视频采集）强制单条输入（len(spider_parameters) == 1），
   提交后轮询任务终态，记录 task_id 与端到端耗时；
5. 401 / 402 / 余额不足 / Token 失效归类为 auth_or_quota，与平台故障清晰隔离；
6. 所有响应前段落盘前强制脱敏，凭据永不写入账本或告警。
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from . import USER_AGENT
from .catalog import API
from .ledger import FAILURE, MODE_BUSINESS, SUCCESS, Clock, ProbeResult, SystemClock
from .policy import CanaryPolicy, estimate_daily_cost
from .probe import HttpResponse, httpx_transport, sanitize_head
from .storage import BudgetGuard

# 生产默认基址（可通过 base_urls 覆盖以指向本机 Mock Server 测试）
DEFAULT_BASE_URLS = {
    "scraper": "https://scraperapi.dataify.com",
    "unlocker": "https://webunlocker.dataify.com",
    "aiwebapi": "https://aiwebapi.dataify.com",
    "mcp": "https://mcp.dataify.com",
    "api": "https://api.dataify.com",
}

SYNC_TIMEOUT_S = 35.0
UNLOCKER_TIMEOUT_S = 45.0
SUBMIT_TIMEOUT_S = 45.0
POLL_HTTP_TIMEOUT_S = 20.0
MAX_CANARY_READ_BYTES = 256 * 1024  # 足够解析响应，避免 2MB+ 大包撑爆内存

# transport(method, url, body, headers, timeout) -> HttpResponse
CanaryTransport = Callable[[str, str, bytes | None, dict, float], HttpResponse]


def default_canary_transport(method: str, url: str, body: bytes | None,
                             headers: dict, timeout: float) -> HttpResponse:
    return httpx_transport(
        method, url, body, headers, timeout,
        max_body=MAX_CANARY_READ_BYTES, follow_redirects=True,
    )


def _send(transport: CanaryTransport, method: str, url: str, body: bytes | None,
          headers: dict, timeout: float) -> tuple[int | None, bytes | None, str | None]:
    try:
        resp = transport(method, url, body, headers, timeout)
        return resp.status, resp.body, None
    except (socket.timeout, TimeoutError) as e:
        return None, None, f"timeout: {e}"
    except urllib.error.URLError as e:
        reason = e.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return None, None, f"timeout: {reason}"
        if isinstance(reason, ssl.SSLError):
            return None, None, f"tls_error: {reason}"
        return None, None, f"connect_error: {reason}"
    except ssl.SSLError as e:
        return None, None, f"tls_error: {e}"
    except OSError as e:
        return None, None, f"connect_error: {e}"


def _parse_json(raw: bytes | None):
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None


def _unwrap_double_json(payload):
    """Bing / DuckDuckGo 响应可能是带引号的二次 JSON 字符串。"""
    if isinstance(payload, str):
        try:
            inner = json.loads(payload)
            if isinstance(inner, dict):
                return inner
        except ValueError:
            return payload
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, str) and data.strip().startswith("{"):
            try:
                inner = json.loads(data)
                if isinstance(inner, dict) and payload.get("code") in (None, 200):
                    merged = dict(payload)
                    merged.update(inner)
                    return merged
            except ValueError:
                pass
    return payload


def _normalize_biz_code(val) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    s = str(val).strip()
    if s.isdigit():
        return int(s)
    up = s.upper()
    if up in ("SUCCESS", "OK"):
        return 200
    if "RATE" in up or "LIMIT" in up:
        return 429
    if "AUTH" in up or "UNAUTHORIZED" in up or "TOKEN" in up or "FORBIDDEN" in up:
        return 401
    if "QUOTA" in up or "BALANCE" in up or "INSUFFICIENT" in up or "CREDIT" in up:
        return 402
    if "TIMEOUT" in up:
        return 504
    if "INTERNAL" in up or "SERVER" in up:
        return 500
    if "INVALID" in up or "BAD" in up:
        return 400
    return None


def _is_auth_or_quota(http_status: int | None, biz_code: int | None, message: str = "") -> bool:
    if http_status in (401, 402, 403) or biz_code in (401, 402, 403):
        return True
    low = (message or "").lower()
    keywords = (
        "api key", "token", "认证", "鉴权", "权限失效", "unauthorized", "forbidden",
        "余额不足", "积分不足", "insufficient", "quota exceeded", "balance",
    )
    return any(k in low for k in keywords)


def _net_error_class(err: str) -> str:
    if err.startswith("timeout:"):
        return "timeout"
    if err.startswith("tls_error:"):
        return "tls"
    return "transport"


def _http_error_class(status: int, biz_code: int | None, msg: str) -> str:
    if _is_auth_or_quota(status, biz_code, msg):
        return "auth_or_quota"
    if status == 429 or biz_code == 429:
        return "rate_limited"
    if 500 <= status <= 599:
        return "http_5xx"
    if biz_code in (500, 502, 503, 504):
        return "biz_5xx"
    return "http_4xx"


def _extract_msg(payload) -> str:
    if not isinstance(payload, dict):
        return ""
    msg = payload.get("message") or payload.get("msg") or ""
    if not msg and isinstance(payload.get("data"), str):
        msg = payload["data"]
    return str(msg)


# ---------------- 单项金丝雀探针实现 ----------------

def probe_serp(params: dict, token: str, base_urls: dict, transport: CanaryTransport,
               clock: Clock, estimated_cost: float) -> ProbeResult:
    url = base_urls["scraper"].rstrip("/") + "/request"
    body_map = dict(params)
    body_map.setdefault("engine", "google")
    body_map.setdefault("json", "1")
    body_map.setdefault("no_cache", "true")
    encoded = urllib.parse.urlencode({k: str(v) for k, v in body_map.items()}).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": f"Bearer {token}",
    }
    ts, t0 = clock.now(), time.monotonic()
    status, raw, err = _send(transport, "POST", url, encoded, headers, SYNC_TIMEOUT_S)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)
    if err:
        return ProbeResult("api.serp.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=err, url=url, method="POST",
                           error_class=_net_error_class(err), response_head=head)
    payload = _unwrap_double_json(_parse_json(raw))
    biz_code = _normalize_biz_code(payload.get("code")) if isinstance(payload, dict) else None
    msg = _extract_msg(payload)
    if status is None or status >= 400:
        return ProbeResult("api.serp.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=msg or f"HTTP {status}",
                           url=url, method="POST", biz_code=biz_code,
                           error_class=_http_error_class(status or 0, biz_code, msg),
                           response_head=head)
    if not isinstance(payload, dict):
        return ProbeResult("api.serp.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error="响应非 JSON 对象",
                           url=url, method="POST", error_class="parse_error", response_head=head)
    # 兼容 Bing/DuckDuckGo 无 code 字段，看 search_metadata.status
    if biz_code is None and isinstance(payload.get("search_metadata"), dict):
        st = str(payload["search_metadata"].get("status") or "").lower()
        biz_code = 200 if st == "success" else 400
    if biz_code != 200:
        if _is_auth_or_quota(status, biz_code, msg):
            ecls = "auth_or_quota"
        elif biz_code == 429:
            ecls = "rate_limited"
        elif biz_code in (500, 502, 503, 504):
            ecls = "biz_5xx"
        elif biz_code in (300, 400):
            ecls = "upstream"
        else:
            ecls = "biz_4xx" if biz_code is not None else "parse_error"
        return ProbeResult("api.serp.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency,
                           error=msg or f"SERP biz_code={biz_code}", url=url, method="POST",
                           biz_code=biz_code, error_class=ecls, response_head=head)
    inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    results = None
    for key in ("organic", "organic_results", "local_results", "results", "items"):
        if isinstance(inner.get(key), list):
            results = inner[key]
            break
    count = len(results) if isinstance(results, list) else 1
    return ProbeResult("api.serp.request", API, MODE_BUSINESS, ts, SUCCESS,
                       status=status, latency_ms=latency, url=url, method="POST",
                       biz_code=200, error_class="ok", response_head=head,
                       result_count=count, estimated_cost=estimated_cost)


def probe_unlocker(params: dict, token: str, base_urls: dict, transport: CanaryTransport,
                   clock: Clock, estimated_cost: float) -> ProbeResult:
    url = base_urls["unlocker"].rstrip("/") + "/request"
    body_map = {k: str(v) for k, v in params.items()}
    body_map.setdefault("type", "html")
    body_map.setdefault("isjson", "1")
    encoded = json.dumps(body_map, ensure_ascii=False).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    ts, t0 = clock.now(), time.monotonic()
    status, raw, err = _send(transport, "POST", url, encoded, headers, UNLOCKER_TIMEOUT_S)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)
    if err:
        return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=err, url=url, method="POST",
                           error_class=_net_error_class(err), response_head=head)
    payload = _parse_json(raw)
    biz_code = _normalize_biz_code(payload.get("code")) if isinstance(payload, dict) else None
    msg = _extract_msg(payload)
    if status is None or status >= 400:
        return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=msg or f"HTTP {status}",
                           url=url, method="POST", biz_code=biz_code,
                           error_class=_http_error_class(status or 0, biz_code, msg),
                           response_head=head)
    if not isinstance(payload, dict) or biz_code is None:
        return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error="响应缺少业务 code",
                           url=url, method="POST", error_class="parse_error", response_head=head)
    if biz_code != 200:
        if _is_auth_or_quota(status, biz_code, msg):
            ecls = "auth_or_quota"
        elif biz_code in (500, 502, 503, 504):
            ecls = "biz_5xx"
        elif biz_code in (0, 300):
            ecls = "upstream"
        elif biz_code == 429:
            ecls = "rate_limited"
        else:
            ecls = "biz_4xx"
        return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency,
                           error=msg or f"Unlocker biz_code={biz_code}", url=url, method="POST",
                           biz_code=biz_code, error_class=ecls, response_head=head)
    has_content = bool(payload.get("html") or payload.get("png"))
    if not has_content:
        return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error="code=200 但无 html/png 内容",
                           url=url, method="POST", biz_code=200, error_class="upstream",
                           response_head=head, result_count=0)
    return ProbeResult("api.unlocker.request", API, MODE_BUSINESS, ts, SUCCESS,
                       status=status, latency_ms=latency, url=url, method="POST",
                       biz_code=200, error_class="ok", response_head=head,
                       result_count=1, estimated_cost=estimated_cost)


def probe_webapi_search(params: dict, token: str, base_urls: dict, transport: CanaryTransport,
                        clock: Clock, estimated_cost: float) -> ProbeResult:
    url = base_urls["aiwebapi"].rstrip("/") + "/search"
    form = {}
    for k, v in params.items():
        if isinstance(v, (list, dict)):
            form[k] = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        elif isinstance(v, bool):
            form[k] = "true" if v else "false"
        else:
            form[k] = str(v)
    form.setdefault("unique_id", "search_web")
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": f"Bearer {token}",
    }
    ts, t0 = clock.now(), time.monotonic()
    status, raw, err = _send(transport, "POST", url, encoded, headers, SYNC_TIMEOUT_S)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)
    if err:
        return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=err, url=url, method="POST",
                           error_class=_net_error_class(err), response_head=head)
    payload = _parse_json(raw)
    if status is not None and status >= 400:
        biz_code = _normalize_biz_code(payload.get("code")) if isinstance(payload, dict) else None
        msg = _extract_msg(payload) or f"HTTP {status}"
        return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=msg, url=url, method="POST",
                           biz_code=biz_code,
                           error_class=_http_error_class(status, biz_code, msg),
                           response_head=head)
    # 实测：Web API search 成功直接返回裸数组
    if isinstance(payload, list):
        if len(payload) == 0:
            return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, FAILURE,
                               status=status, latency_ms=latency, error="search 返回空数组",
                               url=url, method="POST", biz_code=200, error_class="upstream",
                               response_head=head, result_count=0)
        return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, SUCCESS,
                           status=status, latency_ms=latency, url=url, method="POST",
                           biz_code=200, error_class="ok", response_head=head,
                           result_count=len(payload), estimated_cost=estimated_cost)
    if isinstance(payload, dict):
        biz_code = _normalize_biz_code(payload.get("code"))
        msg = _extract_msg(payload)
        if payload.get("success") is False or (biz_code is not None and biz_code != 200):
            if _is_auth_or_quota(status, biz_code, msg):
                ecls = "auth_or_quota"
            elif biz_code == 429:
                ecls = "rate_limited"
            elif biz_code in (500, 502, 503, 504):
                ecls = "biz_5xx"
            else:
                ecls = "biz_4xx"
            return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, FAILURE,
                               status=status, latency_ms=latency,
                               error=msg or f"Web API code={payload.get('code')}",
                               url=url, method="POST", biz_code=biz_code,
                               error_class=ecls, response_head=head)
        data = payload.get("data")
        if isinstance(data, list) and len(data) > 0:
            return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, SUCCESS,
                               status=status, latency_ms=latency, url=url, method="POST",
                               biz_code=200, error_class="ok", response_head=head,
                               result_count=len(data), estimated_cost=estimated_cost)
    return ProbeResult("api.webapi.search", API, MODE_BUSINESS, ts, FAILURE,
                       status=status, latency_ms=latency, error="Web API 响应结构异常",
                       url=url, method="POST", error_class="parse_error", response_head=head)


def probe_mcp_http(params: dict, token: str, base_urls: dict, transport: CanaryTransport,
                   clock: Clock, estimated_cost: float = 0.0) -> ProbeResult:
    url = base_urls["mcp"].rstrip("/") + "/mcp"
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    init_body = json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26", "capabilities": {},
            "clientInfo": {"name": "DataifyHealthMonitor", "version": "0.2"},
        },
    }).encode("utf-8")
    ts, t0 = clock.now(), time.monotonic()
    session_id = None
    try:
        init_resp = transport("POST", url, init_body, headers, SYNC_TIMEOUT_S)
        status, raw, err = init_resp.status, init_resp.body, None
        session_id = init_resp.header("Mcp-Session-Id") if hasattr(init_resp, "header") else None
    except Exception as e:  # noqa: BLE001
        status, raw, err = None, None, f"connect_error: {e}"
    if err:
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                           error=err, url=url, method="POST",
                           error_class=_net_error_class(err), response_head=sanitize_head(raw))
    if status is None or status >= 400:
        msg = _extract_msg(_parse_json(raw)) or f"HTTP {status}"
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                           error=msg, url=url, method="POST",
                           error_class=_http_error_class(status or 0, None, msg),
                           response_head=sanitize_head(raw))
    # 再发只读 tools/list 验证工具注册表完好（透传 Mcp-Session-Id 兼容有状态 Streamable HTTP）
    list_headers = dict(headers)
    if session_id:
        list_headers["Mcp-Session-Id"] = session_id
    list_body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode("utf-8")
    status2, raw2, err2 = _send(transport, "POST", url, list_body, list_headers, SYNC_TIMEOUT_S)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head2 = sanitize_head(raw2)
    if err2:
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status2, latency_ms=latency, error=f"tools/list {err2}",
                           url=url, method="POST", error_class=_net_error_class(err2),
                           response_head=head2)
    if status2 is None or status2 >= 400:
        msg = _extract_msg(_parse_json(raw2)) or f"tools/list HTTP {status2}"
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status2, latency_ms=latency, error=msg, url=url, method="POST",
                           error_class=_http_error_class(status2 or 0, None, msg),
                           response_head=head2)
    # 兼容 JSON 与 SSE data: 行
    doc = _parse_json(raw2)
    if doc is None and raw2:
        for line in raw2.decode("utf-8", errors="replace").splitlines():
            if line.startswith("data:"):
                doc = _parse_json(line[5:].strip().encode("utf-8"))
                if isinstance(doc, dict):
                    break
    if isinstance(doc, dict) and "error" in doc:
        err_obj = doc["error"]
        code = _normalize_biz_code(err_obj.get("code")) if isinstance(err_obj, dict) else None
        msg = str(err_obj.get("message") if isinstance(err_obj, dict) else err_obj)
        ecls = "auth_or_quota" if _is_auth_or_quota(status2, code, msg) else "biz_4xx"
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status2, latency_ms=latency, error=msg, url=url, method="POST",
                           biz_code=code, error_class=ecls, response_head=head2)
    tools = (doc.get("result") or {}).get("tools") if isinstance(doc, dict) else None
    count = len(tools) if isinstance(tools, list) else 0
    if count <= 0:
        return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, FAILURE,
                           status=status2, latency_ms=latency, error="MCP tools/list 返回空列表",
                           url=url, method="POST", biz_code=200, error_class="upstream",
                           response_head=head2, result_count=0)
    return ProbeResult("api.mcp.http", API, MODE_BUSINESS, ts, SUCCESS,
                       status=status2, latency_ms=latency, url=url, method="POST",
                       biz_code=200, error_class="ok", response_head=head2,
                       result_count=count, estimated_cost=0.0)


def probe_watch_jobs_list(params: dict, token: str, base_urls: dict, transport: CanaryTransport,
                          clock: Clock, estimated_cost: float = 0.0) -> ProbeResult:
    url = base_urls["aiwebapi"].rstrip("/") + "/watch/jobs/list"
    payload_in = {"page": int(params.get("page", 1)), "page_size": int(params.get("page_size", 1))}
    encoded = json.dumps(payload_in).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    ts, t0 = clock.now(), time.monotonic()
    status, raw, err = _send(transport, "POST", url, encoded, headers, SYNC_TIMEOUT_S)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)
    if err:
        return ProbeResult("api.watch.jobs_list", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=err, url=url, method="POST",
                           error_class=_net_error_class(err), response_head=head)
    doc = _parse_json(raw)
    biz_code = _normalize_biz_code(doc.get("code")) if isinstance(doc, dict) else None
    msg = _extract_msg(doc)
    if status is None or status >= 400:
        return ProbeResult("api.watch.jobs_list", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=msg or f"HTTP {status}",
                           url=url, method="POST", biz_code=biz_code,
                           error_class=_http_error_class(status or 0, biz_code, msg),
                           response_head=head)
    if isinstance(doc, dict) and (doc.get("success") is False or (biz_code is not None and biz_code not in (0, 200))):
        ecls = "auth_or_quota" if _is_auth_or_quota(status, biz_code, msg) else (
            "biz_5xx" if biz_code in (500, 502, 503, 504) else "biz_4xx"
        )
        return ProbeResult("api.watch.jobs_list", API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=latency, error=msg or f"code={biz_code}",
                           url=url, method="POST", biz_code=biz_code,
                           error_class=ecls, response_head=head)
    return ProbeResult("api.watch.jobs_list", API, MODE_BUSINESS, ts, SUCCESS,
                       status=status, latency_ms=latency, url=url, method="POST",
                       biz_code=200, error_class="ok", response_head=head,
                       result_count=1, estimated_cost=0.0)


def _poll_async_status(task_id: str, token: str, dashboard_token: str | None,
                       base_urls: dict, transport: CanaryTransport
                       ) -> tuple[str, int | None, str | None, str | None]:
    """查询单个异步采集任务状态，返回 (state, biz_code, message, response_head)。
    state 取值：running / success / failed / timeout / error
    优先走公开 API Key 端点 /api/open/web_scraper/tasks_status；
    若提供 dashboard_token 则走控制台 /api/scraper/getTaskStatuses。
    """
    if dashboard_token:
        url = base_urls["api"].rstrip("/") + "/api/scraper/getTaskStatuses"
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {dashboard_token}",
        }
    else:
        url = base_urls["api"].rstrip("/") + "/api/open/web_scraper/tasks_status"
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "ApiKey": token,
        }
    body = json.dumps({"task_ids": [task_id]}).encode("utf-8")
    status, raw, err = _send(transport, "POST", url, body, headers, POLL_HTTP_TIMEOUT_S)
    head = sanitize_head(raw)
    if err:
        return "error", None, err, head
    if status is None or status >= 500:
        return "error", status, f"status query HTTP {status}", head
    doc = _parse_json(raw)
    if not isinstance(doc, dict):
        return "error", None, "状态接口响应非 JSON", head
    outer_code = _normalize_biz_code(doc.get("code"))
    msg = _extract_msg(doc)
    if status in (401, 403) or outer_code in (401, 403):
        return "failed", outer_code or status, msg or "状态查询鉴权失败", head
    if outer_code is not None and outer_code not in (0, 200):
        return "error", outer_code, msg or f"状态查询异常 code={outer_code}", head

    data = doc.get("data")
    items = data.get("list") if isinstance(data, dict) else data
    if isinstance(items, dict):
        # 兼容 {task_id: "Ready"} 映射形态
        raw_st = items.get(task_id)
    elif isinstance(items, list):
        raw_st = None
        for item in items:
            if isinstance(item, dict) and str(item.get("task_id") or item.get("TaskId") or "") == task_id:
                raw_st = item.get("status") if "status" in item else item.get("Status")
                break
    else:
        raw_st = doc.get("status")

    if raw_st is None:
        return "running", None, None, head
    if isinstance(raw_st, (int, float)):
        st_i = int(raw_st)
        if st_i == 200:
            return "success", 200, None, head
        if st_i in (408, 504):
            return "timeout", st_i, f"task status={st_i}", head
        if st_i >= 400:
            return "failed", st_i, f"task status={st_i}", head
        return "running", st_i, None, head
    st_s = str(raw_st).strip().lower()
    if st_s in ("ready", "success", "completed", "done", "200"):
        return "success", 200, None, head
    if st_s in ("timeout", "408", "504"):
        return "timeout", 504, f"task status={raw_st}", head
    if st_s in ("failed", "error", "canceled", "cancelled"):
        return "failed", 500, f"task status={raw_st}", head
    return "running", None, None, head


def probe_async_builder(check_id: str, params: dict, token: str, base_urls: dict,
                        transport: CanaryTransport, clock: Clock, estimated_cost: float,
                        *, poll_interval_s: float = 5.0, poll_timeout_s: float = 180.0,
                        dashboard_token: str | None = None,
                        sleep_fn: Callable[[float], None] = time.sleep) -> ProbeResult:
    """异步采集金丝雀（网页采集 / 视频采集）：提交（严禁重试）→ 轮询终态 → 记录 task_id。"""
    sp = params.get("spider_parameters")
    if not isinstance(sp, list) or len(sp) != 1 or not isinstance(sp[0], dict):
        raise ValueError(f"{check_id}: spider_parameters 必须是长度=1的非空对象列表")
    url = base_urls["scraper"].rstrip("/") + "/builder"
    if params.get("platform") is not None:
        url += f"?platform={params['platform']}"
    form = {
        "spider_name": str(params["spider_name"]),
        "spider_id": str(params["spider_id"]),
        "spider_parameters": json.dumps(sp, ensure_ascii=False, separators=(",", ":")),
        "spider_errors": "true",
        "file_name": "{{TasksID}}",
    }
    encoded = urllib.parse.urlencode(form).encode("utf-8")
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": f"Bearer {token}",
    }
    ts, t0 = clock.now(), time.monotonic()
    # 阶段 1：提交任务（builder 无幂等，严禁重试！）
    status, raw, err = _send(transport, "POST", url, encoded, headers, SUBMIT_TIMEOUT_S)
    head = sanitize_head(raw)
    if err:
        return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                           error=f"submit {err}", url=url, method="POST",
                           error_class=_net_error_class(err), response_head=head)
    doc = _parse_json(raw)
    biz_code = _normalize_biz_code(doc.get("code")) if isinstance(doc, dict) else None
    msg = _extract_msg(doc)
    if status is None or status >= 400:
        return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                           error=msg or f"submit HTTP {status}", url=url, method="POST",
                           biz_code=biz_code,
                           error_class=_http_error_class(status or 0, biz_code, msg),
                           response_head=head)
    data = doc.get("data") if isinstance(doc, dict) else None
    task_id = str(data.get("task_id")) if isinstance(data, dict) and data.get("task_id") else None
    if biz_code != 200 or not task_id:
        ecls = "auth_or_quota" if _is_auth_or_quota(status, biz_code, msg) else (
            "biz_5xx" if biz_code in (500, 502, 503, 504) else (
                "biz_4xx" if biz_code is not None else "parse_error"
            )
        )
        return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                           status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                           error=msg or f"builder 未返回 task_id (code={biz_code})",
                           url=url, method="POST", biz_code=biz_code,
                           error_class=ecls, response_head=head)

    # 阶段 2：轮询终态（超时即判异步队列卡死，带 task_id 落盘）
    deadline = clock.now() + float(poll_timeout_s)
    poll_errors = 0
    last_head = head
    while True:
        state, st_code, st_msg, p_head = _poll_async_status(
            task_id, token, dashboard_token, base_urls, transport
        )
        if p_head:
            last_head = p_head
        elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
        if state == "success":
            return ProbeResult(check_id, API, MODE_BUSINESS, ts, SUCCESS,
                               status=status, latency_ms=elapsed_ms, url=url, method="POST",
                               biz_code=200, error_class="ok", response_head=last_head,
                               result_count=1, task_id=task_id, estimated_cost=estimated_cost)
        if state == "timeout":
            return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                               status=status, latency_ms=elapsed_ms,
                               error=st_msg or f"异步任务超时 task_id={task_id}",
                               url=url, method="POST", biz_code=st_code or 504,
                               error_class="biz_5xx", response_head=last_head,
                               task_id=task_id, estimated_cost=0.0)
        if state == "failed":
            ecls = "auth_or_quota" if _is_auth_or_quota(status, st_code, st_msg or "") else (
                "biz_5xx" if st_code in (500, 502, 503, 504) else "upstream"
            )
            return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                               status=status, latency_ms=elapsed_ms,
                               error=st_msg or f"异步任务失败 task_id={task_id}",
                               url=url, method="POST", biz_code=st_code,
                               error_class=ecls, response_head=last_head,
                               task_id=task_id, estimated_cost=0.0)
        if state == "error":
            poll_errors += 1
            if poll_errors >= 5:
                return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                                   status=status, latency_ms=elapsed_ms,
                                   error=f"状态轮询连续失败({poll_errors}次): {st_msg} task_id={task_id}",
                                   url=url, method="POST", biz_code=st_code,
                                   error_class="transport", response_head=last_head,
                                   task_id=task_id, estimated_cost=0.0)
        else:
            poll_errors = 0

        if clock.now() >= deadline:
            return ProbeResult(check_id, API, MODE_BUSINESS, ts, FAILURE,
                               status=status, latency_ms=elapsed_ms,
                               error=f"异步任务轮询超过 {int(poll_timeout_s)}s 未收敛 task_id={task_id}",
                               url=url, method="POST", biz_code=504,
                               error_class="timeout", response_head=last_head,
                               task_id=task_id, estimated_cost=0.0)
        sleep_fn(poll_interval_s)


@dataclass
class CanaryRunSummary:
    results: list[ProbeResult]
    skipped_budget: list[str]
    skipped_no_token: list[str]
    spent_this_run: float
    budget_status: dict


class CanaryRunner:
    """统一编排同步与异步金丝雀探针，强制预算闸门与凭据隔离。"""

    def __init__(self, policy: CanaryPolicy, budget_guard: BudgetGuard,
                 *, token: str | None = None, dashboard_token: str | None = None,
                 base_urls: dict[str, str] | None = None,
                 transport: CanaryTransport = default_canary_transport,
                 clock: Clock | None = None,
                 sleep_fn: Callable[[float], None] = time.sleep):
        self.policy = policy
        self.budget_guard = budget_guard
        self.token = token if token is not None else os.environ.get("DATAIFY_CANARY_TOKEN", "").strip()
        self.dashboard_token = (
            dashboard_token if dashboard_token is not None
            else os.environ.get("DATAIFY_DASHBOARD_TOKEN", "").strip() or None
        )
        self.base_urls = {**DEFAULT_BASE_URLS, **(base_urls or {})}
        self.transport = transport
        self.clock = clock or SystemClock()
        self.sleep_fn = sleep_fn

    def dry_run(self, *, tier: str | None = None) -> dict:
        """零请求输出预估成本、启用目标与当日预算余量。"""
        est = estimate_daily_cost(self.policy)
        st = self.budget_guard.status_today(self.policy.daily_budget_points, now=self.clock.now())
        targets = self.policy.enabled_targets(tier=tier)
        per_run = round(sum(float(v["estimated_cost"]) for v in targets.values()), 6)
        return {
            "tier": tier or "all",
            "token_ready": bool(self.token),
            "enabled_targets": [
                {
                    "id": tid, "line": cfg["line"], "name": cfg["name"],
                    "tier": cfg["tier"], "unit_cost": cfg["estimated_cost"],
                    "params": cfg["params"],
                }
                for tid, cfg in targets.items()
            ],
            "estimated_cost_this_run": per_run,
            "daily_estimate": est,
            "budget_today": st,
        }

    def run_tier(self, tier: str | None = None, *, enabled_ids: set[str] | None = None) -> CanaryRunSummary:
        targets = self.policy.enabled_targets(tier=tier)
        if enabled_ids is not None:
            targets = {k: v for k, v in targets.items() if k in enabled_ids}

        results: list[ProbeResult] = []
        skipped_budget: list[str] = []
        skipped_no_token: list[str] = []
        spent_this_run = 0.0

        if not self.token:
            skipped_no_token = list(targets.keys())
            st = self.budget_guard.status_today(self.policy.daily_budget_points, now=self.clock.now())
            return CanaryRunSummary(results, skipped_budget, skipped_no_token, 0.0, st)

        for tid, cfg in targets.items():
            cost = float(cfg["estimated_cost"])
            allowed, _ = self.budget_guard.can_spend(cost, self.policy.daily_budget_points,
                                                     now=self.clock.now())
            if not allowed:
                skipped_budget.append(tid)
                continue

            res = self._run_one(tid, cfg)
            results.append(res)
            # 只有真正可能发生计费的成功请求（或已扣费）记入当日消耗；免费项 cost=0 不增额
            if res.estimated_cost > 0:
                self.budget_guard.record(res.estimated_cost, now=self.clock.now())
                spent_this_run = round(spent_this_run + res.estimated_cost, 6)

        st = self.budget_guard.status_today(self.policy.daily_budget_points, now=self.clock.now())
        return CanaryRunSummary(results, skipped_budget, skipped_no_token, spent_this_run, st)

    def _run_one(self, tid: str, cfg: dict) -> ProbeResult:
        params = cfg["params"]
        cost = float(cfg["estimated_cost"])
        if tid == "api.serp.request":
            return probe_serp(params, self.token, self.base_urls, self.transport, self.clock, cost)
        if tid == "api.unlocker.request":
            return probe_unlocker(params, self.token, self.base_urls, self.transport, self.clock, cost)
        if tid == "api.webapi.search":
            return probe_webapi_search(params, self.token, self.base_urls, self.transport, self.clock, cost)
        if tid == "api.mcp.http":
            return probe_mcp_http(params, self.token, self.base_urls, self.transport, self.clock, 0.0)
        if tid == "api.watch.jobs_list":
            return probe_watch_jobs_list(params, self.token, self.base_urls, self.transport, self.clock, 0.0)
        if tid in ("api.scraping.builder", "api.video.builder"):
            return probe_async_builder(
                tid, params, self.token, self.base_urls, self.transport, self.clock, cost,
                poll_interval_s=float(self.policy.schedule["async_poll_interval_s"]),
                poll_timeout_s=float(self.policy.schedule["async_poll_timeout_s"]),
                dashboard_token=self.dashboard_token,
                sleep_fn=self.sleep_fn,
            )
        raise ValueError(f"unsupported canary target: {tid}")
