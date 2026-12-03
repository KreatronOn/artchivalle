import traceback
import shutil

from spotify_archive_common import (
    pool, MANUAL,
    find_in_pool, load_state, save_list, write_missing, show_errors,
    rebuild_playlists, pool_filename, apply_metadata, log, extract_meta_from_file, backup_state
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

    status = info.get("status") or ""
    if status != "no_audio" and not status.startswith("downloaded"):
        log(f"skipping (track status is '{status}'): {file.name}", 2)
        continue

    try:
        existing_file = find_in_pool(track_id)
        if existing_file is not None:
            log(f"Notice: Track {track_id} is already in the pool. Replacing with manual file", 2)
        
        meta = info.get("metadata")
        if not meta and existing_file is not None:
            meta = extract_meta_from_file(existing_file, info)

        if not meta:
            log(f"skipping (no metadata available for {track_id}): {file.name}", 2)
            continue

        apply_metadata(file, meta)

        new_name = pool_filename(meta, track_id, file.suffix)
        dest = pool / new_name

        shutil.move(str(file), str(dest))
        if existing_file is not None and existing_file != dest and existing_file.exists():
            existing_file.unlink()    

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

backup_state()