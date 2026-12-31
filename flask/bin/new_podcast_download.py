import os
import shutil
import threading
import time
import traceback
from datetime import date, timedelta
from multiprocessing.pool import ThreadPool
from . import paths
from .feed import readFeed
from .parser import dateParser, dictCreation, getEpisodeLink
from .db import insertEntry, deleteDownload, downloadSearch, episodeMissing, gatherDownloadLimits, gatherEpisodeLinks, gatherKnownEpisodes, gatherOldPlayed, gatherSettings, getEpisodeDB, insertListedEpisodes, podcastDownloaded, saveFeedSupportLink, updateEpisodeLink
from .downloader import EpisodeMissing, episodeDownload
from .episode_extras import episodeLength, fetchChaptersOnce, fetchImageOnce, saveEpisodeExtras
from .silence import scanDownload
from .ntfy import ntfyMessage, ntfyNewEpisodes, ntfyDownloadFailed, ntfyEpisodeMissing

# More than this mostly makes a Raspberry Pi's SD card the bottleneck
PARALLEL_DOWNLOADS = 3
# An episode this many days old can still be news, if it is added to the feed late
NEWS_DAYS = 7
# Stop before the disk is full, or the database could break
MIN_FREE_SPACE = 2 * 1024 ** 3
# A limit that only lists episodes, to stream or download by hand
NO_DOWNLOADS = -1

# Stops the hourly job and the download button from running at the same time
download_lock = threading.Lock()
# Held by the one run that is waiting for its turn
waiting_lock = threading.Lock()
# Episodes picked by hand don't wait for the hourly job, but do share these places with each other
manual_downloads = threading.BoundedSemaphore(PARALLEL_DOWNLOADS)
# Ids of episodes that are downloading or picked by hand and waiting, so none is downloaded twice at once
downloading = set()
downloading_lock = threading.Lock()

## Returns False if the episode is already downloading or waiting to
def claimDownload(episode_id):
    with downloading_lock:
        if episode_id in downloading:
            return False
        downloading.add(episode_id)
        return True

## 0 means every episode, NO_DOWNLOADS none
def downloadLimit(settings_dict, podcast_limit):
    if podcast_limit is not None:
        return podcast_limit
    return 0 if settings_dict['download_all'] == 1 else settings_dict['max_downloads'] or NO_DOWNLOADS

## Saves episodes outside the limit without fetching anything else for them.
## Returns the (link, title, date) of the ones that were not known yet
def listEpisodes(db_file, podcast_title, podcast_image, entries, known):
    rows = []
    for entry in entries:
        try:
            episode_link = getEpisodeLink(entry)
            episode_date = dateParser(entry['published'])
            row = known.get((entry['title'], episode_date))
            if row is None:
                rows.append((podcast_title, episode_link, entry['title'], episode_date, podcast_image,
                    str(entry.get('description', '')).replace("\n", "-"), episodeLength(entry),
                    (entry.get('podcast_chapters') or {}).get('url'), (entry.get('image') or {}).get('href')))
            elif not row[7] and row[1] != episode_link:
                updateEpisodeLink(db_file, row[12], episode_link)
        except Exception as e:
            print(f"Skipping an episode of {podcast_title}: {e!r}")
    if rows:
        insertListedEpisodes(db_file, rows)
    return [(row[1], row[2], row[3]) for row in rows]

## Tells the user what a podcast released. added is a list of (link, title, date)
def announceEpisodes(db_file, podcast_title, added, known, known_links):
    # Everything is new right after subscribing
    if not known:
        return
    newest_known = max(key[1] for key in known)
    recent = (date.today() - timedelta(days=NEWS_DAYS)).isoformat()
    # A known link is an old episode with a new title. Old dates are a back catalog that was added
    released = [title for link, title, day in added if link not in known_links and day >= min(newest_known, recent)]
    if released:
        ntfyNewEpisodes(gatherSettings(db_file)['ntfy_url'], podcast_title, released)

## Saves what is new in a feed. Returns the (podcast, title, date) of every episode within the limit
def updateFeed(db_file, url, limit):
    newest = None if limit == 0 else max(limit, 0)
    known_links = gatherEpisodeLinks(db_file)
    feed = readFeed(url, newest, known_links)
    # Reading a long feed is slow, so the podcast may have been removed in the meantime
    if url not in gatherDownloadLimits(db_file):
        return set()
    if feed['support_link'] is not None:
        saveFeedSupportLink(db_file, url, feed['support_link'])
    podcast_title = feed['feed']['title']
    entries = feed.entries[:newest]
    podcast_image = str("static/image/" + podcast_title + ".jpg")
    known = gatherKnownEpisodes(db_file, podcast_title)
    wanted = set()
    added = []
    for i, entry in enumerate(entries):
        # One odd episode should not stop the rest of the feed
        try:
            key = (entry['title'], dateParser(entry['published']))
            row = known.get(key)
            if row is None:
                episode_link, episode_title, episode_date, episode_description, episode_chapters = dictCreation(entry, i)
                # The file path is not known until the episode is downloaded
                insertEntry(db_file, podcast_title, episode_link, episode_title, episode_date, podcast_image, episode_description, "", episode_chapters)
                added.append((episode_link, episode_title, episode_date))
            elif not row[7] and row[1] != getEpisodeLink(entry):
                updateEpisodeLink(db_file, row[12], getEpisodeLink(entry))
            # Known episodes are only looked at again if something is still missing
            if row is None or (row[13] is None and entry.get('itunes_duration')) or (entry.get('image') and row[4] == podcast_image):
                saveEpisodeExtras(db_file, podcast_title, *key, entry)
            wanted.add((podcast_title, *key))
        except Exception as e:
            print(f"Skipping an episode of {podcast_title}: {e!r}")
    if newest is not None:
        added += listEpisodes(db_file, podcast_title, podcast_image, feed.entries[newest:], known)
    announceEpisodes(db_file, podcast_title, added, known, known_links)
    return wanted

## Lists a podcast's episodes right away, without waiting for downloads that are running
def updateFeedNow(db_file, url):
    try:
        updateFeed(db_file, url, downloadLimit(gatherSettings(db_file), gatherDownloadLimits(db_file).get(url)))
    except Exception as e:
        print(f"Could not update feed {url}: {e!r}")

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
    download_dir = paths.onDisk(download_dir)
    os.makedirs(download_dir, exist_ok=True)
    return shutil.disk_usage(download_dir).free < MIN_FREE_SPACE

## Returns True if the episode was downloaded. Errors are reported here, so they can't stop other downloads
def saveEpisode(db_file, episode_id, podcast_title, episode_link, episode_title, episode_date, download_dir, ntfy_url):
    podcast_dir = str(download_dir + "/" + podcast_title)
    try:
        print("Downloading " + podcast_title + " - " + episode_title)
        file_path = episodeDownload(podcast_dir, episode_title, episode_link, episode_date, episode_id)
        if file_path is not None:
            podcastDownloaded(db_file, episode_id, file_path)
            fetchChaptersOnce(db_file, episode_id)
            fetchImageOnce(db_file, episode_id)
            scanDownload(db_file, episode_id)
            return True
    except EpisodeMissing as e:
        print(f"{podcast_title} - {episode_title} is not available: {e}")
        if episodeMissing(db_file, episode_id) == 1:
            ntfyEpisodeMissing(ntfy_url, podcast_title, episode_title)
        return False
    except Exception:
        traceback.print_exc()
    # Left as not downloaded, so it can be tried again
    ntfyDownloadFailed(ntfy_url, podcast_title, episode_title)
    return False

## Runs a few at a time
def newPodcastDownload(db_file, new_podcast, url, limit, download_dir, ntfy_url, results):
    podcast_title, episode_link, episode_title, episode_date = new_podcast[:4]
    episode_id = new_podcast[12]
    # Already picked by hand
    if not claimDownload(episode_id):
        return
    try:
        if not stillWanted(db_file, url, limit):
            return
        if isDiskFull(download_dir):
            with downloading_lock:
                results["disk full"] += 1
            return
        if not saveEpisode(db_file, episode_id, podcast_title, episode_link, episode_title, episode_date, download_dir, ntfy_url):
            return
    except Exception:
        traceback.print_exc()
        return
    finally:
        downloading.discard(episode_id)
    with downloading_lock:
        results["finished"] += 1

def downloadPicked(db_file, episode_id):
    try:
        with manual_downloads:
            episode = getEpisodeDB(db_file, episode_id)
            # It can be removed or finish downloading while this waits
            if not episode or episode['downloaded']:
                return
            settings_dict = gatherSettings(db_file)
            download_dir, ntfy_url = settings_dict['download_dir'], settings_dict['ntfy_url']
            name = (episode['podcast_title'], episode['episode_title'])
            if isDiskFull(download_dir):
                ntfyMessage(ntfy_url, f"The disk is almost full, so {name[0]} - {name[1]} was not downloaded")
                return
            saveEpisode(db_file, episode_id, name[0], episode['episode_link'], name[1], episode['episode_date'], download_dir, ntfy_url)
    except Exception:
        traceback.print_exc()
    finally:
        downloading.discard(episode_id)

## Downloads one episode in the background, whatever the limits are. Returns False if there is no such episode
def downloadEpisode(db_file, episode_id):
    episode = getEpisodeDB(db_file, episode_id)
    if not episode:
        return False
    if not episode['downloaded'] and claimDownload(episode_id):
        threading.Thread(target=downloadPicked, args=(db_file, episode_id), daemon=True).start()
    return True

## Deletes a download that the user picked. Returns False if another device is playing it
def removeDownload(db_file, episode, device):
    # Positions are saved every 10 seconds while an episode plays
    if episode["progress_device"] != device and (episode["progress_time"] or 0) > time.time() - 30:
        return False
    deleteDownload(db_file, episode["episode_id"])
    return True

## Deletes the downloads of episodes that were played a while ago, if the user turned that on
def deleteOldPlayed(db_file):
    for episode_id, name in gatherOldPlayed(db_file):
        try:
            if deleteDownload(db_file, episode_id):
                print(f"Deleted the download of {name}, it was played")
        except Exception as e:
            print(f"Could not delete the download of {name}: {e!r}")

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
        # First, so there is more space for the new ones
        deleteOldPlayed(db_file)
        print("Attempting new downloads...")
        start_time = time.time()
        settings_dict = gatherSettings(db_file)
        download_dir = settings_dict['download_dir']
        ntfy_url = settings_dict['ntfy_url']
        queue = newPodcastDLDB(db_file, settings_dict)
        results = {"finished": 0, "disk full": 0}
        with ThreadPool(PARALLEL_DOWNLOADS) as pool:
            jobs = [(db_file, new_podcast, url, limit, download_dir, ntfy_url, results) for new_podcast, url, limit in queue]
            pool.starmap(newPodcastDownload, jobs, chunksize=1)
        duration = time.time() - start_time
        print(f"Downloads finished: {results['finished']} of {len(queue)} in {round(duration)} seconds")
        if results["disk full"]:
            print(f"DISK ALMOST FULL: skipped {results['disk full']} episodes")
            ntfyMessage(ntfy_url, f"The disk is almost full, so {results['disk full']} episodes were not downloaded")
    finally:
        download_lock.release()
