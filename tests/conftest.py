import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dataify_monitor.ledger import (FakeClock, MODE_BUSINESS, MODE_PAGE,  # noqa: E402
                                    ProbeResult)

T0 = 1_800_000_000.0
FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures", "scenarios.json")


def load_scenarios():
    with open(FIXTURES, encoding="utf-8") as f:
        return json.load(f)["scenarios"]


def expand(kind, segments, check_id="x", t0=T0):
    mode = MODE_PAGE if kind == "page" else MODE_BUSINESS
    out = []
    for s in segments:
        for i in range(s["count"]):
            out.append(ProbeResult(check_id=check_id, kind=kind, mode=mode,
                                   ts=t0 + s["start"] + i * s["step"],
                                   outcome=s["outcome"], status=s["status"]))
    return out


def rec(kind, ts, ok, status=None, check_id="x", mode=None):
    if mode is None:
        mode = MODE_PAGE if kind == "page" else MODE_BUSINESS
    return ProbeResult(check_id=check_id, kind=kind, mode=mode, ts=ts,
                       outcome="success" if ok else "failure", status=status)


@pytest.fixture
def clock():
    return FakeClock(T0)


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    """每个测试用自己的覆盖文件，不读写 var/config.json。"""
    path = tmp_path / "config.json"
    monkeypatch.setenv("DATAIFY_MONITOR_CONFIG", str(path))
    return path
