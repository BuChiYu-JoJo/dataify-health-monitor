"""通知接口：AlertSink + 日志 sink + 本地 outbox（sqlite）。

开发接收告知的具体通道未指定：本项目不实现、不配置任何外部通道（飞书/钉钉/企微/邮件/Webhook 均无）。
OutboxSink 在未配置 channel 时只落库为 unsent_no_channel，delivered_at 为空，绝不标记 sent。
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Protocol

log = logging.getLogger("dataify_monitor.alerts")

STATUS_UNSENT_NO_CHANNEL = "unsent_no_channel"
STATUS_SENT = "sent"
STATUS_SEND_FAILED = "send_failed"
STATUS_LOGGED_ONLY = "logged_only"  # 仅写本地日志，不是送达


@dataclass(frozen=True)
class Alert:
    check_id: str
    kind: str
    rule: str
    event: str  # firing | resolved
    at: float
    url: str | None = None
    detail: dict = field(default_factory=dict, compare=False, hash=False)

    def payload(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)


class AlertSink(Protocol):
    name: str

    def emit(self, alert: Alert) -> str:
        """处理一条告警，返回本 sink 的投递状态。"""
        ...


class Channel(Protocol):
    """外部告知通道接口。本项目没有任何实现；接线需另行确认后再加。"""
    name: str

    def send(self, payload: str) -> bool: ...


class LogSink:
    name = "log"

    def __init__(self, logger: logging.Logger | None = None):
        self.logger = logger or log

    def emit(self, alert: Alert) -> str:
        self.logger.warning("ALERT %s %s %s %s", alert.event, alert.check_id,
                            alert.rule, alert.payload())
        return STATUS_LOGGED_ONLY


class OutboxSink:
    name = "outbox"

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS outbox (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at REAL NOT NULL,
        check_id TEXT NOT NULL,
        rule TEXT NOT NULL,
        event TEXT NOT NULL,
        payload TEXT NOT NULL,
        status TEXT NOT NULL,
        channel TEXT,
        delivered_at REAL,
        error TEXT
    )"""

    def __init__(self, path: str = ":memory:", channel: Channel | None = None,
                 clock=None):
        if path != ":memory:":
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.execute(self.SCHEMA)
        self.db.commit()
        self.channel = channel
        self.clock = clock
        self.last_row_id: int | None = None

    def _now(self, alert: Alert) -> float:
        return self.clock.now() if self.clock else alert.at

    def emit(self, alert: Alert) -> str:
        now = self._now(alert)
        status, channel_name, delivered_at, error = STATUS_UNSENT_NO_CHANNEL, None, None, None
        if self.channel is not None:
            channel_name = getattr(self.channel, "name", type(self.channel).__name__)
            try:
                ok = self.channel.send(alert.payload())
            except Exception as e:  # noqa: BLE001 - 任何异常都视为未送达
                ok, error = False, f"{type(e).__name__}: {e}"
            if ok is True:
                status, delivered_at = STATUS_SENT, now
            else:
                status = STATUS_SEND_FAILED
                error = error or getattr(self.channel, "last_response", None)
        cur = self.db.execute(
            "INSERT INTO outbox(created_at, check_id, rule, event, payload, status,"
            " channel, delivered_at, error) VALUES (?,?,?,?,?,?,?,?,?)",
            (now, alert.check_id, alert.rule, alert.event, alert.payload(), status,
             channel_name, delivered_at, error))
        self.last_row_id = cur.lastrowid
        self.db.commit()
        return status

    def update_batch_delivery(self, row_ids: list[int], status: str, *,
                              channel_name: str | None = None,
                              delivered_at: float | None = None,
                              error: str | None = None) -> None:
        if not row_ids:
            return
        placeholders = ",".join("?" for _ in row_ids)
        self.db.execute(
            f"UPDATE outbox SET status=?, channel=?, delivered_at=?, error=? WHERE id IN ({placeholders})",
            [status, channel_name, delivered_at, error, *row_ids],
        )
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def rows(self) -> list[dict]:
        cur = self.db.execute("SELECT * FROM outbox ORDER BY id")
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
