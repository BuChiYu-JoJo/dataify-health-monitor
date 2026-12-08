"""告警引擎：对目录逐条判定，只在状态变化（firing / resolved）时投递到各 sink。

v0.2 增强（保持 v0.1 默认构造与 state_path 格式 100% 兼容）：
- 支持可选 EvalPolicy（小样本保护、慢响应、鉴权/额度隔离）；
- 支持恢复防抖 resolve_after_ok（连续 N 次恢复才发送 resolved，减少抖动刷屏）；
- alert_state.json 保持 {check_id: [rules]} 简洁格式，恢复计数存在同目录 sidecar 文件中。
"""

from __future__ import annotations

import json
import os

from .catalog import Check
from .evaluator import DEFAULTS, Thresholds, evaluate
from .ledger import MODE_BUSINESS, MODE_PAGE, Clock, Ledger
from .notify import Alert, AlertSink
from .policy import EvalPolicy


class AlertEngine:
    def __init__(self, sinks: list[AlertSink], clock: Clock, state_path: str | None = None,
                 thresholds: Thresholds = DEFAULTS,
                 eval_policy: EvalPolicy | None = None):
        self.sinks = sinks
        self.clock = clock
        self.state_path = state_path
        self.thresholds = thresholds
        self.eval_policy = eval_policy
        self.active: dict[str, set[str]] = {}
        self._resolve_streaks: dict[str, dict[str, int]] = {}
        self._streak_path = (state_path + ".streaks") if state_path else None
        if state_path and os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as f:
                self.active = {k: set(v) for k, v in json.load(f).items()}
        if self._streak_path and os.path.exists(self._streak_path):
            try:
                with open(self._streak_path, encoding="utf-8") as f:
                    self._resolve_streaks = json.load(f)
            except (OSError, ValueError):
                self._resolve_streaks = {}

    def _save(self) -> None:
        if not self.state_path:
            return
        d = os.path.dirname(self.state_path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in self.active.items() if v}, f,
                      ensure_ascii=False, indent=1)
        if self._streak_path:
            clean = {k: v for k, v in self._resolve_streaks.items() if v}
            if clean:
                with open(self._streak_path, "w", encoding="utf-8") as f:
                    json.dump(clean, f, ensure_ascii=False, indent=1)
            elif os.path.exists(self._streak_path):
                try:
                    os.unlink(self._streak_path)
                except OSError:
                    pass

    def run(self, checks: list[Check], ledger: Ledger) -> list[tuple[Alert, dict]]:
        now = self.clock.now()
        resolve_need = max(1, self.eval_policy.resolve_after_ok) if self.eval_policy else 1
        emitted: list[tuple[Alert, dict]] = []
        for c in checks:
            records = ledger.for_check(c.id, (MODE_PAGE, MODE_BUSINESS))
            firing = {f.rule: f for f in evaluate(c, records, now, self.thresholds,
                                                  policy=self.eval_policy)}
            prev = set(self.active.get(c.id, set()))
            streaks = self._resolve_streaks.setdefault(c.id, {})

            # 仍在 firing 的规则，清零恢复计数
            for rule in firing:
                streaks.pop(rule, None)

            # 新触发的规则
            for rule in sorted(set(firing) - prev):
                detail = dict(firing[rule].detail)
                detail.setdefault("line", c.line)
                detail.setdefault("name", c.name)
                emitted.append(self._emit(Alert(c.id, c.kind, rule, "firing", now, c.url, detail)))

            next_active = set(firing)
            # 候选恢复的规则（带恢复防抖）
            for rule in sorted(prev - set(firing)):
                count = int(streaks.get(rule, 0)) + 1
                if count >= resolve_need:
                    streaks.pop(rule, None)
                    emitted.append(self._emit(Alert(
                        c.id, c.kind, rule, "resolved", now, c.url,
                        {"line": c.line, "name": c.name, "resolved_after_ok": count},
                    )))
                else:
                    streaks[rule] = count
                    next_active.add(rule)

            self.active[c.id] = next_active
        self._save()
        return emitted

    def _emit(self, alert: Alert) -> tuple[Alert, dict]:
        return alert, {s.name: s.emit(alert) for s in self.sinks}
