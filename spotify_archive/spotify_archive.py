import sys
import shutil

from spotify_archive_common import (
    REMOVED, playlists_td, pool, max_failed,
    find_in_pool, find_in_removed, save_list, write_missing, rebuild_playlists, log, load_state, show_errors,
    get_playlist_songs, download_track, backup_state
)

########################################################## create download list and playlists

log("Starting spotify playlist archive")

lists_old = load_state()

ids:dict = {}
playlists:dict = {}
meta:dict = {}
for key, link in playlists_td.items():
    playlists[key] = []
    log(f"Getting playlist: {key}")
    
    songs = get_playlist_songs(link)
    old_count = len(lists_old["playlists"].get(key, []))
    if not songs and old_count:
        log(f"Playlist '{key}' came back empty but had {old_count} tracks last time, aborting", 1)
        sys.exit(1)

    songs.sort(key=lambda s: s["list_position"])
    for song in songs:
        playlists[key].append(song["song_id"])
        
        if song["song_id"] not in ids:
            ids[song["song_id"]] = {
                "artist": song["artist"],
                "title": song["name"],
                "path": None,
                "status": "to_down",
                "cover_url": song.get("cover_url"),
            }

            meta[song["song_id"]] = song


log("Checking current state with previous one")

for track_id, info in lists_old["songs"].items():
    if track_id in ids:
        continue

    path = find_in_pool(track_id)
    if path is not None:
        REMOVED.mkdir(exist_ok=True)
        shutil.move(str(path), str(REMOVED / path.name))

        ids[track_id] = {
            "artist": info["artist"],
            "title": info["title"],
            "path": (REMOVED / path.name).as_posix(),
            "status": "deleted",
            "cover_url": info.get("cover_url")
        }
            
        log("moved to _removed: "+info["artist"]+" - "+info["title"])
            
    if info["status"] == "deleted":
        ids[track_id] = info 

########################################################## download songs

log("Starting song download")
stats = {"downloaded": 0, "failed": 0, "restored": 0}
failed = 0
for key in ids:
    if ids[key]["status"] == "deleted":
        continue

    if failed >= max_failed:
        log("exceeded max fails in a row, shuting down", 1)
        break

    name = f"{ids[key]['artist']} - {ids[key]['title']}"
    attempted = False
    try:
        path = find_in_pool(key)
        if path is None:
            old = find_in_removed(key)
            if old is not None:
                shutil.move(str(old), str(pool / old.name))
                path = pool / old.name
                stats["restored"] += 1
                log(f"Restored from _removed: {name}")
        if path is None:
            attempted = True
            log(f"downloading: {name}")
            path, err = download_track(key)
            if path is None:
                ids[key]["error_msg"] = err
                ids[key]["metadata"] = meta[key]
                log(f"failed: {name}\n{err}", 1)
                stats["failed"] += 1
            else:
                log(f"done: {name}")
                stats["downloaded"] += 1
        failed = 0
    except Exception as e:
        log(f"unexpected error on {name}: {e}", 1)
        path = None
        attempted = True
        ids[key]["error_msg"] = f"unexpected error: {e}"
        ids[key]["metadata"] = meta[key]
        stats["failed"] += 1

        failed += 1

    if path is not None:
        ids[key]["path"] = path.as_posix()
        old_info = lists_old["songs"].get(key, {})
        if old_info.get("status") == "downloaded_nmeta" and not attempted:
            ids[key]["status"] = "downloaded_nmeta"
            if "metadata" in old_info:
                ids[key]["metadata"] = old_info["metadata"]
        else:
            ids[key]["status"] = "downloaded"
    else:
        ids[key]["status"] = "no_audio"

    if attempted:
        save_list(ids, playlists)

save_list(ids, playlists)

log(f"Finished downloading: {stats['downloaded']} downloaded, {stats['failed']} failed, {stats['restored']} restored")

write_missing(ids)

########################################################## create .m3u8 files

rebuild_playlists(ids, playlists)

show_errors()

backup_state()