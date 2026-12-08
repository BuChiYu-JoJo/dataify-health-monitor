"""时序趋势聚合、30 次心跳状态条、SLA 统计与告警历史分页查询（SQLite 只读）。"""

from __future__ import annotations

import datetime
import json
import math
import os
import sqlite3
import time
from typing import Any

from .storage import SHANGHAI_TZ, shanghai_day

RANGE_SPEC: dict[str, tuple[int, int, str]] = {
    # range_key: (total_seconds, bucket_seconds, label_fmt)
    "24h": (24 * 3600, 3600, "%H:00"),
    "7d": (7 * 86400, 6 * 3600, "%m-%d %H:00"),
    "14d": (14 * 86400, 86400, "%m-%d"),
}


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return round(s[0], 1)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 1)


def _open_ro(path: str) -> sqlite3.Connection | None:
    if not path or not os.path.exists(path):
        return None
    try:
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
        db.execute("PRAGMA busy_timeout=5000")
        return db
    except sqlite3.OperationalError:
        return None


def _table_exists(db: sqlite3.Connection, table: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    ).fetchone()
    return row is not None


def _has_column(db: sqlite3.Connection, table: str, col: str) -> bool:
    cols = {r[1] for r in db.execute(f"PRAGMA table_info({table})").fetchall()}
    return col in cols


def _daily_spend_series(
    db: sqlite3.Connection | None,
    project_id: str,
    days: int = 14,
    now: float | None = None,
) -> list[dict[str, Any]]:
    now_ts = time.time() if now is None else float(now)
    day_list = [shanghai_day(now_ts - i * 86400.0) for i in range(days - 1, -1, -1)]
    spend_map: dict[str, tuple[float, int]] = {}
    if db is not None:
        if _table_exists(db, "project_daily_budget"):
            rows = db.execute(
                "SELECT day_shanghai, spent_points, runs FROM project_daily_budget "
                "WHERE project_id=? AND day_shanghai >= ?",
                (project_id, day_list[0]),
            ).fetchall()
            for d, sp, runs in rows:
                spend_map[str(d)] = (round(float(sp or 0.0), 6), int(runs or 0))
        if project_id == "dataify" and _table_exists(db, "daily_budget"):
            rows = db.execute(
                "SELECT day_shanghai, spent_points, runs FROM daily_budget "
                "WHERE day_shanghai >= ?",
                (day_list[0],),
            ).fetchall()
            for d, sp, runs in rows:
                if str(d) not in spend_map:
                    spend_map[str(d)] = (round(float(sp or 0.0), 6), int(runs or 0))
    return [
        {
            "day": d,
            "spent_points": spend_map.get(d, (0.0, 0))[0],
            "runs": spend_map.get(d, (0.0, 0))[1],
        }
        for d in day_list
    ]


def compute_project_trends(
    db_path: str,
    project_id: str,
    *,
    range_key: str = "24h",
    check_id: str | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    rkey = range_key if range_key in RANGE_SPEC else "24h"
    total_s, bucket_s, label_fmt = RANGE_SPEC[rkey]
    now_ts = time.time() if now is None else float(now)
    end_bucket = math.floor(now_ts / bucket_s) * bucket_s
    num_buckets = total_s // bucket_s
    start_ts = end_bucket - (num_buckets - 1) * bucket_s

    buckets: list[dict[str, Any]] = []
    bucket_latencies: list[list[float]] = []
    for i in range(num_buckets):
        b_start = start_ts + i * bucket_s
        dt = datetime.datetime.fromtimestamp(b_start, tz=SHANGHAI_TZ)
        buckets.append({
            "bucket_start": b_start,
            "label": dt.strftime(label_fmt),
            "total": 0,
            "success": 0,
            "failure": 0,
            "availability_pct": None,
            "avg_latency_ms": None,
            "p90_latency_ms": None,
            "spent_points": 0.0,
        })
        bucket_latencies.append([])

    all_latencies: list[float] = []
    total_runs = 0
    success_runs = 0
    failure_runs = 0

    db = _open_ro(db_path)
    try:
        daily_spend = _daily_spend_series(db, project_id, days=14, now=now_ts)
        if db is not None and _table_exists(db, "probe_results"):
            has_pid = _has_column(db, "probe_results", "project_id")
            sql = "SELECT ts, outcome, latency_ms, estimated_cost FROM probe_results WHERE ts >= ? AND ts <= ?"
            args: list[Any] = [start_ts, now_ts + 1.0]
            if has_pid:
                sql += " AND project_id = ?"
                args.append(project_id)
            if check_id:
                sql += " AND check_id = ?"
                args.append(check_id)
            sql += " ORDER BY ts ASC"
            for ts, outcome, latency_ms, est_cost in db.execute(sql, args).fetchall():
                idx = int((float(ts) - start_ts) // bucket_s)
                if idx < 0:
                    continue
                if idx >= num_buckets:
                    idx = num_buckets - 1
                b = buckets[idx]
                b["total"] += 1
                total_runs += 1
                if outcome == "success":
                    b["success"] += 1
                    success_runs += 1
                else:
                    b["failure"] += 1
                    failure_runs += 1
                if latency_ms is not None:
                    lat = float(latency_ms)
                    bucket_latencies[idx].append(lat)
                    all_latencies.append(lat)
                if est_cost:
                    b["spent_points"] = round(b["spent_points"] + float(est_cost), 6)
    finally:
        if db is not None:
            db.close()

    for i, b in enumerate(buckets):
        if b["total"] > 0:
            b["availability_pct"] = round(b["success"] * 100.0 / b["total"], 2)
        lats = bucket_latencies[i]
        if lats:
            b["avg_latency_ms"] = round(sum(lats) / len(lats), 1)
            b["p90_latency_ms"] = _percentile(lats, 90)

    avail = round(success_runs * 100.0 / total_runs, 2) if total_runs > 0 else None
    avg_lat = round(sum(all_latencies) / len(all_latencies), 1) if all_latencies else None
    p90_lat = _percentile(all_latencies, 90)

    return {
        "project_id": project_id,
        "range": rkey,
        "check_id": check_id,
        "generated_at": now_ts,
        "summary": {
            "total_runs": total_runs,
            "success_runs": success_runs,
            "failure_runs": failure_runs,
            "availability_pct": avail,
            "avg_latency_ms": avg_lat,
            "p90_latency_ms": p90_lat,
        },
        "buckets": buckets,
        "daily_spend": daily_spend,
    }


def compute_check_heartbeats(
    db_path: str,
    project_id: str,
    *,
    check_ids: list[str] | None = None,
    limit_per_check: int = 30,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """返回每个监控项最近 N 次心跳状态条及 24h / 7d SLA 统计。"""
    now_ts = time.time() if now is None else float(now)
    lim = max(1, min(60, int(limit_per_check)))
    since_7d = now_ts - 7 * 86400.0
    since_24h = now_ts - 86400.0

    out: dict[str, dict[str, Any]] = {}
    if check_ids:
        for cid in check_ids:
            out[cid] = {
                "bars": [],
                "sla_24h_pct": None,
                "sla_7d_pct": None,
                "runs_24h": 0,
                "avg_latency_ms": None,
                "p90_latency_ms": None,
            }

    db = _open_ro(db_path)
    if db is None:
        return out
    try:
        if not _table_exists(db, "probe_results"):
            return out
        has_pid = _has_column(db, "probe_results", "project_id")
        sql = (
            "SELECT check_id, ts, outcome, latency_ms, status, error_class "
            "FROM probe_results WHERE ts >= ?"
        )
        args: list[Any] = [since_7d]
        if has_pid:
            sql += " AND project_id = ?"
            args.append(project_id)
        sql += " ORDER BY ts DESC, id DESC"

        grouped: dict[str, list[tuple]] = {}
        for row in db.execute(sql, args).fetchall():
            cid = str(row[0])
            if check_ids is not None and cid not in out:
                continue
            grouped.setdefault(cid, []).append(row)

        for cid, rows in grouped.items():
            # rows 为按时间倒序，取前 lim 条再反转为时间正序用于心跳条
            recent_bars = [
                {
                    "ts": float(r[1]),
                    "outcome": str(r[2]),
                    "latency_ms": round(float(r[3]), 1) if r[3] is not None else None,
                    "status": int(r[4]) if r[4] is not None else None,
                    "error_class": r[5],
                }
                for r in reversed(rows[:lim])
            ]
            ok_7d = sum(1 for r in rows if r[2] == "success")
            sla_7d = round(ok_7d * 100.0 / len(rows), 2) if rows else None

            rows_24h = [r for r in rows if float(r[1]) >= since_24h]
            ok_24h = sum(1 for r in rows_24h if r[2] == "success")
            sla_24h = round(ok_24h * 100.0 / len(rows_24h), 2) if rows_24h else None
            lats_24h = [float(r[3]) for r in rows_24h if r[3] is not None]

            out[cid] = {
                "bars": recent_bars,
                "sla_24h_pct": sla_24h,
                "sla_7d_pct": sla_7d,
                "runs_24h": len(rows_24h),
                "avg_latency_ms": round(sum(lats_24h) / len(lats_24h), 1) if lats_24h else None,
                "p90_latency_ms": _percentile(lats_24h, 90),
            }
        return out
    finally:
        db.close()


def query_alerts_history(
    outbox_path: str,
    *,
    project_id: str | None = None,
    check_ids: set[str] | None = None,
    event: str | None = None,
    q: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """按项目分页检索告警历史（解析 payload 中 detail/name/line/screenshot 等字段）。"""
    lim = max(1, min(200, int(limit)))
    off = max(0, int(offset))
    ev = (event or "").strip().lower()
    kw = (q or "").strip().lower()

    db = _open_ro(outbox_path)
    if db is None:
        return {"total": 0, "limit": lim, "offset": off, "items": []}
    try:
        if not _table_exists(db, "outbox"):
            return {"total": 0, "limit": lim, "offset": off, "items": []}
        rows = db.execute(
            "SELECT id, created_at, check_id, rule, event, status, payload, channel, delivered_at, error "
            "FROM outbox ORDER BY id DESC"
        ).fetchall()
    except sqlite3.OperationalError:
        return {"total": 0, "limit": lim, "offset": off, "items": []}
    finally:
        db.close()

    matched: list[dict[str, Any]] = []
    for r in rows:
        row_id, created_at, cid, rule, r_event, status, payload_raw, channel, delivered_at, err = r
        try:
            payload = json.loads(payload_raw or "{}")
        except ValueError:
            payload = {}
        detail = payload.get("detail") if isinstance(payload, dict) else {}
        if not isinstance(detail, dict):
            detail = {}
        row_pid = detail.get("project_id")

        if project_id is not None:
            if row_pid is not None:
                if row_pid != project_id:
                    continue
            elif check_ids is not None and cid not in check_ids:
                continue
        elif check_ids is not None and cid not in check_ids:
            continue

        if ev and ev in ("firing", "resolved") and r_event != ev:
            continue

        item = {
            "id": int(row_id),
            "created_at": float(created_at),
            "check_id": str(cid),
            "name": detail.get("name") or str(cid),
            "line": detail.get("line") or "",
            "project_id": row_pid or project_id,
            "rule": str(rule),
            "event": str(r_event),
            "status": str(status),
            "channel": channel,
            "delivered_at": float(delivered_at) if delivered_at is not None else None,
            "error": err,
            "url": payload.get("url") if isinstance(payload, dict) else None,
            "detail": detail,
        }
        if kw:
            hay = " ".join([
                item["check_id"], item["name"], item["line"], item["rule"],
                item["status"], item["error"] or "", item["url"] or "",
                json.dumps(detail, ensure_ascii=False),
            ]).lower()
            if kw not in hay:
                continue
        matched.append(item)

    total = len(matched)
    return {
        "total": total,
        "limit": lim,
        "offset": off,
        "items": matched[off : off + lim],
    }
