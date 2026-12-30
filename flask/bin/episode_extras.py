import hashlib
import os
import requests
from . import paths
from .db import getEpisodeDB, saveChapters, saveImage, updateEpisodeExtras
from .parser import fetchChapters
from .util import REQUEST_HEADERS

ART_DIR = "static/image/episodes"

## Feeds write lengths as seconds, MM:SS or HH:MM:SS. Returns seconds, or None if there is none
def episodeLength(entry):
    seconds = 0
    try:
        for part in str(entry.get('itunes_duration') or "").split(":"):
            seconds = seconds * 60 + int(float(part))
    except (ValueError, OverflowError):
        return None
    return seconds or None

## Most episodes in a season share one picture, so the file is named after its link
def episodeArt(art_url):
    file_path = ART_DIR + "/" + hashlib.sha256(art_url.encode()).hexdigest()[:20] + ".jpg"
    save_path = paths.onDisk(file_path)
    if os.path.isfile(save_path):
        return file_path
    r = requests.get(art_url, headers=REQUEST_HEADERS, timeout=30)
    r.raise_for_status()
    if not r.headers.get("Content-Type", "").startswith("image/"):
        raise ValueError("not a picture")
    os.makedirs(paths.onDisk(ART_DIR), exist_ok=True)
    with open(save_path + ".part", "wb") as f:
        f.write(r.content)
    os.replace(save_path + ".part", save_path)
    return file_path

## Saves an episode's length and own picture. Without a picture it keeps the podcast's cover
def saveEpisodeExtras(db_file, podcast_title, episode_title, episode_date, entry):
    art_path = None
    art_url = (entry.get('image') or {}).get('href')
    if art_url:
        try:
            art_path = episodeArt(art_url)
        except Exception as e:
            print(f"Could not get the picture for {episode_title}: {e!r}")
    updateEpisodeExtras(db_file, podcast_title, episode_title, episode_date, episodeLength(entry), art_path)

## Listed episodes only have links to their chapters and picture, to keep adding a podcast fast.
## If this fails, the link is kept and the next time tries again
def fetchChaptersOnce(db_file, episode_id):
    episode = getEpisodeDB(db_file, episode_id)
    if not episode or not episode['chapters_url']:
        return
    try:
        # Short, because the player waits for this
        saveChapters(db_file, episode_id, fetchChapters(episode['chapters_url'], timeout=5))
    except Exception as e:
        print(f"Could not get the chapters of {episode['episode_title']}: {e!r}")

def fetchImageOnce(db_file, episode_id):
    episode = getEpisodeDB(db_file, episode_id)
    if not episode or not episode['image_url']:
        return
    try:
        saveImage(db_file, episode_id, episodeArt(episode['image_url']))
    except Exception as e:
        print(f"Could not get the picture for {episode['episode_title']}: {e!r}")
