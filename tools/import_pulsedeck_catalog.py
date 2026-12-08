"""离线只读迁移工具：将 PulseDeck 工具目录与技术负责人映射转换为 Universal Health Monitor 导入包。

安全与成本保障：
1. 对 PulseDeck 源目录严格只读，绝不连接旧库、绝不修改任何旧文件；
2. 所有导出的监控项默认 `enabled: false`（禁止导入即自动扣费），须人工审阅成本核算后分批启用；
3. 异步采集 `spider_parameters` 强制裁剪为单条（长度=1），满足防失控扣费护栏；
4. 全量凭据仅使用 `{{ENV:...}}` 占位符，每条生成项均通过 `projects.validate_check` 硬校验；
5. 输出标准 `uhm.checks.bundle.v1` 导入包（可直接在前端「监控器管理 -> 导入」一键导入）
   以及完整分批日耗核算与技术负责人清单。

用法示例：
  python tools/import_pulsedeck_catalog.py \\
    --source-dir E:/develope/codex/Monitoring_platform/doc/dataify-direct-api \\
    --owners-csv E:/develope/codex/Monitoring_platform/docs/TECHNICAL_OWNER_MAPPING_20261110.csv \\
    --output var/pulsedeck_migration_bundle.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
from typing import Any

# 允许直接作为独立脚本运行
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from dataify_monitor import projects as projmod

_NON_SLUG_RE = re.compile(r"[^a-z0-9_.\-]+")


def _slugify(text: str, max_len: int = 38) -> str:
    s = _NON_SLUG_RE.sub("_", (text or "").strip().lower()).strip("_.-")
    if not s:
        s = "item"
    if len(s) > max_len:
        h = hashlib.sha1(text.encode("utf-8")).hexdigest()[:6]
        s = f"{s[: max_len - 7]}_{h}"
    return s


def _owner_slug(name: str, dingtalk_uid: str) -> str:
    """为中文或英文负责人名生成稳定、合法的 ASCII owner_id。"""
    ascii_part = re.sub(r"[^a-z0-9]+", "_", (name or "").lower()).strip("_")
    if len(ascii_part) >= 2:
        return ascii_part[:32]
    suffix = hashlib.sha1(f"{name}|{dingtalk_uid}".encode("utf-8")).hexdigest()[:8]
    return f"owner_{suffix}"


def load_owner_rules(csv_path: str | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """解析 PulseDeck 技术负责人 CSV，返回 (owners_list, matching_rules)。"""
    if not csv_path or not os.path.isfile(csv_path):
        return [], []
    owners_by_id: dict[str, dict[str, Any]] = {}
    rules: list[dict[str, Any]] = []
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = (row.get("owner_name") or "").strip()
            uid = (row.get("dingtalk_user_id") or "").strip()
            rtype = (row.get("rule_type") or "").strip()
            mkey = (row.get("match_key") or "").strip()
            mtypes = [x.strip() for x in (row.get("monitor_types") or "").split(";") if x.strip()]
            notes = (row.get("notes") or "").strip()
            if not name:
                continue
            oid = _owner_slug(name, uid)
            if oid not in owners_by_id:
                owners_by_id[oid] = {
                    "id": oid,
                    "display_name": name,
                    "dingtalk_user_id": uid,
                    "phone_masked": "",
                    "phone_env_var": "",
                    "enabled": True,
                    "notes": f"从 PulseDeck 负责人表导入",
                }
            if rtype and mkey:
                rules.append({
                    "owner_id": oid,
                    "owner_name": name,
                    "rule_type": rtype,
                    "match_key": mkey,
                    "monitor_types": mtypes,
                    "notes": notes,
                })
    # 按最长前缀优先排序，避免 youtube_ 抢先匹配 youtube_video-post_
    rules.sort(key=lambda r: (0 if r["rule_type"] == "spider_prefix" else 1, -len(r["match_key"])))
    return list(owners_by_id.values()), rules


def resolve_owner_id(
    rules: list[dict[str, Any]],
    *,
    monitor_type: str,
    spider_id: str = "",
) -> str:
    if spider_id:
        for r in rules:
            if r["rule_type"] == "spider_prefix":
                if (not r["monitor_types"] or monitor_type in r["monitor_types"]) and spider_id.startswith(r["match_key"]):
                    return r["owner_id"]
    for r in rules:
        if r["rule_type"] == "monitor_type" and r["match_key"] == monitor_type:
            return r["owner_id"]
    return ""


def _single_spider_param(raw_params: Any) -> list[dict[str, Any]]:
    """强制裁剪 spider_parameters 为 1 条非空 dict（满足防失控扣费护栏）。"""
    if isinstance(raw_params, list):
        for item in raw_params:
            if isinstance(item, dict) and item:
                return [dict(item)]
        return [{"url": "https://example.com"}]
    if isinstance(raw_params, dict) and raw_params:
        return [dict(raw_params)]
    return [{"url": "https://example.com"}]


def build_proxy_batch_checks(
    rules: list[dict[str, Any]],
    *,
    interval_s: int = 300,
    enabled: bool = False,
) -> list[dict[str, Any]]:
    """Batch 1：生成 4 类代理数据面 20×5 @ 80% + 2 轮观察态防抖监控器。"""
    owner_id = resolve_owner_id(rules, monitor_type="proxy_rate")
    specs = [
        ("l2.proxy.batch_residential", "动态住宅代理批量成功率（20×5）", "{{ENV:DATAIFY_PROXY_RESIDENTIAL}}"),
        ("l2.proxy.batch_bandwidth", "动态高带宽代理批量成功率（20×5）", "{{ENV:DATAIFY_PROXY_BANDWIDTH}}"),
        ("l2.proxy.batch_static_isp", "静态 ISP 代理批量成功率（20×5）", "{{ENV:DATAIFY_PROXY_STATIC_ISP}}"),
        ("l2.proxy.batch_datacenter", "静态数据中心代理批量成功率（20×5）", "{{ENV:DATAIFY_PROXY_DATACENTER}}"),
    ]
    out: list[dict[str, Any]] = []
    for cid, cname, p_tpl in specs:
        out.append({
            "id": cid,
            "name": cname,
            "group": "代理批量成功率",
            "type": "proxy_probe",
            "enabled": enabled,
            "interval_s": int(interval_s),
            "estimated_cost": 0.0,
            "slow_ms": 15000,
            "owner_id": owner_id,
            "repeat_mode": "interval",
            "repeat_interval_s": 1800,
            "notes": "Batch 1（替代 PulseDeck 代理批量）：单轮 20 采样×5 并发，成功率 < 80% 进 watching，连续 2 轮触发告警",
            "config": {
                "proxy_url": p_tpl,
                "target_url": "https://ipinfo.dataify.cc",
                "expected_status": [200, 299],
                "keyword": "",
                "retries": 0,
                "timeout_s": 20,
                "batch_count": 20,
                "batch_concurrency": 5,
                "min_success_rate_pct": 80,
                "confirm_rounds": 2,
            },
        })
    return out


def build_serp_checks(
    catalog: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    *,
    interval_s: int = 1800,
    enabled: bool = False,
) -> list[dict[str, Any]]:
    """Batch 2：转换 PulseDeck 25 个 SERP 引擎为同步 api_request 监控器。"""
    owner_id = resolve_owner_id(rules, monitor_type="serp")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in catalog:
        engine = str(item.get("engine") or "").strip()
        if not engine:
            continue
        cid = f"l2.pd.serp.{_slugify(engine, 30)}"
        if cid in seen:
            continue
        seen.add(cid)
        name = str(item.get("name") or engine).strip()
        grp_raw = str(item.get("group") or "serp").strip()
        req = dict(item.get("default_request") or {"engine": engine, "json": "1", "no_cache": "true", "q": "pizza"})
        req["no_cache"] = "true"
        cost = float(item.get("price_per_1000") or 0.01)
        out.append({
            "id": cid,
            "name": f"SERP {name}（{engine}）",
            "group": f"SERP 全引擎 ({grp_raw})",
            "type": "api_request",
            "enabled": enabled,
            "interval_s": int(interval_s),
            "estimated_cost": round(cost, 6),
            "slow_ms": 20000,
            "owner_id": owner_id,
            "repeat_mode": "interval",
            "repeat_interval_s": 3600,
            "notes": f"Batch 2（从 PulseDeck serp_engines_catalog 导入，crawler_id={item.get('crawler_id')}）",
            "config": {
                "url": "https://scraperapi.dataify.com/request",
                "method": "POST",
                "content_type": "application/x-www-form-urlencoded",
                "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                "body": req,
                "timeout_s": 35,
                "unwrap_double_json": True,
                "assertions": {
                    "http_status": [200, 299],
                    "biz_code_path": "$.code",
                    "biz_code_expect": [200],
                    "biz_5xx_codes": [500, 502, 503, 504],
                    "auth_quota_codes": [401, 402, 403],
                    "non_empty_path": "$",
                },
            },
        })
    return out


def build_async_scraper_checks(
    catalog: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    *,
    kind: str,  # "web_scraper" | "video_collection"
    interval_s: int,
    estimated_cost: float,
    enabled: bool = False,
) -> list[dict[str, Any]]:
    """Batch 3：转换 PulseDeck 网页采集（82 项）与视频文件采集（3 项）为两步异步 api_async 监控器。"""
    is_video = kind == "video_collection"
    submit_url = "https://scraperapi.dataify.com/builder?platform=1" if is_video else "https://scraperapi.dataify.com/builder"
    id_prefix = "l2.pd.vid." if is_video else "l2.pd.ws."
    group_label = "视频文件采集（全量）" if is_video else "网页采集（全量）"

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in catalog:
        spider_id = str(item.get("spider_id") or "").strip()
        spider_name = str(item.get("spider_name") or "").strip()
        if not spider_id or not spider_name:
            continue
        cid = f"{id_prefix}{_slugify(spider_id, 34)}"
        if cid in seen:
            continue
        seen.add(cid)
        cname = str(item.get("name") or spider_id).strip()
        single_params = _single_spider_param(item.get("spider_parameters"))
        owner_id = resolve_owner_id(rules, monitor_type=kind, spider_id=spider_id)

        body: dict[str, Any] = {
            "spider_name": spider_name,
            "spider_id": spider_id,
            "spider_parameters": single_params,
            "spider_errors": "true" if item.get("spider_errors", True) else "false",
            "file_name": str(item.get("file_name") or "{{TasksID}}"),
        }
        if isinstance(item.get("spider_universal"), dict) and item["spider_universal"]:
            body["spider_universal"] = item["spider_universal"]

        out.append({
            "id": cid,
            "name": cname,
            "group": group_label,
            "type": "api_async",
            "enabled": enabled,
            "interval_s": int(interval_s),
            "estimated_cost": round(float(estimated_cost), 6),
            "slow_ms": 180000,
            "owner_id": owner_id,
            "repeat_mode": "interval",
            "repeat_interval_s": 7200,
            "async_retry_count": 1,
            "notes": f"Batch 3（从 PulseDeck {kind} 导入，spider_id={spider_id}，已裁剪为单条输入）",
            "config": {
                "single_item_field": "spider_parameters",
                "submit": {
                    "url": submit_url,
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": body,
                    "timeout_s": 45,
                    "biz_code_path": "$.code",
                    "biz_code_expect": [200],
                    "task_id_path": "$.data.task_id",
                },
                "poll": {
                    "url": "https://api.dataify.com/api/open/web_scraper/tasks_status",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {
                        "Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}",
                        "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}",
                    },
                    "body_template": {"task_ids": ["{{task_id}}"]},
                    "status_path": "$.data[0].status",
                    "success_values": ["Ready", "Success", 200],
                    "fail_values": ["Failed", "Error", 400, 500],
                    "timeout_values": ["Timeout", 408, 504],
                    "poll_interval_s": 5,
                    "poll_timeout_s": 240 if is_video else 180,
                },
            },
        })
    return out


def _daily_cost(checks: list[dict[str, Any]]) -> float:
    total = 0.0
    for c in checks:
        cost = float(c.get("estimated_cost", 0.0))
        iv = max(10, int(c.get("interval_s", 3600)))
        if cost > 0:
            total += cost * (86400.0 / iv)
    return round(total, 4)


def build_migration_bundle(
    source_dir: str,
    *,
    owners_csv: str | None = None,
    include_proxy_batch: bool = True,
    serp_interval_s: int = 1800,
    web_scraper_interval_s: int = 7200,
    video_interval_s: int = 14400,
    default_enabled: bool = False,
) -> dict[str, Any]:
    """从 PulseDeck 目录只读构建完整的标准迁移导入包并做全量安全校验。"""
    owners, rules = load_owner_rules(owners_csv)

    def _read_cat(fname: str) -> list[dict[str, Any]]:
        p = os.path.join(source_dir, fname)
        if not os.path.isfile(p):
            return []
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
        return doc if isinstance(doc, list) else []

    proxy_checks = build_proxy_batch_checks(rules, enabled=default_enabled) if include_proxy_batch else []
    serp_checks = build_serp_checks(_read_cat("serp_engines_catalog.json"), rules,
                                    interval_s=serp_interval_s, enabled=default_enabled)
    ws_checks = build_async_scraper_checks(_read_cat("web_scraper_catalog.json"), rules,
                                           kind="web_scraper", interval_s=web_scraper_interval_s,
                                           estimated_cost=0.008, enabled=default_enabled)
    vid_checks = build_async_scraper_checks(_read_cat("video_collection_catalog.json"), rules,
                                            kind="video_collection", interval_s=video_interval_s,
                                            estimated_cost=0.05, enabled=default_enabled)

    all_checks = proxy_checks + serp_checks + ws_checks + vid_checks

    # 逐条跑平台安全与合法性校验（零明文凭据 + 单条输入硬护栏）
    validation_errors: list[str] = []
    seen_ids: set[str] = set()
    for idx, chk in enumerate(all_checks):
        cid = chk["id"]
        if cid in seen_ids:
            validation_errors.append(f"duplicate id: {cid}")
        seen_ids.add(cid)
        validation_errors.extend(projmod.validate_check(chk, f"checks[{idx}]({cid})"))
    if validation_errors:
        raise ValueError("迁移包安全校验未通过：\n" + "\n".join(validation_errors[:20]))

    assigned_owners = sum(1 for c in all_checks if c.get("owner_id"))
    cost_summary = {
        "batch_1_proxy": {"count": len(proxy_checks), "daily_points_if_enabled": _daily_cost(proxy_checks)},
        "batch_2_serp": {"count": len(serp_checks), "daily_points_if_enabled": _daily_cost(serp_checks)},
        "batch_3_web_scraper": {"count": len(ws_checks), "daily_points_if_enabled": _daily_cost(ws_checks)},
        "batch_3_video_collection": {"count": len(vid_checks), "daily_points_if_enabled": _daily_cost(vid_checks)},
        "total_checks": len(all_checks),
        "owners_count": len(owners),
        "checks_with_owner": assigned_owners,
        "total_daily_points_if_all_enabled": _daily_cost(all_checks),
        "default_enabled": default_enabled,
    }

    return {
        "schema": "uhm.checks.bundle.v1",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "pulsedeck_catalog_offline_import",
        "summary": cost_summary,
        "owners": owners,
        "checks": all_checks,
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="PulseDeck 监控目录离线只读迁移打包工具")
    p.add_argument(
        "--source-dir",
        default=r"E:\develope\codex\Monitoring_platform\doc\dataify-direct-api",
        help="PulseDeck doc/dataify-direct-api 目录路径",
    )
    p.add_argument(
        "--owners-csv",
        default=r"E:\develope\codex\Monitoring_platform\docs\TECHNICAL_OWNER_MAPPING_20261110.csv",
        help="可选：PulseDeck 技术负责人映射 CSV 路径",
    )
    p.add_argument("--output", help="输出标准导入包 JSON 文件路径")
    p.add_argument("--serp-interval", type=int, default=1800, help="SERP 默认巡检周期（秒，默认 1800）")
    p.add_argument("--web-scraper-interval", type=int, default=7200, help="网页采集默认周期（秒，默认 7200）")
    p.add_argument("--video-interval", type=int, default=14400, help="视频采集默认周期（秒，默认 14400）")
    p.add_argument("--no-proxy-batch", action="store_true", help="不包含 4 条代理批量采样项")
    p.add_argument("--apply-owners-db", help="可选：将负责人目录写入指定 SQLite 数据库（不自动开启任何监控项）")
    args = p.parse_args(argv)

    bundle = build_migration_bundle(
        args.source_dir,
        owners_csv=args.owners_csv if (args.owners_csv and os.path.isfile(args.owners_csv)) else None,
        include_proxy_batch=not args.no_proxy_batch,
        serp_interval_s=args.serp_interval,
        web_scraper_interval_s=args.web_scraper_interval,
        video_interval_s=args.video_interval,
        default_enabled=False,  # 强制默认关闭，严防误扣费
    )

    if args.output:
        out_dir = os.path.dirname(os.path.abspath(args.output))
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(bundle, f, ensure_ascii=False, indent=2)
            f.write("\n")

    if args.apply_owners_db:
        from dataify_monitor.owners import OwnerStore
        ostore = OwnerStore(args.apply_owners_db)
        for o in bundle["owners"]:
            ostore.upsert_owner(
                o["id"],
                display_name=o["display_name"],
                dingtalk_user_id=o["dingtalk_user_id"],
                notes=o["notes"],
            )

    print(json.dumps({"ok": True, "output": args.output, "summary": bundle["summary"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
