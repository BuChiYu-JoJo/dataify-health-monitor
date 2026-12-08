"""Stage 3 测试：PulseDeck 离线只读目录导入工具（合法性、单条裁剪、默认关闭、负责人最长前缀匹配、零明文凭据）。"""

from __future__ import annotations

import json
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from dataify_monitor import projects as projmod
from dataify_monitor.templates_store import import_project_checks_bundle
from tools.import_pulsedeck_catalog import build_migration_bundle, main as importer_main

REAL_PULSEDECK_DIR = r"E:\develope\codex\Monitoring_platform\doc\dataify-direct-api"
REAL_OWNERS_CSV = r"E:\develope\codex\Monitoring_platform\docs\TECHNICAL_OWNER_MAPPING_20261110.csv"


def test_importer_hermetic_trim_single_param_owner_prefix_and_bundle_import(tmp_path):
    src = tmp_path / "catalog"
    src.mkdir()

    (src / "serp_engines_catalog.json").write_text(json.dumps([
        {
            "group": "google",
            "engine": "google_maps",
            "name": "谷歌地图",
            "crawler_id": 108,
            "price_per_1000": 0.01,
            "default_request": {"engine": "google_maps", "q": "coffee", "json": "1"},
        }
    ]), encoding="utf-8")

    (src / "web_scraper_catalog.json").write_text(json.dumps([
        {
            "name": "YouTube 视频帖子",
            "spider_name": "youtube.com",
            "spider_id": "youtube_video-post_by-url",
            "spider_parameters": {"url": "https://www.youtube.com/watch?v=abc"},
        },
        {
            "name": "YouTube 频道",
            "spider_name": "youtube.com",
            "spider_id": "youtube_channel_by-url",
            "spider_parameters": {"url": "https://www.youtube.com/@demo"},
        },
    ]), encoding="utf-8")

    # 故意放 2 条 URL，验证导入工具强制裁剪为单条（长度=1）防失控扣费
    (src / "video_collection_catalog.json").write_text(json.dumps([
        {
            "name": "YouTube 视频文件采集",
            "spider_name": "youtube.com",
            "spider_id": "youtube_video_by-url",
            "spider_parameters": [
                {"url": "https://www.youtube.com/watch?v=first"},
                {"url": "https://www.youtube.com/watch?v=second"},
            ],
            "spider_universal": {"resolution": ">=360p"},
        }
    ]), encoding="utf-8")

    csv_path = tmp_path / "owners.csv"
    csv_path.write_text(
        "owner_name,dingtalk_user_id,rule_type,match_key,monitor_types,notes\n"
        "SERP负责人,uid_serp,monitor_type,serp,serp,\n"
        "代理负责人,uid_proxy,monitor_type,proxy_rate,proxy_rate,\n"
        "视频帖子专员,uid_yt_post,spider_prefix,youtube_video-post_,web_scraper;video_collection,\n"
        "YouTube通用专员,uid_yt_all,spider_prefix,youtube_,web_scraper;video_collection,\n",
        encoding="utf-8",
    )

    bundle = build_migration_bundle(str(src), owners_csv=str(csv_path))
    checks = {c["id"]: c for c in bundle["checks"]}
    assert bundle["summary"]["total_checks"] == 4 + 1 + 2 + 1
    assert all(c["enabled"] is False for c in bundle["checks"])

    # 验证单条裁剪
    vid = next(c for c in bundle["checks"] if c["id"].startswith("l2.pd.vid."))
    assert len(vid["config"]["submit"]["body"]["spider_parameters"]) == 1
    assert vid["config"]["submit"]["body"]["spider_parameters"][0]["url"] == "https://www.youtube.com/watch?v=first"

    # 验证最长前缀匹配优先：youtube_video-post_ 归属 uid_yt_post，youtube_channel_ 归属 uid_yt_all
    owners_by_id = {o["id"]: o for o in bundle["owners"]}
    yt_post = next(c for c in bundle["checks"] if "youtube_video-post" in c["id"])
    yt_chan = next(c for c in bundle["checks"] if "youtube_channel" in c["id"])
    assert owners_by_id[yt_post["owner_id"]]["dingtalk_user_id"] == "uid_yt_post"
    assert owners_by_id[yt_chan["owner_id"]]["dingtalk_user_id"] == "uid_yt_all"

    # 端到端通过 templates_store 导入到隔离 projects.json
    proj_file = str(tmp_path / "projects.json")
    projmod.create_project({"id": "mig", "name": "迁移测试"}, proj_file)
    res = import_project_checks_bundle("mig", bundle["checks"], projects_path=proj_file, default_disabled=True)
    assert res["created"] == len(checks)


@pytest.mark.skipif(not os.path.isdir(REAL_PULSEDECK_DIR), reason="PulseDeck catalog dir not present")
def test_importer_against_real_pulsedeck_110_tools(tmp_path):
    out_file = tmp_path / "real_bundle.json"
    rc = importer_main([
        "--source-dir", REAL_PULSEDECK_DIR,
        "--owners-csv", REAL_OWNERS_CSV,
        "--output", str(out_file),
    ])
    assert rc == 0 and out_file.is_file()
    bundle = json.loads(out_file.read_text(encoding="utf-8"))
    s = bundle["summary"]
    assert s["batch_1_proxy"]["count"] == 4
    assert s["batch_2_serp"]["count"] == 25
    assert s["batch_3_web_scraper"]["count"] == 82
    assert s["batch_3_video_collection"]["count"] == 3
    assert s["total_checks"] == 114
    assert s["default_enabled"] is False
    assert s["owners_count"] >= 5
    assert s["checks_with_owner"] >= 100
    assert all(c["enabled"] is False for c in bundle["checks"])
