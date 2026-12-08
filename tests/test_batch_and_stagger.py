"""Stage 2 测试：批量采样成功率、watching 状态机、响应体积基线、启动错峰、跨重启续查与异步重试链。"""

from __future__ import annotations

import json
import threading

from dataify_monitor.evaluator import RULE_BATCH_SUCCESS_RATE, evaluate_project_check_with_watching
from dataify_monitor.ledger import FAILURE, MODE_BUSINESS, SUCCESS, ProbeResult
from dataify_monitor.probe import HttpResponse
from dataify_monitor.runners import run_api_request, run_proxy_probe
from dataify_monitor.scheduler import (
    _run_async_with_recovery_and_retry,
    compute_staggered_schedule,
    resume_inflight_tasks,
)
from dataify_monitor.storage import InflightTaskStore, SqliteLedger


class _FakeClock:
    def __init__(self, t: float = 1000.0):
        self.t = t

    def now(self) -> float:
        return self.t


def test_proxy_batch_sampling_and_watching_state_machine():
    lock = threading.Lock()
    seq = {"n": 0}

    def fake_proxy_transport(proxy_uri, target_url, headers, timeout):
        with lock:
            seq["n"] += 1
            idx = seq["n"]
        # 前 14 次成功，后 6 次 502 -> 成功率 70% < 80%
        if idx <= 14:
            return HttpResponse(200, None, b'{"country":"US","ip":"203.0.113.42"}')
        return HttpResponse(502, None, b"bad gateway")

    chk = {
        "id": "l2.proxy.res_batch",
        "name": "动态住宅批量采样",
        "type": "proxy_probe",
        "interval_s": 300,
        "config": {
            "proxy_url": "{{ENV:P_RES}}",
            "target_url": "https://ipinfo.dataify.cc",
            "batch_count": 20,
            "batch_concurrency": 5,
            "min_success_rate_pct": 80,
            "confirm_rounds": 2,
            "retries": 0,
        },
    }
    r1 = run_proxy_probe(
        "demo", chk,
        env_map={"P_RES": "user:pass@pr.example.com:6600"},
        proxy_transport=fake_proxy_transport,
        clock=_FakeClock(1000.0),
        sleep_fn=lambda _: None,
    )
    assert not r1.ok and r1.error_class == "batch_below_threshold"
    ev1 = json.loads(r1.evidence_json)
    assert ev1["batch_count"] == 20 and ev1["batch_ok"] == 14 and ev1["batch_success_rate_pct"] == 70.0

    # 第 1 轮低于阈值：仅进入 watching 观察态，不触发 firing
    firings1, watching1 = evaluate_project_check_with_watching(chk, [r1], 1005.0, {})
    assert firings1 == [] and len(watching1) == 1
    assert watching1[0]["state"] == "watching" and watching1[0]["consecutive"] == 1

    # 第 2 轮仍低于阈值：升级为 confirmed firing
    r2 = ProbeResult(
        chk["id"], "api", MODE_BUSINESS, 1300.0, FAILURE,
        error="batch 65%", error_class="batch_below_threshold",
        project_id="demo", evidence_json=json.dumps({"batch_count": 20, "batch_ok": 13, "batch_success_rate_pct": 65.0}),
    )
    firings2, watching2 = evaluate_project_check_with_watching(chk, [r1, r2], 1305.0, {})
    assert len(firings2) == 1 and firings2[0].rule == RULE_BATCH_SUCCESS_RATE
    assert watching2 == []


def test_response_bytes_bounds_on_api_request():
    chk = {
        "id": "l2.bytes",
        "name": "响应体积校验",
        "type": "api_request",
        "config": {
            "url": "https://api.example.com/data",
            "method": "GET",
            "min_bytes": 50,
            "max_bytes": 200,
        },
    }
    r_small = run_api_request(
        "demo", chk,
        transport=lambda m, u, b, h, t: HttpResponse(200, None, b'{"ok":1}'),
        clock=_FakeClock(100.0),
    )
    assert not r_small.ok and r_small.error_class == "size_out_of_bounds"

    r_ok = run_api_request(
        "demo", chk,
        transport=lambda m, u, b, h, t: HttpResponse(200, None, b'{"data":"' + b"x" * 80 + b'"}'),
        clock=_FakeClock(101.0),
    )
    assert r_ok.ok


def test_staggered_schedule_spreads_100_checks():
    checks = [
        {"id": f"c.{i}", "name": f"C{i}", "type": "api_request", "enabled": True, "interval_s": 300}
        for i in range(100)
    ]
    store = {"projects": [{"id": "demo", "enabled": True, "checks": checks}]}
    now = 10_000.0
    last_run = compute_staggered_schedule(store, now, max_stagger_s=300.0)
    assert len(last_run) == 100
    # 首次到期时间 = last_run + 300，应均匀分布在 [now, now + 300) 内，首秒到期数 <= 2
    due_times = sorted(v + 300.0 for v in last_run.values())
    assert due_times[0] == now
    assert due_times[-1] >= now + 295.0
    first_second_due = [t for t in due_times if t < now + 1.0]
    assert len(first_second_due) <= 1


def test_inflight_task_resumes_after_restart_without_resubmit(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    chk = {
        "id": "l2.async.job",
        "name": "异步任务",
        "type": "api_async",
        "interval_s": 3600,
        "estimated_cost": 0.02,
        "config": {
            "submit": {"url": "https://api.example.com/submit", "method": "POST", "task_id_path": "$.task_id"},
            "poll": {
                "url": "https://api.example.com/poll/{{task_id}}",
                "method": "GET",
                "status_path": "$.status",
                "success_values": ["Ready"],
                "fail_values": ["Failed"],
                "poll_interval_s": 1,
                "poll_timeout_s": 10,
            },
        },
    }
    istore = InflightTaskStore(db_path)
    istore.record_pending("demo", chk["id"], "task_persisted_999", chk, now=1000.0)

    called_urls: list[str] = []

    def fake_transport(method, url, body, headers, timeout):
        called_urls.append(url)
        return HttpResponse(200, None, b'{"status":"Ready"}')

    resumed = resume_inflight_tasks(
        db_path, transport=fake_transport, clock=_FakeClock(1010.0), sleep_fn=lambda _: None,
    )
    assert len(resumed) == 1
    assert resumed[0].ok and resumed[0].task_id == "task_persisted_999"
    # 严禁再次调用 /submit
    assert called_urls == ["https://api.example.com/poll/task_persisted_999"]
    assert json.loads(resumed[0].evidence_json)["resumed_after_restart"] is True
    assert istore.list_pending() == []


def test_async_retry_chain_links_parent_task_id(tmp_path):
    db_path = str(tmp_path / "monitor.sqlite")
    chk = {
        "id": "l2.async.retry",
        "name": "异步重试链",
        "type": "api_async",
        "interval_s": 3600,
        "estimated_cost": 0.01,
        "async_retry_count": 1,
        "config": {
            "submit": {"url": "https://api.example.com/submit", "method": "POST", "task_id_path": "$.task_id"},
            "poll": {
                "url": "https://api.example.com/poll/{{task_id}}",
                "method": "GET",
                "status_path": "$.status",
                "success_values": ["Ready"],
                "fail_values": ["Failed"],
                "poll_interval_s": 1,
                "poll_timeout_s": 10,
            },
        },
    }
    sub_count = {"n": 0}

    def fake_transport(method, url, body, headers, timeout):
        if "/submit" in url:
            sub_count["n"] += 1
            return HttpResponse(200, None, json.dumps({"task_id": f"tid_{sub_count['n']}"}).encode())
        if "tid_1" in url:
            return HttpResponse(200, None, b'{"status":"Failed"}')
        return HttpResponse(200, None, b'{"status":"Ready"}')

    res = _run_async_with_recovery_and_retry(
        "demo", chk, db_path=db_path, budget_limit=1.0, env_map={},
        clock=_FakeClock(2000.0), transport=fake_transport, sleep_fn=lambda _: None,
    )
    assert res.ok and res.task_id == "tid_2"
    ev = json.loads(res.evidence_json)
    assert ev["attempt"] == 2 and ev["parent_task_id"] == "tid_1"
    # 数据库中已归档无残留 pending
    assert InflightTaskStore(db_path).list_pending() == []
    led = SqliteLedger(db_path)
    led.close()
