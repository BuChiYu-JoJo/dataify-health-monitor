"""覆盖层 / 校验 / 有效配置被 evaluate、engine、CLI 读到。"""

import json
import os

import pytest

from conftest import T0, rec
from dataify_monitor import cli, evaluator
from dataify_monitor import config as cfgmod
from dataify_monitor.catalog import CATALOG, LIVE_NONE, LIVE_REACHABILITY, PAGE, Check, by_id
from dataify_monitor.engine import AlertEngine
from dataify_monitor.evaluator import (DEFAULTS, RULE_API_RATE, RULE_PAGE_CONSEC, Thresholds,
                                       evaluate, evaluate_api, evaluate_page)
from dataify_monitor.ledger import FakeClock, Ledger, MODE_PAGE, MODE_REACHABILITY, ProbeResult
from dataify_monitor.notify import OutboxSink
from dataify_monitor.probe import select

PAGE_CHECK = Check(id="p", kind=PAGE, line="t", name="t", url="https://x/", live="page_get")


def errors_of(patch):
    with pytest.raises(cfgmod.ConfigError) as ei:
        cfgmod.update(patch)
    return "\n".join(ei.value.errors)


# ---------- 已拍默认 / 内置目录仍是上限与出厂值 ----------

def test_defaults_equal_pinned_constants():
    assert DEFAULTS == Thresholds(60, 3, 300, 80, 3, 3, 1)
    assert (evaluator.PAGE_INTERVAL_S, evaluator.PAGE_CONSECUTIVE_FAILURES,
            evaluator.API_WINDOW_S, evaluator.API_MIN_SUCCESS_RATE_PCT,
            evaluator.API_CONSECUTIVE_FAILURES, evaluator.HTTP5XX_CONSECUTIVE,
            evaluator.HTTP5XX_MAX_RATIO_PCT) == (60, 3, 300, 80, 3, 3, 1)
    assert set(cfgmod.THRESHOLD_SPEC) == set(Thresholds.__dataclass_fields__)


def test_no_override_file_is_builtin(_isolated_config):
    assert not _isolated_config.exists()
    cfg = cfgmod.load()
    assert cfg.thresholds == DEFAULTS
    assert list(cfg.checks) == CATALOG and len(cfg.active) == 57 and not cfg.disabled


def test_builtin_catalog_untouched_by_overrides():
    cfgmod.update({"catalog": {"page.www.pricing": {"enabled": False, "notes": "x"}},
                   "thresholds": {"page_consecutive_failures": 2}})
    assert len(CATALOG) == 57 and by_id()["page.www.pricing"].notes == ""
    assert evaluator.PAGE_CONSECUTIVE_FAILURES == 3


# ---------- 允许的修改 ----------

def test_disable_enable_and_normalize(_isolated_config):
    cfg = cfgmod.update({"catalog": {"page.www.pricing": {"enabled": False}}})
    assert cfg.disabled == {"page.www.pricing"}
    assert "page.www.pricing" not in {c.id for c in cfg.active}
    assert len(cfg.checks) == 57  # 停用不是删除
    doc = json.loads(_isolated_config.read_text(encoding="utf-8"))
    assert doc["catalog"] == {"page.www.pricing": {"enabled": False}} and doc["version"] == 1
    cfg = cfgmod.update({"catalog": {"page.www.pricing": {"enabled": True}}})
    assert not cfg.disabled
    assert json.loads(_isolated_config.read_text(encoding="utf-8"))["catalog"] == {}


def test_url_and_notes_within_confirmed_host():
    cfg = cfgmod.update({"catalog": {"page.dash.quick-start": {
        "url": "https://dashboard.dataify.com/dashboard/quick-start", "notes": "已确认"}}})
    c = {c.id: c for c in cfg.checks}["page.dash.quick-start"]
    assert c.url == "https://dashboard.dataify.com/dashboard/quick-start" and c.notes == "已确认"
    assert c.live == "page_get" and c.kind == PAGE and c.line == "仪表盘"
    cfg = cfgmod.update({"catalog": {"page.dash.quick-start": {"url": None, "notes": None}}})
    assert {c.id: c for c in cfg.checks}["page.dash.quick-start"] == by_id()["page.dash.quick-start"]


def test_thresholds_update_and_reset():
    cfg = cfgmod.update({"thresholds": {"page_consecutive_failures": 2,
                                        "api_min_success_rate_pct": 90,
                                        "http5xx_max_ratio_pct": 0.5}})
    assert cfg.thresholds == Thresholds(60, 2, 300, 90, 3, 3, 0.5)
    cfg = cfgmod.update({"thresholds": {"page_consecutive_failures": 3,
                                        "api_min_success_rate_pct": None,
                                        "http5xx_max_ratio_pct": None}})
    assert cfg.thresholds == DEFAULTS and cfg.overrides["thresholds"] == {}


# ---------- 必须拒绝的修改（且不落盘） ----------

@pytest.mark.parametrize("patch,needle", [
    # 80% / 1% 套到页面
    ({"thresholds": {"page_min_success_rate_pct": 80}}, "不套到页面类"),
    ({"thresholds": {"page_http5xx_max_ratio_pct": 1}}, "不套到页面类"),
    ({"thresholds": {"page": {"api_min_success_rate_pct": 80}}}, "不套到页面类"),
    # 按线分别定数
    ({"thresholds": {"官网": {"page_consecutive_failures": 2}}}, "不按线"),
    ({"thresholds": {"by_line": {"MCP": 5}}}, "不按线"),
    ({"catalog": {"api.mcp.http": {"thresholds": {"api_consecutive_failures": 5}}}}, "不按线"),
    ({"lines": {"官网": {}}}, "不按线"),
    # 新增响应时间 / 额度阈值；非监控阈值
    ({"thresholds": {"api_response_time_ms": 2000}}, "响应时间"),
    ({"thresholds": {"quota_remaining_pct": 10}}, "额度"),
    ({"thresholds": {"probe_timeout_s": 5}}, "不是已拍监控阈值"),
    ({"thresholds": {"workers": 12}}, "不是已拍监控阈值"),
    # 数值非法
    ({"thresholds": {"page_consecutive_failures": 0}}, "超出合法范围"),
    ({"thresholds": {"page_consecutive_failures": 2.5}}, "必须是整数"),
    ({"thresholds": {"page_consecutive_failures": True}}, "必须是整数"),
    ({"thresholds": {"api_min_success_rate_pct": 0}}, "超出合法范围"),
    ({"thresholds": {"api_min_success_rate_pct": 101}}, "超出合法范围"),
    ({"thresholds": {"http5xx_max_ratio_pct": 100}}, "超出合法范围"),
    ({"thresholds": {"api_window_s": "300"}}, "必须是整数"),
    # live=none 的写操作项开 live / 改安全字段
    ({"catalog": {"api.watch.jobs_create": {"live": LIVE_REACHABILITY}}}, "不得改成可 live"),
    ({"catalog": {"api.watch.jobs_create": {"writes": False}}}, "不得改 live 方式"),
    ({"catalog": {"api.scraping.tasks_status": {"host_confirmed": True}}}, "不得改 live 方式"),
    ({"catalog": {"api.proxy.ingress": {"live": None}}}, "不得改成可 live"),
    ({"catalog": {"page.www.home": {"method": "POST"}}}, "只允许调整"),
    ({"catalog": {"api.serp.request": {"reach_headers": [["Authorization", "x"]]}}}, "只允许调整"),
    # 新增 / 删除 / 改归属
    ({"catalog": {"page.www.blog": {"enabled": True}}}, "未登记项"),
    ({"catalog": {"api.billing.config": {"url": "https://www.dataify.com/billing"}}}, "未登记项"),
    ({"checks": [{"id": "x"}]}, "不得整体替换"),
    ({"catalog": {"page.www.home": {"deleted": True}}}, "不得删除内置项"),
    ({"catalog": {"page.www.dataset": {"line": "数据集"}}}, "归属"),
    ({"catalog": {"page.www.home": {"kind": "api"}}}, "归属"),
    ({"catalog": {"page.www.home": {"id": "page.www.index"}}}, "归属"),
    ({"catalog": {"page.www.home": {"color": "red"}}}, "未知字段"),
    # URL：测试环境 / 未确认 Host / 无 URL / 凭证 / 写接口
    ({"catalog": {"page.www.home": {"url": "https://www.dataify-dev.com/"}}}, "dataify-dev.com"),
    ({"catalog": {"page.www.home": {"url": "https://dataify-dev.com/"}}}, "dataify-dev.com"),
    ({"catalog": {"page.www.home": {"url": "https://api.dataify.com/"}}}, "不得改到其他"),
    ({"catalog": {"page.www.home": {"url": "https://www.dataify.com.evil.io/"}}}, "不得改到其他"),
    ({"catalog": {"page.www.home": {"url": "https://www.dataify.com@evil.io/"}}}, "凭证"),
    ({"catalog": {"page.www.home": {"url": "https://www.dataify.com:8443/"}}}, "不得改到其他"),
    ({"catalog": {"page.www.home": {"url": "http://www.dataify.com/"}}}, "https"),
    ({"catalog": {"page.www.home": {"url": "https://www.dataify.com/?api_key=1"}}}, "凭证类参数"),
    ({"catalog": {"page.www.home": {"url": ""}}}, "非空"),
    ({"catalog": {"page.www.home": {"url": "https://www.dataify.com/ x"}}}, "空白"),
    ({"catalog": {"api.scraping.tasks_status": {"url": "https://api.dataify.com/x"}}}, "不得补 URL"),
    ({"catalog": {"api.proxy.ingress": {"url": "https://dataify.top/"}}}, "不得补 URL"),
    ({"catalog": {"api.webapi.search": {
        "url": "https://aiwebapi.dataify.com/watch/jobs/create"}}}, "写操作"),
    # 结构
    ({"catalog": {"page.www.home": {"enabled": "no"}}}, "true/false"),
    ({"catalog": []}, "必须是对象"),
    ([], "JSON 对象"),
])
def test_illegal_changes_rejected_and_not_written(_isolated_config, patch, needle):
    cfgmod.update({"thresholds": {"api_window_s": 600}})
    before = _isolated_config.read_bytes()
    assert needle in errors_of(patch)
    assert _isolated_config.read_bytes() == before


def test_live_none_items_never_selectable_even_enabled():
    ids = [c.id for c in CATALOG if c.live == LIVE_NONE]
    cfg = cfgmod.update({"catalog": {i: {"enabled": True, "notes": "试图开"} for i in ids}})
    sel = select(cfg.active, pages=True, reachability=True)
    assert not {c.id for c in sel} & set(ids)
    assert all(c.live == LIVE_NONE for c in cfg.checks if c.id in ids)


def test_hand_edited_invalid_file_refused(_isolated_config, capsys):
    _isolated_config.write_text(json.dumps({"catalog": {"api.watch.jobs_create": {
        "live": "reachability"}}}), encoding="utf-8")
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load()
    assert cli.main(["catalog"]) == 2
    assert cli.main(["evaluate", "--ledger", os.devnull]) == 2
    assert "不得改成可 live" in capsys.readouterr().err
    _isolated_config.write_text("{not json", encoding="utf-8")
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load()


# ---------- 判定用注入的数字 ----------

def test_evaluate_page_uses_injected_consecutive():
    rs = [rec("page", T0 + 60 * i, False) for i in range(2)]
    assert evaluate_page(rs) == []
    assert [f.rule for f in evaluate_page(rs, Thresholds(page_consecutive_failures=2))] == \
        [RULE_PAGE_CONSEC]


def test_evaluate_api_uses_injected_rate_and_window():
    rs = [rec("api", T0 + 10 * i, i % 7 != 3, 200) for i in range(30)]  # 26/30 ≈ 86.7%
    now = rs[-1].ts
    assert evaluate_api(rs, now) == []
    assert RULE_API_RATE in [f.rule for f in evaluate_api(rs, now, Thresholds(
        api_min_success_rate_pct=90))]
    f = evaluate_api(rs, now, Thresholds(api_min_success_rate_pct=90))[0]
    assert f.detail["min_success_rate_pct"] == 90
    # 窗口缩到 60s：窗口内 6 条里只有 i=24 失败 → 5/6 ≈ 83%，90% 下仍告警，80% 下不告警
    assert evaluate_api(rs, now, Thresholds(api_window_s=60)) == []


def test_injected_thresholds_never_apply_ratio_to_pages():
    th = Thresholds(api_min_success_rate_pct=100, http5xx_max_ratio_pct=0)
    rs = [rec("page", T0 + i, i % 2 == 0, 200 if i % 2 == 0 else 500) for i in range(50)]
    assert evaluate(PAGE_CHECK, rs, T0 + 49, th) == []


def test_injected_thresholds_never_count_reachability():
    th = Thresholds(api_min_success_rate_pct=100, api_consecutive_failures=1,
                    http5xx_consecutive=1, http5xx_max_ratio_pct=0)
    rs = [rec("api", T0 + i, False, 503, mode=MODE_REACHABILITY) for i in range(10)]
    assert evaluate_api(rs, T0 + 10, th) == []


def test_engine_uses_thresholds(clock):
    led = Ledger()
    for _ in range(2):
        led.append(rec("page", clock.now(), False, check_id="p"))
        clock.advance(60)
    assert AlertEngine([], clock).run([PAGE_CHECK], led) == []
    out = AlertEngine([], clock, thresholds=Thresholds(page_consecutive_failures=2)).run(
        [PAGE_CHECK], led)
    assert [(a.event, a.rule) for a, _ in out] == [("firing", RULE_PAGE_CONSEC)]


# ---------- CLI 读到同一份有效配置 ----------

def test_cli_catalog_shows_disabled(capsys):
    cfgmod.update({"catalog": {"page.www.pricing": {"enabled": False}},
                   "thresholds": {"page_consecutive_failures": 2}})
    assert cli.main(["catalog"]) == 0
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if x.startswith("page.www.pricing "))
    assert " off " in line and "disabled=1" in out and "pages=36" in out
    assert '"page_consecutive_failures": 2' in out


def test_cli_probe_skips_disabled_and_engine_skips_them(tmp_path, monkeypatch, capsys):
    cfgmod.update({"catalog": {"page.www.pricing": {"enabled": False},
                               "api.serp.request": {"enabled": False}}})
    seen = {}

    def fake_probe_many(checks, clock=None, workers=6, **kw):
        seen["ids"] = [c.id for c in checks]
        return [ProbeResult(c.id, c.kind, MODE_PAGE if c.kind == "page" else MODE_REACHABILITY,
                            clock.now(), "failure", 503, 1.0, None, c.url, c.method)
                for c in checks]

    monkeypatch.setattr(cli, "probe_many", fake_probe_many)
    args = ["probe", "--once", "--live-pages", "--live-api-reachability",
            "--ledger", str(tmp_path / "l.jsonl"), "--outbox", str(tmp_path / "o.sqlite")]
    for _ in range(3):
        assert cli.main(args) == 0
    assert "page.www.pricing" not in seen["ids"] and "api.serp.request" not in seen["ids"]
    assert len([i for i in seen["ids"] if i.startswith("page.")]) == 35
    rows = OutboxSink(str(tmp_path / "o.sqlite")).rows()
    assert len(rows) == 35 and "page.www.pricing" not in {r["check_id"] for r in rows}


def _write_ledger(path, check_id, n_fail, kind="page", step=60, now=None):
    import time as _t
    now = now or _t.time()
    led = Ledger(str(path))
    for i in range(n_fail):
        led.append(ProbeResult(check_id, kind, MODE_PAGE, now - step * (n_fail - i), "failure",
                               503))


def test_cli_evaluate_follows_config_numbers(tmp_path, capsys):
    ledger = tmp_path / "l.jsonl"
    _write_ledger(ledger, "page.www.home", 2)
    base = ["evaluate", "--ledger", str(ledger)]
    assert cli.main(base + ["--outbox", str(tmp_path / "a" / "o.sqlite")]) == 0
    assert "alerts_emitted=0" in capsys.readouterr().out
    cfgmod.update({"thresholds": {"page_consecutive_failures": 2}})
    assert cli.main(base + ["--outbox", str(tmp_path / "b" / "o.sqlite")]) == 0
    out = capsys.readouterr().out
    assert "firing page.www.home page_consecutive_failures" in out and "alerts_emitted=1" in out
    # 停用后不再判定
    cfgmod.update({"catalog": {"page.www.home": {"enabled": False}}})
    assert cli.main(base + ["--outbox", str(tmp_path / "c" / "o.sqlite")]) == 0
    assert "alerts_emitted=0" in capsys.readouterr().out


def test_cli_explicit_config_flag(tmp_path, capsys):
    other = tmp_path / "other.json"
    cfgmod.update({"catalog": {"page.doc.home": {"enabled": False}}}, str(other))
    assert cli.main(["catalog", "--config", str(other)]) == 0
    assert "disabled=1" in capsys.readouterr().out
    assert cli.main(["catalog"]) == 0
    assert "disabled=0" in capsys.readouterr().out
