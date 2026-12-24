import os
import shutil
import threading
import time
import traceback
from gevent.pool import Pool
from .parser import dateParser, dictCreation, getEpisodeLink, urlPagination
from .db import insertEntry, downloadSearch, episodeMissing, gatherDownloadLimits, gatherKnownEpisodes, gatherSettings, podcastDownloaded, updateEpisodeLink
from .downloader import EpisodeMissing, episodeDownload
from .episode_extras import saveEpisodeExtras
from .ntfy import ntfyMessage, ntfyDownloadFinished, ntfyDownloadFailed, ntfyEpisodeMissing

# More than this mostly makes a Raspberry Pi's SD card the bottleneck
PARALLEL_DOWNLOADS = 3
# With more downloads than this, only the summary at the end is sent
MAX_NOTIFICATIONS = 10
# Stop before the disk is full, or the database could break
MIN_FREE_SPACE = 2 * 1024 ** 3

# Stops the hourly job and the download button from running at the same time
download_lock = threading.Lock()
# Held by the one run that is waiting for its turn
waiting_lock = threading.Lock()

## 0 means every episode
def downloadLimit(settings_dict, podcast_limit):
    if podcast_limit is not None:
        return podcast_limit
    return 0 if settings_dict['download_all'] == 1 else settings_dict['max_downloads']

## Saves what is new in a feed. Returns the (podcast, title, date) of every episode within the limit
def updateFeed(db_file, url, limit):
    entries, podcast_title = urlPagination(url, limit or "all")[:2]
    podcast_image = str("static/image/" + podcast_title + ".jpg")
    known = gatherKnownEpisodes(db_file, podcast_title)
    wanted = set()
    for i, entry in enumerate(entries):
        # One odd episode should not stop the rest of the feed
        try:
            key = (entry['title'], dateParser(entry['published']))
            row = known.get(key)
            if row is None:
                episode_link, episode_title, episode_date, episode_description, episode_chapters = dictCreation(entry, i)
                # The file path is not known until the episode is downloaded
                insertEntry(db_file, podcast_title, episode_link, episode_title, episode_date, podcast_image, episode_description, "", episode_chapters)
            elif not row[7] and row[1] != getEpisodeLink(entry):
                updateEpisodeLink(db_file, row[12], getEpisodeLink(entry))
            # Known episodes are only looked at again if something is still missing
            if row is None or (row[13] is None and entry.get('itunes_duration')) or (entry.get('image') and row[4] == podcast_image):
                saveEpisodeExtras(db_file, podcast_title, *key, entry)
            wanted.add((podcast_title, *key))
        except Exception as e:
            print(f"Skipping an episode of {podcast_title}: {e!r}")
    return wanted

## Returns a list of (episode, feed link, limit)
def newPodcastDLDB(db_file, settings_dict):
    sources = {}
    for url, podcast_limit in gatherDownloadLimits(db_file).items():
        limit = downloadLimit(settings_dict, podcast_limit)
        # One broken feed should not stop the others from updating
        try:
            for key in updateFeed(db_file, url, limit):
                sources[key] = (url, limit)
        except Exception as e:
            print(f"Could not update feed {url}: {e!r}")
    # Episodes outside the limit can be left over from when it was higher
    return [(row, *sources[(row[0], row[2], row[3])]) for row in downloadSearch(db_file) if (row[0], row[2], row[3]) in sources]

## False once the podcast is removed or its limit changes, so a long queue can be stopped.
## The next run starts over with the new limit
def stillWanted(db_file, url, limit):
    limits = gatherDownloadLimits(db_file)
    return url in limits and downloadLimit(gatherSettings(db_file), limits[url]) == limit

def isDiskFull(download_dir):
    os.makedirs(download_dir, exist_ok=True)
    return shutil.disk_usage(download_dir).free < MIN_FREE_SPACE

## Runs a few at a time. An error here must not stop the other downloads
def newPodcastDownload(db_file, new_podcast, url, limit, download_dir, ntfy_url, results):
    podcast_title, episode_link, episode_title, episode_date = new_podcast[:4]
    episode_id = new_podcast[12]
    podcast_dir = str(download_dir + "/" + podcast_title)
    try:
        if not stillWanted(db_file, url, limit):
            return
        if isDiskFull(download_dir):
            results["disk full"] += 1
            return
        print("Downloading " + podcast_title + " - " + episode_title)
        file_path = episodeDownload(podcast_dir, episode_title, episode_link, episode_date, episode_id)
        if file_path is not None:
            podcastDownloaded(db_file, episode_id, file_path)
    except EpisodeMissing as e:
        print(f"{podcast_title} - {episode_title} is not available: {e}")
        if episodeMissing(db_file, episode_id) == 1:
            ntfyEpisodeMissing(ntfy_url, podcast_title, episode_title)
        return
    except Exception:
        traceback.print_exc()
        file_path = None
    if file_path is None:
        # Left as not downloaded, so the next run tries it again
        ntfyDownloadFailed(ntfy_url, podcast_title, episode_title)
        return
    results["finished"] += 1
    # A whole back catalog would be hundreds of notifications
    if results["queued"] <= MAX_NOTIFICATIONS:
        ntfyDownloadFinished(ntfy_url, podcast_title, episode_title)

## With wait=True, this runs after the current downloads instead of being skipped
def downloadNewFunction(db_file, wait=False):
    if not download_lock.acquire(blocking=False):
        # A run that is already waiting will pick up every podcast added until it starts
        if not wait or not waiting_lock.acquire(blocking=False):
            print("Downloads are already running, skipping")
            return
        try:
            download_lock.acquire()
        finally:
            waiting_lock.release()
    try:
        print("Attempting new downloads...")
        start_time = time.time()
        settings_dict = gatherSettings(db_file)
        download_dir = settings_dict['download_dir']
        ntfy_url = settings_dict['ntfy_url']
        queue = newPodcastDLDB(db_file, settings_dict)
        results = {"queued": len(queue), "finished": 0, "disk full": 0}
        pool = Pool(PARALLEL_DOWNLOADS)
        for new_podcast, url, limit in queue:
            pool.spawn(newPodcastDownload, db_file, new_podcast, url, limit, download_dir, ntfy_url, results)
        pool.join()
        duration = time.time() - start_time
        print("Duration: " + str(duration))
        if results["disk full"]:
            print(f"DISK ALMOST FULL: skipped {results['disk full']} episodes")
            ntfyMessage(ntfy_url, f"The disk is almost full, so {results['disk full']} episodes were not downloaded")
        ntfyMessage(ntfy_url, f"Downloads finished: {results['finished']} new. Total time {round(duration)} seconds")
    finally:
        download_lock.release()
