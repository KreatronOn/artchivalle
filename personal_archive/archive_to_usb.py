#!/usr/bin/env python3
import getpass
import json
import subprocess
import time
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path

from archive_personal_common import check_password, PASSWORD_FILE, log

USER = getpass.getuser()
MOUNT_ROOTS = (f"/media/{USER}/", f"/run/media/{USER}/")
CONFIG_NAME = "backup.json"
POLL_SECONDS = 3
POPUP_TIMEOUT_MS = 60_000
# filesystems that don't support unix permissions/symlinks
NON_POSIX_FS = {"vfat", "exfat", "ntfs", "ntfs3", "fuseblk"}

def notify(title, msg):
    subprocess.run(["notify-send", title, msg], check=False)

def mounted_drives():
    drives = {}
    with open("/proc/mounts") as f:
        for line in f:
            dev, mp, fstype, *_ = line.split()
            mp = mp.replace("\\040", " ")  # spaces in labels
            if mp.startswith(MOUNT_ROOTS):
                drives[mp] = fstype
    return drives

def load_config(mount_point):
    path = Path(mount_point) / CONFIG_NAME
    if not path.is_file():
        return None
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        notify("USB backup", f"Bad {CONFIG_NAME}: {e}")
        return None
    if not cfg.get("enabled", True) or not cfg.get("jobs"):
        return None
    return cfg

def ask_yes_no(title, text):
    result = {"yes": False}
    root = tk.Tk()
    root.title(title)
    root.attributes("-topmost", True)

    def yes(_=None):
        result["yes"] = True
        root.destroy()

    def no(_=None):
        root.destroy()

    tk.Label(root, text=text, justify="left", padx=20, pady=15).pack()
    frame = tk.Frame(root)
    frame.pack(pady=(0, 15))
    tk.Button(frame, text="Yes (Y)", width=10, command=yes).pack(side="left", padx=5)
    no_btn = tk.Button(frame, text="No (N / Enter)", width=14, command=no)
    no_btn.pack(side="left", padx=5)

    for key in ("<y>", "<Y>"):
        root.bind(key, yes)
    for key in ("<n>", "<N>", "<Return>", "<Escape>"):
        root.bind(key, no)

    root.after(150, lambda: (root.focus_force(), no_btn.focus_set()))
    root.after(POPUP_TIMEOUT_MS, no)
    root.mainloop()
    return result["yes"]

def run_backup(mount_point, fstype, cfg):
    drive = Path(mount_point).resolve()
    log_path = drive / "backup-log.txt"
    failures = 0

    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== {datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        for job in cfg["jobs"]:
            src = Path(job["source"]).expanduser()
            dest = (drive / job["dest"]).resolve()

            # the destination must stay inside the drive
            if dest != drive and drive not in dest.parents:
                log.write(f"SKIP {job['dest']}: outside the drive\n")
                failures += 1
                continue
            if not src.exists():
                log.write(f"SKIP {src}: source not found\n")
                failures += 1
                continue

            dest.mkdir(parents=True, exist_ok=True)
            flags = ["-rt", "--modify-window=2"] if fstype in NON_POSIX_FS else ["-a"]
            cmd = ["rsync", *flags, "--stats"]
            if job.get("mirror"):
                cmd.append("--delete")
            for pattern in job.get("exclude", []):
                cmd += ["--exclude", pattern]
            cmd += [f"{src}/" if src.is_dir() else str(src), f"{dest}/"]

            log.write(f"$ {' '.join(cmd)}\n")
            log.flush()
            rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
            if rc != 0:
                log.write(f"rsync exited with code {rc}\n")
                failures += 1

    subprocess.run(["sync"], check=False)
    if failures:
        notify("USB backup", f"Finished with {failures} problem(s). See backup-log.txt on the drive.")
    else:
        notify("USB backup", "Backup finished. You can eject the drive.")

def handle_drive(mount_point, fstype):
    cfg = load_config(mount_point)

    if cfg is None:
        return
    
    if not PASSWORD_FILE.is_file():
        notify("USB backup", "No password set. Run set_password.py first.")
        return
    stored = PASSWORD_FILE.read_text().strip()

    password = cfg.get("password")
    try:
        ok = isinstance(password, str) and check_password(password, stored)
    except Exception:  # corrupt hash file, bad base64, etc.
        ok = False

    if not ok:
        log("nuh uh uh", fin="")
        sys.exit(1)

    lines = [f"  {j['source']}  →  {j['dest']}" + ("  (mirror)" if j.get("mirror") else "")
             for j in cfg["jobs"]]
    text = f"Drive: {Path(mount_point).name}\n\nRun backup?\n\n" + "\n".join(lines)
    if ask_yes_no("USB backup", text):
        run_backup(mount_point, fstype, cfg)

def main():
    seen = set()
    while True:
        current = mounted_drives()
        for mp, fstype in current.items():
            if mp not in seen:
                seen.add(mp)
                handle_drive(mp, fstype)
        seen.intersection_update(current)  # forget unplugged drives, so a replug prompts again
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()