# 配置前端自检摘要

时间：2026-12-01 15:28–15:39 Asia/Singapore（UTC+8）

## 完成了什么

在已落地 CLI 之上补了只给内部用的配置前端：覆盖文件叠在内置 57 项目录与已拍阈值默认上；可启停已登记项、在已确认 Host 内改 URL/备注、调整这一套已拍数字；`catalog` / `probe` / `evaluate` / `loop` / `ui` 读同一份有效配置。非法改配被拒绝且不落盘。

## 怎么验证

- `.venv/bin/pytest -q`：230 passed in 6.41s（退出码 0）。
- `verification/frontend/run_closed_loop.py`：前端 API 改配 → CLI catalog/evaluate 与 `probe.select()` 生效；非法改配 400 且文件不变；停掉前端后 CLI 仍读同一份配置。未改 `var/` 既有账本。

## 产物路径

- 代码：`dataify_monitor/config.py`、`ui.py`；改动 `cli.py`、`evaluator.py`、`engine.py`；测试 `tests/test_config.py`、`tests/test_ui.py`、`tests/conftest.py`。
- 说明：`README.md`，`VERIFICATION.md` 第 7 节（第 1–6 节未改写）。
- 闭环记录：`verification/frontend/`。
- agy 日志：`agy-frontend.log`（15:36:34 额度耗尽，退出码 3，未换模型）。

## 如何启动前端

`.venv/bin/python -m dataify_monitor ui` → `http://127.0.0.1:8765/`（只绑回环）。部署位置与访问入口、访问控制仍未拍，本刀不定。

## 刻意未做

向客户露出、替代 CLI、通知通道、改写已拍默认、按线定数、扩大目录、凭证管理、运维控制台、鉴权与部署方案。
