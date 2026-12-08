import { useState } from "react";
import { AlertTriangle, Play, ShieldCheck, X } from "lucide-react";
import type { SchedulerStatus } from "../types";

interface Props {
  open: boolean;
  scheduler: SchedulerStatus;
  onClose: () => void;
  onStart: (opts: {
    enable_paid: boolean;
    enable_browser: boolean;
    dry_run_notify: boolean;
    tick_seconds: number;
    confirm_paid: boolean;
  }) => Promise<void>;
}

export function SchedulerModal({ open, scheduler, onClose, onStart }: Props) {
  const [enablePaid, setEnablePaid] = useState(false);
  const [confirmPaid, setConfirmPaid] = useState(false);
  const [enableBrowser, setEnableBrowser] = useState(false);
  const [dryRun, setDryRun] = useState(false);
  const [tickSeconds, setTickSeconds] = useState(15);
  const [submitting, setSubmitting] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  if (!open) return null;

  const needsPaidAck = enablePaid && scheduler.total_daily_cost > 0;

  async function handleSubmit() {
    if (needsPaidAck && !confirmPaid) {
      setErr("请先勾选确认开启付费监控项");
      return;
    }
    setErr(null);
    setSubmitting(true);
    try {
      await onStart({
        enable_paid: enablePaid,
        enable_browser: enableBrowser,
        dry_run_notify: dryRun,
        tick_seconds: tickSeconds,
        confirm_paid: confirmPaid,
      });
      onClose();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "启动失败");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/45 backdrop-blur-[1px] flex items-center justify-center p-4">
      <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-lg overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <div className="flex items-center gap-2">
            <Play className="w-4 h-4 text-indigo-600" />
            <h3 className="font-semibold text-slate-900">启动后台定时巡检调度</h3>
          </div>
          <button onClick={onClose} className="p-1 text-slate-400 hover:text-slate-600 rounded-lg">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 space-y-4 text-sm">
          <div className="rounded-xl bg-emerald-50/70 border border-emerald-200/80 p-3.5 flex items-start gap-2.5">
            <ShieldCheck className="w-4 h-4 text-emerald-600 mt-0.5 shrink-0" />
            <div className="text-xs text-emerald-900 leading-relaxed">
              <div className="font-semibold">默认基线免费执行（0 积分消耗）</div>
              <div className="mt-0.5 text-emerald-800">
                自动巡检全部已启用的 <b>L1 探活/全站死链（{scheduler.l1_check_count} 项）</b> 与{" "}
                <b>免费 L2 接口/代理（{scheduler.free_l2_check_count} 项）</b>，按各自周期执行。
              </div>
            </div>
          </div>

          <label className="flex items-start gap-3 p-3 rounded-xl border border-slate-200 hover:bg-slate-50 cursor-pointer">
            <input
              type="checkbox"
              checked={enablePaid}
              onChange={(e) => {
                setEnablePaid(e.target.checked);
                if (!e.target.checked) setConfirmPaid(false);
              }}
              className="mt-1 rounded border-slate-300 text-indigo-600"
            />
            <div className="flex-1">
              <div className="font-medium text-slate-900">
                开启付费 L2 探针（共 {scheduler.paid_check_count} 项）
              </div>
              <div className="text-xs text-slate-500 mt-0.5">
                预计全项目合计日耗 <b className="text-amber-700">{scheduler.total_daily_cost} 积分</b>，受各项目每日硬预算熔断保护。
              </div>
            </div>
          </label>

          {needsPaidAck && (
            <label className="flex items-start gap-2.5 p-3 rounded-xl bg-amber-50 border border-amber-200 cursor-pointer">
              <input
                type="checkbox"
                checked={confirmPaid}
                onChange={(e) => setConfirmPaid(e.target.checked)}
                className="mt-0.5 rounded border-amber-400 text-amber-600"
              />
              <span className="text-xs text-amber-900">
                <AlertTriangle className="w-3.5 h-3.5 inline mr-1 -mt-0.5 text-amber-600" />
                我已确认开启上述 {scheduler.paid_check_count} 项付费探针（预计日耗 {scheduler.total_daily_cost} 积分）。
              </span>
            </label>
          )}

          <label className="flex items-start gap-3 p-3 rounded-xl border border-slate-200 hover:bg-slate-50 cursor-pointer">
            <input
              type="checkbox"
              checked={enableBrowser}
              disabled={!scheduler.playwright_available}
              onChange={(e) => setEnableBrowser(e.target.checked)}
              className="mt-1 rounded border-slate-300 text-indigo-600"
            />
            <div className="flex-1">
              <div className="font-medium text-slate-900">
                开启 L3 Playwright 浏览器渲染（{scheduler.l3_check_count} 项）
              </div>
              <div className="text-xs text-slate-500 mt-0.5">
                {scheduler.playwright_available
                  ? "单并发独立线程执行，异常自动抓白屏/JS 报错并截屏。"
                  : "当前环境未安装 Playwright，已自动置灰。"}
              </div>
            </div>
          </label>

          <label className="flex items-start gap-3 p-3 rounded-xl border border-slate-200 hover:bg-slate-50 cursor-pointer">
            <input
              type="checkbox"
              checked={dryRun}
              onChange={(e) => setDryRun(e.target.checked)}
              className="mt-1 rounded border-slate-300 text-indigo-600"
            />
            <div className="flex-1">
              <div className="font-medium text-slate-900">干跑模式（仅落库与本地预览，不外发钉钉/Webhook）</div>
              <div className="text-xs text-slate-500 mt-0.5">适合初次验证调度与告警规则，确认无误后关闭此项即可正式推送。</div>
            </div>
          </label>

          <div className="flex items-center justify-between pt-1">
            <span className="text-xs text-slate-600">调度扫描心跳间隔（秒）</span>
            <input
              type="number"
              min={5}
              max={300}
              value={tickSeconds}
              onChange={(e) => setTickSeconds(Number(e.target.value) || 15)}
              className="w-24 px-2.5 py-1.5 text-sm border border-slate-300 rounded-lg text-right"
            />
          </div>

          {err && <div className="p-2.5 rounded-lg bg-rose-50 text-rose-700 text-xs">{err}</div>}
        </div>

        <div className="px-5 py-3.5 bg-slate-50 border-t border-slate-100 flex justify-end gap-2">
          <button
            onClick={onClose}
            className="px-4 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-100"
          >
            取消
          </button>
          <button
            onClick={handleSubmit}
            disabled={submitting}
            className="px-4 py-2 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-60"
          >
            {submitting ? "启动中…" : "确认启动巡检"}
          </button>
        </div>
      </div>
    </div>
  );
}
