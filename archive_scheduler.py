#!/usr/bin/env python3
"""Tiny scheduler: runs scripts on an anchored interval with per-run jitter."""
import json
import os
import random
import signal
import subprocess
import sys
import threading
import shutil
import py7zr
import re
from datetime import datetime, timedelta
from pathlib import Path
from dateutil.relativedelta import relativedelta
from collections import deque

from archive_common import log

MAX_SLEEP = 30
BASE_DIR = Path(__file__).resolve().parent
SETTINGS = BASE_DIR / "settings.json"
SETTINGS_TEMPLATE = BASE_DIR / "settings_template.json"
STATE_FILE = BASE_DIR / "state.json"
LOG_DIR = BASE_DIR / "logs"
RUN_DIR = LOG_DIR / "running"
archive_lock = threading.Lock()

if not SETTINGS.exists():
    log("no setting file, configure settings and run again", 1)
    shutil.copy(SETTINGS_TEMPLATE, SETTINGS)
    sys.exit(1)

wake = threading.Event()

def load_state() -> dict:
    return json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}

def build_entries(old: list) -> list:
    """Parse settings.json into entries. Unchanged entries are reused as they are, so their timing and process survive."""
    state = load_state()
    unused = {json.dumps(e.raw, sort_keys=True): e for e in old}
    new = []
    for raw in json.loads(SETTINGS.read_text())["entries"]:
        if approx_seconds(raw["interval_time"]) <= 0:
            log(f"{Path(raw['script']).name}: disabled (interval is 0)")
            continue
        same = unused.pop(json.dumps(raw, sort_keys=True), None)
        new.append(same if same is not None else Entry(raw, state))
    return new

def apply_reload(entries, pending, retired):
    try:
        new = build_entries(entries)
    except Exception as ex:                # a typo must never kill a running daemon
        log(f"settings.json not reloaded, keeping the old one: {ex}", 1)
        return

    by_key = {e.key: e for e in new}
    for old in entries:
        if old in new:
            continue
        target = by_key.get(old.key)
        if target is not None:
            if old.is_running():
                target.proc = old.proc     # edited while running: the overlap guard still works
        elif old.is_running():
            retired.append(old)            # removed while running: still counts for its group

    kept = [e for e in pending if e in new]
    pending.clear()
    pending.extend(kept)
    entries[:] = new
    log(f"settings.json reloaded, {len(new)} active entries")

def archive_run_log(path: Path):
    """Add one finished run's log to that day's <date>.7z, then delete the .txt."""
    final = LOG_DIR / f"{path.name[:10]}.7z"      # "2026-12-08_221610_x.txt" -> 2026-12-08.7z
    tmp = final.with_name(final.name + ".tmp")
    try:
        with archive_lock:                         # one append at a time
            if final.exists():
                shutil.copy2(final, tmp)
                mode = "a"
            else:
                mode = "w"
            with py7zr.SevenZipFile(tmp, mode) as z:
                z.write(path, arcname=path.name)
            os.replace(tmp, final)                 # atomic swap
        path.unlink()                              # only after the archive is safely in place
    except Exception as ex:
        log(f"could not archive {path.name}: {ex}", 1)
        tmp.unlink(missing_ok=True)                # the .txt stays in running/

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
    def __init__(self, raw: dict, state: dict):
        self.script = (BASE_DIR / raw["script"]).resolve()
        if not self.script.is_file():
            raise ValueError(f"script not found: {self.script}")
        self.raw = raw
        self.args = [str(a) for a in raw.get("args", [])]
        self.key = " ".join([str(self.script), *self.args])
        self.anchor = datetime.fromisoformat(raw["start_time"])
        self.interval = to_relativedelta(raw["interval_time"])
        self.interval_s = approx_seconds(raw["interval_time"])
        self.delta_s = approx_seconds(raw.get("delta_time", {}))
        self.group = raw.get("group")

        if self.delta_s * 2 >= self.interval_s:
            log(f"{self.script.name}: delta is large compared to the interval", 2)

        last = state.get(self.key)
        self.last_slot = datetime.fromisoformat(last) if last else None
        self.pending_slot = None
        
        self.proc = None
        self.n = self._first_index(datetime.now())
        self._plan()

    def nominal(self, n: int) -> datetime:
        return self.anchor + self.interval * n

    def _first_index(self, now: datetime) -> int:
        """Smallest n whose nominal time is >= now."""
        if now <= self.anchor:
            return 0
        n = max(int((now - self.anchor).total_seconds() / self.interval_s) - 1, 0)
        while self.nominal(n) < now:
            n += 1
        while n > 0 and self.nominal(n - 1) >= now:
            n -= 1
        return n

    def previous_slot(self, now: datetime):
        """Most recent slot at or before now, or None if start_time is still in the future."""
        if now < self.anchor:
            return None
        n = self._first_index(now)
        if self.nominal(n) > now:
            n -= 1
        return self.nominal(n) if n >= 0 else None

    def missed(self, now: datetime) -> bool:
        if self.last_slot is None:
            return False
        prev = self.previous_slot(now)
        return prev is not None and self.last_slot < prev

    def record(self):
        self.last_slot = self.pending_slot
        state = load_state()
        state[self.key] = self.last_slot.isoformat()
        tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        os.replace(tmp, STATE_FILE)

    def _plan(self):
        jitter = random.uniform(-self.delta_s, self.delta_s)
        self.fire_at = self.nominal(self.n) + timedelta(seconds=jitter)
        log(f"{self.script.name} next run at {self.fire_at.isoformat(' ', 'seconds')}")

    def is_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def blocked_by(self, entries):
        if not self.group:
            return None
        return next((o for o in entries
                    if o is not self and o.group == self.group and o.is_running()), None)

    def advance(self):
        self.n = max(self.n + 1, self._first_index(datetime.now()))
        self._plan()

    def start(self):
        now = datetime.now()
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        tag = re.sub(r"[^\w.-]+", "_", "_".join([self.script.stem, *self.args]))[:60]
        log_path = RUN_DIR / f"{now:%Y-%m-%d_%H%M%S}_{tag}.txt"

        log(f"starting {self.script.name}, output -> {log_path.relative_to(BASE_DIR)}")
        with open(log_path, "ab") as out:
            self.proc = subprocess.Popen(
                self.command(), cwd=self.script.parent,
                stdout=out, stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
            )
        self.record()
        threading.Thread(target=self._watch, args=(self.proc, log_path), daemon=True).start()

    def command(self) -> list[str]:
        if self.script.suffix == ".py":
            base = [sys.executable, str(self.script)]
        elif self.script.suffix == ".sh":
            base = ["bash", str(self.script)]
        else:
            base = [str(self.script)]
        return base + self.args

    def _watch(self, proc, log_path):
        code = proc.wait()
        log(f"{self.script.name} finished with exit code {code}", 0 if code == 0 else 1)
        wake.set()
        archive_run_log(log_path)

def main():
    entries = build_entries([])            # a broken file at startup stops it with a clear error
    retired = []
    pending = deque()
    settings_mtime = SETTINGS.stat().st_mtime
    
    if not entries: 
        log("no active entries, waiting for settings.json to change", 2)

    #taking care of closing
    stop = threading.Event()
    def on_signal(*_):
        stop.set()
        wake.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, on_signal)

    #run missed script
    now = datetime.now()
    for e in entries:
        if e.missed(now):
            e.pending_slot = e.previous_slot(now)
            log(f"{e.script.name} missed its slot at "
                f"{e.pending_slot.isoformat(' ', 'seconds')}, queueing a catch-up run", 2)
            pending.append(e)

    while not stop.is_set():
        try:
            mtime = SETTINGS.stat().st_mtime
        except OSError:
            mtime = settings_mtime
        if mtime != settings_mtime:
            settings_mtime = mtime
            apply_reload(entries, pending, retired)

        retired[:] = [r for r in retired if r.is_running()]
        everyone = entries + retired

        now = datetime.now()

        # Entries that are due go into the queue, and their schedule moves on
        for e in entries:
            if e.fire_at <= now:
                if e.is_running() or e in pending:
                    log(f"{e.script.name} still running or queued, skipping this run", 2)
                else:
                    e.pending_slot = e.nominal(e.n)
                    pending.append(e)
                    if (b := e.blocked_by(everyone)):
                        log(f"{e.script.name} queued, group '{e.group}' busy ({b.script.name})", 2)
                e.advance()

        # 2. Start whatever can start, oldest first
        for e in list(pending):
            if not e.blocked_by(everyone):
                pending.remove(e)
                try:
                    e.start()
                except Exception as ex:
                    log(f"could not start {e.script.name}: {ex}", 1)
        
        # 3. Sleep until the next slot, a finished script, or a stop signal
        nxt = min((e.fire_at for e in entries), default=None)
        wait = MAX_SLEEP if nxt is None else (nxt - datetime.now()).total_seconds()
        wake.wait(timeout=max(0.0, min(wait, MAX_SLEEP)))
        wake.clear()

    log("shutting down")


if __name__ == "__main__":
    main()