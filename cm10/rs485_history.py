"""Persist daily RS485 poll counts and publish a compact rolling summary."""

import logging
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


class PollHistory:
    def __init__(self, path):
        self.path = path
        self.failed = False
        self.summary = None

    def observe(self, timestamp, error, publish):
        day = datetime.fromisoformat(timestamp).astimezone(ZoneInfo("Europe/Stockholm")).date()
        if not error and self.summary == day:
            self.failed = False
            return
        try:
            with closing(sqlite3.connect(self.path, timeout=0.15)) as db, db:
                db.execute("""CREATE TABLE IF NOT EXISTS daily (
                    day TEXT, kind TEXT, polls INTEGER, incidents INTEGER,
                    PRIMARY KEY (day, kind))""")
                if error:
                    db.execute("""INSERT INTO daily VALUES (?, ?, 1, ?)
                        ON CONFLICT(day, kind) DO UPDATE SET polls=polls+1,
                        incidents=incidents+excluded.incidents""",
                        (day.isoformat(), error, int(not self.failed)))
                if self.summary != day:
                    cutoff = (day - timedelta(days=365)).isoformat()
                    db.execute("DELETE FROM daily WHERE day < ?", (cutoff,))
                rows = db.execute("SELECT day, kind, polls, incidents FROM daily ORDER BY day DESC, kind").fetchall()
            self.failed = bool(error)
            publish([dict(day=d, kind=k, polls=p, incidents=i) for d, k, p, i in rows])
            self.summary = day
        except (OSError, sqlite3.Error) as exc:
            logging.warning("RS485 history unavailable: %s", exc)
