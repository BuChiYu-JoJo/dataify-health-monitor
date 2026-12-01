"""告警引擎：对目录逐条判定，只在状态变化（firing / resolved）时投递到各 sink。"""

from __future__ import annotations

import json
import os

from .catalog import Check
from .evaluator import DEFAULTS, Thresholds, evaluate
from .ledger import MODE_BUSINESS, MODE_PAGE, Clock, Ledger
from .notify import Alert, AlertSink


class AlertEngine:
    def __init__(self, sinks: list[AlertSink], clock: Clock, state_path: str | None = None,
                 thresholds: Thresholds = DEFAULTS):
        self.sinks = sinks
        self.clock = clock
        self.state_path = state_path
        self.thresholds = thresholds
        self.active: dict[str, set[str]] = {}
        if state_path and os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as f:
                self.active = {k: set(v) for k, v in json.load(f).items()}

    def _save(self) -> None:
        if not self.state_path:
            return
        d = os.path.dirname(self.state_path)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(self.state_path, "w", encoding="utf-8") as f:
            json.dump({k: sorted(v) for k, v in self.active.items() if v}, f,
                      ensure_ascii=False, indent=1)

    def run(self, checks: list[Check], ledger: Ledger) -> list[tuple[Alert, dict]]:
        now = self.clock.now()
        emitted: list[tuple[Alert, dict]] = []
        for c in checks:
            records = ledger.for_check(c.id, (MODE_PAGE, MODE_BUSINESS))
            firing = {f.rule: f for f in evaluate(c, records, now, self.thresholds)}
            prev = self.active.get(c.id, set())
            for rule in sorted(set(firing) - prev):
                emitted.append(self._emit(Alert(c.id, c.kind, rule, "firing", now, c.url,
                                                firing[rule].detail)))
            for rule in sorted(prev - set(firing)):
                emitted.append(self._emit(Alert(c.id, c.kind, rule, "resolved", now, c.url)))
            self.active[c.id] = set(firing)
        self._save()
        return emitted

    def _emit(self, alert: Alert) -> tuple[Alert, dict]:
        return alert, {s.name: s.emit(alert) for s in self.sinks}
