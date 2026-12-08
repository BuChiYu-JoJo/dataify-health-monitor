import { AlertTriangle, CheckCircle2, ExternalLink, X, XCircle } from "lucide-react";
import { formatLatency, isHealthyOutcome } from "../utils/format";

export interface TestRunState {
  checkName: string;
  checkId: string;
  projectId: string;
  loading: boolean;
  needsCostConfirm?: number;
  error?: string;
  result?: Record<string, unknown>;
  evidence?: Record<string, unknown>;
}

interface Props {
  state: TestRunState | null;
  onClose: () => void;
  onConfirmPaid: () => void;
}

export function TestResultModal({ state, onClose, onConfirmPaid }: Props) {
  if (!state) return null;

  const outcome = String(state.result?.outcome || "");
  const ok = isHealthyOutcome(outcome);
  const deadLinks = Array.isArray(state.evidence?.dead_links)
    ? (state.evidence?.dead_links as Array<{ url: string; status?: number; error?: string }>)
    : [];
  const screenshotFile = typeof state.evidence?.screenshot_file === "string" ? state.evidence.screenshot_file : null;
  const screenshotUrl = screenshotFile
    ? `/api/screenshots/${encodeURIComponent(state.projectId)}/${encodeURIComponent(screenshotFile)}`
    : null;

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/45 backdrop-blur-[1px] flex items-center justify-center p-4">
      <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-2xl max-h-[86vh] flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-slate-100">
          <div>
            <h3 className="font-semibold text-slate-900">单次探测结果：{state.checkName}</h3>
            <p className="text-xs text-slate-500 font-mono mt-0.5">{state.checkId}</p>
          </div>
          <button onClick={onClose} className="p-1 text-slate-400 hover:text-slate-600 rounded-lg">
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-4 text-sm">
          {state.loading && (
            <div className="py-12 text-center text-slate-500">
              <div className="inline-block w-6 h-6 border-2 border-indigo-600 border-t-transparent rounded-full animate-spin mb-3" />
              <div>正在执行实时探测，请稍候…</div>
            </div>
          )}

          {!state.loading && state.needsCostConfirm !== undefined && (
            <div className="rounded-xl bg-amber-50 border border-amber-200 p-4 space-y-3">
              <div className="flex items-start gap-2.5">
                <AlertTriangle className="w-5 h-5 text-amber-600 shrink-0 mt-0.5" />
                <div>
                  <div className="font-semibold text-amber-900">付费探针二次确认</div>
                  <p className="text-xs text-amber-800 mt-1">
                    本次试跑预计消耗 <b>{state.needsCostConfirm} 积分</b>（受项目每日预算熔断保护），确认后才会发出真实请求。
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-2">
                <button
                  onClick={onClose}
                  className="px-3.5 py-1.5 text-xs font-medium bg-white border border-amber-300 text-amber-900 rounded-lg"
                >
                  取消
                </button>
                <button
                  onClick={onConfirmPaid}
                  className="px-3.5 py-1.5 text-xs font-medium bg-amber-600 text-white rounded-lg hover:bg-amber-700"
                >
                  确认扣费并试跑
                </button>
              </div>
            </div>
          )}

          {!state.loading && state.error && !state.needsCostConfirm && (
            <div className="rounded-xl bg-rose-50 border border-rose-200 p-4 text-rose-800 text-xs">
              {state.error}
            </div>
          )}

          {!state.loading && state.result && (
            <>
              <div
                className={`rounded-xl p-4 border flex items-center justify-between ${
                  ok ? "bg-emerald-50/70 border-emerald-200" : "bg-rose-50/70 border-rose-200"
                }`}
              >
                <div className="flex items-center gap-2.5">
                  {ok ? (
                    <CheckCircle2 className="w-5 h-5 text-emerald-600" />
                  ) : (
                    <XCircle className="w-5 h-5 text-rose-600" />
                  )}
                  <div>
                    <div className={`font-semibold ${ok ? "text-emerald-900" : "text-rose-900"}`}>
                      {ok ? "探测健康" : "探测异常"}（{outcome}）
                    </div>
                    {Boolean(state.result.error) && (
                      <div className="text-xs text-rose-700 mt-0.5">{String(state.result.error)}</div>
                    )}
                  </div>
                </div>
                <div className="text-right text-xs text-slate-600 font-mono">
                  <div>HTTP {state.result.status !== null && state.result.status !== undefined ? String(state.result.status) : "—"}</div>
                  <div>{formatLatency(state.result.latency_ms as number | null)}</div>
                </div>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 text-xs">
                <div className="bg-slate-50 rounded-lg p-2.5 border border-slate-100">
                  <div className="text-slate-400">错误分类</div>
                  <div className="font-mono font-medium text-slate-800 mt-0.5">{String(state.result.error_class || "ok")}</div>
                </div>
                <div className="bg-slate-50 rounded-lg p-2.5 border border-slate-100">
                  <div className="text-slate-400">业务码</div>
                  <div className="font-mono font-medium text-slate-800 mt-0.5">
                    {state.result.biz_code !== null && state.result.biz_code !== undefined ? String(state.result.biz_code) : "—"}
                  </div>
                </div>
                <div className="bg-slate-50 rounded-lg p-2.5 border border-slate-100">
                  <div className="text-slate-400">Task ID</div>
                  <div className="font-mono font-medium text-slate-800 mt-0.5 truncate">
                    {String(state.result.task_id || "—")}
                  </div>
                </div>
                <div className="bg-slate-50 rounded-lg p-2.5 border border-slate-100">
                  <div className="text-slate-400">本次消耗</div>
                  <div className="font-mono font-medium text-slate-800 mt-0.5">
                    {Number(state.result.estimated_cost || 0)} 积分
                  </div>
                </div>
              </div>

              {deadLinks.length > 0 && (
                <div className="border border-rose-200 rounded-xl overflow-hidden">
                  <div className="px-3.5 py-2 bg-rose-50 text-xs font-semibold text-rose-800">
                    全站死链明细（展示前 {deadLinks.length} 条）
                  </div>
                  <div className="max-h-48 overflow-y-auto divide-y divide-slate-100 text-xs">
                    {deadLinks.map((d, i) => (
                      <div key={i} className="px-3.5 py-2 flex items-center justify-between gap-3">
                        <span className="font-mono text-slate-700 truncate">{d.url}</span>
                        <span className="shrink-0 text-rose-700 font-mono">
                          {d.status ? `HTTP ${d.status}` : d.error || "ERR"}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {screenshotUrl && (
                <div className="border border-slate-200 rounded-xl overflow-hidden">
                  <div className="px-3.5 py-2 bg-slate-50 flex items-center justify-between text-xs font-medium text-slate-700">
                    <span>L3 浏览器现场截图</span>
                    <a
                      href={screenshotUrl}
                      target="_blank"
                      rel="noreferrer"
                      className="text-indigo-600 hover:underline inline-flex items-center gap-1"
                    >
                      新窗口查看 <ExternalLink className="w-3 h-3" />
                    </a>
                  </div>
                  <img src={screenshotUrl} alt="L3 screenshot" className="w-full max-h-72 object-contain bg-slate-900" />
                </div>
              )}

              {state.evidence && Object.keys(state.evidence).length > 0 && (
                <div>
                  <div className="text-xs font-medium text-slate-600 mb-1">结构化证据（已脱敏）</div>
                  <pre className="bg-slate-900 text-slate-100 text-xs p-3 rounded-xl overflow-x-auto max-h-48">
                    {JSON.stringify(state.evidence, null, 2)}
                  </pre>
                </div>
              )}

              {Boolean(state.result.response_head) && (
                <div>
                  <div className="text-xs font-medium text-slate-600 mb-1">脱敏响应前段</div>
                  <pre className="bg-slate-100 text-slate-800 text-xs p-3 rounded-xl overflow-x-auto max-h-36">
                    {String(state.result.response_head)}
                  </pre>
                </div>
              )}
            </>
          )}
        </div>

        <div className="px-5 py-3 bg-slate-50 border-t border-slate-100 flex justify-end">
          <button
            onClick={onClose}
            className="px-4 py-1.5 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-100"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
