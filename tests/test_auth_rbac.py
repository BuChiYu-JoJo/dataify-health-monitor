"""多用户认证、RBAC 权限拦截（admin/viewer）、审计日志脱敏与 Secrets Fernet 静态加密迁移测试。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from dataify_monitor import cli
from dataify_monitor import secrets_store as secmod
from dataify_monitor.ui import create_app


def _make_client(tmp_path, _isolated_config, *, auth_required: bool = True):
    outbox = tmp_path / "outbox.sqlite"
    state = tmp_path / "alert_state.json"
    db_path = tmp_path / "monitor.sqlite"
    projects_path = tmp_path / "projects.json"
    secrets_path = tmp_path / "secrets.json"
    app = create_app(
        str(_isolated_config),
        str(outbox),
        str(state),
        db_path=str(db_path),
        projects_path=str(projects_path),
        secrets_path=str(secrets_path),
        auth_required=auth_required,
        web_dist_dir=None,
    )
    return TestClient(app, base_url="http://127.0.0.1:8765"), {
        "db_path": db_path,
        "projects_path": projects_path,
        "secrets_path": secrets_path,
        "outbox": outbox,
    }


def test_bootstrap_login_rbac_and_audit_redaction(tmp_path, _isolated_config):
    client, paths = _make_client(tmp_path, _isolated_config, auth_required=True)

    # 1) 未初始化前：auth/status 提示 needs_bootstrap，业务 API 返回 401
    r = client.get("/api/auth/status")
    assert r.status_code == 200
    j = r.json()
    assert j["auth_required"] is True and j["needs_bootstrap"] is True and j["authenticated"] is False

    r_unauth = client.get("/api/projects")
    assert r_unauth.status_code == 401

    # 2) 首次引导创建 Admin（短密码被拒绝）
    r_bad = client.post("/api/auth/bootstrap", json={"username": "admin", "password": "123"})
    assert r_bad.status_code == 400

    r_boot = client.post("/api/auth/bootstrap", json={
        "username": "admin", "password": "AdminPassword123!", "display_name": "主管理员",
    })
    assert r_boot.status_code == 201
    assert r_boot.json()["user"]["role"] == "admin"

    # 二次 bootstrap 必须拒绝 409
    r_boot2 = client.post("/api/auth/bootstrap", json={"username": "admin2", "password": "AdminPassword123!"})
    assert r_boot2.status_code == 409

    # 3) Admin 已自动带 Cookie 登录，可读写项目、创建 viewer、写加密密钥
    assert client.get("/api/projects").status_code == 200
    r_u = client.post("/api/users", json={
        "username": "qa_viewer", "password": "ViewerPassword123!", "role": "viewer", "display_name": "只读观察员",
    })
    assert r_u.status_code == 201

    # 最后一个活跃 admin 不允许删除或降级
    assert client.put("/api/users/admin", json={"role": "viewer"}).status_code == 409
    assert client.put("/api/users/admin", json={"enabled": False}).status_code == 409

    # 写入密钥并验证磁盘无明文
    secret_plain = "tok_fernet_encrypted_998877"
    r_sec = client.put("/api/projects/dataify/secrets", json={"name": "DATAIFY_CANARY_TOKEN", "value": secret_plain})
    assert r_sec.status_code == 200
    assert r_sec.json()["vault_status"]["encrypted"] is True
    assert secret_plain not in paths["secrets_path"].read_text(encoding="utf-8")

    # 审计日志包含关键操作且绝对不包含明文密码或密钥
    r_aud = client.get("/api/audit-logs")
    assert r_aud.status_code == 200
    aud_txt = json.dumps(r_aud.json(), ensure_ascii=False)
    assert "auth.bootstrap" in aud_txt and "user.create" in aud_txt and "secret.set" in aud_txt
    assert "AdminPassword123!" not in aud_txt
    assert "ViewerPassword123!" not in aud_txt
    assert secret_plain not in aud_txt

    # 4) 切换登录为 viewer：允许所有只读 GET，但拦截全部写操作、试跑、调度与用户/审计管理
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/projects").status_code == 401

    r_login = client.post("/api/auth/login", json={"username": "qa_viewer", "password": "ViewerPassword123!"})
    assert r_login.status_code == 200 and r_login.json()["user"]["role"] == "viewer"

    assert client.get("/api/projects").status_code == 200
    assert client.get("/api/projects/dataify/overview").status_code == 200
    assert client.get("/api/projects/dataify/trends?range=24h").status_code == 200
    assert client.get("/api/projects/dataify/secrets").status_code == 200

    # viewer 被拒绝的敏感读与全部写操作
    assert client.get("/api/users").status_code == 403
    assert client.get("/api/audit-logs").status_code == 403
    assert client.post("/api/projects", json={"id": "p2", "name": "P2"}).status_code == 403
    assert client.post("/api/scheduler/start", json={}).status_code == 403
    assert client.put("/api/projects/dataify/secrets", json={"name": "X_KEY", "value": "abc"}).status_code == 403
    assert client.post("/api/projects/dataify/checks/l1.www.home/test", json={}).status_code == 403

    # viewer 可以修改自己的密码，修改后旧密码失效、新密码可用
    r_pw = client.post("/api/auth/password", json={
        "old_password": "ViewerPassword123!",
        "new_password": "ViewerNewPass456!",
    })
    assert r_pw.status_code == 200
    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"username": "qa_viewer", "password": "ViewerPassword123!"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "qa_viewer", "password": "ViewerNewPass456!"}).status_code == 200


def test_secrets_plaintext_v1_auto_migrates_to_fernet_v2(tmp_path):
    sp = tmp_path / "secrets.json"
    plain_secret = "tok_legacy_plaintext_123456"
    # 模拟旧版 v1 明文文件
    sp.write_text(json.dumps({
        "version": 1,
        "updated_at": "2026-12-01T00:00:00+00:00",
        "projects": {
            "dataify": {
                "DATAIFY_CANARY_TOKEN": {"value": plain_secret, "updated_at": "2026-12-01T00:00:00+00:00"},
            }
        },
    }), encoding="utf-8")

    # 首次读取自动解密并透明原地升级为 v2 加密格式
    env = secmod.resolve_env_for_project("dataify", str(sp), base_env={})
    assert env["DATAIFY_CANARY_TOKEN"] == plain_secret

    raw_after = sp.read_text(encoding="utf-8")
    assert plain_secret not in raw_after
    parsed = json.loads(raw_after)
    assert parsed["version"] == 2 and parsed["encrypted"] is True and parsed["ciphertext"]
    assert (tmp_path / ".master_key").exists()

    # 再次读取仍能准确还原
    env2 = secmod.resolve_env_for_project("dataify", str(sp), base_env={})
    assert env2["DATAIFY_CANARY_TOKEN"] == plain_secret
    st = secmod.vault_encryption_status(str(sp))
    assert st["encrypted"] is True and st["error"] is None


def test_cli_create_user(tmp_path, capsys):
    db_path = tmp_path / "cli_users.sqlite"
    rc = cli.main([
        "create-user", "--db", str(db_path),
        "--username", "ops_admin", "--password", "OpsSecret123!", "--role", "admin",
        "--display-name", "运维管理员",
    ])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["user"]["username"] == "ops_admin" and out["user"]["role"] == "admin"
