"""本机内部配置前端：标准库 http.server + 一页 HTML。

- 只绑回环地址；部署位置与访问入口、访问控制（谁能开 / 谁能改）均未拍，本刀不定，
  这里不做登录、账号、权限模型。
- 读写与 CLI 同一份覆盖文件（config.load / config.update），非法改配整份拒绝、不落盘。
- 只读展示与当前目录相关的告警状态（alert_state.json）和 outbox 最近 firing / resolved；
  不做账本浏览、趋势、历史分析。
- 两条浏览器侧防护（不是访问控制）：Host 头必须是回环名，防 DNS rebinding；
  POST 必须 Content-Type: application/json，跨站页面无法不经预检直接提交。
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config as cfgmod
from .catalog import CATALOG
from .evaluator import DEFAULTS

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
MAX_BODY = 64 * 1024
RECENT_LIMIT = 20
NOTICE = "内部自用，仅本机。部署位置与访问入口、访问控制仍未拍，本刀不定。告知通道未接线（outbox: unsent_no_channel）。"


def config_view(cfg: cfgmod.Config) -> dict:
    builtin = {c.id: c for c in CATALOG}
    eff = asdict(cfg.thresholds)
    return {
        "config_path": cfg.path,
        "updated_at": cfg.overrides.get("updated_at"),
        "notice": NOTICE,
        "thresholds": [{"key": k, "label": cfgmod.THRESHOLD_LABELS[k],
                        "default": getattr(DEFAULTS, k), "effective": eff[k]}
                       for k in cfgmod.THRESHOLD_SPEC],
        "checks": [{
            "id": c.id, "kind": c.kind, "line": c.line, "name": c.name, "live": c.live,
            "method": c.method, "url": c.url, "builtin_url": builtin[c.id].url,
            "notes": c.notes, "builtin_notes": builtin[c.id].notes,
            "enabled": c.id not in cfg.disabled, "url_adjustable": cfgmod.url_adjustable(c),
        } for c in cfg.checks],
        "counts": {"registered": len(cfg.checks), "disabled": len(cfg.disabled),
                   "active": len(cfg.active)},
    }


def recent_alerts(outbox_path: str, state_path: str, ids: set[str],
                  limit: int = RECENT_LIMIT) -> dict:
    """只读：当前 firing（alert_state.json）与 outbox 最近 firing / resolved。不建库、不写。"""
    active = {}
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            active = {k: v for k, v in json.load(f).items() if k in ids and v}
    rows = []
    if os.path.exists(outbox_path):
        db = sqlite3.connect(f"file:{outbox_path}?mode=ro", uri=True)
        try:
            cur = db.execute("SELECT id, created_at, check_id, rule, event, status FROM outbox"
                             " ORDER BY id DESC")
            for r in cur:
                if r[2] in ids:
                    rows.append(dict(zip(("id", "created_at", "check_id", "rule", "event",
                                          "status"), r)))
                    if len(rows) >= limit:
                        break
        except sqlite3.OperationalError:
            rows = []
        finally:
            db.close()
    return {"active": active, "recent": rows}


def _host_ok(host_header: str | None) -> bool:
    if not host_header:
        return False
    h = host_header.strip()
    if h.startswith("["):
        h = h[1:h.find("]")] if "]" in h else h
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    return h.lower() in LOOPBACK


def make_server(host: str, port: int, config_path: str, outbox_path: str,
                state_path: str) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError(f"只允许绑回环地址 {sorted(LOOPBACK)}；部署位置与访问入口未拍，本刀不定")
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "DataifyMonitorUI/0.1"

        def log_message(self, fmt, *args):  # 安静一点，只记到 stderr
            sys.stderr.write("ui %s - %s\n" % (self.address_string(), fmt % args))

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _guard(self) -> bool:
            if not _host_ok(self.headers.get("Host")):
                self._json(403, {"ok": False, "errors": ["Host 头不是回环地址，拒绝"]})
                return False
            return True

        def _load(self):
            try:
                return cfgmod.load(config_path), None
            except cfgmod.ConfigError as e:
                return None, e.errors

        def do_GET(self):
            if not self._guard():
                return
            path = self.path.split("?", 1)[0]
            if path == "/":
                return self._send(200, PAGE_HTML.encode("utf-8"), "text/html; charset=utf-8")
            cfg, errs = self._load()
            if errs:
                return self._json(500, {"ok": False, "errors": errs})
            if path == "/api/config":
                return self._json(200, {"ok": True, **config_view(cfg)})
            if path == "/api/alerts":
                ids = {c.id for c in cfg.checks}
                return self._json(200, {"ok": True,
                                        **recent_alerts(outbox_path, state_path, ids)})
            self._json(404, {"ok": False, "errors": ["not found"]})

        def do_POST(self):
            if not self._guard():
                return
            if self.path.split("?", 1)[0] != "/api/config":
                return self._json(404, {"ok": False, "errors": ["not found"]})
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return self._json(415, {"ok": False, "errors": ["只接受 application/json"]})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > MAX_BODY:
                return self._json(413, {"ok": False, "errors": ["请求体过大或长度非法"]})
            try:
                patch = json.loads(self.rfile.read(n).decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as e:
                return self._json(400, {"ok": False, "errors": [f"不是合法 JSON：{e}"]})
            with lock:
                try:
                    cfg = cfgmod.update(patch, config_path)
                except cfgmod.ConfigError as e:
                    return self._json(400, {"ok": False, "rejected": True, "errors": e.errors})
            self._json(200, {"ok": True, **config_view(cfg)})

    return ThreadingHTTPServer((host, port), Handler)


def serve(host: str, port: int, config_path: str, outbox_path: str, state_path: str) -> int:
    try:
        srv = make_server(host, port, config_path, outbox_path, state_path)
    except (ValueError, OSError) as e:
        print(f"ui 启动失败：{e}", file=sys.stderr)
        return 2
    h, p = srv.server_address[:2]
    print(f"配置前端：http://{'[' + h + ']' if ':' in h else h}:{p}/  （Ctrl-C 退出）")
    print(f"覆盖文件：{config_path}")
    print(NOTICE)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


PAGE_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Dataify 先自用监控 · 配置（内部）</title>
<style>
body{font:13px/1.4 system-ui,sans-serif;margin:16px;color:#222}
table{border-collapse:collapse;margin:6px 0}td,th{border:1px solid #ccc;padding:2px 5px;text-align:left;vertical-align:top}
th{background:#f3f3f3}tr.off td{color:#999;background:#fafafa}input.u{width:30em}input.n{width:18em}
input.t{width:7em}#msg{white-space:pre-wrap;padding:6px 8px;margin:8px 0;display:none}
.ok{background:#e3f6e3;display:block!important}.err{background:#fde2e2;display:block!important}
.note{color:#555}code{background:#f3f3f3;padding:0 3px}
</style></head><body>
<h1>Dataify 先自用监控 · 配置</h1>
<p class="note" id="notice">__NOTICE__</p>
<p class="note">覆盖文件 <code id="path"></code>（最近写入 <span id="upd"></span>）。CLI 的
<code>catalog / probe / evaluate / loop</code> 读同一份；不启本页也照常生效。</p>
<div id="msg"></div>

<h2>阈值（只有一套默认，不按线分别定数）</h2>
<table id="th"><tr><th>项</th><th>已拍默认</th><th>当前生效</th><th>调整为</th></tr></table>
<button id="saveTh">保存阈值</button> <button id="resetTh">全部恢复已拍默认</button>
<p class="note">成功率与 5xx 占比只用于接口类，不套到页面类；页面类只看连续失败。没有响应时间 / 额度阈值。
无凭证可达性记录（mode=reachability）不进入业务成功率与 5xx 判定。</p>

<h2>目录（<span id="cnt"></span>）</h2>
<p class="note">只能启停已登记项、在该项已确认 Host 内调整 URL、改备注。不能新增 / 删除项，
不能改 id / kind / line，不能改 live 方式；写操作、未确认 Host、无 URL 的项不可 live。</p>
<table id="cat"><tr><th>启用</th><th>id</th><th>kind</th><th>line</th><th>名称</th><th>live</th>
<th>URL</th><th>备注</th><th></th></tr></table>

<h2>与当前目录相关的告警（只读，点到为止）</h2>
<div id="alerts"></div>

<script>
"use strict";
const $ = s => document.querySelector(s);
function el(tag, props, ...kids) {
  const e = document.createElement(tag); Object.assign(e, props || {});
  for (const k of kids) e.append(k); return e;
}
function msg(ok, text) { const m = $("#msg"); m.className = ok ? "ok" : "err"; m.textContent = text; }
async function call(method, path, body) {
  const r = await fetch(path, {method, headers: {"Content-Type": "application/json"},
                               body: body === undefined ? undefined : JSON.stringify(body)});
  return [r.ok, await r.json()];
}
async function post(patch) {
  const [ok, j] = await call("POST", "/api/config", patch);
  if (ok) { msg(true, "已保存，已写入有效配置。"); render(j); loadAlerts(); }
  else msg(false, "被拒绝，未写入有效配置：\\n" + (j.errors || []).join("\\n"));
}
function td(...kids) { return el("td", {}, ...kids); }
function clear(t) { while (t.rows.length > 1) t.deleteRow(1); }
function render(v) {
  $("#path").textContent = v.config_path;
  $("#upd").textContent = v.updated_at || "（未改过，全部为内置 / 已拍默认）";
  const th = $("#th"); clear(th);
  for (const t of v.thresholds) {
    const inp = el("input", {className: "t", type: "number", step: "any", value: t.effective});
    inp.dataset.key = t.key;
    th.append(el("tr", {}, td(t.label + " (" + t.key + ")"), td(String(t.default)),
                 td(String(t.effective)), td(inp)));
  }
  $("#cnt").textContent = "已登记 " + v.counts.registered + "，停用 " + v.counts.disabled +
                          "，参与探测与判定 " + v.counts.active;
  const cat = $("#cat"); clear(cat);
  for (const c of v.checks) {
    const cb = el("input", {type: "checkbox", checked: c.enabled});
    cb.onchange = () => post({catalog: {[c.id]: {enabled: cb.checked}}});
    const u = el("input", {className: "u", value: c.url || "", disabled: !c.url_adjustable,
                           title: c.url_adjustable ? "内置：" + c.builtin_url : "不可调整（无 URL / Host 未确认）"});
    const n = el("input", {className: "n", value: c.notes || ""});
    const save = el("button", {textContent: "保存"});
    save.onclick = () => {
      const e = {notes: n.value}; if (c.url_adjustable) e.url = u.value;
      post({catalog: {[c.id]: e}});
    };
    const reset = el("button", {textContent: "恢复内置"});
    reset.onclick = () => post({catalog: {[c.id]: {enabled: null, url: null, notes: null}}});
    cat.append(el("tr", {className: c.enabled ? "" : "off"}, td(cb), td(c.id), td(c.kind),
                  td(c.line), td(c.name), td(c.live + (c.live === "none" ? "（禁止 live）" : "")),
                  td(u), td(n), td(save, " ", reset)));
  }
}
async function loadAlerts() {
  const [ok, j] = await call("GET", "/api/alerts");
  const box = $("#alerts"); box.textContent = "";
  if (!ok) { box.textContent = (j.errors || []).join("; "); return; }
  const act = Object.entries(j.active);
  box.append(el("p", {textContent: "当前 firing：" + (act.length ? act.map(([k, v]) => k + " → " + v.join(", ")).join("；") : "无")}));
  const t = el("table", {}, el("tr", {}, ...["时间", "事件", "检查项", "规则", "outbox 状态"].map(h => el("th", {textContent: h}))));
  for (const r of j.recent)
    t.append(el("tr", {}, td(new Date(r.created_at * 1000).toLocaleString()), td(r.event),
                td(r.check_id), td(r.rule), td(r.status)));
  box.append(el("p", {textContent: "outbox 最近 " + j.recent.length + " 条 firing / resolved："}), t);
}
async function load() {
  const [ok, j] = await call("GET", "/api/config");
  if (ok) render(j); else msg(false, "有效配置不合法：\\n" + (j.errors || []).join("\\n"));
  loadAlerts();
}
$("#saveTh").onclick = () => {
  const p = {};
  for (const i of document.querySelectorAll("#th input")) p[i.dataset.key] = i.value === "" ? NaN : Number(i.value);
  for (const k in p) if (Number.isNaN(p[k])) { msg(false, "被拒绝：" + k + " 不是数字"); return; }
  post({thresholds: p});
};
$("#resetTh").onclick = () => {
  const p = {}; for (const i of document.querySelectorAll("#th input")) p[i.dataset.key] = null;
  post({thresholds: p});
};
load();
</script>
</body></html>
""".replace("__NOTICE__", NOTICE)
