import { useState, type FormEvent } from "react";
import { Activity, KeyRound, Lock, ShieldCheck, X } from "lucide-react";
import { api } from "../api";
import type { AuthStatus, AuthUser } from "../types";

interface AuthGateProps {
  status: AuthStatus;
  onSuccess: (user: AuthUser) => void;
}

export function AuthGate({ status, onSuccess }: AuthGateProps) {
  const isBootstrap = status.needs_bootstrap;
  const [username, setUsername] = useState(isBootstrap ? "admin" : "");
  const [displayName, setDisplayName] = useState(isBootstrap ? "系统管理员" : "");
  const [password, setPassword] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setErr(null);
    if (isBootstrap && password !== confirmPwd) {
      setErr("两次输入的密码不一致");
      return;
    }
    setLoading(true);
    try {
      const res = isBootstrap
        ? await api.bootstrap(username, password, displayName)
        : await api.login(username, password);
      onSuccess(res.user);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "认证失败");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-900 via-slate-800 to-indigo-950 flex items-center justify-center p-4">
      <div className="w-full max-w-md bg-white rounded-2xl shadow-2xl border border-slate-200/80 overflow-hidden">
        <div className="px-7 pt-7 pb-5 border-b border-slate-100">
          <div className="flex items-center gap-2.5 text-indigo-600 mb-3">
            <div className="w-9 h-9 rounded-xl bg-indigo-600 text-white flex items-center justify-center shadow-sm">
              <Activity className="w-5 h-5" />
            </div>
            <div>
              <div className="text-base font-bold text-slate-900">Universal Health Monitor</div>
              <div className="text-xs text-slate-500">多项目合成监控与 AI 预警平台 v1.0</div>
            </div>
          </div>
          <h2 className="text-lg font-semibold text-slate-900 mt-2">
            {isBootstrap ? "首次初始化管理员账号" : "团队成员登录"}
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            {isBootstrap
              ? "系统尚未创建任何用户，请先设置首位管理员（admin）账号，登录后可为团队成员分配只读（viewer）账号。"
              : "请输入您的平台账号与密码，支持管理员（admin）与只读观察员（viewer）角色。"}
          </p>
        </div>

        <form onSubmit={handleSubmit} className="p-7 space-y-4">
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">用户名</label>
            <input
              type="text"
              required
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder="如 admin 或 zhangsan"
              className="w-full px-3.5 py-2.5 text-sm border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {isBootstrap && (
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">显示名称</label>
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="系统管理员"
                className="w-full px-3.5 py-2.5 text-sm border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
          )}

          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">
              密码{isBootstrap ? "（至少 8 位）" : ""}
            </label>
            <input
              type="password"
              required
              minLength={isBootstrap ? 8 : 1}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="请输入密码"
              className="w-full px-3.5 py-2.5 text-sm border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500"
            />
          </div>

          {isBootstrap && (
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1">确认密码</label>
              <input
                type="password"
                required
                minLength={8}
                value={confirmPwd}
                onChange={(e) => setConfirmPwd(e.target.value)}
                placeholder="再次输入密码"
                className="w-full px-3.5 py-2.5 text-sm border border-slate-300 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500"
              />
            </div>
          )}

          {err && (
            <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-700 text-xs">{err}</div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="w-full py-2.5 px-4 bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium rounded-xl shadow-sm transition disabled:opacity-60 flex items-center justify-center gap-2"
          >
            {isBootstrap ? <ShieldCheck className="w-4 h-4" /> : <Lock className="w-4 h-4" />}
            {loading ? "提交中…" : isBootstrap ? "创建管理员并进入控制台" : "登录控制台"}
          </button>
        </form>
      </div>
    </div>
  );
}

interface ChangePasswordModalProps {
  open: boolean;
  onClose: () => void;
}

export function ChangePasswordModal({ open, onClose }: ChangePasswordModalProps) {
  const [oldPwd, setOldPwd] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  if (!open) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setMsg(null);
    if (newPwd !== confirmPwd) {
      setMsg({ ok: false, text: "两次输入的新密码不一致" });
      return;
    }
    setSaving(true);
    try {
      await api.changePassword(oldPwd, newPwd);
      setMsg({ ok: true, text: "密码修改成功，当前登录态已自动刷新" });
      setOldPwd("");
      setNewPwd("");
      setConfirmPwd("");
      setTimeout(onClose, 900);
    } catch (ex) {
      setMsg({ ok: false, text: ex instanceof Error ? ex.message : "修改失败" });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 bg-slate-900/45 flex items-center justify-center p-4">
      <div className="bg-white rounded-2xl shadow-xl border border-slate-200 w-full max-w-md overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
          <div className="flex items-center gap-2 font-semibold text-slate-900 text-sm">
            <KeyRound className="w-4 h-4 text-indigo-600" />
            修改登录密码
          </div>
          <button onClick={onClose} className="p-1 text-slate-400 hover:text-slate-600">
            <X className="w-4 h-4" />
          </button>
        </div>
        <form onSubmit={handleSubmit} className="p-5 space-y-3.5 text-sm">
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">当前密码</label>
            <input
              type="password"
              required
              value={oldPwd}
              onChange={(e) => setOldPwd(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">新密码（至少 8 位）</label>
            <input
              type="password"
              required
              minLength={8}
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg"
            />
          </div>
          <div>
            <label className="block text-xs font-medium text-slate-700 mb-1">确认新密码</label>
            <input
              type="password"
              required
              minLength={8}
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              className="w-full px-3 py-2 border border-slate-300 rounded-lg"
            />
          </div>
          {msg && (
            <div
              className={`p-2.5 rounded-lg text-xs ${
                msg.ok ? "bg-emerald-50 text-emerald-800" : "bg-rose-50 text-rose-700"
              }`}
            >
              {msg.text}
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="px-3.5 py-2 text-xs font-medium text-slate-700 bg-white border border-slate-200 rounded-lg"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={saving}
              className="px-4 py-2 text-xs font-medium text-white bg-indigo-600 rounded-lg hover:bg-indigo-700 disabled:opacity-60"
            >
              {saving ? "保存中…" : "确认修改"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
