import { useEffect, useRef } from "react";
import * as echarts from "echarts";
import type { ProjectTrends } from "../types";

interface Props {
  trends: ProjectTrends | null;
  loading: boolean;
  range: "24h" | "7d" | "14d";
  onRangeChange: (r: "24h" | "7d" | "14d") => void;
  dailyBudget: number;
}

export function TrendCharts({ trends, loading, range, onRangeChange, dailyBudget }: Props) {
  const mainRef = useRef<HTMLDivElement | null>(null);
  const spendRef = useRef<HTMLDivElement | null>(null);
  const mainChart = useRef<echarts.ECharts | null>(null);
  const spendChart = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el1 = mainRef.current;
    const el2 = spendRef.current;
    if (!el1 || !el2) return;
    const c1 = echarts.init(el1);
    const c2 = echarts.init(el2);
    mainChart.current = c1;
    spendChart.current = c2;

    const ro = new ResizeObserver(() => {
      c1.resize();
      c2.resize();
    });
    ro.observe(el1);
    ro.observe(el2);

    return () => {
      ro.disconnect();
      c1.dispose();
      c2.dispose();
      mainChart.current = null;
      spendChart.current = null;
    };
  }, []);

  useEffect(() => {
    const c1 = mainChart.current;
    const c2 = spendChart.current;
    if (!c1 || !c2 || !trends) return;

    const labels = trends.buckets.map((b) => b.label);
    const avail = trends.buckets.map((b) => b.availability_pct);
    const p90 = trends.buckets.map((b) => b.p90_latency_ms);
    const avg = trends.buckets.map((b) => b.avg_latency_ms);

    c1.setOption({
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(15, 23, 42, 0.94)",
        borderWidth: 0,
        textStyle: { color: "#f8fafc", fontSize: 12 },
      },
      legend: {
        top: 0,
        left: "center",
        textStyle: { color: "#475569", fontSize: 12 },
        data: ["可用率 (%)", "P90 延迟 (ms)", "平均延迟 (ms)"],
      },
      grid: { left: 48, right: 56, top: 44, bottom: 26 },
      xAxis: {
        type: "category",
        data: labels,
        axisLine: { lineStyle: { color: "#cbd5e1" } },
        axisLabel: { color: "#64748b", fontSize: 11 },
      },
      yAxis: [
        {
          type: "value",
          name: "可用率%",
          min: 0,
          max: 100,
          nameTextStyle: { color: "#64748b", fontSize: 11 },
          axisLabel: { color: "#64748b", fontSize: 11, formatter: "{value}%" },
          splitLine: { lineStyle: { color: "#f1f5f9" } },
        },
        {
          type: "value",
          name: "延迟ms",
          nameTextStyle: { color: "#64748b", fontSize: 11 },
          axisLabel: { color: "#64748b", fontSize: 11 },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: "可用率 (%)",
          type: "line",
          yAxisIndex: 0,
          smooth: 0.25,
          connectNulls: false,
          symbolSize: 5,
          data: avail,
          itemStyle: { color: "#10b981" },
          lineStyle: { width: 2.5 },
          areaStyle: {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: "rgba(16, 185, 129, 0.22)" },
              { offset: 1, color: "rgba(16, 185, 129, 0.01)" },
            ]),
          },
        },
        {
          name: "P90 延迟 (ms)",
          type: "line",
          yAxisIndex: 1,
          smooth: 0.25,
          connectNulls: false,
          symbolSize: 4,
          data: p90,
          itemStyle: { color: "#6366f1" },
          lineStyle: { width: 2 },
        },
        {
          name: "平均延迟 (ms)",
          type: "line",
          yAxisIndex: 1,
          smooth: 0.25,
          connectNulls: false,
          symbolSize: 3,
          data: avg,
          itemStyle: { color: "#94a3b8" },
          lineStyle: { width: 1.5, type: "dashed" },
        },
      ],
    });

    const days = trends.daily_spend.map((d) => d.day.slice(5));
    const spent = trends.daily_spend.map((d) => d.spent_points);

    c2.setOption({
      tooltip: {
        trigger: "axis",
        backgroundColor: "rgba(15, 23, 42, 0.94)",
        borderWidth: 0,
        textStyle: { color: "#f8fafc", fontSize: 12 },
      },
      grid: { left: 42, right: 16, top: 28, bottom: 26 },
      xAxis: {
        type: "category",
        data: days,
        axisLine: { lineStyle: { color: "#cbd5e1" } },
        axisLabel: { color: "#64748b", fontSize: 11 },
      },
      yAxis: {
        type: "value",
        name: "积分",
        nameTextStyle: { color: "#64748b", fontSize: 11 },
        axisLabel: { color: "#64748b", fontSize: 11 },
        splitLine: { lineStyle: { color: "#f1f5f9" } },
      },
      series: [
        {
          name: "当日消耗积分",
          type: "bar",
          barMaxWidth: 18,
          data: spent,
          itemStyle: {
            borderRadius: [4, 4, 0, 0],
            color: (params: { value: number }) =>
              dailyBudget > 0 && params.value >= dailyBudget ? "#f43f5e" : "#4f46e5",
          },
          markLine:
            dailyBudget > 0
              ? {
                  silent: true,
                  symbol: "none",
                  label: { formatter: `预算上限 ${dailyBudget}`, color: "#e11d48", fontSize: 10 },
                  lineStyle: { color: "#fb7185", type: "dashed" },
                  data: [{ yAxis: dailyBudget }],
                }
              : undefined,
        },
      ],
    });
  }, [trends, dailyBudget]);

  return (
    <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
      <div className="xl:col-span-2 bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-3">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">可用率与 P90 延迟趋势</h3>
            <p className="text-xs text-slate-500 mt-0.5">
              {trends
                ? `统计样本 ${trends.summary.total_runs} 次 · 成功率 ${
                    trends.summary.availability_pct !== null ? `${trends.summary.availability_pct}%` : "—"
                  } · P90 ${trends.summary.p90_latency_ms !== null ? `${trends.summary.p90_latency_ms} ms` : "—"}`
                : "加载中…"}
            </p>
          </div>
          <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-medium">
            {(["24h", "7d", "14d"] as const).map((r) => (
              <button
                key={r}
                onClick={() => onRangeChange(r)}
                className={`px-2.5 py-1 rounded-md transition ${
                  range === r ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600 hover:text-slate-900"
                }`}
              >
                {r === "24h" ? "近 24 小时" : r === "7d" ? "近 7 天" : "近 14 天"}
              </button>
            ))}
          </div>
        </div>
        <div className="relative">
          <div ref={mainRef} className="w-full h-64" />
          {loading && (
            <div className="absolute inset-0 bg-white/50 flex items-center justify-center text-xs text-slate-500">
              刷新趋势数据…
            </div>
          )}
        </div>
      </div>

      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs p-4">
        <div className="mb-3">
          <h3 className="text-sm font-semibold text-slate-900">近 14 天积分消耗</h3>
          <p className="text-xs text-slate-500 mt-0.5">
            {dailyBudget > 0 ? `项目日预算硬上限：${dailyBudget} 积分` : "当前项目为 0 积分免费监控"}
          </p>
        </div>
        <div ref={spendRef} className="w-full h-64" />
      </div>
    </div>
  );
}
