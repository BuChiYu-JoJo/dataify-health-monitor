"""金丝雀策略校验、实时日耗预估与前端 /api/policy 读写闭环测试。"""

from __future__ import annotations

import http.client
import json
import threading

import pytest

from dataify_monitor import policy as polmod
from dataify_monitor.storage import BudgetGuard
from dataify_monitor.ui import make_server


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode("utf-8")
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode("utf-8", errors="replace")


def test_default_policy_estimate_covers_all_7_lines(tmp_path):
    pol = polmod.load_policy(str(tmp_path / "p.json"))
    assert len(pol.targets) == 7
    assert {"api.scraping.builder", "api.video.builder"}.issubset(pol.targets)
    est = polmod.estimate_daily_cost(pol)
    # 同步 0.04 * 96 = 3.84；异步 0.016 * 24 = 0.384；合计 4.224 <= 5.0
    assert est["sync_per_run"] == 0.04
    assert est["async_per_run"] == 0.016
    assert est["daily_total"] == pytest.approx(4.224, abs=1e-4)
    assert est["exceeds_budget"] is False


@pytest.mark.parametrize("bad_patch,expect_substr", [
    ({"budget": {"daily_budget_points": -1}}, "超出合法范围"),
    ({"schedule": {"canary_sync_interval_s": 10}}, "超出合法范围"),
    ({"targets": {"api.unknown": {"enabled": True}}}, "未登记"),
    # 异步采集强制单条输入（0 条或 2 条均拒绝）
    ({"targets": {"api.scraping.builder": {
        "params": {"spider_name": "amazon.com", "spider_id": "x", "spider_parameters": []}}}}, "强制单条输入"),
    ({"targets": {"api.video.builder": {
        "params": {"spider_name": "youtube.com", "spider_id": "x",
                   "spider_parameters": [{"url": "https://a"}, {"url": "https://b"}]}}}}, "强制单条输入"),
    # 严禁在策略中写入任何凭据或 Webhook
    ({"targets": {"api.serp.request": {"params": {"engine": "google", "token": "secret-123"}}}}, "严禁在策略文件中配置凭据"),
    ({"webhook_url": "https://oapi.dingtalk.com/robot/send"}, "严禁在策略文件中配置凭据"),
])
def test_policy_rejects_illegal_or_secret_patches(tmp_path, bad_patch, expect_substr):
    p = str(tmp_path / "p.json")
    with pytest.raises(polmod.PolicyError) as ei:
        polmod.update_policy(bad_patch, p)
    assert expect_substr in str(ei.value)
    assert not (tmp_path / "p.json").exists()


def test_ui_policy_roundtrip_and_live_budget_display(tmp_path, _isolated_config, monkeypatch):
    monkeypatch.setenv("DATAIFY_CANARY_TOKEN", "dummy-secret-token-never-echo")
    monkeypatch.delenv("DATAIFY_ALERT_DINGTALK_WEBHOOK", raising=False)

    pol_path = tmp_path / "canary_policy.json"
    db_path = tmp_path / "monitor.sqlite"
    outbox = tmp_path / "outbox.sqlite"
    state = tmp_path / "alert_state.json"

    # 预先写入今日已消耗 1.25 积分
    g = BudgetGuard(str(db_path))
    g.record(1.25)
    g.close()

    srv = make_server("127.0.0.1", 0, str(_isolated_config), str(outbox), str(state),
                      policy_path=str(pol_path), db_path=str(db_path), web_dist_dir=None)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    port = srv.server_address[1]
    try:
        st, html = req(port, "GET", "/")
        assert st == 200 and "金丝雀预算、频次与运行策略" in html
        assert "dummy-secret-token-never-echo" not in html

        st, ov = req(port, "GET", "/api/overview")
        assert st == 200 and ov["ok"] is True and len(ov["lines"]) >= 10

        st, v = req(port, "GET", "/api/policy")
        assert st == 200 and v["ok"] is True
        assert v["budget_today"]["spent_points"] == 1.25
        assert v["env"]["canary_token_ready"] is True
        assert v["env"]["dingtalk_ready"] is False
        assert "dummy-secret-token-never-echo" not in json.dumps(v)

        # 通过前端修改日预算、同步频次、视频采集单条样本并停用 Unlocker
        st, v2 = req(port, "POST", "/api/policy", {
            "budget": {"daily_budget_points": 2.0},
            "schedule": {"canary_sync_interval_s": 1800, "canary_async_interval_s": 7200},
            "targets": {
                "api.unlocker.request": {"enabled": False},
                "api.video.builder": {
                    "params": {
                        "spider_name": "tiktok.com",
                        "spider_id": "tiktok_posts_by-url",
                        "platform": 1,
                        "spider_parameters": [{"url": "https://www.tiktok.com/@demo/video/1"}],
                    }
                },
            },
        })
        assert st == 200 and v2["budget"]["daily_budget_points"] == 2.0
        # 同步只剩 SERP(0.01) + WebAPI(0.015) = 0.025 * 48 = 1.2；异步 0.016 * 12 = 0.192 -> 1.392
        assert v2["estimate"]["daily_total"] == pytest.approx(1.392, abs=1e-4)
        assert v2["estimate"]["exceeds_budget"] is False

        # 非法修改返回 400 且不改写文件
        before = pol_path.read_bytes()
        st, err = req(port, "POST", "/api/policy", {
            "targets": {"api.scraping.builder": {
                "params": {"spider_name": "a", "spider_id": "b",
                           "spider_parameters": [{"a": 1}, {"a": 2}]}}}
        })
        assert st == 400 and err["rejected"] is True
        assert pol_path.read_bytes() == before
    finally:
        srv.shutdown()
        srv.server_close()


def test_ui_allows_non_loopback_only_when_explicit(tmp_path):
    with pytest.raises(ValueError):
        make_server("0.0.0.0", 0, str(tmp_path / "c"), str(tmp_path / "o"), str(tmp_path / "s"))
    srv = make_server("127.0.0.1", 0, str(tmp_path / "c"), str(tmp_path / "o"), str(tmp_path / "s"),
                      allow_non_loopback=True)
    srv.server_close()
