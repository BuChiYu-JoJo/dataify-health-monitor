"""技术负责人目录（SQLite WAL）与钉钉 @userId 解析。

安全设计：
- 不在数据库明文落盘手机号：仅记录脱敏显示号（如 138****5678）与可选环境变量名（phone_env_var），
  供可选语音升级通道在运行时从 Secrets Vault / 环境变量解析。
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from typing import Any

OWNER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{1,47}$")
VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

_OWNERS_SCHEMA = """
CREATE TABLE IF NOT EXISTS technical_owners (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    dingtalk_user_id TEXT NOT NULL DEFAULT '',
    phone_masked TEXT NOT NULL DEFAULT '',
    phone_env_var TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""


class OwnerError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def mask_phone(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    if not digits:
        return ""
    if len(digits) >= 7:
        return f"{digits[:3]}****{digits[-4:]}"
    return "****"


class OwnerStore:
    """线程安全的技术负责人注册表。"""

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
                db.executescript(_OWNERS_SCHEMA)
                db.commit()
            finally:
                db.close()

    @staticmethod
    def _row_dict(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "display_name": r["display_name"],
            "dingtalk_user_id": r["dingtalk_user_id"],
            "phone_masked": r["phone_masked"],
            "phone_env_var": r["phone_env_var"],
            "enabled": bool(r["enabled"]),
            "notes": r["notes"],
            "created_at": float(r["created_at"]),
            "updated_at": float(r["updated_at"]),
        }

    def list_owners(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            db = self._connect()
            try:
                sql = "SELECT * FROM technical_owners"
                if enabled_only:
                    sql += " WHERE enabled=1"
                sql += " ORDER BY id ASC"
                return [self._row_dict(r) for r in db.execute(sql).fetchall()]
            finally:
                db.close()

    def get_owner(self, owner_id: str) -> dict[str, Any] | None:
        if not owner_id:
            return None
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM technical_owners WHERE id=?", (owner_id,)).fetchone()
                return self._row_dict(row) if row else None
            finally:
                db.close()

    def upsert_owner(
        self,
        owner_id: str,
        *,
        display_name: str,
        dingtalk_user_id: str = "",
        phone_masked: str = "",
        phone_env_var: str = "",
        enabled: bool = True,
        notes: str = "",
    ) -> dict[str, Any]:
        oid = (owner_id or "").strip().lower()
        if not OWNER_ID_RE.match(oid):
            raise OwnerError("负责人 ID 须为 2-48 位小写字母/数字/._-（如 zhangsan）")
        dname = (display_name or "").strip()[:64]
        if not dname:
            raise OwnerError("显示名称不能为空")
        dt_uid = (dingtalk_user_id or "").strip()[:128]
        p_env = (phone_env_var or "").strip()
        if p_env and not VAR_NAME_RE.match(p_env):
            raise OwnerError("phone_env_var 必须是合法大写环境变量名（如 OWNER_PHONE_ZHANGSAN）")
        # 防止误填完整手机号：若传入 11 位纯数字自动脱敏
        pm = (phone_masked or "").strip()
        if pm and "*" not in pm and re.search(r"\d{7,}", pm):
            pm = mask_phone(pm)

        now = time.time()
        with self._lock:
            db = self._connect()
            try:
                exists = db.execute("SELECT created_at FROM technical_owners WHERE id=?", (oid,)).fetchone()
                created_at = float(exists["created_at"]) if exists else now
                db.execute(
                    "INSERT INTO technical_owners(id, display_name, dingtalk_user_id, phone_masked, phone_env_var, "
                    "enabled, notes, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET display_name=excluded.display_name, "
                    "dingtalk_user_id=excluded.dingtalk_user_id, phone_masked=excluded.phone_masked, "
                    "phone_env_var=excluded.phone_env_var, enabled=excluded.enabled, "
                    "notes=excluded.notes, updated_at=excluded.updated_at",
                    (oid, dname, dt_uid, pm[:32], p_env, 1 if enabled else 0, (notes or "").strip()[:240], created_at, now),
                )
                db.commit()
                row = db.execute("SELECT * FROM technical_owners WHERE id=?", (oid,)).fetchone()
                return self._row_dict(row)
            finally:
                db.close()

    def delete_owner(self, owner_id: str) -> bool:
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute("DELETE FROM technical_owners WHERE id=?", (owner_id,))
                db.commit()
                return bool(cur.rowcount)
            finally:
                db.close()

    def resolve_dingtalk_user_ids(self, owner_ids: list[str]) -> list[str]:
        """按去重保序返回已启用负责人的钉钉 userId 列表（仅故障/重复提醒时使用）。"""
        clean = [o.strip() for o in owner_ids if o and o.strip()]
        if not clean:
            return []
        result: list[str] = []
        seen: set[str] = set()
        with self._lock:
            db = self._connect()
            try:
                qm = ",".join("?" for _ in clean)
                rows = db.execute(
                    f"SELECT id, dingtalk_user_id FROM technical_owners WHERE enabled=1 AND id IN ({qm})",
                    clean,
                ).fetchall()
                by_id = {str(r["id"]): str(r["dingtalk_user_id"]).strip() for r in rows}
                for oid in clean:
                    uid = by_id.get(oid, "")
                    if uid and uid not in seen:
                        seen.add(uid)
                        result.append(uid)
            finally:
                db.close()
        return result
