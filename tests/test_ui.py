"""本机配置前端：经真实 HTTP（127.0.0.1 随机端口）改配，CLI 随后读到。"""

import http.client
import json
import threading

import pytest

from dataify_monitor import cli
from dataify_monitor import config as cfgmod
from dataify_monitor.notify import Alert, OutboxSink
from dataify_monitor.ui import make_server


@pytest.fixture
def ui(tmp_path, _isolated_config):
    outbox, state = tmp_path / "o.sqlite", tmp_path / "alert_state.json"
    srv = make_server("127.0.0.1", 0, str(_isolated_config), str(outbox), str(state), web_dist_dir=None)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield srv.server_address[1], outbox, state
    srv.shutdown()
    srv.server_close()


def req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw.decode()


def test_page_and_view_show_pinned_defaults(ui):
    port, _, _ = ui
    st, html = req(port, "GET", "/")
    assert st == 200 and "部署位置与访问入口、访问控制仍未拍" in html
    st, v = req(port, "GET", "/api/config")
    assert st == 200 and v["counts"] == {"registered": 57, "disabled": 0, "active": 57}
    assert {t["key"]: t["default"] for t in v["thresholds"]} == {
        "page_interval_s": 60, "page_consecutive_failures": 3, "api_window_s": 300,
        "api_min_success_rate_pct": 80, "api_consecutive_failures": 3,
        "http5xx_consecutive": 3, "http5xx_max_ratio_pct": 1}
    c = {x["id"]: x for x in v["checks"]}
    assert c["api.watch.jobs_create"]["live"] == "none"
    assert not c["api.proxy.ingress"]["url_adjustable"]


def test_ui_change_is_read_by_cli(ui, capsys):
    port, _, _ = ui
    st, v = req(port, "POST", "/api/config", {
        "catalog": {"page.www.pricing": {"enabled": False}},
        "thresholds": {"api_min_success_rate_pct": 90}})
    assert st == 200 and v["counts"]["disabled"] == 1
    assert cli.main(["catalog"]) == 0
    out = capsys.readouterr().out
    assert "disabled=1" in out and '"api_min_success_rate_pct": 90' in out
    assert cfgmod.load().thresholds.api_min_success_rate_pct == 90


@pytest.mark.parametrize("patch", [
    {"thresholds": {"page_min_success_rate_pct": 80}},
    {"thresholds": {"官网": {"page_consecutive_failures": 2}}},
    {"catalog": {"api.watch.jobs_create": {"live": "reachability"}}},
    {"catalog": {"page.www.blog": {"url": "https://www.dataify.com/blog"}}},
    {"catalog": {"page.www.dataset": {"line": "数据集"}}},
    {"catalog": {"page.www.home": {"url": "https://www.dataify-dev.com/"}}},
])
def test_ui_rejects_illegal_and_keeps_file(ui, _isolated_config, patch):
    port, _, _ = ui
    assert req(port, "POST", "/api/config", {"thresholds": {"api_window_s": 600}})[0] == 200
    before = _isolated_config.read_bytes()
    st, v = req(port, "POST", "/api/config", patch)
    assert st == 400 and v["rejected"] and v["errors"]
    assert _isolated_config.read_bytes() == before


def test_ui_browser_side_guards(ui, _isolated_config):
    port, _, _ = ui
    st, _ = req(port, "POST", "/api/config", b'{"thresholds":{"api_window_s":600}}',
                {"Content-Type": "text/plain"})
    assert st == 415
    st, _ = req(port, "GET", "/api/config", headers={"Host": "evil.example:80"})
    assert st == 403
    st, _ = req(port, "POST", "/api/config", b"{bad", {})
    assert st == 400
    assert not _isolated_config.exists()


def test_ui_refuses_non_loopback_bind(tmp_path):
    with pytest.raises(ValueError):
        make_server("0.0.0.0", 0, str(tmp_path / "c"), str(tmp_path / "o"), str(tmp_path / "s"))


def test_ui_recent_alerts_only_for_catalog(ui):
    port, outbox, state = ui
    sink = OutboxSink(str(outbox))
    sink.emit(Alert("page.www.home", "page", "page_consecutive_failures", "firing", 1.0))
    sink.emit(Alert("page.www.home", "page", "page_consecutive_failures", "resolved", 2.0))
    sink.emit(Alert("not.registered", "page", "page_consecutive_failures", "firing", 3.0))
    state.write_text(json.dumps({"page.doc.home": ["page_consecutive_failures"],
                                 "zzz": ["x"]}), encoding="utf-8")
    st, v = req(port, "GET", "/api/alerts")
    assert st == 200
    assert [(r["event"], r["check_id"]) for r in v["recent"]] == [
        ("resolved", "page.www.home"), ("firing", "page.www.home")]
    assert v["active"] == {"page.doc.home": ["page_consecutive_failures"]}
    assert {r["status"] for r in v["recent"]} == {"unsent_no_channel"}
