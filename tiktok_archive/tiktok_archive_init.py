import json
from pathlib import Path

from tiktok_archive_common import load_state, process_links, log, show_errors, backup_state

EXPORT_FILE = Path("user_data_tiktok.json")

log("Starting download from user_data")

if not EXPORT_FILE.exists():
    log(f"File {EXPORT_FILE} not found.", 1)
    exit(1)
    
with open(EXPORT_FILE, "r", encoding="utf-8") as f:
    data = json.load(f)

likes = data["Likes and Favorites"]["Like List"]["ItemFavoriteList"]
links = [i["link"] for i in likes]
like_dates = {i["link"]: i["date"][:10].replace("-", "") for i in likes}

state = load_state()
process_links(links, state, like_dates=like_dates)

show_errors()

backup_state()