"""计划内维护窗口（静默期）、活跃告警 Ack 认领与重复提醒投递状态管理（SQLite WAL）。"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Any

_MAINT_SCHEMA = """
CREATE TABLE IF NOT EXISTS maintenance_windows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    group_name TEXT NOT NULL DEFAULT '',
    check_id TEXT NOT NULL DEFAULT '',
    starts_at REAL NOT NULL,
    ends_at REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT 'admin',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_maint_proj_time ON maintenance_windows(project_id, enabled, starts_at, ends_at);

CREATE TABLE IF NOT EXISTS alert_acks (
    project_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    acked_by TEXT NOT NULL,
    acked_at REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (project_id, check_id, rule)
);

CREATE TABLE IF NOT EXISTS alert_delivery_state (
    project_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    first_fired_at REAL NOT NULL,
    last_notified_at REAL NOT NULL,
    notify_count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (project_id, check_id, rule)
);
"""


class MaintenanceError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class MaintenanceStore:
    """管理维护窗口、故障 Ack 认领及重复提醒冷却状态。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        if self.db_path != ":memory:":
            d = os.path.dirname(os.path.abspath(self.db_path))
            if d:
                os.makedirs(d, exist_ok=True)
        db = sqlite3.connect(self.db_path, timeout=5.0)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        if self.db_path != ":memory:":
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
            except sqlite3.OperationalError:
                pass
        return db

    def _init_db(self) -> None:
        with self._lock:
            db = self._connect()
            try:
                db.executescript(_MAINT_SCHEMA)
                db.commit()
            finally:
                db.close()

    # ---------------- 维护窗口 ----------------

    @staticmethod
    def _win_dict(r: sqlite3.Row, now: float) -> dict[str, Any]:
        st = float(r["starts_at"])
        en = float(r["ends_at"])
        enab = bool(r["enabled"])
        return {
            "id": int(r["id"]),
            "project_id": r["project_id"],
            "group_name": r["group_name"],
            "check_id": r["check_id"],
            "starts_at": st,
            "ends_at": en,
            "reason": r["reason"],
            "created_by": r["created_by"],
            "enabled": enab,
            "active_now": enab and st <= now <= en,
            "created_at": float(r["created_at"]),
        }

    def create_window(
        self,
        project_id: str,
        *,
        starts_at: float,
        ends_at: float,
        group_name: str = "",
        check_id: str = "",
        reason: str = "",
        created_by: str = "admin",
    ) -> dict[str, Any]:
        st = float(starts_at)
        en = float(ends_at)
        if en <= st:
            raise MaintenanceError("维护窗口结束时间必须晚于开始时间")
        if (en - st) > 30 * 86400:
            raise MaintenanceError("单次维护窗口时长不能超过 30 天")
        now = time.time()
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute(
                    "INSERT INTO maintenance_windows(project_id, group_name, check_id, starts_at, ends_at, "
                    "reason, created_by, enabled, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)",
                    (project_id, (group_name or "").strip(), (check_id or "").strip(),
                     st, en, (reason or "").strip()[:240], created_by or "admin", now),
                )
                db.commit()
                row = db.execute("SELECT * FROM maintenance_windows WHERE id=?", (cur.lastrowid,)).fetchone()
                return self._win_dict(row, now)
            finally:
                db.close()

    def list_windows(self, project_id: str | None = None, *, active_only: bool = False,
                     now: float | None = None) -> list[dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            db = self._connect()
            try:
                where: list[str] = []
                args: list[Any] = []
                if project_id:
                    where.append("project_id=?")
                    args.append(project_id)
                if active_only:
                    where.append("enabled=1 AND starts_at <= ? AND ends_at >= ?")
                    args.extend([ts, ts])
                clause = (" WHERE " + " AND ".join(where)) if where else ""
                rows = db.execute(f"SELECT * FROM maintenance_windows{clause} ORDER BY starts_at DESC, id DESC", args).fetchall()
                return [self._win_dict(r, ts) for r in rows]
            finally:
                db.close()

    def delete_window(self, win_id: int) -> bool:
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute("DELETE FROM maintenance_windows WHERE id=?", (int(win_id),))
                db.commit()
                return bool(cur.rowcount)
            finally:
                db.close()

    def toggle_window(self, win_id: int, enabled: bool) -> dict[str, Any] | None:
        now = time.time()
        with self._lock:
            db = self._connect()
            try:
                db.execute("UPDATE maintenance_windows SET enabled=? WHERE id=?", (1 if enabled else 0, int(win_id)))
                db.commit()
                row = db.execute("SELECT * FROM maintenance_windows WHERE id=?", (int(win_id),)).fetchone()
                return self._win_dict(row, now) if row else None
            finally:
                db.close()

    def is_in_maintenance(
        self,
        project_id: str,
        *,
        group_name: str = "",
        check_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any] | None:
        """若当前时间处于匹配的启用维护窗口内，返回命中的窗口信息，否则返回 None。"""
        ts = time.time() if now is None else float(now)
        with self._lock:
            db = self._connect()
            try:
                rows = db.execute(
                    "SELECT * FROM maintenance_windows WHERE project_id=? AND enabled=1 "
                    "AND starts_at <= ? AND ends_at >= ?",
                    (project_id, ts, ts),
                ).fetchall()
                for r in rows:
                    wg = str(r["group_name"] or "").strip()
                    wc = str(r["check_id"] or "").strip()
                    if wc and wc != check_id:
                        continue
                    if wg and wg != group_name:
                        continue
                    return self._win_dict(r, ts)
                return None
            finally:
                db.close()

    # ---------------- 活跃故障 Ack 认领 ----------------

    def ack_alert(
        self,
        project_id: str,
        check_id: str,
        rule: str,
        *,
        acked_by: str,
        note: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            db = self._connect()
            try:
                db.execute(
                    "INSERT INTO alert_acks(project_id, check_id, rule, acked_by, acked_at, note) "
                    "VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(project_id, check_id, rule) DO UPDATE SET "
                    "acked_by=excluded.acked_by, acked_at=excluded.acked_at, note=excluded.note",
                    (project_id, check_id, rule, acked_by or "admin", ts, (note or "").strip()[:240]),
                )
                db.commit()
                return {
                    "project_id": project_id,
                    "check_id": check_id,
                    "rule": rule,
                    "acked_by": acked_by or "admin",
                    "acked_at": ts,
                    "note": (note or "").strip()[:240],
                }
            finally:
                db.close()

    def unack_alert(self, project_id: str, check_id: str, rule: str) -> bool:
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute(
                    "DELETE FROM alert_acks WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                )
                db.commit()
                return bool(cur.rowcount)
            finally:
                db.close()

    def get_ack(self, project_id: str, check_id: str, rule: str) -> dict[str, Any] | None:
        with self._lock:
            db = self._connect()
            try:
                r = db.execute(
                    "SELECT * FROM alert_acks WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                ).fetchone()
                if not r:
                    return None
                return {
                    "project_id": r["project_id"],
                    "check_id": r["check_id"],
                    "rule": r["rule"],
                    "acked_by": r["acked_by"],
                    "acked_at": float(r["acked_at"]),
                    "note": r["note"],
                }
            finally:
                db.close()

    def list_acks(self, project_id: str) -> dict[str, dict[str, dict[str, Any]]]:
        """返回 {check_id: {rule: ack_info}} 结构供 UI 与判定器快速查询。"""
        out: dict[str, dict[str, dict[str, Any]]] = {}
        with self._lock:
            db = self._connect()
            try:
                rows = db.execute(
                    "SELECT * FROM alert_acks WHERE project_id=?", (project_id,)
                ).fetchall()
                for r in rows:
                    out.setdefault(r["check_id"], {})[r["rule"]] = {
                        "acked_by": r["acked_by"],
                        "acked_at": float(r["acked_at"]),
                        "note": r["note"],
                    }
                return out
            finally:
                db.close()

    # ---------------- 重复提醒投递状态 ----------------

    def record_notified(self, project_id: str, check_id: str, rule: str, now: float) -> dict[str, Any]:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute(
                    "SELECT first_fired_at, notify_count FROM alert_delivery_state "
                    "WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                ).fetchone()
                if row:
                    first_at = float(row["first_fired_at"])
                    cnt = int(row["notify_count"]) + 1
                    db.execute(
                        "UPDATE alert_delivery_state SET last_notified_at=?, notify_count=? "
                        "WHERE project_id=? AND check_id=? AND rule=?",
                        (now, cnt, project_id, check_id, rule),
                    )
                else:
                    first_at = now
                    cnt = 1
                    db.execute(
                        "INSERT INTO alert_delivery_state(project_id, check_id, rule, first_fired_at, last_notified_at, notify_count) "
                        "VALUES (?, ?, ?, ?, ?, 1)",
                        (project_id, check_id, rule, now, now),
                    )
                db.commit()
                return {"first_fired_at": first_at, "last_notified_at": now, "notify_count": cnt}
            finally:
                db.close()

    def get_delivery_state(self, project_id: str, check_id: str, rule: str) -> dict[str, Any] | None:
        with self._lock:
            db = self._connect()
            try:
                r = db.execute(
                    "SELECT * FROM alert_delivery_state WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                ).fetchone()
                if not r:
                    return None
                return {
                    "first_fired_at": float(r["first_fired_at"]),
                    "last_notified_at": float(r["last_notified_at"]),
                    "notify_count": int(r["notify_count"]),
                }
            finally:
                db.close()

    def should_send_repeat(
        self,
        project_id: str,
        check_id: str,
        rule: str,
        *,
        repeat_mode: str,
        repeat_interval_s: int,
        now: float,
    ) -> bool:
        """判断是否应当发送重复提醒（已 Ack 时自动抑制）。"""
        if repeat_mode not in ("each_run", "interval"):
            return False
        if self.get_ack(project_id, check_id, rule) is not None:
            return False
        st = self.get_delivery_state(project_id, check_id, rule)
        if st is None:
            return True
        if repeat_mode == "each_run":
            return True
        return (now - st["last_notified_at"]) >= max(60, int(repeat_interval_s))

    def clear_delivery_state(self, project_id: str, check_id: str, rule: str) -> None:
        with self._lock:
            db = self._connect()
            try:
                db.execute(
                    "DELETE FROM alert_delivery_state WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                )
                db.execute(
                    "DELETE FROM alert_acks WHERE project_id=? AND check_id=? AND rule=?",
                    (project_id, check_id, rule),
                )
                db.commit()
            finally:
                db.close()
