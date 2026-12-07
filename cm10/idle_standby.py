"""Schedule-owned battery standby, independent of consumption accounting."""

import json
import os
from datetime import timedelta
from pathlib import Path
from threading import Lock

from core.bess import time_utils


class IdleStandby:
    def __init__(self, controller, path):
        self.controller = controller
        self.path = Path(path)
        self.lock = Lock()

    def _state(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return None

    def _save(self, state):
        pending = self.path.with_suffix(".tmp")
        pending.write_text(json.dumps(state))
        os.replace(pending, self.path)

    def update(self, store, now, has_plan, *, allow_sleep=True):
        with self.lock:
            self._update(store, now, has_plan, allow_sleep)

    def wake(self):
        with self.lock:
            if self._state():
                self.controller.set_bdc_enabled(True)
                self.path.unlink(missing_ok=True)

    def wake_if_due(self, now):
        with self.lock:
            state = self._state()
            if state and now.timestamp() >= state["until"]:
                self.controller.set_bdc_enabled(True)
                self.path.unlink(missing_ok=True)

    def _update(self, store, now, has_plan, allow_sleep):
        state = self._state()
        target_end = None
        current = time_utils.period_start(now.date(), time_utils.period_index_in_day(now))

        def idle(stamp):
            point = store.get_period_data_at(stamp)
            return point is not None and point.decision.strategic_intent == "IDLE"

        if has_plan and idle(current):
            begin, end = current, current
            for _ in range(768):
                previous = time_utils.elapsed_add(begin, -timedelta(minutes=15))
                if not idle(previous):
                    break
                begin = previous
            for _ in range(768):
                if not idle(end):
                    break
                end = time_utils.elapsed_add(end, timedelta(minutes=15))
            if end.timestamp() - begin.timestamp() >= 3600:
                target_end = end.timestamp()

        # Keep an already-owned rest through startup until its saved deadline.
        # A successfully built new plan is authoritative, including early wake.
        if not has_plan and state and now.timestamp() < state["until"]:
            target_end = state["until"]
        if target_end is not None:
            if state and state.get("confirmed"):
                if state["until"] != target_end:
                    self._save({"until": target_end, "confirmed": True})
                return
            if not allow_sleep:
                return
            if state:
                raise RuntimeError("Previous BDC Off was not confirmed; waiting for wake deadline")
            pending = {"until": target_end, "confirmed": False}
            self._save(pending)
            self.controller.set_bdc_enabled(False)
            self._save({"until": target_end, "confirmed": True})
        elif state:
            self.controller.set_bdc_enabled(True)
            self.path.unlink(missing_ok=True)
