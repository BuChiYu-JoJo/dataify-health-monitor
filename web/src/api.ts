import type {
  AlertHistoryItem,
  AuditLogItem,
  AuthStatus,
  AuthUser,
  MaintenanceWindow,
  MonitorCheck,
  MonitorTemplate,
  ProjectOverview,
  ProjectSummary,
  ProjectTrends,
  PublicStatusPayload,
  SchedulerStatus,
  TechnicalOwner,
} from "./types";

export class ApiError extends Error {
  status: number;
  payload: Record<string, unknown>;

  constructor(status: number, payload: Record<string, unknown>) {
    const errs = Array.isArray(payload.errors) ? payload.errors.join("；") : "";
    super(errs || `请求失败（HTTP ${status}）`);
    this.status = status;
    this.payload = payload;
  }
}

let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(fn: (() => void) | null) {
  onUnauthorized = fn;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {};
  let payload: string | undefined;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const resp = await fetch(path, {
    method,
    headers,
    body: payload,
    credentials: "same-origin",
  });
  let data: Record<string, unknown> = {};
  try {
    data = (await resp.json()) as Record<string, unknown>;
  } catch {
    data = { ok: false, errors: [`非 JSON 响应（HTTP ${resp.status}）`] };
  }
  if (resp.status === 401 && !path.startsWith("/api/auth/")) {
    onUnauthorized?.();
  }
  if (!resp.ok) {
    throw new ApiError(resp.status, data);
  }
  return data as T;
}

export const api = {
  // Auth
  authStatus: () => request<AuthStatus>("GET", "/api/auth/status"),
  bootstrap: (username: string, password: string, display_name: string) =>
    request<{ ok: boolean; user: AuthUser }>("POST", "/api/auth/bootstrap", {
      username,
      password,
      display_name,
    }),
  login: (username: string, password: string) =>
    request<{ ok: boolean; user: AuthUser }>("POST", "/api/auth/login", { username, password }),
  logout: () => request<{ ok: boolean }>("POST", "/api/auth/logout", {}),
  changePassword: (old_password: string, new_password: string) =>
    request<{ ok: boolean; user: AuthUser }>("POST", "/api/auth/password", {
      old_password,
      new_password,
    }),

  // Users & Audit
  listUsers: () => request<{ ok: boolean; users: AuthUser[] }>("GET", "/api/users"),
  createUser: (data: { username: string; password: string; role: string; display_name: string }) =>
    request<{ ok: boolean; user: AuthUser }>("POST", "/api/users", data),
  updateUser: (username: string, data: Record<string, unknown>) =>
    request<{ ok: boolean; user: AuthUser }>("PUT", `/api/users/${encodeURIComponent(username)}`, data),
  deleteUser: (username: string) =>
    request<{ ok: boolean }>("DELETE", `/api/users/${encodeURIComponent(username)}`),
  listAuditLogs: (params: { limit?: number; offset?: number; actor?: string; action?: string } = {}) => {
    const sp = new URLSearchParams();
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    if (params.actor) sp.set("actor", params.actor);
    if (params.action) sp.set("action", params.action);
    return request<{ ok: boolean; total: number; items: AuditLogItem[] }>("GET", `/api/audit-logs?${sp.toString()}`);
  },
  runCleanup: (retention_days = 30, screenshot_days = 14) =>
    request<{ ok: boolean; stats: Record<string, number> }>("POST", "/api/maintenance/cleanup", {
      retention_days,
      screenshot_days,
    }),

  // Scheduler
  getScheduler: () => request<{ ok: boolean; scheduler: SchedulerStatus }>("GET", "/api/scheduler"),
  startScheduler: (body: {
    enable_paid: boolean;
    enable_browser: boolean;
    dry_run_notify: boolean;
    tick_seconds: number;
    confirm_paid?: boolean;
  }) => request<{ ok: boolean; started: boolean; scheduler: SchedulerStatus }>("POST", "/api/scheduler/start", body),
  stopScheduler: () => request<{ ok: boolean; scheduler: SchedulerStatus }>("POST", "/api/scheduler/stop", {}),

  // Projects & Monitors
  listProjects: () =>
    request<{
      ok: boolean;
      projects: ProjectSummary[];
      scheduler: SchedulerStatus;
      playwright_available: boolean;
    }>("GET", "/api/projects"),
  createProject: (body: Record<string, unknown>) =>
    request<{ ok: boolean; project: ProjectSummary }>("POST", "/api/projects", body),
  updateProject: (pid: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; project: ProjectSummary }>("PUT", `/api/projects/${encodeURIComponent(pid)}`, body),
  deleteProject: (pid: string) =>
    request<{ ok: boolean }>("DELETE", `/api/projects/${encodeURIComponent(pid)}`),
  getOverview: (pid: string) =>
    request<ProjectOverview>("GET", `/api/projects/${encodeURIComponent(pid)}/overview`),
  getTrends: (pid: string, range: "24h" | "7d" | "14d", checkId?: string) => {
    const sp = new URLSearchParams({ range });
    if (checkId) sp.set("check_id", checkId);
    return request<ProjectTrends>("GET", `/api/projects/${encodeURIComponent(pid)}/trends?${sp.toString()}`);
  },
  getAlertsHistory: (
    pid: string,
    params: { event?: string; q?: string; limit?: number; offset?: number } = {}
  ) => {
    const sp = new URLSearchParams();
    if (params.event) sp.set("event", params.event);
    if (params.q) sp.set("q", params.q);
    if (params.limit) sp.set("limit", String(params.limit));
    if (params.offset) sp.set("offset", String(params.offset));
    return request<{ ok: boolean; total: number; limit: number; offset: number; items: AlertHistoryItem[] }>(
      "GET",
      `/api/projects/${encodeURIComponent(pid)}/alerts/history?${sp.toString()}`
    );
  },

  // Checks
  createCheck: (pid: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; check: MonitorCheck }>("POST", `/api/projects/${encodeURIComponent(pid)}/checks`, body),
  updateCheck: (pid: string, cid: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; check: MonitorCheck }>(
      "PUT",
      `/api/projects/${encodeURIComponent(pid)}/checks/${encodeURIComponent(cid)}`,
      body
    ),
  deleteCheck: (pid: string, cid: string) =>
    request<{ ok: boolean }>("DELETE", `/api/projects/${encodeURIComponent(pid)}/checks/${encodeURIComponent(cid)}`),
  testCheck: (pid: string, cid: string, confirmCost = false) =>
    request<{
      ok: boolean;
      result: Record<string, unknown>;
      evidence: Record<string, unknown>;
      budget_today: Record<string, unknown>;
    }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/checks/${encodeURIComponent(cid)}/test`,
      confirmCost ? { confirm_cost: true } : {}
    ),

  // Secrets & Notify
  setSecret: (pid: string, name: string, value: string) =>
    request<{ ok: boolean; secrets: ProjectOverview["secrets"]; vault_status: ProjectOverview["vault_status"] }>(
      "PUT",
      `/api/projects/${encodeURIComponent(pid)}/secrets`,
      { name, value }
    ),
  deleteSecret: (pid: string, name: string) =>
    request<{ ok: boolean; secrets: ProjectOverview["secrets"]; vault_status: ProjectOverview["vault_status"] }>(
      "DELETE",
      `/api/projects/${encodeURIComponent(pid)}/secrets/${encodeURIComponent(name)}`
    ),
  testNotify: (pid: string) =>
    request<{ ok: boolean; channel?: string; detail?: string; errors?: string[] }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/notify/test`,
      {}
    ),

  // Stage 2: Owners, Maintenance, Ack, Templates, Bulk, Import/Export, Public Status
  listOwners: () => request<{ ok: boolean; owners: TechnicalOwner[] }>("GET", "/api/owners"),
  upsertOwner: (body: Record<string, unknown>) =>
    request<{ ok: boolean; owner: TechnicalOwner }>("POST", "/api/owners", body),
  deleteOwner: (oid: string) =>
    request<{ ok: boolean }>("DELETE", `/api/owners/${encodeURIComponent(oid)}`),

  listMaintenance: (pid: string) =>
    request<{ ok: boolean; windows: MaintenanceWindow[] }>(
      "GET",
      `/api/projects/${encodeURIComponent(pid)}/maintenance`
    ),
  createMaintenance: (pid: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; window: MaintenanceWindow }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/maintenance`,
      body
    ),
  toggleMaintenance: (pid: string, wid: number, enabled: boolean) =>
    request<{ ok: boolean; window: MaintenanceWindow }>(
      "PUT",
      `/api/projects/${encodeURIComponent(pid)}/maintenance/${wid}`,
      { enabled }
    ),
  deleteMaintenance: (pid: string, wid: number) =>
    request<{ ok: boolean }>(
      "DELETE",
      `/api/projects/${encodeURIComponent(pid)}/maintenance/${wid}`
    ),

  ackAlert: (pid: string, check_id: string, rule: string, note = "") =>
    request<{ ok: boolean }>("POST", `/api/projects/${encodeURIComponent(pid)}/alerts/ack`, {
      check_id,
      rule,
      note,
    }),
  unackAlert: (pid: string, check_id: string, rule: string) =>
    request<{ ok: boolean }>(
      "DELETE",
      `/api/projects/${encodeURIComponent(pid)}/alerts/ack?check_id=${encodeURIComponent(
        check_id
      )}&rule=${encodeURIComponent(rule)}`
    ),

  listTemplates: () => request<{ ok: boolean; templates: MonitorTemplate[] }>("GET", "/api/templates"),
  instantiateTemplate: (pid: string, tid: string, body: Record<string, unknown>) =>
    request<{ ok: boolean; check: MonitorCheck }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/templates/${encodeURIComponent(tid)}/instantiate`,
      body
    ),

  bulkChecks: (pid: string, check_ids: string[], action: string, value?: unknown) =>
    request<{ ok: boolean; affected: number; action: string }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/checks/bulk`,
      { check_ids, action, value }
    ),
  exportChecks: (pid: string) =>
    request<{ ok: boolean; bundle: Record<string, unknown> }>(
      "GET",
      `/api/projects/${encodeURIComponent(pid)}/checks/export`
    ),
  importChecks: (pid: string, checks: unknown[], default_disabled = false, overwrite = false) =>
    request<{ ok: boolean; created: number; updated: number; skipped: number }>(
      "POST",
      `/api/projects/${encodeURIComponent(pid)}/checks/import`,
      { checks, default_disabled, overwrite }
    ),

  getPublicStatus: (pid: string) =>
    request<PublicStatusPayload>("GET", `/api/public/status/${encodeURIComponent(pid)}`),
};
