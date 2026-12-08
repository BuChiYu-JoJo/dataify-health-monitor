"""按项目脱敏公开状态页数据构造器（严格字段白名单，匿名只读）。

安全红线：
- 仅当项目显式开启 public_status_enabled=True 时对外可读；
- 严格字段白名单：绝不输出任何目标 URL、原始报错堆栈、response_head、task_id、
  内部 check_id、技术负责人信息、代理节点、凭据或预算金额；
- 仅暴露展示名称、分组健康聚合、脱敏 30 次心跳状态（up/down/none）、SLA 百分比与当前维护状态。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any

from .maintenance import MaintenanceStore
from .metrics import compute_check_heartbeats


def _is_ok_outcome(outcome: str | None) -> bool:
    return outcome in ("success", "reachable", "reachable_auth_required")


def build_public_status(
    project: dict[str, Any],
    db_path: str,
    state_dir: str,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    ts = time.time() if now is None else float(now)
    pid = project["id"]
    enabled_checks = [c for c in project.get("checks", []) if c.get("enabled", True)]
    check_ids = [c["id"] for c in enabled_checks]

    # 读取最新探测 outcome（只取 outcome 字段，绝不读 error / url / response_head）
    latest_outcome: dict[str, str] = {}
    if db_path and os.path.exists(db_path):
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cols = {r[1] for r in db.execute("PRAGMA table_info(probe_results)").fetchall()}
            if "project_id" in cols:
                rows = db.execute(
                    "SELECT p.check_id, p.outcome FROM probe_results p "
                    "INNER JOIN (SELECT check_id, MAX(id) AS max_id FROM probe_results WHERE project_id=? GROUP BY check_id) m "
                    "ON p.id = m.max_id",
                    (pid,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT p.check_id, p.outcome FROM probe_results p "
                    "INNER JOIN (SELECT check_id, MAX(id) AS max_id FROM probe_results GROUP BY check_id) m "
                    "ON p.id = m.max_id"
                ).fetchall()
            for cid, outcome in rows:
                latest_outcome[str(cid)] = str(outcome)
        except sqlite3.OperationalError:
            latest_outcome = {}
        finally:
            db.close()

    # 读取活跃告警数量（只取计数，不暴露 rule/error/check_id）
    st_path = os.path.join(state_dir, "alert_state.json" if pid == "dataify" else f"alert_state_{pid}.json")
    active_cids: set[str] = set()
    if os.path.exists(st_path):
        try:
            raw_act = json.load(open(st_path, encoding="utf-8"))
            for cid, rules in raw_act.items():
                if rules and cid in check_ids:
                    active_cids.add(cid)
        except (OSError, ValueError):
            pass

    # 维护窗口状态
    active_maint = None
    if db_path and os.path.exists(db_path):
        try:
            mstore = MaintenanceStore(db_path)
            wins = mstore.list_windows(pid, active_only=True, now=ts)
            if wins:
                active_maint = wins[0]
        except Exception:  # noqa: BLE001
            active_maint = None

    heartbeats = compute_check_heartbeats(db_path, pid, check_ids=check_ids, limit_per_check=30, now=ts)

    # 按业务分组聚合脱敏数据
    by_group: dict[str, list[dict[str, Any]]] = {}
    for c in enabled_checks:
        grp = str(c.get("group") or "核心服务")
        by_group.setdefault(grp, []).append(c)

    groups_out: list[dict[str, Any]] = []
    total_services = 0
    operational_services = 0
    all_sla_24: list[float] = []
    all_sla_7d: list[float] = []

    for grp_name, chks in by_group.items():
        g_total = len(chks)
        g_ok = 0
        g_sla_24: list[float] = []
        # 聚合该分组的 30 格脱敏心跳（任一服务该格失败则 degraded，全部正常则 up）
        slot_states: list[str] = ["none"] * 30

        for c in chks:
            cid = c["id"]
            total_services += 1
            out = latest_outcome.get(cid)
            is_up = (out is None or _is_ok_outcome(out)) and (cid not in active_cids)
            if is_up:
                g_ok += 1
                operational_services += 1
            hb = heartbeats.get(cid)
            if hb:
                if hb.get("sla_24h_pct") is not None:
                    val24 = float(hb["sla_24h_pct"])
                    g_sla_24.append(val24)
                    all_sla_24.append(val24)
                if hb.get("sla_7d_pct") is not None:
                    all_sla_7d.append(float(hb["sla_7d_pct"]))
                bars = hb.get("bars") or []
                offset = max(0, 30 - len(bars))
                for idx, b in enumerate(bars[-30:]):
                    pos = offset + idx
                    if not _is_ok_outcome(b.get("outcome")):
                        slot_states[pos] = "down"
                    elif slot_states[pos] == "none":
                        slot_states[pos] = "up"

        if g_ok == g_total:
            g_status = "operational"
        elif g_ok == 0 and g_total > 0:
            g_status = "major_outage"
        else:
            g_status = "degraded"

        groups_out.append({
            "name": grp_name,
            "status": g_status,
            "operational": g_ok,
            "total": g_total,
            "sla_24h_pct": round(sum(g_sla_24) / len(g_sla_24), 2) if g_sla_24 else None,
            "bars": slot_states,
        })

    degraded_services = total_services - operational_services
    if active_maint is not None:
        overall = "maintenance"
    elif degraded_services == 0:
        overall = "operational"
    elif total_services > 0 and degraded_services * 2 >= total_services:
        overall = "major_outage"
    else:
        overall = "degraded"

    return {
        "ok": True,
        "project_id": pid,
        "title": (project.get("public_status_title") or project["name"]).strip(),
        "generated_at": ts,
        "overall_status": overall,
        "active_incidents_count": len(active_cids),
        "maintenance": {
            "active": active_maint is not None,
            "reason": (active_maint.get("reason") or "计划内系统维护") if active_maint else None,
            "ends_at": active_maint.get("ends_at") if active_maint else None,
        },
        "summary": {
            "total_services": total_services,
            "operational_services": operational_services,
            "degraded_services": degraded_services,
            "sla_24h_pct": round(sum(all_sla_24) / len(all_sla_24), 2) if all_sla_24 else None,
            "sla_7d_pct": round(sum(all_sla_7d) / len(all_sla_7d), 2) if all_sla_7d else None,
        },
        "groups": groups_out,
    }
