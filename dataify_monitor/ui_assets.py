"""v0.3 多项目通用合成监控工作台单页前端（收口统一版：4 大核心产品视图，零外部依赖）。"""

from __future__ import annotations

PAGE_HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Universal Health Monitor · 多项目运行健康控制台</title>
<style>
:root{
  --bg:#f4f6fa;
  --surface:#ffffff;
  --surface-2:#f8fafc;
  --sidebar:#0f172a;
  --sidebar-hover:#1e293b;
  --sidebar-active:#2563eb;
  --text:#0f172a;
  --text-muted:#64748b;
  --border:#e2e8f0;
  --border-strong:#cbd5e1;
  --primary:#2563eb;
  --primary-hover:#1d4ed8;
  --primary-soft:#eff6ff;
  --ok:#059669;
  --ok-soft:#ecfdf5;
  --warn:#d97706;
  --warn-soft:#fffbeb;
  --danger:#dc2626;
  --danger-soft:#fef2f2;
  --purple:#7c3aed;
  --purple-soft:#f5f3ff;
  --shadow-sm:0 1px 2px rgba(15,23,42,.05);
  --shadow-md:0 10px 28px rgba(15,23,42,.14);
  --radius:12px;
  --radius-sm:8px;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0;padding:0;background:var(--bg);color:var(--text);
  font:13.5px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  -webkit-font-smoothing:antialiased}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px}
.num{font-variant-numeric:tabular-nums}

/* Layout */
.app{display:flex;min-height:100vh}
.sidebar{width:256px;flex:0 0 256px;background:var(--sidebar);color:#e2e8f0;
  display:flex;flex-direction:column;position:sticky;top:0;height:100vh;padding:18px 14px;overflow-y:auto}
.brand{display:flex;align-items:center;gap:10px;padding:2px 8px 14px;border-bottom:1px solid rgba(148,163,184,.16)}
.brand-logo{width:34px;height:34px;border-radius:10px;background:linear-gradient(135deg,#3b82f6,#6366f1);
  display:flex;align-items:center;justify-content:center;box-shadow:0 4px 12px rgba(59,130,246,.35)}
.brand-title{font-weight:700;font-size:14.5px;letter-spacing:-.2px;color:#fff;line-height:1.2}
.brand-sub{font-size:11px;color:#94a3b8;margin-top:2px}

.proj-box{margin:14px 4px 10px;padding:10px;border-radius:10px;background:rgba(255,255,255,.06);border:1px solid rgba(148,163,184,.16)}
.proj-box-head{display:flex;align-items:center;justify-content:space-between;font-size:11px;color:#94a3b8;margin-bottom:6px;font-weight:600}
.proj-select{width:100%;background:#0f172a;color:#f8fafc;border:1px solid rgba(148,163,184,.3);border-radius:7px;padding:6px 8px;font-size:13px;font-weight:600}
.proj-add-btn{background:transparent;border:none;color:#60a5fa;cursor:pointer;font-size:11.5px;font-weight:600;padding:0}
.proj-add-btn:hover{color:#93c5fd;text-decoration:underline}

.nav{display:flex;flex-direction:column;gap:4px;flex:1;margin-top:6px}
.nav-item{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:9px;
  color:#cbd5e1;cursor:pointer;border:none;background:transparent;text-align:left;width:100%;
  font-size:13.4px;font-weight:500;transition:all .14s ease}
.nav-item:hover{background:var(--sidebar-hover);color:#fff}
.nav-item.active{background:var(--sidebar-active);color:#fff;box-shadow:0 4px 12px rgba(37,99,235,.32)}
.nav-item:focus:not(:focus-visible){outline:none}
.nav-item:focus-visible{outline:2px solid #93c5fd;outline-offset:1px}
.nav-item svg{width:16px;height:16px;flex:0 0 16px;opacity:.9}
.nav-badge{margin-left:auto;padding:1px 7px;border-radius:999px;font-size:11px;font-weight:600;
  background:rgba(255,255,255,.12);color:#e2e8f0}
.nav-badge.danger{background:#ef4444;color:#fff}
.sidebar-foot{padding:12px 8px 2px;border-top:1px solid rgba(148,163,184,.16);font-size:11.5px;color:#94a3b8;margin-top:12px}
.status-dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#10b981;
  box-shadow:0 0 0 3px rgba(16,185,129,.22)}
.status-dot.danger{background:#ef4444;box-shadow:0 0 0 3px rgba(239,68,68,.25)}

/* Main */
.main{flex:1;min-width:0;display:flex;flex-direction:column}
.topbar{background:var(--surface);border-bottom:1px solid var(--border);padding:14px 28px;
  display:flex;align-items:center;justify-content:space-between;gap:16px;position:sticky;top:0;z-index:20}
.topbar-title{font-size:17px;font-weight:700;color:var(--text);margin:0}
.topbar-desc{font-size:12px;color:var(--text-muted);margin-top:2px}
.topbar-actions{display:flex;align-items:center;gap:10px}
.content{padding:22px 28px 52px;max-width:1460px;width:100%}
.view{display:none}
.view.active{display:block;animation:fadeIn .15s ease}
@keyframes fadeIn{from{opacity:0;transform:translateY(3px)}to{opacity:1;transform:none}}

/* Cards & Grids */
.kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px;margin-bottom:20px}
.kpi{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  padding:16px 18px;box-shadow:var(--shadow-sm);display:flex;flex-direction:column;gap:8px}
.kpi-head{display:flex;align-items:center;justify-content:space-between;color:var(--text-muted);font-size:12px;font-weight:600}
.kpi-val{font-size:25px;font-weight:700;letter-spacing:-.5px;line-height:1.15;color:var(--text)}
.kpi-sub{font-size:12px;color:var(--text-muted);display:flex;align-items:center;gap:6px;flex-wrap:wrap}

.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);
  box-shadow:var(--shadow-sm);margin-bottom:20px;overflow:hidden}
.card-head{padding:15px 20px;border-bottom:1px solid var(--border);display:flex;align-items:center;
  justify-content:space-between;gap:12px;flex-wrap:wrap}
.card-title{font-size:15px;font-weight:700;margin:0;color:var(--text)}
.card-sub{font-size:12px;color:var(--text-muted);margin:3px 0 0}
.card-body{padding:18px 20px}

/* Pills */
.pill{display:inline-flex;align-items:center;gap:5px;padding:3px 9px;border-radius:999px;
  font-size:11.5px;font-weight:600;white-space:nowrap}
.pill.ok{background:var(--ok-soft);color:var(--ok)}
.pill.warn{background:var(--warn-soft);color:var(--warn)}
.pill.danger{background:var(--danger-soft);color:var(--danger)}
.pill.muted{background:#f1f5f9;color:#475569}
.pill.primary{background:var(--primary-soft);color:var(--primary)}
.pill.purple{background:var(--purple-soft);color:var(--purple)}
.dot{width:6px;height:6px;border-radius:50%;background:currentColor}

/* Buttons & Inputs */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:6px;padding:7px 14px;
  border-radius:var(--radius-sm);border:1px solid var(--border-strong);background:var(--surface);
  color:var(--text);font-size:13px;font-weight:500;cursor:pointer;transition:all .14s ease}
.btn:hover{background:var(--surface-2);border-color:#94a3b8}
.btn.primary{background:var(--primary);border-color:var(--primary);color:#fff}
.btn.primary:hover{background:var(--primary-hover);border-color:var(--primary-hover)}
.btn.danger{background:#fff;border-color:#fca5a5;color:var(--danger)}
.btn.danger:hover{background:var(--danger-soft)}
.btn.sm{padding:4px 10px;font-size:12px}
.btn.ghost{border-color:transparent;background:transparent;color:var(--text-muted)}
.btn.ghost:hover{background:#f1f5f9;color:var(--text)}

input[type="text"],input[type="password"],input[type="number"],input[type="search"],select,textarea{
  border:1px solid var(--border-strong);border-radius:var(--radius-sm);padding:6px 10px;
  font-size:13px;color:var(--text);background:#fff;outline:none;transition:border-color .14s,box-shadow .14s}
input:focus,select:focus,textarea:focus{border-color:var(--primary);box-shadow:0 0 0 3px rgba(37,99,235,.12)}
input:disabled,textarea:disabled{background:#f8fafc;color:#94a3b8;cursor:not-allowed}
textarea.json-box{width:100%;min-width:240px;min-height:54px;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;
  font-size:11.5px;line-height:1.4;resize:vertical}

/* Switch */
.switch{position:relative;display:inline-block;width:36px;height:20px;vertical-align:middle}
.switch input{opacity:0;width:0;height:0}
.slider{position:absolute;cursor:pointer;inset:0;background:#cbd5e1;border-radius:999px;transition:.18s}
.slider:before{content:"";position:absolute;height:14px;width:14px;left:3px;bottom:3px;background:#fff;
  border-radius:50%;transition:.18s;box-shadow:0 1px 2px rgba(0,0,0,.2)}
.switch input:checked + .slider{background:var(--primary)}
.switch input:checked + .slider:before{transform:translateX(16px)}

/* Grids */
.line-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.line-card{border:1px solid var(--border);border-radius:10px;padding:13px 14px;background:var(--surface-2);
  display:flex;flex-direction:column;gap:8px;transition:border-color .15s,background .15s}
.line-card:hover{border-color:#93c5fd;background:#fff}
.line-card-top{display:flex;align-items:center;justify-content:space-between;gap:8px}
.line-name{font-weight:700;font-size:13.5px;color:var(--text)}
.line-meta{font-size:12px;color:var(--text-muted);display:flex;justify-content:space-between;gap:8px}

.budget-banner{border-radius:10px;padding:15px 18px;border:1px solid var(--border);background:var(--surface-2);margin-bottom:16px}
.budget-banner.warn{background:var(--warn-soft);border-color:#fcd34d}
.budget-banner.danger{background:var(--danger-soft);border-color:#fca5a5}
.budget-banner.ok{background:var(--ok-soft);border-color:#a7f3d0}
.prog-track{height:9px;background:rgba(15,23,42,.08);border-radius:999px;overflow:hidden;margin:9px 0 7px;position:relative}
.prog-fill{height:100%;border-radius:999px;transition:width .3s ease}
.prog-spent{background:var(--primary)}
.prog-est{position:absolute;top:0;bottom:0;border-right:2px dashed #dc2626;pointer-events:none}

.th-groups{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.th-group{border:1px solid var(--border);border-radius:10px;padding:14px;background:var(--surface-2)}
.th-group h4{margin:0 0 10px;font-size:13px;font-weight:700}
.th-item{background:#fff;border:1px solid var(--border);border-radius:8px;padding:10px 12px;margin-bottom:8px}
.th-item:last-child{margin-bottom:0}
.field-label{font-weight:600;font-size:12.5px;color:var(--text)}
.field-key{font-size:11px;color:var(--text-muted)}
.field-row{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:6px}

/* Tables */
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
th{background:var(--surface-2);color:var(--text-muted);font-weight:600;font-size:12px;
  text-align:left;padding:10px 12px;border-bottom:1px solid var(--border);white-space:nowrap}
td{padding:10px 12px;border-bottom:1px solid var(--border);vertical-align:middle}
tr:last-child td{border-bottom:none}
tbody tr:hover td{background:#f8fafc}
tr.off td{opacity:.58;background:#fafafa}
#monTable th,#monTable td{padding:9px 8px}
.url-ellipsis{max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;display:block}

.toolbar{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.toolbar input[type="search"]{min-width:220px;flex:1;max-width:340px}
.env-strip{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.notice-bar{font-size:12px;color:var(--text-muted);padding:10px 14px;background:var(--surface-2);
  border:1px solid var(--border);border-radius:9px;margin-bottom:16px}

/* Modal */
.modal-mask{position:fixed;inset:0;background:rgba(15,23,42,.5);display:none;align-items:center;justify-content:center;z-index:80;padding:20px}
.modal-mask.open{display:flex}
.modal{background:#fff;border-radius:14px;box-shadow:var(--shadow-md);width:100%;max-width:740px;max-height:90vh;
  display:flex;flex-direction:column;overflow:hidden}
.modal-head{padding:16px 20px;border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between}
.modal-head h3{margin:0;font-size:16px}
.modal-body{padding:18px 20px;overflow-y:auto;display:flex;flex-direction:column;gap:12px}
.modal-foot{padding:14px 20px;border-top:1px solid var(--border);display:flex;justify-content:flex-end;gap:10px;background:var(--surface-2)}
.form-2col{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.form-row{display:flex;flex-direction:column;gap:5px}
.form-row label{font-size:12px;font-weight:600;color:var(--text)}
.shot-img{max-width:100%;border:1px solid var(--border);border-radius:8px;box-shadow:var(--shadow-sm)}

/* Toast */
.toast-box{position:fixed;top:18px;right:20px;z-index:100;display:flex;flex-direction:column;gap:8px;max-width:460px}
.toast{padding:11px 14px;border-radius:10px;box-shadow:var(--shadow-md);border:1px solid var(--border);
  background:#fff;font-size:13px;white-space:pre-wrap;animation:slideIn .18s ease}
.toast.ok{border-left:4px solid var(--ok)}
.toast.err{border-left:4px solid var(--danger);background:#fff5f5}
@keyframes slideIn{from{opacity:0;transform:translateX(12px)}to{opacity:1;transform:none}}

@media (max-width:1180px){
  .kpi-grid,.line-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .th-groups{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media (max-width:860px){
  .sidebar{width:76px;flex:0 0 76px;padding:14px 8px}
  .brand-text,.proj-box,.nav-item span,.nav-badge,.sidebar-foot{display:none}
  .nav-item{justify-content:center;padding:10px}
  .kpi-grid,.line-grid,.th-groups,.form-2col{grid-template-columns:1fr}
  .content{padding:16px}
}
</style>
</head>
<body>
<div class="toast-box" id="toasts"></div>

<div class="app">
  <aside class="sidebar">
    <div class="brand">
      <div class="brand-logo">
        <svg viewBox="0 0 24 24" width="19" height="19" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"></polyline>
        </svg>
      </div>
      <div class="brand-text">
        <div class="brand-title">Health Monitor</div>
        <div class="brand-sub">多项目合成监控平台 v0.3</div>
      </div>
    </div>

    <div class="proj-box">
      <div class="proj-box-head">
        <span>当前项目</span>
        <button class="proj-add-btn" id="btnNewProject">+ 新建项目</button>
      </div>
      <select class="proj-select" id="projSelect"></select>
    </div>

    <nav class="nav" id="nav">
      <button class="nav-item active" data-view="overview">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
        <span>总览与健康态势</span>
      </button>
      <button class="nav-item" data-view="monitors">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 2L2 7l10 5 10-5-10-5z"/><path d="M2 17l10 5 10-5"/><path d="M2 12l10 5 10-5"/></svg>
        <span>监控器管理 (L1/L2/L3)</span>
        <span class="nav-badge num" id="navMonCnt">0</span>
      </button>
      <button class="nav-item" data-view="settings">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.85 1 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
        <span>项目预算与阈值</span>
      </button>
      <button class="nav-item" data-view="alerts">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
        <span>告警中心与截图</span>
        <span class="nav-badge num" id="navAlertCnt">0</span>
      </button>
    </nav>

    <div class="sidebar-foot">
      <div><span class="status-dot" id="sideDot"></span><span id="sideStatus">系统运行正常</span></div>
      <div style="margin-top:6px;opacity:.85" id="schedFoot">定时巡检：未启动</div>
      <div style="margin-top:4px;opacity:.75" id="pwFoot">L3 Playwright: 检测中...</div>
    </div>
  </aside>

  <main class="main">
    <header class="topbar">
      <div>
        <h1 class="topbar-title" id="topTitle">总览与健康态势</h1>
        <div class="topbar-desc" id="topDesc">多项目分层监控总览（L1 探活 · L2 API/异步 · L3 浏览器渲染截图 · L0 预留兼容）</div>
      </div>
      <div class="topbar-actions">
        <span class="pill muted num" id="schedPill"><span class="dot"></span>定时巡检：未启动</span>
        <button class="btn sm primary" id="btnSchedAction">▶ 启动定时巡检</button>
        <span class="pill muted num" id="lastSync">同步中...</span>
        <button class="btn sm" id="btnRefresh">刷新数据</button>
      </div>
    </header>

    <div class="content">
      <div class="notice-bar" id="notice">__NOTICE__</div>

      <!-- VIEW 1: OVERVIEW -->
      <section class="view active" id="view-overview">
        <div class="kpi-grid">
          <div class="kpi">
            <div class="kpi-head"><span>项目监控器覆盖</span><span class="pill primary" id="kpiProjTag">--</span></div>
            <div class="kpi-val num" id="kpiActive">--</div>
            <div class="kpi-sub num" id="kpiActiveSub">L1:-- · L2:-- · L3:--</div>
          </div>
          <div class="kpi">
            <div class="kpi-head"><span>今日项目预算</span><span class="pill ok" id="kpiBudgetPill">正常</span></div>
            <div class="kpi-val num" id="kpiBudget">--</div>
            <div class="kpi-sub num" id="kpiBudgetSub">预计日耗 -- · 30天约 --</div>
          </div>
          <div class="kpi">
            <div class="kpi-head"><span>当前活跃告警</span><span class="pill ok" id="kpiAlertPill">系统正常</span></div>
            <div class="kpi-val num" id="kpiFiring">0</div>
            <div class="kpi-sub" id="kpiAlertSub">Outbox 记录 -- 条</div>
          </div>
          <div class="kpi">
            <div class="kpi-head"><span>凭据 / 通道 / 浏览器</span><span class="pill muted" id="kpiEnvPill">就绪度</span></div>
            <div class="kpi-val num" id="kpiEnvReady">--</div>
            <div class="kpi-sub" id="kpiEnvSub">凭据仅走 {{ENV:...}} 环境变量</div>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="lineMatrixTitle">项目业务分组健康态势矩阵</h2>
              <p class="card-sub" id="projDescBar">按监控器分组实时汇总最新探测状态、平均耗时与异常告警</p>
            </div>
            <div style="display:flex;gap:8px">
              <button class="btn sm" onclick="switchView('settings')">调整预算与阈值</button>
              <button class="btn sm primary" onclick="switchView('monitors'); openCheckModal(null)">+ 新建监控器</button>
            </div>
          </div>
          <div class="card-body">
            <div class="env-strip" id="projEnvStrip"></div>
            <div class="budget-banner" id="projBudgetBar"></div>
            <div class="line-grid" id="lineGrid"></div>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">最近告警动态</h2>
              <p class="card-sub">当前项目 Firing 与最近状态变化（带 L3 现场截图可一键预览）</p>
            </div>
            <button class="btn sm" onclick="switchView('alerts')">查看全部 →</button>
          </div>
          <div class="card-body" id="ovAlerts"></div>
        </div>
      </section>

      <!-- VIEW 2: MONITORS (L1/L2/L3 CRUD + TEST RUN) -->
      <section class="view" id="view-monitors">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="monTitle">监控器管理（L1 / L2 / L3 / L0 预留）</h2>
              <p class="card-sub">支持前端直接新增/编辑任意项目监控器并一键单次试跑；敏感凭据强制使用 <code>{{ENV:变量名}}</code></p>
            </div>
            <button class="btn sm primary" id="btnNewCheck">+ 新建监控器</button>
          </div>
          <div class="card-body">
            <div class="toolbar">
              <input type="search" id="monSearch" placeholder="搜索 ID、名称、分组或 URL...">
              <select id="monType">
                <option value="">全部层级</option>
                <option value="http_ping">L1 探活 (http_ping)</option>
                <option value="sitemap_audit">L1 全站批量巡检 (sitemap_audit)</option>
                <option value="proxy_probe">L2 代理出口转发 (proxy_probe)</option>
                <option value="api_request">L2 同步 API (api_request)</option>
                <option value="api_async">L2 异步编排 (api_async)</option>
                <option value="browser_render">L3 浏览器渲染 (browser_render)</option>
                <option value="metric_ingest">L0 指标预留 (metric_ingest)</option>
              </select>
            </div>
            <div class="table-wrap">
              <table id="monTable">
                <thead>
                  <tr>
                    <th>启用</th><th>监控器</th><th>层级</th><th>周期 / 预估日耗</th><th>最新探测状态</th><th>操作</th>
                  </tr>
                </thead>
                <tbody></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- VIEW 3: UNIFIED PROJECT BUDGET & THRESHOLDS -->
      <section class="view" id="view-settings">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title" id="setTitle">项目设置：金丝雀预算、频次与运行策略</h2>
              <p class="card-sub">按项目独立管理日预算上限、通知群环境变量前缀与启停状态（保存后 <code>watch-projects</code> 自动热加载）</p>
            </div>
            <div style="display:flex;gap:8px">
              <button class="btn sm danger" id="btnDelCurrentProj" style="display:none">删除当前项目</button>
              <button class="btn sm primary" id="btnSaveProjSettings">保存项目预算与阈值</button>
            </div>
          </div>
          <div class="card-body">
            <div class="budget-banner" id="setBudgetBar"></div>
            <div class="form-2col" style="margin-bottom:14px">
              <div class="form-row"><label>项目名称</label><input type="text" id="setName"></div>
              <div class="form-row"><label>项目说明</label><input type="text" id="setDesc"></div>
            </div>
            <div class="form-2col" style="margin-bottom:18px">
              <div class="form-row"><label>每日积分硬上限（超额自动熔断降级，0=纯免费项目）</label><input type="number" step="0.1" id="setBudget"></div>
              <div class="form-row"><label>通知通道环境变量前缀（对应 &lt;PREFIX&gt;DINGTALK_WEBHOOK / WEBHOOK_URL）</label><input type="text" id="setPrefix"></div>
            </div>

            <div class="th-groups" id="projThGroups">
              <div class="th-group">
                <h4>基础失败与恢复防抖</h4>
                <div class="th-item">
                  <div class="field-label">连续失败告警次数（L1/L2）</div>
                  <div class="field-row"><span class="field-key mono">consecutive_failures · 默认 3</span><input type="number" id="thConsec" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">L3 浏览器渲染连续失败次数</div>
                  <div class="field-row"><span class="field-key mono">browser_consecutive_failures · 默认 1</span><input type="number" id="thBrowserConsec" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">恢复防抖（连续 N 次正常发 resolved）</div>
                  <div class="field-row"><span class="field-key mono">resolve_after_ok · 默认 2</span><input type="number" id="thResolveOk" style="width:92px"></div>
                </div>
              </div>

              <div class="th-group">
                <h4>接口窗口成功率与小样本保护</h4>
                <div class="th-item">
                  <div class="field-label">接口统计窗口（秒）</div>
                  <div class="field-row"><span class="field-key mono">api_window_s · 默认 300</span><input type="number" id="thApiWin" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">接口窗口成功率下限（%，低于即告）</div>
                  <div class="field-row"><span class="field-key mono">api_min_success_rate_pct · 默认 80</span><input type="number" step="any" id="thApiRate" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">比例判定最小样本数（防低频误报）</div>
                  <div class="field-row"><span class="field-key mono">api_min_samples_for_ratio · 默认 5</span><input type="number" id="thMinSamples" style="width:92px"></div>
                </div>
              </div>

              <div class="th-group">
                <h4>5xx 规则与测试账号隔离</h4>
                <div class="th-item">
                  <div class="field-label">HTTP/业务 5xx 连续告警次数</div>
                  <div class="field-row"><span class="field-key mono">http5xx_consecutive · 默认 3</span><input type="number" id="th5xxConsec" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">5 分钟内 5xx 占比上限（%，高于即告）</div>
                  <div class="field-row"><span class="field-key mono">http5xx_max_ratio_pct · 默认 1</span><input type="number" step="any" id="th5xxRatio" style="width:92px"></div>
                </div>
                <div class="th-item">
                  <div class="field-label">隔离测试账号 401/402 额度异常</div>
                  <div class="field-row">
                    <span class="field-key mono">isolate_auth_quota</span>
                    <label class="switch"><input type="checkbox" id="thIsolateAuth"><span class="slider"></span></label>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="card" id="secretsCard">
          <div class="card-head">
            <div>
              <h2 class="card-title">密钥与凭据管理（Secrets Vault · 只写不回显）</h2>
              <p class="card-sub">用于配置监控器 <code>{{ENV:变量名}}</code> Token、钉钉 Webhook、L3 图床与 AI 摘要密钥；单独保存在 <code>var/secrets.json</code>（已忽略入库），保存即热生效，页面永不回显明文</p>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap">
              <button class="btn sm" id="btnTestNotify">发送测试推送</button>
              <button class="btn sm primary" id="btnAddCustomSecret">+ 添加自定义密钥</button>
            </div>
          </div>
          <div class="card-body">
            <div class="table-wrap">
              <table id="secretsTable">
                <thead>
                  <tr>
                    <th>分类</th><th>变量名与用途</th><th>状态与来源</th><th>脱敏尾号</th><th>操作</th>
                  </tr>
                </thead>
                <tbody></tbody>
              </table>
            </div>
          </div>
        </div>
      </section>

      <!-- VIEW 4: ALERTS & SCREENSHOTS -->
      <section class="view" id="view-alerts">
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">当前活跃告警（Firing）</h2>
              <p class="card-sub">满足恢复防抖条件后自动移出</p>
            </div>
          </div>
          <div class="card-body" id="activeAlertsBox"></div>
        </div>
        <div class="card">
          <div class="card-head">
            <div>
              <h2 class="card-title">最近告警投递记录（Outbox）</h2>
              <p class="card-sub">未配置通知通道环境变量时严格标记 <code>unsent_no_channel</code>，L3 失败支持点击查看现场截图</p>
            </div>
          </div>
          <div class="table-wrap" id="outboxTableBox"></div>
        </div>
      </section>
    </div>
  </main>
</div>

<!-- MODAL: CREATE NEW PROJECT -->
<div class="modal-mask" id="projModal">
  <div class="modal">
    <div class="modal-head"><h3>新建监控项目</h3><button class="btn sm ghost" onclick="closeModal('projModal')">✕</button></div>
    <div class="modal-body">
      <div class="form-2col">
        <div class="form-row"><label>项目 ID (slug，如 shop-web)</label><input type="text" id="pmId" placeholder="my-project"></div>
        <div class="form-row"><label>项目名称</label><input type="text" id="pmName" placeholder="官网与核心接口"></div>
      </div>
      <div class="form-row"><label>项目说明</label><input type="text" id="pmDesc" placeholder="一句话描述监控目标"></div>
      <div class="form-2col">
        <div class="form-row"><label>每日积分硬上限 (0=仅免费探针)</label><input type="number" step="0.1" id="pmBudget" value="0"></div>
        <div class="form-row"><label>通知通道环境变量前缀 (如 PROJ_ALERT_)</label><input type="text" id="pmPrefix" value="PROJ_ALERT_"></div>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn sm" onclick="closeModal('projModal')">取消</button>
      <button class="btn sm primary" id="pmSave">创建项目</button>
    </div>
  </div>
</div>

<!-- MODAL: MONITOR CHECK CREATE / EDIT -->
<div class="modal-mask" id="chkModal">
  <div class="modal">
    <div class="modal-head"><h3 id="chkModalTitle">新建监控器</h3><button class="btn sm ghost" onclick="closeModal('chkModal')">✕</button></div>
    <div class="modal-body">
      <div class="form-2col">
        <div class="form-row"><label>监控器 ID</label><input type="text" id="cmId" placeholder="l1.home"></div>
        <div class="form-row"><label>监控器名称</label><input type="text" id="cmName" placeholder="首页存活探测"></div>
      </div>
      <div class="form-2col">
        <div class="form-row"><label>业务分组 / 模块</label><input type="text" id="cmGroup" placeholder="官网"></div>
        <div class="form-row"><label>监控层级类型</label>
          <select id="cmType">
            <option value="http_ping">L1 通用探活 (http_ping)</option>
            <option value="sitemap_audit">L1 全站 Sitemap/文档批量巡检 (sitemap_audit)</option>
            <option value="proxy_probe">L2 代理出口转发连通性 (proxy_probe)</option>
            <option value="api_request">L2 同步业务 API (api_request)</option>
            <option value="api_async">L2 两步异步编排 (api_async)</option>
            <option value="browser_render">L3 浏览器渲染与截图 (browser_render)</option>
            <option value="metric_ingest">L0 服务端指标预留 (metric_ingest)</option>
          </select>
        </div>
      </div>
      <div class="form-2col">
        <div class="form-row"><label>探测间隔 (秒)</label><input type="number" id="cmInterval" value="120"></div>
        <div class="form-row"><label>单次预估积分成本 (免费填 0)</label><input type="number" step="0.001" id="cmCost" value="0"></div>
      </div>
      <div class="form-2col">
        <div class="form-row"><label>慢响应阈值 (毫秒，0=关闭)</label><input type="number" id="cmSlow" value="5000"></div>
        <div class="form-row"><label>备注</label><input type="text" id="cmNotes" placeholder="说明用途"></div>
      </div>
      <div class="form-row">
        <label>探针配置 JSON（敏感凭据请务必使用 <code>{{ENV:变量名}}</code>，严禁硬编码密钥）</label>
        <textarea class="json-box" id="cmConfig" style="min-height:190px"></textarea>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn sm" onclick="closeModal('chkModal')">取消</button>
      <button class="btn sm primary" id="cmSave">保存监控器</button>
    </div>
  </div>
</div>

<!-- MODAL: TEST RUN RESULT & SCREENSHOT VIEWER -->
<div class="modal-mask" id="resModal">
  <div class="modal">
    <div class="modal-head"><h3 id="resModalTitle">探测结果与现场证据</h3><button class="btn sm ghost" onclick="closeModal('resModal')">✕</button></div>
    <div class="modal-body" id="resModalBody"></div>
    <div class="modal-foot"><button class="btn sm primary" onclick="closeModal('resModal')">关闭</button></div>
  </div>
</div>

<!-- MODAL: WRITE-ONLY SECRET VAULT -->
<div class="modal-mask" id="secretModal">
  <div class="modal" style="max-width:540px">
    <div class="modal-head"><h3 id="secModalTitle">配置项目密钥（只写不回显）</h3><button class="btn sm ghost" onclick="closeModal('secretModal')">✕</button></div>
    <div class="modal-body">
      <div class="form-row">
        <label>变量名（大写字母/数字/下划线，与 <code>{{ENV:变量名}}</code> 对应）</label>
        <input type="text" id="secName" placeholder="DATAIFY_CANARY_TOKEN">
      </div>
      <div class="form-row">
        <label id="secHint" style="color:var(--text-muted);font-weight:400"></label>
      </div>
      <div class="form-row">
        <label>密钥值（保存后将从服务端脱敏展示，不会再回传明文）</label>
        <div style="display:flex;gap:8px;align-items:center">
          <input type="password" id="secValue" autocomplete="off" spellcheck="false" style="flex:1" placeholder="粘贴 Token / Webhook / API Key...">
          <button class="btn sm" type="button" id="secToggleVis">显示</button>
        </div>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn sm" onclick="closeModal('secretModal')">取消</button>
      <button class="btn sm primary" id="secSave">保存到本机密钥库</button>
    </div>
  </div>
</div>

<!-- MODAL: SCHEDULER START OPTIONS -->
<div class="modal-mask" id="schedModal">
  <div class="modal" style="max-width:540px">
    <div class="modal-head"><h3>启动后台定时巡检</h3><button class="btn sm ghost" onclick="closeModal('schedModal')">✕</button></div>
    <div class="modal-body">
      <div class="notice" style="margin:0;border-left-color:var(--primary)">
        后台调度按各监控器自身的 <code>interval_s</code> 自动轮询全部已启用项目，并热加载最新阈值与本机密钥库；关闭本控制台或点击「停止定时巡检」立即停跑。
      </div>
      <div class="th-item" style="margin:0;background:var(--ok-soft);border-color:#a7f3d0">
        <div class="field-row" style="margin-top:0">
          <div>
            <div class="field-label" style="color:var(--ok)">默认必跑基线：L1 通用探活 + 免费 L2 接口（0 积分）</div>
            <div class="field-key" id="smBaseHint">包含所有已启用的 HTTP 探活（含 HTTPS 证书检查）与 0 积分只读接口</div>
          </div>
          <span class="pill ok">始终启用</span>
        </div>
      </div>
      <div class="th-item" style="margin:0">
        <div class="field-row" style="margin-top:0">
          <div>
            <div class="field-label">启用 L3 浏览器渲染与截图（免费）</div>
            <div class="field-key" id="smPwHint">检测白屏、JS 报错与静态资源 4xx/5xx，失败留存现场 PNG</div>
          </div>
          <label class="switch"><input type="checkbox" id="smBrowser"><span class="slider"></span></label>
        </div>
      </div>
      <div class="th-item" style="margin:0">
        <div class="field-row" style="margin-top:0">
          <div>
            <div class="field-label">允许执行付费 L2 业务 API 监控项</div>
            <div class="field-key" id="smPaidHint">默认关闭（仅跑 0 积分项）；开启后仍严格受各项目每日积分上限熔断保护</div>
          </div>
          <label class="switch"><input type="checkbox" id="smPaid"><span class="slider"></span></label>
        </div>
      </div>
      <div class="th-item" style="margin:0">
        <div class="field-row" style="margin-top:0">
          <div>
            <div class="field-label">仅本地记录告警（干跑模式）</div>
            <div class="field-key">开启后触发告警仅落库 Outbox 与前端展示，不向钉钉 / Webhook 发真实推送</div>
          </div>
          <label class="switch"><input type="checkbox" id="smDryNotify"><span class="slider"></span></label>
        </div>
      </div>
      <div class="form-row">
        <label>调度心跳检查间隔（秒，默认 15，不影响各监控器自身 interval_s）</label>
        <input type="number" id="smTick" value="15" min="5" max="300">
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn sm" onclick="closeModal('schedModal')">取消</button>
      <button class="btn sm primary" id="smStartConfirm">立即启动定时巡检</button>
    </div>
  </div>
</div>

<script>
"use strict";
const $ = s => document.querySelector(s);
const $$ = s => Array.from(document.querySelectorAll(s));
let STATE = {
  projects: [],
  currentPid: "dataify",
  projOverview: null,
  playwrightAvailable: false,
  scheduler: null,
  editingCheckId: null,
};
let _schedPollTimer = null;

const TYPE_META = {
  http_ping: ["L1 探活", "primary"],
  sitemap_audit: ["L1 全站巡检", "primary"],
  proxy_probe: ["L2 代理转发", "ok"],
  api_request: ["L2 同步 API", "ok"],
  api_async: ["L2 异步编排", "warn"],
  browser_render: ["L3 浏览器渲染", "purple"],
  metric_ingest: ["L0 指标预留", "muted"],
};

const CHECK_TEMPLATES = {
  http_ping: {url: "https://example.com/", method: "GET", expected_status: [200, 399], keyword: "", check_tls_days: 14, retries: 1, timeout_s: 15},
  sitemap_audit: {index_url: "https://example.com/sitemap.xml", index_type: "auto", method: "HEAD", concurrency: 6, max_urls: 1200, expected_status: [200, 399], max_failures_allowed: 0, ignore_url_patterns: [], timeout_s: 12},
  proxy_probe: {proxy_url: "{{ENV:MY_PROXY_ENDPOINT}}", target_url: "https://ipinfo.dataify.cc", expected_status: [200, 299], keyword: "", retries: 1, timeout_s: 20},
  api_request: {url: "https://api.example.com/v1/search", method: "POST", content_type: "application/json", headers: {Authorization: "Bearer {{ENV:MY_API_TOKEN}}"}, body: {q: "healthcheck"}, timeout_s: 30, unwrap_double_json: false, assertions: {http_status: [200, 299], biz_code_path: "$.code", biz_code_expect: [200], biz_5xx_codes: [500, 502, 503, 504], auth_quota_codes: [401, 402, 403], non_empty_path: "$.data"}},
  api_async: {single_item_field: "spider_parameters", submit: {url: "https://api.example.com/jobs", method: "POST", content_type: "application/json", headers: {Authorization: "Bearer {{ENV:MY_API_TOKEN}}"}, body: {spider_parameters: [{id: "sample-1"}]}, timeout_s: 45, biz_code_path: "$.code", biz_code_expect: [200], task_id_path: "$.data.task_id"}, poll: {url: "https://api.example.com/jobs/status", method: "POST", content_type: "application/json", headers: {Authorization: "Bearer {{ENV:MY_API_TOKEN}}"}, body_template: {task_ids: ["{{task_id}}"]}, status_path: "$.data[0].status", success_values: ["Ready", 200], fail_values: ["Failed", 400, 500], timeout_values: ["Timeout", 408, 504], poll_interval_s: 5, poll_timeout_s: 180}},
  browser_render: {url: "https://example.com/", viewport: "1440x900", wait_until: "domcontentloaded", wait_selector: "", min_text_len: 50, fail_on_console_error: true, fail_on_page_error: true, fail_on_asset_4xx_5xx: true, ignore_asset_patterns: ["google-analytics"], retry_on_fail: 1, screenshot_on_fail: true, timeout_s: 25},
  metric_ingest: {notes: "由外部网关或服务端推送到 POST /api/projects/<pid>/ingest"},
};

const VIEW_META = {
  overview: ["总览与健康态势", "多项目分层监控总览（L1 探活 · L2 API/异步 · L3 浏览器渲染截图 · L0 预留兼容）"],
  monitors: ["监控器管理 (L1 / L2 / L3)", "可视化新增、编辑、启停与单次试跑各层级监控器"],
  settings: ["项目预算与阈值", "统一管理当前项目的日预算熔断、通知群前缀与告警判定阈值"],
  alerts: ["告警中心与截图", "查看当前项目 Firing 告警、Outbox 投递日志与 L3 异常现场截图"],
};

function el(tag, props, ...kids) {
  const e = document.createElement(tag);
  if (props) {
    for (const [k, v] of Object.entries(props)) {
      if (k === "style" && typeof v === "object") Object.assign(e.style, v);
      else if (k === "dataset" && typeof v === "object") Object.assign(e.dataset, v);
      else e[k] = v;
    }
  }
  for (const k of kids) if (k !== null && k !== undefined) e.append(k);
  return e;
}

function toast(ok, text) {
  const box = $("#toasts");
  const item = el("div", {className: "toast " + (ok ? "ok" : "err"), textContent: text});
  box.append(item);
  setTimeout(() => { item.style.opacity = "0"; setTimeout(() => item.remove(), 220); }, ok ? 3200 : 6500);
}

function openModal(id) { $("#" + id).classList.add("open"); }
function closeModal(id) { $("#" + id).classList.remove("open"); }

function makeSwitch(checked, onChange) {
  const inp = el("input", {type: "checkbox", checked: Boolean(checked)});
  inp.onchange = () => onChange(inp.checked);
  return el("label", {className: "switch"}, inp, el("span", {className: "slider"}));
}

function switchView(name) {
  $$(".nav-item").forEach(b => b.classList.toggle("active", b.dataset.view === name));
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + name));
  const [title, desc] = VIEW_META[name] || ["工作台", ""];
  $("#topTitle").textContent = title;
  $("#topDesc").textContent = desc;
  window.scrollTo(0, 0);
}
$$(".nav-item").forEach(b => b.onclick = () => switchView(b.dataset.view));

async function call(method, path, body) {
  const r = await fetch(path, {
    method,
    headers: {"Content-Type": "application/json"},
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return [r.status, await r.json()];
}

function fmtTime(ts) { return ts ? new Date(ts * 1000).toLocaleString() : "--"; }

function showScreenshotModal(title, shotFile, shotUrl, extraLines) {
  $("#resModalTitle").textContent = title;
  const body = $("#resModalBody"); body.textContent = "";
  if (extraLines && extraLines.length) {
    for (const line of extraLines) body.append(el("div", {className: "mono", textContent: line}));
  }
  const src = shotUrl || (shotFile ? ("/api/screenshots/" + shotFile) : "");
  if (src) body.append(el("img", {className: "shot-img", src, alt: "异常现场截图"}));
  else body.append(el("div", {className: "pill muted", textContent: "本次未生成截图"}));
  openModal("resModal");
}

function fillBudgetBanner(bar, p) {
  const b = p.budget_today, est = p.estimate;
  const isFree = est.daily_total === 0 && b.daily_budget_points === 0;
  bar.textContent = "";
  bar.className = "budget-banner " + (isFree ? "ok" : (b.exhausted ? "danger" : (est.exceeds_budget ? "warn" : "ok")));
  const pctSpent = b.daily_budget_points > 0 ? Math.min(100, (b.spent_points / b.daily_budget_points) * 100) : 0;
  const pctEst = b.daily_budget_points > 0 ? Math.min(100, (est.daily_total / b.daily_budget_points) * 100) : 0;
  bar.append(
    el("div", {style: {display: "flex", justifyContent: "space-between", flexWrap: "wrap", gap: "8px", fontWeight: "600"}},
      el("span", {className: "num", textContent: `${p.name} · 今日 (${b.day}) 已消耗 ${b.spent_points} / ${b.daily_budget_points} 积分`}),
      el("span", {className: "num", textContent: `预计日耗 ${est.daily_total} 积分（30天约 ${est.monthly_total_30d}）`})
    ),
    el("div", {className: "prog-track"},
      el("div", {className: "prog-fill prog-spent", style: {width: pctSpent + "%"}}),
      el("div", {className: "prog-est", style: {left: pctEst + "%"}})
    )
  );
}

function renderProjectSelector() {
  const sel = $("#projSelect"); sel.textContent = "";
  for (const p of STATE.projects) {
    sel.append(el("option", {value: p.id, textContent: `${p.name} (${p.id})`}));
  }
  if (STATE.projects.some(p => p.id === STATE.currentPid)) sel.value = STATE.currentPid;
  else if (STATE.projects.length) { STATE.currentPid = STATE.projects[0].id; sel.value = STATE.currentPid; }
  $("#pwFoot").textContent = "L3 Playwright: " + (STATE.playwrightAvailable ? "已就绪 ✓" : "未安装");
}

function renderProjectOverview() {
  const ov = STATE.projOverview;
  if (!ov) return;
  const p = ov.project;
  const tc = ov.type_counts || {};
  const enabledCnt = p.checks.filter(c => c.enabled).length;

  $("#kpiProjTag").textContent = p.name;
  $("#kpiActive").textContent = `${enabledCnt} / ${p.checks.length}`;
  $("#kpiActiveSub").textContent = `L1:${(tc.http_ping||0)+(tc.sitemap_audit||0)} · L2:${(tc.api_request||0)+(tc.api_async||0)+(tc.proxy_probe||0)} · L3:${tc.browser_render||0} · L0:${tc.metric_ingest||0}`;
  $("#navMonCnt").textContent = String(p.checks.length);

  const b = p.budget_today, est = p.estimate;
  $("#kpiBudget").textContent = `${b.spent_points} / ${b.daily_budget_points}`;
  $("#kpiBudgetSub").textContent = `预计日耗 ${est.daily_total} 积分 · 30天约 ${est.monthly_total_30d}`;
  const bp = $("#kpiBudgetPill");
  if (est.daily_total === 0 && b.daily_budget_points === 0) { bp.className = "pill ok"; bp.textContent = "纯免费项目"; }
  else if (b.exhausted) { bp.className = "pill danger"; bp.textContent = "已熔断"; }
  else if (est.exceeds_budget) { bp.className = "pill warn"; bp.textContent = "预计超限"; }
  else { bp.className = "pill ok"; bp.textContent = "在预算内"; }

  const firingCount = Object.values((ov.alerts && ov.alerts.active) || {}).reduce((acc, arr) => acc + arr.length, 0);
  $("#kpiFiring").textContent = String(firingCount);
  $("#kpiAlertSub").textContent = `Outbox 记录 ${(ov.alerts && ov.alerts.recent ? ov.alerts.recent.length : 0)} 条`;
  const ap = $("#kpiAlertPill"), navA = $("#navAlertCnt");
  navA.textContent = String(firingCount);
  navA.className = "nav-badge num" + (firingCount > 0 ? " danger" : "");
  if (firingCount > 0) {
    ap.className = "pill danger"; ap.textContent = "告警中";
    $("#sideDot").className = "status-dot danger"; $("#sideStatus").textContent = `${firingCount} 项告警触发中`;
  } else {
    ap.className = "pill ok"; ap.textContent = "系统正常";
    $("#sideDot").className = "status-dot"; $("#sideStatus").textContent = "系统运行正常";
  }

  const env = p.env || {};
  const refs = env.referenced_vars || {};
  const envItems = [
    ...Object.entries(refs).map(([k, v]) => [k, v]),
    [`${p.notify_env_prefix}DINGTALK_WEBHOOK`, env.dingtalk_ready],
    ["MONITOR_IMAGE_UPLOAD_URL (可选图床)", env.image_upload_ready],
    ["Layer 2 LLM 摘要 (可选)", env.llm_triage_ready],
    ["Playwright L3 引擎", ov.playwright_available],
  ];
  const readyN = envItems.filter(([, on]) => on).length;
  $("#kpiEnvReady").textContent = `${readyN} / ${envItems.length}`;
  $("#kpiEnvSub").textContent = `通知前缀 ${p.notify_env_prefix} · L3:${ov.playwright_available ? "✓" : "未装"}`;

  const strip = $("#projEnvStrip"); strip.textContent = "";
  for (const [label, on] of envItems) {
    const isPlaywright = label.includes("Playwright");
    const pill = el("span", {
      className: "pill " + (on ? "ok" : "muted"),
      style: isPlaywright ? {} : {cursor: "pointer"},
      title: isPlaywright ? "" : "点击前往配置项目密钥",
    }, el("span", {className: "dot"}), `${label}: ${on ? "就绪" : "未配置"}`);
    if (!isPlaywright) {
      pill.onclick = () => {
        switchView("settings");
        const sc = $("#secretsCard");
        if (sc) sc.scrollIntoView({behavior: "smooth", block: "start"});
      };
    }
    strip.append(pill);
  }

  fillBudgetBanner($("#projBudgetBar"), p);

  $("#lineMatrixTitle").textContent = `${p.name} · 业务分组健康态势矩阵（共 ${ov.groups.length} 组）`;
  $("#projDescBar").textContent = p.description || "按监控器分组自动汇总最新状态与平均延迟";
  const grid = $("#lineGrid"); grid.textContent = "";
  if (!ov.groups.length) {
    grid.append(el("div", {className: "pill muted", textContent: "该项目暂无监控器，请点击右上角「+ 新建监控器」添加"}));
  }
  for (const g of ov.groups) {
    let pillCls = "muted", pillTxt = "待采集";
    if (g.firing > 0) { pillCls = "danger"; pillTxt = `告警 (${g.firing})`; }
    else if (g.failed > 0) { pillCls = "warn"; pillTxt = `异常 (${g.failed})`; }
    else if (g.healthy > 0) { pillCls = "ok"; pillTxt = "健康"; }
    const latTxt = g.avg_latency_ms != null ? `均耗 ${g.avg_latency_ms}ms` : "暂无样本";
    grid.append(el("div", {className: "line-card"},
      el("div", {className: "line-card-top"},
        el("span", {className: "line-name", textContent: g.group}),
        el("span", {className: "pill " + pillCls}, el("span", {className: "dot"}), pillTxt)
      ),
      el("div", {className: "line-meta num"},
        el("span", {textContent: `启用 ${g.active}/${g.total} 项`}),
        el("span", {textContent: latTxt})
      )
    ));
  }

  const ovBox = $("#ovAlerts"); ovBox.textContent = "";
  const recents = (ov.alerts && ov.alerts.recent) || [];
  if (!recents.length && firingCount === 0) {
    ovBox.append(el("div", {className: "pill ok", textContent: "✓ 当前项目无活跃告警，Outbox 暂无告警记录"}));
  } else {
    ovBox.append(buildOutboxTable(recents.slice(0, 8)));
  }
}

function renderProjectSettings() {
  const ov = STATE.projOverview;
  if (!ov) return;
  const p = ov.project;
  const th = p.thresholds || {};
  $("#setTitle").textContent = `${p.name} · 金丝雀预算、频次与运行策略（告警阈值）`;
  fillBudgetBanner($("#setBudgetBar"), p);
  $("#setName").value = p.name || "";
  $("#setDesc").value = p.description || "";
  $("#setBudget").value = p.daily_budget_points ?? 0;
  $("#setPrefix").value = p.notify_env_prefix || "DATAIFY_ALERT_";
  $("#btnDelCurrentProj").style.display = STATE.projects.length > 1 ? "inline-flex" : "none";

  $("#thConsec").value = th.consecutive_failures ?? 3;
  $("#thBrowserConsec").value = th.browser_consecutive_failures ?? 1;
  $("#thResolveOk").value = th.resolve_after_ok ?? 2;
  $("#thApiWin").value = th.api_window_s ?? 300;
  $("#thApiRate").value = th.api_min_success_rate_pct ?? 80;
  $("#thMinSamples").value = th.api_min_samples_for_ratio ?? 5;
  $("#th5xxConsec").value = th.http5xx_consecutive ?? 3;
  $("#th5xxRatio").value = th.http5xx_max_ratio_pct ?? 1;
  $("#thIsolateAuth").checked = th.isolate_auth_quota !== false;
  renderSecretsTable(ov.secrets || []);
}

const SECRET_CAT_META = {
  probe: ["探针凭据", "primary"],
  notify: ["通知通道", "warn"],
  image: ["L3 图床", "purple"],
  llm: ["AI 摘要", "ok"],
  custom: ["自定义", "muted"],
};

function openSecretModal(varName, hint) {
  const locked = Boolean(varName);
  $("#secModalTitle").textContent = locked ? `配置密钥 · ${varName}` : "添加自定义项目密钥（只写不回显）";
  $("#secName").value = varName || "";
  $("#secName").disabled = locked;
  $("#secHint").textContent = hint || "保存后可在监控器配置 JSON 中通过 {{ENV:变量名}} 引用，立即热生效";
  $("#secValue").value = "";
  $("#secValue").type = "password";
  $("#secToggleVis").textContent = "显示";
  openModal("secretModal");
  setTimeout(() => (locked ? $("#secValue") : $("#secName")).focus(), 40);
}

function renderSecretsTable(secrets) {
  const tbody = $("#secretsTable tbody");
  if (!tbody) return;
  tbody.textContent = "";
  const pid = STATE.currentPid;
  for (const s of secrets) {
    const [cLabel, cCls] = SECRET_CAT_META[s.category] || [s.category, "muted"];
    let stPill;
    if (s.source === "vault") stPill = el("span", {className: "pill ok", textContent: "已配置 · 前端密钥库"});
    else if (s.source === "env") stPill = el("span", {className: "pill primary", textContent: "已配置 · 系统环境变量"});
    else stPill = el("span", {className: "pill muted", textContent: "未配置"});

    const btnSet = el("button", {className: "btn sm" + (s.configured ? "" : " primary"), textContent: s.configured ? "更新" : "设置"});
    btnSet.onclick = () => openSecretModal(s.name, s.hint);

    const ops = el("td", {style: {whiteSpace: "nowrap"}}, btnSet);
    if (s.in_vault) {
      const btnClr = el("button", {className: "btn sm ghost", textContent: "清除"});
      btnClr.onclick = async () => {
        if (!confirm(`确定从本机密钥库清除「${s.name}」？（若系统环境变量中仍存在同名变量将自动回退）`)) return;
        const [st, j] = await call("DELETE", `/api/projects/${pid}/secrets/${s.name}`);
        if (st === 200) { toast(true, `已清除密钥 ${s.name}`); loadAll(); }
        else toast(false, (j.errors || []).join("\\n"));
      };
      ops.append(" ", btnClr);
    }

    tbody.append(el("tr", {},
      el("td", {}, el("span", {className: "pill " + cCls, textContent: cLabel})),
      el("td", {},
        el("div", {className: "mono", style: {fontWeight: "600"}, textContent: s.name}),
        el("div", {style: {fontSize: "11.5px", color: "var(--text-muted)"}, textContent: `${s.label} · ${s.hint || ""}`})
      ),
      el("td", {}, stPill),
      el("td", {className: "mono", style: {color: "var(--text-muted)"}, textContent: s.masked || "--"}),
      ops
    ));
  }
}

function renderMonitorsTable() {
  const ov = STATE.projOverview;
  if (!ov) return;
  const p = ov.project;
  const latest = ov.latest || {};
  const estById = {}; for (const it of (p.estimate.items || [])) estById[it.id] = it;
  $("#monTitle").textContent = `${p.name} · 监控器管理（共 ${p.checks.length} 项）`;

  const q = ($("#monSearch").value || "").trim().toLowerCase();
  const fType = $("#monType").value;
  const tbody = $("#monTable tbody"); tbody.textContent = "";

  for (const c of p.checks) {
    if (fType && c.type !== fType) continue;
    const url = (c.config && (c.config.url || c.config.target_url || c.config.index_url || (c.config.submit && c.config.submit.url))) || "";
    if (q) {
      const hay = `${c.id} ${c.name} ${c.group} ${url} ${c.notes || ""}`.toLowerCase();
      if (!hay.includes(q)) continue;
    }
    const [tLabel, tCls] = TYPE_META[c.type] || [c.type, "muted"];
    const est = estById[c.id] || {};
    const rec = latest[c.id];
    const sw = makeSwitch(c.enabled, async checked => {
      const copy = JSON.parse(JSON.stringify(c)); copy.enabled = checked;
      const [st, j] = await call("PUT", `/api/projects/${p.id}/checks/${c.id}`, copy);
      if (st === 200) { toast(true, `${c.name} 已${checked ? "启用" : "停用"}`); loadAll(); }
      else toast(false, (j.errors || []).join("\\n"));
    });

    let statusNode;
    if (!rec) statusNode = el("span", {className: "pill muted", textContent: "待采集"});
    else if (rec.outcome === "success") {
      const tls = rec.evidence && rec.evidence.tls_days_left != null ? ` · 证书 ${rec.evidence.tls_days_left}天` : "";
      statusNode = el("span", {className: "pill ok num", textContent: `成功 · ${rec.latency_ms ?? "--"}ms${tls}`});
    } else {
      const shot = rec.evidence && (rec.evidence.screenshot_url || rec.evidence.screenshot_file);
      const wrap = el("div", {style: {display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap"}},
        el("span", {className: "pill danger", textContent: `${rec.error_class || "失败"}`}),
        el("span", {className: "mono", style: {color: "var(--danger)"}, textContent: (rec.error || "").slice(0, 40)})
      );
      if (shot) {
        const vb = el("button", {className: "btn sm", textContent: "看截图"});
        vb.onclick = () => showScreenshotModal(
          `${c.name} · 异常现场截图`,
          rec.evidence.screenshot_file, rec.evidence.screenshot_url,
          [`错误：${rec.error || ""}`, ...(rec.evidence.console_errors || []).map(x => "Console: " + x)]
        );
        wrap.append(vb);
      }
      if (rec.error_class === "missing_env") {
        const mVar = (rec.error || "").match(/[A-Z][A-Z0-9_]{2,}/);
        const kb = el("button", {className: "btn sm primary", textContent: "配置密钥"});
        kb.onclick = () => {
          if (mVar) openSecretModal(mVar[0], `监控器「${c.name}」依赖此凭据，保存后即可重新试跑`);
          else switchView("settings");
        };
        wrap.append(kb);
      }
      statusNode = wrap;
    }

    const btnRun = el("button", {className: "btn sm", textContent: "试跑"});
    btnRun.onclick = () => runCheckOnce(p.id, c);
    const btnEdit = el("button", {className: "btn sm", textContent: "编辑"});
    btnEdit.onclick = () => openCheckModal(c);
    const btnDel = el("button", {className: "btn sm ghost", textContent: "删除"});
    btnDel.onclick = async () => {
      if (!confirm(`确定删除监控器「${c.name} (${c.id})」？`)) return;
      const [st, j] = await call("DELETE", `/api/projects/${p.id}/checks/${c.id}`);
      if (st === 200) { toast(true, "已删除监控器"); loadAll(); }
      else toast(false, (j.errors || []).join("\\n"));
    };

    tbody.append(el("tr", {className: c.enabled ? "" : "off"},
      el("td", {}, sw),
      el("td", {},
        el("div", {style: {fontWeight: "600"}, textContent: `${c.group} · ${c.name}`}),
        el("div", {className: "mono url-ellipsis", style: {color: "var(--text-muted)"},
                   title: `${c.id}${url ? " · " + url : ""}`,
                   textContent: `${c.id}${url ? " · " + url : ""}`})
      ),
      el("td", {}, el("span", {className: "pill " + tCls, textContent: tLabel})),
      el("td", {className: "num"},
        el("div", {textContent: `每 ${c.interval_s} 秒`}),
        el("div", {style: {fontSize: "11.5px", color: "var(--text-muted)"}, textContent: c.estimated_cost > 0 ? `单次 ${c.estimated_cost} · 日约 ${est.daily_cost || 0}` : "免费 (0 积分)"})
      ),
      el("td", {}, statusNode),
      el("td", {style: {whiteSpace: "nowrap"}}, btnRun, " ", btnEdit, " ", btnDel)
    ));
  }
}

async function runCheckOnce(pid, chk) {
  let confirmCost = false;
  if (chk.estimated_cost > 0) {
    if (!confirm(`「${chk.name}」为付费监控器，单次试跑预计消耗 ${chk.estimated_cost} 积分，确定立即执行一次？`)) return;
    confirmCost = true;
  }
  toast(true, `正在试跑「${chk.name}」...`);
  const [st, j] = await call("POST", `/api/projects/${pid}/checks/${chk.id}/test`, {confirm_cost: confirmCost});
  if (st !== 200) { toast(false, "试跑未执行：\\n" + (j.errors || []).join("\\n")); return; }
  const r = j.result, ev = j.evidence || {};
  $("#resModalTitle").textContent = `试跑结果 · ${chk.name}`;
  const body = $("#resModalBody"); body.textContent = "";
  body.append(
    el("div", {className: "pill " + (r.outcome === "success" ? "ok" : "danger"),
               textContent: `${r.outcome === "success" ? "✓ 通过" : "✕ 失败"} · 分类=${r.error_class || "--"} · 耗时=${r.latency_ms ?? "--"}ms`}),
    el("div", {className: "mono", textContent: `HTTP=${r.status ?? "--"} | biz_code=${r.biz_code ?? "--"} | task_id=${r.task_id || "--"} | 消耗=${r.estimated_cost || 0}`})
  );
  if (r.error) body.append(el("div", {style: {color: "var(--danger)", fontWeight: "600"}, textContent: "错误：" + r.error}));
  if (ev.tls_days_left != null) body.append(el("div", {className: "mono", textContent: `HTTPS 证书剩余有效天数：${ev.tls_days_left} 天`}));
  if (ev.proxy_node) body.append(el("div", {className: "mono", textContent: `代理节点：${ev.proxy_node}${ev.exit_country ? " · 出口地区=" + ev.exit_country : ""}${ev.exit_ip_masked ? " · 出口IP=" + ev.exit_ip_masked : ""}`}));
  if (ev.checked != null) body.append(el("div", {className: "mono", textContent: `全站巡检统计：已扫 ${ev.checked}/${ev.total_urls ?? ev.checked} 页 · 通过 ${ev.passed ?? 0} · 异常 ${ev.failed_count ?? 0}`}));
  if (ev.failed_samples && ev.failed_samples.length) {
    body.append(el("pre", {className: "mono", style: {background: "#fef2f2", color: "#991b1b", padding: "10px", borderRadius: "8px", overflow: "auto", maxHeight: "200px"},
      textContent: ev.failed_samples.map(x => `${x.status ?? "ERR"}  ${x.url}  (${x.error || ""})`).join("\\n")}));
  }
  if (ev.console_errors && ev.console_errors.length) body.append(el("div", {className: "mono", textContent: "Console Errors: " + ev.console_errors.join(" | ")}));
  if (ev.failed_assets && ev.failed_assets.length) body.append(el("div", {className: "mono", textContent: "失败静态资源: " + ev.failed_assets.map(a => `${a.status} ${a.url}`).join(" | ")}));
  if (r.response_head) body.append(el("pre", {className: "mono", style: {background: "#f8fafc", padding: "10px", borderRadius: "8px", overflow: "auto", maxHeight: "180px"}, textContent: r.response_head}));
  const src = ev.screenshot_url || (ev.screenshot_file ? ("/api/screenshots/" + ev.screenshot_file) : "");
  if (src) body.append(el("img", {className: "shot-img", src, alt: "异常现场截图"}));
  openModal("resModal");
  loadAll();
}

function openCheckModal(chk) {
  STATE.editingCheckId = chk ? chk.id : null;
  $("#chkModalTitle").textContent = chk ? `编辑监控器 · ${chk.name}` : "新建监控器";
  $("#cmId").value = chk ? chk.id : "";
  $("#cmId").disabled = Boolean(chk);
  $("#cmName").value = chk ? chk.name : "";
  $("#cmGroup").value = chk ? (chk.group || "默认分组") : "核心业务";
  $("#cmType").value = chk ? chk.type : "http_ping";
  $("#cmInterval").value = chk ? chk.interval_s : 120;
  $("#cmCost").value = chk ? chk.estimated_cost : 0;
  $("#cmSlow").value = chk ? (chk.slow_ms || 0) : 5000;
  $("#cmNotes").value = chk ? (chk.notes || "") : "";
  $("#cmConfig").value = JSON.stringify(chk ? chk.config : CHECK_TEMPLATES.http_ping, null, 2);
  openModal("chkModal");
}

$("#cmType").onchange = () => {
  if (!STATE.editingCheckId) {
    const t = $("#cmType").value;
    $("#cmConfig").value = JSON.stringify(CHECK_TEMPLATES[t] || {}, null, 2);
    $("#cmInterval").value = t === "http_ping" ? 120 : (t === "api_request" ? 900 : 3600);
  }
};

$("#btnNewProject").onclick = () => {
  $("#pmId").value = ""; $("#pmName").value = ""; $("#pmDesc").value = "";
  $("#pmBudget").value = 0; $("#pmPrefix").value = "PROJ_ALERT_";
  openModal("projModal");
};
$("#btnNewCheck").onclick = () => openCheckModal(null);
$("#btnAddCustomSecret").onclick = () => openSecretModal("", "");
$("#btnTestNotify").onclick = async () => {
  const p = STATE.projOverview && STATE.projOverview.project;
  if (!p) return;
  if (!confirm(`确定向「${p.name}」当前配置的钉钉 / Webhook 群发送一条测试通知卡片？`)) return;
  toast(true, "正在发送测试推送...");
  const [st, j] = await call("POST", `/api/projects/${p.id}/notify/test`, {});
  $("#resModalTitle").textContent = `通知通道连通性测试 · ${p.name}`;
  const body = $("#resModalBody"); body.textContent = "";
  body.append(
    el("div", {className: "pill " + (j.ok ? "ok" : "danger"),
               textContent: `${j.ok ? "✓ 发送成功" : "✕ 发送未成功"} · 通道=${j.channel || "--"} · 状态=${j.status || st}`}),
    el("pre", {className: "mono", style: {background: "#f8fafc", padding: "10px", borderRadius: "8px", overflow: "auto"},
               textContent: j.detail || (j.errors || []).join("\\n") || "--"})
  );
  openModal("resModal");
};
$("#secToggleVis").onclick = () => {
  const inp = $("#secValue");
  const show = inp.type === "password";
  inp.type = show ? "text" : "password";
  $("#secToggleVis").textContent = show ? "隐藏" : "显示";
};
$("#secSave").onclick = async () => {
  const pid = STATE.currentPid;
  const name = $("#secName").value.trim().toUpperCase();
  const value = $("#secValue").value.trim();
  const [st, j] = await call("PUT", `/api/projects/${pid}/secrets`, {name, value});
  if (st === 200) {
    $("#secValue").value = "";
    closeModal("secretModal");
    toast(true, `密钥 ${name} 已写入本机密钥库并立即生效（不回显明文）`);
    loadAll();
  } else toast(false, "保存失败：\\n" + (j.errors || []).join("\\n"));
};

$("#pmSave").onclick = async () => {
  const payload = {
    id: $("#pmId").value.trim(),
    name: $("#pmName").value.trim(),
    description: $("#pmDesc").value.trim(),
    daily_budget_points: Number($("#pmBudget").value || 0),
    notify_env_prefix: $("#pmPrefix").value.trim(),
  };
  const [st, j] = await call("POST", "/api/projects", payload);
  if (st === 201) {
    STATE.currentPid = j.project.id;
    closeModal("projModal");
    toast(true, `已创建项目「${j.project.name}」`);
    loadAll();
  } else toast(false, "创建失败：\\n" + (j.errors || []).join("\\n"));
};

$("#btnSaveProjSettings").onclick = async () => {
  const pid = STATE.currentPid;
  const payload = {
    name: $("#setName").value.trim(),
    description: $("#setDesc").value.trim(),
    daily_budget_points: Number($("#setBudget").value || 0),
    notify_env_prefix: $("#setPrefix").value.trim(),
    thresholds: {
      consecutive_failures: Number($("#thConsec").value),
      browser_consecutive_failures: Number($("#thBrowserConsec").value),
      resolve_after_ok: Number($("#thResolveOk").value),
      api_window_s: Number($("#thApiWin").value),
      api_min_success_rate_pct: Number($("#thApiRate").value),
      api_min_samples_for_ratio: Number($("#thMinSamples").value),
      http5xx_consecutive: Number($("#th5xxConsec").value),
      http5xx_max_ratio_pct: Number($("#th5xxRatio").value),
      isolate_auth_quota: $("#thIsolateAuth").checked,
    },
  };
  const [st, j] = await call("PUT", `/api/projects/${pid}`, payload);
  if (st === 200) { toast(true, "项目预算与告警阈值已保存（热加载生效）"); loadAll(); }
  else toast(false, "保存被拒绝：\\n" + (j.errors || []).join("\\n"));
};

$("#btnDelCurrentProj").onclick = async () => {
  const p = STATE.projOverview && STATE.projOverview.project;
  if (!p || !confirm(`确定删除项目「${p.name} (${p.id})」？`)) return;
  const [st, j] = await call("DELETE", `/api/projects/${p.id}`);
  if (st === 200) { STATE.currentPid = "dataify"; toast(true, "项目已删除"); loadAll(); }
  else toast(false, (j.errors || []).join("\\n"));
};

$("#cmSave").onclick = async () => {
  let cfg;
  try { cfg = JSON.parse($("#cmConfig").value); }
  catch (e) { toast(false, "探针配置不是合法 JSON：" + e.message); return; }
  const payload = {
    id: $("#cmId").value.trim(),
    name: $("#cmName").value.trim(),
    group: $("#cmGroup").value.trim() || "默认分组",
    type: $("#cmType").value,
    enabled: true,
    interval_s: Number($("#cmInterval").value || 120),
    estimated_cost: Number($("#cmCost").value || 0),
    slow_ms: Number($("#cmSlow").value || 0),
    notes: $("#cmNotes").value.trim(),
    config: cfg,
  };
  const pid = STATE.currentPid;
  const [st, j] = STATE.editingCheckId
    ? await call("PUT", `/api/projects/${pid}/checks/${STATE.editingCheckId}`, payload)
    : await call("POST", `/api/projects/${pid}/checks`, payload);
  if (st === 200 || st === 201) {
    closeModal("chkModal");
    toast(true, "监控器已保存（watch-projects 自动热加载）");
    loadAll();
  } else toast(false, "校验未通过，未落盘：\\n" + (j.errors || []).join("\\n"));
};

function buildOutboxTable(rows) {
  if (!rows || !rows.length) {
    return el("div", {style: {padding: "16px", color: "var(--text-muted)"}, textContent: "暂无告警投递记录"});
  }
  const tbl = el("table", {},
    el("thead", {}, el("tr", {}, ...["时间", "事件", "检查项", "触发规则", "投递状态", "现场证据"].map(h => el("th", {textContent: h})))),
    el("tbody")
  );
  const tb = tbl.querySelector("tbody");
  for (const r of rows) {
    const evCls = r.event === "firing" ? "danger" : "ok";
    const stCls = r.status === "sent" ? "ok"
      : (r.status === "send_failed" ? "danger"
      : (r.status === "dry_run_previewed" ? "purple" : "warn"));
    const stText = r.status === "sent" && r.channel ? `sent (${r.channel})` : r.status;
    const evCell = el("td");
    if (r.screenshot_url || r.screenshot_file) {
      const b = el("button", {className: "btn sm", textContent: "查看截图"});
      b.onclick = () => showScreenshotModal(`告警现场 · ${r.check_id}`, r.screenshot_file, r.screenshot_url, r.errors || []);
      evCell.append(b);
    } else if (r.delivery_error) {
      evCell.append(el("span", {className: "mono", style: {color: "var(--danger)"}, textContent: r.delivery_error.slice(0, 80)}));
    } else if (r.task_ids && r.task_ids.length) {
      evCell.append(el("code", {textContent: "task:" + r.task_ids[0]}));
    } else {
      evCell.textContent = "--";
    }
    tb.append(el("tr", {},
      el("td", {className: "num", textContent: fmtTime(r.created_at)}),
      el("td", {}, el("span", {className: "pill " + evCls, textContent: r.event})),
      el("td", {className: "mono", textContent: r.check_id}),
      el("td", {className: "mono", textContent: r.rule}),
      el("td", {}, el("span", {className: "pill " + stCls, textContent: stText})),
      evCell
    ));
  }
  return tbl;
}

function renderAlerts() {
  const al = STATE.projOverview && STATE.projOverview.alerts;
  if (!al) return;
  const actBox = $("#activeAlertsBox"); actBox.textContent = "";
  const entries = Object.entries(al.active || {});
  if (!entries.length) {
    actBox.append(el("div", {className: "pill ok", textContent: "✓ 当前无 Firing 告警"}));
  } else {
    for (const [cid, rules] of entries) {
      actBox.append(el("div", {style: {display: "flex", alignItems: "center", gap: "10px", marginBottom: "8px"}},
        el("span", {className: "pill danger", textContent: "FIRING"}),
        el("code", {textContent: cid}),
        el("span", {style: {color: "var(--text-muted)"}, textContent: rules.join(" / ")})
      ));
    }
  }
  const obBox = $("#outboxTableBox"); obBox.textContent = "";
  obBox.append(buildOutboxTable(al.recent));
}

function renderScheduler() {
  const s = STATE.scheduler || {running: false, cycle_count: 0, enable_paid: false, enable_browser: false, total_daily_cost: 0, paid_check_count: 0};
  const pill = $("#schedPill"), btn = $("#btnSchedAction"), foot = $("#schedFoot");
  if (!pill || !btn) return;
  pill.textContent = "";
  if (s.running) {
    const mode = s.enable_paid ? "含付费" : "免费模式";
    const l3 = s.enable_browser ? " + L3" : "";
    const dry = s.dry_run_notify ? " · 干跑不推送" : "";
    const cyc = s.cycle_count > 0 ? ` · 第 ${s.cycle_count} 轮` : " · 首轮中";
    pill.className = "pill " + (s.dry_run_notify ? "purple" : (s.enable_paid ? "warn" : "ok")) + " num";
    pill.append(el("span", {className: "dot"}), `定时巡检运行中（${mode}${l3}${dry}${cyc}）`);
    btn.className = "btn sm danger";
    btn.textContent = s.stopping ? "停止中..." : "■ 停止定时巡检";
    btn.disabled = Boolean(s.stopping);
    if (foot) foot.textContent = `定时巡检：运行中（${mode}${dry}${cyc}）`;
    if (!_schedPollTimer) {
      _schedPollTimer = setInterval(() => {
        if (!document.hidden && !$(".modal-mask.show")) loadAll();
      }, 10000);
    }
  } else {
    pill.className = "pill muted num";
    pill.append(el("span", {className: "dot"}), s.last_error ? "定时巡检：异常停止" : "定时巡检：未启动");
    btn.className = "btn sm primary";
    btn.textContent = "▶ 启动定时巡检";
    btn.disabled = false;
    if (foot) foot.textContent = s.last_error ? ("定时巡检异常：" + s.last_error.slice(0, 28)) : "定时巡检：未启动";
    if (_schedPollTimer) { clearInterval(_schedPollTimer); _schedPollTimer = null; }
  }
}

$("#btnSchedAction").onclick = async () => {
  const s = STATE.scheduler || {};
  if (s.running) {
    const [st, j] = await call("POST", "/api/scheduler/stop", {});
    if (st === 200) {
      STATE.scheduler = j.scheduler;
      renderScheduler();
      toast(true, "后台定时巡检已停止");
    } else toast(false, (j.errors || []).join("\\n"));
    return;
  }
  $("#smBaseHint").textContent = `已启用 L1 探活 ${s.l1_check_count ?? 0} 项（含 HTTPS 证书监控）+ 免费 L2 接口 ${s.free_l2_check_count ?? 0} 项，启动后自动按各自周期持续巡检`;
  $("#smBrowser").checked = Boolean(STATE.playwrightAvailable);
  $("#smBrowser").disabled = !STATE.playwrightAvailable;
  $("#smPwHint").textContent = STATE.playwrightAvailable
    ? `Playwright 已就绪（共 ${s.l3_check_count ?? 0} 项）：检测白屏、JS 报错与静态资源 4xx/5xx，失败留存现场 PNG`
    : "当前环境未安装 Playwright，无法启用 L3 浏览器巡检";
  $("#smPaid").checked = false;
  $("#smPaidHint").textContent = s.paid_check_count > 0
    ? `当前所有已启用项目中含 ${s.paid_check_count} 条付费监控项，预计合计日耗 ${s.total_daily_cost} 积分（仍受各项目日上限熔断保护）`
    : "当前已启用项目中暂无付费监控项（全免费）";
  $("#smDryNotify").checked = false;
  $("#smTick").value = s.tick_seconds || 15;
  openModal("schedModal");
};

$("#smStartConfirm").onclick = async () => {
  const s = STATE.scheduler || {};
  const enablePaid = $("#smPaid").checked;
  const enableBrowser = $("#smBrowser").checked && STATE.playwrightAvailable;
  const dryNotify = $("#smDryNotify").checked;
  const tickS = Math.max(5, Number($("#smTick").value || 15));
  let confirmPaid = false;
  if (enablePaid && (s.total_daily_cost || 0) > 0) {
    if (!confirm(`确定开启含付费监控项的定时巡检？\\n当前预计合计日耗约 ${s.total_daily_cost} 积分（受各项目每日上限熔断保护）。`)) return;
    confirmPaid = true;
  }
  const [st, j] = await call("POST", "/api/scheduler/start", {
    enable_paid: enablePaid,
    enable_browser: enableBrowser,
    dry_run_notify: dryNotify,
    tick_seconds: tickS,
    confirm_paid: confirmPaid,
  });
  if (st === 200) {
    STATE.scheduler = j.scheduler;
    closeModal("schedModal");
    renderScheduler();
    toast(true, `后台定时巡检已启动（${enablePaid ? "含付费模式" : "免费模式"}），页面每 10 秒自动刷新`);
    setTimeout(loadAll, 2000);
  } else toast(false, "启动失败：\\n" + (j.errors || []).join("\\n"));
};

async function loadProjectData() {
  const [st, j] = await call("GET", `/api/projects/${STATE.currentPid}/overview`);
  if (st === 200) {
    STATE.projOverview = j;
    renderProjectOverview();
    renderMonitorsTable();
    renderProjectSettings();
    renderAlerts();
  }
}

async function loadAll() {
  const [st, j] = await call("GET", "/api/projects");
  if (st === 200) {
    STATE.projects = j.projects || [];
    STATE.playwrightAvailable = Boolean(j.playwright_available);
    if (j.scheduler) STATE.scheduler = j.scheduler;
    renderScheduler();
    renderProjectSelector();
    await loadProjectData();
  }
  $("#lastSync").textContent = "已同步 " + new Date().toLocaleTimeString();
}

$("#projSelect").onchange = () => { STATE.currentPid = $("#projSelect").value; loadProjectData(); };
$("#btnRefresh").onclick = loadAll;
$("#monSearch").oninput = renderMonitorsTable;
$("#monType").onchange = renderMonitorsTable;

loadAll();
</script>
</body>
</html>
"""
