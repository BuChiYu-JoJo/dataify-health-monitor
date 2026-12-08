export type UserRole = "admin" | "viewer";

export interface AuthUser {
  id?: number;
  username: string;
  display_name: string;
  role: UserRole;
  enabled?: boolean;
  created_at?: number;
  updated_at?: number;
  last_login_at?: number | null;
}

export interface AuthStatus {
  ok: boolean;
  auth_required: boolean;
  needs_bootstrap: boolean;
  authenticated: boolean;
  user: AuthUser | null;
}

export type CheckType =
  | "http_ping"
  | "sitemap_audit"
  | "proxy_probe"
  | "api_request"
  | "api_async"
  | "browser_render"
  | "metric_ingest";

export interface MonitorCheck {
  id: string;
  name: string;
  group: string;
  type: CheckType;
  enabled: boolean;
  interval_s: number;
  estimated_cost: number;
  config: Record<string, unknown>;
  notes?: string;
  owner_id?: string;
  repeat_mode?: "off" | "each_run" | "interval";
  repeat_interval_s?: number;
  voice_escalation?: boolean;
  async_retry_count?: number;
}

export interface ProjectThresholds {
  consecutive_failures: number;
  api_window_s: number;
  api_min_success_rate_pct: number;
  http5xx_consecutive: number;
  http5xx_max_ratio_pct: number;
  api_min_samples_for_ratio: number;
  resolve_after_ok: number;
  isolate_auth_quota: boolean;
  browser_consecutive_failures: number;
}

export interface BudgetToday {
  project_id: string;
  day: string;
  spent_points: number;
  daily_budget_points: number;
  remaining_points: number;
  runs: number;
  exhausted: boolean;
  updated_at: number | null;
}

export interface ProjectSummary {
  id: string;
  name: string;
  description?: string;
  enabled: boolean;
  daily_budget_points: number;
  notify_env_prefix: string;
  public_status_enabled?: boolean;
  public_status_title?: string;
  thresholds: ProjectThresholds;
  checks: MonitorCheck[];
  estimate: {
    daily_total: number;
    exceeds_budget: boolean;
    by_check?: Record<string, { runs_per_day: number; daily_cost: number }>;
  };
  budget_today: BudgetToday;
  env: {
    notify_ready: boolean;
    dingtalk_ready?: boolean;
    webhook_ready?: boolean;
    llm_ready?: boolean;
    referenced_vars: Record<string, boolean>;
  };
}

export interface SchedulerStatus {
  running: boolean;
  stopping: boolean;
  started_at: number | null;
  stopped_at: number | null;
  enable_paid: boolean;
  enable_browser: boolean;
  dry_run_notify: boolean;
  tick_seconds: number;
  cycle_count: number;
  last_cycle_at: number | null;
  last_summary: Record<string, unknown> | null;
  last_error: string | null;
  total_daily_cost: number;
  paid_check_count: number;
  l1_check_count: number;
  free_l2_check_count: number;
  l3_check_count: number;
  playwright_available: boolean;
}

export interface LatestProbe {
  outcome: string;
  status: number | null;
  biz_code: number | null;
  latency_ms: number | null;
  ts: number;
  error: string | null;
  error_class: string | null;
  task_id: string | null;
  evidence: Record<string, unknown>;
}

export interface HeartbeatBarPoint {
  ts: number;
  outcome: string;
  latency_ms: number | null;
  status: number | null;
  error_class: string | null;
}

export interface CheckHeartbeat {
  bars: HeartbeatBarPoint[];
  sla_24h_pct: number | null;
  sla_7d_pct: number | null;
  runs_24h: number;
  avg_latency_ms: number | null;
  p90_latency_ms: number | null;
}

export interface GroupHealth {
  group: string;
  total: number;
  active: number;
  healthy: number;
  failed: number;
  firing: number;
  avg_latency_ms: number | null;
}

export interface MaskedSecret {
  name: string;
  category: "probe" | "notify" | "image" | "llm" | "custom";
  label: string;
  hint: string;
  configured: boolean;
  in_vault: boolean;
  in_env: boolean;
  source: "vault" | "env" | "none";
  masked: string;
  updated_at: string | null;
}

export interface VaultStatus {
  encrypted: boolean;
  alg: string;
  version: number;
  key_source: string;
  error: string | null;
}

export interface RecentAlertRow {
  id: number;
  created_at: number;
  check_id: string;
  rule: string;
  event: "firing" | "resolved";
  status: string;
  channel: string | null;
  delivery_error: string | null;
  screenshot_file: string | null;
  screenshot_url: string | null;
  task_ids: string[];
  errors: string[];
}

export interface TechnicalOwner {
  id: string;
  display_name: string;
  dingtalk_user_id: string;
  phone_masked: string;
  phone_env_var: string;
  enabled: boolean;
  notes: string;
  created_at?: number;
  updated_at?: number;
}

export interface MaintenanceWindow {
  id: number;
  project_id: string;
  group_name: string;
  check_id: string;
  starts_at: number;
  ends_at: number;
  reason: string;
  created_by: string;
  enabled: boolean;
  active_now: boolean;
  created_at: number;
}

export interface AlertAckInfo {
  acked_by: string;
  acked_at: number;
  note: string;
}

export interface MonitorTemplate {
  id: string;
  name: string;
  description: string;
  category: string;
  check_type: CheckType;
  builtin: boolean;
  template: Record<string, unknown>;
}

export interface PublicStatusPayload {
  ok: boolean;
  project_id: string;
  title: string;
  generated_at: number;
  overall_status: "operational" | "degraded" | "major_outage" | "maintenance";
  active_incidents_count: number;
  maintenance: {
    active: boolean;
    reason: string | null;
    ends_at: number | null;
  };
  summary: {
    total_services: number;
    operational_services: number;
    degraded_services: number;
    sla_24h_pct: number | null;
    sla_7d_pct: number | null;
  };
  groups: Array<{
    name: string;
    status: "operational" | "degraded" | "major_outage";
    operational: number;
    total: number;
    sla_24h_pct: number | null;
    bars: Array<"up" | "down" | "none">;
  }>;
}

export interface ProjectOverview {
  ok: boolean;
  project: ProjectSummary;
  groups: GroupHealth[];
  type_counts: Record<string, number>;
  latest: Record<string, LatestProbe>;
  heartbeats: Record<string, CheckHeartbeat>;
  watching?: Record<string, Array<Record<string, unknown>>>;
  acks?: Record<string, Record<string, AlertAckInfo>>;
  maintenance_windows?: MaintenanceWindow[];
  owners?: TechnicalOwner[];
  alerts: {
    active: Record<string, string[]>;
    recent: RecentAlertRow[];
  };
  secrets: MaskedSecret[];
  vault_status: VaultStatus;
  playwright_available: boolean;
}

export interface TrendBucket {
  bucket_start: number;
  label: string;
  total: number;
  success: number;
  failure: number;
  availability_pct: number | null;
  avg_latency_ms: number | null;
  p90_latency_ms: number | null;
  spent_points: number;
}

export interface DailySpendItem {
  day: string;
  spent_points: number;
  runs: number;
}

export interface ProjectTrends {
  ok: boolean;
  project_id: string;
  range: "24h" | "7d" | "14d";
  check_id: string | null;
  generated_at: number;
  summary: {
    total_runs: number;
    success_runs: number;
    failure_runs: number;
    availability_pct: number | null;
    avg_latency_ms: number | null;
    p90_latency_ms: number | null;
  };
  buckets: TrendBucket[];
  daily_spend: DailySpendItem[];
}

export interface AlertHistoryItem {
  id: number;
  created_at: number;
  check_id: string;
  name: string;
  line: string;
  project_id: string | null;
  rule: string;
  event: "firing" | "resolved";
  status: string;
  channel: string | null;
  delivered_at: number | null;
  error: string | null;
  url: string | null;
  detail: Record<string, unknown>;
}

export interface AuditLogItem {
  id: number;
  ts: number;
  actor: string;
  role: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
}
