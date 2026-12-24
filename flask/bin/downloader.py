import gevent
import requests
import os
import time
from pathlib import Path
from urllib.parse import urlparse
from .util import REQUEST_HEADERS, sanitizeNames

# Formats browsers can play
AUDIO_EXTENSIONS = [".mp3", ".m4a", ".m4b", ".mp4", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wav", ".webm"]
CONTENT_TYPE_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/flac": ".flac",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
}

## The server says the episode does not exist, so trying again right away is pointless
class EpisodeMissing(Exception):
    pass

def pathCreator(desired_path):
    os.makedirs(desired_path, exist_ok=True)

def fileChecker(desired_file):
    if os.path.isfile(desired_file):
        file_exists = True
    else:
        file_exists = False
    print(f"File exists: {file_exists}")
    return file_exists

def imageDownload(podcast_title, image_url):
    file_name = str("static/image/" + podcast_title + ".jpg")
    save_path = Path(file_name)
    if fileChecker(save_path) == True:
        exit
    else:
        r = requests.get(image_url, headers=REQUEST_HEADERS, timeout=30)
        r.raise_for_status()
        with open(file_name, 'wb') as f:
            f.write(r.content)
    return file_name

def getContentType(response):
    return response.headers.get("Content-Type", "").split(";")[0].strip().lower()

## Trust the server's content type first, then the link, then assume mp3
def audioExtension(response, episode_link):
    content_type = getContentType(response)
    if content_type in CONTENT_TYPE_EXTENSIONS:
        return CONTENT_TYPE_EXTENSIONS[content_type]
    link_extension = os.path.splitext(urlparse(episode_link).path)[1].lower()
    if link_extension in AUDIO_EXTENSIONS:
        return link_extension
    return ".mp3"

## File name without the extension. Restoring from disk relies on this staying the same
def episodeBaseName(episode_title, episode_date):
    return str(episode_date + "-" + sanitizeNames(episode_title))

## Saves the episode as is. Returns the saved file path, or None if it failed.
## Raises EpisodeMissing if the episode was taken down
def episodeDownload(podcast_dir, episode_title, episode_link, episode_date, episode_id):
    max_retries = 3
    retry_delay = 10
    base_path = str(podcast_dir + "/" + episodeBaseName(episode_title, episode_date))
    # Already on disk, for example after the database was deleted
    for extension in AUDIO_EXTENSIONS:
        if os.path.isfile(base_path + extension):
            print(f"{base_path + extension} is already downloaded")
            return base_path + extension
    # Download to a temp name, so a half finished file is never seen as an episode.
    # The id keeps apart episodes with the same file name that download at the same time
    part_path = f"{base_path}.{episode_id}.part"
    for attempt in range(1, max_retries + 1):
        try:
            pathCreator(podcast_dir)
            # Stream to disk, long episodes should not have to fit in memory
            with requests.get(episode_link, headers=REQUEST_HEADERS, stream=True, timeout=(10, 60)) as r:
                if r.status_code in (404, 410):
                    raise EpisodeMissing(f"{episode_link} returned {r.status_code}")
                r.raise_for_status()
                if getContentType(r).startswith("text/"):
                    print(f"{episode_link} is a web page, not audio")
                    return None
                file_path = base_path + audioExtension(r, episode_link)
                with open(part_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=1024 * 1024):
                        f.write(chunk)
                        # Give the player and the other downloads a turn
                        gevent.sleep(0)
            os.replace(part_path, file_path)
            return file_path
        # Covers requests errors as well as disk errors
        except OSError as e:
            print(f"Download error (attempt {attempt} of {max_retries}): {e}")
            if os.path.exists(part_path):
                os.remove(part_path)
            if attempt < max_retries:
                time.sleep(retry_delay)
    print(f"Failed to download {episode_link} after {max_retries} attempts.")
    return None
