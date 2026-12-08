"""v0.3 多项目控制台 REST API、前端试跑计费二次确认、截图安全白名单与 L0 ingest 预留口测试。"""

from __future__ import annotations

import http.client
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from dataify_monitor.ui import make_server


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    ctype = (r.getheader("Content-Type") or "").lower()
    if "image/png" in ctype:
        return r.status, raw
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", errors="replace")


def _start_target_mock():
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            b = b"hello shop ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_POST(self):
            b = json.dumps({"code": 200, "data": ["ok"]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_multi_project_api_crud_test_run_screenshots_and_l0_ingest(tmp_path, _isolated_config):
    target_srv, target_base = _start_target_mock()
    projects_path = str(tmp_path / "projects.json")
    db_path = str(tmp_path / "monitor.sqlite")
    outbox_path = str(tmp_path / "outbox.sqlite")
    state_path = str(tmp_path / "alert_state.json")
    shots_dir = str(tmp_path / "screenshots")

    srv = make_server(
        "127.0.0.1", 0, str(_isolated_config), outbox_path, state_path,
        db_path=db_path, projects_path=projects_path, screenshot_dir=shots_dir,
        web_dist_dir=None,
    )
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    try:
        # 1) 默认预置 Dataify 项目
        st, j = req(port, "GET", "/api/projects")
        assert st == 200 and j["projects"][0]["id"] == "dataify"

        # 2) 新建第二个项目 shop
        st, j2 = req(port, "POST", "/api/projects", {
            "id": "shop", "name": "电商系统", "daily_budget_points": 1.0,
            "notify_env_prefix": "SHOP_ALERT_",
        })
        assert st == 201 and j2["project"]["id"] == "shop"

        # 3) 添加免费 L1 + 付费 L2 + 被动 L0 项
        st, _ = req(port, "POST", "/api/projects/shop/checks", {
            "id": "l1.home", "name": "电商首页", "group": "前端", "type": "http_ping",
            "interval_s": 60, "estimated_cost": 0.0,
            "config": {"url": target_base + "/home", "keyword": "shop ok"},
        })
        assert st == 201

        st, _ = req(port, "POST", "/api/projects/shop/checks", {
            "id": "l2.search", "name": "商品搜索", "group": "核心API", "type": "api_request",
            "interval_s": 600, "estimated_cost": 0.02,
            "config": {
                "url": target_base + "/search", "method": "POST",
                "assertions": {"biz_code_path": "$.code", "biz_code_expect": [200], "non_empty_path": "$.data"},
            },
        })
        assert st == 201

        st, _ = req(port, "POST", "/api/projects/shop/checks", {
            "id": "l0.gateway", "name": "网关实时聚合", "group": "网关", "type": "metric_ingest",
            "interval_s": 60, "config": {},
        })
        assert st == 201

        # 4) 免费 L1 一键试跑直接成功
        st, tr1 = req(port, "POST", "/api/projects/shop/checks/l1.home/test", {})
        assert st == 200 and tr1["result"]["outcome"] == "success"

        # 5) 付费 L2 未传 confirm_cost -> 409 拦截；确认后执行并扣减 shop 项目独立预算
        st, tr_deny = req(port, "POST", "/api/projects/shop/checks/l2.search/test", {})
        assert st == 409 and tr_deny["requires_confirmation"] is True

        st, tr_paid = req(port, "POST", "/api/projects/shop/checks/l2.search/test", {"confirm_cost": True})
        assert st == 200 and tr_paid["result"]["outcome"] == "success"
        assert tr_paid["budget_today"]["spent_points"] == 0.02

        # 6) 项目总览正确聚合结果（且不与 dataify 串数据）
        st, ov = req(port, "GET", "/api/projects/shop/overview")
        assert st == 200 and ov["latest"]["l1.home"]["outcome"] == "success"
        assert ov["project"]["budget_today"]["spent_points"] == 0.02

        # 7) L0 预留 HTTP ingest 接口直接触发判定与 AI 摘要，并正确反写 Outbox 投递状态
        st, ing = req(port, "POST", "/api/projects/shop/ingest", {
            "dry_run_notify": True,
            "items": [{"check_id": "l0.gateway", "total": 100, "ok": 60, "http_5xx": 10, "biz_5xx": 0}],
        })
        assert st == 200 and ing["ingested_records"] == 100 and ing["alerts_emitted"] >= 1
        assert ing["triage"]["category"] == "domain_or_gateway_outage"
        st_ov2, ov2 = req(port, "GET", "/api/projects/shop/overview")
        assert st_ov2 == 200 and ov2["alerts"]["recent"][0]["status"] == "dry_run_previewed"

        # 7.5) 一键测试推送：未配通道返回 400 unsent_no_channel；配本机 mock Webhook 后返回 200 sent
        st_nt0, nt0 = req(port, "POST", "/api/projects/shop/notify/test", {})
        assert st_nt0 == 400 and nt0["status"] == "unsent_no_channel"
        st_sp, _ = req(port, "PUT", "/api/projects/shop/secrets", {
            "name": "SHOP_ALERT_WEBHOOK_URL", "value": target_base + "/hook",
        })
        assert st_sp == 200
        st_nt1, nt1 = req(port, "POST", "/api/projects/shop/notify/test", {})
        assert st_nt1 == 200 and nt1["status"] == "sent" and nt1["channel"] == "webhook"

        # 8) 截图安全访问 + 防目录穿越
        os.makedirs(os.path.join(shots_dir, "shop"), exist_ok=True)
        with open(os.path.join(shots_dir, "shop", "test_1.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\nfake")
        st, png = req(port, "GET", "/api/screenshots/shop/test_1.png")
        assert st == 200 and png.startswith(b"\x89PNG")
        st_bad, _ = req(port, "GET", "/api/screenshots/shop/..%2Fsecret.png")
        assert st_bad in (400, 404)

        # 9) 项目级阈值合法更新与非法越界拦截
        st_ok, j_ok = req(port, "PUT", "/api/projects/shop", {
            "thresholds": {
                "consecutive_failures": 5,
                "api_window_s": 600,
                "api_min_success_rate_pct": 85.0,
                "http5xx_consecutive": 2,
                "http5xx_max_ratio_pct": 10.0,
                "api_min_samples_for_ratio": 10,
                "resolve_after_ok": 2,
                "browser_consecutive_failures": 3,
                "isolate_auth_quota": False,
            }
        })
        assert st_ok == 200
        assert j_ok["project"]["thresholds"]["consecutive_failures"] == 5
        assert j_ok["project"]["thresholds"]["isolate_auth_quota"] is False

        st_err1, j_err1 = req(port, "PUT", "/api/projects/shop", {
            "thresholds": {"consecutive_failures": 0}
        })
        assert st_err1 == 400 and any("consecutive_failures" in e for e in j_err1.get("errors", []))

        st_err2, j_err2 = req(port, "PUT", "/api/projects/shop", {
            "thresholds": {"api_min_success_rate_pct": 120, "isolate_auth_quota": "yes"}
        })
        assert st_err2 == 400 and len(j_err2.get("errors", [])) >= 2

        # 10) 收口后的 4 标签页统一工作台（移除侧栏旧兼容视图，保留 4 大产品视图与定时巡检按钮）
        st_html, html = req(port, "GET", "/")
        assert st_html == 200
        assert "项目预算与阈值" in html
        assert "view-settings" in html
        assert "启动定时巡检" in html
        assert "经典目录与阈值" not in html
        assert "DATAIFY 兼容视图" not in html

        # 11) 前端一键启停定时巡检：默认停止 + 收费项未确认返回 409 + 免费启动与停止
        st_sc0, sc0 = req(port, "GET", "/api/scheduler")
        assert st_sc0 == 200 and sc0["scheduler"]["running"] is False
        assert sc0["scheduler"]["paid_check_count"] >= 1

        st_sc_deny, sc_deny = req(port, "POST", "/api/scheduler/start", {"enable_paid": True})
        assert st_sc_deny == 409 and sc_deny["requires_confirmation"] is True

        # 停用 dataify 预置外网项，只留本机 mock 的 shop 免费项进行真实调度闭环验证
        req(port, "PUT", "/api/projects/dataify", {"enabled": False})
        st_sc_on, sc_on = req(port, "POST", "/api/scheduler/start", {
            "enable_paid": False, "enable_browser": False, "dry_run_notify": True, "tick_seconds": 5,
        })
        assert st_sc_on == 200 and sc_on["scheduler"]["running"] is True
        import time as _t
        deadline = _t.time() + 5.0
        cycled = False
        while _t.time() < deadline:
            _, cur = req(port, "GET", "/api/scheduler")
            if cur["scheduler"]["cycle_count"] >= 1:
                cycled = True
                break
            _t.sleep(0.1)
        assert cycled is True

        st_sc_off, sc_off = req(port, "POST", "/api/scheduler/stop", {})
        assert st_sc_off == 200 and sc_off["scheduler"]["running"] is False
    finally:
        srv.shutdown()
        srv.server_close()
        target_srv.shutdown()
        target_srv.server_close()
