# PulseDeck → Universal Health Monitor 分批切流与退役操作手册

本手册用于在不产生重复扣费、不中断告警的前提下，将原 Dataify 专项监控平台 **PulseDeck**（`E:/develope/codex/Monitoring_platform`）平稳收口至新一代通用监控平台 **Universal Health Monitor（v1.5）**（`E:/developer/zcode/dataify-health-monitor`）。

---

## 1. 离线迁移包生成与成本核算

执行以下命令（对 PulseDeck 严格只读，不会修改旧库或启用任何计费监控）：

```powershell
Set-Location E:\developer\zcode\dataify-health-monitor
python tools\import_pulsedeck_catalog.py --output var\pulsedeck_migration_bundle.json
```

默认周期下的实测分批规模与满载日耗预估（生成包内全部监控项默认 `enabled: false`）：

| 切流批次 | 包含范围 | 监控数 | 默认周期 | 满载日耗预估（积分/天） | 负责人绑定覆盖 |
|---|---|---:|---:|---:|---:|
| **Batch 1** | 4 类代理批量采样（`20×5 @ 80%` + 2 轮 `watching`） | 4 | 300s (5m) | **0.0** | 4 / 4 |
| **Batch 2** | 25 个 SERP 全引擎（`no_cache=true`） | 25 | 1800s (30m) | **12.0** | 25 / 25 |
| **Batch 3a** | 82 个网页采集工具（异步 + 跨重启续查 + 失败重试链） | 82 | 7200s (2h) | **7.872** | 82 / 82 |
| **Batch 3b** | 3 个视频/音频文件采集（已裁剪为单 URL 防双倍扣费） | 3 | 14400s (4h) | **0.9** | 3 / 3 |
| **合计** | 全部迁移项（10 位技术负责人自动映射） | **114** | 错峰启动 | **20.772** | **114 / 114 (100%)** |

> 提示：如需调低 SERP / 采集日耗，可在生成时传入 `--serp-interval 3600 --web-scraper-interval 14400 --video-interval 28800`（总日耗可降至 ~10.4 积分/天），并同步在控制台「预算与密钥库」调高项目日预算硬上限。

---

## 2. 一次性导入（零扣费准备阶段）

1. **写入技术负责人目录（10 位负责人 + 钉钉 `userId`）**：
   ```powershell
   python tools\import_pulsedeck_catalog.py --apply-owners-db var\monitor.sqlite
   ```
   完成后可在控制台「成员与审计日志 → 技术负责人目录」核对名单。

2. **导入 114 条停用态监控器**：
   - 打开控制台「监控器管理 → 导入」；
   - 粘贴 `var/pulsedeck_migration_bundle.json` 内容，保持勾选「导入后默认置为停用」，点击「校验并导入」。

3. **核对加密密钥库（Secrets Vault）**：
   - 在「预算与密钥库」确认 `DATAIFY_CANARY_TOKEN`、4 个代理连接串（`DATAIFY_PROXY_*`）、钉钉 Webhook/加签密钥与 AI LLM 配置均为绿色已配置状态；
   - 点击「发送测试推送」确认新平台告警群连通正常。

---

## 3. 三批次切流与验收顺序（严守零重复扣费）

### Batch 1：代理批量成功率（4 项 · 0 积分）
1. 在新平台「监控器管理」按分组筛选 `代理批量成功率`，多选 4 项 → 点击「批量启用」；
2. 观察 **7 天**：核对 20×5 采样成功率曲线、`watching` 观察态防抖及钉钉 `@负责人` 准确性；
3. 验收一致后，在 PulseDeck 后台停用对应的 4 条代理批量任务。

### Batch 2：25 个 SERP 引擎（12.0 积分/天，可按需改周期）
1. 在新平台按分组筛选 `SERP 全引擎`，先挑选 3 个代表引擎（如 Google / Bing / Google Maps）单次试跑确认响应解析与断言正常；
2. 确认「预算与密钥库」日预算上限覆盖当前日耗后，批量启用全部 25 项（调度器启动会自动 300s 均匀错峰打散，无并发风暴）；
3. 同时**立即在 PulseDeck 后台停用旧 SERP 任务**（避免双跑扣双份积分）；观察 **7 天**。

### Batch 3：85 个网页 & 视频采集工具（8.772 积分/天）
1. 先按平台分组抽测 5 个代表采集工具（Amazon / TikTok / YouTube / LinkedIn / Instagram）单次试跑；
2. 确认无误后分 2~3 子批启用新平台异步采集项，并同步停用 PulseDeck 对应旧任务；
3. 验证进程重启后 `inflight_tasks` 自动续查未终结 `task_id` 且不重复扣费，稳定运行 **14 天**。

---

## 4. PulseDeck 正式退役归档

当 Batch 1~3 全部稳定运行且团队已通过新平台（含匿名脱敏状态页 `/status/dataify`、Admin/Viewer 多用户权限与操作审计）日常值守后：
1. 对 PulseDeck 生产 MySQL 数据库执行最终全量 `mysqldump` 备份并归档留存；
2. 停止 PulseDeck 后端调度与 Web 容器；
3. 将原 PulseDeck 仓库标记为只读归档状态，全团队监控统一收口至 Universal Health Monitor。
