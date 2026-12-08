"""通用监控模板库、批量操作与脱敏 JSON 导入导出（SQLite WAL）。"""

from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
import threading
import time
from typing import Any

from . import projects as projmod

TPL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{1,47}$")

_TEMPLATES_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor_templates (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '通用',
    check_type TEXT NOT NULL,
    template_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
"""

BUILTIN_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "builtin.http_ping_tls",
        "name": "HTTPS 站点探活 + 证书到期预警",
        "description": "每 2 分钟检查状态码 [200,399]，HTTPS 证书剩余 < 14 天提前预警",
        "category": "L1 基础可用性",
        "check_type": "http_ping",
        "builtin": True,
        "template": {
            "group": "官网与门面",
            "type": "http_ping",
            "interval_s": 120,
            "estimated_cost": 0.0,
            "config": {
                "url": "https://example.com/",
                "method": "GET",
                "expected_status": [200, 399],
                "timeout_s": 15,
                "retries": 1,
                "check_tls_days": 14,
            },
        },
    },
    {
        "id": "builtin.sitemap_audit",
        "name": "全站 Sitemap / llms.txt 死链巡检",
        "description": "并发扫描 sitemap.xml 或 llms.txt 下全部 URL，精准捕获 404/5xx 死链",
        "category": "L1 基础可用性",
        "check_type": "sitemap_audit",
        "builtin": True,
        "template": {
            "group": "全站巡检",
            "type": "sitemap_audit",
            "interval_s": 1800,
            "estimated_cost": 0.0,
            "config": {
                "index_url": "https://example.com/sitemap.xml",
                "format": "auto",
                "concurrency": 8,
                "timeout_s": 12,
                "max_urls": 1000,
                "max_dead_links": 0,
            },
        },
    },
    {
        "id": "builtin.proxy_batch_20x5",
        "name": "代理池批量采样成功率（20×5 @ 80% + 观察态防抖）",
        "description": "单轮并发采样 20 次（并发 5），成功率 < 80% 首轮进 watching 观察态，连续 2 轮不达标才告警",
        "category": "L2 代理与网络",
        "check_type": "proxy_probe",
        "builtin": True,
        "template": {
            "group": "代理数据面",
            "type": "proxy_probe",
            "interval_s": 300,
            "estimated_cost": 0.0,
            "repeat_mode": "interval",
            "repeat_interval_s": 1800,
            "config": {
                "proxy_url": "{{ENV:MY_PROXY_ENDPOINT}}",
                "target_url": "https://ipinfo.dataify.cc",
                "timeout_s": 20,
                "expected_status": [200, 299],
                "retries": 0,
                "batch_count": 20,
                "batch_concurrency": 5,
                "min_success_rate_pct": 80,
                "confirm_rounds": 2,
            },
        },
    },
    {
        "id": "builtin.api_sync_jsonpath",
        "name": "同步 REST API（Bearer 鉴权 + JSONPath 断言）",
        "description": "带密钥库 Token 注入，校验业务码与非空结果集",
        "category": "L2 业务 API",
        "check_type": "api_request",
        "builtin": True,
        "template": {
            "group": "核心 API",
            "type": "api_request",
            "interval_s": 300,
            "estimated_cost": 0.0,
            "config": {
                "url": "https://api.example.com/v1/health",
                "method": "POST",
                "headers": {"Authorization": "Bearer {{ENV:MY_API_TOKEN}}"},
                "body": {},
                "timeout_s": 20,
                "assertions": {
                    "biz_code_path": "$.code",
                    "biz_code_expect": [200, 0],
                    "non_empty_path": "$.data",
                },
            },
        },
    },
    {
        "id": "builtin.api_async_task",
        "name": "两步异步任务（提交→跨重启续查→失败重试链）",
        "description": "提交获得 task_id 自动落盘防重复提交，支持最多 1 次失败重试链",
        "category": "L2 业务 API",
        "check_type": "api_async",
        "builtin": True,
        "template": {
            "group": "异步采集",
            "type": "api_async",
            "interval_s": 3600,
            "estimated_cost": 0.01,
            "async_retry_count": 1,
            "config": {
                "submit": {
                    "url": "https://api.example.com/v1/tasks",
                    "method": "POST",
                    "headers": {"Authorization": "Bearer {{ENV:MY_API_TOKEN}}"},
                    "body": {},
                    "task_id_path": "$.data.task_id",
                    "timeout_s": 30,
                },
                "poll": {
                    "url": "https://api.example.com/v1/tasks/status",
                    "method": "POST",
                    "headers": {"Authorization": "Bearer {{ENV:MY_API_TOKEN}}"},
                    "body_template": {"task_id": "{{task_id}}"},
                    "status_path": "$.data.status",
                    "success_values": ["Ready", "Success", "completed"],
                    "fail_values": ["Failed", "Error"],
                    "poll_interval_s": 5,
                    "poll_timeout_s": 180,
                },
            },
        },
    },
    {
        "id": "builtin.browser_l3",
        "name": "L3 Playwright 真实渲染（防白屏/JS 报错/裂图截屏）",
        "description": "检查页面可见文本长度、Console/Page Error 与静态资源 4xx/5xx，失败自动截屏",
        "category": "L3 前端体验",
        "check_type": "browser_render",
        "builtin": True,
        "template": {
            "group": "前端渲染",
            "type": "browser_render",
            "interval_s": 600,
            "estimated_cost": 0.0,
            "config": {
                "url": "https://example.com/",
                "wait_selector": "body",
                "min_text_len": 50,
                "timeout_ms": 25000,
                "max_console_errors": 0,
                "max_broken_images": 0,
                "capture_screenshot_on_fail": True,
            },
        },
    },
]


class TemplateError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class TemplateStore:
    """线程安全的通用监控模板库。"""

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
        return db

    def _init_db(self) -> None:
        with self._lock:
            db = self._connect()
            try:
                db.executescript(_TEMPLATES_SCHEMA)
                db.commit()
            finally:
                db.close()

    def list_templates(self) -> list[dict[str, Any]]:
        custom: list[dict[str, Any]] = []
        with self._lock:
            db = self._connect()
            try:
                rows = db.execute("SELECT * FROM monitor_templates ORDER BY updated_at DESC, id ASC").fetchall()
                for r in rows:
                    try:
                        tpl = json.loads(r["template_json"])
                    except ValueError:
                        tpl = {}
                    custom.append({
                        "id": r["id"],
                        "name": r["name"],
                        "description": r["description"],
                        "category": r["category"],
                        "check_type": r["check_type"],
                        "builtin": False,
                        "template": tpl,
                        "created_at": float(r["created_at"]),
                        "updated_at": float(r["updated_at"]),
                    })
            finally:
                db.close()
        return [copy.deepcopy(t) for t in BUILTIN_TEMPLATES] + custom

    def get_template(self, tpl_id: str) -> dict[str, Any] | None:
        for b in BUILTIN_TEMPLATES:
            if b["id"] == tpl_id:
                return copy.deepcopy(b)
        with self._lock:
            db = self._connect()
            try:
                r = db.execute("SELECT * FROM monitor_templates WHERE id=?", (tpl_id,)).fetchone()
                if not r:
                    return None
                return {
                    "id": r["id"],
                    "name": r["name"],
                    "description": r["description"],
                    "category": r["category"],
                    "check_type": r["check_type"],
                    "builtin": False,
                    "template": json.loads(r["template_json"]),
                    "created_at": float(r["created_at"]),
                    "updated_at": float(r["updated_at"]),
                }
            finally:
                db.close()

    def upsert_template(
        self,
        tpl_id: str,
        *,
        name: str,
        template: dict[str, Any],
        description: str = "",
        category: str = "自定义",
    ) -> dict[str, Any]:
        tid = (tpl_id or "").strip().lower()
        if not TPL_ID_RE.match(tid) or tid.startswith("builtin."):
            raise TemplateError("模板 ID 须为 2-48 位小写标识且不能以 builtin. 开头")
        if not (name or "").strip():
            raise TemplateError("模板名称不能为空")
        if not isinstance(template, dict) or template.get("type") not in projmod.CHECK_TYPES:
            raise TemplateError("模板必须包含合法的 type 字段")
        # 复用明文凭据安全校验，防止模板落盘硬编码 Token
        dummy = {"id": "tpl.check", "name": name.strip(), **template}
        errs = projmod.validate_check(dummy, "template")
        if errs:
            raise TemplateError("; ".join(errs))

        now = time.time()
        with self._lock:
            db = self._connect()
            try:
                ex = db.execute("SELECT created_at FROM monitor_templates WHERE id=?", (tid,)).fetchone()
                created_at = float(ex["created_at"]) if ex else now
                db.execute(
                    "INSERT INTO monitor_templates(id, name, description, category, check_type, template_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, description=excluded.description, "
                    "category=excluded.category, check_type=excluded.check_type, "
                    "template_json=excluded.template_json, updated_at=excluded.updated_at",
                    (tid, name.strip()[:80], (description or "").strip()[:240],
                     (category or "自定义").strip()[:40], str(template["type"]),
                     json.dumps(template, ensure_ascii=False), created_at, now),
                )
                db.commit()
            finally:
                db.close()
        return self.get_template(tid) or {}

    def delete_template(self, tpl_id: str) -> bool:
        if tpl_id.startswith("builtin."):
            raise TemplateError("内置模板不可删除", status_code=400)
        with self._lock:
            db = self._connect()
            try:
                cur = db.execute("DELETE FROM monitor_templates WHERE id=?", (tpl_id,))
                db.commit()
                return bool(cur.rowcount)
            finally:
                db.close()

    def instantiate_into_project(
        self,
        tpl_id: str,
        project_id: str,
        *,
        check_id: str,
        name: str,
        overrides: dict[str, Any] | None = None,
        projects_path: str | None = None,
    ) -> dict[str, Any]:
        tpl = self.get_template(tpl_id)
        if not tpl:
            raise TemplateError(f"模板不存在：{tpl_id}", status_code=404)
        base = copy.deepcopy(tpl["template"])
        base["id"] = check_id
        base["name"] = name
        if isinstance(overrides, dict):
            for k, v in overrides.items():
                if k == "config" and isinstance(v, dict) and isinstance(base.get("config"), dict):
                    base["config"].update(v)
                else:
                    base[k] = v
        try:
            return projmod.upsert_check(project_id, base, projects_path, create=True)
        except projmod.ProjectError as exc:
            raise TemplateError("; ".join(exc.errors), status_code=400)


def bulk_mutate_checks(
    project_id: str,
    check_ids: list[str],
    action: str,
    *,
    value: Any = None,
    projects_path: str | None = None,
) -> dict[str, Any]:
    """对选中监控器执行批量启停、批量改周期、批量绑负责人、批量设重复策略或批量删除。"""
    if not isinstance(check_ids, list) or not check_ids:
        raise TemplateError("请至少选择一个监控器")
    target_set = {str(x) for x in check_ids if str(x).strip()}
    store = projmod.load_store(projects_path)
    proj = next((p for p in store["projects"] if p["id"] == project_id), None)
    if proj is None:
        raise TemplateError(f"项目不存在：{project_id}", status_code=404)

    affected = 0
    if action == "delete":
        before = len(proj["checks"])
        proj["checks"] = [c for c in proj["checks"] if c["id"] not in target_set]
        affected = before - len(proj["checks"])
    else:
        for chk in proj["checks"]:
            if chk["id"] not in target_set:
                continue
            if action == "enable":
                chk["enabled"] = True
            elif action == "disable":
                chk["enabled"] = False
            elif action == "set_interval":
                iv = int(value)
                if iv < 10 or iv > 86400:
                    raise TemplateError("巡检周期必须在 [10, 86400] 秒之间")
                chk["interval_s"] = iv
            elif action == "set_owner":
                chk["owner_id"] = str(value or "").strip()
            elif action == "set_repeat_mode":
                rm = str(value or "off")
                if rm not in ("off", "each_run", "interval"):
                    raise TemplateError("repeat_mode 必须是 off / each_run / interval")
                chk["repeat_mode"] = rm
            else:
                raise TemplateError(f"不支持的批量动作：{action}")
            affected += 1

    try:
        projmod.save_store(store, projects_path)
    except projmod.ProjectError as exc:
        raise TemplateError("; ".join(exc.errors), status_code=400)
    return {"affected": affected, "action": action}


def export_project_checks_bundle(project: dict[str, Any]) -> dict[str, Any]:
    """导出项目监控器脱敏便携 JSON 包（不含任何密钥与运行态数据）。"""
    return {
        "schema": "uhm.checks.bundle.v1",
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source_project_id": project["id"],
        "source_project_name": project["name"],
        "checks": copy.deepcopy(project.get("checks", [])),
    }


def import_project_checks_bundle(
    project_id: str,
    checks_list: list[dict[str, Any]],
    *,
    projects_path: str | None = None,
    default_disabled: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """导入监控器 JSON 列表（自动走全量明文凭据与合法性安全校验）。"""
    if not isinstance(checks_list, list) or not checks_list:
        raise TemplateError("导入数据必须是非空 checks 数组")
    store = projmod.load_store(projects_path)
    proj = next((p for p in store["projects"] if p["id"] == project_id), None)
    if proj is None:
        raise TemplateError(f"项目不存在：{project_id}", status_code=404)

    by_id = {c["id"]: idx for idx, c in enumerate(proj["checks"])}
    created = 0
    updated = 0
    skipped = 0
    errs: list[str] = []

    for idx, raw in enumerate(checks_list):
        if not isinstance(raw, dict):
            errs.append(f"checks[{idx}]: 必须是对象")
            continue
        item = copy.deepcopy(raw)
        if default_disabled:
            item["enabled"] = False
        e = projmod.validate_check(item, f"import[{idx}]")
        if e:
            errs.extend(e)
            continue
        cid = item["id"]
        if cid in by_id:
            if overwrite:
                proj["checks"][by_id[cid]] = item
                updated += 1
            else:
                skipped += 1
        else:
            by_id[cid] = len(proj["checks"])
            proj["checks"].append(item)
            created += 1

    if errs:
        raise TemplateError("; ".join(errs[:10]), status_code=400)

    try:
        projmod.save_store(store, projects_path)
    except projmod.ProjectError as exc:
        raise TemplateError("; ".join(exc.errors), status_code=400)
    return {"created": created, "updated": updated, "skipped": skipped}
