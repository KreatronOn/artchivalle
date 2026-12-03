import re
import sys
from pathlib import Path

from tiktok_archive_common import (OUT_DIR, load_state, save_state,
                                   video_id, looks_like_slideshow, now)

APPLY = "--apply" in sys.argv
OLD_NOTE = "suspected slideshow, photo download failed"

state = load_state()

# 1. audio-only files directly in the output folder
bad_files = {}                       # video id -> files
for f in sorted(Path(OUT_DIR).iterdir()):
    if f.is_file() and f.suffix.lower() in {".mp4", ".webm", ".mov", ".m4a", ".mp3"}:
        m = re.search(r"\d{15,}", f.name)
        if m and looks_like_slideshow(f):
            bad_files.setdefault(m.group(), []).append(f)

# 2. completed entries saved with the old note
noted_ids = {video_id(l) for l, e in state["completed"].items() if e.get("note") == OLD_NOTE}

bad_ids = set(bad_files) | noted_ids
wrong = [l for l in state["completed"] if video_id(l) in bad_ids]

print(f"{len(wrong)} completed entries are really audio-only:")
for l in wrong:
    print("  ", l)
n_files = sum(len(v) for v in bad_files.values())
print(f"{n_files} audio files would be deleted.")

if not APPLY:
    print("Dry run. Run again with --apply to move them to 'failed' and delete the files.")
    raise SystemExit

for l in wrong:
    state["completed"].pop(l)
    state["failed"][l] = {"time": now(), "error": "Slideshow detected but the photo download failed (audio-only file deleted)"}
save_state(state)

for files in bad_files.values():
    for f in files:
        f.unlink(missing_ok=True)
print(f"Moved {len(wrong)} entries to 'failed', deleted {n_files} files.")