import { useEffect, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, RefreshCw, Wrench, XCircle } from "lucide-react";
import { api } from "../api";
import type { PublicStatusPayload } from "../types";
import { formatTime } from "../utils/format";

interface Props {
  projectId: string;
}

const OVERALL_META = {
  operational: {
    label: "所有系统运行正常",
    bg: "bg-emerald-600",
    icon: CheckCircle2,
  },
  degraded: {
    label: "部分服务性能降级或异常",
    bg: "bg-amber-500",
    icon: AlertTriangle,
  },
  major_outage: {
    label: "核心服务存在重大中断",
    bg: "bg-rose-600",
    icon: XCircle,
  },
  maintenance: {
    label: "系统处于计划内维护窗口",
    bg: "bg-indigo-600",
    icon: Wrench,
  },
} as const;

export function PublicStatusPage({ projectId }: Props) {
  const [data, setData] = useState<PublicStatusPayload | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  async function load() {
    setLoading(true);
    setErr(null);
    try {
      const res = await api.getPublicStatus(projectId);
      setData(res);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "状态页不可用");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 30000);
    return () => clearInterval(timer);
  }, [projectId]);

  if (loading && !data) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center text-sm text-slate-500">
        正在加载服务运行状态…
      </div>
    );
  }

  if (err || !data) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-4">
        <div className="bg-white border border-slate-200 rounded-2xl p-8 max-w-md w-full text-center space-y-3 shadow-sm">
          <Activity className="w-8 h-8 text-slate-400 mx-auto" />
          <h1 className="text-base font-semibold text-slate-900">状态页未开放或不存在</h1>
          <p className="text-xs text-slate-500">{err || "请向管理员确认该项目已开启公开状态页"}</p>
          <a href="/" className="inline-block text-xs text-indigo-600 hover:underline pt-2">
            返回监控控制台
          </a>
        </div>
      </div>
    );
  }

  const meta = OVERALL_META[data.overall_status] || OVERALL_META.operational;
  const StatusIcon = meta.icon;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <div className="max-w-4xl mx-auto px-4 py-10 space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-xl bg-slate-900 text-white flex items-center justify-center">
              <Activity className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-xl font-bold text-slate-900">{data.title}</h1>
              <p className="text-xs text-slate-500">实时服务健康状态页（已脱敏 · 每 30 秒自动刷新）</p>
            </div>
          </div>
          <button
            onClick={() => void load()}
            className="px-3 py-1.5 text-xs font-medium text-slate-600 bg-white border border-slate-200 rounded-lg hover:bg-slate-100 inline-flex items-center gap-1.5"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            刷新
          </button>
        </header>

        {/* 总体横幅 */}
        <div className={`${meta.bg} text-white rounded-2xl p-5 shadow-sm flex flex-wrap items-center justify-between gap-3`}>
          <div className="flex items-center gap-3">
            <StatusIcon className="w-6 h-6 shrink-0" />
            <div>
              <div className="text-base font-bold">{meta.label}</div>
              {data.maintenance.active && data.maintenance.reason && (
                <div className="text-xs text-white/90 mt-0.5">
                  维护原因：{data.maintenance.reason}
                  {data.maintenance.ends_at ? `（预计结束：${formatTime(data.maintenance.ends_at)}）` : ""}
                </div>
              )}
            </div>
          </div>
          <div className="text-right text-xs text-white/90 font-mono">
            <div>
              正常服务 {data.summary.operational_services} / {data.summary.total_services}
            </div>
            <div>更新时间：{formatTime(data.generated_at)}</div>
          </div>
        </div>

        {/* 摘要指标 */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div className="bg-white rounded-xl border border-slate-200/80 p-4">
            <div className="text-xs text-slate-500">近 24 小时综合可用率</div>
            <div className="text-2xl font-bold text-slate-900 mt-1 font-mono">
              {data.summary.sla_24h_pct !== null ? `${data.summary.sla_24h_pct}%` : "—"}
            </div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200/80 p-4">
            <div className="text-xs text-slate-500">近 7 天综合可用率</div>
            <div className="text-2xl font-bold text-slate-900 mt-1 font-mono">
              {data.summary.sla_7d_pct !== null ? `${data.summary.sla_7d_pct}%` : "—"}
            </div>
          </div>
          <div className="bg-white rounded-xl border border-slate-200/80 p-4">
            <div className="text-xs text-slate-500">当前活跃事件</div>
            <div
              className={`text-2xl font-bold mt-1 font-mono ${
                data.active_incidents_count > 0 ? "text-rose-600" : "text-emerald-600"
              }`}
            >
              {data.active_incidents_count}
            </div>
          </div>
        </div>

        {/* 分组健康条 */}
        <div className="bg-white rounded-2xl border border-slate-200/80 shadow-xs divide-y divide-slate-100 overflow-hidden">
          <div className="px-5 py-3.5 bg-slate-50/70 flex items-center justify-between text-xs font-medium text-slate-600">
            <span>各业务模块运行状态（最近 30 次心跳）</span>
            <span>绿色 = 正常 · 红色 = 异常</span>
          </div>
          {data.groups.map((g) => (
            <div key={g.name} className="px-5 py-4 space-y-2">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2">
                  <span
                    className={`w-2.5 h-2.5 rounded-full ${
                      g.status === "operational"
                        ? "bg-emerald-500"
                        : g.status === "major_outage"
                        ? "bg-rose-500"
                        : "bg-amber-500"
                    }`}
                  />
                  <span className="text-sm font-semibold text-slate-900">{g.name}</span>
                  <span className="text-xs text-slate-400">
                    ({g.operational}/{g.total} 正常)
                  </span>
                </div>
                <span className="text-xs font-mono text-slate-600">
                  {g.sla_24h_pct !== null ? `24h SLA ${g.sla_24h_pct}%` : "运行中"}
                </span>
              </div>
              <div className="grid grid-cols-30 gap-1 h-6">
                {g.bars.map((st, idx) => (
                  <div
                    key={idx}
                    className={`rounded-xs ${
                      st === "up" ? "bg-emerald-500" : st === "down" ? "bg-rose-500" : "bg-slate-200/80"
                    }`}
                  />
                ))}
              </div>
            </div>
          ))}
        </div>

        <footer className="text-center text-xs text-slate-400 pt-2">
          Powered by Universal Health Monitor · 仅展示脱敏运行态势，不暴露任何内部端点或配置
        </footer>
      </div>
    </div>
  );
}
