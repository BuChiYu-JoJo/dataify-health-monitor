import { Activity, AlertOctagon, CheckCircle2, Coins, ShieldAlert } from "lucide-react";
import type { ProjectOverview, ProjectTrends } from "../types";
import { formatLatency, isHealthyOutcome } from "../utils/format";
import { HeartbeatBar } from "../components/HeartbeatBar";
import { TrendCharts } from "../components/TrendCharts";

interface Props {
  overview: ProjectOverview;
  trends: ProjectTrends | null;
  trendsLoading: boolean;
  range: "24h" | "7d" | "14d";
  onRangeChange: (r: "24h" | "7d" | "14d") => void;
  onJumpToGroup: (group: string) => void;
}

export function OverviewPage({
  overview,
  trends,
  trendsLoading,
  range,
  onRangeChange,
  onJumpToGroup,
}: Props) {
  const { project, groups, latest, heartbeats, alerts } = overview;
  const enabledChecks = project.checks.filter((c) => c.enabled);
  const healthyCount = enabledChecks.filter((c) => isHealthyOutcome(latest[c.id]?.outcome)).length;
  const failedCount = enabledChecks.filter((c) => latest[c.id] && !isHealthyOutcome(latest[c.id].outcome)).length;
  const firingCount = Object.values(alerts.active).reduce((acc, rules) => acc + rules.length, 0);
  const budgetPct =
    project.daily_budget_points > 0
      ? Math.min(100, (project.budget_today.spent_points / project.daily_budget_points) * 100)
      : 0;

  // 24h SLA 重点关注榜（优先展示有异常或最低 SLA 的前 12 条）
  const rankedChecks = [...enabledChecks]
    .map((c) => ({
      check: c,
      hb: heartbeats[c.id] || { bars: [], sla_24h_pct: null, sla_7d_pct: null, runs_24h: 0, avg_latency_ms: null, p90_latency_ms: null },
      rec: latest[c.id],
    }))
    .sort((a, b) => {
      const aFail = a.rec && !isHealthyOutcome(a.rec.outcome) ? 0 : 1;
      const bFail = b.rec && !isHealthyOutcome(b.rec.outcome) ? 0 : 1;
      if (aFail !== bFail) return aFail - bFail;
      const sa = a.hb.sla_24h_pct ?? 101;
      const sb = b.hb.sla_24h_pct ?? 101;
      return sa - sb;
    })
    .slice(0, 12);

  return (
    <div className="space-y-5">
      {/* KPI 卡片行 */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>启用监控项</span>
            <Activity className="w-4 h-4 text-indigo-500" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-slate-900">{enabledChecks.length}</span>
            <span className="text-xs text-slate-500">/ 共 {project.checks.length} 项</span>
          </div>
          <div className="mt-2 text-xs text-slate-500">
            L1: {(overview.type_counts.http_ping || 0) + (overview.type_counts.sitemap_audit || 0)} · L2:{" "}
            {(overview.type_counts.api_request || 0) + (overview.type_counts.api_async || 0) + (overview.type_counts.proxy_probe || 0)} · L3:{" "}
            {overview.type_counts.browser_render || 0}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>最近一次实测健康度</span>
            <CheckCircle2 className="w-4 h-4 text-emerald-500" />
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className="text-2xl font-bold text-emerald-600">{healthyCount}</span>
            <span className="text-xs text-slate-500">健康</span>
            {failedCount > 0 && (
              <span className="text-xs font-semibold text-rose-600 ml-1">· {failedCount} 异常</span>
            )}
          </div>
          <div className="mt-2 text-xs text-slate-500">
            {trends?.summary.availability_pct !== null && trends?.summary.availability_pct !== undefined
              ? `${range} 累计可用率 ${trends.summary.availability_pct}%`
              : "等待巡检产生历史样本"}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>活跃故障（Firing）</span>
            {firingCount > 0 ? (
              <AlertOctagon className="w-4 h-4 text-rose-500" />
            ) : (
              <ShieldAlert className="w-4 h-4 text-slate-400" />
            )}
          </div>
          <div className="mt-2 flex items-baseline gap-2">
            <span className={`text-2xl font-bold ${firingCount > 0 ? "text-rose-600" : "text-slate-900"}`}>
              {firingCount}
            </span>
            <span className="text-xs text-slate-500">条活跃规则</span>
          </div>
          <div className="mt-2 text-xs text-slate-500">
            通知通道：{project.env.notify_ready ? "已就绪" : "未配置 Webhook"} · AI 归因：{project.env.llm_ready ? "双层已就绪" : "规则引擎"}
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-500">
            <span>今日积分消耗 / 预算</span>
            <Coins className="w-4 h-4 text-amber-500" />
          </div>
          <div className="mt-2 flex items-baseline gap-1.5">
            <span className="text-2xl font-bold text-slate-900">{project.budget_today.spent_points}</span>
            <span className="text-xs text-slate-500">/ {project.daily_budget_points} 积分</span>
          </div>
          <div className="mt-2 h-1.5 w-full bg-slate-100 rounded-full overflow-hidden">
            <div
              className={`h-full rounded-full ${budgetPct >= 90 ? "bg-rose-500" : "bg-indigo-500"}`}
              style={{ width: `${budgetPct}%` }}
            />
          </div>
          <div className="mt-1.5 text-[11px] text-slate-500">
            满载日耗预估：{project.estimate.daily_total} 积分
          </div>
        </div>
      </div>

      {/* ECharts 双趋势图 + 14 天积分消耗 */}
      <TrendCharts
        trends={trends}
        loading={trendsLoading}
        range={range}
        onRangeChange={onRangeChange}
        dailyBudget={project.daily_budget_points}
      />

      {/* 业务分组健康矩阵 + 30 次心跳重点观察 */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="px-4 py-3.5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900">业务分组健康矩阵</h3>
            <span className="text-xs text-slate-400">点击分组直达监控列表</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-slate-50 text-slate-500">
                <tr>
                  <th className="text-left font-medium px-4 py-2.5">业务分组</th>
                  <th className="text-right font-medium px-3 py-2.5">启用/总数</th>
                  <th className="text-right font-medium px-3 py-2.5">健康</th>
                  <th className="text-right font-medium px-3 py-2.5">异常</th>
                  <th className="text-right font-medium px-4 py-2.5">均耗时</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {groups.map((g) => (
                  <tr
                    key={g.group}
                    onClick={() => onJumpToGroup(g.group)}
                    className="hover:bg-indigo-50/40 cursor-pointer transition"
                  >
                    <td className="px-4 py-2.5 font-medium text-slate-800">{g.group}</td>
                    <td className="px-3 py-2.5 text-right font-mono text-slate-600">
                      {g.active}/{g.total}
                    </td>
                    <td className="px-3 py-2.5 text-right font-mono text-emerald-600 font-medium">{g.healthy}</td>
                    <td className="px-3 py-2.5 text-right font-mono">
                      <span className={g.failed > 0 ? "text-rose-600 font-semibold" : "text-slate-400"}>
                        {g.failed}
                      </span>
                    </td>
                    <td className="px-4 py-2.5 text-right font-mono text-slate-600">
                      {formatLatency(g.avg_latency_ms)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
          <div className="px-4 py-3.5 border-b border-slate-100 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-slate-900">重点监控项 · 最近 30 次心跳与 24h SLA</h3>
            <span className="text-xs text-slate-400">异常项自动置顶</span>
          </div>
          <div className="divide-y divide-slate-100 max-h-[380px] overflow-y-auto">
            {rankedChecks.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-400">当前项目暂无已启用的监控项</div>
            ) : (
              rankedChecks.map(({ check, hb, rec }) => (
                <div key={check.id} className="px-4 py-2.5 flex items-center justify-between gap-3 hover:bg-slate-50/70">
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-medium text-slate-800 truncate">{check.name}</div>
                    <div className="text-[11px] text-slate-400 font-mono truncate">
                      {check.group} · {rec ? formatLatency(rec.latency_ms) : "待首检"}
                    </div>
                  </div>
                  <HeartbeatBar bars={hb.bars} slots={24} heightClass="h-4" />
                  <div className="w-14 text-right font-mono text-xs shrink-0">
                    {hb.sla_24h_pct !== null ? (
                      <span
                        className={
                          hb.sla_24h_pct < 99 ? "text-rose-600 font-semibold" : "text-emerald-600 font-medium"
                        }
                      >
                        {hb.sla_24h_pct}%
                      </span>
                    ) : (
                      <span className="text-slate-400">—</span>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
