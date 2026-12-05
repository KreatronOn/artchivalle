import yt_dlp
import shutil
from pathlib import Path

from tiktok_archive_common import (
    ERR_LEN_CAP, username, max_liked_videos, fav_dir, FAV_URL,
    load_state, save_state, known_ids, video_id, process_links, log, show_errors, backup_state
)

log("Starting download of favorites")

state = load_state()
known = known_ids(state, True)

################################################################################ downloading new ones

list_opts = {
    "quiet": True,
    "extract_flat": True,
    "lazy_playlist": True,
}

current_fav_ids = set()
links = []
scanned = 0

try:
    with yt_dlp.YoutubeDL(list_opts) as ydl:
        info = ydl.extract_info(FAV_URL, download=False)
        for e in info.get("entries") or []:
            if not e or not e.get("url"):
                continue
            scanned += 1
            url = e["url"]
            vid = video_id(url)
            current_fav_ids.add(vid)
            
            if vid not in known:
                links.append(url)
                
            if scanned >= max_liked_videos:
                log(f"Hit the scan limit of {max_liked_videos}, stopping the scan.", 3)
                break
except yt_dlp.utils.DownloadError as ex:
    log(f"Could not read the favorites tab: {str(ex)[:ERR_LEN_CAP]}", 1)
    raise SystemExit(1)

if scanned == 0:
    log("The favorites tab returned no videos (extractor broken or cookies expired?).", 1)
    raise SystemExit(1)

log(f"Scanned {scanned} favorites, {len(links)} new to download.")

process_links(links, state, favourites=True)

################################################################################ removing favourites

# Handle removed / un-favorited items:
# Check completed items in state whose video ID is no longer present in current_fav_ids
if scanned >= max_liked_videos:
    log("Scan limit reached. Skipping favorites removal check to protect archived files.", 1)
    exit(1)

completed_links = list(state["completed_fav"].keys())
removed_count = 0
output_path = Path(fav_dir)
removed_dir = output_path / "_removed"

for link in completed_links:
    vid = video_id(link)
    if vid not in current_fav_ids:
        removed_count += 1
        log(f"Item {vid} no longer in favorites. Moving to _removed folder.")
        
        # Locate and move corresponding files/folders in fav_dir matching the video ID
        for item in output_path.iterdir():
            if item != removed_dir and (item.name.startswith(f'"{vid}":') or item.name.startswith(f"{vid}:") or vid in item.name):
                removed_dir.mkdir(parents=True, exist_ok=True)
                target_dest = removed_dir / item.name
                if target_dest.exists():
                    if target_dest.is_dir():
                        shutil.rmtree(target_dest)
                    else:
                        target_dest.unlink()
                item.rename(target_dest)
        
        # Remove from completed state tracking since it's no longer an active favorite
        state["completed_fav"].pop(link, None)

if removed_count > 0:
    save_state(state)
    log(f"Moved {removed_count} un-favorited items to {removed_dir}")

################################################################################ retrying favourites

failed:list = list(state["failed_fav"].keys())

process_links(failed, state, favourites=True, retry_failed_only=True)



show_errors(True)

backup_state()