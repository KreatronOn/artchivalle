import sys
from spotify_archive_common import (
    COOKIE_FILE, COOKIE_ERR, load_state, save_list, write_missing, rebuild_playlists, find_in_pool, apply_metadata, log,
    show_errors, extract_meta_from_file, run_spotdl_download, backup_state
)

log("Retrying tracks with cookie file")

state = load_state()
ids = state["songs"]
playlists = state["playlists"]

retrys:list = []

if not COOKIE_FILE.exists():
    log(f"Cookies file '{COOKIE_FILE}' not found! Cannot retry cookie-restricted tracks.", 1)
    sys.exit(1)

for key, value in ids.items():
    if value["status"] == "no_audio":
        error_msg = value.get("error_msg", "")
        if any(err in error_msg for err in COOKIE_ERR):
            retrys.append(key)

log(f"Found {len(retrys)} track(s) to retry with cookies.")

success_count = 0
for track_id in retrys:
    info = ids[track_id]
    name = f"{info['artist']} - {info['title']}"
    log(f"Retrying with cookies: {name}")

    existing_file = find_in_pool(track_id)
    meta = info.get("metadata") or (extract_meta_from_file(existing_file, info) if existing_file else None)

    if not meta:
        log(f"Skipping {track_id}: No metadata available.", 2)
        continue

    url = f"https://open.spotify.com/track/{track_id}"
    
    # Run download with the cookie file
    result = run_spotdl_download(url)
    
    path = find_in_pool(track_id)
    if path is not None:
        metadata_applied = False
        success_count += 1
        try:
            apply_metadata(path, meta)
            metadata_applied = True
            log(f"Successfully recovered: {name}")
        except Exception as e:
            log(f"Downloaded, but metadata application failed: {e}", 2)

        ids[track_id]["path"] = path.as_posix()
        ids[track_id]["status"] = "downloaded"
        ids[track_id].pop("error_msg", None)
        if metadata_applied:
            ids[track_id].pop("metadata", None)
        else:
            ids[track_id]["status"] += "_nmeta"

        save_list(ids, playlists)
    else:
        output = (result.stdout + result.stderr).strip()
        log(f"Retry failed: {output[-300:]}", 2)

log(f"Finished cookie retry round: {success_count} succeeded out of {len(retrys)}.")

write_missing(ids)

rebuild_playlists(ids, playlists)

show_errors()

backup_state()