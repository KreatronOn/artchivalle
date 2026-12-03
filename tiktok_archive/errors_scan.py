import json

from tiktok_archive_common import (
    STATE_FILE,
    clear_error
)

with open(STATE_FILE, "r", encoding="UTF-8") as f:
    done:dict = json.load(f)

failed:dict = done["failed"]

ufailed:dict = {}
for key, value in failed.items():
    cleared_error:str = clear_error(value["error"])
    if not any(cleared_error in sublist for sublist in ufailed) :
        ufailed[cleared_error] = [
            key,
            1
        ]
    else:
        ufailed[cleared_error][1] += 1

for key, value in ufailed.items():
    print("---------------------------------")
    print(key)
    print(value[1])