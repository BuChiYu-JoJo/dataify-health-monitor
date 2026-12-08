"""L3 通用 Playwright 浏览器渲染探针真实测试（白屏 / JS 报错 / 静态资源 403 裂图 / 现场截图 + 钉钉插图）。"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import T0
from dataify_monitor.browser_probe import is_playwright_available, run_browser_render
from dataify_monitor.evaluator import RULE_BROWSER_RENDER, evaluate_project_check
from dataify_monitor.ledger import FakeClock
from dataify_monitor.notify import Alert
from dataify_monitor.projects import DEFAULT_PROJECT_THRESHOLDS
from dataify_monitor.triage import rule_triage


def _start_html_mock():
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/healthy":
                html = b"<!doctype html><html><head><title>Healthy</title></head><body><h1>Welcome to Dataify Monitor</h1><p>This page renders completely fine with plenty of visible text content.</p></body></html>"
                return self._send(200, html, "text/html; charset=utf-8")
            if self.path == "/blank":
                return self._send(200, b"<!doctype html><html><body><div id='root'></div></body></html>", "text/html")
            if self.path == "/js-crash":
                html = b"<!doctype html><html><body><h1>Page with JS Crash</h1><p>Enough text content to pass blank check here easily.</p><script>throw new Error('Uncaught frontend crash!');</script></body></html>"
                return self._send(200, html, "text/html; charset=utf-8")
            if self.path == "/broken-img":
                html = b"<!doctype html><html><body><h1>Broken CDN Image Page</h1><p>Enough visible text content here so only broken asset fails.</p><img src='/cdn/403.png'></body></html>"
                return self._send(200, html, "text/html; charset=utf-8")
            if self.path == "/cdn/403.png":
                return self._send(403, b"Forbidden", "text/plain")
            self._send(404, b"Not Found", "text/plain")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.mark.skipif(not is_playwright_available(), reason="playwright 未安装")
def test_browser_render_real_playwright_four_scenarios(tmp_path):
    srv, base = _start_html_mock()
    sdir = str(tmp_path / "shots")
    clock = FakeClock(T0)
    try:
        # 1) 正常渲染页面：通过，不截多余图片
        r_ok = run_browser_render("demo", {
            "id": "b.ok", "type": "browser_render",
            "config": {"url": base + "/healthy", "min_text_len": 30, "retry_on_fail": 0},
        }, screenshot_dir=sdir, clock=clock)
        assert r_ok.ok and r_ok.error_class == "ok"
        assert not os.path.exists(os.path.join(sdir, "demo"))

        # 2) 白屏页面：检出 frontend_blank + 本地 PNG 留证 + AI 归因 frontend_blank_or_js_crash
        chk_blank = {
            "id": "b.blank", "type": "browser_render",
            "config": {"url": base + "/blank", "min_text_len": 30, "retry_on_fail": 0},
        }
        r_blank = run_browser_render("demo", chk_blank, screenshot_dir=sdir, clock=clock)
        assert not r_blank.ok and r_blank.error_class == "frontend_blank"
        ev_b = json.loads(r_blank.evidence_json)
        assert ev_b["screenshot_file"].endswith(".png")
        assert os.path.isfile(os.path.join(sdir, ev_b["screenshot_file"]))

        firings = evaluate_project_check(chk_blank, [r_blank], T0, DEFAULT_PROJECT_THRESHOLDS)
        assert [f.rule for f in firings] == [RULE_BROWSER_RENDER]
        rep_b = rule_triage([Alert("b.blank", "page", RULE_BROWSER_RENDER, "firing", T0, detail=firings[0].detail)],
                            [r_blank], project_name="演示项目")
        assert rep_b.category == "frontend_blank_or_js_crash"
        assert "/api/screenshots/" in rep_b.render_markdown()

        # 3) JS 运行时报错：检出 frontend_js_error + page_errors 采集
        r_js = run_browser_render("demo", {
            "id": "b.js", "type": "browser_render",
            "config": {"url": base + "/js-crash", "min_text_len": 20, "retry_on_fail": 0},
        }, screenshot_dir=sdir, clock=clock)
        assert not r_js.ok and r_js.error_class == "frontend_js_error"
        ev_js = json.loads(r_js.evidence_json)
        assert any("Uncaught frontend crash" in e for e in ev_js["page_errors"])

        # 4) 静态资源 403 裂图 + 图床上传钩子 -> AI 归因 static_asset_cdn_error + Markdown 嵌图供钉钉展示
        chk_img = {
            "id": "b.img", "type": "browser_render",
            "config": {"url": base + "/broken-img", "min_text_len": 20, "retry_on_fail": 0},
        }
        r_img = run_browser_render(
            "demo", chk_img, screenshot_dir=sdir, clock=clock,
            upload_fn=lambda png, fn: f"https://cdn.example.com/shots/{fn}",
        )
        assert not r_img.ok and r_img.error_class == "static_asset_error"
        ev_img = json.loads(r_img.evidence_json)
        assert any(a["status"] == 403 for a in ev_img["failed_assets"])
        assert ev_img["screenshot_url"].startswith("https://cdn.example.com/shots/")

        firings_img = evaluate_project_check(chk_img, [r_img], T0, DEFAULT_PROJECT_THRESHOLDS)
        rep_img = rule_triage(
            [Alert("b.img", "page", RULE_BROWSER_RENDER, "firing", T0, detail=firings_img[0].detail)],
            [r_img], project_name="演示项目",
        )
        assert rep_img.category == "static_asset_cdn_error"
        assert "![异常现场截图](https://cdn.example.com/shots/" in rep_img.render_markdown()
    finally:
        srv.shutdown()
        srv.server_close()
