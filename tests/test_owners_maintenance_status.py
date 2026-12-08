"""Stage 2 测试：技术负责人钉钉 @（故障 @ / 恢复不 @）、重复提醒与 Ack、维护窗口、语音双开关、模板/批量与公开状态页脱敏。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from dataify_monitor.channels import DingTalkChannel
from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, SUCCESS, ProbeResult
from dataify_monitor.maintenance import MaintenanceStore
from dataify_monitor.owners import OwnerStore
from dataify_monitor.scheduler import evaluate_project
from dataify_monitor.storage import SqliteLedger
from dataify_monitor.ui import create_app
from dataify_monitor.voice_alerting import VoiceAlertEngine


class _FakeClock:
    def __init__(self, t: float = 10_000.0):
        self.t = t

    def now(self) -> float:
        return self.t


def test_dingtalk_mentions_owner_on_firing_and_repeat_never_on_resolved(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    outbox_path = str(tmp_path / "outbox.sqlite")
    state_dir = str(tmp_path)

    owners = OwnerStore(db_path)
    owners.upsert_owner("zhangsan", display_name="张三", dingtalk_user_id="dt_uid_001", phone_masked="13812345678")
    # 完整手机号入库应自动脱敏
    assert owners.get_owner("zhangsan")["phone_masked"] == "138****5678"

    sent_payloads: list[dict] = []

    def fake_dt_transport(url, body, headers, timeout):
        sent_payloads.append(json.loads(body.decode("utf-8")))
        return 200, b'{"errcode":0,"errmsg":"ok"}'

    ch = DingTalkChannel("https://oapi.dingtalk.com/robot/send?access_token=dummy", transport=fake_dt_transport)

    proj = {
        "id": "demo",
        "name": "演示项目",
        "notify_env_prefix": "DEMO_ALERT_",
        "thresholds": {"consecutive_failures": 1, "resolve_after_ok": 1},
        "checks": [{
            "id": "l2.pay",
            "name": "支付接口",
            "group": "核心支付",
            "type": "api_request",
            "enabled": True,
            "interval_s": 60,
            "owner_id": "zhangsan",
            "repeat_mode": "interval",
            "repeat_interval_s": 600,
            "config": {"url": "https://api.example.com/pay"},
        }],
    }

    led = SqliteLedger(db_path)
    try:
        # 1) 故障首次触发 -> 钉钉必须 @ dt_uid_001
        clk = _FakeClock(10_000.0)
        led.append(ProbeResult("l2.pay", "api", MODE_BUSINESS, 9_999.0, FAILURE, status=500, error="500 err", project_id="demo"))
        emitted, _, st = evaluate_project(proj, led, outbox_path, state_dir, clock=clk, env_map={}, channel_override=ch)
        assert len(emitted) == 1 and st == "sent"
        assert sent_payloads[-1]["at"]["atUserIds"] == ["dt_uid_001"]
        assert "@dt_uid_001" in sent_payloads[-1]["markdown"]["text"]

        # 2) 未到间隔（+200s）不重复发；满间隔（+700s）触发重复提醒且继续 @ 负责人
        clk.t = 10_200.0
        em2, _, _ = evaluate_project(proj, led, outbox_path, state_dir, clock=clk, env_map={}, channel_override=ch)
        assert em2 == []

        clk.t = 10_700.0
        em3, _, _ = evaluate_project(proj, led, outbox_path, state_dir, clock=clk, env_map={}, channel_override=ch)
        assert len(em3) == 1 and em3[0].detail.get("repeat_reminder") is True
        assert sent_payloads[-1]["at"]["atUserIds"] == ["dt_uid_001"]

        # 3) Ack 认领后：即使超过间隔也停止重复提醒
        mstore = MaintenanceStore(db_path)
        mstore.ack_alert("demo", "l2.pay", em3[0].rule, acked_by="ops", note="排查中")
        clk.t = 12_000.0
        em4, _, _ = evaluate_project(proj, led, outbox_path, state_dir, clock=clk, env_map={}, channel_override=ch)
        assert em4 == []

        # 4) 故障恢复 -> 发出 resolved，但绝对不能 @ 负责人，且自动清除 Ack
        clk.t = 12_500.0
        led.append(ProbeResult("l2.pay", "api", MODE_BUSINESS, 12_499.0, SUCCESS, status=200, project_id="demo"))
        em5, _, st5 = evaluate_project(proj, led, outbox_path, state_dir, clock=clk, env_map={}, channel_override=ch)
        assert len(em5) == 1 and em5[0].event == "resolved" and st5 == "sent"
        assert "atUserIds" not in sent_payloads[-1]["at"]
        assert "@dt_uid_001" not in sent_payloads[-1]["markdown"]["text"]
        assert mstore.list_acks("demo") == {}
    finally:
        led.close()


def test_maintenance_window_suppresses_alerts_and_voice_dual_switch(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    outbox_path = str(tmp_path / "outbox.sqlite")
    mstore = MaintenanceStore(db_path)
    mstore.create_window("demo", starts_at=9_000.0, ends_at=11_000.0, group_name="网关", reason="例行发版")

    proj = {
        "id": "demo",
        "name": "演示",
        "thresholds": {"consecutive_failures": 1},
        "checks": [{"id": "l1.gw", "name": "网关", "group": "网关", "type": "http_ping", "enabled": True, "config": {"url": "https://gw.example.com"}}],
    }
    led = SqliteLedger(db_path)
    try:
        led.append(ProbeResult("l1.gw", "page", "page", 10_000.0, FAILURE, status=502, error="502", project_id="demo"))
        em, _, _ = evaluate_project(proj, led, outbox_path, str(tmp_path), clock=_FakeClock(10_010.0), env_map={})
        assert em == []
    finally:
        led.close()

    # 语音电话双开关 + 冷却 + 掩码审计
    calls: list[dict] = []
    ve = VoiceAlertEngine(db_path, transport=lambda url, payload, t: (calls.append(payload) or True, "ok"))
    chk = {"id": "l2.core", "name": "核心接口", "voice_escalation": True}
    owner = {"id": "zs", "phone_masked": "138****8888", "phone_env_var": "ZS_PHONE"}

    # 全局关闭时不触发
    r0 = ve.maybe_escalate(project_id="demo", project_name="演示", check=chk, rule="r1",
                           first_fired_at=100.0, owner=owner, env_map={"VOICE_ALERT_ENABLED": "false"}, now=1000.0)
    assert r0["triggered"] is False and r0["status"] == "skipped_switch_off"

    # 双开且超过持续时长门槛 -> 拨打成功，并进入冷却
    env_on = {
        "VOICE_ALERT_ENABLED": "true",
        "VOICE_ALERT_WEBHOOK_URL": "https://voice.internal/call",
        "ZS_PHONE": "13800138888",
    }
    r1 = ve.maybe_escalate(project_id="demo", project_name="演示", check=chk, rule="r1",
                           first_fired_at=100.0, owner=owner, env_map=env_on, now=1000.0, min_duration_s=300, cooldown_s=1800)
    assert r1["triggered"] is True and len(calls) == 1
    r2 = ve.maybe_escalate(project_id="demo", project_name="演示", check=chk, rule="r1",
                           first_fired_at=100.0, owner=owner, env_map=env_on, now=1500.0, min_duration_s=300, cooldown_s=1800)
    assert r2["triggered"] is False and r2["status"] == "skipped_cooldown"

    audit = ve.list_audit()
    assert len(audit) == 1 and "13800138888" not in json.dumps(audit) and audit[0]["phone_masked"] == "138****8888"


def test_templates_bulk_ops_and_public_status_whitelist(tmp_path, _isolated_config):
    app = create_app(
        str(_isolated_config),
        str(tmp_path / "outbox.sqlite"),
        str(tmp_path / "alert_state.json"),
        db_path=str(tmp_path / "monitor.sqlite"),
        projects_path=str(tmp_path / "projects.json"),
        secrets_path=str(tmp_path / "secrets.json"),
        auth_required=True,
        web_dist_dir=None,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    # 1) 未开启公开状态页时匿名访问返回 404
    assert client.get("/api/public/status/dataify").status_code == 404

    # 2) 初始化管理员并测试模板实例化、批量操作、导出导入
    assert client.post("/api/auth/bootstrap", json={"username": "admin", "password": "AdminPassword123!"}).status_code == 201
    r_tpls = client.get("/api/templates")
    assert r_tpls.status_code == 200 and len(r_tpls.json()["templates"]) >= 6

    r_inst = client.post("/api/projects/dataify/templates/builtin.proxy_batch_20x5/instantiate", json={
        "id": "l2.proxy.test_batch",
        "name": "测试批量代理",
    })
    assert r_inst.status_code == 201 and r_inst.json()["check"]["config"]["batch_count"] == 20

    r_bulk = client.post("/api/projects/dataify/checks/bulk", json={
        "check_ids": ["l2.proxy.test_batch"],
        "action": "disable",
    })
    assert r_bulk.status_code == 200 and r_bulk.json()["affected"] == 1

    # 导出 & 导入（含硬编码明文 Token 的非法包必须被拒）
    r_exp = client.get("/api/projects/dataify/checks/export")
    assert r_exp.status_code == 200 and r_exp.json()["bundle"]["schema"] == "uhm.checks.bundle.v1"

    r_bad_imp = client.post("/api/projects/dataify/checks/import", json={
        "checks": [{
            "id": "bad.leak", "name": "泄露测试", "type": "api_request",
            "config": {"url": "https://api.example.com", "headers": {"Authorization": "Bearer sk_live_plaintext_1234567890"}},
        }],
    })
    assert r_bad_imp.status_code == 400

    # 3) 开启公开状态页并写入一条含敏感报错与 URL 的探测记录
    assert client.put("/api/projects/dataify", json={
        "public_status_enabled": True,
        "public_status_title": "Dataify Public Status",
    }).status_code == 200

    led = SqliteLedger(str(tmp_path / "monitor.sqlite"))
    try:
        led.append(ProbeResult(
            "l1.www.home", "page", "page", 100.0, FAILURE, status=502,
            error="INTERNAL_DB_SECRET_ERR_999", url="https://internal-secret-origin.example.com/admin",
            response_head="SECRET_STACK_TRACE", project_id="dataify",
        ))
    finally:
        led.close()

    # 登出后匿名访问公开状态页：返回 200 且严格白名单不泄露 URL/报错/堆栈/check_id
    client.post("/api/auth/logout")
    r_pub = client.get("/api/public/status/dataify")
    assert r_pub.status_code == 200
    pub_txt = json.dumps(r_pub.json(), ensure_ascii=False)
    assert r_pub.json()["title"] == "Dataify Public Status"
    assert "INTERNAL_DB_SECRET_ERR_999" not in pub_txt
    assert "internal-secret-origin.example.com" not in pub_txt
    assert "SECRET_STACK_TRACE" not in pub_txt
    assert "l1.www.home" not in pub_txt
