"""多项目通用合成监控注册表（var/projects.json）。

核心设计：
- 支持管理任意多个通用项目（Project），内置预置 Dataify 完整监控模板（L1 + L2 + L3）；
- 统一 5 种监控器类型：
    http_ping       L1 通用 HTTP 探活（状态码 / 关键字 / TLS 证书到期天数预警）
    api_request     L2 通用带入参同步 API（JSON/Form + {{ENV:...}} + JSONPath 断言）
    api_async       L2 通用两步异步编排（提交绝不重试 + 提取 task_id + 轮询终态）
    browser_render  L3 通用轻量 Playwright 渲染检查（白屏 / JS 报错 / 静态资源 4xx-5xx / 异常截图）
    metric_ingest   L0 预留：被动指标接入声明项（本期不建埋点，保持数据与接口兼容）
- 安全红线：强拦截硬编码明文 Token / Bearer / API Key / 密码 / Webhook URL，凭据强制走 {{ENV:VAR}}；
  异步采集若含 spider_parameters / single_item_field，强制单条输入防失控扣费。
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import tempfile
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

from .jsonpath_lite import find_env_refs

ENV_PROJECTS_PATH = "DATAIFY_MONITOR_PROJECTS"
DEFAULT_PROJECTS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "var", "projects.json",
)
STORE_VERSION = 1

CHECK_TYPES = ("http_ping", "sitemap_audit", "proxy_probe", "api_request", "api_async", "browser_render", "metric_ingest")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{1,47}$")
ENV_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,40}_$")

# 硬编码明文凭据检测规则（允许 {{ENV:...}} 占位符）
_BEARER_LITERAL_RE = re.compile(r"(?i)\bbearer\s+(?!\{\{ENV:)[A-Za-z0-9._\-]{10,}")
_SK_LITERAL_RE = re.compile(r"\b(?:sk|pk|tok|key)_[A-Za-z0-9_\-]{12,}")
_WEBHOOK_LITERAL_RE = re.compile(r"(?i)https?://(?:oapi\.dingtalk\.com|open\.feishu\.cn|qyapi\.weixin\.qq\.com)/")
_CRED_PARAM_KEYS = {
    "api_key", "apikey", "token", "access_token", "password", "passwd",
    "secret", "authorization", "cookie", "webhook", "webhook_url", "custom_proxy",
}

DEFAULT_PROJECT_THRESHOLDS = {
    "consecutive_failures": 3,
    "api_window_s": 300,
    "api_min_success_rate_pct": 80,
    "http5xx_consecutive": 3,
    "http5xx_max_ratio_pct": 1,
    "api_min_samples_for_ratio": 5,
    "resolve_after_ok": 2,
    "isolate_auth_quota": True,
    "browser_consecutive_failures": 1,
}


class ProjectError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def resolve_projects_path(path: str | None = None) -> str:
    return path or os.environ.get(ENV_PROJECTS_PATH) or DEFAULT_PROJECTS_PATH


def build_default_dataify_project() -> dict[str, Any]:
    """内置 Dataify 预置项目（覆盖 L1 全站 + L2 开放/控制台登录态/付费金丝雀 + L3 核心门面渲染）。"""
    console_session = {
        "login_url": "https://api.dataify.com/api/user/login",
        "method": "POST",
        "content_type": "application/json",
        "body": {
            "account": "{{ENV:DATAIFY_CONSOLE_ACCOUNT}}",
            "password": "{{ENV:DATAIFY_CONSOLE_PASSWORD}}",
        },
        "token_path": "$.data.token",
        "mfa_flag_path": "$.data.mfa_required",
        "inject_header": "Authorization",
        "inject_prefix": "",
        "ttl_s": 3600,
    }
    return {
        "id": "dataify",
        "name": "Dataify 平台",
        "description": "Dataify 官网、文档站、仪表盘、控制台 Open API 与全线数据采集产品（内置预置模板，可自由增删改）",
        "enabled": True,
        "daily_budget_points": 8.0,
        "notify_env_prefix": "DATAIFY_ALERT_",
        "thresholds": dict(DEFAULT_PROJECT_THRESHOLDS),
        "checks": [
            # ---- L1: 核心页面探活 + TLS 证书到期检测 ----
            {
                "id": "l1.www.home",
                "name": "官网首页",
                "group": "官网",
                "type": "http_ping",
                "enabled": True,
                "interval_s": 120,
                "estimated_cost": 0.0,
                "slow_ms": 5000,
                "notes": "高频存活与 HTTPS 证书到期检测",
                "config": {
                    "url": "https://www.dataify.com/",
                    "method": "GET",
                    "expected_status": [200, 399],
                    "keyword": "",
                    "check_tls_days": 14,
                    "retries": 1,
                    "timeout_s": 15,
                },
            },
            {
                "id": "l1.www.pricing",
                "name": "官网定价页",
                "group": "官网",
                "type": "http_ping",
                "enabled": True,
                "interval_s": 120,
                "estimated_cost": 0.0,
                "slow_ms": 5000,
                "notes": "核心商业化入口",
                "config": {
                    "url": "https://www.dataify.com/pricing",
                    "method": "GET",
                    "expected_status": [200, 399],
                    "keyword": "",
                    "check_tls_days": 14,
                    "retries": 1,
                    "timeout_s": 15,
                },
            },
            {
                "id": "l1.doc.home",
                "name": "文档站首页",
                "group": "文档站",
                "type": "http_ping",
                "enabled": True,
                "interval_s": 120,
                "estimated_cost": 0.0,
                "slow_ms": 5000,
                "notes": "Apifox 托管文档站可用性",
                "config": {
                    "url": "https://doc.dataify.com/",
                    "method": "GET",
                    "expected_status": [200, 399],
                    "keyword": "",
                    "check_tls_days": 14,
                    "retries": 1,
                    "timeout_s": 15,
                },
            },
            {
                "id": "l1.dash.login",
                "name": "仪表盘登录入口",
                "group": "仪表盘",
                "type": "http_ping",
                "enabled": True,
                "interval_s": 120,
                "estimated_cost": 0.0,
                "slow_ms": 5000,
                "notes": "控制台入口存活（白屏检测由 L3 负责）",
                "config": {
                    "url": "https://dashboard.dataify.com/login",
                    "method": "GET",
                    "expected_status": [200, 399],
                    "keyword": "",
                    "check_tls_days": 14,
                    "retries": 1,
                    "timeout_s": 15,
                },
            },
            # ---- L2: 带实际入参的同步业务 API ----
            {
                "id": "l2.serp.google",
                "name": "SERP Google 搜索（同步）",
                "group": "SERP API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.01,
                "slow_ms": 15000,
                "notes": "no_cache=true 绕过 5 分钟缓存，实测单价 0.01 积分",
                "config": {
                    "url": "https://scraperapi.dataify.com/request",
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"engine": "google", "q": "dataify", "json": "1", "no_cache": "true"},
                    "timeout_s": 35,
                    "unwrap_double_json": True,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "$.code",
                        "biz_code_expect": [200],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.organic",
                    },
                },
            },
            {
                "id": "l2.unlocker.example",
                "name": "通用采集 Unlocker（同步）",
                "group": "通用采集 / Unlocker",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.015,
                "slow_ms": 20000,
                "notes": "js_render=False 轻样本，实测单价 0.015 积分",
                "config": {
                    "url": "https://webunlocker.dataify.com/request",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"url": "https://example.com", "type": "html", "js_render": "False", "isjson": "1"},
                    "timeout_s": 45,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "$.code",
                        "biz_code_expect": [200],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.html",
                    },
                },
            },
            {
                "id": "l2.webapi.search",
                "name": "AI Web API search_web（同步）",
                "group": "Web API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.015,
                "slow_ms": 15000,
                "notes": "form-urlencoded，成功返回裸数组，单价 0.015 积分",
                "config": {
                    "url": "https://aiwebapi.dataify.com/search",
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {
                        "unique_id": "search_web",
                        "query": "dataify",
                        "max_results": "1",
                        "country": "US",
                        "language": "en",
                    },
                    "timeout_s": 35,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "",
                        "biz_code_expect": [],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$",
                    },
                },
            },
            {
                "id": "l2.mcp.tools_list",
                "name": "MCP initialize 协议握手（免费）",
                "group": "MCP",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.0,
                "slow_ms": 10000,
                "notes": "Streamable HTTP 需先 initialize 建会话（直接发 tools/list 会报 404 Invalid session ID），0 积分",
                "config": {
                    "url": "https://mcp.dataify.com/mcp",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {
                        "Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}",
                        "Accept": "application/json, text/event-stream",
                    },
                    "body": {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2025-03-26",
                            "capabilities": {},
                            "clientInfo": {"name": "DataifyHealthMonitor", "version": "0.3"},
                        },
                    },
                    "timeout_s": 25,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "",
                        "biz_code_expect": [],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.result.serverInfo",
                    },
                },
            },
            {
                "id": "l2.watch.jobs_list",
                "name": "网页监控 jobs/list 只读（免费）",
                "group": "网页监控 API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.0,
                "slow_ms": 10000,
                "notes": "只读分页列表，绝不创建任务，0 积分",
                "config": {
                    "url": "https://aiwebapi.dataify.com/watch/jobs/list",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"page": 1, "page_size": 1},
                    "timeout_s": 25,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "$.code",
                        "biz_code_expect": [0, 200],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "",
                    },
                },
            },
            # ---- L2: 两步异步采集编排（提交严禁重试 + 轮询终态） ----
            {
                "id": "l2.scraping.amazon_asin",
                "name": "网页采集 Amazon 单 ASIN（异步）",
                "group": "网页采集 API",
                "type": "api_async",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.008,
                "slow_ms": 120000,
                "notes": "单条确定产出，提交绝不重试，轮询终态并记录 task_id",
                "config": {
                    "single_item_field": "spider_parameters",
                    "submit": {
                        "url": "https://scraperapi.dataify.com/builder",
                        "method": "POST",
                        "content_type": "application/x-www-form-urlencoded",
                        "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                        "body": {
                            "spider_name": "amazon.com",
                            "spider_id": "amazon_product_by-asin",
                            "spider_parameters": [{"asin": "B0BZYCJK89"}],
                            "spider_errors": "true",
                            "file_name": "{{TasksID}}",
                        },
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
                        "poll_timeout_s": 180,
                    },
                },
            },
            {
                "id": "l2.video.youtube_url",
                "name": "视频采集 YouTube 单 URL（异步）",
                "group": "视频采集 API",
                "type": "api_async",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.008,
                "slow_ms": 120000,
                "notes": "builder?platform=1，单 URL 确定产出，提交绝不重试",
                "config": {
                    "single_item_field": "spider_parameters",
                    "submit": {
                        "url": "https://scraperapi.dataify.com/builder?platform=1",
                        "method": "POST",
                        "content_type": "application/x-www-form-urlencoded",
                        "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                        "body": {
                            "spider_name": "youtube.com",
                            "spider_id": "youtube_video-post_by-url",
                            "spider_parameters": [{"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}],
                            "spider_errors": "true",
                            "file_name": "{{TasksID}}",
                        },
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
                        "poll_timeout_s": 180,
                    },
                },
            },
            # ---- L3: 轻量浏览器渲染巡检 + 异常现场截图 ----
            {
                "id": "l3.www.home_render",
                "name": "官网首页渲染与裂图巡检",
                "group": "官网",
                "type": "browser_render",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.0,
                "slow_ms": 15000,
                "notes": "检测白屏、JS 报错与静态资源 4xx/5xx，失败自动截现场 PNG",
                "config": {
                    "url": "https://www.dataify.com/",
                    "viewport": "1440x900",
                    "wait_until": "domcontentloaded",
                    "wait_selector": "",
                    "min_text_len": 50,
                    "fail_on_console_error": True,
                    "fail_on_page_error": True,
                    "fail_on_asset_4xx_5xx": True,
                    "ignore_asset_patterns": ["google-analytics", "googletagmanager", "clarity.ms", "hm.baidu.com"],
                    "retry_on_fail": 1,
                    "screenshot_on_fail": True,
                    "timeout_s": 25,
                },
            },
            {
                "id": "l3.doc.home_render",
                "name": "文档站渲染与配图 403 巡检",
                "group": "文档站",
                "type": "browser_render",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.0,
                "slow_ms": 15000,
                "notes": "专抓 Apifox 文档配图 CDN 403 与白屏",
                "config": {
                    "url": "https://doc.dataify.com/",
                    "viewport": "1440x900",
                    "wait_until": "domcontentloaded",
                    "wait_selector": "",
                    "min_text_len": 30,
                    "fail_on_console_error": True,
                    "fail_on_page_error": True,
                    "fail_on_asset_4xx_5xx": True,
                    "ignore_asset_patterns": ["google-analytics", "googletagmanager"],
                    "retry_on_fail": 1,
                    "screenshot_on_fail": True,
                    "timeout_s": 25,
                },
            },
            {
                "id": "l3.dash.login_render",
                "name": "仪表盘登录页 SPA 渲染巡检",
                "group": "仪表盘",
                "type": "browser_render",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.0,
                "slow_ms": 15000,
                "notes": "穿透 React SPA 200 假绿，确认表单真实渲染且无 JS 崩溃",
                "config": {
                    "url": "https://dashboard.dataify.com/login",
                    "viewport": "1440x900",
                    "wait_until": "domcontentloaded",
                    "wait_selector": "input",
                    "min_text_len": 20,
                    "fail_on_console_error": True,
                    "fail_on_page_error": True,
                    "fail_on_asset_4xx_5xx": True,
                    "ignore_asset_patterns": ["google-analytics", "googletagmanager"],
                    "retry_on_fail": 1,
                    "screenshot_on_fail": True,
                    "timeout_s": 25,
                },
            },
            # ---- 方案 3 扩充：L1 官网全线核心产品页 / 英文站 / 文档站 / MCP 健康探针（12 项，0 积分） ----
            *[
                {
                    "id": cid,
                    "name": cname,
                    "group": grp,
                    "type": "http_ping",
                    "enabled": True,
                    "interval_s": iv,
                    "estimated_cost": 0.0,
                    "slow_ms": 5000,
                    "notes": note,
                    "config": {
                        "url": curl,
                        "method": "GET",
                        "expected_status": [200, 399],
                        "keyword": kw,
                        "check_tls_days": 14,
                        "retries": 1,
                        "timeout_s": 15,
                    },
                }
                for cid, cname, grp, curl, iv, kw, note in [
                    ("l1.mcp.healthz", "MCP 服务存活探针 /healthz", "MCP", "https://mcp.dataify.com/healthz", 120, "ok", "MCP 进程存活检查，0 积分"),
                    ("l1.mcp.readyz", "MCP 服务就绪探针 /readyz", "MCP", "https://mcp.dataify.com/readyz", 120, "ready", "MCP 依赖就绪检查，0 积分"),
                    ("l1.www.en_home", "英文官网首页", "官网", "https://www.dataify.com/en", 120, "", "英文站主入口存活与证书检测"),
                    ("l1.www.products", "官网产品总览页", "官网", "https://www.dataify.com/products", 300, "", "产品枢纽页可用性"),
                    ("l1.www.serp", "官网 SERP 产品页", "官网", "https://www.dataify.com/products/serp-api", 300, "", "SERP 商业落地页"),
                    ("l1.www.webapi", "官网 Web API 产品页", "官网", "https://www.dataify.com/products/search", 300, "", "AI Web API 落地页"),
                    ("l1.www.web_scraper", "官网网页采集产品页", "官网", "https://www.dataify.com/products/web-scraper", 300, "", "网页采集落地页"),
                    ("l1.www.video_scraper", "官网视频采集产品页", "官网", "https://www.dataify.com/products/video-scraping", 300, "", "视频采集落地页"),
                    ("l1.www.unlocker", "官网通用采集产品页", "官网", "https://www.dataify.com/products/universal-scraping", 300, "", "通用采集落地页"),
                    ("l1.www.dataset_store", "官网数据集商店", "官网", "https://www.dataify.com/products/dataset/store", 300, "", "数据集市场入口"),
                    ("l1.www.proxies", "官网网络代理产品页", "官网", "https://www.dataify.com/products/proxies", 300, "", "代理网络落地页"),
                    ("l1.doc.llms_txt", "文档站 llms.txt 索引", "文档站", "https://doc.dataify.com/llms.txt", 300, "Dataify", "机器可读文档索引完整性"),
                ]
            ],
            # ---- 全站 Sitemap / 文档索引批量死链巡检（2 项覆盖 1,093 页，0 积分） ----
            {
                "id": "l1.www.sitemap_all",
                "name": "官网全站 Sitemap 889 页批量死链巡检",
                "group": "官网",
                "type": "sitemap_audit",
                "enabled": True,
                "interval_s": 21600,
                "estimated_cost": 0.0,
                "slow_ms": 0,
                "notes": "每 6 小时自动拉取 sitemap.xml 并发巡检全站 889 页 404/5xx，0 积分",
                "config": {
                    "index_url": "https://www.dataify.com/sitemap.xml",
                    "index_type": "sitemap_xml",
                    "method": "HEAD",
                    "concurrency": 8,
                    "max_urls": 1200,
                    "expected_status": [200, 399],
                    "max_failures_allowed": 0,
                    "ignore_url_patterns": [],
                    "timeout_s": 12,
                },
            },
            {
                "id": "l1.doc.llms_all",
                "name": "文档站全量 204 篇文档批量死链巡检",
                "group": "文档站",
                "type": "sitemap_audit",
                "enabled": True,
                "interval_s": 21600,
                "estimated_cost": 0.0,
                "slow_ms": 0,
                "notes": "每 6 小时自动解析 doc.dataify.com/llms.txt 并发检查全部 204 篇文档可用性，0 积分",
                "config": {
                    "index_url": "https://doc.dataify.com/llms.txt",
                    "index_type": "llms_txt",
                    "method": "HEAD",
                    "concurrency": 8,
                    "max_urls": 500,
                    "expected_status": [200, 399],
                    "max_failures_allowed": 0,
                    "ignore_url_patterns": [],
                    "timeout_s": 12,
                },
            },
            # ---- 方案 3 扩充：L2 控制台后端 / 开放平台只读 API（12 项，全部 0 积分） ----
            *[
                {
                    "id": cid,
                    "name": cname,
                    "group": grp,
                    "type": "api_request",
                    "enabled": True,
                    "interval_s": iv,
                    "estimated_cost": 0.0,
                    "slow_ms": 10000,
                    "notes": note,
                    "config": {
                        "url": curl,
                        "method": "POST",
                        "content_type": "application/json",
                        "headers": hdrs,
                        "body": body,
                        "timeout_s": 25,
                        "unwrap_double_json": False,
                        "assertions": {
                            "http_status": [200, 299],
                            "biz_code_path": "$.code",
                            "biz_code_expect": [0, 200],
                            "biz_5xx_codes": [500, 502, 503, 504],
                            "auth_quota_codes": [401, 402, 403],
                            "non_empty_path": ne_path,
                        },
                    },
                }
                for cid, cname, grp, curl, iv, hdrs, body, ne_path, note in [
                    (
                        "l2.open.wallet_balance", "账户积分钱包余额查询", "控制台 / 账户",
                        "https://api.dataify.com/api/open/account/wallet_balance", 300,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {}, "$.data", "直击控制台账户与钱包库，0 积分",
                    ),
                    (
                        "l2.open.geo_countries", "代理网络国家与节点域名列表", "代理网络服务",
                        "https://api.dataify.com/api/open/geo/countries", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {}, "$.data", "验证代理网络地理字典与节点域名服务，0 积分",
                    ),
                    (
                        "l2.open.geo_states", "代理网络州/省字典列表", "代理网络服务",
                        "https://api.dataify.com/api/open/geo/states", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"country": "us"}, "", "验证代理网络州级地理字典服务，0 积分",
                    ),
                    (
                        "l2.open.geo_cities", "代理网络城市字典列表", "代理网络服务",
                        "https://api.dataify.com/api/open/geo/cities", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"country": "us", "state": "california"}, "", "验证代理网络城市级地理字典服务，0 积分",
                    ),
                    (
                        "l2.open.geo_asns", "代理网络 ASN 运营商字典列表", "代理网络服务",
                        "https://api.dataify.com/api/open/geo/asns", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"country": "us"}, "", "验证代理网络 ASN 字典服务，0 积分",
                    ),
                    (
                        "l2.open.unlimited_whitelist", "高带宽子账户白名单列表", "代理网络服务",
                        "https://api.dataify.com/api/open/unlimited/white_list/list", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"page": 1, "page_size": 10}, "", "只读查询动态高带宽子账户白名单，0 积分",
                    ),
                    (
                        "l2.open.white_list", "代理白名单列表查询", "代理网络服务",
                        "https://api.dataify.com/api/open/white_list/list", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"type": 1, "page": 1, "page_size": 10}, "", "只读分页查询白名单，0 积分",
                    ),
                    (
                        "l2.open.static_list", "静态 ISP / 数据中心节点列表", "代理网络服务",
                        "https://api.dataify.com/api/open/static/list", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"page": 1, "size": 10}, "", "只读查询静态网络节点服务，0 积分",
                    ),
                    (
                        "l2.open.unlimited_list", "动态高带宽服务器列表", "代理网络服务",
                        "https://api.dataify.com/api/open/unlimited/list", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {}, "", "只读查询动态高带宽服务器列表，0 积分",
                    ),
                    (
                        "l2.dash.scraper_catalog", "控制台采集商店工具目录（公开）", "控制台 / 商店",
                        "https://api.dataify.com/api/scraper/getScraperList", 300,
                        {}, {"page": 1, "page_size": 10}, "$.data", "免登录直击控制台后端与采集工具目录库，0 积分",
                    ),
                    (
                        "l2.pub.crawler_prices", "官网定价页实时价格接口", "控制台 / 商店",
                        "https://api.dataify.com/api/web/ai-web-api/crawler-prices", 300,
                        {}, {}, "$.data", "免登录验证官网与 Web API 价格配置接口，0 积分",
                    ),
                    (
                        "l2.pub.datasets_tags", "数据集商店分类标签接口", "数据集市场",
                        "https://api.dataify.com/api/mid-datasets/tags", 600,
                        {}, {"source_type": "dataset"}, "$.data", "免登录验证数据集市场标签库，0 积分",
                    ),
                    (
                        "l2.pub.datasets_list", "数据集商店列表接口", "数据集市场",
                        "https://api.dataify.com/api/mid-datasets/list", 300,
                        {}, {"source_type": "dataset", "page": 1, "page_size": 1}, "$.data", "免登录验证数据集市场主列表查询，0 积分",
                    ),
                    (
                        "l2.pub.scraper_tags", "采集商店全部分类标签", "控制台 / 商店",
                        "https://api.dataify.com/api/tags/getAllTags", 600,
                        {}, {}, "$.data", "免登录验证采集商店分类标签库，0 积分",
                    ),
                    (
                        "l2.pub.serp_detail", "SERP 产品配置详情接口", "SERP API",
                        "https://api.dataify.com/api/serp/getSerpDetail", 600,
                        {}, {"sign": "google"}, "$.data", "免登录验证 SERP 产品配置库，0 积分",
                    ),
                    (
                        "l2.pub.platform_settings", "平台全局业务配置接口", "控制台 / 账户",
                        "https://api.dataify.com/api/settings", 600,
                        {}, {}, "$.data", "免登录验证平台全局实名/积分等配置库，0 积分",
                    ),
                    (
                        "l2.pub.ad_management", "控制台公告与运营位接口", "控制台 / 账户",
                        "https://api.dataify.com/api/adManagement", 600,
                        {}, {"terminal": 1}, "$.data", "免登录验证控制台运营位配置，0 积分",
                    ),
                    (
                        "l2.pub.check_cn_ip", "官网/控制台区域策略检测", "官网",
                        "https://api.dataify.com/api/collect/check_cn_ip", 600,
                        {}, {}, "$.data", "免登录验证官网与控制台区域策略检测，0 积分",
                    ),
                    (
                        "l2.open.scraper_tasks_list", "网页采集任务列表查询", "网页采集 API",
                        "https://api.dataify.com/api/open/web_scraper/tasks_list", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"page": 1, "page_size": 5}, "", "只读分页查询采集任务列表，0 积分",
                    ),
                    (
                        "l2.open.scraper_latest", "网页采集最新任务状态", "网页采集 API",
                        "https://api.dataify.com/api/open/web_scraper/get_latest_task_status", 600,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {}, "", "只读查询最近一条采集任务状态，0 积分",
                    ),
                    (
                        "l2.open.scraper_stat", "网页采集使用统计查询", "网页采集 API",
                        "https://api.dataify.com/api/open/scraper_use_stat", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"group_by": "day"}, "", "只读查询网页采集统计聚合服务，0 积分",
                    ),
                    (
                        "l2.open.serp_stat", "SERP 使用统计查询", "SERP API",
                        "https://api.dataify.com/api/open/serp_use_stat", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"group_by": "day"}, "", "只读查询 SERP 统计聚合服务，0 积分",
                    ),
                    (
                        "l2.open.unlocker_stat", "通用采集使用统计查询", "通用采集 / Unlocker",
                        "https://api.dataify.com/api/open/unlocker_use_stat", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}", "ApiKey": "{{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"group_by": "day"}, "", "只读查询通用采集统计聚合服务，0 积分",
                    ),
                    (
                        "l2.watch.checks_list", "网页监控执行记录只读（免费）", "网页监控 API",
                        "https://aiwebapi.dataify.com/watch/checks/list", 900,
                        {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                        {"page": 1, "page_size": 1}, "", "只读查询监控执行历史记录，0 积分",
                    ),
                ]
            ],
            # ---- 控制台免登录 GET 公开读接口（1 项，0 积分） ----
            {
                "id": "l2.pub.sensitive_words",
                "name": "搜索敏感词库接口（公开）",
                "group": "SERP API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 900,
                "estimated_cost": 0.0,
                "slow_ms": 10000,
                "notes": "免登录 GET 验证搜索敏感词配置接口，0 积分",
                "config": {
                    "url": "https://api.dataify.com/api/sensitive_words",
                    "method": "GET",
                    "content_type": "application/json",
                    "headers": {},
                    "body": None,
                    "timeout_s": 20,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "$.code",
                        "biz_code_expect": [200],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.data",
                    },
                },
            },
            # ---- 控制台登录后内部只读接口（20 项，自动登录保活 JWT，全部 0 积分） ----
            *[
                {
                    "id": cid,
                    "name": cname,
                    "group": grp,
                    "type": "api_request",
                    "enabled": True,
                    "interval_s": iv,
                    "estimated_cost": 0.0,
                    "slow_ms": 10000,
                    "notes": note,
                    "config": {
                        "url": curl,
                        "method": cmeth,
                        "content_type": "application/json",
                        "headers": {},
                        "body": cbody,
                        "session_auth": copy.deepcopy(console_session),
                        "timeout_s": 25,
                        "unwrap_double_json": False,
                        "assertions": {
                            "http_status": [200, 299],
                            "biz_code_path": "$.code",
                            "biz_code_expect": [0, 200],
                            "biz_5xx_codes": [500, 502, 503, 504],
                            "auth_quota_codes": [401, 402, 403],
                            "non_empty_path": ne_path,
                        },
                    },
                }
                for cid, cname, grp, cmeth, curl, iv, cbody, ne_path, note in [
                    ("l2.dash.user_info", "控制台用户信息查询", "控制台 / 账户", "POST", "https://api.dataify.com/api/user/getUserInfo", 300, {}, "$.data", "登录态自动保活，验证账户核心服务，0 积分"),
                    ("l2.dash.pwd_security", "控制台密码安全状态", "控制台 / 账户", "GET", "https://api.dataify.com/api/user/passwordSecurityStatus", 600, None, "", "验证账户安全状态服务，0 积分"),
                    ("l2.dash.home_daily_stats", "控制台首页每日用量统计", "控制台 / 账户", "POST", "https://api.dataify.com/api/home/getDailyStats", 600, {}, "", "验证快速开始页统计接口，0 积分"),
                    ("l2.dash.home_package_cost", "控制台首页套餐消耗概览", "控制台 / 账户", "POST", "https://api.dataify.com/api/home/getPackageCost", 600, {}, "", "验证快速开始页套餐消耗接口，0 积分"),
                    ("l2.dash.key_list", "控制台 Token 列表查询", "控制台 / 账户", "POST", "https://api.dataify.com/api/key/getList", 600, {}, "$.data", "验证 API Token 管理列表接口，0 积分"),
                    ("l2.dash.message_list", "控制台消息中心列表", "控制台 / 账户", "POST", "https://api.dataify.com/api/message/list", 600, {"page": 1, "page_size": 5}, "", "验证站内消息中心查询，0 积分"),
                    ("l2.dash.wallet_unpaid", "控制台未支付订单查询", "控制台 / 钱包与订单", "POST", "https://api.dataify.com/api/wallet/getUnpaidOrders", 600, {}, "", "验证钱包待支付订单服务，0 积分"),
                    ("l2.dash.wallet_pay_orders", "控制台历史购买记录查询", "控制台 / 钱包与订单", "POST", "https://api.dataify.com/api/wallet/getPayOrders", 600, {"page": 1, "pageSize": 5}, "", "验证购买记录分页查询，0 积分"),
                    ("l2.dash.package_list", "控制台充值套餐列表", "控制台 / 钱包与订单", "POST", "https://api.dataify.com/api/package/getPackageList", 600, {}, "$.data", "验证钱包积分套餐配置接口，0 积分"),
                    ("l2.dash.proxy_balance", "控制台代理流量余额查询", "控制台 / 钱包与订单", "POST", "https://api.dataify.com/api/user/getProxyBalance", 600, {}, "", "验证代理流量账户余额服务，0 积分"),
                    ("l2.dash.cloud_delivery", "控制台云交付配置列表", "控制台 / 设置与集成", "POST", "https://api.dataify.com/api/cloudDelivery/getList", 900, {}, "", "验证设置页云交付通道查询，0 积分"),
                    ("l2.dash.webhook_detail", "控制台 Webhook 配置查询", "控制台 / 设置与集成", "POST", "https://api.dataify.com/api/user/webhook/detail", 900, {}, "", "验证设置页 Webhook 配置查询，0 积分"),
                    ("l2.dash.alert_settings", "控制台用量预警规则列表", "控制台 / 设置与集成", "POST", "https://api.dataify.com/api/user/alert_setting/list", 900, {}, "", "验证设置页用量预警规则服务，0 积分"),
                    ("l2.dash.mcp_config", "控制台 MCP 配置详情", "MCP", "POST", "https://api.dataify.com/api/user/mcp_config/detail", 600, {}, "", "验证控制台 MCP 配置页接口，0 积分"),
                    ("l2.dash.unified_tasks", "控制台网页采集统一任务列表", "网页采集 API", "POST", "https://api.dataify.com/api/scraper/getUnifiedTasks", 600, {"page": 1, "pageSize": 5}, "", "验证网页采集控制台任务列表，0 积分"),
                    ("l2.dash.video_tasks", "控制台视频采集任务列表", "视频采集 API", "POST", "https://api.dataify.com/api/scraper/getVideoUnifiedTasks", 600, {"page": 1, "pageSize": 5}, "", "验证视频采集控制台任务列表，0 积分"),
                    ("l2.dash.unlock_tasks", "控制台通用采集任务列表", "通用采集 / Unlocker", "POST", "https://api.dataify.com/api/unlock/getUnlockTasks", 600, {"status": 0, "page": 1, "pageSize": 5}, "", "验证通用采集控制台任务列表，0 积分"),
                    ("l2.dash.static_regions", "控制台静态代理地区列表", "代理网络服务", "POST", "https://api.dataify.com/api/static/regions/list", 900, {}, "$.data", "验证静态 ISP / 数据中心地区字典，0 积分"),
                    ("l2.dash.static_ips", "控制台静态代理 IP 列表", "代理网络服务", "POST", "https://api.dataify.com/api/static/ips/list", 900, {"page": 1, "pageSize": 5}, "", "验证静态代理控制台列表接口，0 积分"),
                    ("l2.dash.unlimited_nodes", "控制台动态高带宽服务器列表", "代理网络服务", "POST", "https://api.dataify.com/api/userUnlimited/getList", 900, {}, "", "验证高带宽控制台节点查询，0 积分"),
                ]
            ],
            # ---- 代理网络 4 大产品真实转发数据面连通性探针（4 项，仅访问 ~150B 轻量回显，0 积分） ----
            *[
                {
                    "id": cid,
                    "name": cname,
                    "group": "代理网络服务",
                    "type": "proxy_probe",
                    "enabled": True,
                    "interval_s": 600,
                    "estimated_cost": 0.0,
                    "slow_ms": 12000,
                    "notes": note,
                    "config": {
                        "proxy_url": p_tpl,
                        "target_url": "https://ipinfo.dataify.cc",
                        "expected_status": [200, 299],
                        "keyword": "",
                        "retries": 1,
                        "timeout_s": 20,
                    },
                }
                for cid, cname, p_tpl, note in [
                    ("l2.proxy.residential", "动态住宅代理真实出口转发", "{{ENV:DATAIFY_PROXY_RESIDENTIAL}}", "经 pr.dataify.top:6600 实测真实代理隧道转发连通性（~150B 轻量回显）"),
                    ("l2.proxy.bandwidth", "动态高带宽代理真实出口转发", "{{ENV:DATAIFY_PROXY_BANDWIDTH}}", "经高带宽服务器入口实测代理隧道转发连通性"),
                    ("l2.proxy.static_isp", "静态 ISP 代理真实出口转发", "{{ENV:DATAIFY_PROXY_STATIC_ISP}}", "经静态住宅 ISP 节点（9888）实测代理隧道转发连通性"),
                    ("l2.proxy.datacenter", "静态数据中心代理真实出口转发", "{{ENV:DATAIFY_PROXY_DATACENTER}}", "经静态数据中心节点（9889）实测代理隧道转发连通性"),
                ]
            ],
            # ---- 方案 3 扩充：L3 关键转化页与英文站渲染巡检（2 项，0 积分） ----
            {
                "id": "l3.www.en_render",
                "name": "英文官网首屏渲染与裂图巡检",
                "group": "官网",
                "type": "browser_render",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.0,
                "slow_ms": 15000,
                "notes": "检测英文站白屏、JS 报错与静态资源 4xx/5xx，失败自动截现场 PNG",
                "config": {
                    "url": "https://www.dataify.com/en",
                    "viewport": "1440x900",
                    "wait_until": "domcontentloaded",
                    "wait_selector": "",
                    "min_text_len": 50,
                    "fail_on_console_error": True,
                    "fail_on_page_error": True,
                    "fail_on_asset_4xx_5xx": True,
                    "ignore_asset_patterns": ["google-analytics", "googletagmanager", "clarity.ms", "hm.baidu.com", "frame-ancestors"],
                    "retry_on_fail": 1,
                    "screenshot_on_fail": True,
                    "timeout_s": 25,
                },
            },
            {
                "id": "l3.www.pricing_render",
                "name": "官网定价页渲染与裂图巡检",
                "group": "官网",
                "type": "browser_render",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.0,
                "slow_ms": 15000,
                "notes": "核心商业化定价页渲染完整性巡检，失败自动截现场 PNG",
                "config": {
                    "url": "https://www.dataify.com/pricing",
                    "viewport": "1440x900",
                    "wait_until": "domcontentloaded",
                    "wait_selector": "",
                    "min_text_len": 50,
                    "fail_on_console_error": True,
                    "fail_on_page_error": True,
                    "fail_on_asset_4xx_5xx": True,
                    "ignore_asset_patterns": ["google-analytics", "googletagmanager", "clarity.ms", "hm.baidu.com", "frame-ancestors"],
                    "retry_on_fail": 1,
                    "screenshot_on_fail": True,
                    "timeout_s": 25,
                },
            },
            # ---- 方案 3 扩充：L2 低频付费核心能力补盲（5 项，合计日耗 +2.376 积分） ----
            {
                "id": "l2.webapi.extract",
                "name": "AI Web API extract 内容提取（同步）",
                "group": "Web API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 1800,
                "estimated_cost": 0.015,
                "slow_ms": 20000,
                "notes": "form-urlencoded，advanced_mode=false 轻样本，单价 0.015 积分",
                "config": {
                    "url": "https://aiwebapi.dataify.com/extract",
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"unique_id": "extract", "url": "https://example.com", "advanced_mode": "false"},
                    "timeout_s": 35,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "",
                        "biz_code_expect": [],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$",
                    },
                },
            },
            {
                "id": "l2.webapi.map",
                "name": "AI Web API map 站点发现（同步）",
                "group": "Web API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 1800,
                "estimated_cost": 0.015,
                "slow_ms": 20000,
                "notes": "form-urlencoded，limit=5 轻样本，单价 0.015 积分",
                "config": {
                    "url": "https://aiwebapi.dataify.com/map",
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"unique_id": "map", "url": "https://example.com", "limit": "5", "sitemap": "include"},
                    "timeout_s": 35,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "",
                        "biz_code_expect": [],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$",
                    },
                },
            },
            {
                "id": "l2.serp.bing",
                "name": "SERP Bing 搜索（同步）",
                "group": "SERP API",
                "type": "api_request",
                "enabled": True,
                "interval_s": 1800,
                "estimated_cost": 0.01,
                "slow_ms": 15000,
                "notes": "验证非 Google 引擎路由与双层 JSON 解包，单价 0.01 积分",
                "config": {
                    "url": "https://scraperapi.dataify.com/request",
                    "method": "POST",
                    "content_type": "application/x-www-form-urlencoded",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"engine": "bing", "q": "dataify", "json": "1", "no_cache": "true"},
                    "timeout_s": 35,
                    "unwrap_double_json": True,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "",
                        "biz_code_expect": [],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.organic_results",
                    },
                },
            },
            {
                "id": "l2.unlocker.js_render",
                "name": "通用采集 Unlocker JS 渲染模式（同步）",
                "group": "通用采集 / Unlocker",
                "type": "api_request",
                "enabled": True,
                "interval_s": 3600,
                "estimated_cost": 0.015,
                "slow_ms": 30000,
                "notes": "js_render=True 验证浏览器渲染解锁集群，单价 0.015 积分",
                "config": {
                    "url": "https://webunlocker.dataify.com/request",
                    "method": "POST",
                    "content_type": "application/json",
                    "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                    "body": {"url": "https://example.com", "type": "html", "js_render": "True", "isjson": "1"},
                    "timeout_s": 45,
                    "unwrap_double_json": False,
                    "assertions": {
                        "http_status": [200, 299],
                        "biz_code_path": "$.code",
                        "biz_code_expect": [200],
                        "biz_5xx_codes": [500, 502, 503, 504],
                        "auth_quota_codes": [401, 402, 403],
                        "non_empty_path": "$.html",
                    },
                },
            },
            {
                "id": "l2.video.tiktok_kw",
                "name": "视频采集 TikTok 关键词（异步）",
                "group": "视频采集 API",
                "type": "api_async",
                "enabled": True,
                "interval_s": 7200,
                "estimated_cost": 0.008,
                "slow_ms": 120000,
                "notes": "builder?platform=1，单条关键词产出 1 条（0.008 积分），提交绝不重试",
                "config": {
                    "single_item_field": "spider_parameters",
                    "submit": {
                        "url": "https://scraperapi.dataify.com/builder?platform=1",
                        "method": "POST",
                        "content_type": "application/x-www-form-urlencoded",
                        "headers": {"Authorization": "Bearer {{ENV:DATAIFY_CANARY_TOKEN}}"},
                        "body": {
                            "spider_name": "tiktok.com",
                            "spider_id": "tiktok_posts_by-keywords",
                            "spider_parameters": [{"search_keyword": "music", "num_of_posts": "1"}],
                            "spider_errors": "true",
                            "file_name": "{{TasksID}}",
                        },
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
                        "poll_timeout_s": 180,
                    },
                },
            },
        ],
    }


def _check_url_safe(url: Any, where: str, errs: list[str]) -> None:
    if not isinstance(url, str) or not url.strip():
        errs.append(f"{where}: URL 必须是非空字符串")
        return
    u = urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        errs.append(f"{where}: URL 必须是有效的 http(s) 地址")
        return
    if u.username is not None or u.password is not None:
        errs.append(f"{where}: URL 严禁内嵌用户名或密码")
    if _WEBHOOK_LITERAL_RE.search(url):
        errs.append(f"{where}: 严禁在监控配置中写入通知机器人 Webhook 地址")
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        if k.lower().replace("-", "_") in _CRED_PARAM_KEYS and v and "{{ENV:" not in v:
            errs.append(f"{where}: URL 参数 {k} 严禁明文凭据，请使用 {{{{ENV:变量名}}}}")


def _scan_secrets(obj: Any, where: str, errs: list[str]) -> None:
    if isinstance(obj, str):
        if _BEARER_LITERAL_RE.search(obj):
            errs.append(f"{where}: 检测到硬编码 Bearer 凭据，请改用 Bearer {{{{ENV:变量名}}}}")
        if _SK_LITERAL_RE.search(obj) and "{{ENV:" not in obj:
            errs.append(f"{where}: 检测到疑似硬编码 API Key，请改用 {{{{ENV:变量名}}}}")
        if _WEBHOOK_LITERAL_RE.search(obj):
            errs.append(f"{where}: 严禁在项目配置中写入钉钉/飞书/企微 Webhook 明文")
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            _scan_secrets(item, f"{where}[{i}]", errs)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower().replace("-", "_")
            if kl in _CRED_PARAM_KEYS and isinstance(v, str) and v.strip() and "{{ENV:" not in v:
                errs.append(f"{where}.{k}: 敏感字段禁止明文存储，请使用 {{{{ENV:变量名}}}}")
            else:
                _scan_secrets(v, f"{where}.{k}", errs)


def _is_num(v: Any, lo: float, hi: float, allow_float: bool = True) -> bool:
    if isinstance(v, bool):
        return False
    if not isinstance(v, (int, float) if allow_float else int):
        return False
    if isinstance(v, float) and not math.isfinite(v):
        return False
    return lo <= v <= hi


def validate_check(chk: Any, where: str = "check") -> list[str]:
    if not isinstance(chk, dict):
        return [f"{where}: 必须是 JSON 对象"]
    errs: list[str] = []
    cid = chk.get("id")
    if not isinstance(cid, str) or not SLUG_RE.match(cid):
        errs.append(f"{where}.id: 必须是 2-48 位小写字母/数字/._- 标识")
    if not isinstance(chk.get("name"), str) or not chk["name"].strip():
        errs.append(f"{where}.name: 必须是非空名称")
    ctype = chk.get("type")
    if ctype not in CHECK_TYPES:
        errs.append(f"{where}.type: 必须是 {', '.join(CHECK_TYPES)} 之一")
        return errs
    if not isinstance(chk.get("enabled", True), bool):
        errs.append(f"{where}.enabled: 必须是 true/false")
    if not _is_num(chk.get("interval_s", 120), 10, 86400, allow_float=False):
        errs.append(f"{where}.interval_s: 必须在 [10, 86400] 秒之间")
    if not _is_num(chk.get("estimated_cost", 0.0), 0.0, 50.0, allow_float=True):
        errs.append(f"{where}.estimated_cost: 必须在 [0, 50] 之间")
    if not _is_num(chk.get("slow_ms", 0), 0, 900000, allow_float=False):
        errs.append(f"{where}.slow_ms: 必须在 [0, 900000] 毫秒之间")

    cfg = chk.get("config")
    if not isinstance(cfg, dict):
        errs.append(f"{where}.config: 必须是 JSON 对象")
        return errs
    _scan_secrets(cfg, f"{where}.config", errs)

    if ctype == "http_ping":
        _check_url_safe(cfg.get("url"), f"{where}.config.url", errs)
        if str(cfg.get("method", "GET")).upper() not in ("GET", "HEAD"):
            errs.append(f"{where}.config.method: http_ping 只允许 GET 或 HEAD")
    elif ctype == "sitemap_audit":
        explicit_urls = cfg.get("urls")
        if not (isinstance(explicit_urls, list) and explicit_urls):
            _check_url_safe(cfg.get("index_url") or cfg.get("url"), f"{where}.config.index_url", errs)
        if not _is_num(cfg.get("concurrency", 6), 1, 12, allow_float=False):
            errs.append(f"{where}.config.concurrency: 必须在 [1, 12] 之间")
        if not _is_num(cfg.get("max_urls", 1200), 1, 3000, allow_float=False):
            errs.append(f"{where}.config.max_urls: 必须在 [1, 3000] 之间")
    elif ctype == "proxy_probe":
        _check_url_safe(cfg.get("target_url") or cfg.get("url"), f"{where}.config.target_url", errs)
        pu = cfg.get("proxy_url")
        if not isinstance(pu, str) or not pu.strip():
            errs.append(f"{where}.config.proxy_url: 不能为空")
        elif "{{ENV:" not in pu:
            errs.append(f"{where}.config.proxy_url: 代理连接串严禁明文落盘，请使用 {{{{ENV:变量名}}}} 并在密钥库配置")
    elif ctype == "api_request":
        _check_url_safe(cfg.get("url"), f"{where}.config.url", errs)
        if str(cfg.get("method", "POST")).upper() not in ("GET", "POST", "PUT", "PATCH"):
            errs.append(f"{where}.config.method: 不支持的 HTTP 方法")
        sa = cfg.get("session_auth")
        if sa is not None:
            if not isinstance(sa, dict):
                errs.append(f"{where}.config.session_auth: 必须是 JSON 对象")
            else:
                _check_url_safe(sa.get("login_url"), f"{where}.config.session_auth.login_url", errs)
                tp = sa.get("token_path", "$.data.token")
                if not isinstance(tp, str) or not tp.startswith("$"):
                    errs.append(f"{where}.config.session_auth.token_path: 必须是合法 JSONPath")
    elif ctype == "api_async":
        sub = cfg.get("submit")
        poll = cfg.get("poll")
        if not isinstance(sub, dict) or not isinstance(poll, dict):
            errs.append(f"{where}.config: api_async 必须包含 submit 与 poll 对象")
        else:
            _check_url_safe(sub.get("url"), f"{where}.config.submit.url", errs)
            _check_url_safe(poll.get("url"), f"{where}.config.poll.url", errs)
            if not isinstance(sub.get("task_id_path"), str) or not sub["task_id_path"].startswith("$"):
                errs.append(f"{where}.config.submit.task_id_path: 必须是有效的 JSONPath（如 $.data.task_id）")
            # 单条输入防失控护栏
            sf = cfg.get("single_item_field")
            body = sub.get("body") if isinstance(sub.get("body"), dict) else {}
            if sf and sf in body:
                val = body[sf]
                if not isinstance(val, list) or len(val) != 1 or not isinstance(val[0], dict) or not val[0]:
                    errs.append(f"{where}.config.submit.body.{sf}: 异步监控强制单条输入（长度必须为 1）")
            elif "spider_parameters" in body:
                val = body["spider_parameters"]
                if not isinstance(val, list) or len(val) != 1 or not isinstance(val[0], dict) or not val[0]:
                    errs.append(f"{where}.config.submit.body.spider_parameters: 异步监控强制单条输入（长度必须为 1）")
    elif ctype == "browser_render":
        _check_url_safe(cfg.get("url"), f"{where}.config.url", errs)
        if not _is_num(cfg.get("min_text_len", 50), 0, 5000, allow_float=False):
            errs.append(f"{where}.config.min_text_len: 必须在 [0, 5000] 之间")

    # Stage 2 通用批量采样、响应体积、重复提醒与负责人字段校验
    if ctype in ("proxy_probe", "api_request"):
        if "batch_count" in cfg and not _is_num(cfg["batch_count"], 1, 50, allow_float=False):
            errs.append(f"{where}.config.batch_count: 必须在 [1, 50] 之间")
        if "batch_concurrency" in cfg and not _is_num(cfg["batch_concurrency"], 1, 20, allow_float=False):
            errs.append(f"{where}.config.batch_concurrency: 必须在 [1, 20] 之间")
        if "min_success_rate_pct" in cfg and not _is_num(cfg["min_success_rate_pct"], 1, 100, allow_float=True):
            errs.append(f"{where}.config.min_success_rate_pct: 必须在 [1, 100] 之间")
        if "confirm_rounds" in cfg and not _is_num(cfg["confirm_rounds"], 1, 5, allow_float=False):
            errs.append(f"{where}.config.confirm_rounds: 必须在 [1, 5] 之间")
    if ctype in ("http_ping", "proxy_probe", "api_request"):
        if cfg.get("min_bytes") is not None and not _is_num(cfg["min_bytes"], 0, 10_000_000, allow_float=False):
            errs.append(f"{where}.config.min_bytes: 必须是非负整数")
        if cfg.get("max_bytes") is not None and not _is_num(cfg["max_bytes"], 0, 10_000_000, allow_float=False):
            errs.append(f"{where}.config.max_bytes: 必须是非负整数")
    rm = chk.get("repeat_mode", "off")
    if rm not in ("off", "each_run", "interval"):
        errs.append(f"{where}.repeat_mode: 必须是 off / each_run / interval")
    if "repeat_interval_s" in chk and not _is_num(chk["repeat_interval_s"], 60, 86400, allow_float=False):
        errs.append(f"{where}.repeat_interval_s: 必须在 [60, 86400] 之间")
    if "async_retry_count" in chk and not _is_num(chk["async_retry_count"], 0, 3, allow_float=False):
        errs.append(f"{where}.async_retry_count: 必须在 [0, 3] 之间")
    return errs


def validate_project(proj: Any) -> list[str]:
    if not isinstance(proj, dict):
        return ["项目配置必须是 JSON 对象"]
    errs: list[str] = []
    pid = proj.get("id")
    if not isinstance(pid, str) or not SLUG_RE.match(pid):
        errs.append("project.id: 必须是 2-48 位小写字母/数字/._- 标识")
    if not isinstance(proj.get("name"), str) or not proj["name"].strip():
        errs.append("project.name: 必须是非空名称")
    if not isinstance(proj.get("enabled", True), bool):
        errs.append("project.enabled: 必须是 true/false")
    if not _is_num(proj.get("daily_budget_points", 0.0), 0.0, 10000.0, allow_float=True):
        errs.append("project.daily_budget_points: 必须在 [0, 10000] 之间")
    prefix = proj.get("notify_env_prefix", "DATAIFY_ALERT_")
    if not isinstance(prefix, str) or not ENV_PREFIX_RE.match(prefix):
        errs.append("project.notify_env_prefix: 必须是大写字母数字下划线且以 _ 结尾（如 PROJ_ALERT_）")
    th = proj.get("thresholds")
    if th is not None:
        if not isinstance(th, dict):
            errs.append("project.thresholds: 必须是对象")
        else:
            th_specs = {
                "consecutive_failures": (False, 1, 50),
                "api_window_s": (False, 60, 86400),
                "api_min_success_rate_pct": (True, 1, 100),
                "http5xx_consecutive": (False, 1, 50),
                "http5xx_max_ratio_pct": (True, 0, 99.9),
                "api_min_samples_for_ratio": (False, 0, 1000),
                "resolve_after_ok": (False, 1, 10),
                "browser_consecutive_failures": (False, 1, 10),
            }
            for tk, (is_f, lo, hi) in th_specs.items():
                if tk in th and not _is_num(th[tk], lo, hi, allow_float=is_f):
                    errs.append(f"project.thresholds.{tk}: 超出合法范围 [{lo}, {hi}]")
            if "isolate_auth_quota" in th and not isinstance(th["isolate_auth_quota"], bool):
                errs.append("project.thresholds.isolate_auth_quota: 必须是 true/false")
    checks = proj.get("checks", [])
    if not isinstance(checks, list):
        errs.append("project.checks: 必须是数组")
    else:
        seen: set[str] = set()
        for idx, chk in enumerate(checks):
            errs += validate_check(chk, f"checks[{idx}]")
            cid = chk.get("id") if isinstance(chk, dict) else None
            if cid:
                if cid in seen:
                    errs.append(f"checks[{idx}].id: 重复的监控项 ID {cid}")
                seen.add(cid)
    return errs


def _normalize_project(proj: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(proj)
    out.setdefault("description", "")
    out.setdefault("enabled", True)
    out.setdefault("daily_budget_points", 0.0)
    out.setdefault("notify_env_prefix", "DATAIFY_ALERT_")
    out.setdefault("public_status_enabled", False)
    out.setdefault("public_status_title", "")
    th = dict(DEFAULT_PROJECT_THRESHOLDS)
    if isinstance(out.get("thresholds"), dict):
        th.update(out["thresholds"])
    out["thresholds"] = th
    out.setdefault("checks", [])
    for c in out["checks"]:
        c.setdefault("group", "默认分组")
        c.setdefault("enabled", True)
        c.setdefault("interval_s", 120 if c.get("type") == "http_ping" else 900)
        c.setdefault("estimated_cost", 0.0)
        c.setdefault("slow_ms", 0)
        c.setdefault("notes", "")
        c.setdefault("owner_id", "")
        c.setdefault("repeat_mode", "off")
        c.setdefault("repeat_interval_s", 1800)
        c.setdefault("voice_escalation", False)
        c.setdefault("async_retry_count", 0)
    return out


def load_store(path: str | None = None) -> dict[str, Any]:
    path = resolve_projects_path(path)
    if not os.path.exists(path):
        return {
            "version": STORE_VERSION,
            "updated_at": None,
            "projects": [build_default_dataify_project()],
        }
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise ProjectError([f"{path}: 无法读取/解析（{e}）"]) from e
    if not isinstance(doc, dict) or not isinstance(doc.get("projects"), list):
        raise ProjectError([f"{path}: projects.json 结构非法"])
    doc["projects"] = [_normalize_project(p) for p in doc["projects"]]
    return doc


def save_store(store: dict[str, Any], path: str | None = None, now: float | None = None) -> dict[str, Any]:
    errs: list[str] = []
    seen_ids: set[str] = set()
    normalized_projects = []
    for p in store.get("projects", []):
        np = _normalize_project(p)
        errs += validate_project(np)
        if np["id"] in seen_ids:
            errs.append(f"重复的项目 ID：{np['id']}")
        seen_ids.add(np["id"])
        normalized_projects.append(np)
    if errs:
        raise ProjectError(errs)

    path = resolve_projects_path(path)
    doc = {
        "version": STORE_VERSION,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now)),
        "projects": normalized_projects,
    }
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".projects.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return doc


def get_project(pid: str, path: str | None = None) -> dict[str, Any] | None:
    store = load_store(path)
    for p in store["projects"]:
        if p["id"] == pid:
            return p
    return None


def create_project(data: dict[str, Any], path: str | None = None) -> dict[str, Any]:
    store = load_store(path)
    proj = _normalize_project(data)
    if any(p["id"] == proj["id"] for p in store["projects"]):
        raise ProjectError([f"项目 {proj['id']} 已存在"])
    store["projects"].append(proj)
    saved = save_store(store, path)
    return next(p for p in saved["projects"] if p["id"] == proj["id"])


def update_project(pid: str, patch: dict[str, Any], path: str | None = None) -> dict[str, Any]:
    store = load_store(path)
    for idx, p in enumerate(store["projects"]):
        if p["id"] == pid:
            merged = copy.deepcopy(p)
            for k in ("name", "description", "enabled", "daily_budget_points", "notify_env_prefix",
                      "public_status_enabled", "public_status_title"):
                if k in patch:
                    merged[k] = patch[k]
            if "thresholds" in patch and isinstance(patch["thresholds"], dict):
                merged["thresholds"].update(patch["thresholds"])
            store["projects"][idx] = merged
            saved = save_store(store, path)
            return saved["projects"][idx]
    raise ProjectError([f"项目 {pid} 不存在"])


def delete_project(pid: str, path: str | None = None) -> None:
    store = load_store(path)
    kept = [p for p in store["projects"] if p["id"] != pid]
    if len(kept) == len(store["projects"]):
        raise ProjectError([f"项目 {pid} 不存在"])
    if not kept:
        raise ProjectError(["至少保留 1 个项目，无法删除最后一个项目"])
    store["projects"] = kept
    save_store(store, path)


def upsert_check(pid: str, check_data: dict[str, Any], path: str | None = None,
                 *, create: bool = False) -> dict[str, Any]:
    store = load_store(path)
    for p in store["projects"]:
        if p["id"] == pid:
            checks = p["checks"]
            cid = check_data.get("id")
            idx = next((i for i, c in enumerate(checks) if c["id"] == cid), None)
            if create and idx is not None:
                raise ProjectError([f"项目 {pid} 中已存在监控项 {cid}"])
            if not create and idx is None:
                raise ProjectError([f"项目 {pid} 中不存在监控项 {cid}"])
            if idx is None:
                checks.append(copy.deepcopy(check_data))
            else:
                checks[idx] = copy.deepcopy(check_data)
            saved = save_store(store, path)
            sp = next(x for x in saved["projects"] if x["id"] == pid)
            return next(c for c in sp["checks"] if c["id"] == cid)
    raise ProjectError([f"项目 {pid} 不存在"])


def delete_check(pid: str, cid: str, path: str | None = None) -> None:
    store = load_store(path)
    for p in store["projects"]:
        if p["id"] == pid:
            before = len(p["checks"])
            p["checks"] = [c for c in p["checks"] if c["id"] != cid]
            if len(p["checks"]) == before:
                raise ProjectError([f"监控项 {cid} 不存在"])
            save_store(store, path)
            return
    raise ProjectError([f"项目 {pid} 不存在"])


def estimate_project_cost(proj: dict[str, Any]) -> dict[str, Any]:
    daily_total = 0.0
    items = []
    for c in proj.get("checks", []):
        enabled = bool(c.get("enabled", True))
        unit = float(c.get("estimated_cost", 0.0))
        interval_s = max(10, int(c.get("interval_s", 900)))
        runs = (86400.0 / interval_s) if enabled else 0.0
        day_cost = round(unit * runs, 4) if enabled else 0.0
        daily_total += day_cost
        items.append({
            "id": c["id"],
            "name": c["name"],
            "type": c["type"],
            "enabled": enabled,
            "unit_cost": unit,
            "runs_per_day": round(runs, 2),
            "daily_cost": day_cost,
        })
    daily_total = round(daily_total, 4)
    limit = float(proj.get("daily_budget_points", 0.0))
    return {
        "daily_total": daily_total,
        "monthly_total_30d": round(daily_total * 30.0, 2),
        "daily_budget_points": limit,
        "exceeds_budget": daily_total > limit + 1e-9 if limit > 0 else daily_total > 0,
        "items": items,
    }


def project_env_status(proj: dict[str, Any], *, env_map: dict[str, str] | None = None) -> dict[str, Any]:
    """只读检查该项目所有检查项引用的 {{ENV:...}} 变量以及通知通道环境变量就绪状态（绝不回显明文）。"""
    env = os.environ if env_map is None else env_map
    refs = find_env_refs(proj.get("checks", []))
    prefix = proj.get("notify_env_prefix", "DATAIFY_ALERT_")
    return {
        "referenced_vars": {name: bool(str(env.get(name, "")).strip()) for name in refs},
        "dingtalk_ready": bool(str(env.get(f"{prefix}DINGTALK_WEBHOOK", "")).strip()),
        "webhook_ready": bool(str(env.get(f"{prefix}WEBHOOK_URL", "")).strip()),
        "image_upload_ready": bool(str(env.get("MONITOR_IMAGE_UPLOAD_URL", "")).strip()),
        "llm_triage_ready": all(
            bool(str(env.get(k, "")).strip())
            for k in ("DATAIFY_TRIAGE_LLM_URL", "DATAIFY_TRIAGE_LLM_KEY", "DATAIFY_TRIAGE_LLM_MODEL")
        ),
    }
