"""检查目录：只含关键路径，不扩覆盖、不编造路径。"""

from dataify_monitor.catalog import API, CATALOG, LIVE_NONE, LIVE_REACHABILITY, PAGE, by_id

PAGES = {c.url for c in CATALOG if c.kind == PAGE}


def test_page_list_exact():
    www = ["/", "/products", "/products/search", "/products/extract", "/products/map",
           "/products/serp-api", "/products/web-scraper", "/products/scrapers",
           "/products/universal-scraping", "/products/video-scraping",
           "/products/video-search", "/products/proxies", "/products/dataset",
           "/products/dataset/store", "/pricing", "/mcp"]
    doc = ["/", "/llms.txt", "/9576930m0", "/8551317m0", "/8850525m0", "/8826827m0",
           "/8541042m0", "/9748777m0", "/9299688m0", "/8824839m0", "/8826798m0"]
    dash = ["/", "/login", "/register", "/quick-start", "/dashboard/quick-start",
            "/mcp-config", "/web-api?tool=search", "/dashboard/api-store",
            "/video-api/collect"]
    expected = ({"https://www.dataify.com" + p for p in www}
                | {"https://doc.dataify.com" + p for p in doc}
                | {"https://dashboard.dataify.com" + p for p in dash})
    assert PAGES == expected
    assert len([c for c in CATALOG if c.kind == PAGE]) == 36


def test_no_out_of_scope_urls():
    banned = ["dataify-dev.com", "/zh/", "/settings", "/news", "/blog", "/careers",
              "/legal", "/privacy", "/terms", "/scrapers/store", "/pricing/"]
    for c in CATALOG:
        for b in banned:
            assert not (c.url and b in c.url), (c.id, b)


def test_quick_start_both_listed_and_flagged_unconfirmed():
    for cid in ("page.dash.quick-start", "page.dash.dashboard.quick-start"):
        assert "未确认为同一页" in by_id()[cid].notes


def test_api_catalog_registered():
    api = {c.id: c for c in CATALOG if c.kind == API}
    must = ["api.webapi.search", "api.webapi.extract", "api.webapi.map", "api.serp.request",
            "api.scraping.builder", "api.scraping.tasks_status", "api.scraping.tasks_list",
            "api.scraping.tasks_download", "api.scraping.get_latest_task_status",
            "api.video.builder", "api.unlocker.request", "api.mcp.http", "api.mcp.sse",
            "api.proxy.ingress", "api.watch.jobs_create", "api.watch.jobs_delete",
            "api.watch.jobs_resume", "api.watch.jobs_pause", "api.watch.jobs_list",
            "api.watch.jobs_update", "api.watch.checks_list"]
    assert sorted(api) == sorted(must)
    assert api["api.webapi.search"].url == "https://aiwebapi.dataify.com/search"
    assert api["api.serp.request"].url == "https://scraperapi.dataify.com/request"
    assert api["api.unlocker.request"].url == "https://webunlocker.dataify.com/request"
    assert api["api.mcp.http"].extra["protocol_methods"] == ["tools/list", "tools/call"]
    assert "?platform=1" in api["api.video.builder"].notes


def test_unconfirmed_hosts_not_guessed():
    for cid in ("api.scraping.tasks_status", "api.scraping.tasks_list",
                "api.scraping.get_latest_task_status"):
        c = by_id()[cid]
        assert c.url is None and not c.host_confirmed and c.live == LIVE_NONE
        assert "Host 未确认" in c.notes
    dl = by_id()["api.scraping.tasks_download"]
    assert dl.extra["host"] == "api.dataify.com" and dl.live == LIVE_NONE


def test_write_endpoints_and_proxy_are_fixture_only():
    for op in ("create", "delete", "resume", "pause", "update"):
        c = by_id()[f"api.watch.jobs_{op}"]
        assert c.writes and c.live == LIVE_NONE
    p = by_id()["api.proxy.ingress"]
    assert p.url is None and p.live == LIVE_NONE
    for c in CATALOG:
        if c.live == LIVE_REACHABILITY:
            assert not c.writes and c.host_confirmed and c.url


def test_web_monitor_api_not_used_as_probe_backend():
    # 网页监控 API 是被监控产品；任何检查都不通过它去拨测别的目标
    for c in CATALOG:
        if c.url and "/watch/" in c.url:
            assert c.line == "网页监控 API"
            assert c.reach_body in (None, b"")
