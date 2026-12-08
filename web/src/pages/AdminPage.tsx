import { useEffect, useState, type FormEvent } from "react";
import { Shield, Trash2, UserCheck, UserPlus, Users } from "lucide-react";
import { api } from "../api";
import type { AuditLogItem, AuthUser, TechnicalOwner } from "../types";
import { formatTime } from "../utils/format";

interface Props {
  currentUser: AuthUser | null;
}

export function AdminPage({ currentUser }: Props) {
  const [users, setUsers] = useState<AuthUser[]>([]);
  const [owners, setOwners] = useState<TechnicalOwner[]>([]);
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [logsTotal, setLogsTotal] = useState(0);
  const [actionFilter, setActionFilter] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [uname, setUname] = useState("");
  const [dname, setDname] = useState("");
  const [pwd, setPwd] = useState("");
  const [role, setRole] = useState<"admin" | "viewer">("viewer");
  const [creating, setCreating] = useState(false);

  // 技术负责人表单
  const [oid, setOid] = useState("");
  const [odname, setOdname] = useState("");
  const [odtUid, setOdtUid] = useState("");
  const [ophone, setOphone] = useState("");
  const [savingOwner, setSavingOwner] = useState(false);

  async function loadAll() {
    try {
      const [uRes, oRes, aRes] = await Promise.all([
        api.listUsers(),
        api.listOwners(),
        api.listAuditLogs({ limit: 80, action: actionFilter.trim() || undefined }),
      ]);
      setUsers(uRes.users);
      setOwners(oRes.owners);
      setLogs(aRes.items);
      setLogsTotal(aRes.total);
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : "加载管理数据失败" });
    }
  }

  async function handleSaveOwner(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    setSavingOwner(true);
    try {
      await api.upsertOwner({
        id: oid.trim(),
        display_name: odname.trim(),
        dingtalk_user_id: odtUid.trim(),
        phone_masked: ophone.trim(),
      });
      setOid("");
      setOdname("");
      setOdtUid("");
      setOphone("");
      setMsg({ ok: true, text: "技术负责人已保存，可在监控器中绑定并在故障时钉钉 @" });
      await loadAll();
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "保存负责人失败" });
    } finally {
      setSavingOwner(false);
    }
  }

  useEffect(() => {
    void loadAll();
  }, [actionFilter]);

  async function handleCreateUser(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    setCreating(true);
    try {
      await api.createUser({ username: uname.trim(), password: pwd, role, display_name: dname.trim() });
      setUname("");
      setDname("");
      setPwd("");
      setRole("viewer");
      setMsg({ ok: true, text: "新成员账号创建成功" });
      await loadAll();
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "创建失败" });
    } finally {
      setCreating(false);
    }
  }

  async function toggleRole(u: AuthUser) {
    const nextRole = u.role === "admin" ? "viewer" : "admin";
    try {
      await api.updateUser(u.username, { role: nextRole });
      setMsg({ ok: true, text: `已将 ${u.username} 角色调整为 ${nextRole}` });
      await loadAll();
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "修改失败" });
    }
  }

  async function toggleEnabled(u: AuthUser) {
    try {
      await api.updateUser(u.username, { enabled: !u.enabled });
      setMsg({ ok: true, text: `已${u.enabled ? "禁用" : "启用"}账号 ${u.username}` });
      await loadAll();
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "修改失败" });
    }
  }

  async function removeUser(u: AuthUser) {
    if (!confirm(`确认永久删除用户 ${u.username}？`)) return;
    try {
      await api.deleteUser(u.username);
      setMsg({ ok: true, text: `已删除用户 ${u.username}` });
      await loadAll();
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "删除失败" });
    }
  }

  return (
    <div className="space-y-6">
      {msg && (
        <div className={`p-3 rounded-xl text-xs border ${msg.ok ? "bg-emerald-50 border-emerald-200 text-emerald-800" : "bg-rose-50 border-rose-200 text-rose-700"}`}>
          {msg.text}
        </div>
      )}

      {/* 成员管理 */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Users className="w-4 h-4 text-indigo-600" />
            <h3 className="text-sm font-semibold text-slate-900">团队成员与权限（RBAC）</h3>
          </div>
          <span className="text-xs text-slate-500">admin 全权管理 · viewer 只读查看</span>
        </div>

        <form onSubmit={handleCreateUser} className="p-4 bg-slate-50/70 border-b border-slate-100 flex flex-wrap items-end gap-3 text-xs">
          <div>
            <label className="block text-slate-600 mb-1">用户名 *</label>
            <input
              type="text"
              required
              value={uname}
              onChange={(e) => setUname(e.target.value)}
              placeholder="如 wangwu"
              className="w-36 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">显示名称</label>
            <input
              type="text"
              value={dname}
              onChange={(e) => setDname(e.target.value)}
              placeholder="王五"
              className="w-32 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">初始密码（≥8位）*</label>
            <input
              type="password"
              required
              minLength={8}
              value={pwd}
              onChange={(e) => setPwd(e.target.value)}
              placeholder="至少 8 位"
              className="w-40 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">角色</label>
            <select
              value={role}
              onChange={(e) => setRole(e.target.value as "admin" | "viewer")}
              className="px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            >
              <option value="viewer">只读观察员（viewer）</option>
              <option value="admin">管理员（admin）</option>
            </select>
          </div>
          <button
            type="submit"
            disabled={creating}
            className="px-3.5 py-1.5 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg inline-flex items-center gap-1.5 disabled:opacity-50"
          >
            <UserPlus className="w-3.5 h-3.5" /> 添加成员
          </button>
        </form>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-100">
              <tr>
                <th className="text-left font-medium px-4 py-2.5">账号</th>
                <th className="text-left font-medium px-3 py-2.5">角色</th>
                <th className="text-left font-medium px-3 py-2.5">状态</th>
                <th className="text-left font-medium px-3 py-2.5">最近登录</th>
                <th className="text-right font-medium px-4 py-2.5">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {users.map((u) => {
                const isSelf = currentUser?.username === u.username;
                return (
                  <tr key={u.username} className="hover:bg-slate-50/70">
                    <td className="px-4 py-2.5">
                      <div className="font-medium text-slate-900">
                        {u.display_name} {isSelf && <span className="text-[10px] text-indigo-600">(当前)</span>}
                      </div>
                      <div className="font-mono text-[11px] text-slate-400">{u.username}</div>
                    </td>
                    <td className="px-3 py-2.5">
                      <span
                        className={`inline-flex px-2 py-0.5 rounded-full text-[11px] font-medium ${
                          u.role === "admin" ? "bg-indigo-50 text-indigo-700" : "bg-slate-100 text-slate-700"
                        }`}
                      >
                        {u.role}
                      </span>
                    </td>
                    <td className="px-3 py-2.5">
                      <span className={u.enabled ? "text-emerald-600 font-medium" : "text-rose-600"}>
                        {u.enabled ? "正常" : "已禁用"}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-slate-500">{formatTime(u.last_login_at)}</td>
                    <td className="px-4 py-2.5 text-right whitespace-nowrap space-x-1.5">
                      <button
                        onClick={() => toggleRole(u)}
                        className="px-2 py-1 text-[11px] border border-slate-200 rounded hover:bg-slate-100"
                      >
                        切换角色
                      </button>
                      <button
                        onClick={() => toggleEnabled(u)}
                        className="px-2 py-1 text-[11px] border border-slate-200 rounded hover:bg-slate-100"
                      >
                        {u.enabled ? "禁用" : "启用"}
                      </button>
                      {!isSelf && (
                        <button
                          onClick={() => removeUser(u)}
                          className="p-1 text-rose-500 hover:bg-rose-50 rounded align-middle"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
              {users.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-8 text-center text-slate-400">
                    当前尚未创建用户（本机免登录模式；可通过上方表单或启动时加 --auth-required 创建管理员）
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 技术负责人目录（钉钉 @ 提及） */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <UserCheck className="w-4 h-4 text-emerald-600" />
            <h3 className="text-sm font-semibold text-slate-900">技术负责人目录（钉钉 @ 提及 · 仅故障与重复提醒）</h3>
          </div>
          <span className="text-xs text-slate-500">恢复通知与测试消息绝不 @ 个人</span>
        </div>

        <form onSubmit={handleSaveOwner} className="p-4 bg-slate-50/70 border-b border-slate-100 flex flex-wrap items-end gap-3 text-xs">
          <div>
            <label className="block text-slate-600 mb-1">负责人 ID *</label>
            <input
              type="text"
              required
              value={oid}
              onChange={(e) => setOid(e.target.value)}
              placeholder="如 zhangsan"
              className="w-32 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg font-mono"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">姓名 *</label>
            <input
              type="text"
              required
              value={odname}
              onChange={(e) => setOdname(e.target.value)}
              placeholder="张三"
              className="w-28 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">钉钉 userId（用于 @）</label>
            <input
              type="text"
              value={odtUid}
              onChange={(e) => setOdtUid(e.target.value)}
              placeholder="钉钉 staffId / userId"
              className="w-48 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg font-mono"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">脱敏显示号（可选）</label>
            <input
              type="text"
              value={ophone}
              onChange={(e) => setOphone(e.target.value)}
              placeholder="138****5678"
              className="w-36 px-2.5 py-1.5 bg-white border border-slate-300 rounded-lg font-mono"
            />
          </div>
          <button
            type="submit"
            disabled={savingOwner}
            className="px-3.5 py-1.5 bg-emerald-600 hover:bg-emerald-700 text-white font-medium rounded-lg disabled:opacity-50"
          >
            保存负责人
          </button>
        </form>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-100">
              <tr>
                <th className="text-left font-medium px-4 py-2">负责人</th>
                <th className="text-left font-medium px-3 py-2">钉钉 userId</th>
                <th className="text-left font-medium px-3 py-2">脱敏号</th>
                <th className="text-right font-medium px-4 py-2">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {owners.map((o) => (
                <tr key={o.id} className="hover:bg-slate-50/70">
                  <td className="px-4 py-2 font-medium text-slate-900">
                    {o.display_name} <span className="font-mono text-[11px] text-slate-400">({o.id})</span>
                  </td>
                  <td className="px-3 py-2 font-mono text-indigo-700">{o.dingtalk_user_id || "—"}</td>
                  <td className="px-3 py-2 font-mono text-slate-500">{o.phone_masked || "—"}</td>
                  <td className="px-4 py-2 text-right">
                    <button
                      onClick={async () => {
                        if (!confirm(`删除负责人 ${o.display_name}？`)) return;
                        await api.deleteOwner(o.id);
                        await loadAll();
                      }}
                      className="p-1 text-rose-500 hover:bg-rose-50 rounded"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
              {owners.length === 0 && (
                <tr>
                  <td colSpan={4} className="py-6 text-center text-slate-400">
                    暂无技术负责人，可在上方添加并在监控器中绑定
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* 敏感操作审计日志 */}
      <div className="bg-white rounded-xl border border-slate-200/80 shadow-xs overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Shield className="w-4 h-4 text-emerald-600" />
            <h3 className="text-sm font-semibold text-slate-900">安全操作审计流水（共 {logsTotal} 条）</h3>
          </div>
          <input
            type="text"
            value={actionFilter}
            onChange={(e) => setActionFilter(e.target.value)}
            placeholder="按动作过滤，如 secret / scheduler / user…"
            className="w-60 px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg"
          />
        </div>
        <div className="overflow-x-auto max-h-[380px]">
          <table className="w-full text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-100 sticky top-0">
              <tr>
                <th className="text-left font-medium px-4 py-2">时间</th>
                <th className="text-left font-medium px-3 py-2">操作人</th>
                <th className="text-left font-medium px-3 py-2">动作</th>
                <th className="text-left font-medium px-3 py-2">目标</th>
                <th className="text-left font-medium px-4 py-2">脱敏详情</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {logs.map((l) => (
                <tr key={l.id} className="hover:bg-slate-50/70">
                  <td className="px-4 py-2 whitespace-nowrap font-mono text-slate-500">{formatTime(l.ts)}</td>
                  <td className="px-3 py-2 whitespace-nowrap font-medium text-slate-800">
                    {l.actor} <span className="text-[10px] text-slate-400">({l.role})</span>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap font-mono text-indigo-700">{l.action}</td>
                  <td className="px-3 py-2 whitespace-nowrap font-mono text-slate-600">{l.target || "—"}</td>
                  <td className="px-4 py-2 font-mono text-[11px] text-slate-500 max-w-md truncate">
                    {Object.keys(l.detail).length > 0 ? JSON.stringify(l.detail) : "—"}
                  </td>
                </tr>
              ))}
              {logs.length === 0 && (
                <tr>
                  <td colSpan={5} className="py-8 text-center text-slate-400">暂无审计日志</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
