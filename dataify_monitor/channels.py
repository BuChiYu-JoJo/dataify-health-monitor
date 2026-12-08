"""可插拔外部告警通道：钉钉加签机器人 + 通用 JSON Webhook + Dry-Run 预览。

安全约束：
- 所有 Webhook / Secret 仅从环境变量读取，严禁写入配置文件或仓库；
- 未配置环境变量时 channel_from_env() 返回 None，OutboxSink 严格保持 unsent_no_channel；
- DryRunChannel 只打印预览文本，永不把记录标为 sent。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Mapping, TextIO

from . import USER_AGENT
from .probe import sanitize_head
from .triage import TriageReport

# transport(url, body_bytes, headers, timeout) -> (status_code, response_bytes)
ChannelTransport = Callable[[str, bytes, dict, float], tuple[int, bytes]]


def _default_transport(url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(32 * 1024)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(32 * 1024)
        finally:
            e.close()
        return e.code, raw


def sign_dingtalk_url(webhook: str, secret: str, *, now_ms: int | None = None) -> str:
    """钉钉自定义机器人 HMAC-SHA256 加签（与工作区 tools/notify/dingtalk.py 同算法）。"""
    if not secret:
        return webhook
    ts = str(round(time.time() * 1000) if now_ms is None else int(now_ms))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    sep = "&" if "?" in webhook else "?"
    return f"{webhook}{sep}timestamp={ts}&sign={sign}"


def _format_alert_markdown(payload: str) -> tuple[str, str]:
    """把 Alert JSON 或已渲染的 Markdown 统一转成 (title, markdown_text)。"""
    try:
        doc = json.loads(payload)
    except ValueError:
        first_line = payload.strip().splitlines()[0] if payload.strip() else "Dataify 健康监控告警"
        return first_line.lstrip("# ").strip()[:80], payload
    if isinstance(doc, dict) and "markdown" in doc and "title" in doc:
        return str(doc["title"])[:80], str(doc["markdown"])
    if isinstance(doc, dict) and "check_id" in doc:
        ev = doc.get("event", "firing")
        title = f"[{ev.upper()}] Dataify 监控：{doc.get('check_id')} ({doc.get('rule')})"
        md = (
            f"### {title}\n"
            f"- **检查项**：`{doc.get('check_id')}`\n"
            f"- **规则**：`{doc.get('rule')}`\n"
            f"- **URL**：{doc.get('url') or '(无)'}\n"
            f"- **详情**：`{json.dumps(doc.get('detail') or {}, ensure_ascii=False)[:400]}`"
        )
        return title[:80], md
    return "Dataify 健康监控通知", f"```json\n{payload[:1500]}\n```"


class DingTalkChannel:
    """钉钉群自定义机器人通道（实现 notify.Channel 协议）。"""

    name = "dingtalk"

    def __init__(self, webhook: str, secret: str = "", timeout: float = 15.0,
                 transport: ChannelTransport = _default_transport):
        self.webhook = webhook.strip()
        self.secret = (secret or "").strip()
        self.timeout = float(timeout)
        self.transport = transport
        self.last_response: str | None = None

    def send(self, payload: str) -> bool:
        title, md = _format_alert_markdown(payload)
        at_uids: list[str] = []
        try:
            doc = json.loads(payload)
            if isinstance(doc, dict) and isinstance(doc.get("at_user_ids"), list):
                seen: set[str] = set()
                for u in doc["at_user_ids"]:
                    su = str(u).strip()
                    if su and su not in seen:
                        seen.add(su)
                        at_uids.append(su)
        except ValueError:
            pass
        if at_uids:
            mentions = " ".join(f"@{u}" for u in at_uids)
            if mentions not in md:
                md = f"{md}\n\n**技术负责人**：{mentions}"
        at_block: dict = {"isAtAll": False}
        if at_uids:
            at_block["atUserIds"] = at_uids
        body = json.dumps({
            "msgtype": "markdown",
            "markdown": {"title": title, "text": md},
            "at": at_block,
        }, ensure_ascii=False).encode("utf-8")
        url = sign_dingtalk_url(self.webhook, self.secret)
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json; charset=utf-8",
        }
        status, raw = self.transport(url, body, headers, self.timeout)
        head = sanitize_head(raw, 240) or ""
        self.last_response = f"HTTP {status} {head}".strip()
        if status < 200 or status >= 300:
            return False
        try:
            res = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            return True
        if isinstance(res, dict) and res.get("errcode", 0) != 0:
            return False
        return True


class WebhookChannel:
    """通用 JSON Webhook 通道（兼容飞书/企微/内部告警网关）。"""

    name = "webhook"

    def __init__(self, url: str, timeout: float = 15.0,
                 transport: ChannelTransport = _default_transport):
        self.url = url.strip()
        self.timeout = float(timeout)
        self.transport = transport
        self.last_response: str | None = None

    def send(self, payload: str) -> bool:
        title, md = _format_alert_markdown(payload)
        body = json.dumps({
            "source": "dataify-health-monitor",
            "title": title,
            "markdown": md,
            "raw_payload": payload,
        }, ensure_ascii=False).encode("utf-8")
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json; charset=utf-8",
        }
        status, raw = self.transport(self.url, body, headers, self.timeout)
        head = sanitize_head(raw, 240) or ""
        self.last_response = f"HTTP {status} {head}".strip()
        return 200 <= status < 300


class DryRunChannel:
    """本地干跑预览通道：只打印不发送，send() 永远不返回 True 以防误记 sent。"""

    name = "dry_run"

    def __init__(self, stream: TextIO | None = None):
        self.stream = stream or sys.stdout
        self.previewed: list[tuple[str, str]] = []

    def send(self, payload: str) -> bool:
        title, md = _format_alert_markdown(payload)
        self.previewed.append((title, md))
        self.stream.write("\n===== [DRY-RUN ALERT PREVIEW] =====\n")
        self.stream.write(md + "\n")
        self.stream.write("===================================\n")
        self.stream.flush()
        return False


def channel_from_env(transport: ChannelTransport = _default_transport,
                     prefix: str = "DATAIFY_ALERT_",
                     env_map: Mapping[str, str] | None = None):
    """按环境变量前缀装配通道：优先钉钉，其次通用 Webhook；均未配置则返回 None。"""
    env = os.environ if env_map is None else env_map
    dt_url = str(env.get(f"{prefix}DINGTALK_WEBHOOK", "")).strip()
    if dt_url:
        dt_sec = str(env.get(f"{prefix}DINGTALK_SECRET", "")).strip()
        return DingTalkChannel(dt_url, dt_sec, transport=transport)
    wh_url = str(env.get(f"{prefix}WEBHOOK_URL", "")).strip()
    if wh_url:
        return WebhookChannel(wh_url, transport=transport)
    return None


def deliver_triage_report(report: TriageReport, channel=None, *,
                          dry_run: bool = False, stream: TextIO | None = None,
                          at_user_ids: list[str] | None = None) -> str:
    """将聚合后的双层 AI 调查摘要通过指定通道投递（或干跑预览；仅故障/重复提醒时允许传 at_user_ids）。"""
    doc: dict = {
        "title": report.title,
        "markdown": report.render_markdown(),
        "report": report.to_dict(),
    }
    if at_user_ids:
        doc["at_user_ids"] = [str(u).strip() for u in at_user_ids if str(u).strip()]
    payload = json.dumps(doc, ensure_ascii=False)
    if dry_run:
        DryRunChannel(stream=stream).send(payload)
        return "dry_run_previewed"
    if channel is None:
        return "unsent_no_channel"
    try:
        ok = channel.send(payload)
        return "sent" if ok is True else "send_failed"
    except Exception:  # noqa: BLE001
        return "send_failed"


def send_test_notification(project_name: str, prefix: str = "DATAIFY_ALERT_", *,
                           env_map: Mapping[str, str] | None = None,
                           transport: ChannelTransport = _default_transport) -> dict:
    """向当前项目已配置的钉钉/Webhook 通道发送一条测试卡片，返回完整诊断状态（不回显凭据）。"""
    ch = channel_from_env(transport=transport, prefix=prefix, env_map=env_map)
    if ch is None:
        return {
            "ok": False,
            "channel": "none",
            "status": "unsent_no_channel",
            "detail": f"未配置 {prefix}DINGTALK_WEBHOOK 或 {prefix}WEBHOOK_URL",
        }
    now_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
    title = f"[测试通知] {project_name} 健康监控通道连通性验证"
    md = (
        f"### {title}\n"
        f"- **项目**：{project_name}\n"
        f"- **通道**：`{ch.name}`（前缀 `{prefix}`）\n"
        f"- **时间**：{now_str}\n"
        f"- **说明**：这是一条由监控控制台主动发出的连通性测试消息；收到此卡片说明 Webhook 与加签配置均已生效。"
    )
    payload = json.dumps({"title": title, "markdown": md}, ensure_ascii=False)
    try:
        ok = ch.send(payload)
        detail = getattr(ch, "last_response", None) or ("发送成功" if ok else "发送失败")
        return {
            "ok": bool(ok),
            "channel": ch.name,
            "status": "sent" if ok else "send_failed",
            "detail": detail,
        }
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "channel": ch.name,
            "status": "send_failed",
            "detail": f"{type(e).__name__}: {e}",
        }
