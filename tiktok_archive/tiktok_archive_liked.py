import yt_dlp

from tiktok_archive_common import (
    ERR_LEN_CAP, COOKIE_CAREFULL_PATH,
    load_state, known_ids, process_links, log, show_errors, backup_state, get_new_liked_tiktoks
)

log("Starting download from cookie")

if not COOKIE_CAREFULL_PATH.exists():
    log(f"Cookie file {COOKIE_CAREFULL_PATH} not found. Refresh the cookies first.", 1)
    raise SystemExit(1)
if "sessionid" not in COOKIE_CAREFULL_PATH.read_text(encoding="utf-8", errors="ignore"):
    log("No 'sessionid' in the cookie file, the login may have expired.", 2) 

state = load_state()
known = known_ids(state)

log("Scanning liked videos via browser automation...")

try:
    links = get_new_liked_tiktoks(known_urls=known)
except Exception as ex:
    log(f"Could not read the liked tab: {str(ex)[:ERR_LEN_CAP]}", 1)
    raise SystemExit(1)

if not links:
    log("No new liked videos found.", 3)
    raise SystemExit(1)

for i in links:
    print("\t"+i)

log(f"Found {len(links)} new liked videos to process.")

process_links(links, state)

show_errors()

backup_state()