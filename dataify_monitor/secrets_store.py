"""项目级密钥保险箱（Secrets Vault，Fernet 认证加密静态落盘，只写不回显）。

安全设计：
- 密钥与普通监控配置严格分库：单独落盘到 var/secrets.json（已被 .gitignore 忽略），
  严禁写入 projects.json、SQLite 账本或告警 Outbox；
- 静态加密（v2）：使用 cryptography.fernet.Fernet（AES-128-CBC + HMAC-SHA256 认证加密）
  加密所有密钥条目，磁盘文件不再出现任何明文密钥；
- 主密钥来源：优先读取环境变量 MONITOR_MASTER_KEY，未设置时自动在同目录生成 0600 权限
  的 .master_key 文件；
- 平滑迁移：读取旧版明文（version=1）var/secrets.json 时自动透明升级为加密格式（version=2），
  不丢失任何既有密钥；
- 前端与所有 GET 接口永远只返回变量名、状态、来源与脱敏尾号（如 ••••8f3a），绝不回显明文；
- 运行时按「前端密钥库优先（保存即热生效，免重启）→ 系统环境变量兜底」合并解析。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from typing import Any, Mapping
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken

from .jsonpath_lite import find_env_refs

VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.\-]{1,47}$")

DEFAULT_SECRETS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "var", "secrets.json",
)


class SecretStoreError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _normalize_fernet_key(raw: str | bytes) -> bytes:
    """将任意非空主密钥材料规范化为合法 32 字节 urlsafe-base64 Fernet Key。"""
    b = raw.encode("utf-8") if isinstance(raw, str) else bytes(raw)
    b = b.strip()
    if len(b) == 44:
        try:
            decoded = base64.urlsafe_b64decode(b)
            if len(decoded) == 32:
                return b
        except Exception:
            pass
    return base64.urlsafe_b64encode(hashlib.sha256(b).digest())


def _master_key_path(secrets_path: str) -> str:
    d = os.path.dirname(os.path.abspath(secrets_path))
    return os.path.join(d, ".master_key")


def _load_or_create_master_key(secrets_path: str, *, create: bool = True) -> tuple[bytes, str]:
    env_key = os.environ.get("MONITOR_MASTER_KEY", "").strip()
    if env_key:
        return _normalize_fernet_key(env_key), "env"

    kp = _master_key_path(secrets_path)
    if os.path.exists(kp):
        try:
            raw = open(kp, "rb").read().strip()
            if raw:
                return _normalize_fernet_key(raw), "file"
        except OSError:
            pass

    if not create:
        return b"", "none"

    os.makedirs(os.path.dirname(kp), exist_ok=True)
    new_key = Fernet.generate_key()
    fd, tmp = tempfile.mkstemp(prefix=".master_key.", dir=os.path.dirname(kp))
    try:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as f:
            f.write(new_key + b"\n")
        os.replace(tmp, kp)
        try:
            os.chmod(kp, 0o600)
        except OSError:
            pass
    except BaseException:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise
    return new_key, "file"


def vault_encryption_status(path: str | None = None) -> dict[str, Any]:
    """返回密钥库静态加密状态元数据（绝不含任何密钥内容）。"""
    p = path or DEFAULT_SECRETS_PATH
    env_set = bool(os.environ.get("MONITOR_MASTER_KEY", "").strip())
    kp = _master_key_path(p)
    key_source = "env" if env_set else ("file" if os.path.exists(kp) else "auto_on_write")
    file_version = 2
    encrypted = True
    error: str | None = None
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                doc = json.load(f)
            if isinstance(doc, dict):
                file_version = int(doc.get("version", 1) or 1)
                encrypted = bool(doc.get("encrypted") and doc.get("ciphertext"))
                if encrypted:
                    key, _ = _load_or_create_master_key(p, create=False)
                    if not key:
                        error = "缺少解密主密钥（MONITOR_MASTER_KEY 或 .master_key）"
                    else:
                        try:
                            Fernet(key).decrypt(str(doc["ciphertext"]).encode("ascii"))
                        except InvalidToken:
                            error = "主密钥与当前 secrets.json 不匹配，无法解密"
        except (OSError, ValueError) as exc:
            error = f"读取密钥库失败：{exc}"
    return {
        "encrypted": encrypted,
        "alg": "fernet-v1",
        "version": file_version,
        "key_source": key_source,
        "error": error,
    }


def mask_secret(value: str) -> str:
    """将密钥值脱敏为不可逆短尾号，URL 类保留协议与域名并隐藏路径/参数中的密钥。"""
    s = (value or "").strip()
    if not s:
        return ""
    if s.startswith(("http://", "https://")):
        u = urlsplit(s)
        tail = s[-4:] if len(s) >= 8 else ""
        host = u.netloc or ""
        return f"{u.scheme}://{host}/••••{tail}"
    if len(s) <= 6:
        return "••••••"
    return f"••••{s[-4:]}"


def _read_raw(path: str | None = None, *, migrate_plaintext: bool = True) -> dict[str, Any]:
    p = path or DEFAULT_SECRETS_PATH
    if not os.path.exists(p):
        return {"version": 2, "updated_at": None, "projects": {}}
    try:
        with open(p, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return {"version": 2, "updated_at": None, "projects": {}}
    if not isinstance(doc, dict):
        return {"version": 2, "updated_at": None, "projects": {}}

    # v2 加密格式
    if doc.get("encrypted") and isinstance(doc.get("ciphertext"), str):
        key, _ = _load_or_create_master_key(p, create=False)
        if not key:
            return {"version": 2, "updated_at": doc.get("updated_at"), "projects": {}}
        try:
            plain = Fernet(key).decrypt(doc["ciphertext"].encode("ascii"))
            inner = json.loads(plain.decode("utf-8"))
        except (InvalidToken, ValueError):
            return {"version": 2, "updated_at": doc.get("updated_at"), "projects": {}}
        projs = inner.get("projects") if isinstance(inner, dict) else {}
        if not isinstance(projs, dict):
            projs = {}
        return {
            "version": 2,
            "updated_at": doc.get("updated_at"),
            "projects": projs,
        }

    # v1 旧明文格式：读取并平滑原地加密迁移为 v2
    projs = doc.get("projects")
    if not isinstance(projs, dict):
        projs = {}
    parsed = {
        "version": 2,
        "updated_at": doc.get("updated_at"),
        "projects": projs,
    }
    if migrate_plaintext and projs:
        try:
            _write_raw(parsed, p)
        except OSError:
            pass
    return parsed


def _write_raw(doc: dict[str, Any], path: str | None = None) -> None:
    p = path or DEFAULT_SECRETS_PATH
    d = os.path.dirname(os.path.abspath(p))
    os.makedirs(d, exist_ok=True)
    key, _ = _load_or_create_master_key(p, create=True)
    updated_at = _now_iso()
    inner_bytes = json.dumps({"projects": doc.get("projects", {})}, ensure_ascii=False).encode("utf-8")
    token = Fernet(key).encrypt(inner_bytes).decode("ascii")
    envelope = {
        "version": 2,
        "encrypted": True,
        "alg": "fernet-v1",
        "updated_at": updated_at,
        "ciphertext": token,
    }
    fd, tmp = tempfile.mkstemp(prefix=".secrets.", dir=d)
    try:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(envelope, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    except BaseException:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass
        raise


def set_project_secret(project_id: str, name: str, value: str,
                       path: str | None = None) -> None:
    """写入或覆写指定项目的单个密钥变量（静态加密落盘）。"""
    errs: list[str] = []
    if not isinstance(project_id, str) or not PROJECT_ID_RE.match(project_id):
        errs.append("project_id 格式非法")
    if not isinstance(name, str) or not VAR_NAME_RE.match(name.strip()):
        errs.append("变量名必须是 2-64 位大写字母/数字/下划线（以字母开头，如 DATAIFY_CANARY_TOKEN）")
    if not isinstance(value, str) or not value.strip():
        errs.append("密钥值不能为空")
    elif len(value) > 8192:
        errs.append("密钥值过长（超过 8192 字符）")
    if errs:
        raise SecretStoreError(errs)

    key = name.strip()
    val = value.strip()
    doc = _read_raw(path, migrate_plaintext=False)
    pbox = doc["projects"].setdefault(project_id, {})
    if not isinstance(pbox, dict):
        pbox = {}
        doc["projects"][project_id] = pbox
    pbox[key] = {"value": val, "updated_at": _now_iso()}
    _write_raw(doc, path)


def delete_project_secret(project_id: str, name: str,
                          path: str | None = None) -> bool:
    """删除指定项目的某个密钥变量，存在并删除返回 True。"""
    key = (name or "").strip()
    if not key or not VAR_NAME_RE.match(key):
        raise SecretStoreError(["变量名格式非法"])
    doc = _read_raw(path, migrate_plaintext=False)
    pbox = doc["projects"].get(project_id)
    if not isinstance(pbox, dict) or key not in pbox:
        return False
    del pbox[key]
    if not pbox:
        doc["projects"].pop(project_id, None)
    _write_raw(doc, path)
    return True


def purge_project_secrets(project_id: str, path: str | None = None) -> None:
    """删除项目时清理其关联的所有密钥。"""
    doc = _read_raw(path, migrate_plaintext=False)
    if project_id in doc["projects"]:
        del doc["projects"][project_id]
        _write_raw(doc, path)


def resolve_env_for_project(project_id: str, path: str | None = None,
                            *, base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """合并系统环境变量与该项目前端密钥库（前端密钥库优先，保存即热生效）。"""
    env = dict(os.environ if base_env is None else base_env)
    doc = _read_raw(path)
    pbox = doc["projects"].get(project_id)
    if isinstance(pbox, dict):
        for k, entry in pbox.items():
            if isinstance(entry, dict) and isinstance(entry.get("value"), str) and entry["value"].strip():
                env[k] = entry["value"].strip()
    return env


def list_project_secrets_masked(project: dict[str, Any], path: str | None = None,
                                *, base_env: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """只读返回该项目全部相关密钥的脱敏状态列表（严禁返回明文 value）。"""
    pid = project["id"]
    prefix = project.get("notify_env_prefix", "DATAIFY_ALERT_")
    env = os.environ if base_env is None else base_env
    doc = _read_raw(path)
    pbox = doc["projects"].get(pid)
    if not isinstance(pbox, dict):
        pbox = {}

    ordered: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()

    def _add(var_name: str, category: str, label: str, hint: str) -> None:
        if var_name not in seen:
            seen.add(var_name)
            ordered.append((var_name, category, label, hint))

    _KNOWN_PROBE_LABELS = {
        "DATAIFY_CANARY_TOKEN": ("开放平台 API Token", "用于 SERP / Unlocker / Web API / 采集 / Open API 鉴权"),
        "DATAIFY_CONSOLE_ACCOUNT": ("控制台专用登录账号（免 MFA）", "用于自动登录保活 JWT，监控控制台内部 20 个只读接口"),
        "DATAIFY_CONSOLE_PASSWORD": ("控制台专用登录密码（只写不回显）", "配合 DATAIFY_CONSOLE_ACCOUNT 自动刷新登录态，仅存本机"),
        "DATAIFY_PROXY_RESIDENTIAL": ("动态住宅代理连接串（数据面）", "直接粘贴端点生成器输出，支持 账号:密码@pr.dataify.top:6600 或 主机:端口:账号:密码"),
        "DATAIFY_PROXY_BANDWIDTH": ("动态高带宽代理连接串（数据面）", "直接粘贴高带宽端点生成器输出，如 i860k68v.dataify.vip:4400:账号:密码"),
        "DATAIFY_PROXY_STATIC_ISP": ("静态 ISP 代理连接串（数据面）", "直接粘贴任意 1 条正常状态的静态 ISP 节点串（主机:9888:账号:密码）"),
        "DATAIFY_PROXY_DATACENTER": ("静态数据中心代理连接串（数据面）", "直接粘贴任意 1 条正常状态的数据中心节点串（主机:9889:账号:密码）"),
    }
    for ref in find_env_refs(project.get("checks", [])):
        lbl, hnt = _KNOWN_PROBE_LABELS.get(ref, ("探针认证凭据", "被当前项目监控器 {{ENV:" + ref + "}} 引用"))
        _add(ref, "probe", lbl, hnt)

    _add(f"{prefix}DINGTALK_WEBHOOK", "notify", "钉钉机器人 Webhook",
         "必填；填完整 https://oapi.dingtalk.com/robot/send?access_token=...")
    _add(f"{prefix}DINGTALK_SECRET", "notify", "钉钉加签密钥 (SEC...)",
         "选填；若钉钉机器人开启「加签」安全设置则填入")
    _add(f"{prefix}WEBHOOK_URL", "notify", "通用 Webhook 地址",
         "选填；未配钉钉时走通用 JSON POST 推送（飞书/企微/自建）")

    _add("MONITOR_IMAGE_UPLOAD_URL", "image", "L3 截图图床上传接口",
         "选填；配置后 L3 异常截图自动上传并内嵌到钉钉 Markdown 卡片")
    _add("MONITOR_IMAGE_UPLOAD_TOKEN", "image", "L3 图床 Bearer Token",
         "选填；图床接口需要鉴权时填入")
    _add("DATAIFY_TRIAGE_LLM_URL", "llm", "AI 调查摘要 LLM Base URL",
         "选填；OpenAI 兼容接口地址，如 https://api.openai.com/v1")
    _add("DATAIFY_TRIAGE_LLM_KEY", "llm", "AI 调查摘要 LLM API Key",
         "选填；配合 LLM Base URL 与模型名启用 Layer 2 增强摘要")
    _add("DATAIFY_TRIAGE_LLM_MODEL", "llm", "AI 调查摘要模型名",
         "选填；如 gpt-4o-mini / deepseek-chat / qwen-plus")

    for k in sorted(pbox.keys()):
        _add(k, "custom", "自定义密钥变量", "可在监控器 JSON 中通过 {{ENV:" + k + "}} 引用")

    result: list[dict[str, Any]] = []
    for var_name, cat, label, hint in ordered:
        v_entry = pbox.get(var_name) if isinstance(pbox.get(var_name), dict) else None
        v_val = (v_entry.get("value") or "").strip() if v_entry else ""
        e_val = str(env.get(var_name, "") or "").strip()
        in_vault = bool(v_val)
        in_env = bool(e_val)
        if in_vault:
            source = "vault"
            masked = mask_secret(v_val)
        elif in_env:
            source = "env"
            masked = mask_secret(e_val)
        else:
            source = "none"
            masked = ""
        result.append({
            "name": var_name,
            "category": cat,
            "label": label,
            "hint": hint,
            "configured": in_vault or in_env,
            "in_vault": in_vault,
            "in_env": in_env,
            "source": source,
            "masked": masked,
            "updated_at": v_entry.get("updated_at") if v_entry else None,
        })
    return result
