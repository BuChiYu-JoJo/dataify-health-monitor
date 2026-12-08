"""金丝雀与运行策略配置（var/canary_policy.json），与 v0.1 config.json 解耦互补。

设计原则：
- 不破坏 v0.1 config.json（57 项目录与 7 项已拍默认阈值）的严格契约；
- 预算、三档频次、判定增强参数、7 条金丝雀开关与单条样本参数全部可在前端配置并原子落盘；
- 严禁写入任何凭据（Token / API Key / Webhook / 密码），所有密钥只经环境变量注入；
- 异步采集（网页采集 / 视频采集）强制校验单条确定产出样本 len(spider_parameters) == 1，
  杜绝多条批量或泛搜失控扣费。
"""

from __future__ import annotations

import copy
import json
import math
import os
import tempfile
import time
from dataclasses import asdict, dataclass

ENV_POLICY_PATH = "DATAIFY_MONITOR_POLICY"
DEFAULT_POLICY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "var", "canary_policy.json",
)
POLICY_VERSION = 1

TOP_KEYS = ("version", "updated_at", "budget", "schedule", "evaluation", "targets")

# 绝不允许出现在策略文件任何层级的敏感键名
FORBIDDEN_CRED_KEYS = {
    "token", "api_key", "apikey", "authorization", "auth", "password", "passwd",
    "secret", "webhook", "webhook_url", "dingtalk_webhook", "dingtalk_secret",
    "llm_key", "llm_api_key", "openai_api_key", "cookie", "cookies", "custom_proxy",
}

BUDGET_SPEC = {
    # key -> (is_float, lo, hi)
    "daily_budget_points": (True, 0.0, 1000.0),
}

SCHEDULE_SPEC = {
    "page_interval_s": (False, 30, 3600),
    "canary_sync_interval_s": (False, 60, 86400),
    "canary_async_interval_s": (False, 300, 86400),
    "async_poll_interval_s": (False, 2, 60),
    "async_poll_timeout_s": (False, 30, 900),
    "retention_days": (False, 1, 90),
}

EVALUATION_SPEC = {
    "api_min_samples_for_ratio": (False, 0, 1000),
    "page_slow_ms": (False, 0, 60000),
    "api_slow_ms": (False, 0, 120000),
    "async_slow_ms": (False, 0, 900000),
    "resolve_after_ok": (False, 1, 10),
    "isolate_auth_quota": ("bool", None, None),
}

DEFAULT_BUDGET = {
    "daily_budget_points": 5.0,
}

DEFAULT_SCHEDULE = {
    "page_interval_s": 120,
    "canary_sync_interval_s": 900,
    "canary_async_interval_s": 3600,
    "async_poll_interval_s": 5,
    "async_poll_timeout_s": 180,
    "retention_days": 14,
}

DEFAULT_EVALUATION = {
    "api_min_samples_for_ratio": 5,
    "page_slow_ms": 5000,
    "api_slow_ms": 15000,
    "async_slow_ms": 120000,
    "resolve_after_ok": 2,
    "isolate_auth_quota": True,
}

# 7 条已登记金丝雀目标（覆盖全部 5 条采集 API + MCP + 网页监控只读）
DEFAULT_TARGETS: dict[str, dict] = {
    "api.serp.request": {
        "line": "SERP API",
        "name": "SERP Google 搜索（同步）",
        "tier": "sync",
        "enabled": True,
        "estimated_cost": 0.01,
        "params": {
            "engine": "google",
            "q": "dataify",
            "json": "1",
            "no_cache": "true",
        },
        "notes": "同步搜索，no_cache=true 绕过 5 分钟缓存，实测单价 0.01 积分/次",
    },
    "api.unlocker.request": {
        "line": "通用采集 / Unlocker",
        "name": "通用采集 example.com（同步）",
        "tier": "sync",
        "enabled": True,
        "estimated_cost": 0.015,
        "params": {
            "url": "https://example.com",
            "type": "html",
            "js_render": "False",
            "isjson": "1",
        },
        "notes": "同步通用采集，js_render=False 轻样本，实测单价 0.015 积分/次",
    },
    "api.webapi.search": {
        "line": "Web API",
        "name": "AI Web API search_web（同步）",
        "tier": "sync",
        "enabled": True,
        "estimated_cost": 0.015,
        "params": {
            "unique_id": "search_web",
            "query": "dataify",
            "max_results": "1",
            "country": "US",
            "language": "en",
        },
        "notes": "form-urlencoded，不开启 extract_content，单价 0.015 积分/次",
    },
    "api.mcp.http": {
        "line": "MCP",
        "name": "MCP initialize + tools/list（免费）",
        "tier": "sync",
        "enabled": True,
        "estimated_cost": 0.0,
        "params": {},
        "notes": "协议层只读探针，不调用付费 tools/call，0 积分",
    },
    "api.watch.jobs_list": {
        "line": "网页监控 API",
        "name": "网页监控 jobs/list 只读查询（免费）",
        "tier": "sync",
        "enabled": True,
        "estimated_cost": 0.0,
        "params": {"page": 1, "page_size": 1},
        "notes": "只读分页查询，绝不创建/修改任务，0 积分",
    },
    "api.scraping.builder": {
        "line": "网页采集 API",
        "name": "网页采集 Amazon 单 ASIN（异步）",
        "tier": "async",
        "enabled": True,
        "estimated_cost": 0.008,
        "params": {
            "spider_name": "amazon.com",
            "spider_id": "amazon_product_by-asin",
            "spider_parameters": [{"asin": "B0BZYCJK89"}],
        },
        "notes": "异步 builder + 轮询终态，强制单条输入（产出 1 条，约 0.008 积分/次），绝不自动重试提交",
    },
    "api.video.builder": {
        "line": "视频采集 API",
        "name": "视频采集 YouTube 单 URL（异步）",
        "tier": "async",
        "enabled": True,
        "estimated_cost": 0.008,
        "params": {
            "spider_name": "youtube.com",
            "spider_id": "youtube_video-post_by-url",
            "platform": 1,
            "spider_parameters": [{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}],
        },
        "notes": "异步 builder?platform=1 + 轮询终态，强制单 URL 输入（产出 1 条，约 0.008 积分/次），绝不自动重试提交",
    },
}

FIELD_LABELS = {
    "daily_budget_points": "每日积分硬上限（超过自动熔断，0=仅跑免费探针）",
    "page_interval_s": "页面探测周期（秒）",
    "canary_sync_interval_s": "同步金丝雀周期（秒，SERP/Unlocker/Web API/MCP/Watch）",
    "canary_async_interval_s": "异步金丝雀周期（秒，网页采集/视频采集）",
    "async_poll_interval_s": "异步任务轮询间隔（秒）",
    "async_poll_timeout_s": "异步任务最长等待超时（秒）",
    "retention_days": "SQLite 账本保留天数",
    "api_min_samples_for_ratio": "接口比例判定最小样本数（低于此数不触发 5xx>1% / 成功率百分比）",
    "page_slow_ms": "页面慢响应阈值（毫秒，0=关闭）",
    "api_slow_ms": "同步接口慢响应阈值（毫秒，0=关闭）",
    "async_slow_ms": "异步任务端到端慢响应阈值（毫秒，0=关闭）",
    "resolve_after_ok": "告警恢复防抖（连续 N 次正常才发 resolved）",
    "isolate_auth_quota": "隔离测试账号 401/402 额度异常（不污染线上业务故障率）",
}


class PolicyError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class EvalPolicy:
    """传递给 evaluator 的可选增强策略（v0.1 默认调用不传此对象，保持 100% 向后兼容）。"""
    api_min_samples_for_ratio: int = 0
    page_slow_ms: int = 0
    api_slow_ms: int = 0
    async_slow_ms: int = 0
    resolve_after_ok: int = 1
    isolate_auth_quota: bool = False


@dataclass(frozen=True)
class CanaryPolicy:
    path: str | None
    overrides: dict
    budget: dict
    schedule: dict
    evaluation: dict
    targets: dict

    @property
    def daily_budget_points(self) -> float:
        return float(self.budget["daily_budget_points"])

    def eval_policy(self) -> EvalPolicy:
        e = self.evaluation
        return EvalPolicy(
            api_min_samples_for_ratio=int(e["api_min_samples_for_ratio"]),
            page_slow_ms=int(e["page_slow_ms"]),
            api_slow_ms=int(e["api_slow_ms"]),
            async_slow_ms=int(e["async_slow_ms"]),
            resolve_after_ok=int(e["resolve_after_ok"]),
            isolate_auth_quota=bool(e["isolate_auth_quota"]),
        )

    def enabled_targets(self, tier: str | None = None) -> dict[str, dict]:
        out = {}
        for tid, cfg in self.targets.items():
            if not cfg.get("enabled"):
                continue
            if tier is not None and cfg.get("tier") != tier:
                continue
            out[tid] = cfg
        return out


def resolve_policy_path(path: str | None = None) -> str:
    return path or os.environ.get(ENV_POLICY_PATH) or DEFAULT_POLICY_PATH


def _scan_forbidden_keys(obj, prefix: str, errs: list[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower().replace("-", "_")
            if kl in FORBIDDEN_CRED_KEYS:
                errs.append(f"{prefix}{k}: 严禁在策略文件中配置凭据或 Webhook，请改用环境变量")
            else:
                _scan_forbidden_keys(v, f"{prefix}{k}.", errs)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_forbidden_keys(item, f"{prefix}[{idx}].", errs)


def _check_spec_dict(section: str, data, spec: dict, allow_none: bool) -> list[str]:
    if not isinstance(data, dict):
        return [f"{section}: 必须是对象"]
    errs: list[str] = []
    for k, v in data.items():
        if k not in spec:
            errs.append(f"{section}.{k}: 未知配置项（允许 {', '.join(spec)}）")
            continue
        if v is None and allow_none:
            continue
        kind, lo, hi = spec[k]
        if kind == "bool":
            if not isinstance(v, bool):
                errs.append(f"{section}.{k}: 必须是 true/false")
        else:
            is_float = bool(kind)
            ok_type = (int, float) if is_float else (int,)
            if isinstance(v, bool) or not isinstance(v, ok_type) or (
                    isinstance(v, float) and not math.isfinite(v)):
                errs.append(f"{section}.{k}: 必须是{'数字' if is_float else '整数'}，收到 {v!r}")
            elif v < lo or v > hi:
                errs.append(f"{section}.{k}: {v!r} 超出合法范围 [{lo}, {hi}]")
    return errs


def _check_target_params(tid: str, tier: str, params) -> list[str]:
    if not isinstance(params, dict):
        return [f"targets.{tid}.params: 必须是 JSON 对象"]
    errs: list[str] = []
    if tier == "async":
        sn = params.get("spider_name")
        si = params.get("spider_id")
        sp = params.get("spider_parameters")
        if not isinstance(sn, str) or not sn.strip():
            errs.append(f"targets.{tid}.params.spider_name: 必须是非空字符串")
        if not isinstance(si, str) or not si.strip():
            errs.append(f"targets.{tid}.params.spider_id: 必须是非空字符串")
        if not isinstance(sp, list) or len(sp) != 1 or not isinstance(sp[0], dict) or not sp[0]:
            errs.append(
                f"targets.{tid}.params.spider_parameters: 异步金丝雀强制单条输入"
                "（必须为长度=1的非空对象列表，防失控扣费）"
            )
    elif tid == "api.unlocker.request":
        u = params.get("url")
        if not isinstance(u, str) or not u.startswith(("https://", "http://")):
            errs.append(f"targets.{tid}.params.url: 必须是有效 http(s) URL")
    elif tid == "api.serp.request":
        if not isinstance(params.get("engine"), str) or not params["engine"].strip():
            errs.append(f"targets.{tid}.params.engine: 必须是非空引擎名")
    elif tid == "api.webapi.search":
        if not isinstance(params.get("unique_id"), str) or not params["unique_id"].strip():
            errs.append(f"targets.{tid}.params.unique_id: 必须是非空字符串")
    return errs


def validate_policy(doc, allow_none: bool = False) -> list[str]:
    if not isinstance(doc, dict):
        return ["策略配置必须是 JSON 对象"]
    errs: list[str] = []
    _scan_forbidden_keys(doc, "", errs)
    for k in doc:
        if k not in TOP_KEYS:
            errs.append(f"{k}: 未知顶级字段（只允许 {', '.join(TOP_KEYS)}）")
    if doc.get("version", POLICY_VERSION) != POLICY_VERSION:
        errs.append(f"version: 只认 {POLICY_VERSION}")
    if "budget" in doc:
        errs += _check_spec_dict("budget", doc["budget"], BUDGET_SPEC, allow_none)
    if "schedule" in doc:
        errs += _check_spec_dict("schedule", doc["schedule"], SCHEDULE_SPEC, allow_none)
    if "evaluation" in doc:
        errs += _check_spec_dict("evaluation", doc["evaluation"], EVALUATION_SPEC, allow_none)
    if "targets" in doc:
        targets = doc["targets"]
        if not isinstance(targets, dict):
            errs.append("targets: 必须是对象")
        else:
            for tid, entry in targets.items():
                if tid not in DEFAULT_TARGETS:
                    errs.append(f"targets.{tid}: 未登记的金丝雀目标（不允许随意新增）")
                    continue
                if entry is None and allow_none:
                    continue
                if not isinstance(entry, dict):
                    errs.append(f"targets.{tid}: 必须是对象")
                    continue
                base = DEFAULT_TARGETS[tid]
                for fk, fv in entry.items():
                    if fk not in ("enabled", "estimated_cost", "params", "notes"):
                        errs.append(f"targets.{tid}.{fk}: 只允许调整 enabled / estimated_cost / params / notes")
                        continue
                    if fv is None and allow_none:
                        continue
                    if fk == "enabled" and not isinstance(fv, bool):
                        errs.append(f"targets.{tid}.enabled: 必须是 true/false")
                    elif fk == "estimated_cost":
                        if isinstance(fv, bool) or not isinstance(fv, (int, float)) or not math.isfinite(fv) or fv < 0 or fv > 10:
                            errs.append(f"targets.{tid}.estimated_cost: 必须在 [0, 10] 之间")
                    elif fk == "notes" and (not isinstance(fv, str) or len(fv) > 500):
                        errs.append(f"targets.{tid}.notes: 必须是不超过 500 字的字符串")
                    elif fk == "params":
                        errs += _check_target_params(tid, base["tier"], fv)
    return errs


def build_policy(overrides: dict, path: str | None = None) -> CanaryPolicy:
    errs = validate_policy(overrides)
    if errs:
        raise PolicyError(errs)
    budget = {**DEFAULT_BUDGET, **overrides.get("budget", {})}
    schedule = {**DEFAULT_SCHEDULE, **overrides.get("schedule", {})}
    evaluation = {**DEFAULT_EVALUATION, **overrides.get("evaluation", {})}
    targets = copy.deepcopy(DEFAULT_TARGETS)
    for tid, o in overrides.get("targets", {}).items():
        for k in ("enabled", "estimated_cost", "notes"):
            if k in o:
                targets[tid][k] = o[k]
        if "params" in o:
            targets[tid]["params"] = copy.deepcopy(o["params"])
    # 合并后对异步参数再验一次
    for tid, cfg in targets.items():
        p_errs = _check_target_params(tid, cfg["tier"], cfg["params"])
        if p_errs:
            raise PolicyError(p_errs)
    return CanaryPolicy(path, overrides, budget, schedule, evaluation, targets)


def load_policy(path: str | None = None) -> CanaryPolicy:
    path = resolve_policy_path(path)
    if not os.path.exists(path):
        return build_policy({}, path)
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise PolicyError([f"{path}: 无法读取 / 解析（{e}）"]) from e
    try:
        return build_policy(doc, path)
    except PolicyError as e:
        raise PolicyError([f"{path}: {x}" for x in e.errors]) from None


def _normalize_policy(merged: dict) -> dict:
    budget = {k: v for k, v in sorted(merged.get("budget", {}).items())
              if v is not None and v != DEFAULT_BUDGET[k]}
    schedule = {k: v for k, v in sorted(merged.get("schedule", {}).items())
                if v is not None and v != DEFAULT_SCHEDULE[k]}
    evaluation = {k: v for k, v in sorted(merged.get("evaluation", {}).items())
                  if v is not None and v != DEFAULT_EVALUATION[k]}
    targets = {}
    for tid, entry in sorted(merged.get("targets", {}).items()):
        base = DEFAULT_TARGETS[tid]
        clean = {}
        for k in ("enabled", "estimated_cost", "params", "notes"):
            if k in entry and entry[k] is not None and entry[k] != base[k]:
                clean[k] = entry[k]
        if clean:
            targets[tid] = clean
    return {
        "version": POLICY_VERSION,
        "budget": budget,
        "schedule": schedule,
        "evaluation": evaluation,
        "targets": targets,
    }


def update_policy(patch: dict, path: str | None = None, now: float | None = None) -> CanaryPolicy:
    errs = validate_policy(patch, allow_none=True)
    if errs:
        raise PolicyError(errs)
    path = resolve_policy_path(path)
    cur = load_policy(path).overrides
    merged = {
        "budget": dict(cur.get("budget", {})),
        "schedule": dict(cur.get("schedule", {})),
        "evaluation": dict(cur.get("evaluation", {})),
        "targets": {k: copy.deepcopy(v) for k, v in cur.get("targets", {}).items()},
    }
    for sec in ("budget", "schedule", "evaluation"):
        if sec in patch:
            merged[sec].update(patch[sec])
    if "targets" in patch:
        for tid, entry in patch["targets"].items():
            if entry is None:
                merged["targets"].pop(tid, None)
            else:
                merged["targets"].setdefault(tid, {}).update(copy.deepcopy(entry))
    doc = _normalize_policy(merged)
    pol = build_policy(doc, path)
    doc["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".policy.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return CanaryPolicy(pol.path, doc, pol.budget, pol.schedule, pol.evaluation, pol.targets)


def estimate_daily_cost(pol: CanaryPolicy) -> dict:
    """根据当前启用的金丝雀目标与同步/异步间隔，实时估算单轮及每日积分消耗。"""
    sync_runs_day = 86400.0 / max(1, int(pol.schedule["canary_sync_interval_s"]))
    async_runs_day = 86400.0 / max(1, int(pol.schedule["canary_async_interval_s"]))
    items = []
    sync_per_run = 0.0
    async_per_run = 0.0
    daily_total = 0.0
    for tid, cfg in pol.targets.items():
        tier = cfg["tier"]
        enabled = bool(cfg["enabled"])
        unit = float(cfg["estimated_cost"])
        runs = sync_runs_day if tier == "sync" else async_runs_day
        day_cost = round(unit * runs, 4) if enabled else 0.0
        if enabled:
            if tier == "sync":
                sync_per_run += unit
            else:
                async_per_run += unit
            daily_total += day_cost
        items.append({
            "id": tid,
            "line": cfg["line"],
            "name": cfg["name"],
            "tier": tier,
            "enabled": enabled,
            "unit_cost": unit,
            "runs_per_day": round(runs, 2) if enabled else 0.0,
            "daily_cost": day_cost,
        })
    daily_total = round(daily_total, 4)
    limit = float(pol.daily_budget_points)
    return {
        "sync_per_run": round(sync_per_run, 4),
        "async_per_run": round(async_per_run, 4),
        "sync_runs_per_day": round(sync_runs_day, 2),
        "async_runs_per_day": round(async_runs_day, 2),
        "daily_total": daily_total,
        "monthly_total_30d": round(daily_total * 30.0, 2),
        "daily_budget_points": limit,
        "exceeds_budget": daily_total > limit + 1e-9,
        "items": items,
    }


def env_readiness() -> dict:
    """只读返回关键环境变量是否就绪（仅布尔值，绝不回显密钥内容）。"""
    return {
        "canary_token_ready": bool(os.environ.get("DATAIFY_CANARY_TOKEN", "").strip()),
        "dashboard_token_ready": bool(os.environ.get("DATAIFY_DASHBOARD_TOKEN", "").strip()),
        "dingtalk_ready": bool(os.environ.get("DATAIFY_ALERT_DINGTALK_WEBHOOK", "").strip()),
        "webhook_ready": bool(os.environ.get("DATAIFY_ALERT_WEBHOOK_URL", "").strip()),
        "llm_triage_ready": all(
            bool(os.environ.get(k, "").strip())
            for k in ("DATAIFY_TRIAGE_LLM_URL", "DATAIFY_TRIAGE_LLM_KEY", "DATAIFY_TRIAGE_LLM_MODEL")
        ),
    }


def eval_policy_to_dict(ep: EvalPolicy) -> dict:
    return asdict(ep)
