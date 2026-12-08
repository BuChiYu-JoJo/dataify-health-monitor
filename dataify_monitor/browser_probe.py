"""L3 通用轻量浏览器渲染巡检探针（Playwright，可选依赖）。

核心职责（专注高信噪比，不做脆弱长流程点击）：
1. 白屏检测（document.body.innerText 长度下限 + 可选关键元素 wait_selector）；
2. JS 运行时异常监听（pageerror + console.error）；
3. 静态资源与接口失败监听（CSS / JS / 图片 4xx-5xx，支持 ignore_asset_patterns 过滤第三方统计噪声）；
4. 失败自动重试 1 次防抖；最终失败时留存本地 PNG 截图（7 天滚动清理），并支持通过环境变量
   MONITOR_IMAGE_UPLOAD_URL 可选上传换取公网 HTTPS URL 供钉钉 Markdown 卡片直接展示。
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping

from . import USER_AGENT
from .catalog import PAGE
from .ledger import FAILURE, MODE_BROWSER, SUCCESS, Clock, ProbeResult, SystemClock
from .probe import sanitize_head

DEFAULT_SCREENSHOT_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "var", "screenshots",
)
SCREENSHOT_RETENTION_DAYS = 7
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.\-]")


def is_playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _parse_viewport(raw: str | None) -> dict[str, int]:
    if raw and "x" in str(raw).lower():
        parts = str(raw).lower().split("x", 1)
        try:
            return {"width": max(320, int(parts[0])), "height": max(320, int(parts[1]))}
        except ValueError:
            pass
    return {"width": 1440, "height": 900}


def prune_old_screenshots(root_dir: str, retention_days: int = SCREENSHOT_RETENTION_DAYS,
                          now: float | None = None,
                          keep_path: str | None = None) -> int:
    if not root_dir or not os.path.isdir(root_dir):
        return 0
    cutoff = (time.time() if now is None else float(now)) - max(1, retention_days) * 86400.0
    keep_real = os.path.realpath(keep_path) if keep_path else None
    removed = 0
    for dirpath, _, filenames in os.walk(root_dir):
        for fn in filenames:
            if not fn.lower().endswith(".png"):
                continue
            fp = os.path.join(dirpath, fn)
            if keep_real and os.path.realpath(fp) == keep_real:
                continue
            try:
                if os.path.getmtime(fp) < cutoff:
                    os.unlink(fp)
                    removed += 1
            except OSError:
                pass
    return removed


def upload_screenshot_if_configured(png_bytes: bytes, filename: str,
                                    *, upload_url: str | None = None,
                                    upload_token: str | None = None,
                                    env_map: Mapping[str, str] | None = None,
                                    timeout: float = 15.0) -> str | None:
    """可选图床上传钩子：POST PNG 字节，期望返回 JSON {"url": "https://..."}。失败静默返回 None。"""
    env = os.environ if env_map is None else env_map
    u = (upload_url if upload_url is not None else str(env.get("MONITOR_IMAGE_UPLOAD_URL", ""))).strip()
    if not u:
        return None
    tok = (upload_token if upload_token is not None else str(env.get("MONITOR_IMAGE_UPLOAD_TOKEN", ""))).strip()
    headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "image/png",
        "X-Filename": filename,
    }
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(u, data=png_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            doc = json.loads(resp.read(16 * 1024).decode("utf-8", errors="replace"))
        if isinstance(doc, dict):
            url_val = doc.get("url") or (doc.get("data") or {}).get("url")
            if isinstance(url_val, str) and url_val.startswith(("https://", "http://")):
                return url_val
    except Exception:  # noqa: BLE001 - 上传失败绝不影响本地截图留存与告警发送
        return None
    return None


def _run_once_playwright(url: str, cfg: dict[str, Any], *,
                         save_screenshot_path: str | None) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    vp = _parse_viewport(cfg.get("viewport"))
    timeout_ms = int(float(cfg.get("timeout_s", 25)) * 1000)
    wait_until = str(cfg.get("wait_until", "domcontentloaded"))
    if wait_until not in ("load", "domcontentloaded", "networkidle", "commit"):
        wait_until = "domcontentloaded"
    wait_selector = str(cfg.get("wait_selector") or "").strip()
    min_text_len = int(cfg.get("min_text_len", 50))
    fail_console = bool(cfg.get("fail_on_console_error", True))
    fail_pageerr = bool(cfg.get("fail_on_page_error", True))
    fail_assets = bool(cfg.get("fail_on_asset_4xx_5xx", True))
    ignore_pats = [str(p).lower() for p in (cfg.get("ignore_asset_patterns") or []) if p]

    console_errors: list[str] = []
    page_errors: list[str] = []
    failed_assets: list[dict[str, Any]] = []
    main_status: int | None = None
    title = ""
    text_len = 0
    selector_ok = True
    nav_error: str | None = None
    screenshot_bytes: bytes | None = None

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(viewport=vp, user_agent=USER_AGENT)
            page = ctx.new_page()

            def _on_console(msg):
                if msg.type == "error":
                    txt = sanitize_head(msg.text, 240) or "console.error"
                    low = txt.lower()
                    # Chromium 对 4xx/5xx 资源会自动发 "Failed to load resource:"，
                    # 此类网络资源故障由 _on_response -> failed_assets 精确归类，避免误报为 JS 崩溃
                    if low.startswith("failed to load resource:"):
                        return
                    if not any(pat in low for pat in ignore_pats):
                        console_errors.append(txt)

            def _on_pageerror(exc):
                page_errors.append(sanitize_head(str(exc), 240) or "pageerror")

            def _on_response(resp):
                try:
                    st = resp.status
                    rurl = resp.url
                    if st >= 400 and rurl != url:
                        if not any(pat in rurl.lower() for pat in ignore_pats):
                            failed_assets.append({
                                "status": st,
                                "url": sanitize_head(rurl, 200),
                                "type": resp.request.resource_type,
                            })
                except Exception:  # noqa: BLE001
                    pass

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("response", _on_response)

            try:
                resp = page.goto(url, wait_until=wait_until, timeout=timeout_ms)
                main_status = resp.status if resp is not None else None
                # 稍微给异步图片/脚本 300ms 落地机会
                page.wait_for_timeout(300)
                if wait_selector:
                    try:
                        page.wait_for_selector(wait_selector, state="visible", timeout=min(5000, timeout_ms))
                    except Exception:  # noqa: BLE001
                        selector_ok = False
                title = (page.title() or "")[:120]
                text_len = int(page.evaluate(
                    "() => (document.body && document.body.innerText ? document.body.innerText.trim().length : 0)"
                ) or 0)
            except Exception as e:  # noqa: BLE001
                nav_error = f"{type(e).__name__}: {e}"

            # 汇总失败原因
            reasons: list[str] = []
            error_class = "ok"
            if nav_error:
                reasons.append(nav_error)
                error_class = "timeout" if "timeout" in nav_error.lower() else "transport"
            elif main_status is not None and main_status >= 400:
                reasons.append(f"主页面 HTTP {main_status}")
                error_class = "http_5xx" if main_status >= 500 else "http_4xx"
            else:
                if text_len < min_text_len:
                    reasons.append(f"疑似白屏（正文仅 {text_len} 字 < 阈值 {min_text_len}）")
                    error_class = "frontend_blank"
                if wait_selector and not selector_ok:
                    reasons.append(f"关键元素未渲染可见：{wait_selector}")
                    if error_class == "ok":
                        error_class = "frontend_blank"
                if fail_pageerr and page_errors:
                    reasons.append(f"JS 运行时报错 {len(page_errors)} 条")
                    if error_class == "ok":
                        error_class = "frontend_js_error"
                if fail_console and console_errors:
                    reasons.append(f"Console Error {len(console_errors)} 条")
                    if error_class == "ok":
                        error_class = "frontend_js_error"
                if fail_assets and failed_assets:
                    reasons.append(f"静态资源/子请求失败 {len(failed_assets)} 条")
                    if error_class == "ok":
                        error_class = "static_asset_error"

            if reasons and save_screenshot_path and bool(cfg.get("screenshot_on_fail", True)):
                try:
                    os.makedirs(os.path.dirname(save_screenshot_path), exist_ok=True)
                    screenshot_bytes = page.screenshot(path=save_screenshot_path, full_page=False)
                except Exception:  # noqa: BLE001
                    screenshot_bytes = None
            ctx.close()
        finally:
            browser.close()

    return {
        "ok": len(reasons) == 0,
        "status": main_status,
        "error": "; ".join(reasons) if reasons else None,
        "error_class": error_class,
        "title": title,
        "text_len": text_len,
        "console_errors": console_errors[:10],
        "page_errors": page_errors[:10],
        "failed_assets": failed_assets[:15],
        "screenshot_bytes": screenshot_bytes,
    }


def run_browser_render(project_id: str, check: dict[str, Any], *,
                       screenshot_dir: str | None = None,
                       env_map: Mapping[str, str] | None = None,
                       clock: Clock | None = None,
                       runner_fn: Callable[..., dict[str, Any]] | None = None,
                       upload_fn: Callable[[bytes, str], str | None] | None = None) -> ProbeResult:
    clock = clock or SystemClock()
    cfg = check["config"]
    url = str(cfg["url"]).strip()
    ts = clock.now()

    if runner_fn is None and not is_playwright_available():
        return ProbeResult(
            check["id"], PAGE, MODE_BROWSER, ts, FAILURE,
            error="当前环境未安装 playwright（请运行 pip install playwright && playwright install chromium）",
            url=url, method="BROWSER", error_class="playwright_not_installed",
            project_id=project_id,
        )

    exec_fn = runner_fn or _run_once_playwright
    retries = max(0, int(cfg.get("retry_on_fail", 1)))
    base_dir = screenshot_dir or DEFAULT_SCREENSHOT_DIR
    safe_proj = _SAFE_NAME_RE.sub("_", project_id)
    safe_cid = _SAFE_NAME_RE.sub("_", check["id"])
    filename = f"{safe_cid}_{int(ts)}.png"
    save_path = os.path.join(base_dir, safe_proj, filename)

    t0 = time.monotonic()
    attempt = 0
    out: dict[str, Any] = {}
    while True:
        is_last = attempt >= retries
        out = exec_fn(url, cfg, save_screenshot_path=(save_path if is_last else None))
        if out.get("ok") or is_last:
            break
        attempt += 1
    latency = round((time.monotonic() - t0) * 1000, 1)

    evidence: dict[str, Any] = {
        "title": out.get("title", ""),
        "text_len": out.get("text_len", 0),
        "console_errors": out.get("console_errors") or [],
        "page_errors": out.get("page_errors") or [],
        "failed_assets": out.get("failed_assets") or [],
    }
    if not out.get("ok"):
        png_bytes = out.get("screenshot_bytes")
        if png_bytes and os.path.exists(save_path):
            evidence["screenshot_file"] = f"{safe_proj}/{filename}"
            up = upload_fn or (lambda b, fn: upload_screenshot_if_configured(b, fn, env_map=env_map))
            public_url = up(png_bytes, filename)
            if public_url:
                evidence["screenshot_url"] = public_url
            prune_old_screenshots(base_dir, keep_path=save_path)

    return ProbeResult(
        check["id"], PAGE, MODE_BROWSER, ts,
        SUCCESS if out.get("ok") else FAILURE,
        status=out.get("status"), latency_ms=latency,
        error=out.get("error"), url=url, method="BROWSER",
        error_class=out.get("error_class") or ("ok" if out.get("ok") else "frontend_blank"),
        project_id=project_id,
        evidence_json=json.dumps(evidence, ensure_ascii=False),
    )
