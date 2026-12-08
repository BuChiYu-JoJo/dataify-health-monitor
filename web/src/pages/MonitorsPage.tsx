import { useEffect, useMemo, useState } from "react";
import { Download, Edit3, Layers, Play, Plus, Search, Trash2, Upload, UserCheck, X } from "lucide-react";
import { api } from "../api";
import type { CheckType, MonitorCheck, MonitorTemplate, ProjectOverview } from "../types";
import { CHECK_TYPE_META, formatInterval, formatLatency, formatShortTime, isHealthyOutcome, outcomeLabel } from "../utils/format";
import { HeartbeatBar } from "../components/HeartbeatBar";

interface Props {
  overview: ProjectOverview;
  isAdmin: boolean;
  initialGroupFilter?: string;
  onCreate: () => void;
  onEdit: (check: MonitorCheck) => void;
  onToggle: (check: MonitorCheck) => Promise<void>;
  onDelete: (check: MonitorCheck) => Promise<void>;
  onTest: (check: MonitorCheck) => void;
  onRefresh: () => Promise<void>;
}

export function MonitorsPage({
  overview,
  isAdmin,
  initialGroupFilter = "",
  onCreate,
  onEdit,
  onToggle,
  onDelete,
  onTest,
  onRefresh,
}: Props) {
  const pid = overview.project.id;
  const owners = overview.owners || [];
  const ownerMap = useMemo(() => new Map(owners.map((o) => [o.id, o])), [owners]);

  const [query, setQuery] = useState("");
  const [groupFilter, setGroupFilter] = useState(initialGroupFilter);
  const [typeFilter, setTypeFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");

  // 批量选择
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkOwner, setBulkOwner] = useState("");
  const [bulkInterval, setBulkInterval] = useState(300);
  const [bulkMsg, setBulkMsg] = useState<{ ok: boolean; text: string } | null>(null);

  // 模板库弹窗 & 导入弹窗
  const [tplOpen, setTplOpen] = useState(false);
  const [templates, setTemplates] = useState<MonitorTemplate[]>([]);
  const [tplPick, setTplPick] = useState<MonitorTemplate | null>(null);
  const [tplCheckId, setTplCheckId] = useState("");
  const [tplCheckName, setTplCheckName] = useState("");
  const [tplErr, setTplErr] = useState<string | null>(null);

  const [importOpen, setImportOpen] = useState(false);
  const [importText, setImportText] = useState("");
  const [importDisabled, setImportDisabled] = useState(true);
  const [importOverwrite, setImportOverwrite] = useState(false);
  const [importErr, setImportErr] = useState<string | null>(null);

  useEffect(() => {
    setSelected(new Set());
  }, [pid]);

  const groups = useMemo(() => {
    const s = new Set<string>();
    for (const c of overview.project.checks) s.add(c.group || "默认分组");
    return Array.from(s);
  }, [overview.project.checks]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return overview.project.checks.filter((c) => {
      if (groupFilter && (c.group || "默认分组") !== groupFilter) return false;
      if (typeFilter && c.type !== typeFilter) return false;
      const rec = overview.latest[c.id];
      if (statusFilter === "failed" && (!rec || isHealthyOutcome(rec.outcome))) return false;
      if (statusFilter === "healthy" && (!rec || !isHealthyOutcome(rec.outcome))) return false;
      if (statusFilter === "disabled" && c.enabled) return false;
      if (statusFilter === "watching" && !(overview.watching && overview.watching[c.id]?.length)) return false;
      if (q) {
        const hay = `${c.id} ${c.name} ${c.group} ${c.type} ${c.owner_id || ""} ${c.notes || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [overview.project.checks, overview.latest, overview.watching, query, groupFilter, typeFilter, statusFilter]);

  function toggleOne(cid: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(cid)) next.delete(cid);
      else next.add(cid);
      return next;
    });
  }

  function toggleAllFiltered() {
    if (filtered.length > 0 && filtered.every((c) => selected.has(c.id))) {
      setSelected(new Set());
    } else {
      setSelected(new Set(filtered.map((c) => c.id)));
    }
  }

  async function runBulk(action: string, value?: unknown) {
    const ids = Array.from(selected);
    if (!ids.length) return;
    if (action === "delete" && !confirm(`确认批量删除已选中的 ${ids.length} 条监控器？`)) return;
    setBulkMsg(null);
    try {
      const res = await api.bulkChecks(pid, ids, action, value);
      setBulkMsg({ ok: true, text: `批量操作 ${action} 完成，共影响 ${res.affected} 条监控器` });
      setSelected(new Set());
      await onRefresh();
    } catch (e) {
      setBulkMsg({ ok: false, text: e instanceof Error ? e.message : "批量操作失败" });
    }
  }

  async function openTemplates() {
    setTplOpen(true);
    setTplPick(null);
    setTplErr(null);
    try {
      const res = await api.listTemplates();
      setTemplates(res.templates);
    } catch (e) {
      setTplErr(e instanceof Error ? e.message : "加载模板库失败");
    }
  }

  async function handleInstantiate() {
    if (!tplPick) return;
    setTplErr(null);
    try {
      await api.instantiateTemplate(pid, tplPick.id, {
        id: tplCheckId.trim(),
        name: tplCheckName.trim(),
      });
      setTplOpen(false);
      setTplCheckId("");
      setTplCheckName("");
      await onRefresh();
    } catch (e) {
      setTplErr(e instanceof Error ? e.message : "实例化失败");
    }
  }

  async function handleExport() {
    try {
      const res = await api.exportChecks(pid);
      const blob = new Blob([JSON.stringify(res.bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${pid}-monitors-bundle.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setBulkMsg({ ok: false, text: e instanceof Error ? e.message : "导出失败" });
    }
  }

  async function handleImport() {
    setImportErr(null);
    try {
      const parsed = JSON.parse(importText);
      const list = Array.isArray(parsed) ? parsed : parsed?.checks || parsed?.bundle?.checks;
      if (!Array.isArray(list)) {
        setImportErr("JSON 格式应为监控器数组，或包含 checks 字段的导出包");
        return;
      }
      const res = await api.importChecks(pid, list, importDisabled, importOverwrite);
      setImportOpen(false);
      setImportText("");
      setBulkMsg({
        ok: true,
        text: `导入完成：新增 ${res.created} 项、更新 ${res.updated} 项、跳过 ${res.skipped} 项`,
      });
      await onRefresh();
    } catch (e) {
      setImportErr(e instanceof Error ? e.message : "导入失败");
    }
  }

  return (
    <div className="space-y-4">
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-3.5 flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索监控器名称、ID、分组、负责人或备注…"
            className="w-full pl-9 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>

        <select
          value={groupFilter}
          onChange={(e) => setGroupFilter(e.target.value)}
          className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
        >
          <option value="">全部分组（{groups.length}）</option>
          {groups.map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </select>

        <select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
        >
          <option value="">全部探针类型</option>
          {(Object.keys(CHECK_TYPE_META) as CheckType[]).map((t) => (
            <option key={t} value={t}>
              {CHECK_TYPE_META[t].label}
            </option>
          ))}
        </select>

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
        >
          <option value="">全部状态</option>
          <option value="failed">仅异常</option>
          <option value="watching">仅观察态 (watching)</option>
          <option value="healthy">仅健康</option>
          <option value="disabled">仅已停用</option>
        </select>

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <button
            onClick={() => void handleExport()}
            title="导出脱敏 JSON 包"
            className="px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg inline-flex items-center gap-1"
          >
            <Download className="w-3.5 h-3.5" /> 导出
          </button>
          {isAdmin && (
            <>
              <button
                onClick={() => {
                  setImportOpen(true);
                  setImportErr(null);
                }}
                className="px-2.5 py-1.5 text-xs font-medium text-slate-700 bg-slate-100 hover:bg-slate-200 rounded-lg inline-flex items-center gap-1"
              >
                <Upload className="w-3.5 h-3.5" /> 导入
              </button>
              <button
                onClick={() => void openTemplates()}
                className="px-2.5 py-1.5 text-xs font-medium text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 rounded-lg inline-flex items-center gap-1"
              >
                <Layers className="w-3.5 h-3.5" /> 模板库
              </button>
              <button
                onClick={onCreate}
                className="px-3.5 py-1.5 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg inline-flex items-center gap-1.5 shadow-xs"
              >
                <Plus className="w-3.5 h-3.5" /> 新建监控器
              </button>
            </>
          )}
        </div>
      </div>

      {bulkMsg && (
        <div
          className={`p-3 rounded-xl text-xs border ${
            bulkMsg.ok ? "bg-emerald-50 border-emerald-200 text-emerald-800" : "bg-rose-50 border-rose-200 text-rose-700"
          }`}
        >
          {bulkMsg.text}
        </div>
      )}

      {/* 批量操作条 */}
      {isAdmin && selected.size > 0 && (
        <div className="bg-indigo-50 border border-indigo-200 rounded-xl p-3 flex flex-wrap items-center gap-2 text-xs">
          <span className="font-semibold text-indigo-900">已选中 {selected.size} 项：</span>
          <button
            onClick={() => void runBulk("enable")}
            className="px-2.5 py-1 bg-white border border-indigo-200 rounded-md text-emerald-700 hover:bg-emerald-50 font-medium"
          >
            批量启用
          </button>
          <button
            onClick={() => void runBulk("disable")}
            className="px-2.5 py-1 bg-white border border-indigo-200 rounded-md text-slate-700 hover:bg-slate-100 font-medium"
          >
            批量停用
          </button>
          <div className="inline-flex items-center gap-1 bg-white border border-indigo-200 rounded-md px-2 py-0.5">
            <input
              type="number"
              min={10}
              max={86400}
              value={bulkInterval}
              onChange={(e) => setBulkInterval(Number(e.target.value))}
              className="w-14 text-right font-mono outline-none"
            />
            <span className="text-slate-400">秒</span>
            <button
              onClick={() => void runBulk("set_interval", bulkInterval)}
              className="text-indigo-700 font-medium hover:underline ml-1"
            >
              设周期
            </button>
          </div>
          <div className="inline-flex items-center gap-1 bg-white border border-indigo-200 rounded-md px-2 py-0.5">
            <select
              value={bulkOwner}
              onChange={(e) => setBulkOwner(e.target.value)}
              className="bg-transparent outline-none"
            >
              <option value="">清除负责人</option>
              {owners.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.display_name}
                </option>
              ))}
            </select>
            <button
              onClick={() => void runBulk("set_owner", bulkOwner)}
              className="text-indigo-700 font-medium hover:underline ml-1"
            >
              绑负责人
            </button>
          </div>
          <button
            onClick={() => void runBulk("delete")}
            className="ml-auto px-2.5 py-1 bg-rose-600 text-white rounded-md hover:bg-rose-700 font-medium"
          >
            批量删除
          </button>
        </div>
      )}

      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-4 py-2.5 bg-slate-50/80 border-b border-slate-100 flex items-center justify-between text-xs text-slate-500">
          <span>
            显示 <b className="text-slate-800">{filtered.length}</b> / {overview.project.checks.length} 条监控器
          </span>
          {!isAdmin && <span className="text-amber-700">当前为只读角色（viewer），试跑与编辑操作已隐藏</span>}
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-100">
              <tr>
                {isAdmin && (
                  <th className="w-8 px-3 py-2.5 text-center">
                    <input
                      type="checkbox"
                      checked={filtered.length > 0 && filtered.every((c) => selected.has(c.id))}
                      onChange={toggleAllFiltered}
                      className="rounded border-slate-300 text-indigo-600"
                    />
                  </th>
                )}
                <th className="text-left font-medium px-3 py-2.5">监控器 / 分组</th>
                <th className="text-left font-medium px-2.5 py-2.5">类型</th>
                <th className="text-left font-medium px-2.5 py-2.5">状态</th>
                <th className="text-left font-medium px-2.5 py-2.5">最近 30 次心跳</th>
                <th className="text-right font-medium px-2.5 py-2.5">延迟 / 24h SLA</th>
                <th className="text-right font-medium px-2.5 py-2.5">周期 / 成本</th>
                {isAdmin && <th className="text-right font-medium px-3 py-2.5">操作</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.map((c) => {
                const rec = overview.latest[c.id];
                const hb = overview.heartbeats[c.id];
                const meta = CHECK_TYPE_META[c.type] || CHECK_TYPE_META.http_ping;
                const st = outcomeLabel(rec?.outcome);
                const firingRules = overview.alerts.active[c.id] || [];
                const watchingList = (overview.watching && overview.watching[c.id]) || [];
                const owner = c.owner_id ? ownerMap.get(c.owner_id) : null;
                const batchCount = Number((c.config as Record<string, unknown>)?.batch_count || 1);
                return (
                  <tr key={c.id} className={`hover:bg-slate-50/80 ${!c.enabled ? "opacity-55" : ""}`}>
                    {isAdmin && (
                      <td className="px-3 py-2.5 text-center">
                        <input
                          type="checkbox"
                          checked={selected.has(c.id)}
                          onChange={() => toggleOne(c.id)}
                          className="rounded border-slate-300 text-indigo-600"
                        />
                      </td>
                    )}
                    <td className="px-3 py-2.5 max-w-[230px]">
                      <div className="flex items-center gap-1.5 flex-wrap">
                        <span className="font-medium text-slate-900 truncate">{c.name}</span>
                        {firingRules.length > 0 && (
                          <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-rose-100 text-rose-700 rounded">
                            FIRING
                          </span>
                        )}
                        {watchingList.length > 0 && firingRules.length === 0 && (
                          <span className="px-1.5 py-0.5 text-[10px] font-semibold bg-amber-100 text-amber-800 rounded">
                            WATCHING
                          </span>
                        )}
                        {batchCount > 1 && (
                          <span className="px-1.5 py-0.5 text-[10px] font-mono bg-slate-100 text-slate-600 rounded">
                            ×{batchCount}
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] text-slate-400 font-mono truncate mt-0.5 flex items-center gap-1.5">
                        <span className="truncate">{c.group} · {c.id}</span>
                        {owner && (
                          <span className="inline-flex items-center gap-0.5 text-[10px] text-indigo-600 bg-indigo-50 px-1.5 rounded shrink-0">
                            <UserCheck className="w-2.5 h-2.5" /> {owner.display_name}
                          </span>
                        )}
                      </div>
                      {rec && !isHealthyOutcome(rec.outcome) && rec.error && (
                        <div className="text-[11px] text-rose-600 truncate mt-0.5" title={rec.error}>
                          {rec.error}
                        </div>
                      )}
                    </td>
                    <td className="px-2.5 py-2.5 whitespace-nowrap">
                      <span className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-medium ring-1 ring-inset ${meta.badge}`}>
                        {meta.label}
                      </span>
                    </td>
                    <td className="px-2.5 py-2.5 whitespace-nowrap">
                      <span className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-medium ring-1 ring-inset ${st.cls}`}>
                        {st.text}
                      </span>
                      {rec?.ts && (
                        <div className="text-[10px] text-slate-400 mt-0.5">{formatShortTime(rec.ts)}</div>
                      )}
                    </td>
                    <td className="px-2.5 py-2.5 whitespace-nowrap">
                      <HeartbeatBar bars={hb?.bars || []} slots={30} heightClass="h-4" />
                    </td>
                    <td className="px-2.5 py-2.5 text-right whitespace-nowrap font-mono">
                      <div className="text-slate-800">{formatLatency(rec?.latency_ms)}</div>
                      <div className="text-[11px] text-slate-400">
                        SLA {hb?.sla_24h_pct !== null && hb?.sla_24h_pct !== undefined ? `${hb.sla_24h_pct}%` : "—"}
                      </div>
                    </td>
                    <td className="px-2.5 py-2.5 text-right whitespace-nowrap font-mono text-slate-600">
                      <div>{formatInterval(c.interval_s)}</div>
                      <div className={`text-[11px] ${c.estimated_cost > 0 ? "text-amber-700 font-medium" : "text-emerald-600"}`}>
                        {c.estimated_cost > 0 ? `${c.estimated_cost} 积分` : "免费"}
                      </div>
                    </td>
                    {isAdmin && (
                      <td className="px-3 py-2.5 text-right whitespace-nowrap">
                        <div className="inline-flex items-center gap-0.5">
                          <button
                            onClick={() => onToggle(c)}
                            title={c.enabled ? "停用" : "启用"}
                            className={`px-2 py-1 rounded text-[11px] font-medium border ${
                              c.enabled
                                ? "border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                : "border-slate-200 bg-slate-100 text-slate-600 hover:bg-slate-200"
                            }`}
                          >
                            {c.enabled ? "已启" : "已停"}
                          </button>
                          {c.type !== "metric_ingest" && (
                            <button
                              onClick={() => onTest(c)}
                              title="单次试跑"
                              className="p-1.5 rounded-lg text-indigo-600 hover:bg-indigo-50"
                            >
                              <Play className="w-3.5 h-3.5" />
                            </button>
                          )}
                          <button
                            onClick={() => onEdit(c)}
                            title="编辑配置"
                            className="p-1.5 rounded-lg text-slate-600 hover:bg-slate-100"
                          >
                            <Edit3 className="w-3.5 h-3.5" />
                          </button>
                          <button
                            onClick={() => onDelete(c)}
                            title="删除"
                            className="p-1.5 rounded-lg text-rose-500 hover:bg-rose-50"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                          </button>
                        </div>
                      </td>
                    )}
                  </tr>
                );
              })}
              {filtered.length === 0 && (
                <tr>
                  <td colSpan={isAdmin ? 8 : 6} className="py-12 text-center text-slate-400">
                    未匹配到符合条件的监控器
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 模板库实例化弹窗 */}
      {tplOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/45 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-2xl max-h-[85vh] flex flex-col overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
              <h3 className="font-semibold text-slate-900 text-sm">通用监控模板库（一键实例化）</h3>
              <button onClick={() => setTplOpen(false)} className="p-1 text-slate-400 hover:text-slate-600">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-3 text-xs">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                {templates.map((t) => (
                  <button
                    key={t.id}
                    type="button"
                    onClick={() => {
                      setTplPick(t);
                      setTplCheckId(`custom.${t.check_type}.${Date.now().toString().slice(-4)}`);
                      setTplCheckName(t.name);
                    }}
                    className={`text-left p-3.5 rounded-xl border transition ${
                      tplPick?.id === t.id
                        ? "border-indigo-500 bg-indigo-50/60 ring-1 ring-indigo-500"
                        : "border-slate-200 hover:bg-slate-50"
                    }`}
                  >
                    <div className="font-semibold text-slate-900">{t.name}</div>
                    <div className="text-[11px] text-slate-500 mt-1">{t.description}</div>
                    <div className="mt-2 text-[10px] font-mono text-indigo-600">{t.category}</div>
                  </button>
                ))}
              </div>
              {tplPick && (
                <div className="pt-3 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-slate-700 font-medium mb-1">新监控器 ID *</label>
                    <input
                      type="text"
                      value={tplCheckId}
                      onChange={(e) => setTplCheckId(e.target.value)}
                      className="w-full px-3 py-2 border border-slate-300 rounded-lg font-mono"
                    />
                  </div>
                  <div>
                    <label className="block text-slate-700 font-medium mb-1">显示名称 *</label>
                    <input
                      type="text"
                      value={tplCheckName}
                      onChange={(e) => setTplCheckName(e.target.value)}
                      className="w-full px-3 py-2 border border-slate-300 rounded-lg"
                    />
                  </div>
                </div>
              )}
              {tplErr && <div className="p-2.5 rounded-lg bg-rose-50 text-rose-700">{tplErr}</div>}
            </div>
            <div className="px-5 py-3 bg-slate-50 border-t border-slate-100 flex justify-end gap-2">
              <button onClick={() => setTplOpen(false)} className="px-3.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg">
                取消
              </button>
              <button
                disabled={!tplPick || !tplCheckId.trim() || !tplCheckName.trim()}
                onClick={() => void handleInstantiate()}
                className="px-4 py-1.5 text-xs text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-40"
              >
                实例化到当前项目
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 脱敏 JSON 导入弹窗 */}
      {importOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/45 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-xl overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
              <h3 className="font-semibold text-slate-900 text-sm">批量导入监控器 JSON（自动校验零明文凭据）</h3>
              <button onClick={() => setImportOpen(false)} className="p-1 text-slate-400 hover:text-slate-600">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 space-y-3 text-xs">
              <textarea
                rows={10}
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
                placeholder='粘贴导出的 JSON 包或监控器数组 [{"id": "...", "name": "...", ...}]'
                className="w-full p-3 font-mono bg-slate-900 text-slate-100 rounded-xl"
              />
              <div className="flex flex-wrap gap-4">
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={importDisabled} onChange={(e) => setImportDisabled(e.target.checked)} />
                  导入后默认置为停用（推荐，防误扣费）
                </label>
                <label className="inline-flex items-center gap-1.5 cursor-pointer">
                  <input type="checkbox" checked={importOverwrite} onChange={(e) => setImportOverwrite(e.target.checked)} />
                  覆盖同 ID 已有项
                </label>
              </div>
              {importErr && <div className="p-2.5 rounded-lg bg-rose-50 text-rose-700">{importErr}</div>}
            </div>
            <div className="px-5 py-3 bg-slate-50 border-t border-slate-100 flex justify-end gap-2">
              <button onClick={() => setImportOpen(false)} className="px-3.5 py-1.5 text-xs bg-white border border-slate-200 rounded-lg">
                取消
              </button>
              <button
                disabled={!importText.trim()}
                onClick={() => void handleImport()}
                className="px-4 py-1.5 text-xs text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg disabled:opacity-40"
              >
                校验并导入
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
