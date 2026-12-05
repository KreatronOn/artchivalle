import json
import os
import re
import mutagen
import shutil, tempfile
from datetime import datetime
import subprocess
import sys
from pathlib import Path

import base64
import urllib.request

from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

os.chdir(Path(__file__).resolve().parent)
parent_dir = Path(__file__).resolve().parent.parent
sys.path.append(str(parent_dir))
from archive_common import log

BASE_DIR = Path(__file__).resolve().parent

SETTINGS = BASE_DIR / "settings.json"
SONGS = BASE_DIR / "songs.json"
MISSING = BASE_DIR / "missing.txt"
MISSING_LINK = BASE_DIR / "missing_links.json"
BACKUP_ARCHIVE = BASE_DIR / "backups.7z"
CACHE = BASE_DIR / "cache"
MANUAL = BASE_DIR / "manual"
SETTINGS_TEMPLATE = BASE_DIR / "settings_template.json"

if not SETTINGS.exists():
    log("settings.json was missing, created it from the template. Edit it and run again.", 1)
    shutil.copy(SETTINGS_TEMPLATE, SETTINGS)
    sys.exit(1)
with open(SETTINGS, "r", encoding="UTF-8") as f:
    settings = json.load(f)

PLAYLIST_DIR = Path(settings["playlists_location"])
pool = Path(settings["songs_pool_location"])
playlists_td = settings["playlists"]
debugging = settings.get("debug_mode", False)

audio_format = settings["format"][settings["format"][0]]
search_youtube = settings.get("search_youtube", False)
bitrate = settings["bitrate"][settings["bitrate"][0]]

max_failed = settings["max_consecutive_fails"]

REMOVED = pool / "_removed"
COOKIE_FILE = parent_dir / "cookies.txt"

KNOWN_ERR:list = [
    "AudioProviderError: YT-DLP download error",
    "LookupError: No results found for song:",
    "This video may be inappropriate for some users.",
    "AudioProviderError: ERROR: [youtube]",
    "Sign in to confirm you",
]
RETRY_ERR:list = [
    "AudioProviderError: YT-DLP download error",
]
COOKIE_ERR:list = [
    "Sign in to confirm you",
]

def run_spotdl_download(query_or_url, cookie_file=None):
    """Helper function to run spotdl download with configured settings."""
    output_template = pool / "{artists} - {title} [{track-id}].{output-ext}"

    cmd = [
        "spotdl", "download", query_or_url,
        "--format", audio_format,
        "--bitrate", str(bitrate),
        "--output", str(output_template)
    ]

    if search_youtube:
        cmd.extend(["--audio", "youtube-music", "youtube"])

    if cookie_file and Path(cookie_file).exists():
        cmd.extend(["--cookie-file", str(cookie_file)])
        
    return subprocess.run(cmd, capture_output=True, text=True)

def clear_error(msg:str) -> str:
    for known in KNOWN_ERR:
        if known in msg:
            return known
    return msg

def find_in_folder(folder, track_id):
    matches = list(folder.glob(f"*[[]{track_id}[]].*"))
    return matches[0] if matches else None

def find_in_pool(track_id):
    return find_in_folder(pool, track_id)

def find_in_removed(track_id):
    return find_in_folder(REMOVED, track_id)

def sanitize_name(name):
    return re.sub(r'[\\/:*?"<>|]', "_", name)

def load_state():
    """Saved songs.json, or an empty state if it doesn't exist yet."""
    if not SONGS.exists():
        log("Song state file not found, creating new one", 3)
        return {"songs": {}, "playlists": {}}
    with open(SONGS, "r", encoding="utf-8") as f:
        return json.load(f)

def save_list(idss, playlistss):
    lists = {"songs": idss, "playlists": playlistss}
    tmp = Path(str(SONGS) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lists, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SONGS)

def pool_filename(meta, track_id, suffix):
    base = sanitize_name(f"{', '.join(meta['artists'])} - {meta['name']}")
    return f"{base} [{track_id}]{suffix}"

def write_m3u8(name, track_ids, ids):
    PLAYLIST_DIR.mkdir(parents=True, exist_ok=True)

    lines = ["#EXTM3U"]
    for tid in track_ids:
        track = ids[tid]
        if "downloaded" not in track["status"]:
            continue
        rel = Path(os.path.relpath(track["path"], PLAYLIST_DIR)).as_posix()
        lines.append(f"#EXTINF:-1,{track['artist']} - {track['title']}")
        lines.append(rel)
    (PLAYLIST_DIR / f"{name}.m3u8").write_text("\n".join(lines) + "\n", encoding="utf-8")

def rebuild_playlists(ids, playlists):
    log("Creating .m3u8 playlist files")

    PLAYLIST_DIR.mkdir(parents=True, exist_ok=True)

    for f in PLAYLIST_DIR.glob("*.m3u8"):
        f.unlink()
    for name, track_ids in playlists.items():
        write_m3u8(sanitize_name(name), track_ids, ids)

def write_missing(ids):
    log("Creating file with missing songs")

    with open(MISSING, "w", encoding="utf-8") as f:
        for key, value in ids.items():
            if value["status"] != "no_audio":
                continue
            lines = value.get("error_msg", "").strip().splitlines()
            reason = lines[-1] if lines else ""
            f.write(f"{value['artist']} - {value['title']}\n")
            f.write(f"id: {key}\n")
            f.write(f"https://open.spotify.com/track/{key}\n")
            f.write(f"reason: {reason}\n\n")

def download_cover(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as response:
        return response.read()

def make_picture(image_data, mime):
    pic = Picture()
    pic.data = image_data
    pic.type = 3            # 3 = front cover
    pic.mime = mime
    return pic

def embed_cover(path, image_data):
    mime = "image/png" if image_data.startswith(b"\x89PNG") else "image/jpeg"
    audio = mutagen.File(path)      # normal mode, not easy

    if isinstance(audio, MP3):
        if audio.tags is None:
            audio.add_tags()
        audio.tags.delall("APIC")   # replace any existing cover
        audio.tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=image_data))

    elif isinstance(audio, MP4):
        fmt = MP4Cover.FORMAT_PNG if mime == "image/png" else MP4Cover.FORMAT_JPEG
        audio["covr"] = [MP4Cover(image_data, imageformat=fmt)]

    elif isinstance(audio, FLAC):
        audio.clear_pictures()
        audio.add_picture(make_picture(image_data, mime))

    elif isinstance(audio, (OggOpus, OggVorbis)):
        pic = make_picture(image_data, mime)
        audio["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]

    else:
        raise ValueError(f"no cover support for {type(audio).__name__}")

    audio.save()

def show_errors():
    log("Error stats")

    state = load_state()["songs"]

    errors: dict = {}
    nmeta: list = []
    for key, value in state.items():
        if value["status"] == "no_audio":
            msg = clear_error(value.get("error_msg", ""))
            if msg not in errors:
                errors[msg] = [1, key]
            else:
                errors[msg][0] += 1
        elif value["status"] == "downloaded_nmeta":
            nmeta.append(key)

    for msg, (count, example_id) in errors.items():
        print("\t-------------------------------")
        print(f"\t{count}x  {msg}")
        print(f"\texample: https://open.spotify.com/track/{example_id}")

    if nmeta:
        print("\t-------------------------------")
        print(f"\t{len(nmeta)}x  downloaded, but metadata not applied (downloaded_nmeta)")
        print(f"\texample: https://open.spotify.com/track/{nmeta[0]}")

def download_with_custom_url(url, track_id):
    combined_query = f"{url}|https://open.spotify.com/track/{track_id}"

    log(f"Downloading {combined_query}")

    result = run_spotdl_download(combined_query)
    output = (result.stdout + result.stderr).strip()
    success = find_in_pool(track_id) is not None

    if not success:
        log(f"Couldn't download track, exit code {result.returncode}: {output[-300:]}", 1)

    return success, output

def apply_metadata(path, meta):
    log(f"Applying metadata: {Path(path).name}")

    audio = mutagen.File(path, easy=True)
    if audio is None:
        log("unsupported or unreadable audio file", 3)
        raise ValueError("unsupported or unreadable audio file")
    if audio.tags is None:
        audio.add_tags()

    tags = {
        "title": meta.get("name"),
        "artist": meta.get("artists"),
        "album": meta.get("album_name"),
        "albumartist": meta.get("album_artist"),
        "date": meta.get("date"),
        "genre": meta.get("genres"),
    }
    if meta.get("track_number"):
        total = meta.get("tracks_count")
        tags["tracknumber"] = f"{meta['track_number']}/{total}" if total else str(meta["track_number"])
    if meta.get("disc_number"):
        tags["discnumber"] = f"{meta['disc_number']}/{meta.get('disc_count', 1)}"

    for key, value in tags.items():
        if value:
            try:
                audio[key] = value
            except (KeyError, ValueError) as e:
                log(f"could not set {key}: {e}")
    audio.save()

    cover_url = meta.get("cover_url")
    if cover_url:
        try:
            embed_cover(path, download_cover(cover_url))
        except Exception as e:
            log(f"could not embed cover: {e}")

def extract_meta_from_file(file_path, info=None):
    """
    Reads an existing audio file's tags and returns a metadata dictionary 
    formatted just like the one stored in songs.json.
    """
    audio = mutagen.File(file_path, easy=True)
    if audio is None:
        return None

    # Helper to safely get single values or lists from easy tags
    def get_tag(key, default=None, as_list=False):
        val = audio.get(key)
        if not val:
            return default
        if as_list:
            return val if isinstance(val, list) else [val]
        return val[0] if isinstance(val, list) else val

    # Parse track number string (e.g., "3/12" -> track_number=3, tracks_count=12)
    track_num_raw = get_tag("tracknumber")
    track_number = None
    tracks_count = None
    if track_num_raw:
        parts = str(track_num_raw).split("/")
        track_number = int(parts[0]) if parts[0].isdigit() else None
        tracks_count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None

    # Parse disc number string (e.g., "1/1" -> disc_number=1, disc_count=1)
    disc_num_raw = get_tag("discnumber")
    disc_number = None
    disc_count = None
    if disc_num_raw:
        parts = str(disc_num_raw).split("/")
        disc_number = int(parts[0]) if parts[0].isdigit() else None
        disc_count = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else None

    meta = {
        "name": get_tag("title"),
        "artists": get_tag("artist", as_list=True),
        "album_name": get_tag("album"),
        "album_artist": get_tag("albumartist"),
        "date": get_tag("date"),
        "genres": get_tag("genre", as_list=True),
        "track_number": track_number,
        "tracks_count": tracks_count,
        "disc_number": disc_number,
        "disc_count": disc_count,
        # Note: cover_url won't be recovered here since it's a URL, 
        # but if the file already has cover art embedded, apply_metadata 
        # or embed_cover can handle it, or you can leave it out.
    }
    
    if info:
        meta["name"] = meta["name"] or info["title"]
        meta["artists"] = meta["artists"] or [info["artist"]]
        meta["cover_url"] = info.get("cover_url")
    return meta

def get_playlist_songs(link, refresh=(not debugging)):
    CACHE.mkdir(exist_ok=True)
    
    playlist_id = link.split("/playlist/")[1].split("?")[0]
    save_file = CACHE / f"{playlist_id}.spotdl"
    if refresh or not save_file.exists():
        try:
            subprocess.run(["spotdl", "save", link, "--save-file", str(save_file)], check=True)
        except subprocess.CalledProcessError as e:
            log(f"spotdl save failed for {link} (exit code {e.returncode})", 1)
            sys.exit(1)
    return json.loads(save_file.read_text(encoding="utf-8"))

def download_track(track_id):
    pool.mkdir(parents=True, exist_ok=True)

    url = f"https://open.spotify.com/track/{track_id}"
    result = run_spotdl_download(url)

    path = find_in_pool(track_id)
    if path is not None:
        return path, None
    output = (result.stdout + result.stderr).strip()
    return None, f"exit code {result.returncode}: {output[-500:]}"

def save_missing_links(missing):
    tmp = Path(str(MISSING_LINK) + ".tmp")
    with open(tmp, "w", encoding="UTF-8") as f:
        json.dump(missing, f, indent=2, ensure_ascii=False)
    os.replace(tmp, MISSING_LINK)

def backup_state():
    stamp = datetime.now().strftime("%Y-%m-%d")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp) / stamp
        folder.mkdir()
        for f in (SONGS, MISSING_LINK, SETTINGS):
            if f.exists():
                shutil.copy2(f, folder / f.name)
        subprocess.run(
            ["7z", "a", str(BACKUP_ARCHIVE.resolve()), stamp],
            cwd=tmp, check=True, capture_output=True,
        )
    log(f"State backed up: {stamp}")