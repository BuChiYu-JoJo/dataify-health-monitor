"""项目级密钥保险箱（Secrets Vault：只写不回显 + 独立隔离存储 + 热生效）全链路测试。"""

from __future__ import annotations

import http.client
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dataify_monitor import secrets_store as secmod
from dataify_monitor.ui import make_server


def _req(port, method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = {"Content-Type": "application/json"}
    data = None if body is None else json.dumps(body).encode("utf-8")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", errors="replace")


def test_mask_secret_and_precedence(tmp_path):
    sp = str(tmp_path / "secrets.json")
    assert secmod.mask_secret("abc123") == "••••••"
    assert secmod.mask_secret("tok_live_abcdefgh1234") == "••••1234"
    masked_url = secmod.mask_secret("https://oapi.dingtalk.com/robot/send?access_token=deadbeef9876")
    assert masked_url == "https://oapi.dingtalk.com/••••9876"
    assert "deadbeef" not in masked_url

    # 校验拦截非法变量名与空值
    with pytest.raises(secmod.SecretStoreError):
        secmod.set_project_secret("shop", "bad-name", "val", sp)
    with pytest.raises(secmod.SecretStoreError):
        secmod.set_project_secret("shop", "GOOD_NAME", "   ", sp)

    # 优先级：前端密钥库覆盖系统环境变量，删除后自动回退
    base = {"SHOP_TOKEN": "from_env_1111"}
    secmod.set_project_secret("shop", "SHOP_TOKEN", "from_vault_9999", sp)
    merged = secmod.resolve_env_for_project("shop", sp, base_env=base)
    assert merged["SHOP_TOKEN"] == "from_vault_9999"

    assert secmod.delete_project_secret("shop", "SHOP_TOKEN", sp) is True
    merged2 = secmod.resolve_env_for_project("shop", sp, base_env=base)
    assert merged2["SHOP_TOKEN"] == "from_env_1111"


def test_secrets_vault_api_hot_reload_and_never_leaks_plaintext(tmp_path, _isolated_config):
    seen_auth: list[str | None] = []

    class AuthTarget(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_POST(self):
            auth = self.headers.get("Authorization")
            seen_auth.append(auth)
            if auth == "Bearer tok_super_secret_9876":
                b = json.dumps({"code": 200, "data": ["ok"]}).encode()
                self.send_response(200)
            else:
                b = json.dumps({"code": 401, "msg": "unauthorized"}).encode()
                self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    target = ThreadingHTTPServer(("127.0.0.1", 0), AuthTarget)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    target_url = f"http://127.0.0.1:{target.server_address[1]}/search"

    projects_path = str(tmp_path / "projects.json")
    secrets_path = str(tmp_path / "secrets.json")
    db_path = str(tmp_path / "monitor.sqlite")
    outbox_path = str(tmp_path / "outbox.sqlite")
    state_path = str(tmp_path / "alert_state.json")

    srv = make_server(
        "127.0.0.1", 0, str(_isolated_config), outbox_path, state_path,
        db_path=db_path, projects_path=projects_path, secrets_path=secrets_path,
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        # 1) 创建项目 + 引用 {{ENV:SHOP_SECRET_TOKEN}} 的免费 L2 监控器
        st, _ = _req(port, "POST", "/api/projects", {
            "id": "shop", "name": "电商系统", "daily_budget_points": 0,
            "notify_env_prefix": "SHOP_ALERT_",
        })
        assert st == 201
        st, _ = _req(port, "POST", "/api/projects/shop/checks", {
            "id": "l2.auth", "name": "鉴权搜索接口", "group": "核心API", "type": "api_request",
            "interval_s": 300, "estimated_cost": 0.0,
            "config": {
                "url": target_url, "method": "POST",
                "headers": {"Authorization": "Bearer {{ENV:SHOP_SECRET_TOKEN}}"},
                "assertions": {"biz_code_path": "$.code", "biz_code_expect": [200], "non_empty_path": "$.data"},
            },
        })
        assert st == 201

        # 2) 配置前试跑 -> missing_env
        st, tr0 = _req(port, "POST", "/api/projects/shop/checks/l2.auth/test", {})
        assert st == 200 and tr0["result"]["error_class"] == "missing_env"
        assert "SHOP_SECRET_TOKEN" in tr0["result"]["error"]

        # 3) 通过前端 API 写入密钥（只写不回显明文）
        secret_plain = "tok_super_secret_9876"
        st, j_put = _req(port, "PUT", "/api/projects/shop/secrets", {
            "name": "SHOP_SECRET_TOKEN", "value": secret_plain,
        })
        assert st == 200
        assert secret_plain not in json.dumps(j_put, ensure_ascii=False)
        item = next(x for x in j_put["secrets"] if x["name"] == "SHOP_SECRET_TOKEN")
        assert item["configured"] is True and item["source"] == "vault" and item["masked"] == "••••9876"

        # 4) GET 列表与 overview 均不泄漏明文，且 projects.json 中绝对没有明文
        st, j_get = _req(port, "GET", "/api/projects/shop/secrets")
        assert st == 200 and secret_plain not in json.dumps(j_get, ensure_ascii=False)
        st, j_ov = _req(port, "GET", "/api/projects/shop/overview")
        assert st == 200 and secret_plain not in json.dumps(j_ov, ensure_ascii=False)
        assert j_ov["project"]["env"]["referenced_vars"]["SHOP_SECRET_TOKEN"] is True
        with open(projects_path, encoding="utf-8") as f:
            assert secret_plain not in f.read()

        # 5) 无需重启，立即试跑成功并携带真实 Bearer Token
        st, tr1 = _req(port, "POST", "/api/projects/shop/checks/l2.auth/test", {})
        assert st == 200 and tr1["result"]["outcome"] == "success"
        assert seen_auth[-1] == f"Bearer {secret_plain}"

        # 6) 删除密钥后立即回退为未配置
        st, j_del = _req(port, "DELETE", "/api/projects/shop/secrets/SHOP_SECRET_TOKEN")
        assert st == 200
        item2 = next(x for x in j_del["secrets"] if x["name"] == "SHOP_SECRET_TOKEN")
        assert item2["configured"] is False and item2["in_vault"] is False
    finally:
        srv.shutdown()
        srv.server_close()
        target.shutdown()
        target.server_close()
