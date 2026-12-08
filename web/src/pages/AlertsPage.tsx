import { useEffect, useState } from "react";
import { AlertOctagon, CheckCheck, ChevronLeft, ChevronRight, ExternalLink, Plus, Search, Trash2, Wrench, X } from "lucide-react";
import { api } from "../api";
import type { AlertHistoryItem, ProjectOverview } from "../types";
import { deliveryStatusLabel, formatTime } from "../utils/format";

interface Props {
  overview: ProjectOverview;
  isAdmin: boolean;
  onRefresh: () => Promise<void>;
}

export function AlertsPage({ overview, isAdmin, onRefresh }: Props) {
  const pid = overview.project.id;
  const acks = overview.acks || {};
  const windows = overview.maintenance_windows || [];

  const [eventFilter, setEventFilter] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const pageSize = 25;

  const [items, setItems] = useState<AlertHistoryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<AlertHistoryItem | null>(null);

  // 维护窗口创建表单
  const [maintGroup, setMaintGroup] = useState("");
  const [maintDurMin, setMaintDurMin] = useState(60);
  const [maintReason, setMaintReason] = useState("");
  const [maintMsg, setMaintMsg] = useState<string | null>(null);

  useEffect(() => {
    setPage(0);
  }, [pid, eventFilter, query]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .getAlertsHistory(pid, {
        event: eventFilter || undefined,
        q: query.trim() || undefined,
        limit: pageSize,
        offset: page * pageSize,
      })
      .then((res) => {
        if (!cancelled) {
          setItems(res.items);
          setTotal(res.total);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [pid, eventFilter, query, page, overview.alerts.recent.length]);

  const activeEntries = Object.entries(overview.alerts.active);
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const groups = Array.from(new Set(overview.project.checks.map((c) => c.group || "默认分组")));

  async function handleAck(cid: string, rule: string, isAcked: boolean) {
    if (isAcked) {
      await api.unackAlert(pid, cid, rule);
    } else {
      const note = prompt("可选：填写排查/认领备注（认领后将停止重复催促）：", "") ?? "";
      await api.ackAlert(pid, cid, rule, note);
    }
    await onRefresh();
  }

  async function handleCreateMaint() {
    setMaintMsg(null);
    try {
      await api.createMaintenance(pid, {
        group_name: maintGroup,
        duration_minutes: Number(maintDurMin) || 60,
        reason: maintReason.trim() || "发版/变更计划内维护",
      });
      setMaintReason("");
      setMaintMsg("已创建计划内维护窗口，期间该范围告警自动静默");
      await onRefresh();
    } catch (e) {
      setMaintMsg(e instanceof Error ? e.message : "创建失败");
    }
  }

  return (
    <div className="space-y-4">
      {/* 1. 活跃故障栏（支持 Ack 认领停止催促） */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
        <div className="flex items-center justify-between mb-2">
          <div className="flex items-center gap-2">
            <AlertOctagon className={`w-4 h-4 ${activeEntries.length > 0 ? "text-rose-600" : "text-emerald-600"}`} />
            <h3 className="text-sm font-semibold text-slate-900">
              当前活跃故障（Firing：{activeEntries.length} 项）
            </h3>
          </div>
          <span className="text-xs text-slate-400">认领（Ack）后停止重复提醒与语音升级，故障恢复自动清除</span>
        </div>
        {activeEntries.length === 0 ? (
          <div className="text-xs text-emerald-700 bg-emerald-50/70 border border-emerald-200/70 rounded-lg px-3.5 py-2.5">
            当前项目无活跃故障，全部已启用监控规则处于正常状态。
          </div>
        ) : (
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
            {activeEntries.map(([cid, rules]) => {
              const chk = overview.project.checks.find((c) => c.id === cid);
              return (
                <div key={cid} className="rounded-lg bg-rose-50/80 border border-rose-200 p-3 text-xs space-y-2">
                  <div>
                    <div className="font-semibold text-rose-900">{chk?.name || cid}</div>
                    <div className="font-mono text-[11px] text-rose-700 mt-0.5">{cid}</div>
                  </div>
                  <div className="space-y-1.5">
                    {rules.map((rule) => {
                      const ackInfo = acks[cid]?.[rule];
                      return (
                        <div key={rule} className="flex items-center justify-between gap-2 bg-white/80 rounded-md px-2.5 py-1.5">
                          <div className="min-w-0">
                            <span className="font-mono text-rose-800">{rule}</span>
                            {ackInfo && (
                              <span className="ml-2 inline-flex items-center gap-1 px-1.5 py-0.5 bg-indigo-50 text-indigo-700 rounded text-[10px]">
                                <CheckCheck className="w-3 h-3" /> {ackInfo.acked_by} 已认领
                                {ackInfo.note ? `：${ackInfo.note}` : ""}
                              </span>
                            )}
                          </div>
                          {isAdmin && (
                            <button
                              onClick={() => void handleAck(cid, rule, Boolean(ackInfo))}
                              className={`px-2 py-0.5 rounded text-[11px] font-medium shrink-0 ${
                                ackInfo
                                  ? "bg-slate-100 text-slate-600 hover:bg-slate-200"
                                  : "bg-indigo-600 text-white hover:bg-indigo-700"
                              }`}
                            >
                              {ackInfo ? "取消认领" : "Ack 认领"}
                            </button>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 2. 计划内维护窗口（发版静默期） */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4 space-y-3">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Wrench className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-semibold text-slate-900">计划内维护窗口（告警静默期）</h3>
          </div>
          <span className="text-xs text-slate-400">发版或上游维护期间临时静默，避免误报刷屏</span>
        </div>

        {isAdmin && (
          <div className="flex flex-wrap items-center gap-2 text-xs bg-slate-50 p-3 rounded-lg">
            <select
              value={maintGroup}
              onChange={(e) => setMaintGroup(e.target.value)}
              className="px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            >
              <option value="">整个项目</option>
              {groups.map((g) => (
                <option key={g} value={g}>
                  分组：{g}
                </option>
              ))}
            </select>
            <select
              value={maintDurMin}
              onChange={(e) => setMaintDurMin(Number(e.target.value))}
              className="px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            >
              <option value={30}>立即静默 30 分钟</option>
              <option value={60}>立即静默 1 小时</option>
              <option value={120}>立即静默 2 小时</option>
              <option value={360}>立即静默 6 小时</option>
            </select>
            <input
              type="text"
              value={maintReason}
              onChange={(e) => setMaintReason(e.target.value)}
              placeholder="维护原因（如：网关例行发版）"
              className="flex-1 min-w-[180px] px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            />
            <button
              onClick={() => void handleCreateMaint()}
              className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white rounded-lg font-medium inline-flex items-center gap-1"
            >
              <Plus className="w-3.5 h-3.5" /> 开启维护窗口
            </button>
          </div>
        )}

        {maintMsg && <div className="text-xs text-emerald-700 bg-emerald-50 px-3 py-2 rounded-lg">{maintMsg}</div>}

        {windows.length > 0 && (
          <div className="divide-y divide-slate-100 border border-slate-200/80 rounded-lg text-xs">
            {windows.slice(0, 6).map((w) => (
              <div key={w.id} className="px-3.5 py-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span
                    className={`px-2 py-0.5 rounded-full text-[10px] font-medium ${
                      w.active_now ? "bg-indigo-100 text-indigo-700" : "bg-slate-100 text-slate-500"
                    }`}
                  >
                    {w.active_now ? "静默生效中" : w.enabled ? "已结束/未开始" : "已停用"}
                  </span>
                  <span className="font-medium text-slate-800">{w.group_name || "全项目"}</span>
                  <span className="text-slate-500">{w.reason || "计划内维护"}</span>
                </div>
                <div className="flex items-center gap-2 font-mono text-[11px] text-slate-500">
                  <span>
                    {formatTime(w.starts_at)} ~ {formatTime(w.ends_at)}
                  </span>
                  {isAdmin && (
                    <button
                      onClick={async () => {
                        await api.deleteMaintenance(pid, w.id);
                        await onRefresh();
                      }}
                      className="p-1 text-rose-500 hover:bg-rose-50 rounded"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 3. 筛选条与告警历史 */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-3.5 flex flex-wrap items-center gap-2.5">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="检索监控项名称、ID、规则或报错关键字…"
            className="w-full pl-9 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
          />
        </div>
        <select
          value={eventFilter}
          onChange={(e) => setEventFilter(e.target.value)}
          className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white text-slate-700"
        >
          <option value="">全部事件</option>
          <option value="firing">仅故障触发（firing）</option>
          <option value="resolved">仅自动恢复（resolved）</option>
        </select>
        <span className="text-xs text-slate-500 ml-auto">共 {total} 条告警记录</span>
      </div>

      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-100">
              <tr>
                <th className="text-left font-medium px-4 py-2.5">时间</th>
                <th className="text-left font-medium px-3 py-2.5">事件</th>
                <th className="text-left font-medium px-3 py-2.5">监控器 / 规则</th>
                <th className="text-left font-medium px-3 py-2.5">投递状态</th>
                <th className="text-right font-medium px-4 py-2.5">证据</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading && items.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-slate-400">加载告警历史…</td>
                </tr>
              ) : items.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-slate-400">暂无告警历史记录</td>
                </tr>
              ) : (
                items.map((it) => {
                  const dst = deliveryStatusLabel(it.status);
                  return (
                    <tr key={it.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-2.5 whitespace-nowrap font-mono text-slate-600">
                        {formatTime(it.created_at)}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span
                          className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-medium ring-1 ring-inset ${
                            it.event === "firing"
                              ? "bg-rose-50 text-rose-700 ring-rose-200"
                              : "bg-emerald-50 text-emerald-700 ring-emerald-200"
                          }`}
                        >
                          {it.event === "firing" ? (it.detail?.repeat_reminder ? "重复提醒" : "故障触发") : "已恢复"}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="font-medium text-slate-900">{it.name}</div>
                        <div className="text-[11px] text-slate-400 font-mono">
                          {it.check_id} · {it.rule}
                        </div>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-medium ring-1 ring-inset ${dst.cls}`}>
                          {dst.text}
                        </span>
                        {it.error && (
                          <div className="text-[11px] text-rose-600 max-w-[220px] truncate mt-0.5" title={it.error}>
                            {it.error}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-right whitespace-nowrap">
                        <button
                          onClick={() => setSelected(it)}
                          className="text-indigo-600 hover:underline font-medium"
                        >
                          查看详情
                        </button>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        <div className="px-4 py-2.5 bg-slate-50 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            第 {page + 1} / {totalPages} 页
          </span>
          <div className="inline-flex gap-1.5">
            <button
              disabled={page <= 0}
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              className="px-2.5 py-1 bg-white border border-slate-200 rounded-md disabled:opacity-40 inline-flex items-center gap-1"
            >
              <ChevronLeft className="w-3.5 h-3.5" /> 上一页
            </button>
            <button
              disabled={page + 1 >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="px-2.5 py-1 bg-white border border-slate-200 rounded-md disabled:opacity-40 inline-flex items-center gap-1"
            >
              下一页 <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      </div>

      {selected && (
        <div className="fixed inset-0 z-50 bg-slate-900/45 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-2xl max-h-[85vh] flex flex-col overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
              <div>
                <h3 className="font-semibold text-slate-900 text-sm">
                  告警证据详情：{selected.name}（{selected.event}）
                </h3>
                <div className="text-xs text-slate-500 font-mono mt-0.5">
                  {formatTime(selected.created_at)} · {selected.check_id} · {selected.rule}
                </div>
              </div>
              <button onClick={() => setSelected(null)} className="p-1 text-slate-400 hover:text-slate-600">
                <X className="w-4 h-4" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto space-y-3.5 text-xs">
              {selected.url && (
                <div>
                  <span className="text-slate-500">目标地址：</span>
                  <span className="font-mono text-slate-800">{selected.url}</span>
                </div>
              )}
              {typeof selected.detail.screenshot_file === "string" && (
                <div className="border border-slate-200 rounded-xl overflow-hidden">
                  <div className="px-3 py-2 bg-slate-50 flex items-center justify-between font-medium text-slate-700">
                    <span>L3 异常现场截图</span>
                    <a
                      href={`/api/screenshots/${encodeURIComponent(pid)}/${encodeURIComponent(selected.detail.screenshot_file)}`}
                      target="_blank"
                      rel="noreferrer"
                      className="text-indigo-600 inline-flex items-center gap-1 hover:underline"
                    >
                      新窗口打开 <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                  <img
                    src={`/api/screenshots/${encodeURIComponent(pid)}/${encodeURIComponent(selected.detail.screenshot_file)}`}
                    alt="Alert screenshot"
                    className="w-full max-h-72 object-contain bg-slate-900"
                  />
                </div>
              )}
              <div>
                <div className="font-medium text-slate-700 mb-1">结构化详情（JSON）</div>
                <pre className="bg-slate-900 text-slate-100 p-3.5 rounded-xl overflow-x-auto max-h-64">
                  {JSON.stringify(selected.detail, null, 2)}
                </pre>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
