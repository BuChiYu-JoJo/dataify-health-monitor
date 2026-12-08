"""轻量纯标准库 JSONPath 提取器与环境变量/上下文模板渲染器。

支持语法：
  - "$"                  根对象（含裸数组）
  - "$.code"             顶层字段
  - "$.data.task_id"     嵌套字段
  - "$.data[0].status"   数组下标
  - "$.a['b.c']"         带引号键名（可选）

模板占位符：
  - "{{ENV:VAR_NAME}}"   从宿主机环境变量读取（绝不落盘明文密钥）
  - "{{task_id}}"        从运行时上下文变量读取（如异步轮询）
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

_TOKEN_RE = re.compile(
    r"\.([A-Za-z0-9_\-]+)|\[(\d+)\]|\[['\"]([^'\"]+)['\"]\]"
)
_ENV_RE = re.compile(r"\{\{ENV:([A-Za-z_][A-Za-z0-9_]*)\}\}")
_VAR_RE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]*)\}\}")


def extract(doc: Any, path: str | None) -> tuple[bool, Any]:
    """按轻量 JSONPath 从 JSON 对象中提取值，返回 (found, value)。"""
    if not path:
        return False, None
    p = path.strip()
    if p == "$":
        return True, doc
    if not p.startswith("$"):
        return False, None
    rest = p[1:]
    pos = 0
    cur = doc
    while pos < len(rest):
        m = _TOKEN_RE.match(rest, pos)
        if not m:
            return False, None
        pos = m.end()
        key, idx_s, quoted = m.groups()
        if idx_s is not None:
            idx = int(idx_s)
            if not isinstance(cur, list) or idx >= len(cur):
                return False, None
            cur = cur[idx]
        else:
            k = key if key is not None else quoted
            if not isinstance(cur, dict) or k not in cur:
                return False, None
            cur = cur[k]
    return True, cur


def is_non_empty(val: Any) -> bool:
    if val is None or val is False:
        return False
    if isinstance(val, (str, list, dict, bytes)):
        return len(val) > 0
    return True


def render_template(obj: Any, *, env_map: Mapping[str, str] | None = None,
                    vars_map: Mapping[str, Any] | None = None) -> tuple[Any, list[str]]:
    """递归替换对象中的 {{ENV:NAME}} 与 {{var}} 占位符，返回 (渲染后对象, 缺失的环境变量名列表)。"""
    env = os.environ if env_map is None else env_map
    vmap = vars_map or {}
    missing_env: list[str] = []

    def _render_str(s: str) -> str:
        def _sub_env(m: re.Match) -> str:
            name = m.group(1)
            val = (env.get(name) or "").strip()
            if not val and name not in missing_env:
                missing_env.append(name)
            return val

        out = _ENV_RE.sub(_sub_env, s)
        if vmap:
            def _sub_var(m: re.Match) -> str:
                k = m.group(1)
                return str(vmap[k]) if k in vmap else m.group(0)
            out = _VAR_RE.sub(_sub_var, out)
        return out

    def _walk(node: Any) -> Any:
        if isinstance(node, str):
            return _render_str(node)
        if isinstance(node, list):
            return [_walk(x) for x in node]
        if isinstance(node, dict):
            return {k: _walk(v) for k, v in node.items()}
        return node

    return _walk(obj), missing_env


def find_env_refs(obj: Any) -> list[str]:
    """扫描配置对象中引用的所有 {{ENV:NAME}} 变量名（去重保序）。"""
    found: list[str] = []

    def _walk(node: Any) -> None:
        if isinstance(node, str):
            for m in _ENV_RE.finditer(node):
                if m.group(1) not in found:
                    found.append(m.group(1))
        elif isinstance(node, list):
            for x in node:
                _walk(x)
        elif isinstance(node, dict):
            for v in node.values():
                _walk(v)

    _walk(obj)
    return found
