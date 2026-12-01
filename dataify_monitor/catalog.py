"""检查目录：只登记草案已列的客户可感知关键路径。

kind:
  page  页面类（1 分钟一次，连续 3 次失败告警，不用百分比）
  api   接口类（5 分钟窗口成功率 <80% 或连续 3 次失败；HTTP 5xx 连续 3 次或窗口占比 >1%）

live（本轮允许的真实探测方式）:
  page_get      无登录 HTTP GET
  reachability  无凭证可达性探测（不带 Authorization，空/非法最小请求体）
  none          只登记 + 夹具/阈值验证，禁止 live
"""

from __future__ import annotations

from dataclasses import dataclass, field

PAGE = "page"
API = "api"

LIVE_PAGE_GET = "page_get"
LIVE_REACHABILITY = "reachability"
LIVE_NONE = "none"


@dataclass(frozen=True)
class Check:
    id: str
    kind: str
    line: str  # 产品线 / 站点
    name: str
    url: str | None  # None = Host 或完整路径未确认，不拼接
    method: str = "GET"
    live: str = LIVE_NONE
    host_confirmed: bool = True
    writes: bool = False  # 有写副作用的接口，永远禁止 live
    reach_body: bytes | None = None  # reachability 时的最小请求体
    reach_headers: tuple[tuple[str, str], ...] = ()
    notes: str = ""
    extra: dict = field(default_factory=dict, compare=False, hash=False)


WWW = "https://www.dataify.com"
DOC = "https://doc.dataify.com"
DASH = "https://dashboard.dataify.com"


def _page(cid: str, line: str, name: str, url: str, notes: str = "") -> Check:
    return Check(id=cid, kind=PAGE, line=line, name=name, url=url,
                 method="GET", live=LIVE_PAGE_GET, notes=notes)


_WWW_PAGES = [
    ("home", "首页", "/"),
    ("products", "产品枢纽", "/products"),
    ("products.search", "产品页 search", "/products/search"),
    ("products.extract", "产品页 extract", "/products/extract"),
    ("products.map", "产品页 map", "/products/map"),
    ("products.serp-api", "产品页 SERP API", "/products/serp-api"),
    ("products.web-scraper", "产品页 Web Scraper", "/products/web-scraper"),
    ("products.scrapers", "产品页 Scrapers", "/products/scrapers"),
    ("products.universal-scraping", "产品页 Universal Scraping", "/products/universal-scraping"),
    ("products.video-scraping", "产品页 Video Scraping", "/products/video-scraping"),
    ("products.video-search", "产品页 Video Search", "/products/video-search"),
    ("products.proxies", "产品页 Proxies", "/products/proxies"),
    ("dataset", "数据集商店", "/products/dataset"),
    ("dataset.store", "数据集商店 store", "/products/dataset/store"),
    ("pricing", "定价", "/pricing"),
    ("mcp", "MCP", "/mcp"),
]

_DOC_PAGES = [
    ("home", "文档站首页", "/"),
    ("llms-txt", "llms.txt", "/llms.txt"),
    ("intro.web-api", "Web API 简介", "/9576930m0"),
    ("intro.serp", "SERP 简介", "/8551317m0"),
    ("intro.web-scraping", "网页采集简介", "/8850525m0"),
    ("intro.video", "视频采集简介", "/8826827m0"),
    ("intro.unlocker", "Unlocker 简介", "/8541042m0"),
    ("intro.web-monitor", "网页监控简介", "/9748777m0"),
    ("intro.mcp", "MCP 简介", "/9299688m0"),
    ("intro.getting-started", "新手指南 / Token", "/8824839m0"),
    ("intro.public-api", "公共 API", "/8826798m0"),
]

_QS_NOTE = "Quick Start 两种写法均列为检查；路径未确认为同一页"
_DASH_PAGES = [
    ("home", "仪表盘根", "/", ""),
    ("login", "登录页", "/login", ""),
    ("register", "注册页", "/register", ""),
    ("quick-start", "Quick Start（写法 A）", "/quick-start", _QS_NOTE),
    ("dashboard.quick-start", "Quick Start（写法 B）", "/dashboard/quick-start", _QS_NOTE),
    ("mcp-config", "MCP 配置", "/mcp-config", ""),
    ("web-api.search", "Web API 工具 search", "/web-api?tool=search", ""),
    ("api-store", "API Store", "/dashboard/api-store", ""),
    ("video-api.collect", "视频采集", "/video-api/collect", ""),
]

_EMPTY_JSON = (("Content-Type", "application/json"),)
_MCP_INIT = (
    b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":'
    b'{"protocolVersion":"2025-03-26","capabilities":{},'
    b'"clientInfo":{"name":"DataifyHealthMonitor","version":"0.1"}}}'
)


def _api(cid: str, line: str, name: str, url: str | None, **kw) -> Check:
    return Check(id=cid, kind=API, line=line, name=name, url=url, **kw)


def _reach_post(cid: str, line: str, name: str, url: str, notes: str = "") -> Check:
    # 无凭证 + 空请求体：预期 401/403/4xx，不可能产生任务或计费
    return _api(cid, line, name, url, method="POST", live=LIVE_REACHABILITY,
                reach_body=b"", reach_headers=_EMPTY_JSON, notes=notes)


def build_catalog() -> list[Check]:
    checks: list[Check] = []
    for cid, name, path in _WWW_PAGES:
        checks.append(_page(f"page.www.{cid}", "官网", name, WWW + path))
    for cid, name, path in _DOC_PAGES:
        checks.append(_page(f"page.doc.{cid}", "文档站", name, DOC + path))
    for cid, name, path, note in _DASH_PAGES:
        checks.append(_page(f"page.dash.{cid}", "仪表盘", name, DASH + path,
                            notes=("不登录，只探测能否打开。" + note).strip()))

    aw = "https://aiwebapi.dataify.com"
    sc = "https://scraperapi.dataify.com"
    checks += [
        _reach_post("api.webapi.search", "Web API", "search", aw + "/search"),
        _reach_post("api.webapi.extract", "Web API", "extract", aw + "/extract"),
        _reach_post("api.webapi.map", "Web API", "map", aw + "/map"),
        _reach_post("api.serp.request", "SERP API", "request", sc + "/request"),
        _reach_post("api.scraping.builder", "网页采集 API", "builder", sc + "/builder",
                    notes="无凭证空请求体，仅探可达性，不得产生任务"),
        _api("api.scraping.tasks_status", "网页采集 API", "tasks_status", None,
             host_confirmed=False, notes="Host 未确认；live 禁止猜 Host"),
        _api("api.scraping.tasks_list", "网页采集 API", "tasks_list", None,
             host_confirmed=False, notes="Host 未确认；live 禁止猜 Host"),
        _api("api.scraping.get_latest_task_status", "网页采集 API",
             "get_latest_task_status", None, host_confirmed=False,
             notes="Host 未确认；live 禁止猜 Host"),
        _api("api.scraping.tasks_download", "网页采集 API", "tasks_download", None,
             host_confirmed=True, extra={"host": "api.dataify.com"},
             notes="仅 download 页给出 Host api.dataify.com；方法/完整路径本目录不拼接，本轮不 live"),
        _api("api.video.builder", "视频采集 API", "builder", sc + "/builder",
             method="POST", live=LIVE_NONE,
             notes="文档另有 ?platform=1 写法；与网页采集 builder 同 URL，可达性不重复打；"
                   "任务查询是否复用网页采集接口未确认"),
        _reach_post("api.unlocker.request", "通用采集 / Unlocker", "request",
                    "https://webunlocker.dataify.com/request"),
        _api("api.mcp.http", "MCP", "Streamable HTTP /mcp", "https://mcp.dataify.com/mcp",
             method="POST", live=LIVE_REACHABILITY, reach_body=_MCP_INIT,
             reach_headers=(("Content-Type", "application/json"),
                            ("Accept", "application/json, text/event-stream")),
             extra={"protocol_methods": ["tools/list", "tools/call"]},
             notes="live 只发 initialize（无凭证），禁止 tools/call 业务工具与账户/统计类工具"),
        _api("api.mcp.sse", "MCP", "SSE /sse（按需）", "https://mcp.dataify.com/sse",
             method="GET", live=LIVE_REACHABILITY,
             reach_headers=(("Accept", "text/event-stream"),),
             notes="只读响应头即关闭连接"),
        _api("api.proxy.ingress", "代理", "客户发流量所依赖的入口连通", None,
             extra={"doc_examples": ["dataify.top", "dataify.vip", "静态 ip:port"]},
             notes="文档示例入口非唯一保证入口；本轮未购买，禁止实连付费代理，只做夹具/阈值验证"),
    ]
    for op, writes in [("create", True), ("delete", True), ("resume", True),
                       ("pause", True), ("update", True)]:
        checks.append(_api(f"api.watch.jobs_{op}", "网页监控 API", f"watch/jobs/{op}",
                           aw + f"/watch/jobs/{op}", method="POST", live=LIVE_NONE,
                           writes=writes, notes="写操作，禁止 live"))
    checks.append(_reach_post("api.watch.jobs_list", "网页监控 API", "watch/jobs/list",
                              aw + "/watch/jobs/list", notes="list 类，仅无凭证探可达性"))
    checks.append(_reach_post("api.watch.checks_list", "网页监控 API", "watch/checks/list",
                              aw + "/watch/checks/list", notes="list 类，仅无凭证探可达性"))
    _validate(checks)
    return checks


def _validate(checks: list[Check]) -> None:
    ids = [c.id for c in checks]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate check id")
    for c in checks:
        if c.kind not in (PAGE, API):
            raise ValueError(c.id)
        if c.kind == PAGE and c.live != LIVE_PAGE_GET:
            raise ValueError(c.id)
        if c.live == LIVE_PAGE_GET and (c.kind != PAGE or c.method != "GET"):
            raise ValueError(c.id)
        if c.live != LIVE_NONE and (c.writes or not c.host_confirmed or not c.url):
            raise ValueError(f"unsafe live config: {c.id}")
        if c.url and "dataify-dev.com" in c.url:
            raise ValueError(f"test env out of scope: {c.id}")


CATALOG = build_catalog()


def by_id(checks: list[Check] | None = None) -> dict[str, Check]:
    return {c.id: c for c in (checks or CATALOG)}
