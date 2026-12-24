import threading
import time
import traceback
from gevent.pool import Pool
from .parser import dictCreation, urlPagination
from .db import insertEntry, downloadSearch, gatherPodcastSources, gatherSettings, podcastDownloaded
from .downloader import episodeDownload
from .episode_extras import saveEpisodeExtras
from .ntfy import ntfyMessage, ntfyDownloadFinished, ntfyDownloadFailed

# More than this mostly makes a Raspberry Pi's SD card the bottleneck
PARALLEL_DOWNLOADS = 3

# Stops the hourly job and the download button from running at the same time
download_lock = threading.Lock()
# Held by the one run that is waiting for its turn
waiting_lock = threading.Lock()

def newPodcastDLDB(db_file, settings_dict, urls):
    download_all = settings_dict['download_all']
    max_downloads = settings_dict['max_downloads']
    for url in urls:
        # One broken feed should not stop the others from updating
        try:
            if download_all == 1:
                values = urlPagination(url, "all")
            else:
                values = urlPagination(url, max_downloads)
            entries = values[0]
            podcast_title = values[1]
            podcast_image = str("static/image/" + podcast_title + ".jpg")
            for i, entry in enumerate(entries):
                episode_link, episode_title, episode_date, episode_description, episode_chapters = dictCreation(entry, i)
                # The file path is not known until the episode is downloaded
                insertEntry(db_file, podcast_title, episode_link, episode_title, episode_date, podcast_image, episode_description, "", episode_chapters)
                saveEpisodeExtras(db_file, podcast_title, episode_title, episode_date, entry)
        except Exception as e:
            print(f"Could not update feed {url}: {e!r}")

    new_podcasts = downloadSearch(db_file)
    return new_podcasts

## Runs a few at a time. An error here must not stop the other downloads
def newPodcastDownload(db_file, new_podcast, download_dir, ntfy_url):
    podcast_title, episode_link, episode_title, episode_date = new_podcast[:4]
    episode_id = new_podcast[12]
    podcast_dir = str(download_dir + "/" + podcast_title)
    print("Downloading " + podcast_title + " - " + episode_title)
    try:
        file_path = episodeDownload(podcast_dir, episode_title, episode_link, episode_date, episode_id)
        if file_path is not None:
            podcastDownloaded(db_file, episode_id, file_path)
    except Exception:
        traceback.print_exc()
        file_path = None
    if file_path is None:
        # Left as not downloaded, so the next run tries it again
        ntfyDownloadFailed(ntfy_url, podcast_title, episode_title)
    else:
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
        urls = gatherPodcastSources(db_file)[2]
        pool = Pool(PARALLEL_DOWNLOADS)
        for new_podcast in newPodcastDLDB(db_file, settings_dict, urls):
            pool.spawn(newPodcastDownload, db_file, new_podcast, download_dir, ntfy_url)
        pool.join()
        duration = time.time() - start_time
        print("Duration: " + str(duration))
        ntfyMessage(ntfy_url, str("Downloads finished. Total time " + str(duration) + " Seconds"))
    finally:
        download_lock.release()
