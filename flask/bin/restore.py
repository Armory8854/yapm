# Rebuilds the database from what is on disk: subscriptions from the OPML file,
# and episodes from the podcast folder. Safe to run on every start.
import os
import re
import traceback
from . import paths
from .db import gatherPodcastSources, gatherSettings, gatherEpisodePaths, insertPodcast, insertDownloadedEpisode, podcastsMissingMetadata, updatePodcastMetadata
from .downloader import AUDIO_EXTENSIONS, episodeBaseName
from .episode_extras import saveEpisodeExtras
from .new_podcast_download import download_lock
from .parser import dateParser, dictCreation, exportToOPML, readOPML, urlPagination

## Fast and offline, so it can run before the app starts serving pages
def syncOPML(db_file, opml_file):
    if gatherPodcastSources(db_file)[0]:
        exportToOPML(db_file, opml_file)
        return
    for podcast_title, podcast_url in readOPML(opml_file):
        print(f"Restoring {podcast_title} from OPML")
        insertPodcast(db_file, podcast_title, podcast_url)

## Audio files in a podcast's folder that the database does not know about
def findUnknownFiles(podcast_dir, known_paths):
    if not os.path.isdir(paths.onDisk(podcast_dir)):
        return {}
    unknown = {}
    for file_name in sorted(os.listdir(paths.onDisk(podcast_dir))):
        base_name, extension = os.path.splitext(file_name)
        file_path = podcast_dir + "/" + file_name
        if extension.lower() in AUDIO_EXTENSIONS and file_path not in known_paths:
            unknown[base_name] = file_path
    return unknown

def restorePodcastEpisodes(db_file, podcast_title, podcast_url, unknown):
    podcast_image = str("static/image/" + podcast_title + ".jpg")
    # The feed has the real titles, descriptions and chapters
    try:
        entries = urlPagination(podcast_url, "all")[0]
    except Exception as e:
        print(f"Could not read feed {podcast_url}, using file names instead: {e!r}")
        entries = []
    for i, entry in enumerate(entries):
        try:
            if episodeBaseName(entry['title'], dateParser(entry['published'])) not in unknown:
                continue
            episode_link, episode_title, episode_date, episode_description, episode_chapters = dictCreation(entry, i)
        except Exception as e:
            print(f"Skipping a feed entry: {e!r}")
            continue
        file_path = unknown[episodeBaseName(episode_title, episode_date)]
        if insertDownloadedEpisode(db_file, podcast_title, episode_link, episode_title, episode_date, podcast_image, episode_description, file_path, episode_chapters):
            del unknown[episodeBaseName(episode_title, episode_date)]
            saveEpisodeExtras(db_file, podcast_title, episode_title, episode_date, entry)
    # Old episodes drop out of feeds, but a backup should still be playable
    for base_name, file_path in unknown.items():
        match = re.match(r"(\d{4}-\d{2}-\d{2})-(.+)", base_name)
        episode_date, name = match.groups() if match else ("", base_name)
        insertDownloadedEpisode(db_file, podcast_title, "", name.replace("-", " "), episode_date, podcast_image, "", file_path, "")

def restoreEpisodes(db_file):
    # A download that is still running must not be mistaken for an unknown file
    with download_lock:
        download_dir = gatherSettings(db_file)['download_dir']
        known_paths = gatherEpisodePaths(db_file)
        titles, _, urls = gatherPodcastSources(db_file)
        for podcast_title, podcast_url in zip(titles, urls):
            unknown = findUnknownFiles(download_dir + "/" + podcast_title, known_paths)
            if unknown:
                print(f"Found {len(unknown)} episodes on disk for {podcast_title}")
                restorePodcastEpisodes(db_file, podcast_title, podcast_url, unknown)

## Needs the network, so run it in the background
def restoreFromDisk(db_file):
    try:
        restoreEpisodes(db_file)
        for podcast_title, podcast_url in podcastsMissingMetadata(db_file):
            updatePodcastMetadata(db_file, podcast_title, podcast_url)
    except Exception:
        traceback.print_exc()
