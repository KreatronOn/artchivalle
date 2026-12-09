if this isnt spaghetti code than i dont know what is

platform archivers use 7z as subprocess, but scheduler py7zr, pick one

Python 3.10+
pip:    python3 -m pip install -U "yt-dlp[default,curl-cffi]" gallery-dl playwright python-dateutil
apt:    sudo apt install ffmpeg p7zip-full      (ffprobe comes with ffmpeg)
check:  yt-dlp --list-impersonate-targets       (should list chrome etc.)
playwright install firefox