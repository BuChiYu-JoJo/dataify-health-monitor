"""多用户认证、RBAC 权限控制（admin / viewer）与脱敏操作审计日志（SQLite WAL）。

安全设计：
- 密码采用 PBKDF2-HMAC-SHA256（200,000 次迭代 + 16 字节随机盐），使用常量时间比对；
- Session Cookie 采用 HMAC-SHA256 签名，内置 token_version，改密/禁用/降权即时失效；
- 支持环境变量 MONITOR_SESSION_SECRET，否则在数据库同目录自动生成 0600 权限的 .session_key；
- 禁止删除或禁用最后一个活跃管理员，防止系统锁死；
- 审计日志自动对 detail 中的敏感字段（password/secret/token/value/key）脱敏，绝不落盘明文凭据。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from typing import Any

VALID_ROLES = ("admin", "viewer")
USERNAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.\-]{1,31}$")
SESSION_COOKIE_NAME = "uhm_session"
SESSION_TTL_S = 7 * 86400
PBKDF2_ITERATIONS = 200_000

_REDACT_KEYS = ("password", "passwd", "secret", "token", "api_key", "apikey", "value", "webhook")

_AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'viewer',
    password_hash TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    token_version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_login_at REAL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(ts DESC);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs(actor, ts DESC);
"""


class AuthError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise AuthError("密码长度不能少于 8 位")
    if len(password) > 128:
        raise AuthError("密码长度不能超过 128 位")
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
        return False
    try:
        iters = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
    except ValueError:
        return False
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
    return hmac.compare_digest(dk, expected)


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    pad = "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode((text + pad).encode("ascii"))


def _sanitize_detail(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(rk in kl for rk in _REDACT_KEYS):
                out[k] = "***"
            else:
                out[k] = _sanitize_detail(v)
        return out
    if isinstance(obj, list):
        return [_sanitize_detail(x) for x in obj[:50]]
    if isinstance(obj, str) and len(obj) > 300:
        return obj[:300] + "…"
    return obj


def _load_or_create_session_secret(db_path: str) -> bytes:
    env_val = os.environ.get("MONITOR_SESSION_SECRET", "").strip()
    if env_val:
        return hashlib.sha256(env_val.encode("utf-8")).digest()
    if db_path == ":memory:":
        return secrets.token_bytes(32)
    d = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(d, exist_ok=True)
    key_path = os.path.join(d, ".session_key")
    if os.path.exists(key_path):
        try:
            raw = open(key_path, "rb").read().strip()
            if len(raw) >= 32:
                return hashlib.sha256(raw).digest()
        except OSError:
            pass
    new_key = secrets.token_hex(32).encode("ascii")
    try:
        fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(new_key + b"\n")
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    except OSError:
        return hashlib.sha256(new_key).digest()
    return hashlib.sha256(new_key).digest()


class AuthStore:
    """线程安全的 SQLite 用户认证、RBAC 与操作审计存储。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self._lock = threading.Lock()
        self._secret = _load_or_create_session_secret(db_path)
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
                db.executescript(_AUTH_SCHEMA)
                db.commit()
            finally:
                db.close()

    @staticmethod
    def _public_user(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "username": row["username"],
            "display_name": row["display_name"] or row["username"],
            "role": row["role"],
            "enabled": bool(row["enabled"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
            "last_login_at": float(row["last_login_at"]) if row["last_login_at"] is not None else None,
        }

    def has_users(self) -> bool:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT COUNT(*) FROM users").fetchone()
                return bool(row and row[0] > 0)
            finally:
                db.close()

    def count_active_admins(self) -> int:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute(
                    "SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1"
                ).fetchone()
                return int(row[0]) if row else 0
            finally:
                db.close()

    def create_user(
        self,
        username: str,
        password: str,
        *,
        role: str = "viewer",
        display_name: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        uname = (username or "").strip()
        if not USERNAME_RE.match(uname):
            raise AuthError("用户名须为 2-32 位字母/数字/下划线/点/短横线，且以字母或数字开头")
        if role not in VALID_ROLES:
            raise AuthError(f"角色必须是 {' 或 '.join(VALID_ROLES)}")
        pw_hash = hash_password(password)
        dname = (display_name or "").strip()[:64] or uname
        now = time.time()
        with self._lock:
            db = self._connect()
            try:
                db.execute(
                    "INSERT INTO users(username, display_name, role, password_hash, enabled, token_version, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                    (uname, dname, role, pw_hash, 1 if enabled else 0, now, now),
                )
                db.commit()
                row = db.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
                return self._public_user(row)
            except sqlite3.IntegrityError:
                raise AuthError(f"用户名已存在：{uname}", status_code=409)
            finally:
                db.close()

    def bootstrap_admin(self, username: str, password: str, display_name: str = "") -> dict[str, Any]:
        """仅当系统尚无任何用户时允许创建首位管理员。"""
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT COUNT(*) FROM users").fetchone()
                if row and row[0] > 0:
                    raise AuthError("系统已完成管理员初始化，请直接登录", status_code=409)
            finally:
                db.close()
        return self.create_user(username, password, role="admin", display_name=display_name or "系统管理员")

    def authenticate(self, username: str, password: str) -> dict[str, Any] | None:
        uname = (username or "").strip()
        if not uname or not password:
            return None
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
                if not row or not int(row["enabled"]):
                    return None
                if not verify_password(password, row["password_hash"]):
                    return None
                now = time.time()
                db.execute("UPDATE users SET last_login_at=? WHERE id=?", (now, row["id"]))
                db.commit()
                row = db.execute("SELECT * FROM users WHERE id=?", (row["id"],)).fetchone()
                u = self._public_user(row)
                u["token_version"] = int(row["token_version"])
                return u
            finally:
                db.close()

    def issue_session_token(self, user: dict[str, Any], ttl_s: int = SESSION_TTL_S) -> str:
        payload = {
            "u": user["username"],
            "r": user["role"],
            "v": int(user.get("token_version", 1)),
            "exp": int(time.time()) + max(60, int(ttl_s)),
        }
        body = _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        sig = _b64e(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())
        return f"{body}.{sig}"

    def verify_session_token(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token:
            return None
        try:
            body, sig = token.split(".", 1)
            expected_sig = _b64e(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, expected_sig):
                return None
            payload = json.loads(_b64d(body).decode("utf-8"))
            if int(payload.get("exp", 0)) < int(time.time()):
                return None
            uname = str(payload.get("u", ""))
            tver = int(payload.get("v", -1))
        except (ValueError, KeyError, TypeError):
            return None
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (uname,)).fetchone()
                if not row or not int(row["enabled"]):
                    return None
                if int(row["token_version"]) != tver:
                    return None
                return self._public_user(row)
            finally:
                db.close()

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            db = self._connect()
            try:
                rows = db.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
                return [self._public_user(r) for r in rows]
            finally:
                db.close()

    def get_user(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                return self._public_user(row) if row else None
            finally:
                db.close()

    def update_user(
        self,
        username: str,
        *,
        display_name: str | None = None,
        role: str | None = None,
        enabled: bool | None = None,
        password: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if not row:
                    raise AuthError(f"用户不存在：{username}", status_code=404)
                cur_role = row["role"]
                cur_enabled = bool(row["enabled"])
                new_role = cur_role if role is None else role
                new_enabled = cur_enabled if enabled is None else bool(enabled)
                if new_role not in VALID_ROLES:
                    raise AuthError(f"角色必须是 {' 或 '.join(VALID_ROLES)}")

                # 防止锁死最后一个活跃管理员
                if cur_role == "admin" and cur_enabled and (new_role != "admin" or not new_enabled):
                    cnt = db.execute(
                        "SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1"
                    ).fetchone()[0]
                    if cnt <= 1:
                        raise AuthError("不能禁用或降级最后一个活跃管理员", status_code=409)

                new_dname = row["display_name"] if display_name is None else ((display_name or "").strip()[:64] or username)
                new_hash = row["password_hash"]
                new_ver = int(row["token_version"])
                if password is not None:
                    new_hash = hash_password(password)
                    new_ver += 1
                if new_role != cur_role or new_enabled != cur_enabled:
                    new_ver += 1
                now = time.time()
                db.execute(
                    "UPDATE users SET display_name=?, role=?, enabled=?, password_hash=?, token_version=?, updated_at=? "
                    "WHERE username=?",
                    (new_dname, new_role, 1 if new_enabled else 0, new_hash, new_ver, now, username),
                )
                db.commit()
                updated = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                return self._public_user(updated)
            finally:
                db.close()

    def change_own_password(self, username: str, old_password: str, new_password: str) -> dict[str, Any]:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if not row or not verify_password(old_password, row["password_hash"]):
                    raise AuthError("当前密码不正确", status_code=400)
                new_hash = hash_password(new_password)
                new_ver = int(row["token_version"]) + 1
                now = time.time()
                db.execute(
                    "UPDATE users SET password_hash=?, token_version=?, updated_at=? WHERE username=?",
                    (new_hash, new_ver, now, username),
                )
                db.commit()
                updated = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                u = self._public_user(updated)
                u["token_version"] = int(updated["token_version"])
                return u
            finally:
                db.close()

    def delete_user(self, username: str) -> None:
        with self._lock:
            db = self._connect()
            try:
                row = db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
                if not row:
                    raise AuthError(f"用户不存在：{username}", status_code=404)
                if row["role"] == "admin" and int(row["enabled"]):
                    cnt = db.execute(
                        "SELECT COUNT(*) FROM users WHERE role='admin' AND enabled=1"
                    ).fetchone()[0]
                    if cnt <= 1:
                        raise AuthError("不能删除最后一个活跃管理员", status_code=409)
                db.execute("DELETE FROM users WHERE username=?", (username,))
                db.commit()
            finally:
                db.close()

    def log_audit(
        self,
        actor: str,
        role: str,
        action: str,
        target: str = "",
        detail: dict[str, Any] | None = None,
    ) -> None:
        safe = _sanitize_detail(detail or {})
        with self._lock:
            db = self._connect()
            try:
                db.execute(
                    "INSERT INTO audit_logs(ts, actor, role, action, target, detail_json) VALUES (?, ?, ?, ?, ?, ?)",
                    (time.time(), actor or "anonymous", role or "system", action, target or "", json.dumps(safe, ensure_ascii=False)),
                )
                db.commit()
            finally:
                db.close()

    def list_audit_logs(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        actor: str | None = None,
        action: str | None = None,
    ) -> dict[str, Any]:
        lim = max(1, min(500, int(limit)))
        off = max(0, int(offset))
        where: list[str] = []
        args: list[Any] = []
        if actor:
            where.append("actor = ?")
            args.append(actor.strip())
        if action:
            where.append("action LIKE ?")
            args.append(f"%{action.strip()}%")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        with self._lock:
            db = self._connect()
            try:
                total = int(db.execute(f"SELECT COUNT(*) FROM audit_logs{clause}", args).fetchone()[0])
                rows = db.execute(
                    f"SELECT id, ts, actor, role, action, target, detail_json FROM audit_logs{clause} "
                    "ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                    [*args, lim, off],
                ).fetchall()
                items = []
                for r in rows:
                    try:
                        det = json.loads(r["detail_json"] or "{}")
                    except ValueError:
                        det = {}
                    items.append({
                        "id": int(r["id"]),
                        "ts": float(r["ts"]),
                        "actor": r["actor"],
                        "role": r["role"],
                        "action": r["action"],
                        "target": r["target"],
                        "detail": det,
                    })
                return {"total": total, "limit": lim, "offset": off, "items": items}
            finally:
                db.close()

    def prune_audit_logs(self, retention_days: int = 90, now: float | None = None) -> int:
        cutoff = (time.time() if now is None else float(now)) - max(1, int(retention_days)) * 86400.0
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute("DELETE FROM audit_logs WHERE ts < ?", (cutoff,))
                db.commit()
                return int(cur.rowcount or 0)
            finally:
                db.close()
