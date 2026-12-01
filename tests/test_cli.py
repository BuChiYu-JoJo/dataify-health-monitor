"""CLI 冒烟：不发网络请求（替换 probe_many）。"""

from dataify_monitor import cli
from dataify_monitor.ledger import MODE_PAGE, ProbeResult


def test_probe_requires_once_and_scope(tmp_path, capsys):
    assert cli.main(["probe", "--live-pages", "--ledger", str(tmp_path / "l")]) == 2
    assert cli.main(["probe", "--once", "--ledger", str(tmp_path / "l")]) == 2


def test_probe_once_pages_end_to_end(tmp_path, monkeypatch, capsys):
    calls = {}

    def fake_probe_many(checks, clock=None, workers=6, **kw):
        calls["checks"] = checks
        return [ProbeResult(c.id, c.kind, MODE_PAGE, clock.now(), "failure", 503, 1.0,
                            None, c.url, "GET") for c in checks]

    monkeypatch.setattr(cli, "probe_many", fake_probe_many)
    args = ["probe", "--once", "--live-pages", "--ledger", str(tmp_path / "ledger.jsonl"),
            "--outbox", str(tmp_path / "outbox.sqlite"), "--json", str(tmp_path / "r.json")]
    for _ in range(3):
        assert cli.main(args) == 0
    assert len(calls["checks"]) == 36 and all(c.kind == "page" for c in calls["checks"])
    out = capsys.readouterr().out
    assert "alerts_emitted=36" in out  # 第 3 轮全部页面连续 3 次失败
    from dataify_monitor.notify import OutboxSink
    rows = OutboxSink(str(tmp_path / "outbox.sqlite")).rows()
    assert len(rows) == 36
    assert {r["status"] for r in rows} == {"unsent_no_channel"}
    assert {r["rule"] for r in rows} == {"page_consecutive_failures"}


def test_catalog_command(capsys):
    assert cli.main(["catalog"]) == 0
    assert "pages=36" in capsys.readouterr().out
