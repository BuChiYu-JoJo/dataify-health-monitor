"""SQLite WAL 持久化账本与按项目隔离的每日积分预算闸门（Windows / Linux 通用）。

特性：
- 开启 WAL + busy_timeout，支持 watch 后台进程写入与 Web UI 并发只读；
- probe_results 表支持 project_id 与 evidence_json，并在打开旧库时自动平滑补列迁移；
- project_daily_budget 按 (project_id, day_shanghai) 独立记账（同时兼容旧 daily_budget 表）；
- open_ledger(path) 自动兼容 .sqlite/.db 与旧 .jsonl 账本。
"""

from __future__ import annotations

import datetime
import os
import sqlite3
import time
from typing import Iterable

from .ledger import Ledger, ProbeResult

SHANGHAI_TZ = datetime.timezone(datetime.timedelta(hours=8))
DEFAULT_DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "var", "monitor.sqlite",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS probe_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    mode TEXT NOT NULL,
    ts REAL NOT NULL,
    outcome TEXT NOT NULL,
    status INTEGER,
    latency_ms REAL,
    error TEXT,
    url TEXT,
    method TEXT,
    location TEXT,
    biz_code INTEGER,
    error_class TEXT,
    response_head TEXT,
    result_count INTEGER,
    task_id TEXT,
    estimated_cost REAL NOT NULL DEFAULT 0.0,
    project_id TEXT NOT NULL DEFAULT 'dataify',
    evidence_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_probe_check_mode_ts
    ON probe_results(check_id, mode, ts);
CREATE INDEX IF NOT EXISTS idx_probe_ts
    ON probe_results(ts);

CREATE TABLE IF NOT EXISTS daily_budget (
    day_shanghai TEXT PRIMARY KEY,
    spent_points REAL NOT NULL DEFAULT 0.0,
    runs INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS project_daily_budget (
    project_id TEXT NOT NULL,
    day_shanghai TEXT NOT NULL,
    spent_points REAL NOT NULL DEFAULT 0.0,
    runs INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (project_id, day_shanghai)
);

CREATE TABLE IF NOT EXISTS inflight_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    attempt INTEGER NOT NULL DEFAULT 1,
    parent_task_id TEXT,
    check_snapshot_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inflight_status
    ON inflight_tasks(status, created_at);
"""

_COLS = (
    "check_id", "kind", "mode", "ts", "outcome", "status", "latency_ms",
    "error", "url", "method", "location", "biz_code", "error_class",
    "response_head", "result_count", "task_id", "estimated_cost",
    "project_id", "evidence_json",
)


def shanghai_day(ts: float | None = None) -> str:
    """按 Asia/Shanghai（UTC+8）自然日返回 YYYY-MM-DD（不依赖系统 tzdata）。"""
    dt = datetime.datetime.fromtimestamp(time.time() if ts is None else ts, tz=SHANGHAI_TZ)
    return dt.strftime("%Y-%m-%d")


def _ensure_migrations(db: sqlite3.Connection) -> None:
    cols = {row[1] for row in db.execute("PRAGMA table_info(probe_results)").fetchall()}
    if "project_id" not in cols:
        db.execute("ALTER TABLE probe_results ADD COLUMN project_id TEXT NOT NULL DEFAULT 'dataify'")
    if "evidence_json" not in cols:
        db.execute("ALTER TABLE probe_results ADD COLUMN evidence_json TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS idx_probe_proj_check_ts ON probe_results(project_id, check_id, ts)")
    db.commit()


def _connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        d = os.path.dirname(os.path.abspath(path))
        if d:
            os.makedirs(d, exist_ok=True)
    db = sqlite3.connect(path, timeout=5.0)
    db.execute("PRAGMA busy_timeout=5000")
    if path != ":memory:":
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass
    db.executescript(_SCHEMA)
    _ensure_migrations(db)
    return db


def _row_to_result(row: tuple) -> ProbeResult:
    d = dict(zip(_COLS, row))
    return ProbeResult.from_dict(d)


class SqliteLedger:
    """基于 SQLite WAL 的多项目滚动账本，接口与内存/JSONL Ledger 保持一致。"""

    def __init__(self, path: str = DEFAULT_DB_PATH):
        self.path = path
        self.db = _connect(path)

    def close(self) -> None:
        self.db.close()

    def _params(self, r: ProbeResult) -> tuple:
        return (
            r.check_id, r.kind, r.mode, float(r.ts), r.outcome, r.status,
            r.latency_ms, r.error, r.url, r.method, r.location, r.biz_code,
            r.error_class, r.response_head, r.result_count, r.task_id,
            float(r.estimated_cost or 0.0), r.project_id or "dataify", r.evidence_json,
        )

    def append(self, r: ProbeResult) -> None:
        placeholders = ",".join("?" for _ in _COLS)
        self.db.execute(
            f"INSERT INTO probe_results({','.join(_COLS)}) VALUES ({placeholders})",
            self._params(r),
        )
        self.db.commit()

    def extend(self, rs: Iterable[ProbeResult]) -> None:
        rows = [self._params(r) for r in rs]
        if not rows:
            return
        placeholders = ",".join("?" for _ in _COLS)
        self.db.executemany(
            f"INSERT INTO probe_results({','.join(_COLS)}) VALUES ({placeholders})",
            rows,
        )
        self.db.commit()

    def for_check(self, check_id: str, modes: tuple[str, ...],
                  since_ts: float | None = None,
                  project_id: str | None = None) -> list[ProbeResult]:
        if not modes:
            return []
        qm = ",".join("?" for _ in modes)
        sql = f"SELECT {','.join(_COLS)} FROM probe_results WHERE check_id=? AND mode IN ({qm})"
        args: list = [check_id, *modes]
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        if since_ts is not None:
            sql += " AND ts > ?"
            args.append(float(since_ts))
        sql += " ORDER BY ts ASC, id ASC"
        cur = self.db.execute(sql, args)
        return [_row_to_result(row) for row in cur.fetchall()]

    def recent_window(self, since_ts: float, until_ts: float | None = None,
                      project_id: str | None = None) -> list[ProbeResult]:
        sql = f"SELECT {','.join(_COLS)} FROM probe_results WHERE ts > ?"
        args: list = [float(since_ts)]
        if until_ts is not None:
            sql += " AND ts <= ?"
            args.append(float(until_ts))
        if project_id is not None:
            sql += " AND project_id=?"
            args.append(project_id)
        sql += " ORDER BY ts ASC, id ASC"
        cur = self.db.execute(sql, args)
        return [_row_to_result(row) for row in cur.fetchall()]

    def all(self, project_id: str | None = None) -> list[ProbeResult]:
        if project_id is None:
            cur = self.db.execute(f"SELECT {','.join(_COLS)} FROM probe_results ORDER BY ts ASC, id ASC")
        else:
            cur = self.db.execute(
                f"SELECT {','.join(_COLS)} FROM probe_results WHERE project_id=? ORDER BY ts ASC, id ASC",
                (project_id,),
            )
        return [_row_to_result(row) for row in cur.fetchall()]

    def prune(self, retention_days: int = 14, now: float | None = None) -> int:
        cutoff = (time.time() if now is None else float(now)) - max(1, retention_days) * 86400.0
        cur = self.db.execute("DELETE FROM probe_results WHERE ts < ?", (cutoff,))
        self.db.commit()
        return int(cur.rowcount or 0)


class BudgetGuard:
    """按项目与 Asia/Shanghai 自然日统计的硬预算闸门（超额熔断，绝不超支）。"""

    def __init__(self, db_or_path: sqlite3.Connection | str = DEFAULT_DB_PATH):
        if isinstance(db_or_path, sqlite3.Connection):
            self.db = db_or_path
            self._owns_db = False
            self.db.executescript(_SCHEMA)
            _ensure_migrations(self.db)
        else:
            self.db = _connect(db_or_path)
            self._owns_db = True

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def status_today(self, daily_limit: float, now: float | None = None,
                     project_id: str = "dataify") -> dict:
        day = shanghai_day(now)
        row = self.db.execute(
            "SELECT spent_points, runs, updated_at FROM project_daily_budget "
            "WHERE project_id=? AND day_shanghai=?",
            (project_id, day),
        ).fetchone()
        if not row and project_id == "dataify":
            row = self.db.execute(
                "SELECT spent_points, runs, updated_at FROM daily_budget WHERE day_shanghai=?",
                (day,),
            ).fetchone()
        spent = round(float(row[0]), 6) if row else 0.0
        runs = int(row[1]) if row else 0
        updated_at = float(row[2]) if row else None
        limit = round(float(daily_limit), 6)
        remaining = round(max(0.0, limit - spent), 6)
        return {
            "project_id": project_id,
            "day": day,
            "spent_points": spent,
            "daily_budget_points": limit,
            "remaining_points": remaining,
            "runs": runs,
            "exhausted": limit <= 0.0 or spent >= limit,
            "updated_at": updated_at,
        }

    def can_spend(self, cost: float, daily_limit: float,
                  now: float | None = None,
                  project_id: str = "dataify") -> tuple[bool, dict]:
        st = self.status_today(daily_limit, now=now, project_id=project_id)
        c = round(float(cost), 6)
        if c <= 0.0:
            return True, st
        if daily_limit <= 0.0:
            return False, st
        allowed = (st["spent_points"] + c) <= (float(daily_limit) + 1e-9)
        return allowed, st

    def record(self, cost: float, now: float | None = None,
               project_id: str = "dataify") -> dict:
        ts = time.time() if now is None else float(now)
        day = shanghai_day(ts)
        c = max(0.0, float(cost))
        self.db.execute(
            "INSERT INTO project_daily_budget(project_id, day_shanghai, spent_points, runs, updated_at) "
            "VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT(project_id, day_shanghai) DO UPDATE SET "
            "spent_points = ROUND(spent_points + excluded.spent_points, 6), "
            "runs = runs + 1, "
            "updated_at = excluded.updated_at",
            (project_id, day, c, ts),
        )
        if project_id == "dataify":
            self.db.execute(
                "INSERT INTO daily_budget(day_shanghai, spent_points, runs, updated_at) "
                "VALUES (?, ?, 1, ?) "
                "ON CONFLICT(day_shanghai) DO UPDATE SET "
                "spent_points = ROUND(spent_points + excluded.spent_points, 6), "
                "runs = runs + 1, "
                "updated_at = excluded.updated_at",
                (day, c, ts),
            )
        self.db.commit()
        return self.status_today(daily_limit=0.0, now=ts, project_id=project_id)


def read_budget_readonly(db_path: str, daily_limit: float, now: float | None = None,
                         project_id: str = "dataify") -> dict:
    """只读查看指定项目当日预算消耗（用于 UI，不建库不写盘）。"""
    day = shanghai_day(now)
    limit = round(float(daily_limit), 6)
    empty = {
        "project_id": project_id,
        "day": day,
        "spent_points": 0.0,
        "daily_budget_points": limit,
        "remaining_points": max(0.0, limit),
        "runs": 0,
        "exhausted": limit <= 0.0,
        "updated_at": None,
    }
    if not db_path or not os.path.exists(db_path):
        return empty
    db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = None
        try:
            row = db.execute(
                "SELECT spent_points, runs, updated_at FROM project_daily_budget "
                "WHERE project_id=? AND day_shanghai=?",
                (project_id, day),
            ).fetchone()
        except sqlite3.OperationalError:
            row = None
        if not row and project_id == "dataify":
            row = db.execute(
                "SELECT spent_points, runs, updated_at FROM daily_budget WHERE day_shanghai=?",
                (day,),
            ).fetchone()
        if not row:
            return empty
        spent = round(float(row[0]), 6)
        return {
            "project_id": project_id,
            "day": day,
            "spent_points": spent,
            "daily_budget_points": limit,
            "remaining_points": round(max(0.0, limit - spent), 6),
            "runs": int(row[1]),
            "exhausted": limit <= 0.0 or spent >= limit,
            "updated_at": float(row[2]),
        }
    except sqlite3.OperationalError:
        return empty
    finally:
        db.close()


def open_ledger(path: str | None) -> Ledger | SqliteLedger:
    """根据扩展名自动选择 SQLite WAL 账本或传统 JSONL 账本。"""
    if path and path.lower().endswith((".sqlite", ".sqlite3", ".db")):
        return SqliteLedger(path)
    return Ledger(path)


class InflightTaskStore:
    """异步任务在途持久化账本：提交获得 task_id 即落盘，进程重启自动续查终态，绝不盲目重交。"""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        db = _connect(db_path)
        db.close()

    def record_pending(
        self,
        project_id: str,
        check_id: str,
        task_id: str,
        check_snapshot: dict,
        *,
        attempt: int = 1,
        parent_task_id: str | None = None,
        now: float | None = None,
    ) -> int:
        import json
        ts = time.time() if now is None else float(now)
        db = _connect(self.db_path)
        try:
            cur = db.execute(
                "INSERT INTO inflight_tasks(project_id, check_id, task_id, status, attempt, parent_task_id, "
                "check_snapshot_json, created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
                (project_id, check_id, task_id, int(attempt), parent_task_id,
                 json.dumps(check_snapshot, ensure_ascii=False), ts, ts),
            )
            db.commit()
            return int(cur.lastrowid or 0)
        finally:
            db.close()

    def list_pending(self, max_age_s: float = 3600.0, now: float | None = None) -> list[dict]:
        import json
        cutoff = (time.time() if now is None else float(now)) - max(60.0, float(max_age_s))
        db = _connect(self.db_path)
        try:
            rows = db.execute(
                "SELECT id, project_id, check_id, task_id, attempt, parent_task_id, check_snapshot_json, created_at "
                "FROM inflight_tasks WHERE status='pending' AND created_at >= ? ORDER BY created_at ASC",
                (cutoff,),
            ).fetchall()
            out = []
            for r in rows:
                try:
                    snap = json.loads(r[6])
                except ValueError:
                    snap = {}
                out.append({
                    "id": int(r[0]),
                    "project_id": str(r[1]),
                    "check_id": str(r[2]),
                    "task_id": str(r[3]),
                    "attempt": int(r[4]),
                    "parent_task_id": r[5],
                    "check_snapshot": snap,
                    "created_at": float(r[7]),
                })
            return out
        finally:
            db.close()

    def mark_done(self, row_id: int, status: str = "completed", now: float | None = None) -> None:
        ts = time.time() if now is None else float(now)
        db = _connect(self.db_path)
        try:
            db.execute(
                "UPDATE inflight_tasks SET status=?, updated_at=? WHERE id=?",
                (status, ts, int(row_id)),
            )
            db.commit()
        finally:
            db.close()

    def expire_stale(self, max_age_s: float = 3600.0, now: float | None = None) -> int:
        ts = time.time() if now is None else float(now)
        cutoff = ts - max(60.0, float(max_age_s))
        db = _connect(self.db_path)
        try:
            cur = db.execute(
                "UPDATE inflight_tasks SET status='expired', updated_at=? WHERE status='pending' AND created_at < ?",
                (ts, cutoff),
            )
            db.commit()
            return int(cur.rowcount or 0)
        finally:
            db.close()


def cleanup_expired_data(
    *,
    db_path: str | None = None,
    outbox_path: str | None = None,
    screenshot_dir: str | None = None,
    retention_days: int = 30,
    outbox_days: int = 60,
    audit_days: int = 90,
    screenshot_days: int = 14,
    now: float | None = None,
) -> dict[str, int]:
    """按 TTL 自动清理过期探针明细、告警历史、审计日志与 L3 截图，防止单机长跑磁盘膨胀。"""
    now_ts = time.time() if now is None else float(now)
    stats = {
        "probe_results_deleted": 0,
        "outbox_deleted": 0,
        "audit_logs_deleted": 0,
        "screenshots_deleted": 0,
    }

    if db_path and os.path.exists(db_path):
        db = sqlite3.connect(db_path, timeout=5.0)
        try:
            db.execute("PRAGMA busy_timeout=5000")
            tables = {
                r[0]
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if "probe_results" in tables:
                cutoff = now_ts - max(1, int(retention_days)) * 86400.0
                cur = db.execute("DELETE FROM probe_results WHERE ts < ?", (cutoff,))
                stats["probe_results_deleted"] = int(cur.rowcount or 0)
            if "audit_logs" in tables:
                cutoff_a = now_ts - max(1, int(audit_days)) * 86400.0
                cur = db.execute("DELETE FROM audit_logs WHERE ts < ?", (cutoff_a,))
                stats["audit_logs_deleted"] = int(cur.rowcount or 0)
            db.commit()
            try:
                db.execute("PRAGMA optimize")
            except sqlite3.OperationalError:
                pass
        except sqlite3.OperationalError:
            pass
        finally:
            db.close()

    if outbox_path and os.path.exists(outbox_path):
        db = sqlite3.connect(outbox_path, timeout=5.0)
        try:
            db.execute("PRAGMA busy_timeout=5000")
            row = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='outbox'"
            ).fetchone()
            if row:
                cutoff_o = now_ts - max(1, int(outbox_days)) * 86400.0
                cur = db.execute("DELETE FROM outbox WHERE created_at < ?", (cutoff_o,))
                stats["outbox_deleted"] = int(cur.rowcount or 0)
                db.commit()
        except sqlite3.OperationalError:
            pass
        finally:
            db.close()

    if screenshot_dir and os.path.isdir(screenshot_dir):
        cutoff_s = now_ts - max(1, int(screenshot_days)) * 86400.0
        for root, _dirs, files in os.walk(screenshot_dir):
            for fname in files:
                if not fname.lower().endswith(".png"):
                    continue
                fpath = os.path.join(root, fname)
                try:
                    if os.path.getmtime(fpath) < cutoff_s:
                        os.unlink(fpath)
                        stats["screenshots_deleted"] += 1
                except OSError:
                    pass

    return stats

