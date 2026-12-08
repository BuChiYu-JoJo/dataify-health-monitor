import type { HeartbeatBarPoint } from "../types";
import { formatLatency, formatShortTime, isHealthyOutcome } from "../utils/format";

interface Props {
  bars: HeartbeatBarPoint[];
  slots?: number;
  heightClass?: string;
}

export function HeartbeatBar({ bars, slots = 30, heightClass = "h-5" }: Props) {
  const padded: (HeartbeatBarPoint | null)[] = [];
  const missing = Math.max(0, slots - bars.length);
  for (let i = 0; i < missing; i++) padded.push(null);
  for (const pt of bars.slice(-slots)) padded.push(pt);

  return (
    <div className={`inline-flex items-center gap-[1.5px] ${heightClass}`} aria-label="最近探测心跳条">
      {padded.map((pt, idx) => {
        if (!pt) {
          return (
            <span
              key={idx}
              className="w-[3px] h-full rounded-[1px] bg-slate-200/80"
              title="暂无探测记录"
            />
          );
        }
        const ok = isHealthyOutcome(pt.outcome);
        const title = `${formatShortTime(pt.ts)} | ${ok ? "健康" : "异常"}${
          pt.status ? ` HTTP ${pt.status}` : ""
        }${pt.latency_ms !== null ? ` · ${formatLatency(pt.latency_ms)}` : ""}${
          pt.error_class && !ok ? ` (${pt.error_class})` : ""
        }`;
        return (
          <span
            key={idx}
            title={title}
            className={`w-[3px] h-full rounded-[1px] transition-transform hover:scale-y-110 ${
              ok ? "bg-emerald-500 hover:bg-emerald-600" : "bg-rose-500 hover:bg-rose-600"
            }`}
          />
        );
      })}
    </div>
  );
}
