import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  Activity,
  Bell,
  FolderPlus,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Play,
  RefreshCw,
  Settings,
  Shield,
  Square,
  X,
} from "lucide-react";
import { api, ApiError, setUnauthorizedHandler } from "./api";
import type {
  AuthStatus,
  MonitorCheck,
  ProjectOverview,
  ProjectSummary,
  ProjectTrends,
  SchedulerStatus,
} from "./types";
import { AuthGate, ChangePasswordModal } from "./components/AuthGate";
import { MonitorDrawer } from "./components/MonitorDrawer";
import { SchedulerModal } from "./components/SchedulerModal";
import { TestResultModal, type TestRunState } from "./components/TestResultModal";
import { AdminPage } from "./pages/AdminPage";
import { AlertsPage } from "./pages/AlertsPage";
import { MonitorsPage } from "./pages/MonitorsPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PublicStatusPage } from "./pages/PublicStatusPage";
import { SettingsPage } from "./pages/SettingsPage";

type TabId = "overview" | "monitors" | "settings" | "alerts" | "admin";

function getPublicStatusProjectId(): string | null {
  const m = window.location.pathname.match(/^\/status\/([a-z0-9_.\-]+)\/?$/i);
  return m ? m[1] : null;
}

export function App() {
  const publicPid = getPublicStatusProjectId();
  if (publicPid) {
    return <PublicStatusPage projectId={publicPid} />;
  }
  return <ConsoleApp />;
}

function ConsoleApp() {
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [projects, setProjects] = useState<ProjectSummary[]>([]);
  const [activePid, setActivePid] = useState<string>("");
  const [scheduler, setScheduler] = useState<SchedulerStatus | null>(null);
  const [overview, setOverview] = useState<ProjectOverview | null>(null);
  const [trends, setTrends] = useState<ProjectTrends | null>(null);
  const [trendsLoading, setTrendsLoading] = useState(false);
  const [trendRange, setTrendRange] = useState<"24h" | "7d" | "14d">("24h");
  const [tab, setTab] = useState<TabId>("overview");
  const [groupJump, setGroupJump] = useState<string>("");
  const [sseConnected, setSseConnected] = useState(false);

  const [schedulerModalOpen, setSchedulerModalOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingCheck, setEditingCheck] = useState<MonitorCheck | null>(null);
  const [testRun, setTestRun] = useState<TestRunState | null>(null);
  const [pwdModalOpen, setPwdModalOpen] = useState(false);
  const [newProjModalOpen, setNewProjModalOpen] = useState(false);

  const [newProjId, setNewProjId] = useState("");
  const [newProjName, setNewProjName] = useState("");
  const [newProjBudget, setNewProjBudget] = useState(0);
  const [newProjErr, setNewProjErr] = useState<string | null>(null);

  const loadAuth = useCallback(async () => {
    const st = await api.authStatus();
    setAuth(st);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      void loadAuth();
    });
    void loadAuth();
    return () => setUnauthorizedHandler(null);
  }, [loadAuth]);

  const isAuthenticated = Boolean(auth && (!auth.auth_required || auth.authenticated));
  const isAdmin = Boolean(auth?.user?.role === "admin");

  const loadProjects = useCallback(async () => {
    if (!isAuthenticated) return;
    const res = await api.listProjects();
    setProjects(res.projects);
    setScheduler(res.scheduler);
    setActivePid((cur) => {
      if (cur && res.projects.some((p) => p.id === cur)) return cur;
      return res.projects[0]?.id || "";
    });
  }, [isAuthenticated]);

  const loadOverviewAndTrends = useCallback(
    async (pid: string, range: "24h" | "7d" | "14d") => {
      if (!pid || !isAuthenticated) return;
      setTrendsLoading(true);
      try {
        const [ov, tr] = await Promise.all([api.getOverview(pid), api.getTrends(pid, range)]);
        setOverview(ov);
        setTrends(tr);
      } finally {
        setTrendsLoading(false);
      }
    },
    [isAuthenticated]
  );

  useEffect(() => {
    void loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    if (activePid && isAuthenticated) {
      void loadOverviewAndTrends(activePid, trendRange);
    }
  }, [activePid, trendRange, isAuthenticated, loadOverviewAndTrends]);

  // SSE 实时推送：调度状态或巡检结果变化时自动刷新
  useEffect(() => {
    if (!isAuthenticated) return;
    const es = new EventSource("/api/events");
    es.onopen = () => setSseConnected(true);
    es.onerror = () => setSseConnected(false);
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data) as { type?: string; scheduler?: SchedulerStatus };
        if (data.scheduler) setScheduler(data.scheduler);
        if (data.type === "scheduler_cycle" || data.type === "probe_tested" || data.type === "metrics_ingested") {
          void loadProjects();
          if (activePid) void loadOverviewAndTrends(activePid, trendRange);
        }
      } catch {
        // ignore keepalive
      }
    };
    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [isAuthenticated, activePid, trendRange, loadProjects, loadOverviewAndTrends]);

  const existingGroups = useMemo(() => {
    if (!overview) return [];
    return Array.from(new Set(overview.project.checks.map((c) => c.group || "默认分组")));
  }, [overview]);

  async function refreshAll() {
    await loadProjects();
    if (activePid) await loadOverviewAndTrends(activePid, trendRange);
  }

  async function handleSaveCheck(data: Record<string, unknown>, isEdit: boolean) {
    if (!activePid) return;
    if (isEdit && editingCheck) {
      await api.updateCheck(activePid, editingCheck.id, data);
    } else {
      await api.createCheck(activePid, data);
    }
    await refreshAll();
  }

  async function handleToggleCheck(chk: MonitorCheck) {
    if (!activePid) return;
    await api.updateCheck(activePid, chk.id, { ...chk, enabled: !chk.enabled });
    await refreshAll();
  }

  async function handleDeleteCheck(chk: MonitorCheck) {
    if (!activePid || !confirm(`确认删除监控器「${chk.name}」(${chk.id})？`)) return;
    await api.deleteCheck(activePid, chk.id);
    await refreshAll();
  }

  async function executeTestRun(chk: MonitorCheck, confirmCost = false) {
    if (!activePid) return;
    setTestRun({ checkId: chk.id, checkName: chk.name, projectId: activePid, loading: true });
    try {
      const res = await api.testCheck(activePid, chk.id, confirmCost);
      setTestRun({
        checkId: chk.id,
        checkName: chk.name,
        projectId: activePid,
        loading: false,
        result: res.result,
        evidence: res.evidence,
      });
      await refreshAll();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.payload.requires_confirmation) {
        setTestRun({
          checkId: chk.id,
          checkName: chk.name,
          projectId: activePid,
          loading: false,
          needsCostConfirm: Number(e.payload.estimated_cost || chk.estimated_cost),
        });
      } else {
        setTestRun({
          checkId: chk.id,
          checkName: chk.name,
          projectId: activePid,
          loading: false,
          error: e instanceof Error ? e.message : "试跑失败",
        });
      }
    }
  }

  async function handleCreateProject(e: FormEvent) {
    e.preventDefault();
    setNewProjErr(null);
    try {
      const r = await api.createProject({
        id: newProjId.trim(),
        name: newProjName.trim(),
        daily_budget_points: Number(newProjBudget) || 0,
      });
      setNewProjId("");
      setNewProjName("");
      setNewProjBudget(0);
      setNewProjModalOpen(false);
      await loadProjects();
      setActivePid(r.project.id);
      setTab("overview");
    } catch (ex) {
      setNewProjErr(ex instanceof Error ? ex.message : "创建失败");
    }
  }

  if (!auth) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-slate-500">
        正在连接 Universal Health Monitor…
      </div>
    );
  }

  if (auth.auth_required && !auth.authenticated) {
    return (
      <AuthGate
        status={auth}
        onSuccess={() => {
          void loadAuth();
        }}
      />
    );
  }

  const firingTotal = overview
    ? Object.values(overview.alerts.active).reduce((s, arr) => s + arr.length, 0)
    : 0;

  return (
    <div className="min-h-screen flex bg-slate-50 text-slate-900">
      {/* 左侧导航栏 */}
      <aside className="w-60 shrink-0 bg-slate-900 text-slate-200 flex flex-col border-r border-slate-800">
        <div className="px-4 py-4 border-b border-slate-800 flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-indigo-500 text-white flex items-center justify-center shadow-sm">
            <Activity className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <div className="text-sm font-bold text-white truncate">Health Monitor</div>
            <div className="text-[11px] text-slate-400">通用监控平台 v1.0</div>
          </div>
        </div>

        {/* 项目选择器 */}
        <div className="p-3 border-b border-slate-800 space-y-2">
          <div className="flex items-center justify-between text-[11px] text-slate-400 px-1">
            <span>监控项目 ({projects.length})</span>
            {isAdmin && (
              <button
                onClick={() => setNewProjModalOpen(true)}
                title="新建项目"
                className="text-indigo-400 hover:text-indigo-300 inline-flex items-center gap-0.5"
              >
                <FolderPlus className="w-3.5 h-3.5" /> 新建
              </button>
            )}
          </div>
          <select
            value={activePid}
            onChange={(e) => {
              setActivePid(e.target.value);
              setGroupJump("");
            }}
            className="w-full px-2.5 py-2 text-xs bg-slate-800 text-white border border-slate-700 rounded-lg focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({p.checks.length})
              </option>
            ))}
          </select>
        </div>

        {/* 主菜单 */}
        <nav className="flex-1 p-3 space-y-1 text-xs font-medium">
          {(
            [
              { id: "overview", label: "总览与趋势", icon: LayoutDashboard },
              { id: "monitors", label: "监控器管理", icon: ListChecks },
              { id: "settings", label: "预算与密钥库", icon: Settings },
              { id: "alerts", label: "告警中心与证据", icon: Bell, badge: firingTotal },
              ...(isAdmin ? [{ id: "admin" as const, label: "成员与审计日志", icon: Shield }] : []),
            ] as Array<{ id: TabId; label: string; icon: typeof LayoutDashboard; badge?: number }>
          ).map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                onClick={() => setTab(item.id)}
                className={`w-full flex items-center justify-between px-3 py-2.5 rounded-lg transition ${
                  active
                    ? "bg-indigo-600 text-white shadow-xs"
                    : "text-slate-300 hover:bg-slate-800 hover:text-white"
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="w-4 h-4" />
                  {item.label}
                </span>
                {item.badge !== undefined && item.badge > 0 && (
                  <span className="px-1.5 py-0.5 text-[10px] font-bold bg-rose-500 text-white rounded-full">
                    {item.badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* 底部状态 */}
        <div className="p-3 border-t border-slate-800 text-[11px] text-slate-400 space-y-1.5">
          <div className="flex items-center justify-between">
            <span>实时通道 (SSE)</span>
            <span className={sseConnected ? "text-emerald-400" : "text-amber-400"}>
              ● {sseConnected ? "已连接" : "重连中"}
            </span>
          </div>
          <a href="/docs" target="_blank" rel="noreferrer" className="block text-indigo-400 hover:underline">
            OpenAPI 接口文档 (/docs)
          </a>
        </div>
      </aside>

      {/* 主内容区 */}
      <div className="flex-1 min-w-0 flex flex-col">
        {/* 顶栏 */}
        <header className="h-14 bg-white border-b border-slate-200 px-6 flex items-center justify-between gap-4 sticky top-0 z-20">
          <div className="flex items-center gap-3 min-w-0">
            <h1 className="text-sm font-semibold text-slate-900 truncate">
              {overview?.project.name || "加载中…"}
            </h1>
            {scheduler && (
              <div className="flex items-center gap-2">
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium ${
                    scheduler.running
                      ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                      : "bg-slate-100 text-slate-600 ring-1 ring-slate-200"
                  }`}
                >
                  <span
                    className={`w-2 h-2 rounded-full ${
                      scheduler.running ? "bg-emerald-500 animate-pulse" : "bg-slate-400"
                    }`}
                  />
                  {scheduler.running
                    ? `巡检运行中 · 第 ${scheduler.cycle_count} 轮${scheduler.dry_run_notify ? " · 干跑不推送" : ""}`
                    : "定时巡检已停止"}
                </span>

                {isAdmin &&
                  (scheduler.running ? (
                    <button
                      onClick={async () => {
                        const r = await api.stopScheduler();
                        setScheduler(r.scheduler);
                      }}
                      className="px-2.5 py-1 text-xs font-medium text-rose-700 bg-rose-50 hover:bg-rose-100 border border-rose-200 rounded-lg inline-flex items-center gap-1"
                    >
                      <Square className="w-3 h-3" /> 停止
                    </button>
                  ) : (
                    <button
                      onClick={() => setSchedulerModalOpen(true)}
                      className="px-2.5 py-1 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg inline-flex items-center gap-1"
                    >
                      <Play className="w-3 h-3" /> 启动巡检
                    </button>
                  ))}
              </div>
            )}
          </div>

          <div className="flex items-center gap-2.5 text-xs">
            <button
              onClick={() => void refreshAll()}
              className="p-2 text-slate-500 hover:text-slate-800 hover:bg-slate-100 rounded-lg"
              title="刷新数据"
            >
              <RefreshCw className="w-4 h-4" />
            </button>

            <div className="flex items-center gap-2 pl-2 border-l border-slate-200">
              <div className="text-right">
                <div className="font-medium text-slate-800 leading-tight">{auth.user?.display_name || "本机管理员"}</div>
                <div className="text-[10px] text-slate-500 uppercase">{auth.user?.role || "admin"}</div>
              </div>
              {auth.auth_required && (
                <>
                  <button
                    onClick={() => setPwdModalOpen(true)}
                    title="修改密码"
                    className="p-1.5 text-slate-500 hover:text-indigo-600 hover:bg-slate-100 rounded-lg"
                  >
                    <KeyRound className="w-4 h-4" />
                  </button>
                  <button
                    onClick={async () => {
                      await api.logout();
                      await loadAuth();
                    }}
                    title="退出登录"
                    className="p-1.5 text-slate-500 hover:text-rose-600 hover:bg-rose-50 rounded-lg"
                  >
                    <LogOut className="w-4 h-4" />
                  </button>
                </>
              )}
            </div>
          </div>
        </header>

        {/* 页面主体 */}
        <main className="flex-1 p-6 max-w-[1600px] w-full mx-auto">
          {!overview ? (
            <div className="py-16 text-center text-sm text-slate-400">正在加载项目健康态势…</div>
          ) : (
            <>
              {tab === "overview" && (
                <OverviewPage
                  overview={overview}
                  trends={trends}
                  trendsLoading={trendsLoading}
                  range={trendRange}
                  onRangeChange={setTrendRange}
                  onJumpToGroup={(g) => {
                    setGroupJump(g);
                    setTab("monitors");
                  }}
                />
              )}
              {tab === "monitors" && (
                <MonitorsPage
                  key={`${activePid}-${groupJump}`}
                  overview={overview}
                  isAdmin={isAdmin}
                  initialGroupFilter={groupJump}
                  onCreate={() => {
                    setEditingCheck(null);
                    setDrawerOpen(true);
                  }}
                  onEdit={(chk) => {
                    setEditingCheck(chk);
                    setDrawerOpen(true);
                  }}
                  onToggle={handleToggleCheck}
                  onDelete={handleDeleteCheck}
                  onTest={(chk) => void executeTestRun(chk, false)}
                  onRefresh={refreshAll}
                />
              )}
              {tab === "settings" && (
                <SettingsPage overview={overview} isAdmin={isAdmin} onRefresh={refreshAll} />
              )}
              {tab === "alerts" && <AlertsPage overview={overview} isAdmin={isAdmin} onRefresh={refreshAll} />}
              {tab === "admin" && isAdmin && <AdminPage currentUser={auth.user} />}
            </>
          )}
        </main>
      </div>

      {/* 弹窗与抽屉 */}
      {scheduler && (
        <SchedulerModal
          open={schedulerModalOpen}
          scheduler={scheduler}
          onClose={() => setSchedulerModalOpen(false)}
          onStart={async (opts) => {
            const r = await api.startScheduler(opts);
            setScheduler(r.scheduler);
          }}
        />
      )}

      <MonitorDrawer
        open={drawerOpen}
        editing={editingCheck}
        existingGroups={existingGroups}
        owners={overview?.owners || []}
        onClose={() => setDrawerOpen(false)}
        onSave={handleSaveCheck}
      />

      <TestResultModal
        state={testRun}
        onClose={() => setTestRun(null)}
        onConfirmPaid={() => {
          if (!testRun || !overview) return;
          const chk = overview.project.checks.find((c) => c.id === testRun.checkId);
          if (chk) void executeTestRun(chk, true);
        }}
      />

      <ChangePasswordModal open={pwdModalOpen} onClose={() => setPwdModalOpen(false)} />

      {/* 新建项目弹窗 */}
      {newProjModalOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/45 flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-md overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
              <h3 className="font-semibold text-slate-900 text-sm">新建监控项目</h3>
              <button onClick={() => setNewProjModalOpen(false)} className="p-1 text-slate-400 hover:text-slate-600">
                <X className="w-4 h-4" />
              </button>
            </div>
            <form onSubmit={handleCreateProject} className="p-5 space-y-3.5 text-sm">
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">项目 ID（小写字母/数字/短横线）*</label>
                <input
                  type="text"
                  required
                  value={newProjId}
                  onChange={(e) => setNewProjId(e.target.value)}
                  placeholder="如 billing-service"
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg font-mono text-xs"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">项目显示名称 *</label>
                <input
                  type="text"
                  required
                  value={newProjName}
                  onChange={(e) => setNewProjName(e.target.value)}
                  placeholder="如 计费中心"
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1">每日积分预算上限（0 = 纯免费项目）</label>
                <input
                  type="number"
                  min={0}
                  step="0.5"
                  value={newProjBudget}
                  onChange={(e) => setNewProjBudget(Number(e.target.value))}
                  className="w-full px-3 py-2 border border-slate-300 rounded-lg text-sm"
                />
              </div>
              {newProjErr && <div className="p-2.5 rounded-lg bg-rose-50 text-rose-700 text-xs">{newProjErr}</div>}
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setNewProjModalOpen(false)}
                  className="px-3.5 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg"
                >
                  取消
                </button>
                <button
                  type="submit"
                  className="px-4 py-2 text-xs font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-lg"
                >
                  创建项目
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
