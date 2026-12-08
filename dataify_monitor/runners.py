"""通用多项目 L1 / L2 执行引擎（纯标准库）。

覆盖：
- L1 http_ping：状态码、可选正文关键字断言、瞬时网络错防抖重试、HTTPS TLS 证书剩余天数预警；
- L2 api_request：JSON/Form 入参、{{ENV:...}} 环境变量注入、双重 JSON/SSE 解包、JSONPath 断言；
- L2 api_async：两步异步编排（提交绝不重试 → 提取 task_id → 轮询终态），支持任意异步任务接口。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from . import USER_AGENT
from .canary import (CanaryTransport, _is_auth_or_quota, _net_error_class, _normalize_biz_code,
                     _parse_json, _send, _unwrap_double_json, default_canary_transport)
from .catalog import API, PAGE
from .jsonpath_lite import extract, is_non_empty, render_template
from .ledger import (FAILURE, MODE_BUSINESS, MODE_PAGE, SUCCESS, Clock, ProbeResult, SystemClock)
from .probe import HttpResponse, httpx_transport, sanitize_head

MAX_PING_BODY = 16 * 1024


def _check_bytes_bounds(raw: bytes | None, cfg: dict[str, Any]) -> tuple[bool, int, str | None]:
    """通用响应体积基线校验（min_bytes / max_bytes）。"""
    size = len(raw) if raw else 0
    min_b = cfg.get("min_bytes")
    max_b = cfg.get("max_bytes")
    if min_b is not None:
        lo = int(min_b)
        if lo > 0 and size < lo:
            return False, size, f"响应体积过小（{size} B < 下限 {lo} B）"
    if max_b is not None:
        hi = int(max_b)
        if hi > 0 and size > hi:
            return False, size, f"响应体积超限（{size} B > 上限 {hi} B）"
    return True, size, None


def _run_batch_samples(
    project_id: str,
    check: dict[str, Any],
    *,
    batch_count: int,
    batch_concurrency: int,
    min_success_rate_pct: float,
    single_fn: Callable[[], ProbeResult],
    ts: float,
    url: str,
    method: str,
) -> ProbeResult:
    """通用批量采样成功率聚合（如 20 次 × 5 并发，达标线 >= 80%）。"""
    total = max(2, min(50, int(batch_count)))
    workers = max(1, min(20, int(batch_concurrency), total))
    min_pct = max(1.0, min(100.0, float(min_success_rate_pct)))

    t0 = time.monotonic()
    samples: list[ProbeResult] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(single_fn) for _ in range(total)]
        for f in concurrent.futures.as_completed(futs):
            samples.append(f.result())
    elapsed_ms = round((time.monotonic() - t0) * 1000, 1)

    ok_cnt = sum(1 for r in samples if r.ok)
    fail_cnt = total - ok_cnt
    rate_pct = round(ok_cnt * 100.0 / total, 2)
    lats = sorted(float(r.latency_ms) for r in samples if r.latency_ms is not None)
    avg_lat = round(sum(lats) / len(lats), 1) if lats else elapsed_ms
    p90_lat = round(lats[min(len(lats) - 1, int((len(lats) - 1) * 0.9))], 1) if lats else avg_lat
    total_cost = round(sum(float(r.estimated_cost or 0.0) for r in samples), 6)

    err_samples: list[str] = []
    auth_fails = 0
    proxy_node: str | None = None
    for r in samples:
        if r.evidence_json and proxy_node is None:
            try:
                ev0 = json.loads(r.evidence_json)
                if isinstance(ev0, dict) and ev0.get("proxy_node"):
                    proxy_node = str(ev0["proxy_node"])
            except ValueError:
                pass
        if not r.ok:
            if r.error_class == "auth_or_quota":
                auth_fails += 1
            if r.error and r.error not in err_samples and len(err_samples) < 5:
                err_samples.append(r.error)

    ev: dict[str, Any] = {
        "batch_count": total,
        "batch_concurrency": workers,
        "batch_ok": ok_cnt,
        "batch_fail": fail_cnt,
        "batch_success_rate_pct": rate_pct,
        "min_success_rate_pct": min_pct,
        "avg_sample_latency_ms": avg_lat,
        "p90_sample_latency_ms": p90_lat,
        "sample_errors": err_samples,
    }
    if proxy_node:
        ev["proxy_node"] = proxy_node

    passed = rate_pct >= min_pct
    if passed:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, SUCCESS,
            status=200, latency_ms=avg_lat, url=url, method=method,
            biz_code=200, error_class="ok", result_count=ok_cnt,
            estimated_cost=total_cost, project_id=project_id,
            evidence_json=json.dumps(ev, ensure_ascii=False),
        )

    ecls = "auth_or_quota" if (fail_cnt > 0 and auth_fails * 2 >= fail_cnt) else "batch_below_threshold"
    err_detail = f"批量采样成功率 {rate_pct}%（{ok_cnt}/{total}）低于阈值 {min_pct}%"
    if err_samples:
        err_detail += f"；典型错误：{err_samples[0]}"
    return ProbeResult(
        check["id"], API, MODE_BUSINESS, ts, FAILURE,
        status=407 if ecls == "auth_or_quota" else None,
        latency_ms=avg_lat, error=err_detail, url=url, method=method,
        error_class=ecls, result_count=ok_cnt, estimated_cost=total_cost,
        project_id=project_id,
        evidence_json=json.dumps(ev, ensure_ascii=False),
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_PING_OPENER = urllib.request.build_opener(_NoRedirect)


def default_ping_transport(method: str, url: str, body: bytes | None,
                           headers: dict, timeout: float) -> HttpResponse:
    max_b = MAX_PING_BODY if method.upper() == "GET" else 0
    return httpx_transport(method, url, body, headers, timeout, max_body=max_b, follow_redirects=False)


def check_tls_days_left(url: str, timeout: float = 8.0, now: float | None = None) -> float | None:
    """检查 HTTPS 站点证书剩余有效天数；非 HTTPS 返回 None，握手异常抛出给调用方处理。"""
    u = urlsplit(url)
    if u.scheme.lower() != "https" or not u.hostname:
        return None
    port = u.port or 443
    ctx = ssl.create_default_context()
    with socket.create_connection((u.hostname, port), timeout=timeout) as sock:
        with ctx.wrap_socket(sock, server_hostname=u.hostname) as ssock:
            cert = ssock.getpeercert()
    if not cert or "notAfter" not in cert:
        return None
    exp_ts = ssl.cert_time_to_seconds(cert["notAfter"])
    cur_ts = time.time() if now is None else float(now)
    return round((exp_ts - cur_ts) / 86400.0, 2)


# ---------------- L1: 通用 HTTP 探活 ----------------

def run_http_ping(project_id: str, check: dict[str, Any], *,
                  transport: CanaryTransport = default_ping_transport,
                  tls_checker: Callable[[str, float, float | None], float | None] = check_tls_days_left,
                  clock: Clock | None = None,
                  sleep_fn: Callable[[float], None] = time.sleep) -> ProbeResult:
    clock = clock or SystemClock()
    cfg = check["config"]
    url = str(cfg["url"]).strip()
    method = str(cfg.get("method", "GET")).upper()
    timeout = float(cfg.get("timeout_s", 15))
    retries = max(0, int(cfg.get("retries", 1)))
    lo, hi = cfg.get("expected_status") or [200, 399]
    keyword = str(cfg.get("keyword") or "").strip()
    tls_warn_days = int(cfg.get("check_tls_days", 0) or 0)

    headers = {"User-Agent": USER_AGENT}
    ts, t0 = clock.now(), time.monotonic()
    status, raw, err = _send(transport, method, url, None, headers, timeout)
    attempts = 0
    while status is None and err is not None and attempts < retries:
        attempts += 1
        sleep_fn(0.6)
        status, raw, err = _send(transport, method, url, None, headers, timeout)
    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)

    if err or status is None:
        ecls = _net_error_class(err or "connect_error")
        return ProbeResult(
            check["id"], PAGE, MODE_PAGE, ts, FAILURE,
            status=status, latency_ms=latency, error=err or "无响应", url=url, method=method,
            error_class=ecls, response_head=head, project_id=project_id,
        )

    if not (int(lo) <= status <= int(hi)):
        ecls = "http_5xx" if 500 <= status <= 599 else ("rate_limited" if status == 429 else "http_4xx")
        return ProbeResult(
            check["id"], PAGE, MODE_PAGE, ts, FAILURE,
            status=status, latency_ms=latency, error=f"HTTP {status} 不在期望区间 [{lo}, {hi}]",
            url=url, method=method, error_class=ecls, response_head=head, project_id=project_id,
        )

    if keyword:
        text = (raw or b"").decode("utf-8", errors="replace")
        if keyword not in text:
            return ProbeResult(
                check["id"], PAGE, MODE_PAGE, ts, FAILURE,
                status=status, latency_ms=latency, error=f"正文未命中期望关键字 {keyword!r}",
                url=url, method=method, error_class="keyword_mismatch",
                response_head=head, project_id=project_id,
            )

    evidence: dict[str, Any] = {}
    bytes_ok, byte_len, bytes_err = _check_bytes_bounds(raw, cfg)
    if cfg.get("min_bytes") is not None or cfg.get("max_bytes") is not None:
        evidence["response_bytes"] = byte_len
    if not bytes_ok:
        return ProbeResult(
            check["id"], PAGE, MODE_PAGE, ts, FAILURE,
            status=status, latency_ms=latency, error=bytes_err,
            url=url, method=method, error_class="size_out_of_bounds",
            response_head=head, project_id=project_id,
            evidence_json=json.dumps(evidence, ensure_ascii=False),
        )
    if tls_warn_days > 0 and url.lower().startswith("https://"):
        try:
            days_left = tls_checker(url, min(timeout, 8.0), ts)
            if days_left is not None:
                evidence["tls_days_left"] = days_left
                if days_left < tls_warn_days:
                    return ProbeResult(
                        check["id"], PAGE, MODE_PAGE, ts, FAILURE,
                        status=status, latency_ms=latency,
                        error=f"HTTPS 证书即将过期（剩余 {days_left} 天 < 阈值 {tls_warn_days} 天）",
                        url=url, method=method, error_class="tls_cert_expiring",
                        response_head=head, project_id=project_id,
                        evidence_json=json.dumps(evidence, ensure_ascii=False),
                    )
        except Exception:  # noqa: BLE001 - 证书附加检测异常不覆盖已成功的 HTTP 探测
            pass

    return ProbeResult(
        check["id"], PAGE, MODE_PAGE, ts, SUCCESS,
        status=status, latency_ms=latency, url=url, method=method,
        error_class="ok", response_head=head, project_id=project_id,
        evidence_json=json.dumps(evidence, ensure_ascii=False) if evidence else None,
    )


# ---------------- L2: 通用同步业务 API ----------------

def _encode_body(content_type: str, body_obj: Any) -> bytes | None:
    if body_obj is None:
        return None
    if isinstance(body_obj, bytes):
        return body_obj
    if isinstance(body_obj, str):
        return body_obj.encode("utf-8")
    ct = (content_type or "application/json").lower()
    if "x-www-form-urlencoded" in ct and isinstance(body_obj, dict):
        form = {}
        for k, v in body_obj.items():
            if isinstance(v, (list, dict)):
                form[k] = json.dumps(v, ensure_ascii=False, separators=(",", ":"))
            elif isinstance(v, bool):
                form[k] = "true" if v else "false"
            elif v is not None:
                form[k] = str(v)
        return urllib.parse.urlencode(form).encode("utf-8")
    return json.dumps(body_obj, ensure_ascii=False).encode("utf-8")


def _parse_json_or_sse(raw: bytes | None, unwrap_double: bool = False):
    doc = _parse_json(raw)
    if doc is None and raw:
        # 兼容 MCP / SSE "data: {...}" 响应行
        for line in raw.decode("utf-8", errors="replace").splitlines():
            if line.startswith("data:"):
                cand = _parse_json(line[5:].strip().encode("utf-8"))
                if cand is not None:
                    doc = cand
                    break
    if unwrap_double and doc is not None:
        doc = _unwrap_double_json(doc)
    return doc


def _extract_error_msg(doc: Any) -> str:
    if not isinstance(doc, dict):
        return ""
    if isinstance(doc.get("error"), dict):
        return str(doc["error"].get("message") or doc["error"])
    msg = doc.get("message") or doc.get("msg") or ""
    if not msg and isinstance(doc.get("data"), str):
        msg = doc["data"]
    return str(msg)


# ---------------- 通用会话登录缓存（session_auth：自动登录 + 401 刷新，仅内存） ----------------

_SESSION_LOCK = threading.Lock()
# key: (project_id, login_url, account_hash) -> (token, expires_at_ts)
_SESSION_CACHE: dict[tuple[str, str, str], tuple[str, float]] = {}


def clear_session_cache() -> None:
    with _SESSION_LOCK:
        _SESSION_CACHE.clear()


def _session_cache_key(project_id: str, login_url: str, body_obj: Any) -> tuple[str, str, str]:
    raw = json.dumps(body_obj, ensure_ascii=False, sort_keys=True) if body_obj is not None else ""
    digest = hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:16]
    return (project_id, login_url, digest)


def _acquire_session_token(project_id: str, sa_rendered: dict[str, Any], *,
                           transport: CanaryTransport, now: float,
                           force_refresh: bool = False) -> tuple[str | None, str | None]:
    """获取或刷新登录态 Session Token；返回 (token, error_msg)，绝不落盘、绝不泄漏明文凭据。"""
    login_url = str(sa_rendered.get("login_url") or "").strip()
    if not login_url:
        return None, "session_auth 缺少 login_url"
    method = str(sa_rendered.get("method") or "POST").upper()
    ct = str(sa_rendered.get("content_type") or "application/json")
    body = sa_rendered.get("body")
    token_path = str(sa_rendered.get("token_path") or "$.data.token")
    mfa_path = str(sa_rendered.get("mfa_flag_path") or "$.data.mfa_required")
    ttl_s = max(60.0, float(sa_rendered.get("ttl_s", 3600) or 3600))
    timeout_s = max(5.0, float(sa_rendered.get("timeout_s", 20) or 20))

    ckey = _session_cache_key(project_id, login_url, body)
    if not force_refresh:
        with _SESSION_LOCK:
            cached = _SESSION_CACHE.get(ckey)
            if cached and now < cached[1]:
                return cached[0], None

    hdrs = {"User-Agent": USER_AGENT, "Content-Type": ct}
    for k, v in (sa_rendered.get("headers") or {}).items():
        hdrs[str(k)] = str(v)
    body_bytes = None if method == "GET" else _encode_body(ct, body)
    st, raw, err = _send(transport, method, login_url, body_bytes, hdrs, timeout_s)
    if err or st is None:
        return None, f"登录接口网络失败：{err or '无响应'}"
    doc = _parse_json(raw)
    if st < 200 or st >= 300:
        msg = _extract_error_msg(doc) or f"HTTP {st}"
        return None, f"登录接口失败（HTTP {st}）：{msg}"
    if isinstance(doc, dict) and doc.get("code") not in (None, 0, 200):
        return None, f"登录接口拒绝（code={doc.get('code')}）：{_extract_error_msg(doc)}"
    if mfa_path and doc is not None:
        found_mfa, mfa_val = extract(doc, mfa_path)
        if found_mfa and bool(mfa_val):
            return None, "控制台登录触发短信二次验证（MFA），请使用免 MFA 专用只读账号"
    found_t, tok = extract(doc, token_path)
    if not found_t or not isinstance(tok, str) or not tok.strip():
        return None, f"登录响应未提取到有效 Token（{token_path}）"
    tok = tok.strip()
    with _SESSION_LOCK:
        _SESSION_CACHE[ckey] = (tok, now + ttl_s)
    return tok, None


def run_api_request(project_id: str, check: dict[str, Any], *,
                    env_map: Mapping[str, str] | None = None,
                    transport: CanaryTransport = default_canary_transport,
                    clock: Clock | None = None) -> ProbeResult:
    clock = clock or SystemClock()
    cfg = check["config"]
    batch_n = int(cfg.get("batch_count", 1) or 1)
    if batch_n > 1:
        single_chk = dict(check)
        single_cfg = dict(cfg)
        single_cfg["batch_count"] = 1
        single_chk["config"] = single_cfg
        return _run_batch_samples(
            project_id,
            check,
            batch_count=batch_n,
            batch_concurrency=int(cfg.get("batch_concurrency", 5) or 5),
            min_success_rate_pct=float(cfg.get("min_success_rate_pct", 80) or 80),
            single_fn=lambda: run_api_request(project_id, single_chk, env_map=env_map, transport=transport, clock=clock),
            ts=clock.now(),
            url=str(cfg["url"]).strip(),
            method=str(cfg.get("method", "POST")).upper(),
        )
    ts = clock.now()
    url_raw = str(cfg["url"]).strip()
    method = str(cfg.get("method", "POST")).upper()
    content_type = str(cfg.get("content_type", "application/json"))
    timeout = float(cfg.get("timeout_s", 35))
    est_cost = float(check.get("estimated_cost", 0.0))

    # 渲染环境变量占位符（含可选 session_auth 登录配置）
    sa_cfg = cfg.get("session_auth") if isinstance(cfg.get("session_auth"), dict) else None
    rendered, missing_env = render_template(
        {
            "url": url_raw,
            "headers": cfg.get("headers") or {},
            "body": cfg.get("body"),
            "session_auth": sa_cfg,
        },
        env_map=env_map,
    )
    if missing_env:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            error=f"缺少必要环境变量：{', '.join(missing_env)}",
            url=url_raw, method=method, error_class="missing_env",
            project_id=project_id,
        )

    sa_rendered = rendered.get("session_auth")
    headers = {"User-Agent": USER_AGENT, "Content-Type": content_type}
    for k, v in (rendered["headers"] or {}).items():
        headers[str(k)] = str(v)
    body_bytes = None if method == "GET" else _encode_body(content_type, rendered["body"])

    t0 = time.monotonic()
    if sa_rendered:
        tok, login_err = _acquire_session_token(project_id, sa_rendered, transport=transport, now=ts)
        if login_err or not tok:
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                latency_ms=round((time.monotonic() - t0) * 1000, 1),
                error=login_err or "登录态获取失败",
                url=url_raw, method=method, error_class="auth_or_quota",
                project_id=project_id,
            )
        inj_h = str(sa_rendered.get("inject_header") or "Authorization")
        inj_p = str(sa_rendered.get("inject_prefix") or "")
        headers[inj_h] = f"{inj_p}{tok}"

    status, raw, err = _send(transport, method, rendered["url"], body_bytes, headers, timeout)

    # 若启用了 session_auth 且命中 401（JWT 过期），自动清缓存重登刷新一次再重试
    if sa_rendered and err is None and status is not None:
        is_401 = (status == 401)
        if not is_401:
            tmp_doc = _parse_json(raw)
            if isinstance(tmp_doc, dict) and _normalize_biz_code(tmp_doc.get("code")) == 401:
                is_401 = True
        if is_401:
            tok2, login_err2 = _acquire_session_token(
                project_id, sa_rendered, transport=transport, now=clock.now(), force_refresh=True,
            )
            if tok2 and not login_err2:
                inj_h = str(sa_rendered.get("inject_header") or "Authorization")
                inj_p = str(sa_rendered.get("inject_prefix") or "")
                headers[inj_h] = f"{inj_p}{tok2}"
                status, raw, err = _send(transport, method, rendered["url"], body_bytes, headers, timeout)

    latency = round((time.monotonic() - t0) * 1000, 1)
    head = sanitize_head(raw)
    if err or status is None:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency, error=err or "无响应",
            url=url_raw, method=method, error_class=_net_error_class(err or "connect_error"),
            response_head=head, project_id=project_id,
        )

    assertions = cfg.get("assertions") or {}
    doc = _parse_json_or_sse(raw, unwrap_double=bool(cfg.get("unwrap_double_json")))
    msg = _extract_error_msg(doc)

    # 提取业务码
    biz_code_path = str(assertions.get("biz_code_path") or "").strip()
    raw_biz = None
    if biz_code_path and doc is not None:
        found_b, val_b = extract(doc, biz_code_path)
        if found_b:
            raw_biz = val_b
    elif isinstance(doc, dict) and "code" in doc:
        raw_biz = doc.get("code")
    elif isinstance(doc, dict) and isinstance(doc.get("error"), dict):
        raw_biz = doc["error"].get("code")
    biz_code = _normalize_biz_code(raw_biz)

    # 兼容 Bing/DDG 无 code 字段看 search_metadata.status
    if biz_code is None and isinstance(doc, dict) and isinstance(doc.get("search_metadata"), dict):
        st_s = str(doc["search_metadata"].get("status") or "").lower()
        biz_code = 200 if st_s == "success" else 400

    auth_codes = set(assertions.get("auth_quota_codes") or [401, 402, 403])
    biz_5xx_codes = set(assertions.get("biz_5xx_codes") or [500, 502, 503, 504])
    lo, hi = assertions.get("http_status") or [200, 299]

    if not (int(lo) <= status <= int(hi)):
        if status in auth_codes or _is_auth_or_quota(status, biz_code, msg):
            ecls = "auth_or_quota"
        elif status == 429 or biz_code == 429:
            ecls = "rate_limited"
        elif 500 <= status <= 599:
            ecls = "http_5xx"
        elif biz_code in biz_5xx_codes:
            ecls = "biz_5xx"
        else:
            ecls = "http_4xx"
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency, error=msg or f"HTTP {status}",
            url=url_raw, method=method, biz_code=biz_code, error_class=ecls,
            response_head=head, project_id=project_id,
        )

    # 检查 JSON-RPC error 或 success:false 信封
    if isinstance(doc, dict) and (doc.get("success") is False or "error" in doc):
        if _is_auth_or_quota(status, biz_code, msg):
            ecls = "auth_or_quota"
        elif biz_code == 429:
            ecls = "rate_limited"
        elif biz_code in biz_5xx_codes:
            ecls = "biz_5xx"
        else:
            ecls = "biz_4xx"
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency, error=msg or f"业务报错 code={raw_biz}",
            url=url_raw, method=method, biz_code=biz_code, error_class=ecls,
            response_head=head, project_id=project_id,
        )

    # 业务码断言
    biz_expect = assertions.get("biz_code_expect") or []
    if biz_code_path and biz_expect:
        expect_norm = {_normalize_biz_code(x) for x in biz_expect}
        if biz_code not in expect_norm:
            if biz_code in auth_codes or _is_auth_or_quota(status, biz_code, msg):
                ecls = "auth_or_quota"
            elif biz_code == 429:
                ecls = "rate_limited"
            elif biz_code in biz_5xx_codes:
                ecls = "biz_5xx"
            elif biz_code in (0, 300, 400):
                ecls = "upstream"
            else:
                ecls = "biz_4xx" if biz_code is not None else "parse_error"
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                status=status, latency_ms=latency,
                error=msg or f"业务码不符：期望 {biz_expect}，实际 {raw_biz}",
                url=url_raw, method=method, biz_code=biz_code, error_class=ecls,
                response_head=head, project_id=project_id,
            )

    # 非空字段断言
    non_empty_path = str(assertions.get("non_empty_path") or "").strip()
    result_count = 1
    if non_empty_path:
        found_v, val = extract(doc, non_empty_path)
        if not found_v or not is_non_empty(val):
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                status=status, latency_ms=latency,
                error=f"断言失败：{non_empty_path} 不存在或为空",
                url=url_raw, method=method, biz_code=biz_code, error_class="upstream",
                response_head=head, result_count=0, project_id=project_id,
            )
        if isinstance(val, list):
            result_count = len(val)

    # 响应体积基线检查
    bytes_ok, byte_len, bytes_err = _check_bytes_bounds(raw, cfg)
    ev_api: dict[str, Any] = {}
    if cfg.get("min_bytes") is not None or cfg.get("max_bytes") is not None:
        ev_api["response_bytes"] = byte_len
    if not bytes_ok:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency, error=bytes_err,
            url=url_raw, method=method, biz_code=biz_code, error_class="size_out_of_bounds",
            response_head=head, result_count=0, project_id=project_id,
            evidence_json=json.dumps(ev_api, ensure_ascii=False),
        )

    return ProbeResult(
        check["id"], API, MODE_BUSINESS, ts, SUCCESS,
        status=status, latency_ms=latency, url=url_raw, method=method,
        biz_code=biz_code if biz_code is not None else 200,
        error_class="ok", response_head=head, result_count=result_count,
        estimated_cost=est_cost, project_id=project_id,
        evidence_json=json.dumps(ev_api, ensure_ascii=False) if ev_api else None,
    )


# ---------------- L2: 通用两步异步编排 ----------------

def _match_status(val: Any, target_list: list[Any]) -> bool:
    if val is None:
        return False
    for t in target_list:
        if isinstance(t, (int, float)) and isinstance(val, (int, float)) and int(t) == int(val):
            return True
        if str(val).strip().lower() == str(t).strip().lower():
            return True
    return False


def poll_api_async_task(
    project_id: str,
    check: dict[str, Any],
    task_id: str,
    *,
    env_map: Mapping[str, str] | None = None,
    transport: CanaryTransport = default_canary_transport,
    clock: Clock | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    submit_status: int | None = 200,
    started_ts: float | None = None,
    initial_head: str | None = None,
    extra_evidence: dict[str, Any] | None = None,
) -> ProbeResult:
    """单独执行异步任务的 Step 2 轮询（用于正常流程以及进程重启后的跨重启续查）。"""
    clock = clock or SystemClock()
    cfg = check["config"]
    sub = cfg["submit"]
    poll = cfg["poll"]
    ts = started_ts if started_ts is not None else clock.now()
    sub_url = str(sub["url"]).strip()
    sub_method = str(sub.get("method", "POST")).upper()
    est_cost = float(check.get("estimated_cost", 0.0))
    t0 = time.monotonic()

    poll_interval = max(1.0, float(poll.get("poll_interval_s", 5)))
    poll_timeout = max(5.0, float(poll.get("poll_timeout_s", 180)))
    deadline = clock.now() + poll_timeout
    poll_ct = str(poll.get("content_type", "application/json"))
    poll_method = str(poll.get("method", "POST")).upper()
    success_vals = poll.get("success_values") or ["Ready", "Success", 200]
    fail_vals = poll.get("fail_values") or ["Failed", "Error", 400, 500]
    timeout_vals = poll.get("timeout_values") or ["Timeout", 408, 504]
    poll_errors = 0
    last_head = initial_head
    ev_str = json.dumps(extra_evidence, ensure_ascii=False) if extra_evidence else None

    while True:
        rendered_poll, p_missing = render_template(
            {
                "url": poll["url"],
                "headers": poll.get("headers") or {},
                "body": poll.get("body_template") if "body_template" in poll else poll.get("body_json"),
            },
            env_map=env_map,
            vars_map={"task_id": task_id},
        )
        if p_missing:
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                status=submit_status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
                error=f"轮询缺少环境变量：{', '.join(p_missing)}",
                url=sub_url, method=sub_method, error_class="missing_env",
                task_id=task_id, project_id=project_id, evidence_json=ev_str,
            )
        p_headers = {"User-Agent": USER_AGENT, "Content-Type": poll_ct}
        for k, v in (rendered_poll["headers"] or {}).items():
            p_headers[str(k)] = str(v)
        p_body = None if poll_method == "GET" else _encode_body(poll_ct, rendered_poll["body"])
        pst, praw, perr = _send(transport, poll_method, rendered_poll["url"], p_body, p_headers, 20.0)
        elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
        if praw:
            last_head = sanitize_head(praw)
        if perr or pst is None or pst >= 500:
            poll_errors += 1
            if poll_errors >= 5:
                return ProbeResult(
                    check["id"], API, MODE_BUSINESS, ts, FAILURE,
                    status=submit_status, latency_ms=elapsed_ms,
                    error=f"状态轮询连续失败({poll_errors}次): {perr or pst} task_id={task_id}",
                    url=sub_url, method=sub_method, error_class="transport",
                    response_head=last_head, task_id=task_id, project_id=project_id,
                    evidence_json=ev_str,
                )
        else:
            poll_errors = 0
            pdoc = _parse_json(praw)
            _, st_val = extract(pdoc, poll.get("status_path", "$.data[0].status"))
            if _match_status(st_val, success_vals):
                return ProbeResult(
                    check["id"], API, MODE_BUSINESS, ts, SUCCESS,
                    status=submit_status, latency_ms=elapsed_ms, url=sub_url, method=sub_method,
                    biz_code=200, error_class="ok", response_head=last_head,
                    result_count=1, task_id=task_id, estimated_cost=est_cost,
                    project_id=project_id, evidence_json=ev_str,
                )
            if _match_status(st_val, timeout_vals):
                return ProbeResult(
                    check["id"], API, MODE_BUSINESS, ts, FAILURE,
                    status=submit_status, latency_ms=elapsed_ms,
                    error=f"异步任务超时 status={st_val} task_id={task_id}",
                    url=sub_url, method=sub_method, biz_code=504, error_class="biz_5xx",
                    response_head=last_head, task_id=task_id, project_id=project_id,
                    evidence_json=ev_str,
                )
            if _match_status(st_val, fail_vals):
                st_i = _normalize_biz_code(st_val)
                ecls = "biz_5xx" if st_i in (500, 502, 503, 504) else "upstream"
                return ProbeResult(
                    check["id"], API, MODE_BUSINESS, ts, FAILURE,
                    status=submit_status, latency_ms=elapsed_ms,
                    error=f"异步任务失败 status={st_val} task_id={task_id}",
                    url=sub_url, method=sub_method, biz_code=st_i, error_class=ecls,
                    response_head=last_head, task_id=task_id, project_id=project_id,
                    evidence_json=ev_str,
                )

        if clock.now() >= deadline:
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                status=submit_status, latency_ms=elapsed_ms,
                error=f"异步任务轮询超过 {int(poll_timeout)}s 未收敛 task_id={task_id}",
                url=sub_url, method=sub_method, biz_code=504, error_class="timeout",
                response_head=last_head, task_id=task_id, project_id=project_id,
                evidence_json=ev_str,
            )
        sleep_fn(poll_interval)


def run_api_async(project_id: str, check: dict[str, Any], *,
                  env_map: Mapping[str, str] | None = None,
                  transport: CanaryTransport = default_canary_transport,
                  clock: Clock | None = None,
                  sleep_fn: Callable[[float], None] = time.sleep,
                  on_submitted: Callable[[str], None] | None = None) -> ProbeResult:
    """两步异步监控：Step 1 提交（严禁重试）提取 task_id → 回调落盘 → Step 2 轮询终态。"""
    clock = clock or SystemClock()
    cfg = check["config"]
    sub = cfg["submit"]
    ts = clock.now()
    sub_url = str(sub["url"]).strip()
    sub_method = str(sub.get("method", "POST")).upper()
    sub_ct = str(sub.get("content_type", "application/json"))

    rendered_sub, missing = render_template(
        {"url": sub_url, "headers": sub.get("headers") or {}, "body": sub.get("body") if "body" in sub else sub.get("body_json")},
        env_map=env_map,
    )
    if missing:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            error=f"缺少必要环境变量：{', '.join(missing)}",
            url=sub_url, method=sub_method, error_class="missing_env",
            project_id=project_id,
        )

    sub_headers = {"User-Agent": USER_AGENT, "Content-Type": sub_ct}
    for k, v in (rendered_sub["headers"] or {}).items():
        sub_headers[str(k)] = str(v)
    sub_body = _encode_body(sub_ct, rendered_sub["body"])

    t0 = time.monotonic()
    status, raw, err = _send(transport, sub_method, rendered_sub["url"], sub_body,
                             sub_headers, float(sub.get("timeout_s", 45)))
    head = sanitize_head(raw)
    if err or status is None:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
            error=f"submit {err or '无响应'}", url=sub_url, method=sub_method,
            error_class=_net_error_class(err or "connect_error"),
            response_head=head, project_id=project_id,
        )

    doc = _parse_json(raw)
    msg = _extract_error_msg(doc)
    biz_path = str(sub.get("biz_code_path") or "").strip()
    found_b, raw_biz = extract(doc, biz_path) if (biz_path and doc is not None) else (False, None)
    biz_code = _normalize_biz_code(raw_biz if found_b else (doc.get("code") if isinstance(doc, dict) else None))

    if status >= 400:
        ecls = "auth_or_quota" if _is_auth_or_quota(status, biz_code, msg) else (
            "http_5xx" if 500 <= status <= 599 else "http_4xx"
        )
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
            error=msg or f"submit HTTP {status}", url=sub_url, method=sub_method,
            biz_code=biz_code, error_class=ecls, response_head=head, project_id=project_id,
        )

    found_tid, tid_val = extract(doc, sub["task_id_path"])
    task_id = str(tid_val) if (found_tid and tid_val) else None
    sub_expect = sub.get("biz_code_expect") or []
    biz_ok = True if not sub_expect else (biz_code in {_normalize_biz_code(x) for x in sub_expect})
    if not biz_ok or not task_id:
        ecls = "auth_or_quota" if _is_auth_or_quota(status, biz_code, msg) else (
            "biz_5xx" if biz_code in (500, 502, 503, 504) else "biz_4xx"
        )
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=round((time.monotonic() - t0) * 1000, 1),
            error=msg or f"提交未返回 task_id (code={biz_code})",
            url=sub_url, method=sub_method, biz_code=biz_code, error_class=ecls,
            response_head=head, project_id=project_id,
        )

    if on_submitted is not None:
        try:
            on_submitted(task_id)
        except Exception:  # noqa: BLE001
            pass

    return poll_api_async_task(
        project_id, check, task_id,
        env_map=env_map, transport=transport, clock=clock, sleep_fn=sleep_fn,
        submit_status=status, started_ts=ts, initial_head=head,
    )


# ---------------- L1 扩展: 全站 Sitemap / llms.txt 批量死链巡检 ----------------

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s\)\]>\"'`<]+")
MAX_INDEX_BODY = 2 * 1024 * 1024


def _fetch_index_bytes(url: str, headers: dict, timeout: float) -> HttpResponse:
    req = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with _PING_OPENER.open(req, timeout=timeout) as resp:
            return HttpResponse(resp.status, resp.headers.get("Location"), resp.read(MAX_INDEX_BODY))
    except urllib.error.HTTPError as e:
        try:
            loc = e.headers.get("Location") if e.headers else None
            raw = e.read(MAX_PING_BODY)
        finally:
            e.close()
        return HttpResponse(e.code, loc, raw)


def _extract_urls_from_index(raw_text: str, index_type: str = "auto") -> list[str]:
    """从 XML Sitemap（urlset/sitemapindex）或 Markdown/llms.txt 文本中提取去重 HTTP(S) URL 列表。"""
    text = (raw_text or "").strip()
    if not text:
        return []
    urls: list[str] = []
    seen: set[str] = set()

    def _add(u: str) -> None:
        u = u.strip().rstrip(".,;:")
        if u.startswith(("http://", "https://")) and u not in seen:
            seen.add(u)
            urls.append(u)

    want_xml = index_type == "sitemap_xml" or (index_type == "auto" and text.startswith("<"))
    if want_xml:
        try:
            root = ET.fromstring(text.encode("utf-8", errors="replace"))
            for el in root.iter():
                tag = el.tag.rsplit("}", 1)[-1].lower()
                if tag == "loc" and el.text:
                    _add(el.text)
            if urls:
                return urls
        except ET.ParseError:
            pass
    for m in _URL_IN_TEXT_RE.findall(text):
        _add(m)
    return urls


def run_sitemap_audit(project_id: str, check: dict[str, Any], *,
                      transport: CanaryTransport = default_ping_transport,
                      clock: Clock | None = None,
                      sleep_fn: Callable[[float], None] = time.sleep) -> ProbeResult:
    """全站 Sitemap / 文档索引批量巡检：单条配置并发扫全站 404/5xx，发现死链汇总入 evidence_json。"""
    clock = clock or SystemClock()
    cfg = check["config"]
    index_url = str(cfg.get("index_url") or cfg.get("url") or "").strip()
    index_type = str(cfg.get("index_type") or "auto").lower()
    method = str(cfg.get("method") or "HEAD").upper()
    if method not in ("HEAD", "GET"):
        method = "HEAD"
    concurrency = max(1, min(12, int(cfg.get("concurrency", 6) or 6)))
    max_urls = max(1, min(3000, int(cfg.get("max_urls", 1200) or 1200)))
    timeout_s = max(3.0, float(cfg.get("timeout_s", 12) or 12))
    lo, hi = cfg.get("expected_status") or [200, 399]
    max_fail_allowed = max(0, int(cfg.get("max_failures_allowed", 0) or 0))
    ignore_pats = [str(p).lower() for p in (cfg.get("ignore_url_patterns") or []) if p]

    ts, t0 = clock.now(), time.monotonic()
    hdrs = {"User-Agent": USER_AGENT}

    # 1) 支持显式 urls 列表或自动拉取 index_url
    explicit = cfg.get("urls")
    if isinstance(explicit, list) and explicit:
        all_urls = [str(u).strip() for u in explicit if str(u).strip().startswith(("http://", "https://"))]
    else:
        idx_transport = _fetch_index_bytes if transport is default_ping_transport else transport
        st_idx, raw_idx, err_idx = _send(
            (lambda m, u, b, h, t: idx_transport(u, h, t)) if transport is default_ping_transport else transport,
            "GET", index_url, None, hdrs, max(15.0, timeout_s),
        )
        if err_idx or st_idx is None or not (200 <= st_idx < 400) or not raw_idx:
            lat = round((time.monotonic() - t0) * 1000, 1)
            return ProbeResult(
                check["id"], PAGE, MODE_PAGE, ts, FAILURE,
                status=st_idx, latency_ms=lat,
                error=f"索引拉取失败: {err_idx or f'HTTP {st_idx}'}",
                url=index_url, method="GET",
                error_class=_net_error_class(err_idx) if err_idx else "http_5xx",
                response_head=sanitize_head(raw_idx), project_id=project_id,
            )
        all_urls = _extract_urls_from_index(raw_idx.decode("utf-8", errors="replace"), index_type=index_type)

    if ignore_pats:
        all_urls = [u for u in all_urls if not any(p in u.lower() for p in ignore_pats)]
    target_urls = all_urls[:max_urls]
    if not target_urls:
        lat = round((time.monotonic() - t0) * 1000, 1)
        return ProbeResult(
            check["id"], PAGE, MODE_PAGE, ts, FAILURE,
            status=200, latency_ms=lat, error="索引未解析出任何有效 URL",
            url=index_url, method="GET", error_class="parse_error", project_id=project_id,
        )

    def _probe_one(u: str) -> tuple[str, bool, int | None, str | None]:
        st, _, err = _send(transport, method, u, None, hdrs, timeout_s)
        # 很多站点对 HEAD 返回 405/403/501，自动回退一次 GET 消除假阳性
        if method == "HEAD" and err is None and st in (403, 405, 501):
            st, _, err = _send(transport, "GET", u, None, hdrs, timeout_s)
        # 单条失败做一次轻量防抖重试
        if err is not None or st is None or not (int(lo) <= st <= int(hi)):
            sleep_fn(0.2)
            retry_m = "GET" if (method == "HEAD" and st in (403, 405, 501)) else method
            st, _, err = _send(transport, retry_m, u, None, hdrs, timeout_s)
        ok = (err is None and st is not None and int(lo) <= st <= int(hi))
        return u, ok, st, (err or (None if ok else f"HTTP {st}"))

    passed = 0
    failed_samples: list[dict[str, Any]] = []
    failed_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as ex:
        for u, ok, st, err in ex.map(_probe_one, target_urls):
            if ok:
                passed += 1
            else:
                failed_count += 1
                if len(failed_samples) < 25:
                    failed_samples.append({"url": u, "status": st, "error": err})

    lat = round((time.monotonic() - t0) * 1000, 1)
    evidence = {
        "index_url": index_url,
        "total_urls": len(all_urls),
        "checked": len(target_urls),
        "passed": passed,
        "failed_count": failed_count,
        "failed_samples": failed_samples,
    }
    if failed_count > max_fail_allowed:
        top_u = ", ".join(f"{x['status'] or 'ERR'} {x['url']}" for x in failed_samples[:3])
        return ProbeResult(
            check["id"], PAGE, MODE_PAGE, ts, FAILURE,
            status=failed_samples[0]["status"] if failed_samples else None,
            latency_ms=lat,
            error=f"全站巡检发现 {failed_count}/{len(target_urls)} 个异常页面（{top_u}）",
            url=index_url, method=method, error_class="sitewide_dead_links",
            result_count=passed, project_id=project_id,
            evidence_json=json.dumps(evidence, ensure_ascii=False),
        )
    return ProbeResult(
        check["id"], PAGE, MODE_PAGE, ts, SUCCESS,
        status=200, latency_ms=lat, url=index_url, method=method,
        error_class="ok", result_count=passed, project_id=project_id,
        evidence_json=json.dumps(evidence, ensure_ascii=False),
    )


# ---------------- L2 扩展: 通用代理出口转发连通性探针 (proxy_probe) ----------------

_IPV4_RE = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")


def _mask_ipv4_text(text: str | None) -> str | None:
    if text is None:
        return None
    return _IPV4_RE.sub(r"\1.\2.*.*", text)


def parse_proxy_spec(raw_spec: str) -> tuple[str | None, str | None, str | None]:
    """解析常见代理串为 (标准 proxy_uri, 脱敏节点标签, error)。

    支持三种业内常见格式（兼容 Dataify 端点生成器全部输出）：
      1) http(s)://user:pass@host:port 或 http(s)://host:port
      2) user:pass@host:port
      3) host:port:user:pass 或 host:port
    """
    s = (raw_spec or "").strip()
    if not s:
        return None, None, "代理连接串为空"

    scheme = "http"
    body = s
    if "://" in s:
        sch, rest = s.split("://", 1)
        sch_l = sch.strip().lower()
        if sch_l not in ("http", "https"):
            return None, None, f"暂只支持 http/https 代理协议，收到：{sch}"
        scheme = sch_l
        body = rest.strip()

    user: str | None = None
    pwd: str | None = None
    host = ""
    port = ""

    if "@" in body:
        cred, hostport = body.rsplit("@", 1)
        if ":" in cred:
            user, pwd = cred.split(":", 1)
        else:
            user, pwd = cred, ""
        if ":" not in hostport:
            return None, None, "代理串缺少端口号（host:port）"
        host, port = hostport.rsplit(":", 1)
    else:
        parts = body.split(":")
        if len(parts) == 2:
            host, port = parts[0], parts[1]
        elif len(parts) >= 4:
            host, port, user = parts[0], parts[1], parts[2]
            pwd = ":".join(parts[3:])
        else:
            return None, None, "无法识别代理串格式（支持 user:pass@host:port 或 host:port:user:pass）"

    host = host.strip()
    port = port.strip().rstrip("/")
    if not host or not port.isdigit() or not (1 <= int(port) <= 65535):
        return None, None, "代理主机名或端口非法"

    if user is not None:
        q_u = urllib.parse.quote(user, safe="")
        q_p = urllib.parse.quote(pwd or "", safe="")
        uri = f"{scheme}://{q_u}:{q_p}@{host}:{port}"
    else:
        uri = f"{scheme}://{host}:{port}"
    masked_host = _mask_ipv4_text(host) or host
    return uri, f"{masked_host}:{port}", None


def default_proxy_transport(proxy_uri: str, target_url: str, headers: dict, timeout: float) -> HttpResponse:
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_uri, "https": proxy_uri}),
        _NoRedirect,
    )
    req = urllib.request.Request(target_url, method="GET", headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_PING_BODY)
            return HttpResponse(resp.status, resp.headers.get("Location"), raw)
    except urllib.error.HTTPError as e:
        try:
            loc = e.headers.get("Location") if e.headers else None
            raw = e.read(MAX_PING_BODY)
        finally:
            e.close()
        return HttpResponse(e.code, loc, raw)


def run_proxy_probe(project_id: str, check: dict[str, Any], *,
                    env_map: Mapping[str, str] | None = None,
                    proxy_transport: Callable[[str, str, dict, float], HttpResponse] = default_proxy_transport,
                    clock: Clock | None = None,
                    sleep_fn: Callable[[float], None] = time.sleep) -> ProbeResult:
    """通用代理出口真实转发连通性探针：支持单次或批量采样成功率（batch_count × batch_concurrency）。"""
    clock = clock or SystemClock()
    cfg = check["config"]
    batch_n = int(cfg.get("batch_count", 1) or 1)
    if batch_n > 1:
        single_chk = dict(check)
        single_cfg = dict(cfg)
        single_cfg["batch_count"] = 1
        single_chk["config"] = single_cfg
        target_url = str(cfg.get("target_url") or cfg.get("url") or "https://ipinfo.dataify.cc").strip()
        return _run_batch_samples(
            project_id,
            check,
            batch_count=batch_n,
            batch_concurrency=int(cfg.get("batch_concurrency", 5) or 5),
            min_success_rate_pct=float(cfg.get("min_success_rate_pct", 80) or 80),
            single_fn=lambda: run_proxy_probe(
                project_id, single_chk, env_map=env_map,
                proxy_transport=proxy_transport, clock=clock, sleep_fn=sleep_fn,
            ),
            ts=clock.now(),
            url=target_url,
            method="PROXY",
        )
    ts = clock.now()
    target_url = str(cfg.get("target_url") or cfg.get("url") or "https://ipinfo.dataify.cc").strip()
    proxy_tpl = str(cfg.get("proxy_url") or "").strip()
    timeout_s = max(3.0, float(cfg.get("timeout_s", 20) or 20))
    retries = max(0, int(cfg.get("retries", 1) or 0))
    lo, hi = cfg.get("expected_status") or [200, 299]
    keyword = str(cfg.get("keyword") or "").strip()

    rendered, missing_env = render_template({"proxy_url": proxy_tpl, "target_url": target_url}, env_map=env_map)
    if missing_env:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            error=f"缺少必要环境变量：{', '.join(missing_env)}",
            url=target_url, method="PROXY", error_class="missing_env",
            project_id=project_id,
        )

    proxy_uri, proxy_label, parse_err = parse_proxy_spec(rendered["proxy_url"])
    if parse_err or not proxy_uri:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            error=f"代理连接串解析失败：{parse_err}",
            url=target_url, method="PROXY", error_class="auth_or_quota",
            project_id=project_id,
        )

    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, text/plain, */*"}

    def _call_once() -> tuple[int | None, bytes | None, str | None]:
        try:
            resp = proxy_transport(proxy_uri, rendered["target_url"], hdrs, timeout_s)
            return resp.status, resp.body, None
        except (socket.timeout, TimeoutError) as e:
            return None, None, f"timeout: {e}"
        except urllib.error.URLError as e:
            reason = e.reason
            rtxt = str(reason)
            if "407" in rtxt or "Proxy Authentication Required" in rtxt:
                return 407, None, "代理鉴权失败（HTTP 407，请核对代理账密或白名单）"
            if isinstance(reason, (socket.timeout, TimeoutError)):
                return None, None, f"timeout: {reason}"
            if isinstance(reason, ssl.SSLError):
                return None, None, f"tls_error: {reason}"
            return None, None, f"connect_error: {reason}"
        except ssl.SSLError as e:
            return None, None, f"tls_error: {e}"
        except OSError as e:
            etxt = str(e)
            if "407" in etxt or "Proxy Authentication Required" in etxt:
                return 407, None, "代理鉴权失败（HTTP 407，请核对代理账密或白名单）"
            return None, None, f"connect_error: {e}"

    t0 = time.monotonic()
    status, raw, err = _call_once()
    attempts = 0
    while (err is not None and status != 407) and attempts < retries:
        attempts += 1
        sleep_fn(0.8)
        status, raw, err = _call_once()
    latency = round((time.monotonic() - t0) * 1000, 1)
    safe_head = _mask_ipv4_text(sanitize_head(raw, 240))

    if status == 407:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=407, latency_ms=latency,
            error=err or "代理鉴权失败（HTTP 407，请核对代理账密或白名单）",
            url=target_url, method="PROXY", error_class="auth_or_quota",
            response_head=safe_head, project_id=project_id,
            evidence_json=json.dumps({"proxy_node": proxy_label}, ensure_ascii=False),
        )

    if err or status is None:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency,
            error=_mask_ipv4_text(err) or "代理隧道连接无响应",
            url=target_url, method="PROXY", error_class=_net_error_class(err or "connect_error"),
            response_head=safe_head, project_id=project_id,
            evidence_json=json.dumps({"proxy_node": proxy_label}, ensure_ascii=False),
        )

    if not (int(lo) <= status <= int(hi)):
        ecls = "http_5xx" if 500 <= status <= 599 else ("auth_or_quota" if status in (401, 403) else "http_4xx")
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency,
            error=f"经代理访问目标返回 HTTP {status}（期望 [{lo}, {hi}]）",
            url=target_url, method="PROXY", error_class=ecls,
            response_head=safe_head, project_id=project_id,
            evidence_json=json.dumps({"proxy_node": proxy_label}, ensure_ascii=False),
        )

    if keyword:
        text = (raw or b"").decode("utf-8", errors="replace")
        if keyword not in text:
            return ProbeResult(
                check["id"], API, MODE_BUSINESS, ts, FAILURE,
                status=status, latency_ms=latency,
                error=f"代理目标响应缺少关键字：{keyword}",
                url=target_url, method="PROXY", error_class="keyword_mismatch",
                response_head=safe_head, project_id=project_id,
                evidence_json=json.dumps({"proxy_node": proxy_label}, ensure_ascii=False),
            )

    # 响应体积基线检查
    bytes_ok, byte_len, bytes_err = _check_bytes_bounds(raw, cfg)
    if not bytes_ok:
        return ProbeResult(
            check["id"], API, MODE_BUSINESS, ts, FAILURE,
            status=status, latency_ms=latency, error=bytes_err,
            url=target_url, method="PROXY", error_class="size_out_of_bounds",
            response_head=safe_head, project_id=project_id,
            evidence_json=json.dumps({"proxy_node": proxy_label, "response_bytes": byte_len}, ensure_ascii=False),
        )

    # 提取出口国家/地区信息（严禁落盘完整出口 IP）
    doc = _parse_json(raw)
    ev: dict[str, Any] = {"proxy_node": proxy_label}
    if cfg.get("min_bytes") is not None or cfg.get("max_bytes") is not None:
        ev["response_bytes"] = byte_len
    if isinstance(doc, dict):
        country = doc.get("country") or doc.get("country_code") or (doc.get("location") or {}).get("country")
        if country:
            ev["exit_country"] = str(country)
        raw_ip = doc.get("ip") or doc.get("query")
        if isinstance(raw_ip, str) and raw_ip:
            ev["exit_ip_masked"] = _mask_ipv4_text(raw_ip)

    return ProbeResult(
        check["id"], API, MODE_BUSINESS, ts, SUCCESS,
        status=status, latency_ms=latency, url=target_url, method="PROXY",
        biz_code=200, error_class="ok", response_head=safe_head,
        result_count=1, project_id=project_id,
        evidence_json=json.dumps(ev, ensure_ascii=False),
    )


def run_generic_check(project_id: str, check: dict[str, Any], *,
                      env_map: Mapping[str, str] | None = None,
                      screenshot_dir: str | None = None,
                      clock: Clock | None = None) -> ProbeResult:
    ctype = check.get("type")
    if ctype == "http_ping":
        return run_http_ping(project_id, check, clock=clock)
    if ctype == "sitemap_audit":
        return run_sitemap_audit(project_id, check, clock=clock)
    if ctype == "proxy_probe":
        return run_proxy_probe(project_id, check, env_map=env_map, clock=clock)
    if ctype == "api_request":
        return run_api_request(project_id, check, env_map=env_map, clock=clock)
    if ctype == "api_async":
        return run_api_async(project_id, check, env_map=env_map, clock=clock)
    if ctype == "browser_render":
        from .browser_probe import run_browser_render
        return run_browser_render(project_id, check, screenshot_dir=screenshot_dir,
                                  env_map=env_map, clock=clock)
    raise ValueError(f"unsupported check type: {ctype}")
