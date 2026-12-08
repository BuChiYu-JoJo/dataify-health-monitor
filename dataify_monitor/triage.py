"""双层 AI 辅助调查摘要器（Layer 1 确定性关联归因 + Layer 2 可选 LLM 摘要）。

遵循需求说明与实现规划红线：
- 问题发现仍完全由传统监控阈值判定，本模块只对已触发的告警做分类与摘要；
- 摘要只是调查起点，绝不当成权威根因；证据不足时必须明确标注「证据不足」；
- 不自动关单、不自动修复、不阻塞告警投递（LLM 未配置/超时/异常时无缝回退 Layer 1）；
- 送入 LLM 的上下文全部先经脱敏，绝不携带 Token / Cookie / Webhook 等凭据。
"""

from __future__ import annotations

import datetime
import json
import os
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Callable
from urllib.parse import urlsplit

from . import USER_AGENT
from .catalog import Check
from .evaluator import (RULE_API_LATENCY, RULE_AUTH_QUOTA, RULE_BROWSER_RENDER,
                        RULE_PAGE_LATENCY, RULE_TLS_EXPIRING)
from .ledger import ProbeResult
from .notify import Alert
from .probe import sanitize_head
from .storage import SHANGHAI_TZ

DISCLAIMER = "注：本摘要仅为辅助调查起点，不作为权威根因；请以服务端日志与监控原始记录为准，不自动关单或修复。"

CATEGORY_LABELS = {
    "probe_network_jitter": "疑似探测侧网络抖动（多域名同时 TLS/超时）",
    "canary_auth_or_quota": "监控测试账号鉴权或积分额度异常（非必然平台宕机）",
    "tls_cert_expiring": "HTTPS 证书即将过期预警",
    "frontend_blank_or_js_crash": "前端白屏或 JS 运行时崩溃",
    "static_asset_cdn_error": "静态资源 / CDN 异常（CSS/JS/图片 4xx-5xx）",
    "async_queue_stuck": "异步采集任务失败或队列超时卡死",
    "domain_or_gateway_outage": "整域 / 网关 / CDN 层异常",
    "single_api_upstream_error": "单产品上游或业务解析异常（HTTP 200 + 业务错误）",
    "latency_degradation": "响应耗时劣化（慢响应）",
    "service_recovered": "告警恢复通知",
    "insufficient_evidence": "证据不足（仅可见外部失败，待查服务端日志）",
}


def _fmt_ts(ts: float | None) -> str:
    if ts is None:
        return "未知"
    return datetime.datetime.fromtimestamp(float(ts), tz=SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S CST")


def _host_of(url: str | None) -> str:
    if not url:
        return "(无 URL)"
    return urlsplit(url).hostname or "(未知域)"


@dataclass
class TriageReport:
    category: str
    category_label: str
    severity: str  # P1 | P2 | INFO
    title: str
    affected_objects: list[str]
    started_at: float | None
    likely_scope: str
    first_check_steps: list[str]
    evidence: list[dict]
    source: str = "rule"  # rule | llm | rule_fallback
    llm_summary: str | None = None
    fallback_reason: str | None = None
    disclaimer: str = DISCLAIMER
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    def render_markdown(self) -> str:
        lines = [
            f"### {self.title}",
            f"- **分类**：{self.category_label}（级别：{self.severity}，来源：{self.source}）",
            f"- **受影响对象**：{', '.join(self.affected_objects) if self.affected_objects else '无'}",
            f"- **最早开始时间**：{_fmt_ts(self.started_at)}",
            f"- **可能原因范围**：{self.likely_scope}",
        ]
        if self.first_check_steps:
            lines.append("- **建议第一步排查**：")
            for idx, step in enumerate(self.first_check_steps, 1):
                lines.append(f"  {idx}. {step}")
        if self.llm_summary:
            lines.append("")
            lines.append("**AI 辅助摘要**：")
            lines.append(self.llm_summary.strip())
        if self.evidence:
            lines.append("")
            lines.append("**可追溯原始证据**（最近样本，已脱敏）：")
            for ev in self.evidence[:8]:
                parts = [
                    f"`{ev.get('check_id')}`",
                    f"rule=`{ev.get('rule')}`",
                    f"event=`{ev.get('event')}`",
                ]
                if ev.get("status") is not None:
                    parts.append(f"HTTP={ev['status']}")
                if ev.get("biz_code") is not None:
                    parts.append(f"biz={ev['biz_code']}")
                if ev.get("latency_ms") is not None:
                    parts.append(f"{ev['latency_ms']}ms")
                if ev.get("task_id"):
                    parts.append(f"task_id=`{ev['task_id']}`")
                if ev.get("error"):
                    parts.append(f"err={sanitize_head(ev['error'], 120)}")
                lines.append("- " + " | ".join(parts))
        if self.meta.get("screenshot_url"):
            lines.append("")
            lines.append(f"![异常现场截图]({self.meta['screenshot_url']})")
        elif self.meta.get("screenshot_file"):
            lines.append(f"- **本地现场截图**：工作台 `/api/screenshots/{self.meta['screenshot_file']}`（配置 `MONITOR_IMAGE_UPLOAD_URL` 后可直推群内显示）")
        lines.append("")
        lines.append(f"> {self.disclaimer}")
        return "\n".join(lines)


def rule_triage(alerts: list[Alert], recent_records: list[ProbeResult],
                checks_by_id: dict[str, Check] | None = None,
                project_name: str = "Dataify") -> TriageReport:
    """Layer 1：零依赖确定性关联归因。"""
    checks_by_id = checks_by_id or {}
    firing = [a for a in alerts if a.event == "firing"]
    resolved = [a for a in alerts if a.event == "resolved"]

    def _label(a: Alert) -> str:
        c = checks_by_id.get(a.check_id)
        line = (a.detail or {}).get("line") or (c.line if c else "")
        return f"{line}/{a.check_id}" if line else a.check_id

    affected = list(dict.fromkeys(_label(a) for a in (firing or resolved)))
    started_candidates = [
        float(a.detail["started_at"]) for a in firing
        if isinstance(a.detail, dict) and a.detail.get("started_at") is not None
    ] or [a.at for a in (firing or resolved)]
    started_at = min(started_candidates) if started_candidates else None

    # 收集可追溯原始证据（含异步 task_id 与 L3 浏览器现场截图/Console/失败资源）
    evidence: list[dict] = []
    task_ids: list[str] = []
    screenshot_url: str | None = None
    screenshot_file: str | None = None
    console_errors: list[str] = []
    failed_assets: list[dict] = []
    for a in alerts:
        d = a.detail or {}
        if d.get("screenshot_url") and not screenshot_url:
            screenshot_url = str(d["screenshot_url"])
        if d.get("screenshot_file") and not screenshot_file:
            screenshot_file = str(d["screenshot_file"])
        console_errors.extend(d.get("page_errors") or [])
        console_errors.extend(d.get("console_errors") or [])
        failed_assets.extend(d.get("failed_assets") or [])
        samples = d.get("samples") or []
        for tid in d.get("task_ids") or []:
            if tid and tid not in task_ids:
                task_ids.append(tid)
        if samples:
            last = samples[-1]
            if last.get("task_id") and last["task_id"] not in task_ids:
                task_ids.append(last["task_id"])
            evidence.append({
                "check_id": a.check_id, "rule": a.rule, "event": a.event,
                "at": a.at, "status": last.get("status"), "biz_code": last.get("biz_code"),
                "error_class": last.get("error_class"), "latency_ms": last.get("latency_ms"),
                "task_id": last.get("task_id"), "error": last.get("error"),
                "response_head": sanitize_head(last.get("response_head"), 200),
            })
        else:
            evidence.append({
                "check_id": a.check_id, "rule": a.rule, "event": a.event,
                "at": a.at, "status": None, "biz_code": None,
                "error": (d.get("errors") or [None])[-1] if isinstance(d.get("errors"), list) else None,
            })

    # 纯恢复通知
    if not firing and resolved:
        return TriageReport(
            category="service_recovered",
            category_label=CATEGORY_LABELS["service_recovered"],
            severity="INFO",
            title=f"[恢复] {project_name} 健康监控：{len(resolved)} 项告警已恢复",
            affected_objects=affected,
            started_at=started_at,
            likely_scope="对应检查项已连续通过恢复防抖校验，当前观测恢复正常。",
            first_check_steps=["如刚才已介入排查，请确认对应发布/上游恢复记录并留档。"],
            evidence=evidence,
            source="rule",
        )

    # 分析同周期失败特征（按独立 check_id 去重统计同域影响面，避免单检查项多规则误判为整域故障）
    firing_ids = {a.check_id for a in firing}
    recent_fails = [r for r in recent_records if not r.ok]
    net_fail_hosts = {
        _host_of(r.url) for r in recent_fails
        if r.error_class in ("tls", "timeout", "transport") or (r.status is None and r.error)
    }
    host_checks: dict[str, set[str]] = {}
    for a in firing:
        if a.url:
            host_checks.setdefault(_host_of(a.url), set()).add(a.check_id)
    firing_hosts = Counter({h: len(cids) for h, cids in host_checks.items()})
    firing_rules = {a.rule for a in firing}
    recent_firing_recs = [r for r in recent_fails if r.check_id in firing_ids]
    err_classes = Counter(r.error_class for r in recent_firing_recs if r.error_class)

    # 分类决策树（优先级从最明确到证据不足）
    browser_err_classes = {
        (a.detail or {}).get("error_class") for a in firing if a.rule == RULE_BROWSER_RENDER
    }
    if firing_rules == {RULE_TLS_EXPIRING}:
        cat = "tls_cert_expiring"
        sev = "P2"
        days = next(((a.detail or {}).get("tls_days_left") for a in firing if (a.detail or {}).get("tls_days_left") is not None), "不足阈值")
        scope = f"目标 HTTPS 站点证书即将到期（剩余 {days} 天），需尽快触发证书续签，避免全站 HTTPS 中断。"
        steps = [
            "检查域名 SSL/TLS 证书托管位置（CDN / 负载均衡 / Certbot）并执行续签。",
            "续签后验证全链路证书链有效时间是否更新。",
        ]
    elif firing_rules == {RULE_AUTH_QUOTA}:
        cat = "canary_auth_or_quota"
        sev = "P2"
        scope = "监控使用的测试账号凭证返回 401/402/额度不足，并非必然代表线上平台服务故障。"
        steps = [
            "检查监控专用账号余额与 API Token 有效期（控制台 设置 → Token 管理 / 钱包）。",
            "确认同时间段其他无凭证或真实客户流量是否正常，再决定是否升级为线上故障。",
        ]
    elif RULE_BROWSER_RENDER in firing_rules and ("frontend_blank" in browser_err_classes or "frontend_js_error" in browser_err_classes):
        cat = "frontend_blank_or_js_crash"
        sev = "P1"
        err_preview = sanitize_head("; ".join(console_errors[:3]), 180) or "页面正文为空或关键元素未渲染"
        scope = f"浏览器真实渲染检测到白屏或 JS 运行时崩溃（{err_preview}），高度指向前端发布异常、入口脚本报错或 SPA 路由崩坏。"
        steps = [
            "优先查看告警附带的异常现场截图与 Console 报错堆栈。",
            "核对最近一次前端静态资源发布与 CDN 缓存刷新记录。",
        ]
    elif RULE_BROWSER_RENDER in firing_rules and ("static_asset_error" in browser_err_classes or failed_assets):
        cat = "static_asset_cdn_error"
        sev = "P2"
        sample_assets = ", ".join(f"{x.get('status')} {x.get('url')}" for x in failed_assets[:3])
        scope = f"页面主文档可达，但静态资源/子请求出现 4xx/5xx（{sample_assets}），高度指向 CDN 防盗链/403、资源 404 或第三方托管异常。"
        steps = [
            f"直接复核失败资源链接：{sample_assets}。",
            "检查 CDN 权限、Referer 防盗链规则或静态包上传完整性。",
        ]
    elif len(net_fail_hosts) >= 3 and err_classes and set(err_classes).issubset({"tls", "timeout", "transport"}):
        cat = "probe_network_jitter"
        sev = "P2"
        scope = (f"同窗口内 {len(net_fail_hosts)} 个不同域名（{', '.join(sorted(net_fail_hosts))}）"
                 "同时出现 TLS/超时/建连失败，高度疑似探测节点侧网络或代理链路抖动，证据不足以断定业务宕机。")
        steps = [
            "先在探测宿主机测试公网连通性、DNS 与 TLS 握手，排查本地出口网络抖动。",
            "对照开发侧已有 Uptime 探活状态，若多区域同时异常再按整站故障处理。",
        ]
    elif any(a.check_id in ("api.scraping.builder", "api.video.builder") for a in firing):
        cat = "async_queue_stuck"
        sev = "P1"
        tid_text = f"（关联 task_id：{', '.join(task_ids[:5])}）" if task_ids else ""
        scope = f"异步采集（网页采集/视频采集）提交失败、任务报错或轮询超时未收敛{tid_text}，可能为调度队列积压、爬虫节点异常或目标站点策略变化。"
        steps = [
            f"优先使用 task_id 检索异步采集调度与执行日志{tid_text}。",
            "检查任务是否卡在 status=-1/0（排队卡死）或返回上游 400/500/520 错误。",
        ]
    elif firing_rules.issubset({RULE_PAGE_LATENCY, RULE_API_LATENCY}):
        cat = "latency_degradation"
        sev = "P2"
        scope = "接口/页面仍返回成功，但连续多次超过慢响应阈值，可能为上游响应变慢、回源耗时增加或并发负载升高。"
        steps = [
            "检查对应产品线近 15 分钟 P90/P99 耗时与上游依赖延迟。",
            "核对是否处于发布窗口或有大流量突增。",
        ]
    elif any(cnt >= 2 for cnt in firing_hosts.values()) or err_classes.get("http_5xx", 0) > 0:
        top_host = firing_hosts.most_common(1)[0][0] if firing_hosts else "目标域名"
        cat = "domain_or_gateway_outage"
        sev = "P1"
        scope = f"域名 `{top_host}` 下多项检查或 HTTP 5xx 集中告警，问题范围高度集中在网关/反代、CDN 或该域对应后端集群。"
        steps = [
            f"优先查看 `{top_host}` 对应网关/Nginx/负载均衡 5xx 与上游超时日志。",
            "核对最近 30 分钟是否有发布变更或证书/CDN 配置改动。",
        ]
    elif any(r.status == 200 and not r.ok for r in recent_firing_recs):
        biz_codes = sorted({r.biz_code for r in recent_firing_recs if r.biz_code is not None})
        cat = "single_api_upstream_error"
        sev = "P1"
        scope = (f"网关 HTTP 200 可达但业务响应返回异常码（biz_code={biz_codes}），"
                 "大概率为该产品线的上游目标站/解析器/代理通道异常，而非网关宕机。")
        steps = [
            f"结合最早开始时间（{_fmt_ts(started_at)}）排查该产品线后端业务错误日志（biz_code={biz_codes}）。",
            "核对上游代理池、解析规则或目标网站是否出现验证码/结构变更。",
        ]
    else:
        cat = "insufficient_evidence"
        sev = "P1"
        scope = "证据不足：仅观测到外部探测连续失败，缺乏服务端日志/链路/变更信息，无法在当前证据内进一步缩小根因。"
        steps = [
            f"按受影响对象与开始时间（{_fmt_ts(started_at)}）直接查阅服务端与网关原始日志。",
            "核对开发侧已有 Uptime 探活是否同步告警。",
        ]

    title = f"[{sev}] {project_name} 健康告警：{CATEGORY_LABELS[cat]}（{len(firing)} 项）"
    return TriageReport(
        category=cat,
        category_label=CATEGORY_LABELS[cat],
        severity=sev,
        title=title,
        affected_objects=affected,
        started_at=started_at,
        likely_scope=scope,
        first_check_steps=steps,
        evidence=evidence,
        source="rule",
        meta={
            "error_classes": dict(err_classes),
            "task_ids": task_ids,
            "screenshot_url": screenshot_url,
            "screenshot_file": screenshot_file,
            "console_errors": console_errors[:5],
            "failed_assets": failed_assets[:5],
        },
    )


# ---------------- Layer 2：可选 OpenAI-compatible LLM 摘要器 ----------------

# transport(url, body_bytes, headers, timeout) -> (status_code, response_bytes)
LlmTransport = Callable[[str, bytes, dict, float], tuple[int, bytes]]


def _default_llm_transport(url: str, body: bytes, headers: dict, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(64 * 1024)
    except urllib.error.HTTPError as e:
        try:
            raw = e.read(64 * 1024)
        finally:
            e.close()
        return e.code, raw


class LLMTriage:
    """可选 Layer 2 LLM 调查摘要器：仅在环境变量齐全时启用，超时/报错自动回退 Layer 1。"""

    def __init__(self, url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout: float = 10.0,
                 transport: LlmTransport = _default_llm_transport,
                 env_map: dict[str, str] | None = None):
        env = os.environ if env_map is None else env_map
        self.url = (url if url is not None else str(env.get("DATAIFY_TRIAGE_LLM_URL", ""))).strip()
        self.api_key = (api_key if api_key is not None else str(env.get("DATAIFY_TRIAGE_LLM_KEY", ""))).strip()
        self.model = (model if model is not None else str(env.get("DATAIFY_TRIAGE_LLM_MODEL", ""))).strip()
        self.timeout = float(timeout)
        self.transport = transport

    @property
    def enabled(self) -> bool:
        return bool(self.url and self.api_key and self.model)

    def _endpoint(self) -> str:
        u = self.url.rstrip("/")
        return u if u.endswith("/chat/completions") else (u + "/chat/completions")

    def enrich(self, base: TriageReport) -> TriageReport:
        if not self.enabled:
            return base
        # 只喂严格脱敏后的结构化证据，严禁让模型编造未出现的日志/堆栈
        context = {
            "category": base.category_label,
            "severity": base.severity,
            "affected_objects": base.affected_objects,
            "started_at": _fmt_ts(base.started_at),
            "rule_scope": base.likely_scope,
            "evidence": base.evidence[:6],
        }
        system_prompt = (
            "你是 Dataify 监控值班辅助助手。根据给定的脱敏监控证据，用简洁中文写 3-4 句给开发看的排查摘要："
            "1) 受影响面与现象；2) 最可能的原因范围（若证据不足必须明确写「证据不足」，绝不编造未给出的日志、代码或根因）；"
            "3) 建议第一步排查动作。不超过 220 字。"
        )
        req_body = json.dumps({
            "model": self.model,
            "temperature": 0.1,
            "max_tokens": 300,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
        }, ensure_ascii=False).encode("utf-8")
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        try:
            status, raw = self.transport(self._endpoint(), req_body, headers, self.timeout)
            if status < 200 or status >= 300:
                base.source = "rule_fallback"
                base.fallback_reason = f"LLM HTTP {status}"
                return base
            doc = json.loads(raw.decode("utf-8", errors="replace"))
            content = (((doc.get("choices") or [{}])[0]).get("message") or {}).get("content", "")
            content = sanitize_head(content, 800)
            if not content:
                base.source = "rule_fallback"
                base.fallback_reason = "LLM 返回空内容"
                return base
            base.source = "llm"
            base.llm_summary = content
            return base
        except Exception as e:  # noqa: BLE001 - LLM 不可用时必须无感回退 Layer 1
            base.source = "rule_fallback"
            base.fallback_reason = f"{type(e).__name__}: {e}"
            return base


def triage_alerts(alerts: list[Alert], recent_records: list[ProbeResult],
                  checks_by_id: dict[str, Check] | None = None,
                  llm: LLMTriage | None = None,
                  project_name: str = "Dataify",
                  env_map: dict[str, str] | None = None) -> TriageReport:
    report = rule_triage(alerts, recent_records, checks_by_id=checks_by_id, project_name=project_name)
    if llm is None:
        llm = LLMTriage(env_map=env_map)
    return llm.enrich(report)
