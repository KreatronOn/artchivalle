import traceback
import shutil

from spotify_archive_common import (
    POOL, MANUAL,
    find_in_pool, load_state, save_list, write_missing, show_errors,
    rebuild_playlists, pool_filename, apply_metadata, log
)

##########################################################

MANUAL.mkdir(exist_ok=True)

AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".flac", ".ogg", ".wav"}

files = sorted(
    f for f in MANUAL.iterdir()
    if f.is_file() and f.suffix.lower() in AUDIO_EXTS
)

log(f"Manual import: {len(files)} file(s) in {MANUAL}")
if not files:
    log("Nothing to import", 2)
    raise SystemExit

imported = 0

state = load_state()
ids = state["songs"]
playlists = state["playlists"]

for file in files:
    track_id = file.stem
    info = ids.get(track_id)

    if info is None:
        log(f"skipping (id not in songs.json): {file.name}", 2)
        continue
    if info["status"] != "no_audio" or "metadata" not in info:
        log(f"skipping (not a no_audio track): {file.name}", 2)
        continue

    try:
        if find_in_pool(track_id) is not None:
            log(f"skipping (already in pool): {file.name}", 2)
            continue

        apply_metadata(file, info["metadata"])

        new_name = pool_filename(info["metadata"], track_id, file.suffix)
        dest = POOL / new_name
        shutil.move(str(file), str(dest))

        ids[track_id]["path"] = dest.as_posix()
        ids[track_id]["status"] = "downloaded"
        info.pop("error_msg", None)
        info.pop("metadata", None)

        save_list(ids, playlists)

        log(f"imported: {file.name} -> {dest.name}")
        imported += 1
    except Exception:
        log(f"failed: {file.name}", 2)
        traceback.print_exc()

log(f"Imported {imported} of {len(files)} file(s)")

write_missing(ids)

rebuild_playlists(ids, playlists)

show_errors()