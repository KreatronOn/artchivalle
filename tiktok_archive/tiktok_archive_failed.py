import argparse
import json
import time

from tiktok_archive_common import (
    STATE_FILE, RESOLVED_ERR, COOKIE_ERR, COOKIE_CARELESS_PATH, EXPORT_FILE,
    load_state, clear_error, process_links, log, show_errors, backup_state, load_tiktok_export
)

parser = argparse.ArgumentParser(description="Retry resolved TikTok downloads.")
parser.add_argument("--try", action="store_true", dest="run_try", help="Execute the download process")
parser.add_argument("--try-cookies", action="store_true", dest="run_cookies",
                    help="Also retry login-related errors using the cookie file")
args = parser.parse_args()

################################################################

if not STATE_FILE.exists():
    log(f"State file {STATE_FILE} not found.", 1)
    exit(1)
with open(STATE_FILE, "r", encoding="UTF-8") as f:
    done:dict = json.load(f)

failed:dict = done["failed"]
log(f"Total failed items found in state: {len(failed)}")

################################################################ normal

rfailed:list = []
for key, value in failed.items():
    cleared_error:str = clear_error(value["error"])
    if cleared_error in RESOLVED_ERR:
        dat:list = []
        dat.append(cleared_error)
        dat.append(key)
        rfailed.append(dat)

m_resolved_links:list = []
log("Retrying download of:")
for i in range(len(rfailed)):
    m_resolved_links.append(rfailed[i][1])

    print("\t---===============+================---")
    print("\t"+rfailed[i][1])
    print("\tLast error:")
    print("\t\t"+rfailed[i][0])

if args.run_try:
    if not m_resolved_links:
        log("No resolved links to process.", 2)
    else:
        start_time = time.time()

        state = load_state()
        data = load_tiktok_export()        

        if data is not None:
            likes = data["Likes and Favorites"]["Like List"]["ItemFavoriteList"]
            like_dates = {i["link"]: i["date"][:10].replace("-", "") for i in likes}

            process_links(m_resolved_links, state, like_dates=like_dates, retry_failed_only=True)
        else:
            process_links(m_resolved_links, state, retry_failed_only=True)

################################################################ cookie

if args.run_cookies and not COOKIE_CARELESS_PATH.exists():
    log("no cookie file", 1)
    exit(1)

cook_rfailed:list = []
for key, value in failed.items():
    cleared_error:str = clear_error(value["error"])
    if cleared_error in COOKIE_ERR:
        dat:list = []
        dat.append(cleared_error)
        dat.append(key)
        cook_rfailed.append(dat)

cook_m_resolved_links:list = []
log("Retrying download, with cookie, of:")
for i in range(len(cook_rfailed)):
    cook_m_resolved_links.append(cook_rfailed[i][1])

    print("\t---===============+================---")
    print("\t"+cook_rfailed[i][1])
    print("\tLast error:")
    print("\t\t"+cook_rfailed[i][0])

if args.run_cookies:
    if not cook_m_resolved_links:
        log("No resolved links to process.", 2)
    else:
        start_time = time.time()

        state = load_state()
        data = load_tiktok_export()        

        if data is not None:
            likes = data["Likes and Favorites"]["Like List"]["ItemFavoriteList"]
            like_dates = {i["link"]: i["date"][:10].replace("-", "") for i in likes}

            process_links(cook_m_resolved_links, state, like_dates=like_dates, retry_failed_only=True, cookie_file=COOKIE_CARELESS_PATH)
        else:
            process_links(cook_m_resolved_links, state, retry_failed_only=True, cookie_file=COOKIE_CARELESS_PATH)

if not (args.run_try or args.run_cookies):
    log("[Dry Run] Found matching links above. Run your script with '--try' to execute downloads.", 2)

show_errors()

backup_state()