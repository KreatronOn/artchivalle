import json
import os
import random
import re
import subprocess
import time
import shutil
import sys
import tempfile
from playwright.sync_api import sync_playwright
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import yt_dlp

# Get the parent directory (one level up) and add it to sys.path
parent_dir = Path(__file__).resolve().parent.parent
sys.path.append(str(parent_dir))
from archive_common import log, COOKIE_CARELESS_PATH, COOKIE_CAREFULL_PATH

DEBUG = False

REQUIRED_TOOLS = ["ffmpeg", "ffprobe", "gallery-dl"]

BASE_DIR = Path(__file__).resolve().parent
SETTINGS = BASE_DIR / "settings.json"
SETTINGS_TEMPLATE = BASE_DIR / "settings_default.json"
EXPORT_FILE = BASE_DIR / "user_data_tiktok.json"


if not SETTINGS.exists():
    log("Created settings.json, edit it and run again.", 3)
    shutil.copy(SETTINGS_TEMPLATE, SETTINGS)
    sys.exit(1)
with open(SETTINGS, "r", encoding="UTF-8") as f:
    settings = json.load(f)

out_dir_setting = settings["output_path"]
out_dir = str(BASE_DIR / out_dir_setting) if not Path(out_dir_setting).is_absolute() else out_dir_setting
fav_dir_setting = settings.get("favourites_path", "tiktoks_favorites")
fav_dir = str(BASE_DIR / fav_dir_setting) if not Path(fav_dir_setting).is_absolute() else fav_dir_setting
username = settings["username"]
base_wait = settings["base_wait"]
delta_wait = settings["delta_wait"]
max_per_run = settings["max_downloads_per_run"]
max_consecutive_fails = settings["max_consecutive_fails"]
know_likes_stop = settings["stop_after_x_known_liked_videos"]
max_liked_videos = settings["max_scaned_liked_videos"]

ytdlp_retries = settings["retries"]
ytdlp_fragment_retries = settings["fragment_retries"]
ytdlp_ratelimit = settings["ratelimit"]


STATE_FILE = BASE_DIR / "done.json"
BACKUP_ARCHIVE = BASE_DIR / "backups.7z"

AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".opus", ".ogg"}

ERR_LEN_CAP = 400
KNOWN_ERR = [
    #retry after some update
    "Your IP address is blocked from accessing this post",
    "Video not available, status code 10240;",
    "Video not available, status code 10231;",
    "You do not have permission to view this post. Log into an account that has access. Use --cookies-from-browser or --cookies for the authentication.",
    #retry when with cookies
    "This post may not be comfortable for some audiences. Log in for access. Use --cookies-from-browser or --cookies for the authentication.",
    #retry
    "Video not available, status code 10101;",
    "[downloader.http][warning] '404 Not Found'",
    "[downloader.http][warning] NameResolutionError: Failed to resolve 'p16-common-sign.tiktokcdn-eu.com' ([Errno -2] Name or service not known)",
    "[tiktok][info] No results for https://www.tiktok.com",
    "Slideshow detected but the photo download failed (audio-only file deleted)",
    "Unable to download webpage: Failed to perform, curl: (6) Could not resolve host: www.tiktok.com",
    "Unable to download webpage: Failed to perform, curl: (28) Connection timed out after",
    "Unable to download webpage: Failed to perform, curl: (35) TLS connect error: error:10000438:SSL",
    "Failed to resolve 'sf16-music.tiktokcdn-eu.com' ([Errno -2] Name or service not known)",
    "No video formats found!",
    #unsorted
]
RESOLVED_ERR = [
    "[K] Video not available, status code 10101;",
    "[K] [downloader.http][warning] '404 Not Found'",
    "[K] [downloader.http][warning] NameResolutionError: Failed to resolve 'p16-common-sign.tiktokcdn-eu.com' ([Errno -2] Name or service not known)",
    "[K] [tiktok][info] No results for https://www.tiktok.com",
    "[K] Slideshow detected but the photo download failed (audio-only file deleted)",
    "[K] Unable to download webpage: Failed to perform, curl: (6) Could not resolve host: www.tiktok.com",
    "[K] Unable to download webpage: Failed to perform, curl: (28) Connection timed out after",
    "[K] Unable to download webpage: Failed to perform, curl: (35) TLS connect error: error:10000438:SSL",
    "[K] Failed to resolve 'sf16-music.tiktokcdn-eu.com' ([Errno -2] Name or service not known)",
    "[K] No video formats found!",
]
COOKIE_ERR = [
    "[K] This post may not be comfortable for some audiences. Log in for access. Use --cookies-from-browser or --cookies for the authentication.",
]


def clear_error(msg:str) -> str:
    for known in KNOWN_ERR:
        if known in msg:
            return "[K] "+known
    return "[U] "+msg

def load_state() -> dict:
    if STATE_FILE.exists():
        log(f"Loading state file from {STATE_FILE}...")
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
            state.setdefault("completed_fav", {})
            state.setdefault("failed_fav", {})
            return state
    log(f"State file {STATE_FILE} not found. Initializing empty state.", 3)
    return {"completed": {}, "failed": {}, "completed_fav": {}, "failed_fav": {}}

def save_state(state: dict, logg:bool = False):
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)

    if logg:
        log(f"State save successful, ({len(state.get('completed', {}))} completed).")

def now() -> str:
    return datetime.now().isoformat(timespec="seconds")

def video_id(link: str) -> str:
    m = re.search(r"(\d{15,})", link)
    return m.group(1) if m else link

def known_ids(state: dict, favourites: bool = False) -> set:
    keys = ("completed_fav", "failed_fav") if favourites else ("completed", "failed")
    return {video_id(l) for k in keys for l in state.get(k, {})}

def looks_like_slideshow(path) -> bool:
    """True only if the download is audio-only (no real video stream)."""
    path = Path(path)
    if path.suffix.lower() in AUDIO_EXTS:
        return True
    # an .mp4 can also hold only audio, so ask ffprobe which streams the file has
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v",
         "-show_entries", "stream=index:stream_disposition=attached_pic",
         "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        return False                      # unreadable file: don't guess
    try:
        streams = json.loads(result.stdout).get("streams", [])
    except json.JSONDecodeError:
        log(f"ffprobe check failed for {path} (return code {result.returncode}). Assuming video.", 2)
        return False
    # a cover image embedded in an audio file shows up as a "video" stream, so ignore those
    real_video = [s for s in streams if not s.get("disposition", {}).get("attached_pic")]
    return len(real_video) == 0

def _natural_key(p: Path):
    # sorts "2" before "10", whatever padding gallery-dl uses
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]

def download_photo_post(uploader: str, vid: str, folder_name: str, cookie_file=None,
                        url: str | None = None, base_dir: str | None = None) -> tuple[bool, str | None]:
    """Download a photo post into <folder_name>/ as 0.<audio ext>, 1.jpg, 2.jpg, ..."""
    if url is None:                                                       # NEW
        if not uploader:
            return False, "no url"
        url = f"https://www.tiktok.com/@{uploader}/photo/{vid}"

    log(f"Starting photo post download for ID {vid}")
    
    base = Path(base_dir or out_dir)
    target = base / folder_name
    tmp = base / (folder_name + ".part")
    shutil.rmtree(tmp, ignore_errors=True)       # leftovers from a crashed run
    tmp.mkdir(parents=True, exist_ok=True)

    cmd = ["gallery-dl", "-D", str(tmp), url]
    if cookie_file:
        cmd[1:1] = ["--cookies", cookie_file]
    result = subprocess.run(cmd, capture_output=True, text=True)

    files = sorted((f for f in tmp.iterdir() if f.is_file()), key=_natural_key)
    if result.returncode != 0 or not files:
        err_msg = (result.stderr or result.stdout).strip()
        log(f"gallery-dl failed for {vid}: {(result.stderr or result.stdout).strip()[:ERR_LEN_CAP]}", 1)
        shutil.rmtree(tmp, ignore_errors=True)
        return False, err_msg

    audio = [f for f in files if f.suffix.lower() in AUDIO_EXTS]
    images = [f for f in files if f.suffix.lower() not in AUDIO_EXTS]

    target.mkdir(parents=True, exist_ok=True)
    for k, f in enumerate(audio):                 # normally exactly one
        name = "0" if k == 0 else f"0_{k}"
        f.rename(target / f"{name}{f.suffix.lower()}")
    for i, f in enumerate(images, 1):
        f.rename(target / f"{i}{f.suffix.lower()}")
    shutil.rmtree(tmp, ignore_errors=True)

    log(f"Successfully downloaded {len(files)} files for photo post {vid}.")

    return True, None

def check_tools():
    missing = [t for t in REQUIRED_TOOLS if shutil.which(t) is None]
    if missing:
        log(f"Missing tools: {', '.join(missing)}. Install them before running.")
        raise SystemExit(f"Missing tools: {', '.join(missing)}. Install them before running.")

def show_errors(favourites: bool = False):
    state_data = load_state()
    failed = state_data["failed_fav"] if favourites else state_data["failed"]
    counts = Counter(clear_error(v["error"]) for v in failed.values())
    log("Errors:")
    for err, n in counts.most_common():
        print("\t---------------------------------")
        print("\t" + err)
        print("\t" + str(n))

def process_links(links: list, state: dict, cookie_file: str | None = None,
                  like_dates: dict | None = None, retry_failed_only: bool = False,
                  favourites:bool | None = False):
    """Unified function to download links or retry previously failed ones."""

    check_tools()
    
    log(f"Starting to process links")
    print(f"Links: {len(links)}")
    print(f"Redownloads: {retry_failed_only}")
    print("---------------")
    print(f"Currently completed: {len(state['completed'])}")
    print(f"Currently failed: {len(state['failed'])}")
    print()

    old_completed = len(state["completed"])
    old_failed = len(state["failed"])
    old_completed_fav = len(state["completed_fav"])
    old_failed_fav = len(state["failed_fav"])
    start_time = time.time()
    
    base_opts = {
        "trim_file_name": 500,
        "quiet": True,
        "noprogress": True,
        "retries": ytdlp_retries,
        "fragment_retries": ytdlp_fragment_retries,
        "windowsfilenames": False,  # Prevent forcing Windows-style character replacements
    }
    if ytdlp_ratelimit:
        base_opts["ratelimit"] = ytdlp_ratelimit
    if cookie_file:
        base_opts["cookiefile"] = cookie_file

    target_dir = fav_dir if favourites else out_dir      # near the top
    known = known_ids(state, favourites)  
    completed_ids = (
        {video_id(l) for l in state.get("completed_fav", {})}
        if favourites
        else {video_id(l) for l in state.get("completed", {})}
    )

    consecutive_fails = 0
    recent_fails = []
    attempted = 0

    for n, link in enumerate(links, 1):
        vid = video_id(link)

        if retry_failed_only:
            failed_dict = state["failed_fav"] if favourites else state["failed"]
            if link not in failed_dict:
                continue 
            if vid in completed_ids:
                continue
        else:
            if vid in known:
                continue

        if attempted >= max_per_run:
            log(f"Reached the cap of {max_per_run}, run again later.")
            break

        like_date = (like_dates or {}).get(link) or datetime.now().strftime("%Y%m%d")
        opts = {
            **base_opts,
            "outtmpl": f'{target_dir}/%(id)s.%(ext)s',
        }

        attempted += 1
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(link, download=True)
                path = ydl.prepare_filename(info)

            entry = {
                "time": now(),
                "like_date": like_date,
                "uploader": info.get("uploader", "NA"),
                "upload_date": info.get("upload_date", "NA"),
                "title": info.get("title", "NA"),
            }
            if looks_like_slideshow(path):
                folder_name = Path(path).stem
                success, gallery_err = download_photo_post(info.get("uploader"), vid, folder_name, cookie_file, base_dir=target_dir)
                if success:
                    Path(path).unlink(missing_ok=True)
                    entry["type"] = "photo"
                else:
                    log("Slideshow detected but the photo download failed (audio-only file deleted)", 2)
                    Path(path).unlink(missing_ok=True)
                    raise RuntimeError(f"gallery-dl error: {gallery_err}")
            else:
                entry["type"] = "video"

            if favourites:
                state["completed_fav"][link] = entry
                state["failed_fav"].pop(link, None)
            else:
                state["completed"][link] = entry
                state["failed"].pop(link, None)
                completed_ids.add(vid)

            known.add(vid)

            consecutive_fails = 0
            recent_fails.clear()

            log(f"[{n}/{len(links)}] OK     {link}")
        except (yt_dlp.utils.DownloadError, subprocess.SubprocessError, OSError, RuntimeError) as e:
            recovered = False
            gallery_err = None

            if "No video formats found" in str(e) and vid.isdigit():
                folder_name = vid
                success, gallery_err = download_photo_post(None, vid, folder_name, cookie_file, url=link, base_dir=target_dir)
                recovered = success

            if recovered:
                upload_date = datetime.fromtimestamp(int(vid) >> 32, tz=timezone.utc).strftime("%Y%m%d")
                recovery_entry = {
                    "time": now(),
                    "like_date": like_date,
                    "uploader": "NA",
                    "upload_date": upload_date,
                    "title": "NA",
                    "type": "photo"
                }
                if favourites:
                    state["completed_fav"][link] = recovery_entry
                    state["failed_fav"].pop(link, None)
                else:
                    state["completed"][link] = recovery_entry
                    state["failed"].pop(link, None)
                    completed_ids.add(vid)

                consecutive_fails = 0
                recent_fails.clear() 

                known.add(vid)
                log("Succesfull recover")
                log(f"[{n}/{len(links)}] OK     {link} (photo post)")
            else:
                consecutive_fails += 1
                recent_fails.append(link)

                err_to_save = gallery_err if gallery_err else str(e)
                if favourites:
                    state["failed_fav"][link] = {"time": now(), "error": err_to_save[:ERR_LEN_CAP]}
                else:
                    state["failed"][link] = {"time": now(), "error": err_to_save[:ERR_LEN_CAP]}
                log(f"[{n}/{len(links)}] FAILED {link}")

        save_state(state)

        if consecutive_fails >= max_consecutive_fails and not retry_failed_only:
            for l in recent_fails:
                if favourites:
                    state["failed_fav"].pop(l, None)
                else:
                    state["failed"].pop(l, None)
            save_state(state)
            log(f"{max_consecutive_fails} failures in a row, probably blocked. \
                \nRemoved them from 'failed' so they get retried next run. Stopping.", 1)
            break

        if attempted != len(links):
            wait = random.uniform(base_wait - delta_wait, base_wait + delta_wait)
            log(f"Waiting: {wait}")
            time.sleep(wait)

    log(f"Finished processing links")
    if favourites:
        print(f"New completed: {len(state['completed_fav']) - old_completed_fav}")
        print(f"New failed: {len(state['failed_fav']) - old_failed_fav}")
    else:
        print(f"New completed: {len(state['completed']) - old_completed}")
        print(f"New failed: {len(state['failed']) - old_failed}")
    print(f"Time taken: {(time.time() - start_time)} seconds")
    print()

def backup_state():
    stamp = datetime.now().strftime("%Y-%m-%d")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / stamp
        folder.mkdir()
        for f in (STATE_FILE, SETTINGS):
            if f.exists():
                shutil.copy2(f, folder / f.name)
        subprocess.run(
            ["7z", "a", str(BACKUP_ARCHIVE.resolve()), stamp],
            cwd=tmp, check=True, capture_output=True,
        )
    log(f"State backed up: {stamp}")

def load_tiktok_export():
    if not EXPORT_FILE.exists():
        log("export file not found", 3)
        return None
    with open(EXPORT_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def parse_netscape_cookies(file_path):
    cookies = []
    if not os.path.exists(file_path):
        return cookies
    with open(file_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 7:
                domain, flag, path, secure, expiry, name, value = parts[:7]
                cookie = {
                    "name": name,
                    "value": value,
                    "domain": domain,
                    "path": path,
                    "secure": secure.lower() == "true",
                }
                if expiry.isdigit() and int(expiry) > 0:
                    cookie["expires"] = int(expiry)
                cookies.append(cookie)
    return cookies

def video_id(link: str) -> str:
    # 1. Try to find the ID specifically following /video/
    m = re.search(r"/video/(\d{15,})", link)
    if m:
        return m.group(1)
    
    # 2. Fallback: Find all 15+ digit numbers and take the LAST one (avoiding numeric username prefixes)
    matches = re.findall(r"(\d{15,})", link)
    return matches[-1] if matches else link

def get_new_liked_tiktoks(known_urls=None, cookies_file=COOKIE_CAREFULL_PATH, username=username, stop_threshold=know_likes_stop):
    """
    Scrapes TikTok liked videos and slideshow/photo posts incrementally, 
    converts them to the tiktokv.com share structure, and stops when 
    a threshold of known video IDs is reached.
    """
    known_set = {video_id(u) for u in known_urls} if known_urls else set()
    new_urls = []

    with sync_playwright() as p:
        browser = p.firefox.launch(
            headless=(not DEBUG)
        )
        context = browser.new_context()
        
        if os.path.exists(cookies_file):
            parsed_cookies = parse_netscape_cookies(cookies_file)
            context.add_cookies(parsed_cookies)
            log(f"Loaded cookies from {cookies_file}")

        page = context.new_page()
        log(f"Navigating to TikTok profile for @{username}")

        # page.goto(f"https://www.tiktok.com/@{username}", wait_until="networkidle")
        page.goto(f"https://www.tiktok.com/@{username}", wait_until="domcontentloaded", timeout=60000)

        if "login" in page.url or "foryou" in page.url:
            log("Please log in manually in the browser window now")
            input("Press Enter once you are logged in and looking at your profile page...")

        log("Clicking the Liked tab")
        try:
            # Give the page a moment to settle and dismiss any blocking modals/popups
            time.sleep(2)
            page.keyboard.press("Escape")
            time.sleep(0.5)

            liked_tab = page.locator("[data-e2e='liked-tab']")
            liked_tab.wait_for(state="attached", timeout=15000)

            # Trigger click via JS/force to bypass any lingering 'inert' overlay wrappers
            liked_tab.evaluate("el => el.click()")

            # Confirm the tab actually switched before scrolling
            page.wait_for_selector("[data-e2e='liked-tab'][aria-selected='true']", timeout=10000)
            time.sleep(2)
        except Exception as e:
            log(f"Failed to switch to Liked tab (possible captcha or blocking popup): {e}", 1)
            browser.close()
            raise RuntimeError("Could not open Liked tab")

        log("Scrolling and checking for known videos/photos")
        previous_height = page.evaluate("document.body.scrollHeight")

        while True:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(2.5)
            
            # Target both /video/ and /photo/ anchors in the DOM
            current_urls = page.evaluate("""
                () => {
                    const anchors = Array.from(document.querySelectorAll('a[href*="/video/"], a[href*="/photo/"]'));
                    return [...new Set(anchors.map(a => a.href.split('?')[0]))];
                }
            """)

            known_in_batch = sum(1 for url in current_urls if video_id(url) in known_set)
            
            if known_in_batch >= stop_threshold:
                log(f"Hit threshold of {stop_threshold} known items in a row, stopping scroll")
                break

            current_height = page.evaluate("document.body.scrollHeight")
            if current_height == previous_height:
                log("Reached the bottom of the feed")
                break
            previous_height = current_height

        log("Extracting and formatting final links")
        all_found_urls = page.evaluate("""
            () => {
                const anchors = Array.from(document.querySelectorAll('a[href*="/video/"], a[href*="/photo/"]'));
                return [...new Set(anchors.map(a => a.href.split('?')[0]))];
            }
        """)

        for url in all_found_urls:
            vid = video_id(url)
            if vid and vid.isdigit() and len(vid) >= 15:
                formatted_link = f"https://www.tiktokv.com/share/video/{vid}/"
                if vid not in known_set and formatted_link not in new_urls:
                    new_urls.append(formatted_link)

        browser.close()

    return new_urls

def get_new_saved_tiktoks(known_urls=None, cookies_file=COOKIE_CAREFULL_PATH, username=username):
    """
    Scrapes TikTok favorite videos and slideshow/photo posts incrementally via Playwright 
    (mirroring the liked workflow), converts them to the tiktokv.com share structure, 
    and returns both new links and all scanned current favorite IDs.
    """
    known_set = {video_id(u) for u in known_urls} if known_urls else set()
    new_urls = []
    current_fav_ids = set()
    consecutive_same_height = 0

    with sync_playwright() as p:
        browser = p.firefox.launch(
            headless=(not DEBUG)
        )
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:109.0) Gecko/20100101 Firefox/121.0"
        )
        
        if os.path.exists(cookies_file):
            parsed_cookies = parse_netscape_cookies(cookies_file)
            context.add_cookies(parsed_cookies)
            log(f"Loaded cookies from {cookies_file}")

        page = context.new_page()
        log(f"Navigating to TikTok profile for @{username}")

        page.goto(f"https://www.tiktok.com/@{username}", wait_until="domcontentloaded", timeout=60000)

        if "login" in page.url or "foryou" in page.url:
            log("Please log in manually in the browser window now")
            input("Press Enter once you are logged in and looking at your profile page...")

        log("Clicking the Favorites tab")
        try:
            time.sleep(2)
            page.keyboard.press("Escape")
            time.sleep(0.5)

            # Target the favorites tab (supporting common variations)
            fav_tab = page.locator("[data-e2e='favorite-tab'], [data-e2e='favorites-tab']").first
            fav_tab.wait_for(state="attached", timeout=15000)
            fav_tab.evaluate("el => el.click()")

            page.wait_for_selector("[data-e2e='favorite-tab'][aria-selected='true'], [data-e2e='favorites-tab'][aria-selected='true']", timeout=10000)
            time.sleep(2)
        except Exception as e:
            log(f"Failed to switch to Favorites tab (possible captcha or blocking popup): {e}", 1)
            browser.close()
            raise RuntimeError("Could not open Favorites tab")

        log("Scrolling and checking for known favorite videos/photos")
        previous_height = page.evaluate("document.body.scrollHeight")

        while True:
            # Capture currently rendered anchors in this batch and add to tracking set
            current_urls = page.evaluate("""
                () => {
                    const anchors = Array.from(document.querySelectorAll('a[href*="/video/"], a[href*="/photo/"]'));
                    return anchors.map(a => a.href.split('?')[0]);
                }
            """)

            for url in current_urls:
                vid = video_id(url)
                if vid and vid.isdigit() and len(vid) >= 15:
                    current_fav_ids.add(vid)

            # Smooth scroll down in chunks to properly trigger lazy-loading observers
            page.evaluate("""
                async () => {
                    await new Promise((resolve) => {
                        let totalHeight = 0;
                        let distance = 500;
                        let timer = setInterval(() => {
                            window.scrollBy(0, distance);
                            totalHeight += distance;
                            if(totalHeight >= document.body.scrollHeight - window.innerHeight){
                                clearInterval(timer);
                                resolve();
                            }
                        }, 100);
                    });
                }
            """)
            time.sleep(4.0)

            current_height = page.evaluate("document.body.scrollHeight")
            if current_height == previous_height:
                consecutive_same_height += 1
                if consecutive_same_height >= 3:
                    log("Reached the bottom of the favorites feed")
                    break
            else:
                consecutive_same_height = 0
                previous_height = current_height

        log("Extracting and formatting final links")
        all_found_urls = page.evaluate("""
            () => {
                const anchors = Array.from(document.querySelectorAll('a[href*="/video/"], a[href*="/photo/"]'));
                return [...new Set(anchors.map(a => a.href.split('?')[0]))];
            }
        """)

        for url in all_found_urls:
            vid = video_id(url)
            if vid and vid.isdigit() and len(vid) >= 15:
                current_fav_ids.add(vid)
                formatted_link = f"https://www.tiktokv.com/share/video/{vid}/"
                if vid not in known_set and formatted_link not in new_urls:
                    new_urls.append(formatted_link)

        browser.close()

    return new_urls, current_fav_ids