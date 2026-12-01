"""Independent closed-loop verification for the internal config UI.

Uses an isolated config/ledger/outbox under verification/frontend/.
Does not touch var/ledger.jsonl, var/outbox.sqlite, or var/alert_state.json.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HERE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(ROOT, ".venv", "bin", "python")
HOST, PORT = "127.0.0.1", 18765
BASE = f"http://{HOST}:{PORT}"
CFG = os.path.join(HERE, "config.json")
OUTBOX = os.path.join(HERE, "outbox.sqlite")
STATE = os.path.join(HERE, "alert_state.json")

sys.path.insert(0, ROOT)
from dataify_monitor.ledger import Ledger, ProbeResult  # noqa: E402
from dataify_monitor.probe import select  # noqa: E402
from dataify_monitor.config import load  # noqa: E402

LOG: list[str] = []


def log(msg: str) -> None:
    print(msg, flush=True)
    LOG.append(msg)


def write(name: str, text: str) -> str:
    path = os.path.join(HERE, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def cli(*args: str, extra: list[str] | None = None) -> subprocess.CompletedProcess:
    cmd = [PY, "-m", "dataify_monitor", *args, "--config", CFG]
    if extra:
        cmd.extend(extra)
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


def http(method: str, path: str, body=None, headers=None, timeout=5):
    data = None if body is None else json.dumps(body).encode("utf-8")
    h = {"Host": f"{HOST}:{PORT}"}
    if data is not None:
        h["Content-Type"] = "application/json"
    if headers:
        h.update(headers)
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def start_ui() -> subprocess.Popen:
    proc = subprocess.Popen(
        [PY, "-m", "dataify_monitor", "ui",
         "--host", HOST, "--port", str(PORT),
         "--config", CFG, "--outbox", OUTBOX],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    for _ in range(50):
        if proc.poll() is not None:
            out = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"ui exited early {proc.returncode}: {out}")
        try:
            code, _, _ = http("GET", "/")
            if code == 200:
                return proc
        except OSError:
            time.sleep(0.1)
    proc.kill()
    raise RuntimeError("ui did not start")


def stop_ui(proc: subprocess.Popen) -> str:
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            out, _ = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate(timeout=3)
    else:
        out = proc.stdout.read() if proc.stdout else ""
    return out or ""


def file_sha(path: str) -> str:
    if not os.path.exists(path):
        return "MISSING"
    import hashlib
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def make_page_ledger(path: str, items: list[tuple[str, int]], now: float) -> None:
    """items: (check_id, n_failures). One failure per 60s, ending at now-1."""
    if os.path.exists(path):
        os.remove(path)
    led = Ledger(path)
    recs = []
    for cid, n in items:
        for i in range(n):
            recs.append(ProbeResult(
                check_id=cid, kind="page", mode="page",
                ts=now - 1 - (n - 1 - i) * 60,
                outcome="failure", status=500, url="https://example.invalid/",
                method="GET", error="fixture",
            ))
    led.extend(recs)


def make_api_ledger(path: str, check_id: str, n_ok: int, n_fail: int, now: float) -> None:
    if os.path.exists(path):
        os.remove(path)
    led = Ledger(path)
    recs = []
    # spread inside a 200s window so both 300s default and tighter windows still see them
    total = n_ok + n_fail
    for i in range(n_ok):
        recs.append(ProbeResult(
            check_id=check_id, kind="api", mode="business",
            ts=now - 200 + i * 10, outcome="success", status=200,
            url="https://aiwebapi.dataify.com/search", method="POST",
        ))
    for i in range(n_fail):
        recs.append(ProbeResult(
            check_id=check_id, kind="api", mode="business",
            ts=now - 200 + (n_ok + i) * 10, outcome="failure", status=500,
            url="https://aiwebapi.dataify.com/search", method="POST", error="fixture",
        ))
    assert len(recs) == total
    led.extend(recs)


def fresh_state() -> None:
    for p in (OUTBOX, STATE):
        if os.path.exists(p):
            os.remove(p)


def main() -> int:
    # clean isolated workspace (keep this script)
    for name in os.listdir(HERE):
        if name == "run_closed_loop.py":
            continue
        p = os.path.join(HERE, name)
        if os.path.isdir(p):
            shutil.rmtree(p)
        else:
            os.remove(p)

    assert not os.path.exists(os.path.join(ROOT, "var", "config.json")), "must not have created var/config.json yet"
    var_before = {n: (os.path.getmtime(os.path.join(ROOT, "var", n)),
                      os.path.getsize(os.path.join(ROOT, "var", n)))
                  for n in os.listdir(os.path.join(ROOT, "var"))}

    log(f"ROOT={ROOT}")
    log(f"start={time.strftime('%Y-%m-%d %H:%M:%S %z')}")

    proc = start_ui()
    ui_out = ""
    try:
        # 1. page + defaults
        code, raw, _ = http("GET", "/")
        html = raw.decode("utf-8")
        write("ui_index.html", html)
        assert code == 200
        assert "部署位置与访问入口、访问控制仍未拍，本刀不定" in html
        assert "内部自用" in html
        log(f"GET / -> {code}, notice present, bytes={len(raw)}")

        code, raw, _ = http("GET", "/api/config")
        view = json.loads(raw)
        write("api_config_defaults.json", json.dumps(view, ensure_ascii=False, indent=1))
        assert code == 200 and view["ok"]
        th = {t["key"]: (t["default"], t["effective"]) for t in view["thresholds"]}
        expect_defaults = {
            "page_interval_s": 60,
            "page_consecutive_failures": 3,
            "api_window_s": 300,
            "api_min_success_rate_pct": 80,
            "api_consecutive_failures": 3,
            "http5xx_consecutive": 3,
            "http5xx_max_ratio_pct": 1,
        }
        for k, v in expect_defaults.items():
            assert th[k] == (v, v), (k, th[k], v)
        assert view["counts"]["registered"] == 57
        assert view["counts"]["disabled"] == 0
        log(f"GET /api/config -> defaults match pinned numbers; registered=57 disabled=0")

        # 2. disable page.www.home via UI API
        code, raw, _ = http("POST", "/api/config",
                            {"catalog": {"page.www.home": {"enabled": False}}})
        view = json.loads(raw)
        write("api_after_disable.json", json.dumps(view, ensure_ascii=False, indent=1))
        assert code == 200 and view["ok"]
        home = next(c for c in view["checks"] if c["id"] == "page.www.home")
        assert home["enabled"] is False
        assert os.path.exists(CFG)
        log(f"POST disable page.www.home -> {code}, enabled={home['enabled']}")

        r = cli("catalog")
        write("catalog_after_disable.txt", r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0, r.stderr
        assert "page.www.home" in r.stdout and " off " in r.stdout
        # the line for home should contain off
        home_line = next(ln for ln in r.stdout.splitlines() if ln.startswith("page.www.home"))
        mcp_line = next(ln for ln in r.stdout.splitlines() if ln.startswith("page.www.mcp"))
        assert " off " in home_line, home_line
        assert " on " in mcp_line, mcp_line
        assert "disabled=1" in r.stdout
        log("CLI catalog (UI still up): home=off mcp=on disabled=1")

        # select() is what probe uses
        cfg = load(CFG)
        probed = [c.id for c in select(cfg.active, pages=True, reachability=True)]
        write("select_after_disable.txt",
              f"active={len(cfg.active)}\nprobed={len(probed)}\n"
              f"home_in_active={'page.www.home' in [c.id for c in cfg.active]}\n"
              f"home_in_probe={'page.www.home' in probed}\n"
              f"mcp_in_probe={'page.www.mcp' in probed}\n")
        assert "page.www.home" not in [c.id for c in cfg.active]
        assert "page.www.home" not in probed
        assert "page.www.mcp" in probed
        log(f"probe.select skipped home; probed={len(probed)} (home not included)")

        # evaluate: 3 failures on home + mcp; disabled home must not fire, mcp must
        now = time.time()
        ledger_dis = os.path.join(HERE, "ledger_disable.jsonl")
        make_page_ledger(ledger_dis, [("page.www.home", 3), ("page.www.mcp", 3)], now)
        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_dis, "--outbox", OUTBOX])
        write("evaluate_after_disable.txt", r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0, r.stderr
        assert "page.www.home" not in r.stdout
        assert "page.www.mcp" in r.stdout and "firing" in r.stdout
        log("CLI evaluate after disable: mcp firing, home absent (same 3-fail ledger)")

        # contrast: re-enable home via UI, same ledger, fresh state -> both fire
        code, raw, _ = http("POST", "/api/config",
                            {"catalog": {"page.www.home": {"enabled": True}}})
        assert code == 200
        # leave home enabled for later? we'll disable it again at end to keep a visible override
        # actually keep a disable of home for "CLI without UI" later; first do contrast
        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_dis, "--outbox", OUTBOX])
        write("evaluate_both_enabled_contrast.txt",
              r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0
        assert "page.www.home" in r.stdout and "page.www.mcp" in r.stdout
        log("Contrast (home re-enabled): both home and mcp firing — not a coincidence")

        # leave home disabled again for the rest + CLI-without-UI proof
        code, raw, _ = http("POST", "/api/config",
                            {"catalog": {"page.www.home": {"enabled": False}}})
        assert code == 200

        # 3. threshold: 2 page failures, default 3 vs new 2
        ledger_th = os.path.join(HERE, "ledger_page_2fail.jsonl")
        make_page_ledger(ledger_th, [("page.www.mcp", 2)], now)
        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_th, "--outbox", OUTBOX])
        write("evaluate_2fail_default3.txt",
              r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0
        assert "page.www.mcp" not in r.stdout
        assert "alerts_emitted=0" in r.stdout
        log("2 consecutive page failures, default threshold 3: no firing")

        code, raw, _ = http("POST", "/api/config",
                            {"thresholds": {"page_consecutive_failures": 2}})
        view = json.loads(raw)
        assert code == 200 and view["ok"]
        th_eff = {t["key"]: t["effective"] for t in view["thresholds"]}
        assert th_eff["page_consecutive_failures"] == 2
        assert th_eff["api_min_success_rate_pct"] == 80
        log("POST page_consecutive_failures=2 accepted")

        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_th, "--outbox", OUTBOX])
        write("evaluate_2fail_threshold2.txt",
              r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0
        assert "page.www.mcp" in r.stdout and "firing" in r.stdout
        log("Same 2-fail ledger, threshold 2: mcp firing")

        # API rate 80% (4 ok + 1 fail) vs threshold 90
        ledger_api = os.path.join(HERE, "ledger_api_80pct.jsonl")
        make_api_ledger(ledger_api, "api.webapi.search", 4, 1, time.time())
        # reset only the rate? keep page threshold 2. First evaluate at default 80%: 80% is not < 80, no rate alert
        # Also no 3 consecutive fail, but 1 of 5 is 5xx => 20% > 1% so 5xx ratio WILL fire.
        # Need a case that only tests success rate. Use 4 ok + 1 fail with status 400 (not 5xx).
        if os.path.exists(ledger_api):
            os.remove(ledger_api)
        led = Ledger(ledger_api)
        tnow = time.time()
        recs = []
        for i in range(4):
            recs.append(ProbeResult(
                check_id="api.webapi.search", kind="api", mode="business",
                ts=tnow - 200 + i * 10, outcome="success", status=200,
            ))
        recs.append(ProbeResult(
            check_id="api.webapi.search", kind="api", mode="business",
            ts=tnow - 200 + 40, outcome="failure", status=400, error="fixture",
        ))
        led.extend(recs)

        # temporarily set page thresh is 2; api rate still 80
        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_api, "--outbox", OUTBOX])
        write("evaluate_api80_rate80.txt",
              r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0
        assert "api_success_rate_below_80pct_5m" not in r.stdout
        assert "alerts_emitted=0" in r.stdout
        log("API 4/5=80% success, default min 80%: no rate firing")

        code, raw, _ = http("POST", "/api/config",
                            {"thresholds": {"api_min_success_rate_pct": 90}})
        assert code == 200, raw
        fresh_state()
        r = cli("evaluate", extra=["--ledger", ledger_api, "--outbox", OUTBOX])
        write("evaluate_api80_rate90.txt",
              r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
        assert r.returncode == 0
        assert "api.webapi.search" in r.stdout and "firing" in r.stdout
        assert "api_success_rate_below_80pct_5m" in r.stdout  # rule id is stable
        log("Same 4/5 ledger, min success 90%: rate firing (rule id unchanged, number in config)")

        # 4. illegal ops via UI — rejected, file unchanged
        sha_before = file_sha(CFG)
        cfg_before = open(CFG, encoding="utf-8").read()
        write("config_before_illegal.json", cfg_before)
        cases = [
            ("page_rate", {"thresholds": {"page_min_success_rate_pct": 80}}, "不套到页面类"),
            ("page_5xx", {"thresholds": {"page_http5xx_max_ratio_pct": 1}}, "不套到页面类"),
            ("by_line", {"thresholds": {"官网": {"page_consecutive_failures": 2}}}, "不按线"),
            ("open_live", {"catalog": {"api.watch.jobs_create": {"live": "reachability"}}}, "不得改成可 live"),
            ("new_item", {"catalog": {"page.www.blog": {"enabled": True}}}, "未登记项"),
            ("change_line", {"catalog": {"page.www.dataset": {"line": "数据集"}}}, "归属"),
            ("dev_url", {"catalog": {"page.www.home": {"url": "https://www.dataify-dev.com/"}}}, "dataify-dev.com"),
        ]
        illegal_out = []
        for name, patch, needle in cases:
            code, raw, _ = http("POST", "/api/config", patch)
            body = json.loads(raw)
            ok = (code == 400 and body.get("rejected") is True
                  and any(needle in e for e in body.get("errors", []))
                  and file_sha(CFG) == sha_before)
            illegal_out.append({
                "name": name, "patch": patch, "http": code,
                "errors": body.get("errors"), "needle": needle,
                "file_unchanged": file_sha(CFG) == sha_before, "pass": ok,
            })
            log(f"illegal {name}: http={code} unchanged={file_sha(CFG)==sha_before} pass={ok}")
            assert ok, (name, code, body)
        write("illegal_rejects.json", json.dumps(illegal_out, ensure_ascii=False, indent=1))
        assert open(CFG, encoding="utf-8").read() == cfg_before
        log("All illegal POSTs rejected; config.json SHA unchanged")

        # 5. GET alerts (point-only)
        code, raw, _ = http("GET", "/api/alerts")
        write("api_alerts.json", raw.decode("utf-8"))
        assert code == 200
        log(f"GET /api/alerts -> {code}")

    finally:
        ui_out = stop_ui(proc)
        write("ui_server.log", ui_out)

    # 6. CLI without UI, same config file
    # confirm nothing listens
    try:
        http("GET", "/")
        raise AssertionError("UI still listening")
    except OSError:
        log("UI process stopped, port closed")

    r = cli("catalog")
    write("catalog_without_ui.txt", r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
    assert r.returncode == 0
    home_line = next(ln for ln in r.stdout.splitlines() if ln.startswith("page.www.home"))
    assert " off " in home_line
    assert '"page_consecutive_failures": 2' in r.stdout
    assert '"api_min_success_rate_pct": 90' in r.stdout
    log("CLI catalog without UI: same effective config (home off, consec=2, rate=90)")

    fresh_state()
    r = cli("evaluate", extra=["--ledger", os.path.join(HERE, "ledger_page_2fail.jsonl"),
                               "--outbox", OUTBOX])
    write("evaluate_without_ui.txt", r.stdout + (("\nSTDERR\n" + r.stderr) if r.stderr else ""))
    assert r.returncode == 0
    assert "page.www.mcp" in r.stdout and "firing" in r.stdout
    log("CLI evaluate without UI: 2-fail ledger still fires under threshold 2")

    # var/ untouched
    var_after = {n: (os.path.getmtime(os.path.join(ROOT, "var", n)),
                     os.path.getsize(os.path.join(ROOT, "var", n)))
                 for n in os.listdir(os.path.join(ROOT, "var"))}
    assert var_after == var_before
    assert not os.path.exists(os.path.join(ROOT, "var", "config.json"))
    log("var/ ledger, outbox, alert_state untouched; no var/config.json")

    write("closed_loop.log", "\n".join(LOG) + "\n")
    log(f"end={time.strftime('%Y-%m-%d %H:%M:%S %z')}")
    write("closed_loop.log", "\n".join(LOG) + "\n")
    print("CLOSED_LOOP_OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        write("closed_loop.log", "\n".join(LOG) + "\n")
        raise
