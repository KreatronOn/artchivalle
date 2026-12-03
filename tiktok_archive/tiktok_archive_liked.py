import yt_dlp

from tiktok_archive_common import (
    ERR_LEN_CAP, username, know_likes_stop, max_liked_videos,
    load_state, known_ids, video_id, process_links, log, show_errors, backup_state
)

LIKED_URL = f"https://www.tiktok.com/@{username}/liked"

log("Starting download from cookie")

state = load_state()
known = known_ids(state)

list_opts = {
    "quiet": True,
    "extract_flat": True,
    "lazy_playlist": True,
}

links = []
known_streak = 0
scanned = 0
try:
    with yt_dlp.YoutubeDL(list_opts) as ydl:
        info = ydl.extract_info(LIKED_URL, download=False)
        for e in info.get("entries") or []:
            if not e or not e.get("url"):
                continue
            scanned += 1
            if video_id(e["url"]) in known:
                known_streak += 1
                if known_streak >= know_likes_stop:
                    break
            else:
                known_streak = 0
                links.append(e["url"])
            if scanned >= max_liked_videos:
                log(f"Hit the scan limit of {max_liked_videos}, stopping the scan.")
                break
except yt_dlp.utils.DownloadError as ex:
    log(f"Could not read the liked tab: {str(ex)[:ERR_LEN_CAP]}", 1)
    raise SystemExit(1)

if scanned == 0:
    log("The liked tab returned no videos (extractor broken or cookies expired?).", 1)
    raise SystemExit(1)
log(f"Scanned {scanned} likes, {len(links)} new.")

process_links(links, state)

show_errors()

backup_state()