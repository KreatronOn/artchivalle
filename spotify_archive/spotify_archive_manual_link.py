import shutil
import json
import sys
from spotify_archive_common import (
    pool, MISSING_LINK, REMOVED, load_state, save_list, write_missing, rebuild_playlists, find_in_pool, pool_filename, apply_metadata, log,
    show_errors, download_with_custom_url, extract_meta_from_file, save_missing_links, backup_state
)

log("Downloading tracks from provided links")

if not MISSING_LINK.exists():
    log("Missing links file not found", 1)
    sys.exit(1)
with open(MISSING_LINK, "r", encoding="UTF-8") as f:
    missing = json.load(f)

# Load state
state = load_state()
ids = state["songs"]
playlists = state["playlists"]

#for loop with these track_id and url
for id, link in list(missing.get("tracks", {}).items()):
    track_id = id
    url = link

    info = ids.get(track_id)
    if not info:
        log(f"Track ID '{track_id}' not found in songs.json.", 2)
        continue

    existing_file = find_in_pool(track_id)
    fixing_downloaded = existing_file is not None
    if fixing_downloaded:
        log(f"Notice: Track {track_id} is already in the pool (fixing audio)", 2)
        meta = info.get("metadata") or extract_meta_from_file(existing_file, info)
    else:
        meta = info.get("metadata")

    if not meta:
        log(f"Couldn't find metadata for track {track_id}", 2)
        continue

    backup = None
    if existing_file is not None:
        REMOVED.mkdir(exist_ok=True)
        backup = REMOVED / existing_file.name
        shutil.move(str(existing_file), str(backup))

    try:
        success, output_msg = download_with_custom_url(url, track_id)
    except Exception as e:
        success, output_msg = False, str(e)
    new_file = find_in_pool(track_id)

    if new_file is None:
        log(f"Download failed: {output_msg[-300:]}", 1)
        if backup is not None:
            shutil.move(str(backup), str(existing_file))      # keep the old audio, keep its status
        else:
            ids[track_id]["error_msg"] = f"Download failed: {output_msg[-500:]}"
            ids[track_id]["status"] = "no_audio"
            save_list(ids, playlists)
        continue

    metadata_applied = False
    try:
        apply_metadata(new_file, meta)
        metadata_applied = True
    except Exception as e:
        log(f"Metadata failed for {track_id}: {e}", 2)

    dest = pool / pool_filename(meta, track_id, new_file.suffix)
    if dest != new_file:
        shutil.move(str(new_file), str(dest))

    # Update state and rebuild artifacts
    ids[track_id]["path"] = dest.as_posix()
    ids[track_id]["status"] = "downloaded"
    ids[track_id].pop("error_msg", None)
    if metadata_applied:
        ids[track_id].pop("metadata", None)
    else:
        ids[track_id]["status"] += "_nmeta"

    save_list(ids, playlists)
    missing["tracks"].pop(track_id, None)
    save_missing_links(missing)

    log(f"Successfully downloaded: {new_file}")

write_missing(ids)

rebuild_playlists(ids, playlists)

show_errors()

backup_state()