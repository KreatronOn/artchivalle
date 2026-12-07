#!/usr/bin/env python3
"""Tiny scheduler: runs scripts on an anchored interval with per-run jitter."""
import json
import logging
import random
import signal
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path
from dateutil.relativedelta import relativedelta

from archive_common import log

MAX_SLEEP = 30
BASE_DIR = Path(__file__).resolve().parent
SETTINGS = BASE_DIR / "settings.json"
SETTINGS_TEMPLATE = BASE_DIR / "settings_template.json"

def to_relativedelta(d: dict) -> relativedelta:
    return relativedelta(
        years=d.get("year", 0), months=d.get("month", 0), weeks=d.get("week", 0),
        days=d.get("day", 0), hours=d.get("hour", 0),
        minutes=d.get("minute", 0), seconds=d.get("second", 0),
    )

def approx_seconds(d: dict) -> float:
    """Rough length in seconds (month=30d, year=365d). Only used for jitter and estimates."""
    return (
        d.get("year", 0) * 365 * 86400 + d.get("month", 0) * 30 * 86400
        + d.get("week", 0) * 7 * 86400 + d.get("day", 0) * 86400
        + d.get("hour", 0) * 3600 + d.get("minute", 0) * 60 + d.get("second", 0)
    )

class Entry:
    def __init__(self, raw: dict):
        self.script = Path(raw["script"])
        self.start = datetime.fromisoformat(raw["start_time"])
        self.interval = to_relativedelta(raw["interval_time"])
        self.interval_s = approx_seconds(raw["interval_time"])
        self.delta_s = approx_seconds(raw.get("delta_time", {}))

        if self.interval_s <= 0:
            log(f"{self.script}: interval_time must be > 0", 3)
            raise ValueError(f"{self.script}: interval_time must be > 0")
        if self.delta_s * 2 >= self.interval_s:
            log(f"{self.script.name}: delta is large compared to the interval", 2)
        
        self.proc = None
        self.n = self._first_index(datetime.now())
        self._plan()

    def nominal(self, n: int) -> datetime:
        return self.start + self.interval * n

    def _first_index(self, now: datetime) -> int:
        """Smallest n whose nominal time is >= now."""
        if now <= self.start:
            return 0
        n = max(int((now - self.start).total_seconds() / self.interval_s) - 1, 0)
        while self.nominal(n) < now:
            n += 1
        while n > 0 and self.nominal(n - 1) >= now:
            n -= 1
        return n

    def _plan(self):
        jitter = random.uniform(-self.delta_s, self.delta_s)
        self.fire_at = self.nominal(self.n) + timedelta(seconds=jitter)
        log(f"{self.script.name} next run at {self.fire_at.isoformat(' ', 'seconds')}")

    def run(self):
        if self.proc and self.proc.poll() is None:
            log(f"{self.script.name} still running, skipping this run", 3)
        else:
            log(f"starting {self.script.name}")
            self.proc = subprocess.Popen(
                [sys.executable, str(self.script)], cwd=self.script.parent
            )
        self.n = max(self.n + 1, self._first_index(datetime.now()))
        self._plan()


def main():
    entries = [Entry(e) for e in json.loads(SETTINGS.read_text())["entries"]]

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())

    while not stop.is_set():
        now = datetime.now()
        for e in entries:
            if e.fire_at <= now:
                e.run()
        wait = (min(e.fire_at for e in entries) - datetime.now()).total_seconds()
        stop.wait(timeout=max(0.0, min(wait, MAX_SLEEP)))

    log("shutting down")


if __name__ == "__main__":
    main()