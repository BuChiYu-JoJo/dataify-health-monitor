"""通用多项目健康监控与 AI 预警控制台（v1.0 · FastAPI + Uvicorn + RBAC + SSE）。

架构特性：
- 标准 ASGI 应用（create_app -> FastAPI），原生提供 OpenAPI 文档（/docs）、SSE 实时事件流（/api/events）、
  时序趋势聚合（/api/projects/{pid}/trends）、30 次心跳状态条与告警历史分页；
- 内置多用户认证（admin / viewer RBAC）、PBKDF2 密码哈希、HMAC-SHA256 HttpOnly Session Cookie 与脱敏审计日志；
- 绑定非回环地址或传入 --auth-required 时强制启用登录鉴权，首次访问引导创建首位管理员；
- 自动托管独立构建的 React 前端（web/dist），未构建时平滑回退内嵌页面；
- 完整保留 make_server(...) 兼容封装及 v0.1 / v0.2 / v0.3 全部 API 契约。
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import socket
import sqlite3
import sys
import threading
import time
from dataclasses import asdict
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse

from . import config as cfgmod
from . import metrics as metricsmod
from . import policy as polmod
from . import projects as projmod
from . import secrets_store as secmod
from .auth import SESSION_COOKIE_NAME, SESSION_TTL_S, AuthError, AuthStore
from .browser_probe import is_playwright_available
from .catalog import CATALOG
from .channels import send_test_notification
from .evaluator import DEFAULTS
from .ledger import SystemClock
from .maintenance import MaintenanceError, MaintenanceStore
from .owners import OwnerError, OwnerStore
from .public_status import build_public_status
from .runners import clear_session_cache, run_generic_check
from .scheduler import SchedulerController, evaluate_project, ingest_project_metrics
from .storage import BudgetGuard, SqliteLedger, cleanup_expired_data, read_budget_readonly
from .templates_store import (
    TemplateError,
    TemplateStore,
    bulk_mutate_checks,
    export_project_checks_bundle,
    import_project_checks_bundle,
)
from .ui_assets import PAGE_HTML_TEMPLATE
from .voice_alerting import VoiceAlertEngine

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
MAX_BODY = 256 * 1024
RECENT_LIMIT = 20
NOTICE = "内部自用，仅本机。部署位置与访问入口、访问控制仍未拍，本刀不定。凭据支持环境变量或本机独立密钥库（只写不回显），绝不写入普通配置文件。"
PAGE_HTML = PAGE_HTML_TEMPLATE.replace("__NOTICE__", NOTICE)

_SAFE_PNG_RE = re.compile(r"^[A-Za-z0-9_.\-]+\.png$")
_ID_RE = re.compile(r"^[a-z0-9_.\-]+$")
_VAR_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_WEB_DIST_DIR = os.path.join(_REPO_ROOT, "web", "dist")


class _EventHub:
    """进程内线程安全的轻量 SSE 广播总线。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[queue.Queue[dict[str, Any]]] = set()
        self._closed = False

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            self._subs.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        payload = {"ts": time.time(), **event}
        with self._lock:
            subs = list(self._subs)
        for q in subs:
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:  # noqa: BLE001
                    pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            subs = list(self._subs)
            self._subs.clear()
        for q in subs:
            try:
                q.put_nowait({"type": "close"})
            except Exception:  # noqa: BLE001
                pass


def config_view(cfg: cfgmod.Config) -> dict:
    builtin = {c.id: c for c in CATALOG}
    eff = asdict(cfg.thresholds)
    return {
        "config_path": cfg.path,
        "updated_at": cfg.overrides.get("updated_at"),
        "notice": NOTICE,
        "thresholds": [{"key": k, "label": cfgmod.THRESHOLD_LABELS[k],
                        "default": getattr(DEFAULTS, k), "effective": eff[k]}
                       for k in cfgmod.THRESHOLD_SPEC],
        "checks": [{
            "id": c.id, "kind": c.kind, "line": c.line, "name": c.name, "live": c.live,
            "method": c.method, "url": c.url, "builtin_url": builtin[c.id].url,
            "notes": c.notes, "builtin_notes": builtin[c.id].notes,
            "enabled": c.id not in cfg.disabled, "url_adjustable": cfgmod.url_adjustable(c),
        } for c in cfg.checks],
        "counts": {"registered": len(cfg.checks), "disabled": len(cfg.disabled),
                   "active": len(cfg.active)},
    }


def policy_view(pol: polmod.CanaryPolicy, db_path: str) -> dict:
    est = polmod.estimate_daily_cost(pol)
    today = read_budget_readonly(db_path, pol.daily_budget_points)
    return {
        "policy_path": pol.path,
        "updated_at": pol.overrides.get("updated_at"),
        "budget": pol.budget,
        "schedule": pol.schedule,
        "evaluation": pol.evaluation,
        "defaults": {
            "budget": polmod.DEFAULT_BUDGET,
            "schedule": polmod.DEFAULT_SCHEDULE,
            "evaluation": polmod.DEFAULT_EVALUATION,
        },
        "labels": polmod.FIELD_LABELS,
        "targets": [
            {
                "id": tid,
                "line": cfg["line"],
                "name": cfg["name"],
                "tier": cfg["tier"],
                "enabled": cfg["enabled"],
                "estimated_cost": cfg["estimated_cost"],
                "params": cfg["params"],
                "notes": cfg["notes"],
            }
            for tid, cfg in pol.targets.items()
        ],
        "estimate": est,
        "budget_today": today,
        "env": polmod.env_readiness(),
    }


def recent_alerts(outbox_path: str, state_path: str, ids: set[str] | None,
                  limit: int = RECENT_LIMIT) -> dict:
    """只读：当前 firing（alert_state.json）与 outbox 最近 firing / resolved。不建库、不写。"""
    active = {}
    if os.path.exists(state_path):
        try:
            with open(state_path, encoding="utf-8") as f:
                raw_active = json.load(f)
            active = {k: v for k, v in raw_active.items() if v and (ids is None or k in ids)}
        except (OSError, ValueError):
            active = {}
    rows = []
    if os.path.exists(outbox_path):
        db = sqlite3.connect(f"file:{outbox_path}?mode=ro", uri=True)
        try:
            cur = db.execute(
                "SELECT id, created_at, check_id, rule, event, status, payload, channel, error "
                "FROM outbox ORDER BY id DESC"
            )
            for r in cur:
                if ids is None or r[2] in ids:
                    detail = {}
                    try:
                        p = json.loads(r[6])
                        detail = p.get("detail") or {}
                    except (ValueError, TypeError):
                        detail = {}
                    rows.append({
                        "id": r[0], "created_at": r[1], "check_id": r[2],
                        "rule": r[3], "event": r[4], "status": r[5],
                        "channel": r[7], "delivery_error": r[8],
                        "screenshot_file": detail.get("screenshot_file"),
                        "screenshot_url": detail.get("screenshot_url"),
                        "task_ids": detail.get("task_ids") or [],
                        "errors": detail.get("errors") or [],
                    })
                    if len(rows) >= limit:
                        break
        except sqlite3.OperationalError:
            rows = []
        finally:
            db.close()
    return {"active": active, "recent": rows}


def overview_view(cfg: cfgmod.Config, db_path: str, state_path: str) -> dict:
    """只读汇总 Dataify 经典目录各线最新健康态势（v0.2 兼容）。"""
    latest: dict[str, dict] = {}
    if db_path and os.path.exists(db_path):
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cur = db.execute(
                "SELECT p.check_id, p.outcome, p.status, p.biz_code, p.latency_ms, p.ts "
                "FROM probe_results p "
                "INNER JOIN (SELECT check_id, MAX(id) AS max_id FROM probe_results GROUP BY check_id) m "
                "ON p.id = m.max_id"
            )
            for cid, outcome, status, biz_code, latency_ms, ts in cur:
                latest[cid] = {
                    "outcome": outcome, "status": status, "biz_code": biz_code,
                    "latency_ms": latency_ms, "ts": ts,
                }
        except sqlite3.OperationalError:
            latest = {}
        finally:
            db.close()

    active_alerts: dict[str, list] = {}
    if state_path and os.path.exists(state_path):
        try:
            with open(state_path, encoding="utf-8") as f:
                active_alerts = json.load(f)
        except (OSError, ValueError):
            active_alerts = {}

    by_line: dict[str, dict] = {}
    for c in cfg.checks:
        st = by_line.setdefault(c.line, {
            "line": c.line, "total": 0, "active": 0,
            "healthy": 0, "failed": 0, "firing": 0, "_lats": [],
        })
        st["total"] += 1
        if c.id in cfg.disabled:
            continue
        st["active"] += 1
        st["firing"] += len(active_alerts.get(c.id) or [])
        rec = latest.get(c.id)
        if rec:
            if rec["outcome"] in ("success", "reachable", "reachable_auth_required"):
                st["healthy"] += 1
            else:
                st["failed"] += 1
            if rec["latency_ms"] is not None:
                st["_lats"].append(float(rec["latency_ms"]))

    lines = []
    for st in by_line.values():
        lats = st.pop("_lats")
        st["avg_latency_ms"] = round(sum(lats) / len(lats), 1) if lats else None
        lines.append(st)
    return {"lines": lines, "latest_count": len(latest)}


def project_summary_view(proj: dict, db_path: str, secrets_path: str | None = None) -> dict:
    eff_env = secmod.resolve_env_for_project(proj["id"], secrets_path)
    return {
        **proj,
        "estimate": projmod.estimate_project_cost(proj),
        "budget_today": read_budget_readonly(db_path, float(proj.get("daily_budget_points", 0.0)),
                                             project_id=proj["id"]),
        "env": projmod.project_env_status(proj, env_map=eff_env),
    }


def project_overview_view(proj: dict, db_path: str, outbox_path: str, state_dir: str,
                          secrets_path: str | None = None) -> dict:
    """只读汇总指定项目的健康矩阵、最新观测结果（含截图/证据）、30 次心跳与告警。"""
    pid = proj["id"]
    latest: dict[str, dict] = {}
    if db_path and os.path.exists(db_path):
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cols = {row[1] for row in db.execute("PRAGMA table_info(probe_results)").fetchall()}
            has_proj = "project_id" in cols
            has_ev = "evidence_json" in cols
            if has_proj:
                ev_col = "p.evidence_json" if has_ev else "NULL"
                cur = db.execute(
                    f"SELECT p.check_id, p.outcome, p.status, p.biz_code, p.latency_ms, p.ts, "
                    f"p.error, p.error_class, p.task_id, {ev_col} "
                    "FROM probe_results p "
                    "INNER JOIN (SELECT check_id, MAX(id) AS max_id FROM probe_results "
                    "WHERE project_id=? GROUP BY check_id) m ON p.id = m.max_id",
                    (pid,),
                )
            else:
                cur = db.execute(
                    "SELECT p.check_id, p.outcome, p.status, p.biz_code, p.latency_ms, p.ts, "
                    "p.error, p.error_class, p.task_id, NULL "
                    "FROM probe_results p "
                    "INNER JOIN (SELECT check_id, MAX(id) AS max_id FROM probe_results GROUP BY check_id) m "
                    "ON p.id = m.max_id"
                )
            for cid, outcome, status, biz_code, lat, ts, err, ecls, tid, ev_raw in cur:
                ev = {}
                if ev_raw:
                    try:
                        ev = json.loads(ev_raw)
                    except ValueError:
                        ev = {}
                latest[cid] = {
                    "outcome": outcome, "status": status, "biz_code": biz_code,
                    "latency_ms": lat, "ts": ts, "error": err,
                    "error_class": ecls, "task_id": tid, "evidence": ev,
                }
        except sqlite3.OperationalError:
            latest = {}
        finally:
            db.close()

    st_path = os.path.join(state_dir, "alert_state.json" if pid == "dataify" else f"alert_state_{pid}.json")
    watch_path = os.path.join(state_dir, "watching_state.json" if pid == "dataify" else f"watching_state_{pid}.json")
    watching: dict[str, Any] = {}
    if os.path.exists(watch_path):
        try:
            with open(watch_path, encoding="utf-8") as f:
                watching = json.load(f)
        except (OSError, ValueError):
            watching = {}
    check_ids_list = [c["id"] for c in proj.get("checks", [])]
    check_ids = set(check_ids_list)
    alerts = recent_alerts(outbox_path, st_path, check_ids)
    heartbeats = metricsmod.compute_check_heartbeats(db_path, pid, check_ids=check_ids_list, limit_per_check=30)
    acks: dict[str, Any] = {}
    maint_windows: list[dict[str, Any]] = []
    owners_list: list[dict[str, Any]] = []
    if db_path and os.path.exists(db_path):
        try:
            ms = MaintenanceStore(db_path)
            acks = ms.list_acks(pid)
            maint_windows = ms.list_windows(pid)
            owners_list = OwnerStore(db_path).list_owners()
        except Exception:  # noqa: BLE001
            pass

    by_group: dict[str, dict] = {}
    type_counts = {
        "http_ping": 0, "sitemap_audit": 0, "proxy_probe": 0,
        "api_request": 0, "api_async": 0, "browser_render": 0, "metric_ingest": 0,
    }
    for c in proj.get("checks", []):
        ct = c.get("type", "http_ping")
        if ct in type_counts:
            type_counts[ct] += 1
        grp = c.get("group") or "默认分组"
        st = by_group.setdefault(grp, {
            "group": grp, "total": 0, "active": 0,
            "healthy": 0, "failed": 0, "firing": 0, "_lats": [],
        })
        st["total"] += 1
        if not c.get("enabled", True):
            continue
        st["active"] += 1
        st["firing"] += len(alerts["active"].get(c["id"]) or [])
        rec = latest.get(c["id"])
        if rec:
            if rec["outcome"] in ("success", "reachable", "reachable_auth_required"):
                st["healthy"] += 1
            else:
                st["failed"] += 1
            if rec["latency_ms"] is not None:
                st["_lats"].append(float(rec["latency_ms"]))

    groups = []
    for st in by_group.values():
        lats = st.pop("_lats")
        st["avg_latency_ms"] = round(sum(lats) / len(lats), 1) if lats else None
        groups.append(st)

    return {
        "project": project_summary_view(proj, db_path, secrets_path),
        "groups": groups,
        "type_counts": type_counts,
        "latest": latest,
        "heartbeats": heartbeats,
        "watching": watching,
        "acks": acks,
        "maintenance_windows": maint_windows,
        "owners": owners_list,
        "alerts": alerts,
        "secrets": secmod.list_project_secrets_masked(proj, secrets_path),
        "vault_status": secmod.vault_encryption_status(secrets_path),
        "playwright_available": is_playwright_available(),
    }


def _host_ok(host_header: str | None) -> bool:
    if not host_header:
        return False
    h = host_header.strip()
    if h.startswith("["):
        h = h[1:h.find("]")] if "]" in h else h
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    return h.lower() in LOOPBACK


def _resolve_web_dist(web_dist_dir: str | None) -> str | None:
    if web_dist_dir is None:
        return None
    target = DEFAULT_WEB_DIST_DIR if web_dist_dir == "auto" else web_dist_dir
    if target and os.path.isfile(os.path.join(target, "index.html")):
        return os.path.abspath(target)
    return None


def _json_resp(status_code: int, obj: Any) -> JSONResponse:
    return JSONResponse(content=obj, status_code=status_code)


async def _read_json_body(request: Request, *, allow_empty: bool = False) -> tuple[Any, JSONResponse | None]:
    raw = await request.body()
    if len(raw) > MAX_BODY:
        return None, _json_resp(413, {"ok": False, "errors": ["请求体过大或长度非法"]})
    if allow_empty and len(raw) == 0:
        return {}, None
    ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ctype != "application/json":
        return None, _json_resp(415, {"ok": False, "errors": ["只接受 application/json"]})
    try:
        return json.loads(raw.decode("utf-8")), None
    except (UnicodeDecodeError, ValueError) as e:
        return None, _json_resp(400, {"ok": False, "errors": [f"不是合法 JSON：{e}"]})


def create_app(
    config_path: str,
    outbox_path: str,
    state_path: str,
    *,
    policy_path: str | None = None,
    db_path: str | None = None,
    projects_path: str | None = None,
    screenshot_dir: str | None = None,
    secrets_path: str | None = None,
    allow_non_loopback: bool = False,
    auth_required: bool | None = None,
    retention_days: int = 30,
    screenshot_days: int = 14,
    web_dist_dir: str | None = "auto",
) -> FastAPI:
    """构建 Universal Health Monitor FastAPI ASGI 应用。"""
    base_cfg_dir = os.path.dirname(os.path.abspath(config_path))
    base_var_dir = os.path.dirname(os.path.abspath(outbox_path))
    resolved_policy = policy_path or os.path.join(base_cfg_dir, "canary_policy.json")
    resolved_projects = projects_path or os.path.join(base_cfg_dir, "projects.json")
    resolved_secrets = secrets_path or os.path.join(os.path.dirname(os.path.abspath(resolved_projects)), "secrets.json")
    resolved_db = db_path or os.path.join(base_var_dir, "monitor.sqlite")
    resolved_shots = screenshot_dir or os.path.join(base_var_dir, "screenshots")
    effective_auth = bool(allow_non_loopback) if auth_required is None else bool(auth_required)
    resolved_dist = _resolve_web_dist(web_dist_dir)

    lock = threading.Lock()
    event_hub = _EventHub()
    auth_store = AuthStore(resolved_db)
    owner_store = OwnerStore(resolved_db)
    maint_store = MaintenanceStore(resolved_db)
    template_store = TemplateStore(resolved_db)
    voice_engine = VoiceAlertEngine(resolved_db)
    scheduler_ctrl = SchedulerController(
        projects_path=resolved_projects,
        db_path=resolved_db,
        outbox_path=outbox_path,
        screenshot_dir=resolved_shots,
        secrets_path=resolved_secrets,
        retention_days=retention_days,
        screenshot_days=screenshot_days,
        on_event=event_hub.publish,
    )

    app = FastAPI(
        title="Universal Health Monitor",
        version="1.5.0",
        description="通用多项目合成监控与 AI 预警平台 API",
    )
    app.state.scheduler_controller = scheduler_ctrl
    app.state.auth_store = auth_store
    app.state.event_hub = event_hub
    app.state.auth_required = effective_auth
    app.state.web_dist_dir = resolved_dist

    def _actor(request: Request) -> tuple[str, str]:
        u = getattr(request.state, "user", None)
        if isinstance(u, dict):
            return str(u.get("username") or "unknown"), str(u.get("role") or "viewer")
        return "local-admin", "admin"

    def _audit(request: Request, action: str, target: str = "", detail: dict[str, Any] | None = None) -> None:
        actor, role = _actor(request)
        try:
            auth_store.log_audit(actor, role, action, target, detail)
        except Exception:  # noqa: BLE001
            pass

    def _scheduler_view() -> dict:
        st = scheduler_ctrl.status()
        total_daily = 0.0
        paid_cnt = 0
        l1_cnt = 0
        free_l2_cnt = 0
        l3_cnt = 0
        try:
            store = projmod.load_store(resolved_projects)
            for p in store["projects"]:
                if not p.get("enabled", True):
                    continue
                est = projmod.estimate_project_cost(p)
                total_daily += float(est.get("daily_total", 0.0))
                for c in p.get("checks", []):
                    if not c.get("enabled", True):
                        continue
                    ct = c.get("type")
                    cost = float(c.get("estimated_cost", 0.0))
                    if ct in ("http_ping", "sitemap_audit"):
                        l1_cnt += 1
                    elif ct == "browser_render":
                        l3_cnt += 1
                    elif ct in ("api_request", "api_async", "proxy_probe"):
                        if cost > 0:
                            paid_cnt += 1
                        else:
                            free_l2_cnt += 1
        except Exception:  # noqa: BLE001
            pass
        st["total_daily_cost"] = round(total_daily, 4)
        st["paid_check_count"] = paid_cnt
        st["l1_check_count"] = l1_cnt
        st["free_l2_check_count"] = free_l2_cnt
        st["l3_check_count"] = l3_cnt
        st["playwright_available"] = is_playwright_available()
        return st

    _PUBLIC_API_PATHS = {
        "/api/health",
        "/api/auth/status",
        "/api/auth/bootstrap",
        "/api/auth/login",
        "/api/auth/logout",
    }

    @app.middleware("http")
    async def security_and_auth_middleware(request: Request, call_next):
        if not allow_non_loopback and not _host_ok(request.headers.get("host")):
            resp = _json_resp(403, {"ok": False, "errors": ["Host 头不是回环地址，拒绝"]})
            resp.headers["X-Content-Type-Options"] = "nosniff"
            resp.headers["X-Frame-Options"] = "DENY"
            resp.headers["Cache-Control"] = "no-store"
            return resp

        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = auth_store.verify_session_token(token) if token else None
        request.state.user = user

        path = request.url.path
        is_public_status = path.startswith("/api/public/status/") and request.method.upper() in ("GET", "HEAD")
        if effective_auth and path.startswith("/api/") and path not in _PUBLIC_API_PATHS and not is_public_status:
            if user is None:
                resp = _json_resp(401, {
                    "ok": False,
                    "auth_required": True,
                    "needs_bootstrap": not auth_store.has_users(),
                    "errors": ["未登录或登录已过期，请先登录"],
                })
                resp.headers["Cache-Control"] = "no-store"
                resp.headers["X-Content-Type-Options"] = "nosniff"
                resp.headers["X-Frame-Options"] = "DENY"
                return resp

            # 管理员专属只读与所有写操作门禁
            is_admin_only_path = path.startswith("/api/users") or path in ("/api/audit-logs", "/api/voice-audit")
            is_write = request.method.upper() not in ("GET", "HEAD", "OPTIONS")
            is_self_pwd = path == "/api/auth/password"
            if (is_admin_only_path or (is_write and not is_self_pwd)) and user.get("role") != "admin":
                resp = _json_resp(403, {
                    "ok": False,
                    "errors": ["当前账号为只读角色（viewer），无权执行修改或触发操作"],
                })
                resp.headers["Cache-Control"] = "no-store"
                resp.headers["X-Content-Type-Options"] = "nosniff"
                resp.headers["X-Frame-Options"] = "DENY"
                return resp

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if path.startswith("/api/") or path == "/":
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    def _set_session_cookie(resp: JSONResponse, token: str, request: Request) -> None:
        is_https = (
            request.url.scheme == "https"
            or (request.headers.get("x-forwarded-proto") or "").lower() == "https"
        )
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=SESSION_TTL_S,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )

    # ---------------- 健康检查 & 实时事件流 ----------------

    @app.get("/api/health")
    def api_health():
        return {"ok": True, "version": "1.0.0", "auth_required": effective_auth}

    @app.get("/api/events")
    async def api_events(request: Request):
        sub_q = event_hub.subscribe()

        async def _stream():
            try:
                init_payload = json.dumps({"type": "connected", "scheduler": _scheduler_view()}, ensure_ascii=False)
                yield f"data: {init_payload}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.to_thread(sub_q.get, True, 15.0)
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        continue
                    if ev.get("type") == "close":
                        break
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            finally:
                event_hub.unsubscribe(sub_q)

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---------------- 认证、用户管理与审计日志 ----------------

    @app.get("/api/auth/status")
    def api_auth_status(request: Request):
        u = getattr(request.state, "user", None)
        has_u = auth_store.has_users()
        return {
            "ok": True,
            "auth_required": effective_auth,
            "needs_bootstrap": not has_u,
            "authenticated": (u is not None) if effective_auth else True,
            "user": u if u is not None else (
                None if effective_auth else {"username": "local-admin", "display_name": "本机管理员", "role": "admin"}
            ),
        }

    @app.post("/api/auth/bootstrap")
    async def api_auth_bootstrap(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            u = auth_store.bootstrap_admin(
                body.get("username", ""),
                body.get("password", ""),
                body.get("display_name", ""),
            )
            authed = auth_store.authenticate(body.get("username", ""), body.get("password", ""))
        except AuthError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        tok = auth_store.issue_session_token(authed or u)
        auth_store.log_audit(u["username"], "admin", "auth.bootstrap", u["username"], {"role": "admin"})
        resp = _json_resp(201, {"ok": True, "user": u})
        _set_session_cookie(resp, tok, request)
        return resp

    @app.post("/api/auth/login")
    async def api_auth_login(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        uname = str(body.get("username") or "").strip()
        pwd = str(body.get("password") or "")
        u = auth_store.authenticate(uname, pwd)
        if not u:
            auth_store.log_audit(uname or "unknown", "anonymous", "auth.login_failed", uname)
            return _json_resp(401, {"ok": False, "errors": ["用户名或密码错误，或账号已禁用"]})
        tok = auth_store.issue_session_token(u)
        pub_u = {k: v for k, v in u.items() if k != "token_version"}
        auth_store.log_audit(pub_u["username"], pub_u["role"], "auth.login", pub_u["username"])
        resp = _json_resp(200, {"ok": True, "user": pub_u})
        _set_session_cookie(resp, tok, request)
        return resp

    @app.post("/api/auth/logout")
    def api_auth_logout(request: Request):
        u = getattr(request.state, "user", None)
        if isinstance(u, dict):
            auth_store.log_audit(u["username"], u["role"], "auth.logout", u["username"])
        resp = _json_resp(200, {"ok": True})
        resp.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return resp

    @app.post("/api/auth/password")
    async def api_auth_change_password(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        u = getattr(request.state, "user", None)
        if not isinstance(u, dict):
            return _json_resp(401, {"ok": False, "errors": ["当前未通过账号登录"]})
        try:
            updated = auth_store.change_own_password(
                u["username"],
                str(body.get("old_password") or ""),
                str(body.get("new_password") or ""),
            )
        except AuthError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        tok = auth_store.issue_session_token(updated)
        auth_store.log_audit(u["username"], u["role"], "auth.change_password", u["username"])
        pub_u = {k: v for k, v in updated.items() if k != "token_version"}
        resp = _json_resp(200, {"ok": True, "user": pub_u})
        _set_session_cookie(resp, tok, request)
        return resp

    @app.get("/api/users")
    def api_users_list():
        return {"ok": True, "users": auth_store.list_users()}

    @app.post("/api/users")
    async def api_users_create(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            u = auth_store.create_user(
                body.get("username", ""),
                body.get("password", ""),
                role=str(body.get("role", "viewer")),
                display_name=str(body.get("display_name", "")),
                enabled=bool(body.get("enabled", True)),
            )
        except AuthError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "user.create", u["username"], {"role": u["role"], "display_name": u["display_name"]})
        return _json_resp(201, {"ok": True, "user": u})

    @app.put("/api/users/{username}")
    async def api_users_update(username: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            u = auth_store.update_user(
                username,
                display_name=body.get("display_name") if "display_name" in body else None,
                role=body.get("role") if "role" in body else None,
                enabled=body.get("enabled") if "enabled" in body else None,
                password=body.get("password") if body.get("password") else None,
            )
        except AuthError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "user.update", username, body)
        return {"ok": True, "user": u}

    @app.delete("/api/users/{username}")
    def api_users_delete(username: str, request: Request):
        cur_u = getattr(request.state, "user", None)
        if isinstance(cur_u, dict) and cur_u.get("username") == username:
            return _json_resp(409, {"ok": False, "errors": ["不能删除当前登录账号本身"]})
        try:
            auth_store.delete_user(username)
        except AuthError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "user.delete", username)
        return {"ok": True}

    @app.get("/api/audit-logs")
    def api_audit_logs(limit: int = 100, offset: int = 0, actor: str | None = None, action: str | None = None):
        data = auth_store.list_audit_logs(limit=limit, offset=offset, actor=actor, action=action)
        return {"ok": True, **data}

    @app.post("/api/maintenance/cleanup")
    async def api_maintenance_cleanup(request: Request):
        body, err = await _read_json_body(request, allow_empty=True)
        if err is not None:
            return err
        r_days = int(body.get("retention_days", retention_days)) if isinstance(body, dict) else retention_days
        s_days = int(body.get("screenshot_days", screenshot_days)) if isinstance(body, dict) else screenshot_days
        stats = cleanup_expired_data(
            db_path=resolved_db,
            outbox_path=outbox_path,
            screenshot_dir=resolved_shots,
            retention_days=r_days,
            screenshot_days=s_days,
        )
        _audit(request, "maintenance.cleanup", "sqlite", stats)
        return {"ok": True, "stats": stats}

    # ---------------- 调度器与截图 ----------------

    @app.get("/api/screenshots/{pid}/{filename}")
    def api_screenshot(pid: str, filename: str):
        if not re.fullmatch(r"[A-Za-z0-9_.\-]+", pid) or not _SAFE_PNG_RE.match(filename):
            return _json_resp(400, {"ok": False, "errors": ["非法文件名"]})
        root_real = os.path.realpath(resolved_shots)
        target_real = os.path.realpath(os.path.join(root_real, pid, filename))
        if not target_real.startswith(root_real + os.sep) or not os.path.isfile(target_real):
            return _json_resp(404, {"ok": False, "errors": ["截图不存在"]})
        return FileResponse(target_real, media_type="image/png")

    @app.get("/api/scheduler")
    def api_scheduler_get():
        return {"ok": True, "scheduler": _scheduler_view()}

    @app.post("/api/scheduler/start")
    async def api_scheduler_start(request: Request):
        body, err = await _read_json_body(request, allow_empty=True)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        enable_paid = bool(body.get("enable_paid", False))
        enable_browser = bool(body.get("enable_browser", False))
        dry_run_notify = bool(body.get("dry_run_notify", False))
        try:
            tick_s = float(body.get("tick_seconds", 15.0))
        except (TypeError, ValueError):
            return _json_resp(400, {"ok": False, "errors": ["tick_seconds 必须是数字"]})
        sv = _scheduler_view()
        if enable_paid and sv["total_daily_cost"] > 0 and not body.get("confirm_paid"):
            return _json_resp(409, {
                "ok": False,
                "requires_confirmation": True,
                "total_daily_cost": sv["total_daily_cost"],
                "paid_check_count": sv["paid_check_count"],
                "errors": [
                    f"开启付费监控项（共 {sv['paid_check_count']} 项，预计合计日耗 {sv['total_daily_cost']} 积分，"
                    "受各项目每日上限熔断保护），请确认后传 confirm_paid=true"
                ],
            })
        started, _ = scheduler_ctrl.start(
            enable_paid=enable_paid,
            enable_browser=enable_browser,
            dry_run_notify=dry_run_notify,
            tick_seconds=tick_s,
        )
        new_sv = _scheduler_view()
        _audit(request, "scheduler.start", "global", {
            "enable_paid": enable_paid, "enable_browser": enable_browser,
            "dry_run_notify": dry_run_notify, "tick_seconds": tick_s,
        })
        event_hub.publish({"type": "scheduler_state", "scheduler": new_sv})
        return {"ok": True, "started": started, "scheduler": new_sv}

    @app.post("/api/scheduler/stop")
    def api_scheduler_stop(request: Request):
        scheduler_ctrl.stop(wait_timeout=2.0)
        new_sv = _scheduler_view()
        _audit(request, "scheduler.stop", "global")
        event_hub.publish({"type": "scheduler_state", "scheduler": new_sv})
        return {"ok": True, "scheduler": new_sv}

    # ---------------- 多项目 & 监控器 & 趋势 & 告警历史 ----------------

    @app.get("/api/projects")
    def api_projects_list():
        try:
            store = projmod.load_store(resolved_projects)
        except projmod.ProjectError as e:
            return _json_resp(500, {"ok": False, "errors": e.errors})
        return {
            "ok": True,
            "projects_path": resolved_projects,
            "updated_at": store.get("updated_at"),
            "playwright_available": is_playwright_available(),
            "scheduler": _scheduler_view(),
            "projects": [project_summary_view(p, resolved_db, resolved_secrets) for p in store["projects"]],
        }

    @app.post("/api/projects")
    async def api_projects_create(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        with lock:
            try:
                proj = projmod.create_project(body, resolved_projects)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "project.create", proj["id"], {"name": proj["name"]})
        return _json_resp(201, {"ok": True, "project": project_summary_view(proj, resolved_db, resolved_secrets)})

    @app.put("/api/projects/{pid}")
    async def api_projects_update(pid: str, request: Request):
        if not _ID_RE.match(pid):
            return _json_resp(404, {"ok": False, "errors": ["not found"]})
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        with lock:
            try:
                proj = projmod.update_project(pid, body, resolved_projects)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "project.update", pid, {"fields": list(body.keys()) if isinstance(body, dict) else []})
        return {"ok": True, "project": project_summary_view(proj, resolved_db, resolved_secrets)}

    @app.delete("/api/projects/{pid}")
    def api_projects_delete(pid: str, request: Request):
        if not _ID_RE.match(pid):
            return _json_resp(404, {"ok": False, "errors": ["not found"]})
        with lock:
            try:
                projmod.delete_project(pid, resolved_projects)
                secmod.purge_project_secrets(pid, resolved_secrets)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "project.delete", pid)
        return {"ok": True}

    @app.get("/api/projects/{pid}/overview")
    def api_project_overview(pid: str):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        return {
            "ok": True,
            **project_overview_view(proj, resolved_db, outbox_path, base_var_dir, resolved_secrets),
        }

    @app.get("/api/projects/{pid}/trends")
    def api_project_trends(pid: str, range: str = "24h", check_id: str | None = None):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        trends = metricsmod.compute_project_trends(
            resolved_db, pid, range_key=range, check_id=(check_id or None),
        )
        return {"ok": True, **trends}

    @app.get("/api/projects/{pid}/alerts/history")
    def api_project_alerts_history(
        pid: str,
        event: str | None = None,
        q: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        check_ids = {c["id"] for c in proj.get("checks", [])}
        hist = metricsmod.query_alerts_history(
            outbox_path,
            project_id=pid,
            check_ids=check_ids,
            event=event,
            q=q,
            limit=limit,
            offset=offset,
        )
        return {"ok": True, **hist}

    @app.post("/api/projects/{pid}/checks")
    async def api_checks_create(pid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        with lock:
            try:
                chk = projmod.upsert_check(pid, body, resolved_projects, create=True)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "check.create", f"{pid}/{chk['id']}", {"type": chk.get("type"), "name": chk.get("name")})
        return _json_resp(201, {"ok": True, "check": chk})

    @app.put("/api/projects/{pid}/checks/{cid}")
    async def api_checks_update(pid: str, cid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        data = dict(body)
        data["id"] = cid
        with lock:
            try:
                chk = projmod.upsert_check(pid, data, resolved_projects, create=False)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "check.update", f"{pid}/{cid}", {"enabled": chk.get("enabled"), "type": chk.get("type")})
        return {"ok": True, "check": chk}

    @app.delete("/api/projects/{pid}/checks/{cid}")
    def api_checks_delete(pid: str, cid: str, request: Request):
        with lock:
            try:
                projmod.delete_check(pid, cid, resolved_projects)
            except projmod.ProjectError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "check.delete", f"{pid}/{cid}")
        return {"ok": True}

    @app.post("/api/projects/{pid}/checks/{cid}/test")
    async def api_check_test(pid: str, cid: str, request: Request):
        body, err = await _read_json_body(request, allow_empty=True)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        chk = next((c for c in proj["checks"] if c["id"] == cid), None)
        if not chk:
            return _json_resp(404, {"ok": False, "errors": ["监控项不存在"]})
        if chk["type"] == "metric_ingest":
            return _json_resp(400, {"ok": False, "errors": ["metric_ingest 为被动接入项，请调用 /ingest"]})
        cost = float(chk.get("estimated_cost", 0.0))
        if cost > 0 and not body.get("confirm_cost"):
            return _json_resp(409, {
                "ok": False, "requires_confirmation": True,
                "estimated_cost": cost,
                "errors": [f"该监控项单次试跑预计消耗 {cost} 积分，请确认后传 confirm_cost=true"],
            })

        def _exec():
            led = SqliteLedger(resolved_db)
            try:
                guard = BudgetGuard(led.db)
                if cost > 0:
                    allowed, st = guard.can_spend(cost, float(proj.get("daily_budget_points", 0.0)), project_id=pid)
                    if not allowed:
                        return 402, {
                            "ok": False, "errors": ["已达该项目今日预算上限，拒绝付费试跑"],
                            "budget_today": st,
                        }
                eff_env = secmod.resolve_env_for_project(pid, resolved_secrets)
                res = run_generic_check(pid, chk, env_map=eff_env, screenshot_dir=resolved_shots)
                led.append(res)
                if res.estimated_cost > 0:
                    guard.record(res.estimated_cost, project_id=pid)
                ev = {}
                if res.evidence_json:
                    try:
                        ev = json.loads(res.evidence_json)
                    except ValueError:
                        ev = {}
                return 200, {
                    "ok": True,
                    "result": json.loads(res.to_json()),
                    "evidence": ev,
                    "budget_today": guard.status_today(float(proj.get("daily_budget_points", 0.0)), project_id=pid),
                }
            finally:
                led.close()

        code, payload = await asyncio.to_thread(_exec)
        _audit(request, "check.test", f"{pid}/{cid}", {"status_code": code, "outcome": (payload.get("result") or {}).get("outcome")})
        if code == 200:
            event_hub.publish({"type": "probe_tested", "project_id": pid, "check_id": cid})
        return _json_resp(code, payload)

    @app.get("/api/projects/{pid}/secrets")
    def api_secrets_list(pid: str):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        return {
            "ok": True,
            "project_id": proj["id"],
            "vault_status": secmod.vault_encryption_status(resolved_secrets),
            "secrets": secmod.list_project_secrets_masked(proj, resolved_secrets),
        }

    @app.put("/api/projects/{pid}/secrets")
    async def api_secrets_set(pid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        items = body.get("items") if isinstance(body.get("items"), list) else [body]
        names: list[str] = []
        with lock:
            try:
                for it in items:
                    if not isinstance(it, dict):
                        raise secmod.SecretStoreError(["每条密钥项必须是对象"])
                    secmod.set_project_secret(pid, it.get("name"), it.get("value"), resolved_secrets)
                    names.append(str(it.get("name") or ""))
            except secmod.SecretStoreError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
            clear_session_cache()
        _audit(request, "secret.set", pid, {"names": names})
        return {
            "ok": True,
            "project_id": pid,
            "vault_status": secmod.vault_encryption_status(resolved_secrets),
            "secrets": secmod.list_project_secrets_masked(proj, resolved_secrets),
        }

    @app.delete("/api/projects/{pid}/secrets/{var_name}")
    def api_secrets_delete(pid: str, var_name: str, request: Request):
        if not _VAR_RE.match(var_name):
            return _json_resp(404, {"ok": False, "errors": ["not found"]})
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        with lock:
            try:
                secmod.delete_project_secret(pid, var_name, resolved_secrets)
            except secmod.SecretStoreError as e:
                return _json_resp(400, {"ok": False, "errors": e.errors})
            clear_session_cache()
        _audit(request, "secret.delete", f"{pid}/{var_name}")
        return {
            "ok": True,
            "project_id": pid,
            "vault_status": secmod.vault_encryption_status(resolved_secrets),
            "secrets": secmod.list_project_secrets_masked(proj, resolved_secrets),
        }

    @app.post("/api/projects/{pid}/notify/test")
    async def api_notify_test(pid: str, request: Request):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        eff_env = secmod.resolve_env_for_project(pid, resolved_secrets)
        res = await asyncio.to_thread(
            send_test_notification,
            proj["name"],
            prefix=proj.get("notify_env_prefix", "DATAIFY_ALERT_"),
            env_map=eff_env,
        )
        _audit(request, "notify.test", pid, {"ok": res.get("ok"), "channel": res.get("channel")})
        return _json_resp(200 if res["ok"] else 400, res)

    @app.post("/api/projects/{pid}/ingest")
    async def api_project_ingest(pid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        items = (
            body if isinstance(body, list)
            else (body.get("items") if isinstance(body, dict) and isinstance(body.get("items"), list) else [body])
        )
        dry_run = bool(isinstance(body, dict) and body.get("dry_run_notify"))

        def _do_ingest():
            led = SqliteLedger(resolved_db)
            try:
                recs = ingest_project_metrics(pid, items, led, clock=SystemClock())
                emitted, rep, nst = evaluate_project(
                    proj, led, outbox_path, base_var_dir,
                    dry_run_notify=dry_run,
                    secrets_path=resolved_secrets,
                )
                return {
                    "ok": True,
                    "ingested_records": len(recs),
                    "alerts_emitted": len(emitted),
                    "notify_status": nst,
                    "triage": rep.to_dict() if rep else None,
                }
            finally:
                led.close()

        result = await asyncio.to_thread(_do_ingest)
        event_hub.publish({"type": "metrics_ingested", "project_id": pid})
        return result

    # ---------------- Stage 2: 负责人、维护窗口/Ack、模板库、批量操作与脱敏公开状态页 ----------------

    @app.get("/api/public/status/{pid}")
    def api_public_status(pid: str):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj or not proj.get("public_status_enabled", False):
            return _json_resp(404, {"ok": False, "errors": ["公开状态页未启用或项目不存在"]})
        return build_public_status(proj, resolved_db, base_var_dir)

    @app.get("/api/owners")
    def api_owners_list():
        return {"ok": True, "owners": owner_store.list_owners()}

    @app.post("/api/owners")
    async def api_owners_create(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            owner = owner_store.upsert_owner(
                str(body.get("id") or ""),
                display_name=str(body.get("display_name") or ""),
                dingtalk_user_id=str(body.get("dingtalk_user_id") or ""),
                phone_masked=str(body.get("phone_masked") or ""),
                phone_env_var=str(body.get("phone_env_var") or ""),
                enabled=bool(body.get("enabled", True)),
                notes=str(body.get("notes") or ""),
            )
        except OwnerError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "owner.upsert", owner["id"], {"display_name": owner["display_name"]})
        return _json_resp(201, {"ok": True, "owner": owner})

    @app.put("/api/owners/{oid}")
    async def api_owners_update(oid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            owner = owner_store.upsert_owner(
                oid,
                display_name=str(body.get("display_name") or ""),
                dingtalk_user_id=str(body.get("dingtalk_user_id") or ""),
                phone_masked=str(body.get("phone_masked") or ""),
                phone_env_var=str(body.get("phone_env_var") or ""),
                enabled=bool(body.get("enabled", True)),
                notes=str(body.get("notes") or ""),
            )
        except OwnerError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "owner.update", oid, {"enabled": owner["enabled"]})
        return {"ok": True, "owner": owner}

    @app.delete("/api/owners/{oid}")
    def api_owners_delete(oid: str, request: Request):
        ok = owner_store.delete_owner(oid)
        if not ok:
            return _json_resp(404, {"ok": False, "errors": ["负责人不存在"]})
        _audit(request, "owner.delete", oid)
        return {"ok": True}

    @app.get("/api/projects/{pid}/maintenance")
    def api_maint_list(pid: str, active_only: bool = False):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        return {"ok": True, "windows": maint_store.list_windows(pid, active_only=active_only)}

    @app.post("/api/projects/{pid}/maintenance")
    async def api_maint_create(pid: str, request: Request):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        actor, _ = _actor(request)
        now = time.time()
        try:
            starts_at = float(body["starts_at"]) if body.get("starts_at") is not None else now
            if body.get("ends_at") is not None:
                ends_at = float(body["ends_at"])
            else:
                dur_min = max(1, int(body.get("duration_minutes", 60)))
                ends_at = starts_at + dur_min * 60
            win = maint_store.create_window(
                pid,
                starts_at=starts_at,
                ends_at=ends_at,
                group_name=str(body.get("group_name") or ""),
                check_id=str(body.get("check_id") or ""),
                reason=str(body.get("reason") or ""),
                created_by=actor,
            )
        except (MaintenanceError, ValueError, TypeError) as exc:
            msg = exc.message if isinstance(exc, MaintenanceError) else f"参数非法：{exc}"
            return _json_resp(400, {"ok": False, "errors": [msg]})
        _audit(request, "maintenance.create", f"{pid}#{win['id']}", {"reason": win["reason"]})
        return _json_resp(201, {"ok": True, "window": win})

    @app.put("/api/projects/{pid}/maintenance/{wid}")
    async def api_maint_toggle(pid: str, wid: int, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        win = maint_store.toggle_window(wid, bool(isinstance(body, dict) and body.get("enabled", True)))
        if not win:
            return _json_resp(404, {"ok": False, "errors": ["维护窗口不存在"]})
        _audit(request, "maintenance.toggle", f"{pid}#{wid}", {"enabled": win["enabled"]})
        return {"ok": True, "window": win}

    @app.delete("/api/projects/{pid}/maintenance/{wid}")
    def api_maint_delete(pid: str, wid: int, request: Request):
        if not maint_store.delete_window(wid):
            return _json_resp(404, {"ok": False, "errors": ["维护窗口不存在"]})
        _audit(request, "maintenance.delete", f"{pid}#{wid}")
        return {"ok": True}

    @app.post("/api/projects/{pid}/alerts/ack")
    async def api_alert_ack(pid: str, request: Request):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict) or not body.get("check_id") or not body.get("rule"):
            return _json_resp(400, {"ok": False, "errors": ["必须提供 check_id 与 rule"]})
        actor, _ = _actor(request)
        ack = maint_store.ack_alert(
            pid,
            str(body["check_id"]),
            str(body["rule"]),
            acked_by=actor,
            note=str(body.get("note") or ""),
        )
        _audit(request, "alert.ack", f"{pid}/{ack['check_id']}", {"rule": ack["rule"], "note": ack["note"]})
        return {"ok": True, "ack": ack}

    @app.delete("/api/projects/{pid}/alerts/ack")
    async def api_alert_unack(pid: str, check_id: str, rule: str, request: Request):
        maint_store.unack_alert(pid, check_id, rule)
        _audit(request, "alert.unack", f"{pid}/{check_id}", {"rule": rule})
        return {"ok": True}

    @app.get("/api/templates")
    def api_templates_list():
        return {"ok": True, "templates": template_store.list_templates()}

    @app.post("/api/templates")
    async def api_templates_upsert(request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        try:
            tpl = template_store.upsert_template(
                str(body.get("id") or ""),
                name=str(body.get("name") or ""),
                template=body.get("template") if isinstance(body.get("template"), dict) else {},
                description=str(body.get("description") or ""),
                category=str(body.get("category") or "自定义"),
            )
        except TemplateError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "template.upsert", tpl.get("id", ""))
        return _json_resp(201, {"ok": True, "template": tpl})

    @app.delete("/api/templates/{tid}")
    def api_templates_delete(tid: str, request: Request):
        try:
            ok = template_store.delete_template(tid)
        except TemplateError as exc:
            return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        if not ok:
            return _json_resp(404, {"ok": False, "errors": ["模板不存在"]})
        _audit(request, "template.delete", tid)
        return {"ok": True}

    @app.post("/api/projects/{pid}/templates/{tid}/instantiate")
    async def api_template_instantiate(pid: str, tid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        with lock:
            try:
                chk = template_store.instantiate_into_project(
                    tid,
                    pid,
                    check_id=str(body.get("id") or ""),
                    name=str(body.get("name") or ""),
                    overrides=body.get("overrides") if isinstance(body.get("overrides"), dict) else None,
                    projects_path=resolved_projects,
                )
            except TemplateError as exc:
                return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "template.instantiate", f"{pid}/{chk['id']}", {"template_id": tid})
        return _json_resp(201, {"ok": True, "check": chk})

    @app.post("/api/projects/{pid}/checks/bulk")
    async def api_checks_bulk(pid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        with lock:
            try:
                res = bulk_mutate_checks(
                    pid,
                    body.get("check_ids") or [],
                    str(body.get("action") or ""),
                    value=body.get("value"),
                    projects_path=resolved_projects,
                )
            except TemplateError as exc:
                return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "check.bulk", pid, {"action": res["action"], "affected": res["affected"]})
        return {"ok": True, **res}

    @app.get("/api/projects/{pid}/checks/export")
    def api_checks_export(pid: str):
        proj = projmod.get_project(pid, resolved_projects)
        if not proj:
            return _json_resp(404, {"ok": False, "errors": ["项目不存在"]})
        return {"ok": True, "bundle": export_project_checks_bundle(proj)}

    @app.post("/api/projects/{pid}/checks/import")
    async def api_checks_import(pid: str, request: Request):
        body, err = await _read_json_body(request)
        if err is not None:
            return err
        if not isinstance(body, dict):
            return _json_resp(400, {"ok": False, "errors": ["请求体必须是 JSON 对象"]})
        checks_list = body.get("checks")
        if checks_list is None and isinstance(body.get("bundle"), dict):
            checks_list = body["bundle"].get("checks")
        with lock:
            try:
                res = import_project_checks_bundle(
                    pid,
                    checks_list or [],
                    projects_path=resolved_projects,
                    default_disabled=bool(body.get("default_disabled", False)),
                    overwrite=bool(body.get("overwrite", False)),
                )
            except TemplateError as exc:
                return _json_resp(exc.status_code, {"ok": False, "errors": [exc.message]})
        _audit(request, "check.import", pid, res)
        return {"ok": True, **res}

    @app.get("/api/voice-audit")
    def api_voice_audit(limit: int = 50):
        return {"ok": True, "items": voice_engine.list_audit(limit=limit)}

    # ---------------- v0.1 / v0.2 既有兼容接口 ----------------

    @app.get("/api/policy")
    def api_policy_get():
        try:
            pol = polmod.load_policy(resolved_policy)
        except polmod.PolicyError as e:
            return _json_resp(500, {"ok": False, "errors": e.errors})
        return {"ok": True, **policy_view(pol, resolved_db)}

    @app.post("/api/policy")
    async def api_policy_post(request: Request):
        patch, err = await _read_json_body(request)
        if err is not None:
            return err
        with lock:
            try:
                pol = polmod.update_policy(patch, resolved_policy)
            except polmod.PolicyError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "policy.update", "legacy")
        return {"ok": True, **policy_view(pol, resolved_db)}

    @app.get("/api/config")
    def api_config_get():
        try:
            cfg = cfgmod.load(config_path)
        except cfgmod.ConfigError as e:
            return _json_resp(500, {"ok": False, "errors": e.errors})
        return {"ok": True, **config_view(cfg)}

    @app.post("/api/config")
    async def api_config_post(request: Request):
        patch, err = await _read_json_body(request)
        if err is not None:
            return err
        with lock:
            try:
                cfg = cfgmod.update(patch, config_path)
            except cfgmod.ConfigError as e:
                return _json_resp(400, {"ok": False, "rejected": True, "errors": e.errors})
        _audit(request, "config.update", "legacy")
        return {"ok": True, **config_view(cfg)}

    @app.get("/api/alerts")
    def api_alerts_get():
        try:
            cfg = cfgmod.load(config_path)
        except cfgmod.ConfigError as e:
            return _json_resp(500, {"ok": False, "errors": e.errors})
        ids = {c.id for c in cfg.checks}
        return {"ok": True, **recent_alerts(outbox_path, state_path, ids)}

    @app.get("/api/overview")
    def api_overview_get():
        try:
            cfg = cfgmod.load(config_path)
        except cfgmod.ConfigError as e:
            return _json_resp(500, {"ok": False, "errors": e.errors})
        return {"ok": True, **overview_view(cfg, resolved_db, state_path)}

    # ---------------- 前端静态资源托管 & SPA 回退 ----------------

    @app.get("/", include_in_schema=False)
    def serve_root():
        if resolved_dist:
            return FileResponse(os.path.join(resolved_dist, "index.html"), media_type="text/html; charset=utf-8")
        return HTMLResponse(PAGE_HTML)

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_or_404(full_path: str):
        if full_path.startswith("api/"):
            return _json_resp(404, {"ok": False, "errors": ["not found"]})
        if resolved_dist:
            root_real = os.path.realpath(resolved_dist)
            cand = os.path.realpath(os.path.join(root_real, full_path))
            if cand.startswith(root_real + os.sep) and os.path.isfile(cand):
                resp = FileResponse(cand)
                if full_path.startswith("assets/"):
                    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
                return resp
            return FileResponse(os.path.join(resolved_dist, "index.html"), media_type="text/html; charset=utf-8")
        return _json_resp(404, {"ok": False, "errors": ["not found"]})

    return app


class _UvicornCompatServer:
    """兼容标准库 HTTPServer 生命周期（server_address / serve_forever / shutdown / server_close）的 Uvicorn 包装器。"""

    def __init__(self, app: FastAPI, sock: socket.socket, host: str, port: int):
        self.app = app
        self._sock = sock
        self.server_address = (host, port)
        self.scheduler_controller = app.state.scheduler_controller
        self._config = uvicorn.Config(
            app=app,
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
            ws="none",
        )
        self._server = uvicorn.Server(self._config)
        # 允许在子线程（如 pytest fixture）中启动而不抢占信号处理
        self._server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        self._stopped = threading.Event()
        self._started = False

    def serve_forever(self) -> None:
        self._started = True
        try:
            self._server.run(sockets=[self._sock])
        finally:
            self._stopped.set()

    def shutdown(self) -> None:
        self._server.should_exit = True
        if self._started:
            self._stopped.wait(timeout=3.0)

    def server_close(self) -> None:
        try:
            self.app.state.scheduler_controller.stop(wait_timeout=1.5)
        finally:
            try:
                self.app.state.event_hub.close()
            finally:
                try:
                    self._sock.close()
                except OSError:
                    pass


def _bind_socket(host: str, port: int) -> tuple[socket.socket, str, int]:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, int(port)))
        sock.listen(128)
        addr = sock.getsockname()
        return sock, str(addr[0]), int(addr[1])
    except BaseException:
        sock.close()
        raise


def make_server(
    host: str,
    port: int,
    config_path: str,
    outbox_path: str,
    state_path: str,
    *,
    policy_path: str | None = None,
    db_path: str | None = None,
    projects_path: str | None = None,
    screenshot_dir: str | None = None,
    secrets_path: str | None = None,
    allow_non_loopback: bool = False,
    auth_required: bool | None = None,
    retention_days: int = 30,
    screenshot_days: int = 14,
    web_dist_dir: str | None = "auto",
) -> _UvicornCompatServer:
    if not allow_non_loopback and host not in LOOPBACK:
        raise ValueError(f"只允许绑回环地址 {sorted(LOOPBACK)}；部署位置与访问入口未拍，本刀不定")
    app = create_app(
        config_path,
        outbox_path,
        state_path,
        policy_path=policy_path,
        db_path=db_path,
        projects_path=projects_path,
        screenshot_dir=screenshot_dir,
        secrets_path=secrets_path,
        allow_non_loopback=allow_non_loopback,
        auth_required=auth_required,
        retention_days=retention_days,
        screenshot_days=screenshot_days,
        web_dist_dir=web_dist_dir,
    )
    sock, bound_host, bound_port = _bind_socket(host, port)
    return _UvicornCompatServer(app, sock, bound_host, bound_port)


def serve(
    host: str,
    port: int,
    config_path: str,
    outbox_path: str,
    state_path: str,
    *,
    policy_path: str | None = None,
    db_path: str | None = None,
    projects_path: str | None = None,
    screenshot_dir: str | None = None,
    allow_non_loopback: bool = False,
    auth_required: bool | None = None,
    retention_days: int = 30,
    screenshot_days: int = 14,
) -> int:
    try:
        srv = make_server(
            host, port, config_path, outbox_path, state_path,
            policy_path=policy_path, db_path=db_path,
            projects_path=projects_path, screenshot_dir=screenshot_dir,
            allow_non_loopback=allow_non_loopback,
            auth_required=auth_required,
            retention_days=retention_days,
            screenshot_days=screenshot_days,
        )
    except (ValueError, OSError) as e:
        print(f"ui 启动失败：{e}", file=sys.stderr)
        return 2
    h, p = srv.server_address[:2]
    ui_mode = "React SPA (web/dist)" if srv.app.state.web_dist_dir else "Legacy Inline UI"
    auth_mode = "已开启（RBAC 登录鉴权）" if srv.app.state.auth_required else "本机免登录模式（可加 --auth-required 开启）"
    print(f"Universal Health Monitor v1.0 (FastAPI + Uvicorn)：http://{'[' + h + ']' if ':' in h else h}:{p}/  （Ctrl-C 退出）")
    print(f"前端模式：{ui_mode} | 登录鉴权：{auth_mode} | OpenAPI：/docs")
    print(f"多项目配置：{projects_path or '(默认同目录 projects.json)'}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0
