import type { CheckType } from "../types";

export function formatTime(ts: number | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

export function formatShortTime(ts: number | null | undefined): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function formatLatency(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return `${Math.round(ms)} ms`;
}

export function formatInterval(sec: number): string {
  if (sec < 60) return `${sec}s`;
  if (sec % 3600 === 0) return `${sec / 3600}h`;
  if (sec % 60 === 0) return `${sec / 60}m`;
  return `${sec}s`;
}

export const CHECK_TYPE_META: Record<
  CheckType,
  { label: string; tier: "L1" | "L2" | "L3" | "L0"; badge: string; desc: string }
> = {
  http_ping: {
    label: "L1 HTTP 探活",
    tier: "L1",
    badge: "bg-sky-50 text-sky-700 ring-sky-200",
    desc: "状态码、正文关键字与 HTTPS 证书剩余天数检查",
  },
  sitemap_audit: {
    label: "L1 全站死链巡检",
    tier: "L1",
    badge: "bg-cyan-50 text-cyan-700 ring-cyan-200",
    desc: "并发扫描 sitemap.xml 或 llms.txt 下全部页面 404/5xx",
  },
  proxy_probe: {
    label: "L2 代理转发探针",
    tier: "L2",
    badge: "bg-amber-50 text-amber-700 ring-amber-200",
    desc: "经 HTTP/HTTPS 代理发起真实出网请求，支持 407 鉴权隔离",
  },
  api_request: {
    label: "L2 同步 API 探针",
    tier: "L2",
    badge: "bg-indigo-50 text-indigo-700 ring-indigo-200",
    desc: "JSON/Form 请求、JSONPath 业务断言与控制台 session_auth 保活",
  },
  api_async: {
    label: "L2 异步任务探针",
    tier: "L2",
    badge: "bg-violet-50 text-violet-700 ring-violet-200",
    desc: "两步提交 → 提取 task_id → 轮询终态，适合采集/AI 异步接口",
  },
  browser_render: {
    label: "L3 浏览器渲染",
    tier: "L3",
    badge: "bg-fuchsia-50 text-fuchsia-700 ring-fuchsia-200",
    desc: "Playwright 真实渲染，捕获白屏、JS 报错、裂图并自动截屏",
  },
  metric_ingest: {
    label: "L0 被动指标接入",
    tier: "L0",
    badge: "bg-slate-100 text-slate-600 ring-slate-200",
    desc: "由外部服务端主动推送汇总指标到 /ingest",
  },
};

export function isHealthyOutcome(outcome: string | undefined): boolean {
  return outcome === "success" || outcome === "reachable" || outcome === "reachable_auth_required";
}

export function outcomeLabel(outcome: string | undefined): { text: string; cls: string } {
  if (!outcome) return { text: "待首检", cls: "bg-slate-100 text-slate-500 ring-slate-200" };
  if (isHealthyOutcome(outcome)) {
    return { text: "健康", cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" };
  }
  return { text: "异常", cls: "bg-rose-50 text-rose-700 ring-rose-200" };
}

export function deliveryStatusLabel(status: string): { text: string; cls: string } {
  switch (status) {
    case "sent":
      return { text: "已送达", cls: "bg-emerald-50 text-emerald-700 ring-emerald-200" };
    case "send_failed":
      return { text: "发送失败", cls: "bg-rose-50 text-rose-700 ring-rose-200" };
    case "dry_run_previewed":
      return { text: "干跑预览", cls: "bg-amber-50 text-amber-700 ring-amber-200" };
    case "unsent_no_channel":
      return { text: "未配通道", cls: "bg-slate-100 text-slate-600 ring-slate-200" };
    default:
      return { text: status, cls: "bg-slate-100 text-slate-600 ring-slate-200" };
  }
}
