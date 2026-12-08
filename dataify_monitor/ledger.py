"""时钟与带时间戳的结果账本。"""

from __future__ import annotations

import json
import os
import time
from dataclasses import MISSING, asdict, dataclass
from typing import Iterable, Protocol

# 账本记录的 mode
MODE_PAGE = "page"                  # 页面类真实/夹具结果，参与页面判定
MODE_BUSINESS = "business"          # 接口类业务结果，参与接口判定
MODE_REACHABILITY = "reachability"  # 无凭证可达性探测，只做记录，绝不参与业务成功率/5xx 判定
MODE_BROWSER = "browser"            # L3 浏览器渲染巡检结果（白屏 / JS 报错 / 静态资源 / 截图）

# outcome
SUCCESS = "success"
FAILURE = "failure"
REACHABLE = "reachable"
REACHABLE_AUTH_REQUIRED = "reachable_auth_required"


class Clock(Protocol):
    def now(self) -> float: ...


class SystemClock:
    def now(self) -> float:
        return time.time()


class FakeClock:
    """可注入时钟：判定逻辑不依赖 wall-clock。"""

    def __init__(self, start: float = 1_700_000_000.0):
        self.t = float(start)

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


@dataclass(frozen=True)
class ProbeResult:
    check_id: str
    kind: str
    mode: str
    ts: float
    outcome: str
    status: int | None = None
    latency_ms: float | None = None
    error: str | None = None
    url: str | None = None
    method: str | None = None
    location: str | None = None
    biz_code: int | None = None  # 可达性/业务正文信封中的业务码（如 401/200/504）
    error_class: str | None = None  # 归一化错误分类（ok/transport/timeout/tls/http_5xx/biz_5xx/upstream/auth_or_quota...）
    response_head: str | None = None  # 脱敏后的响应前段（≤512 字符），用于证据溯源与 AI 摘要
    result_count: int | None = None  # 业务有效产出条数
    task_id: str | None = None  # 异步采集任务 ID（网页采集 / 视频采集溯源）
    estimated_cost: float = 0.0  # 本次探测估算积分消耗
    project_id: str = "dataify"  # 所属项目 ID（默认 dataify，兼容 v0.1/v0.2）
    evidence_json: str | None = None  # L3 浏览器截图/Console/失败资源或 TLS 证书信息 JSON

    @property
    def ok(self) -> bool:
        return self.outcome == SUCCESS

    @property
    def is_5xx(self) -> bool:
        if self.status is not None and 500 <= self.status <= 599:
            return True
        # Dataify 业务 API 常见 HTTP 200 + 业务码 500/502/503/504
        if self.mode == MODE_BUSINESS and self.biz_code in (500, 502, 503, 504):
            return True
        return False

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True)

    @classmethod
    def from_dict(cls, d: dict) -> "ProbeResult":
        kwargs = {}
        for name, f in cls.__dataclass_fields__.items():
            if name in d and d[name] is not None:
                kwargs[name] = d[name]
            elif f.default is not MISSING:
                kwargs[name] = f.default
            else:
                kwargs[name] = d.get(name)
        return cls(**kwargs)


class Ledger:
    """内存账本，可选追加写 JSONL 文件（每行一条结果）。"""

    def __init__(self, path: str | None = None):
        self.path = path
        self._records: list[ProbeResult] = []
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        self._records.append(ProbeResult.from_dict(json.loads(line)))

    def append(self, r: ProbeResult) -> None:
        self._records.append(r)
        if self.path:
            d = os.path.dirname(self.path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(r.to_json() + "\n")

    def extend(self, rs: Iterable[ProbeResult]) -> None:
        for r in rs:
            self.append(r)

    def for_check(self, check_id: str, modes: tuple[str, ...],
                  project_id: str | None = None) -> list[ProbeResult]:
        rs = [r for r in self._records
              if r.check_id == check_id and r.mode in modes
              and (project_id is None or r.project_id == project_id)]
        return sorted(rs, key=lambda r: r.ts)

    def recent_window(self, since_ts: float, until_ts: float | None = None,
                      project_id: str | None = None) -> list[ProbeResult]:
        rs = [r for r in self._records
              if r.ts > since_ts and (until_ts is None or r.ts <= until_ts)
              and (project_id is None or r.project_id == project_id)]
        return sorted(rs, key=lambda r: r.ts)

    def all(self) -> list[ProbeResult]:
        return list(self._records)
