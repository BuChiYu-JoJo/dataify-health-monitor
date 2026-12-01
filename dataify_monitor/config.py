"""有效配置 = 内置目录 / 已拍默认（上限与出厂值） + 覆盖文件（只存差异）。

覆盖文件（JSON）只允许两类内容：
  catalog.<已登记 id>.{enabled, url, notes}
  thresholds.<已拍默认里已有的 7 个数字>
其余一律拒绝并说明原因；校验不过不落盘。前端与 CLI（catalog/probe/evaluate/loop/ui）
都经 load() / update() 读写同一份文件。live 方式、写操作、Host 确认等安全字段不可改，
因此 built-in live=none 的项无论如何都不会变成可 live。
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from dataclasses import asdict, dataclass, fields, replace
from urllib.parse import parse_qsl, urlsplit

from . import catalog as _catalog
from .catalog import API, CATALOG, LIVE_NONE, Check
from .evaluator import DEFAULTS, Thresholds

ENV_PATH = "DATAIFY_MONITOR_CONFIG"
DEFAULT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "var", "config.json")
VERSION = 1

TOP_KEYS = ("version", "updated_at", "catalog", "thresholds")
CHECK_FIELDS = ("enabled", "url", "notes")
_LOCKED = ("id", "kind", "line")
_SAFETY = ("live", "writes", "host_confirmed", "method", "reach_body", "reach_headers",
           "extra", "name")

# key -> (是否允许小数, 下限, 上限, 下限开区间, 上限开区间)；边界只做合法性兜底，不是新阈值
THRESHOLD_SPEC = {
    "page_interval_s": (False, 10, 3600, False, False),
    "page_consecutive_failures": (False, 1, 100, False, False),
    "api_window_s": (False, 60, 86400, False, False),
    "api_min_success_rate_pct": (True, 0, 100, True, False),   # 0 等于关掉规则，不允许
    "api_consecutive_failures": (False, 1, 100, False, False),
    "http5xx_consecutive": (False, 1, 100, False, False),
    "http5xx_max_ratio_pct": (True, 0, 100, False, True),      # 100 等于关掉规则，不允许
}
assert set(THRESHOLD_SPEC) == {f.name for f in fields(Thresholds)}

THRESHOLD_LABELS = {
    "page_interval_s": "页面探测间隔（秒）· 页面类",
    "page_consecutive_failures": "页面连续失败次数 · 页面类",
    "api_window_s": "接口窗口（秒，成功率与 5xx 占比共用）· 接口类",
    "api_min_success_rate_pct": "接口窗口成功率下限（%，低于即告警）· 仅接口类",
    "api_consecutive_failures": "接口连续失败次数 · 接口类",
    "http5xx_consecutive": "HTTP 5xx 连续次数 · 接口类",
    "http5xx_max_ratio_pct": "HTTP 5xx 窗口占比上限（%，高于即告警）· 仅接口类",
}

_CRED_PARAMS = {"api_key", "apikey", "key", "token", "access_token", "auth", "authorization",
                "password", "passwd", "secret", "signature", "sig", "session", "cookie"}
_WRITE_TARGETS = {(urlsplit(c.url).hostname, urlsplit(c.url).path.rstrip("/"))
                  for c in CATALOG if c.writes and c.url}
_BUILTIN = {c.id: c for c in CATALOG}


class ConfigError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Config:
    path: str | None
    overrides: dict
    checks: tuple[Check, ...]       # 全部已登记项（含停用），url/notes 已叠加
    disabled: frozenset[str]
    thresholds: Thresholds

    @property
    def active(self) -> list[Check]:
        """参与随后探测与判定的项（停用的不在内）。"""
        return [c for c in self.checks if c.id not in self.disabled]

    def summary(self) -> str:
        th = {k: v for k, v in asdict(self.thresholds).items() if getattr(DEFAULTS, k) != v}
        return (f"config={self.path or '(内置默认)'} registered={len(self.checks)} "
                f"disabled={len(self.disabled)} thresholds_changed="
                f"{json.dumps(th, ensure_ascii=False, sort_keys=True)}")


def resolve_path(path: str | None = None) -> str:
    return path or os.environ.get(ENV_PATH) or DEFAULT_PATH


def url_adjustable(c: Check) -> bool:
    return bool(c.url) and c.host_confirmed


# ---------------- 校验 ----------------

def _threshold_key_reason(k: str, v, where: str = "thresholds.") -> str:
    k, kl = f"{where}{k}", str(k).lower()
    sub = " ".join(map(str, v)).lower() if isinstance(v, dict) else ""
    if kl.startswith("page") and any(s in kl + " " + sub for s in ("rate", "ratio", "pct", "5xx")):
        return f"{k}: 成功率 80% / 5xx 占比 1% 只用于接口类，不套到页面类"
    if isinstance(v, (dict, list)) or any(s in kl for s in ("line", "per_", "by_")):
        return f"{k}: 只有一套默认，不按线 / 按项分别定数"
    if any(s in kl for s in ("latency", "response", "_ms", "quota", "credit",
                             "balance", "额度", "响应")):
        return f"{k}: 第一版判定器没有响应时间 / 额度类阈值，不新增"
    if any(s in kl for s in ("timeout", "worker", "ledger", "path")):
        return f"{k}: 探测超时 / workers / 账本路径不是已拍监控阈值，不纳入本刀"
    return f"{k}: 不是已拍默认里的阈值（只允许 {', '.join(THRESHOLD_SPEC)}）"


def _check_threshold(k: str, v) -> str | None:
    if k not in THRESHOLD_SPEC:
        return _threshold_key_reason(k, v)
    frac, lo, hi, lo_open, hi_open = THRESHOLD_SPEC[k]
    ok_type = (int, float) if frac else (int,)
    if isinstance(v, bool) or not isinstance(v, ok_type) or (
            isinstance(v, float) and not math.isfinite(v)):
        return f"thresholds.{k}: 必须是{'数字' if frac else '整数'}，收到 {v!r}"
    if (v <= lo if lo_open else v < lo) or (v >= hi if hi_open else v > hi):
        rng = f"{'(' if lo_open else '['}{lo}, {hi}{')' if hi_open else ']'}"
        return f"thresholds.{k}: {v!r} 超出合法范围 {rng}"
    return None


def _check_url(c: Check, url) -> str | None:
    p = f"catalog.{c.id}.url"
    if not isinstance(url, str) or not url.strip():
        return f"{p}: 必须是非空字符串（不探测请用 enabled=false）"
    if not c.url:
        return f"{p}: 内置无 URL（Host 未确认 / 路径未拼 / 代理入口），不得补 URL"
    if not c.host_confirmed:
        return f"{p}: Host 未确认的项不得调整 URL"
    if "dataify-dev.com" in url.lower():
        return f"{p}: 测试环境 dataify-dev.com 不在范围"
    if url != url.strip() or any(ord(ch) < 33 for ch in url):
        return f"{p}: URL 含空白或控制字符"
    try:
        u, b = urlsplit(url), urlsplit(c.url)
        port = u.port
    except ValueError as e:
        return f"{p}: URL 无法解析（{e}）"
    if u.scheme != "https":
        return f"{p}: 只允许 https"
    if u.username is not None or u.password is not None:
        return f"{p}: URL 不得携带凭证"
    if u.hostname != b.hostname or port is not None:
        return (f"{p}: 只能在该项已确认 Host {b.hostname} 内调整路径，"
                f"不得改到其他 / 未确认 Host（收到 {u.hostname}{':' + str(port) if port else ''}）")
    if u.fragment:
        return f"{p}: 不允许 #fragment"
    bad = {k for k, _ in parse_qsl(u.query, keep_blank_values=True)
           if k.lower().replace("-", "_") in _CRED_PARAMS}
    if bad:
        return f"{p}: URL 不得携带凭证类参数 {sorted(bad)}"
    if c.kind == API and (u.hostname, u.path.rstrip("/")) in _WRITE_TARGETS:
        return f"{p}: 不得指向写操作接口"
    return None


def _check_entry(cid: str, entry, allow_none: bool) -> list[str]:
    if cid not in _BUILTIN:
        return [f"catalog.{cid}: 未登记项，不得新增或补进目录"]
    if not isinstance(entry, dict):
        return [f"catalog.{cid}: 必须是对象"]
    c, errs = _BUILTIN[cid], []
    for k, v in entry.items():
        if k in _LOCKED:
            errs.append(f"catalog.{cid}.{k}: 不得改 id / kind / line 归属")
        elif k in _SAFETY:
            why = ("不得改 live 方式（写操作 / 未确认 Host / 无 URL 项不可 live）"
                   if k in ("live", "writes", "host_confirmed") else "只允许调整 enabled / url / notes")
            if k == "live" and c.live == LIVE_NONE:
                why = f"内置 live=none（{c.notes or '禁止 live'}），不得改成可 live"
            errs.append(f"catalog.{cid}.{k}: {why}")
        elif k in ("deleted", "delete", "remove", "removed"):
            errs.append(f"catalog.{cid}.{k}: 不得删除内置项，停用请用 enabled=false")
        elif k == "thresholds":
            errs.append(f"catalog.{cid}.thresholds: 只有一套默认，不按线 / 按项分别定数")
        elif k not in CHECK_FIELDS:
            errs.append(f"catalog.{cid}.{k}: 未知字段（只允许 enabled / url / notes）")
        elif v is None and allow_none:
            continue
        elif k == "enabled" and not isinstance(v, bool):
            errs.append(f"catalog.{cid}.enabled: 必须是 true/false")
        elif k == "notes" and (not isinstance(v, str) or len(v) > 500):
            errs.append(f"catalog.{cid}.notes: 必须是不超过 500 字的字符串")
        elif k == "url":
            e = _check_url(c, v)
            if e:
                errs.append(e)
    return errs


def validate(doc, allow_none: bool = False) -> list[str]:
    """返回全部拒绝原因；空列表即合法。allow_none=True 用于补丁（None = 恢复内置）。"""
    if not isinstance(doc, dict):
        return ["配置必须是 JSON 对象"]
    errs: list[str] = []
    for k in doc:
        if k not in TOP_KEYS:
            errs.append(_threshold_key_reason(k, doc[k], "") if k != "checks"
                        else "checks: 目录只能经 catalog.<已登记 id> 调整，不得整体替换")
    if doc.get("version", VERSION) != VERSION:
        errs.append(f"version: 只认 {VERSION}")
    cat = doc.get("catalog", {})
    if not isinstance(cat, dict):
        errs.append("catalog: 必须是对象")
    else:
        for cid, entry in cat.items():
            errs += _check_entry(cid, entry, allow_none)
    th = doc.get("thresholds", {})
    if not isinstance(th, dict):
        errs.append("thresholds: 必须是对象（只有一套默认）")
    else:
        for k, v in th.items():
            if v is None and allow_none and k in THRESHOLD_SPEC:
                continue
            e = _check_threshold(k, v)
            if e:
                errs.append(e)
    return errs


# ---------------- 叠加与读写 ----------------

def build(overrides: dict, path: str | None = None) -> Config:
    errs = validate(overrides)
    if errs:
        raise ConfigError(errs)
    checks, disabled = [], set()
    for c in CATALOG:
        o = overrides.get("catalog", {}).get(c.id, {})
        checks.append(replace(c, url=o.get("url", c.url), notes=o.get("notes", c.notes)))
        if o.get("enabled") is False:
            disabled.add(c.id)
    _catalog._validate(checks)  # 叠加后再用目录自身的安全校验兜一次
    th = replace(DEFAULTS, **overrides.get("thresholds", {}))
    return Config(path, overrides, tuple(checks), frozenset(disabled), th)


def load(path: str | None = None) -> Config:
    path = resolve_path(path)
    if not os.path.exists(path):
        return build({}, path)
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError([f"{path}: 无法读取 / 解析（{e}）"]) from e
    try:
        return build(doc, path)
    except ConfigError as e:
        raise ConfigError([f"{path}: {x}" for x in e.errors]) from None


def _normalize(doc: dict) -> dict:
    """去掉与内置 / 已拍默认相同的值，覆盖文件只留差异。"""
    cat = {}
    for cid, entry in sorted(doc.get("catalog", {}).items()):
        b = _BUILTIN[cid]
        e = {k: v for k, v in entry.items()
             if v is not None and v != {"enabled": True, "url": b.url, "notes": b.notes}[k]}
        if e:
            cat[cid] = e
    th = {k: v for k, v in sorted(doc.get("thresholds", {}).items())
          if v is not None and v != getattr(DEFAULTS, k)}
    return {"version": VERSION, "catalog": cat, "thresholds": th}


def update(patch, path: str | None = None, now: float | None = None) -> Config:
    """把补丁叠到当前覆盖文件上；整份校验通过才原子写入。补丁里值为 None = 恢复内置。"""
    errs = validate(patch, allow_none=True)
    if errs:
        raise ConfigError(errs)
    path = resolve_path(path)
    cur = load(path).overrides
    merged = {"catalog": {k: dict(v) for k, v in cur.get("catalog", {}).items()},
              "thresholds": dict(cur.get("thresholds", {}))}
    for cid, entry in patch.get("catalog", {}).items():
        merged["catalog"].setdefault(cid, {}).update(entry)
    merged["thresholds"].update(patch.get("thresholds", {}))
    doc = _normalize(merged)
    cfg = build(doc, path)  # 再整份校验一次
    doc["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now))
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return replace(cfg, overrides=doc)
