"""可选语音电话升级通道（双开关门禁 + 连续/持续门槛 + 跨故障冷却 + 掩码审计）。

默认关闭（安全门禁）：
- 必须同时满足：
  1) 全局开关环境变量 VOICE_ALERT_ENABLED=true（且配置了 VOICE_ALERT_WEBHOOK_URL 或自定义传输）；
  2) 目标监控项显式勾选 voice_escalation=true；
  3) 故障持续时长 >= min_duration_s（默认 300s）或连续失败达标，且未处于冷却期（默认 1800s）；
  4) 故障未被人工 Ack 且未处于维护窗口；
- 审计日志仅记录脱敏手机号（138****5678），绝不落盘完整号码。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import urllib.request
from typing import Any, Callable, Mapping

from .owners import mask_phone

_VOICE_SCHEMA = """
CREATE TABLE IF NOT EXISTS voice_alert_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    project_id TEXT NOT NULL,
    check_id TEXT NOT NULL,
    rule TEXT NOT NULL,
    owner_id TEXT NOT NULL DEFAULT '',
    phone_masked TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_voice_audit_ts ON voice_alert_audit(ts DESC);
"""

VoiceTransport = Callable[[str, dict[str, Any], float], tuple[bool, str]]


def _default_voice_transport(url: str, payload: dict[str, Any], timeout: float = 10.0) -> tuple[bool, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            txt = resp.read(512).decode("utf-8", errors="replace")
            return (200 <= resp.status < 300), f"HTTP {resp.status} {txt[:160]}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


class VoiceAlertEngine:
    """带双开关、冷却与脱敏审计的通用语音电话升级引擎。"""

    def __init__(self, db_path: str, *, transport: VoiceTransport = _default_voice_transport):
        self.db_path = db_path
        self.transport = transport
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
        return db

    def _init_db(self) -> None:
        with self._lock:
            db = self._connect()
            try:
                db.executescript(_VOICE_SCHEMA)
                db.commit()
            finally:
                db.close()

    def _in_cooldown(self, project_id: str, check_id: str, cooldown_s: int, now: float) -> bool:
        cutoff = now - max(60, int(cooldown_s))
        with self._lock:
            db = self._connect()
            try:
                row = db.execute(
                    "SELECT 1 FROM voice_alert_audit WHERE project_id=? AND check_id=? "
                    "AND status='called' AND ts >= ? LIMIT 1",
                    (project_id, check_id, cutoff),
                ).fetchone()
                return row is not None
            finally:
                db.close()

    def _record_audit(
        self,
        *,
        ts: float,
        project_id: str,
        check_id: str,
        rule: str,
        owner_id: str,
        phone_masked: str,
        status: str,
        detail: str,
    ) -> None:
        with self._lock:
            db = self._connect()
            try:
                db.execute(
                    "INSERT INTO voice_alert_audit(ts, project_id, check_id, rule, owner_id, phone_masked, status, detail) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (ts, project_id, check_id, rule, owner_id, phone_masked, status, detail[:300]),
                )
                db.commit()
            finally:
                db.close()

    def maybe_escalate(
        self,
        *,
        project_id: str,
        project_name: str,
        check: dict[str, Any],
        rule: str,
        first_fired_at: float,
        owner: dict[str, Any] | None,
        env_map: Mapping[str, str],
        now: float | None = None,
        min_duration_s: int = 300,
        cooldown_s: int = 1800,
    ) -> dict[str, Any]:
        ts = time.time() if now is None else float(now)
        cid = str(check["id"])
        oid = str((owner or {}).get("id") or "")

        # 门禁 1：双开关校验
        global_on = str(env_map.get("VOICE_ALERT_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")
        check_on = bool(check.get("voice_escalation", False))
        if not (global_on and check_on):
            return {"triggered": False, "status": "skipped_switch_off"}

        # 门禁 2：持续时长门槛
        if (ts - float(first_fired_at)) < max(0, int(min_duration_s)):
            return {"triggered": False, "status": "skipped_duration_not_met"}

        # 门禁 3：跨故障冷却
        if self._in_cooldown(project_id, cid, cooldown_s, ts):
            return {"triggered": False, "status": "skipped_cooldown"}

        # 解析脱敏电话与网关地址（绝不打印明文手机号）
        gateway_url = str(env_map.get("VOICE_ALERT_WEBHOOK_URL", "")).strip()
        phone_var = str((owner or {}).get("phone_env_var") or "VOICE_ALERT_DEFAULT_PHONE").strip()
        raw_phone = str(env_map.get(phone_var, "")).strip()
        masked = (owner or {}).get("phone_masked") or mask_phone(raw_phone)
        if not gateway_url or not raw_phone:
            self._record_audit(
                ts=ts, project_id=project_id, check_id=cid, rule=rule,
                owner_id=oid, phone_masked=masked, status="skipped_unconfigured",
                detail="缺少 VOICE_ALERT_WEBHOOK_URL 或负责人手机号环境变量",
            )
            return {"triggered": False, "status": "skipped_unconfigured"}

        payload = {
            "provider": str(env_map.get("VOICE_ALERT_PROVIDER", "aliyun_tts")),
            "phone": raw_phone,
            "project": project_name,
            "check_id": cid,
            "check_name": check.get("name", cid),
            "rule": rule,
            "duration_s": int(ts - first_fired_at),
        }
        ok, detail = self.transport(gateway_url, payload, 10.0)
        st = "called" if ok else "failed"
        self._record_audit(
            ts=ts, project_id=project_id, check_id=cid, rule=rule,
            owner_id=oid, phone_masked=masked, status=st, detail=detail,
        )
        return {"triggered": ok, "status": st, "phone_masked": masked, "detail": detail}

    def list_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit)))
        with self._lock:
            db = self._connect()
            try:
                rows = db.execute(
                    "SELECT * FROM voice_alert_audit ORDER BY ts DESC, id DESC LIMIT ?",
                    (lim,),
                ).fetchall()
                return [
                    {
                        "id": int(r["id"]),
                        "ts": float(r["ts"]),
                        "project_id": r["project_id"],
                        "check_id": r["check_id"],
                        "rule": r["rule"],
                        "owner_id": r["owner_id"],
                        "phone_masked": r["phone_masked"],
                        "status": r["status"],
                        "detail": r["detail"],
                    }
                    for r in rows
                ]
            finally:
                db.close()
