"""Track CM10 indicator alarms and publish the latched state."""

import json
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic

from loguru import logger

class StatusIndicator:
    def __init__(self, path: Path, boot_id: str):
        self.path = path
        self.boot_id = boot_id
        self._lock = Lock()
        self._failures = {}
        self._successes = {}
        self._schedule_failures = {}
        self._state = dict(boot_id=boot_id, level=0, reason=None, timestamp=None)
        try:
            saved = json.loads(path.read_text())
            if saved["boot_id"] == boot_id and saved["level"] in (1, 2):
                self._state = saved
        except (OSError, ValueError, KeyError, TypeError):
            pass
        self._publish()

    def snapshot(self):
        with self._lock:
            return self._state.copy()

    def _publish(self):
        pending = self.path.with_suffix(".tmp")
        try:
            pending.write_text(json.dumps(self._state), encoding="utf-8")
            pending.replace(self.path)
        except OSError:
            logger.exception("Could not publish CM10 indicator state")

    def _alarm(self, level, reason):
        if level > self._state["level"]:
            self._state.update(level=level, reason=reason,
                               timestamp=datetime.now(timezone.utc).isoformat())
            self._publish()
            logger.warning("CM10 indicator alarm {}: {}", level, reason)

    def observe_health(self, results):
        now = monotonic()
        observations = {}
        confirmed_failures = set()
        for component in results.get("checks", []):
            for check in component.get("checks") or [component]:
                source = check.get("entity_id") or check.get("name") or component["name"]
                status = check.get("status")
                policy = check.get("indicator_policy")
                if policy == "ignore":
                    continue
                if status in ("ERROR", "WARNING"):
                    if policy == "confirmed":
                        confirmed_failures.add(source)
                        continue
                    observations.setdefault(source, set()).add(check.get("error_type") or status)
                elif status == "OK":
                    observations.setdefault(source, set())
        with self._lock:
            for source in sorted(confirmed_failures):
                self._alarm(1, f"{source} saknas efter upprepade hämtningsförsök")
            for source, errors in observations.items():
                if not errors:
                    self._successes[source] = min(2, self._successes.get(source, 0) + 1)
                    if self._successes[source] == 2:
                        for key in tuple(self._failures):
                            if key[0] == source:
                                del self._failures[key]
                    continue
                self._successes[source] = 0
                for kind in sorted(errors):
                    times = self._failures.setdefault((source, kind), deque())
                    while times and now - times[0] > 900:
                        times.popleft()
                    if not times or now - times[-1] >= 60:
                        times.append(now)
                    if len(times) >= 3:
                        self._alarm(1, f"{source} ({kind})")

    def observe_schedule(self, day, has_schedule):
        now = monotonic()
        with self._lock:
            for old_day in tuple(self._schedule_failures):
                if old_day < day and (day - old_day).days > 1:
                    del self._schedule_failures[old_day]
            if has_schedule:
                self._schedule_failures.pop(day, None)
                return
            times = self._schedule_failures.setdefault(day, deque())
            if not times or now - times[-1] >= 60:
                times.append(now)
            if len(times) >= 3 and now - times[0] >= 300:
                self._alarm(2, f"Schema saknas för {day.isoformat()}")
