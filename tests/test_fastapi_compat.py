"""FastAPI OpenAPI、SPA 托管、安全响应头与健康探活专项测试。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from dataify_monitor.ui import create_app


def test_fastapi_openapi_spa_and_security_headers(tmp_path, _isolated_config):
    dist = tmp_path / "web_dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><div id='root'>SPA_OK</div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('ok');", encoding="utf-8")

    app = create_app(
        str(_isolated_config),
        str(tmp_path / "outbox.sqlite"),
        str(tmp_path / "alert_state.json"),
        db_path=str(tmp_path / "monitor.sqlite"),
        projects_path=str(tmp_path / "projects.json"),
        secrets_path=str(tmp_path / "secrets.json"),
        web_dist_dir=str(dist),
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    # 1) 健康探活与 OpenAPI 文档
    r_h = client.get("/api/health")
    assert r_h.status_code == 200 and r_h.json()["ok"] is True
    assert r_h.headers.get("x-frame-options") == "DENY"
    assert r_h.headers.get("x-content-type-options") == "nosniff"

    r_oa = client.get("/openapi.json")
    assert r_oa.status_code == 200 and "/api/projects" in r_oa.json()["paths"]

    # 2) SPA 托管与客户端路由回退
    r_root = client.get("/")
    assert r_root.status_code == 200 and "SPA_OK" in r_root.text
    r_spa = client.get("/projects/dataify/monitors")
    assert r_spa.status_code == 200 and "SPA_OK" in r_spa.text
    r_asset = client.get("/assets/app.js")
    assert r_asset.status_code == 200 and "console.log" in r_asset.text
    assert "immutable" in (r_asset.headers.get("cache-control") or "")

    # 3) 不存在的 /api/* 路由仍返回 404 JSON，不被 SPA 吞掉
    r_404 = client.get("/api/does-not-exist")
    assert r_404.status_code == 404 and r_404.json()["ok"] is False

    # 4) 非回环 Host 被 403 拦截
    r_bad_host = client.get("/api/health", headers={"Host": "evil.example.com"})
    assert r_bad_host.status_code == 403
