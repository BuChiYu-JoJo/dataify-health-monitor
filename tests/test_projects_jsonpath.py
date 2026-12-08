"""JSONPath 提取器、环境变量模板渲染与多项目注册表校验测试。"""

from __future__ import annotations

import pytest

from dataify_monitor import projects as projmod
from dataify_monitor.jsonpath_lite import extract, find_env_refs, is_non_empty, render_template


def test_jsonpath_lite_extract_and_template():
    doc = {"code": 200, "data": [{"task_id": "t-1", "status": "Ready"}], "organic": [1, 2]}
    assert extract(doc, "$") == (True, doc)
    assert extract(doc, "$.code") == (True, 200)
    assert extract(doc, "$.data[0].status") == (True, "Ready")
    assert extract(doc, "$.data[5].status") == (False, None)
    assert is_non_empty(extract(doc, "$.organic")[1]) is True
    assert is_non_empty([]) is False

    tpl = {"headers": {"Authorization": "Bearer {{ENV:TEST_TOK}}"}, "body": {"ids": ["{{task_id}}"]}}
    assert find_env_refs(tpl) == ["TEST_TOK"]
    out, missing = render_template(tpl, env_map={"TEST_TOK": "abc"}, vars_map={"task_id": "tid-9"})
    assert missing == []
    assert out == {"headers": {"Authorization": "Bearer abc"}, "body": {"ids": ["tid-9"]}}

    _, missing2 = render_template(tpl, env_map={}, vars_map={})
    assert missing2 == ["TEST_TOK"]


def test_default_dataify_project_and_multi_project_crud(tmp_path):
    pfile = str(tmp_path / "projects.json")
    store = projmod.load_store(pfile)
    assert len(store["projects"]) == 1
    df = store["projects"][0]
    assert df["id"] == "dataify"
    types = {c["type"] for c in df["checks"]}
    assert {"http_ping", "api_request", "api_async", "browser_render"}.issubset(types)

    assert len(df["checks"]) == 84
    est = projmod.estimate_project_cost(df)
    assert est["daily_total"] == pytest.approx(6.6, abs=1e-4)
    assert est["exceeds_budget"] is False

    # 新建第二个通用项目并新增监控器
    p2 = projmod.create_project({
        "id": "shop-web", "name": "电商官网", "daily_budget_points": 0.0,
        "notify_env_prefix": "SHOP_ALERT_",
    }, pfile)
    assert p2["id"] == "shop-web"

    chk = projmod.upsert_check("shop-web", {
        "id": "l1.home", "name": "首页", "group": "门户", "type": "http_ping",
        "interval_s": 60, "config": {"url": "https://shop.example.com/"},
    }, pfile, create=True)
    assert chk["id"] == "l1.home"

    # 删除项目
    projmod.delete_project("shop-web", pfile)
    assert projmod.get_project("shop-web", pfile) is None
    # 不能删除最后一个项目
    with pytest.raises(projmod.ProjectError):
        projmod.delete_project("dataify", pfile)


@pytest.mark.parametrize("bad_check,expect_sub", [
    ({
        "id": "c1", "name": "泄露 bearer", "type": "api_request",
        "config": {"url": "https://api.example.com/x", "headers": {"Authorization": "Bearer secret_plaintext_123456"}},
    }, "敏感字段禁止明文存储"),
    ({
        "id": "c2", "name": "泄露 webhook", "type": "http_ping",
        "config": {"url": "https://oapi.dingtalk.com/robot/send?access_token=xyz"},
    }, "Webhook"),
    ({
        "id": "c3", "name": "异步多条输入", "type": "api_async",
        "config": {
            "single_item_field": "spider_parameters",
            "submit": {"url": "https://api.example.com/b", "task_id_path": "$.id",
                       "body": {"spider_parameters": [{"a": 1}, {"a": 2}]}},
            "poll": {"url": "https://api.example.com/s"},
        },
    }, "强制单条输入"),
])
def test_projects_rejects_plaintext_secrets_and_unsafe_async(tmp_path, bad_check, expect_sub):
    pfile = str(tmp_path / "projects.json")
    with pytest.raises(projmod.ProjectError) as ei:
        projmod.upsert_check("dataify", bad_check, pfile, create=True)
    assert expect_sub in str(ei.value)
