import { useEffect, useState } from "react";
import { BellRing, CheckCircle2, KeyRound, Lock, Save, ShieldCheck, Trash2, Wrench } from "lucide-react";
import { api } from "../api";
import type { ProjectOverview, ProjectThresholds } from "../types";

interface Props {
  overview: ProjectOverview;
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
}

type NumericThresholdKey = Exclude<keyof ProjectThresholds, "isolate_auth_quota">;

const THRESHOLD_META: Array<{ key: NumericThresholdKey; label: string; unit: string; min: number; max: number }> = [
  { key: "consecutive_failures", label: "连续失败触发告警", unit: "次", min: 1, max: 20 },
  { key: "api_window_s", label: "API 成功率统计窗口", unit: "秒", min: 60, max: 3600 },
  { key: "api_min_success_rate_pct", label: "API 最低成功率阈值", unit: "%", min: 1, max: 100 },
  { key: "api_min_samples_for_ratio", label: "比率规则最少样本数", unit: "次", min: 1, max: 100 },
  { key: "http5xx_consecutive", label: "HTTP 5xx 连续触发次数", unit: "次", min: 1, max: 20 },
  { key: "http5xx_max_ratio_pct", label: "HTTP 5xx 最大占比阈值", unit: "%", min: 0, max: 100 },
  { key: "browser_consecutive_failures", label: "L3 渲染连续失败次数", unit: "次", min: 1, max: 10 },
  { key: "resolve_after_ok", label: "连续正常自动恢复次数", unit: "次", min: 1, max: 10 },
];

const CAT_LABELS: Record<string, string> = {
  probe: "探针鉴权与代理凭据",
  notify: "告警通知通道（钉钉 / Webhook）",
  llm: "AI 双层归因摘要（LLM）",
  image: "L3 截图公网图床",
  custom: "自定义变量",
};

export function SettingsPage({ overview, isAdmin, onRefresh }: Props) {
  const { project, secrets, vault_status } = overview;

  const [name, setName] = useState(project.name);
  const [desc, setDesc] = useState(project.description || "");
  const [budget, setBudget] = useState(project.daily_budget_points);
  const [prefix, setPrefix] = useState(project.notify_env_prefix);
  const [publicEnabled, setPublicEnabled] = useState(Boolean(project.public_status_enabled));
  const [publicTitle, setPublicTitle] = useState(project.public_status_title || "");
  const [thresholds, setThresholds] = useState<ProjectThresholds>(project.thresholds);
  const [savingProj, setSavingProj] = useState(false);
  const [projMsg, setProjMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [secretDrafts, setSecretDrafts] = useState<Record<string, string>>({});
  const [customName, setCustomName] = useState("");
  const [customVal, setCustomVal] = useState("");
  const [secretBusy, setSecretBusy] = useState<string | null>(null);
  const [secretMsg, setSecretMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [notifyBusy, setNotifyBusy] = useState(false);
  const [notifyMsg, setNotifyMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [cleanupBusy, setCleanupBusy] = useState(false);
  const [cleanupMsg, setCleanupMsg] = useState<string | null>(null);

  useEffect(() => {
    setName(project.name);
    setDesc(project.description || "");
    setBudget(project.daily_budget_points);
    setPrefix(project.notify_env_prefix);
    setPublicEnabled(Boolean(project.public_status_enabled));
    setPublicTitle(project.public_status_title || "");
    setThresholds(project.thresholds);
    setProjMsg(null);
    setNotifyMsg(null);
  }, [
    project.id,
    project.name,
    project.description,
    project.daily_budget_points,
    project.notify_env_prefix,
    project.public_status_enabled,
    project.public_status_title,
    project.thresholds,
  ]);

  async function saveProjectSettings() {
    setSavingProj(true);
    setProjMsg(null);
    try {
      await api.updateProject(project.id, {
        name: name.trim(),
        description: desc.trim(),
        daily_budget_points: Number(budget) || 0,
        notify_env_prefix: prefix.trim(),
        public_status_enabled: publicEnabled,
        public_status_title: publicTitle.trim(),
        thresholds,
      });
      await onRefresh();
      setProjMsg({ ok: true, text: "项目预算与判定阈值已保存生效" });
    } catch (e) {
      setProjMsg({ ok: false, text: e instanceof Error ? e.message : "保存失败" });
    } finally {
      setSavingProj(false);
    }
  }

  async function saveOneSecret(varName: string, val: string) {
    if (!val.trim()) return;
    setSecretBusy(varName);
    setSecretMsg(null);
    try {
      await api.setSecret(project.id, varName, val.trim());
      setSecretDrafts((d) => ({ ...d, [varName]: "" }));
      await onRefresh();
      setSecretMsg({ ok: true, text: `${varName} 已加密写入 Secrets Vault 并即时热生效` });
    } catch (e) {
      setSecretMsg({ ok: false, text: e instanceof Error ? e.message : "写入失败" });
    } finally {
      setSecretBusy(null);
    }
  }

  async function deleteOneSecret(varName: string) {
    if (!confirm(`确认从密钥库中删除 ${varName}？`)) return;
    setSecretBusy(varName);
    setSecretMsg(null);
    try {
      await api.deleteSecret(project.id, varName);
      await onRefresh();
      setSecretMsg({ ok: true, text: `${varName} 已删除` });
    } catch (e) {
      setSecretMsg({ ok: false, text: e instanceof Error ? e.message : "删除失败" });
    } finally {
      setSecretBusy(null);
    }
  }

  async function addCustomSecret() {
    if (!customName.trim() || !customVal.trim()) return;
    await saveOneSecret(customName.trim().toUpperCase(), customVal.trim());
    setCustomName("");
    setCustomVal("");
  }

  async function handleTestNotify() {
    setNotifyBusy(true);
    setNotifyMsg(null);
    try {
      const r = await api.testNotify(project.id);
      setNotifyMsg({ ok: true, text: `测试推送成功（通道：${r.channel || "default"}）${r.detail ? ` · ${r.detail}` : ""}` });
    } catch (e) {
      setNotifyMsg({ ok: false, text: e instanceof Error ? e.message : "测试推送失败" });
    } finally {
      setNotifyBusy(false);
    }
  }

  async function handleCleanup() {
    setCleanupBusy(true);
    setCleanupMsg(null);
    try {
      const r = await api.runCleanup(30, 14);
      const s = r.stats;
      setCleanupMsg(
        `清理完成：探针记录 ${s.probe_results_deleted || 0} 条、告警历史 ${s.outbox_deleted || 0} 条、审计 ${
          s.audit_logs_deleted || 0
        } 条、过期截图 ${s.screenshots_deleted || 0} 张`
      );
    } catch (e) {
      setCleanupMsg(e instanceof Error ? e.message : "清理失败");
    } finally {
      setCleanupBusy(false);
    }
  }

  const groupedSecrets = ["probe", "notify", "llm", "image", "custom"]
    .map((cat) => ({ cat, items: secrets.filter((s) => s.category === cat) }))
    .filter((g) => g.items.length > 0);

  return (
    <div className="space-y-6">
      {/* 1. 项目基础配置、预算与阈值 */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">项目预算与告警判定阈值</h3>
            <p className="text-xs text-slate-500 mt-0.5">
              今日已耗 {project.budget_today.spent_points} / 上限 {project.daily_budget_points} 积分（满载预估 {project.estimate.daily_total} 积分/天）
            </p>
          </div>
          {isAdmin && (
            <button
              onClick={saveProjectSettings}
              disabled={savingProj}
              className="px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg inline-flex items-center gap-1.5 disabled:opacity-60"
            >
              <Save className="w-3.5 h-3.5" /> {savingProj ? "保存中…" : "保存配置"}
            </button>
          )}
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
          <div>
            <label className="block font-medium text-slate-700 mb-1">项目名称</label>
            <input
              type="text"
              disabled={!isAdmin}
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg disabled:bg-slate-50"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">每日积分硬上限</label>
            <input
              type="number"
              min={0}
              step="0.5"
              disabled={!isAdmin}
              value={budget}
              onChange={(e) => setBudget(Number(e.target.value))}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg disabled:bg-slate-50"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">通知环境变量前缀</label>
            <input
              type="text"
              disabled={!isAdmin}
              value={prefix}
              onChange={(e) => setPrefix(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg font-mono disabled:bg-slate-50"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-700 mb-1">项目说明</label>
            <input
              type="text"
              disabled={!isAdmin}
              value={desc}
              onChange={(e) => setDesc(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg disabled:bg-slate-50"
            />
          </div>
        </div>

        {/* 脱敏公开状态页配置 */}
        <div className="bg-indigo-50/60 border border-indigo-200/70 rounded-xl p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex flex-wrap items-center gap-3">
            <label className="inline-flex items-center gap-2 font-medium text-indigo-950 cursor-pointer">
              <input
                type="checkbox"
                disabled={!isAdmin}
                checked={publicEnabled}
                onChange={(e) => setPublicEnabled(e.target.checked)}
                className="rounded border-indigo-300 text-indigo-600"
              />
              启用脱敏公开状态页（匿名只读，严格白名单不泄露内部 URL/报错/凭据）
            </label>
            <input
              type="text"
              disabled={!isAdmin || !publicEnabled}
              value={publicTitle}
              onChange={(e) => setPublicTitle(e.target.value)}
              placeholder={`对外标题（默认：${project.name}）`}
              className="w-56 px-2.5 py-1.5 bg-white border border-indigo-200 rounded-lg disabled:bg-slate-100"
            />
          </div>
          {project.public_status_enabled && (
            <a
              href={`/status/${encodeURIComponent(project.id)}`}
              target="_blank"
              rel="noreferrer"
              className="px-3 py-1.5 bg-white border border-indigo-200 text-indigo-700 font-medium rounded-lg hover:bg-indigo-100"
            >
              打开公开状态页 (/status/{project.id})
            </a>
          )}
        </div>

        <div className="pt-2">
          <div className="text-xs font-semibold text-slate-700 mb-2.5">9 项告警判定与恢复防抖阈值</div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
            {THRESHOLD_META.map((m) => (
              <div key={m.key} className="bg-slate-50/80 border border-slate-200/70 rounded-lg p-3 flex items-center justify-between gap-2">
                <label className="text-xs text-slate-700">{m.label}</label>
                <div className="flex items-center gap-1 shrink-0">
                  <input
                    type="number"
                    min={m.min}
                    max={m.max}
                    disabled={!isAdmin}
                    value={thresholds[m.key] ?? ""}
                    onChange={(e) =>
                      setThresholds((prev) => ({ ...prev, [m.key]: Number(e.target.value) }))
                    }
                    className="w-20 px-2 py-1 text-xs font-mono text-right bg-white border border-slate-300 rounded-md disabled:bg-slate-100"
                  />
                  <span className="text-[11px] text-slate-400 w-6">{m.unit}</span>
                </div>
              </div>
            ))}
            <label className="bg-slate-50/80 border border-slate-200/70 rounded-lg p-3 flex items-center justify-between gap-2 cursor-pointer">
              <span className="text-xs text-slate-700">隔离鉴权/配额异常（不计入服务故障）</span>
              <input
                type="checkbox"
                disabled={!isAdmin}
                checked={Boolean(thresholds.isolate_auth_quota)}
                onChange={(e) =>
                  setThresholds((prev) => ({ ...prev, isolate_auth_quota: e.target.checked }))
                }
                className="rounded border-slate-300 text-indigo-600"
              />
            </label>
          </div>
        </div>

        {projMsg && (
          <div className={`p-3 rounded-lg text-xs ${projMsg.ok ? "bg-emerald-50 text-emerald-800" : "bg-rose-50 text-rose-700"}`}>
            {projMsg.text}
          </div>
        )}
      </div>

      {/* 2. 加密 Secrets Vault + 测试推送 */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
          <div>
            <div className="flex items-center gap-2">
              <KeyRound className="w-4 h-4 text-indigo-600" />
              <h3 className="text-sm font-semibold text-slate-900">加密密钥保险箱（Secrets Vault · 只写不回显）</h3>
              <span
                className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-medium ${
                  vault_status.encrypted && !vault_status.error
                    ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                    : "bg-amber-50 text-amber-700 ring-1 ring-amber-200"
                }`}
              >
                <Lock className="w-3 h-3" />
                {vault_status.encrypted ? `静态加密已启用 (${vault_status.alg})` : "未加密"}
              </span>
            </div>
            <p className="text-xs text-slate-500 mt-1">
              磁盘使用 Fernet（AES + HMAC）加密落盘，主密钥来源：<code>{vault_status.key_source}</code>，前端与 GET 接口永不返回明文。
            </p>
          </div>
          {isAdmin && (
            <button
              onClick={handleTestNotify}
              disabled={notifyBusy}
              className="px-3.5 py-2 text-xs font-medium text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 rounded-lg inline-flex items-center gap-1.5 disabled:opacity-60"
            >
              <BellRing className="w-3.5 h-3.5" /> {notifyBusy ? "发送中…" : "发送测试推送"}
            </button>
          )}
        </div>

        {notifyMsg && (
          <div className={`p-3 rounded-lg text-xs ${notifyMsg.ok ? "bg-emerald-50 text-emerald-800 border border-emerald-200" : "bg-rose-50 text-rose-700 border border-rose-200"}`}>
            {notifyMsg.text}
          </div>
        )}
        {secretMsg && (
          <div className={`p-3 rounded-lg text-xs ${secretMsg.ok ? "bg-emerald-50 text-emerald-800 border border-emerald-200" : "bg-rose-50 text-rose-700 border border-rose-200"}`}>
            {secretMsg.text}
          </div>
        )}

        <div className="space-y-4">
          {groupedSecrets.map(({ cat, items }) => (
            <div key={cat} className="space-y-2">
              <div className="text-xs font-semibold text-slate-600">{CAT_LABELS[cat] || cat}</div>
              <div className="divide-y divide-slate-100 border border-slate-200/80 rounded-xl overflow-hidden">
                {items.map((s) => (
                  <div key={s.name} className="p-3.5 bg-white flex flex-col lg:flex-row lg:items-center gap-3">
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-slate-900">{s.name}</span>
                        <span className="text-xs text-slate-600">{s.label}</span>
                        {s.configured ? (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-emerald-50 text-emerald-700">
                            <CheckCircle2 className="w-3 h-3" /> {s.source === "vault" ? "密钥库" : "环境变量"} · {s.masked}
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-full text-[11px] bg-slate-100 text-slate-500">未配置</span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400 mt-0.5">{s.hint}</div>
                    </div>

                    {isAdmin && (
                      <div className="flex items-center gap-2 shrink-0">
                        <input
                          type="password"
                          value={secretDrafts[s.name] || ""}
                          onChange={(e) => setSecretDrafts((d) => ({ ...d, [s.name]: e.target.value }))}
                          placeholder={s.configured ? "输入新值覆盖…" : "粘贴密钥值…"}
                          className="w-56 px-2.5 py-1.5 text-xs border border-slate-300 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
                        />
                        <button
                          onClick={() => saveOneSecret(s.name, secretDrafts[s.name] || "")}
                          disabled={secretBusy === s.name || !(secretDrafts[s.name] || "").trim()}
                          className="px-3 py-1.5 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-40"
                        >
                          保存
                        </button>
                        {s.in_vault && (
                          <button
                            onClick={() => deleteOneSecret(s.name)}
                            disabled={secretBusy === s.name}
                            title="从密钥库移除"
                            className="p-1.5 text-rose-500 hover:bg-rose-50 rounded-lg"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>

        {isAdmin && (
          <div className="pt-3 border-t border-slate-100 flex flex-wrap items-center gap-2 text-xs">
            <span className="text-slate-600 font-medium">新增自定义变量：</span>
            <input
              type="text"
              value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder="变量名（大写，如 MY_API_KEY）"
              className="w-52 px-2.5 py-1.5 border border-slate-300 rounded-lg font-mono"
            />
            <input
              type="password"
              value={customVal}
              onChange={(e) => setCustomVal(e.target.value)}
              placeholder="密钥值"
              className="w-60 px-2.5 py-1.5 border border-slate-300 rounded-lg"
            />
            <button
              onClick={addCustomSecret}
              disabled={!customName.trim() || !customVal.trim()}
              className="px-3.5 py-1.5 bg-slate-800 hover:bg-slate-900 text-white rounded-lg font-medium disabled:opacity-40"
            >
              加密写入
            </button>
          </div>
        )}
      </div>

      {/* 3. 存储维护（TTL 清理） */}
      {isAdmin && (
        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-5 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-start gap-2.5">
            <Wrench className="w-4 h-4 text-slate-500 mt-0.5" />
            <div>
              <h3 className="text-sm font-semibold text-slate-900">数据保留策略（TTL 自动清理）</h3>
              <p className="text-xs text-slate-500 mt-0.5">
                后台调度器每 24 小时自动清理超过 30 天的探针明细、60 天告警历史与 14 天 L3 截图；也可手动立即触发一次。
              </p>
              {cleanupMsg && (
                <div className="mt-2 inline-flex items-center gap-1.5 text-xs text-emerald-700 bg-emerald-50 px-2.5 py-1 rounded-md">
                  <ShieldCheck className="w-3.5 h-3.5" /> {cleanupMsg}
                </div>
              )}
            </div>
          </div>
          <button
            onClick={handleCleanup}
            disabled={cleanupBusy}
            className="px-3.5 py-2 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg disabled:opacity-50"
          >
            {cleanupBusy ? "清理中…" : "立即执行过期清理"}
          </button>
        </div>
      )}
    </div>
  );
}
