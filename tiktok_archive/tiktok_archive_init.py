import json
from pathlib import Path

from tiktok_archive_common import load_state, process_links, log, show_errors, backup_state, load_tiktok_export

log("Starting download from user_data")
    
data = load_tiktok_export()
if data is None:
    log(f"export file empty", 1)
    exit(1)

likes = data["Likes and Favorites"]["Like List"]["ItemFavoriteList"]
links = [i["link"] for i in likes]
like_dates = {i["link"]: i["date"][:10].replace("-", "") for i in likes}

state = load_state()
process_links(links, state, like_dates=like_dates)

show_errors()

backup_state()