import { useEffect, useState, type FormEvent } from "react";
import { Code2, SlidersHorizontal, X } from "lucide-react";
import type { CheckType, MonitorCheck, TechnicalOwner } from "../types";
import { CHECK_TYPE_META } from "../utils/format";

interface Props {
  open: boolean;
  editing: MonitorCheck | null;
  existingGroups: string[];
  owners: TechnicalOwner[];
  onClose: () => void;
  onSave: (check: Record<string, unknown>, isEdit: boolean) => Promise<void>;
}

const DEFAULT_CONFIGS: Record<CheckType, Record<string, unknown>> = {
  http_ping: {
    url: "https://example.com/",
    method: "GET",
    expected_status: [200, 399],
    keyword: "",
    timeout_s: 15,
    retries: 1,
    check_tls_days: 14,
  },
  sitemap_audit: {
    index_url: "https://example.com/sitemap.xml",
    format: "auto",
    workers: 10,
    timeout_s: 12,
    max_urls: 500,
    max_dead_links: 0,
  },
  proxy_probe: {
    proxy_url: "{{ENV:MY_PROXY_ENDPOINT}}",
    target_url: "https://ipinfo.dataify.cc",
    timeout_s: 20,
    expected_status: [200, 299],
    keyword: "",
    retries: 1,
  },
  api_request: {
    url: "https://api.example.com/v1/health",
    method: "POST",
    headers: { Authorization: "Bearer {{ENV:MY_API_TOKEN}}" },
    body_json: {},
    timeout_s: 20,
    assertions: {
      status_in: [200],
      biz_code_path: "$.code",
      biz_code_expect: [200, 0],
      non_empty_path: "$.data",
    },
  },
  api_async: {
    submit: {
      url: "https://api.example.com/v1/tasks",
      method: "POST",
      headers: { Authorization: "Bearer {{ENV:MY_API_TOKEN}}" },
      body_json: {},
      task_id_path: "$.data.task_id",
      timeout_s: 25,
    },
    poll: {
      url: "https://api.example.com/v1/tasks/status",
      method: "POST",
      headers: { Authorization: "Bearer {{ENV:MY_API_TOKEN}}" },
      body_json: { task_id: "{{task_id}}" },
      status_path: "$.data.status",
      success_values: ["Ready", "ready", "success"],
      fail_values: ["Failed", "failed", "error"],
      max_wait_s: 180,
      interval_s: 10,
    },
  },
  browser_render: {
    url: "https://example.com/",
    wait_selector: "body",
    min_text_len: 50,
    timeout_ms: 25000,
    max_console_errors: 0,
    max_broken_images: 0,
    capture_screenshot_on_fail: true,
  },
  metric_ingest: {
    source_hint: "POST /api/projects/<pid>/ingest",
  },
};

export function MonitorDrawer({ open, editing, existingGroups, owners, onClose, onSave }: Props) {
  const isEdit = Boolean(editing);
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [group, setGroup] = useState("核心业务");
  const [type, setType] = useState<CheckType>("http_ping");
  const [enabled, setEnabled] = useState(true);
  const [intervalS, setIntervalS] = useState(120);
  const [cost, setCost] = useState(0);
  const [notes, setNotes] = useState("");
  const [ownerId, setOwnerId] = useState("");
  const [repeatMode, setRepeatMode] = useState<"off" | "each_run" | "interval">("off");
  const [repeatIntervalS, setRepeatIntervalS] = useState(1800);
  const [voiceEscalation, setVoiceEscalation] = useState(false);
  const [asyncRetryCount, setAsyncRetryCount] = useState(0);

  const [jsonMode, setJsonMode] = useState(false);
  const [cfgObj, setCfgObj] = useState<Record<string, unknown>>(DEFAULT_CONFIGS.http_ping);
  const [cfgJsonText, setCfgJsonText] = useState("");

  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setErr(null);
    if (editing) {
      setId(editing.id);
      setName(editing.name);
      setGroup(editing.group || "核心业务");
      setType(editing.type);
      setEnabled(editing.enabled);
      setIntervalS(editing.interval_s);
      setCost(editing.estimated_cost);
      setNotes(editing.notes || "");
      setOwnerId(editing.owner_id || "");
      setRepeatMode(editing.repeat_mode || "off");
      setRepeatIntervalS(editing.repeat_interval_s || 1800);
      setVoiceEscalation(Boolean(editing.voice_escalation));
      setAsyncRetryCount(editing.async_retry_count || 0);
      const cloned = JSON.parse(JSON.stringify(editing.config || {})) as Record<string, unknown>;
      setCfgObj(cloned);
      setCfgJsonText(JSON.stringify(cloned, null, 2));
      setJsonMode(editing.type === "api_async" || editing.type === "metric_ingest");
    } else {
      setId("");
      setName("");
      setGroup(existingGroups[0] || "核心业务");
      setType("http_ping");
      setEnabled(true);
      setIntervalS(120);
      setCost(0);
      setNotes("");
      setOwnerId("");
      setRepeatMode("off");
      setRepeatIntervalS(1800);
      setVoiceEscalation(false);
      setAsyncRetryCount(0);
      const def = JSON.parse(JSON.stringify(DEFAULT_CONFIGS.http_ping)) as Record<string, unknown>;
      setCfgObj(def);
      setCfgJsonText(JSON.stringify(def, null, 2));
      setJsonMode(false);
    }
  }, [open, editing, existingGroups]);

  if (!open) return null;

  function handleTypeChange(nextType: CheckType) {
    setType(nextType);
    if (!isEdit) {
      const def = JSON.parse(JSON.stringify(DEFAULT_CONFIGS[nextType])) as Record<string, unknown>;
      setCfgObj(def);
      setCfgJsonText(JSON.stringify(def, null, 2));
      if (nextType === "sitemap_audit") setIntervalS(1800);
      else if (nextType === "browser_render") setIntervalS(600);
      else if (nextType === "api_async") setIntervalS(3600);
      else setIntervalS(120);
    }
  }

  function patchCfg(key: string, val: unknown) {
    const next = { ...cfgObj, [key]: val };
    setCfgObj(next);
    setCfgJsonText(JSON.stringify(next, null, 2));
  }

  function patchAssertions(key: string, val: unknown) {
    const cur = (cfgObj.assertions as Record<string, unknown> | undefined) || {};
    patchCfg("assertions", { ...cur, [key]: val });
  }

  function toggleMode(toJson: boolean) {
    if (toJson) {
      setCfgJsonText(JSON.stringify(cfgObj, null, 2));
      setJsonMode(true);
      setErr(null);
    } else {
      try {
        const parsed = JSON.parse(cfgJsonText || "{}");
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          setErr("config 必须是合法 JSON 对象");
          return;
        }
        setCfgObj(parsed as Record<string, unknown>);
        setJsonMode(false);
        setErr(null);
      } catch (ex) {
        setErr(`JSON 语法错误：${ex instanceof Error ? ex.message : String(ex)}`);
      }
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    let finalConfig = cfgObj;
    if (jsonMode) {
      try {
        const parsed = JSON.parse(cfgJsonText || "{}");
        if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
          setErr("config 必须是 JSON 对象");
          return;
        }
        finalConfig = parsed as Record<string, unknown>;
      } catch (ex) {
        setErr(`JSON 语法错误：${ex instanceof Error ? ex.message : String(ex)}`);
        return;
      }
    }

    setSaving(true);
    try {
      await onSave(
        {
          id: id.trim(),
          name: name.trim(),
          group: group.trim() || "默认分组",
          type,
          enabled,
          interval_s: Number(intervalS) || 120,
          estimated_cost: Number(cost) || 0,
          notes: notes.trim(),
          owner_id: ownerId,
          repeat_mode: repeatMode,
          repeat_interval_s: Number(repeatIntervalS) || 1800,
          voice_escalation: voiceEscalation,
          async_retry_count: Number(asyncRetryCount) || 0,
          config: finalConfig,
        },
        isEdit
      );
      onClose();
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  const assertions = (cfgObj.assertions as Record<string, unknown> | undefined) || {};

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/45 backdrop-blur-[1px] flex justify-end">
      <div className="bg-white w-full max-w-2xl h-full shadow-2xl flex flex-col">
        <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
          <div>
            <h3 className="text-base font-semibold text-slate-900">
              {isEdit ? `编辑监控器：${editing?.name}` : "新建监控器"}
            </h3>
            <p className="text-xs text-slate-500 mt-0.5">
              支持可视化表单与高级 JSON 切换，敏感凭据请使用 <code className="text-indigo-600">{"{{ENV:VAR_NAME}}"}</code> 引用
            </p>
          </div>
          <button onClick={onClose} className="p-1.5 text-slate-400 hover:text-slate-700 rounded-lg">
            <X className="w-5 h-5" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="flex-1 overflow-y-auto p-6 space-y-5 text-sm">
          {/* 基本信息 */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">监控器 ID *</label>
              <input
                type="text"
                required
                disabled={isEdit}
                value={id}
                onChange={(e) => setId(e.target.value)}
                placeholder="如 l1.www.home 或 l2.api.search"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg font-mono text-xs disabled:bg-slate-100"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">显示名称 *</label>
              <input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="如 官网首页探活"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">业务分组</label>
              <input
                type="text"
                list="group-suggestions"
                value={group}
                onChange={(e) => setGroup(e.target.value)}
                placeholder="如 官网 / 代理网络 / 控制台"
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
              <datalist id="group-suggestions">
                {existingGroups.map((g) => (
                  <option key={g} value={g} />
                ))}
              </datalist>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">探针类型 *</label>
              <select
                value={type}
                onChange={(e) => handleTypeChange(e.target.value as CheckType)}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm bg-white"
              >
                {(Object.keys(CHECK_TYPE_META) as CheckType[]).map((t) => (
                  <option key={t} value={t}>
                    {CHECK_TYPE_META[t].label}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">巡检周期（秒，≥10）</label>
              <input
                type="number"
                min={10}
                max={86400}
                value={intervalS}
                onChange={(e) => setIntervalS(Number(e.target.value))}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">单次预估成本（积分，0=免费）</label>
              <input
                type="number"
                min={0}
                step="0.001"
                value={cost}
                onChange={(e) => setCost(Number(e.target.value))}
                className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
              />
            </div>
          </div>

          <div className="flex items-center justify-between pt-2 border-t border-slate-100">
            <label className="inline-flex items-center gap-2 cursor-pointer text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="rounded border-slate-300 text-indigo-600"
              />
              启用此监控器
            </label>

            <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-medium">
              <button
                type="button"
                onClick={() => toggleMode(false)}
                className={`px-2.5 py-1 rounded-md inline-flex items-center gap-1 ${
                  !jsonMode ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600"
                }`}
              >
                <SlidersHorizontal className="w-3.5 h-3.5" /> 表单模式
              </button>
              <button
                type="button"
                onClick={() => toggleMode(true)}
                className={`px-2.5 py-1 rounded-md inline-flex items-center gap-1 ${
                  jsonMode ? "bg-white text-indigo-700 shadow-xs" : "text-slate-600"
                }`}
              >
                <Code2 className="w-3.5 h-3.5" /> 高级 JSON
              </button>
            </div>
          </div>

          {/* 探针详细配置 */}
          {jsonMode ? (
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">探针 config（JSON）</label>
              <textarea
                rows={13}
                value={cfgJsonText}
                onChange={(e) => setCfgJsonText(e.target.value)}
                spellCheck={false}
                className="w-full p-3 font-mono text-xs bg-slate-900 text-slate-100 rounded-xl border border-slate-700 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
          ) : (
            <div className="bg-slate-50/80 border border-slate-200/80 rounded-xl p-4 space-y-3.5">
              <div className="text-xs text-slate-500">{CHECK_TYPE_META[type].desc}</div>

              {type === "http_ping" && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">目标 URL *</label>
                    <input
                      type="url"
                      required
                      value={String(cfgObj.url || "")}
                      onChange={(e) => patchCfg("url", e.target.value)}
                      className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">请求方法</label>
                      <select
                        value={String(cfgObj.method || "GET")}
                        onChange={(e) => patchCfg("method", e.target.value)}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      >
                        <option value="GET">GET</option>
                        <option value="HEAD">HEAD</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">超时（秒）</label>
                      <input
                        type="number"
                        value={Number(cfgObj.timeout_s ?? 15)}
                        onChange={(e) => patchCfg("timeout_s", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">证书预警天数</label>
                      <input
                        type="number"
                        value={Number(cfgObj.check_tls_days ?? 14)}
                        onChange={(e) => patchCfg("check_tls_days", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">可选正文关键字断言</label>
                    <input
                      type="text"
                      value={String(cfgObj.keyword || "")}
                      onChange={(e) => patchCfg("keyword", e.target.value)}
                      placeholder="留空不校验正文关键字"
                      className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                    />
                  </div>
                </>
              )}

              {type === "sitemap_audit" && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">索引地址（sitemap.xml 或 llms.txt）*</label>
                    <input
                      type="url"
                      required
                      value={String(cfgObj.index_url || "")}
                      onChange={(e) => patchCfg("index_url", e.target.value)}
                      className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">并发数</label>
                      <input
                        type="number"
                        min={1}
                        max={30}
                        value={Number(cfgObj.workers ?? 10)}
                        onChange={(e) => patchCfg("workers", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">最多扫描 URL</label>
                      <input
                        type="number"
                        min={1}
                        max={2000}
                        value={Number(cfgObj.max_urls ?? 500)}
                        onChange={(e) => patchCfg("max_urls", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">容忍死链上限</label>
                      <input
                        type="number"
                        min={0}
                        value={Number(cfgObj.max_dead_links ?? 0)}
                        onChange={(e) => patchCfg("max_dead_links", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                  </div>
                </>
              )}

              {type === "proxy_probe" && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">
                      代理端点占位符（必须使用 {"{{ENV:...}}"}）*
                    </label>
                    <input
                      type="text"
                      required
                      value={String(cfgObj.proxy_url || "")}
                      onChange={(e) => patchCfg("proxy_url", e.target.value)}
                      placeholder="{{ENV:DATAIFY_PROXY_RESIDENTIAL}}"
                      className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">探测目标 URL *</label>
                      <input
                        type="url"
                        required
                        value={String(cfgObj.target_url || "")}
                        onChange={(e) => patchCfg("target_url", e.target.value)}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">超时（秒）</label>
                      <input
                        type="number"
                        value={Number(cfgObj.timeout_s ?? 20)}
                        onChange={(e) => patchCfg("timeout_s", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                  </div>
                </>
              )}

              {type === "api_request" && (
                <>
                  <div className="grid grid-cols-4 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">方法</label>
                      <select
                        value={String(cfgObj.method || "POST")}
                        onChange={(e) => patchCfg("method", e.target.value)}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      >
                        <option value="GET">GET</option>
                        <option value="POST">POST</option>
                        <option value="PUT">PUT</option>
                      </select>
                    </div>
                    <div className="col-span-3">
                      <label className="block text-xs font-medium text-slate-700 mb-1">接口 URL *</label>
                      <input
                        type="url"
                        required
                        value={String(cfgObj.url || "")}
                        onChange={(e) => patchCfg("url", e.target.value)}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                      />
                    </div>
                  </div>
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">业务码 JSONPath</label>
                      <input
                        type="text"
                        value={String(assertions.biz_code_path || "")}
                        onChange={(e) => patchAssertions("biz_code_path", e.target.value)}
                        placeholder="$.code"
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">非空断言 JSONPath</label>
                      <input
                        type="text"
                        value={String(assertions.non_empty_path || "")}
                        onChange={(e) => patchAssertions("non_empty_path", e.target.value)}
                        placeholder="$.data"
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                      />
                    </div>
                  </div>
                  <div className="text-[11px] text-slate-500">
                    需要编辑复杂 Headers / Body JSON / 控制台 <code>session_auth</code> 时，请切到右上角「高级 JSON」模式。
                  </div>
                </>
              )}

              {type === "browser_render" && (
                <>
                  <div>
                    <label className="block text-xs font-medium text-slate-700 mb-1">渲染页面 URL *</label>
                    <input
                      type="url"
                      required
                      value={String(cfgObj.url || "")}
                      onChange={(e) => patchCfg("url", e.target.value)}
                      className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                    />
                  </div>
                  <div className="grid grid-cols-3 gap-3">
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">等待选择器</label>
                      <input
                        type="text"
                        value={String(cfgObj.wait_selector || "body")}
                        onChange={(e) => patchCfg("wait_selector", e.target.value)}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg font-mono text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">防白屏最少字数</label>
                      <input
                        type="number"
                        value={Number(cfgObj.min_text_len ?? 50)}
                        onChange={(e) => patchCfg("min_text_len", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-medium text-slate-700 mb-1">超时（ms）</label>
                      <input
                        type="number"
                        value={Number(cfgObj.timeout_ms ?? 25000)}
                        onChange={(e) => patchCfg("timeout_ms", Number(e.target.value))}
                        className="w-full px-3 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                      />
                    </div>
                  </div>
                </>
              )}

              {(type === "api_async" || type === "metric_ingest") && (
                <div className="text-xs text-slate-600">
                  此探针类型包含嵌套编排配置，请点击右上角「高级 JSON」编辑完整提交与轮询模板。
                </div>
              )}
            </div>
          )}

          {/* 负责人、重复提醒与批量采样 */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-2 border-t border-slate-100">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">技术负责人（故障 @）</label>
              <select
                value={ownerId}
                onChange={(e) => setOwnerId(e.target.value)}
                className="w-full px-2.5 py-2 bg-white border border-slate-300 rounded-lg text-xs"
              >
                <option value="">不指定（不 @ 个人）</option>
                {owners.map((o) => (
                  <option key={o.id} value={o.id}>
                    {o.display_name} ({o.id})
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">持续故障重复提醒</label>
              <select
                value={repeatMode}
                onChange={(e) => setRepeatMode(e.target.value as "off" | "each_run" | "interval")}
                className="w-full px-2.5 py-2 bg-white border border-slate-300 rounded-lg text-xs"
              >
                <option value="off">仅首次触发</option>
                <option value="interval">按间隔重复提醒</option>
                <option value="each_run">每轮失败提醒</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">
                {repeatMode === "interval" ? "重复间隔（秒）" : type === "api_async" ? "异步失败重试次数" : "语音升级"}
              </label>
              {repeatMode === "interval" ? (
                <input
                  type="number"
                  min={60}
                  max={86400}
                  value={repeatIntervalS}
                  onChange={(e) => setRepeatIntervalS(Number(e.target.value))}
                  className="w-full px-2.5 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                />
              ) : type === "api_async" ? (
                <input
                  type="number"
                  min={0}
                  max={3}
                  value={asyncRetryCount}
                  onChange={(e) => setAsyncRetryCount(Number(e.target.value))}
                  className="w-full px-2.5 py-2 bg-white border border-slate-300 rounded-lg text-xs"
                />
              ) : (
                <label className="flex items-center gap-2 h-9 text-xs text-slate-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={voiceEscalation}
                    onChange={(e) => setVoiceEscalation(e.target.checked)}
                    className="rounded border-slate-300 text-indigo-600"
                  />
                  允许语音升级（需全局开启）
                </label>
              )}
            </div>
          </div>

          {(type === "proxy_probe" || type === "api_request") && !jsonMode && (
            <div className="bg-amber-50/60 border border-amber-200/80 rounded-xl p-3.5 space-y-2.5">
              <div className="text-xs font-semibold text-amber-900">
                批量采样成功率与观察态防抖（batch_count &gt; 1 生效，如代理 20×5 @ 80%）
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div>
                  <label className="block text-[11px] text-amber-900 mb-1">单轮采样数</label>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={Number(cfgObj.batch_count ?? 1)}
                    onChange={(e) => patchCfg("batch_count", Number(e.target.value))}
                    className="w-full px-2 py-1.5 bg-white border border-amber-200 rounded-lg text-xs font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-amber-900 mb-1">采样并发</label>
                  <input
                    type="number"
                    min={1}
                    max={20}
                    value={Number(cfgObj.batch_concurrency ?? 5)}
                    onChange={(e) => patchCfg("batch_concurrency", Number(e.target.value))}
                    className="w-full px-2 py-1.5 bg-white border border-amber-200 rounded-lg text-xs font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-amber-900 mb-1">最低成功率 %</label>
                  <input
                    type="number"
                    min={1}
                    max={100}
                    value={Number(cfgObj.min_success_rate_pct ?? 80)}
                    onChange={(e) => patchCfg("min_success_rate_pct", Number(e.target.value))}
                    className="w-full px-2 py-1.5 bg-white border border-amber-200 rounded-lg text-xs font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] text-amber-900 mb-1">确认轮次</label>
                  <input
                    type="number"
                    min={1}
                    max={5}
                    value={Number(cfgObj.confirm_rounds ?? 2)}
                    onChange={(e) => patchCfg("confirm_rounds", Number(e.target.value))}
                    className="w-full px-2 py-1.5 bg-white border border-amber-200 rounded-lg text-xs font-mono"
                  />
                </div>
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">备注说明</label>
            <input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="可选：说明业务场景、责任人或排查指引"
              className="w-full px-3 py-2 border border-slate-300 rounded-lg text-xs"
            />
          </div>

          {err && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs">{err}</div>
          )}

          <div className="pt-3 border-t border-slate-100 flex justify-end gap-2">
            <button
              type="button"
              onClick={onClose}
              className="px-4 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-5 py-2 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-60"
            >
              {saving ? "保存中…" : isEdit ? "保存修改" : "创建监控器"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
