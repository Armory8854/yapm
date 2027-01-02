import os
import shutil
import sqlite3
import time
import math
import json
import re
from collections import Counter
from pathlib import Path
from . import paths
from .downloader import imageDownload
from .feed import readFeed
from .groups import initGroups, leaveGroups, oldestFirstGroups, setGroupOrder
from .stats import initStats
from .podcast_index import getPodDesc, getPodcastID, getPodV4V
from .util import isWebLink

sqlite3.enable_callback_tracebacks(True)
# Different podcasts can share episode titles, so title alone is not unique.
# Other code reads these columns by position, so only add new ones at the end
init_episodes_command = """ CREATE TABLE IF NOT EXISTS episodes(
    podcast_title TEXT,
    episode_link TEXT,
    episode_title TEXT,
    episode_date TEXT,
    episode_image TEXT,
    episode_description TEXT,
    download_dir TEXT,
    downloaded INTEGER,
    file_path TEXT,
    episode_played INT,
    current_progress INT,
    episode_chapters BLOB,
    episode_id INTEGER PRIMARY KEY,
    episode_length INTEGER,
    missing_count INTEGER DEFAULT 0,
    retry_after INTEGER DEFAULT 0,
    chapters_url TEXT,
    image_url TEXT,
    progress_time REAL DEFAULT 0,
    progress_device TEXT,
    played_time REAL,
    file_deleted INTEGER DEFAULT 0,
    silence TEXT,
    UNIQUE(podcast_title, episode_title, episode_date),
    FOREIGN KEY(podcast_title) REFERENCES podcasts(podcast_title)
);"""

# General DB Functions, mainly executeDB #
## Generic sql query function
def executeDB(db_file,command,values=None,):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    if values == None:
        cur.execute(command)
    else:
        cur.execute(command, values)
    con.commit()
    con.close()    

## Upgrades databases from when episode titles had to be unique across all podcasts
def migrateEpisodes(db_file):
    con = sqlite3.connect(db_file, isolation_level=None)
    try:
        columns = [row[1] for row in con.execute("PRAGMA table_info(episodes);")]
        if "episode_id" in columns:
            return
        print("UPGRADING EPISODES TABLE")
        shutil.copy2(db_file, db_file + ".bak")
        names = ", ".join(columns)
        con.execute("BEGIN IMMEDIATE")
        con.execute("ALTER TABLE episodes RENAME TO episodes_old")
        con.execute(init_episodes_command)
        con.execute(f"INSERT INTO episodes({names}) SELECT {names} FROM episodes_old")
        con.execute("DROP TABLE episodes_old")
        con.execute("COMMIT")
    finally:
        # Closing without a commit rolls everything back
        con.close()

## Upgrades databases from before these columns existed
def addNewColumns(db_file):
    new_columns = [
        ("episodes", "episode_length", "INTEGER"),
        # How often the server said the episode does not exist, and when to ask again
        ("episodes", "missing_count", "INTEGER DEFAULT 0"),
        ("episodes", "retry_after", "INTEGER DEFAULT 0"),
        # Fetched when the episode is first played or downloaded, then emptied
        ("episodes", "chapters_url", "TEXT"),
        ("episodes", "image_url", "TEXT"),
        # When the position was reached, so one that arrives late can't replace a newer one
        ("episodes", "progress_time", "REAL DEFAULT 0"),
        # The window where play was pressed last. Others can't change the position
        ("episodes", "progress_device", "TEXT"),
        # When it was marked as played, and if its download was deleted, so it is not downloaded again
        ("episodes", "played_time", "REAL"),
        ("episodes", "file_deleted", "INTEGER DEFAULT 0"),
        # The pauses in the downloaded file as JSON, empty until silence.py looked for them
        ("episodes", "silence", "TEXT"),
        # When someone last played an episode with skipping silence on
        ("settings", "silence_used", "REAL DEFAULT 0"),
        # Empty uses the setting for all podcasts, 0 is every episode, -1 is none
        ("podcasts", "download_limit", "INTEGER"),
        # Added by the user, and used instead of the feed's own link in podcast_value_link
        ("podcasts", "support_link", "TEXT"),
        # The order of each podcast's list, and of the list of all podcasts
        ("podcasts", "oldest_first", "INTEGER DEFAULT 0"),
        ("settings", "oldest_first", "INTEGER DEFAULT 0"),
        # Empty uses the speed of the browser or phone
        ("podcasts", "speed", "REAL"),
        # How far into an episode it counts as played, 100 is only at the end
        ("settings", "played_percent", "INTEGER DEFAULT 95"),
        # Ids of the episodes that play next, as a JSON list
        ("settings", "play_queue", "TEXT DEFAULT '[]'"),
        # Deletes the downloads of played episodes after this many days
        ("settings", "delete_played", "INTEGER DEFAULT 0"),
        ("settings", "delete_played_days", "INTEGER DEFAULT 7"),
    ]
    con = sqlite3.connect(db_file)
    for table, column, column_type in new_columns:
        if column not in [row[1] for row in con.execute(f"PRAGMA table_info({table});")]:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
    # It is not known when these were played, so their days start now
    con.execute("UPDATE episodes SET played_time=? WHERE episode_played=1 AND played_time IS NULL", (time.time(),))
    con.commit()
    con.close()

## The init DB for first runs / testing purposes
def initDB(db_file):
    print("DB INIT STARTED")
    # Establish the data path
    data_path = Path(paths.DATA)
    data_path.mkdir(parents=True, exist_ok=True)
    # Establish directory to store podcasts
    podcast_path = Path(paths.PODCASTS)
    podcast_path.mkdir(parents=True, exist_ok=True)
    # Establish directory to store images
    image_path = Path(paths.IMAGES)
    image_path.mkdir(parents=True, exist_ok=True)
    # Establish the database file path
    db_path = Path(db_file)
    # Make the DB if it doesn't exist
    if not db_path.exists():
        clear_tables = [ "episodes", "podcasts", "settings", "lightning" ]
        init_podcasts_command = """ CREATE TABLE IF NOT EXISTS podcasts(
            podcast_title TEXT,
            podcast_url TEXT,
            podcast_image TEXT,
            podcast_description TEXT, 
            podcast_index_id INTEGER,
            podcast_value_link TEXT,
            download_limit INTEGER,
            support_link TEXT,
            oldest_first INTEGER DEFAULT 0,
            speed REAL,
            UNIQUE(podcast_url)
        );"""
        init_settings_command = """ CREATE TABLE IF NOT EXISTS settings(
            max_downloads INT,
            download_all INT,
            download_dir STR,
            ntfy_url STR,
            oldest_first INTEGER DEFAULT 0,
            played_percent INTEGER DEFAULT 95,
            play_queue TEXT DEFAULT '[]',
            delete_played INTEGER DEFAULT 0,
            delete_played_days INTEGER DEFAULT 7,
            silence_used REAL DEFAULT 0
        );"""
        init_lightning_command = """ CREATE TABLE IF NOT EXISTS lightning(
            podcast_title TEXT,
            split_name TEXT,
            type TEXT,
            address TEXT,
            split_percent INTEGER,
            UNIQUE(address),
            FOREIGN KEY(podcast_title) REFERENCES podcasts(podcast_title)
        );"""
        default_settings_command = "INSERT INTO settings(max_downloads, download_all, download_dir, ntfy_url) VALUES(1,0,'static/podcasts','http://127.0.0.1:8001');"
        init_commands = [ init_podcasts_command, init_episodes_command, init_lightning_command, init_settings_command ]

        for i in clear_tables:
            clear_command = "DROP TABLE IF EXISTS " + i + ";"
            executeDB(db_file, clear_command)

        for i in init_commands:
            executeDB(db_file, i)

        executeDB(db_file, default_settings_command)
    else:
        print("DB ALREADY EXISTS")
        migrateEpisodes(db_file)
        addNewColumns(db_file)
    initStats(db_file)
    initGroups(db_file)

# New Podcast functions #
## Inserts new *EPISODES* into the PODCAST table
def insertEntry(db_file, podcast_title, episode_link, episode_title, episode_date, episode_image, episode_description, file_path, episode_chapters):
    episode_description = str(episode_description).replace("\n","-")
    command = "INSERT OR IGNORE INTO episodes(podcast_title, episode_link, episode_title, episode_date, episode_image, episode_description, file_path, episode_played, downloaded, current_progress, episode_chapters) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    values = podcast_title, episode_link, episode_title, episode_date, episode_image, str(episode_description), str(file_path), "0", "0", "0", episode_chapters
    executeDB(db_file, command, values)

## Lists episodes that can be streamed or downloaded later. All at once, because there can be hundreds
def insertListedEpisodes(db_file, rows):
    con = sqlite3.connect(db_file)
    con.executemany("""INSERT OR IGNORE INTO episodes(podcast_title, episode_link, episode_title, episode_date, episode_image, episode_description, episode_length, chapters_url, image_url, file_path, episode_played, downloaded, current_progress, episode_chapters)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 0, 0, '')""", rows)
    con.commit()
    con.close()

## Audio links of every saved episode
def gatherEpisodeLinks(db_file):
    con = sqlite3.connect(db_file)
    links = {row[0] for row in con.execute("SELECT episode_link FROM episodes WHERE episode_link!=''")}
    con.close()
    return links

## One episode as a dictionary, or None
def getEpisodeDB(db_file, episode_id):
    con = sqlite3.connect(db_file)
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()
    con.close()
    return dict(row) if row else None

# Downloaded, or still on its server so it can be streamed
PLAYABLE = "(downloaded=1 OR (COALESCE(missing_count, 0)=0 AND (episode_link LIKE 'http://%' OR episode_link LIKE 'https://%')))"

## Every episode that can be played, newest first, or only the ones of some podcasts. Leaves out ones that are gone from their server.
## Descriptions and chapters are left out because they are long
def gatherPlayableEpisodes(db_file, limit=-1, podcasts=None):
    titles = None if podcasts is None else json.dumps(podcasts)
    con = sqlite3.connect(db_file)
    con.row_factory = sqlite3.Row
    rows = con.execute("""SELECT episode_id, podcast_title, episode_title, episode_date, episode_image, episode_link, file_path, downloaded, episode_played, episode_length
        FROM episodes WHERE """ + PLAYABLE + """ AND (? IS NULL OR podcast_title IN (SELECT value FROM json_each(?)))
        ORDER BY episode_date DESC, episode_id LIMIT ?""", (titles, titles, limit)).fetchall()
    con.close()
    return [dict(row) for row in rows]

def saveChapters(db_file, episode_id, episode_chapters):
    executeDB(db_file, "UPDATE episodes SET episode_chapters=?, chapters_url=NULL WHERE episode_id=?", (episode_chapters, episode_id))

def saveImage(db_file, episode_id, episode_image):
    executeDB(db_file, "UPDATE episodes SET episode_image=?, image_url=NULL WHERE episode_id=?", (episode_image, episode_id))

## None keeps what is already saved
def updateEpisodeExtras(db_file, podcast_title, episode_title, episode_date, episode_length, episode_image):
    command = """UPDATE episodes SET episode_length=COALESCE(?, episode_length), episode_image=COALESCE(?, episode_image)
        WHERE podcast_title=? AND episode_title=? AND episode_date=?"""
    executeDB(db_file, command, (episode_length, episode_image, podcast_title, episode_title, episode_date))

## Episodes of a podcast that are already saved, as {(title, date): row}
def gatherKnownEpisodes(db_file, podcast_title):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT * FROM episodes WHERE podcast_title=?", (podcast_title,)).fetchall()
    con.close()
    return {(row[2], row[3]): row for row in rows}

## Podcasts sometimes fix a broken link later
def updateEpisodeLink(db_file, episode_id, episode_link):
    executeDB(db_file, "UPDATE episodes SET episode_link=? WHERE episode_id=?", (episode_link, episode_id))

## Checks for new possible downloads, newest first. Skips missing episodes until it is time to ask again,
## and ones whose download was deleted
def downloadSearch(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT * FROM episodes WHERE downloaded=0 AND COALESCE(file_deleted, 0)=0 AND COALESCE(retry_after, 0)<=? ORDER BY episode_date DESC, episode_id", (int(time.time()),)).fetchall()
    con.close()
    return rows

## Asks again after 1 day, then 2, 4, 8 and so on, up to 30. Returns how often it has been missing
def episodeMissing(db_file, episode_id):
    con = sqlite3.connect(db_file)
    count = (con.execute("SELECT missing_count FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()[0] or 0) + 1
    days = min(2 ** (count - 1), 30)
    con.execute("UPDATE episodes SET missing_count=?, retry_after=? WHERE episode_id=?", (count, int(time.time()) + days * 86400, episode_id))
    con.commit()
    con.close()
    return count

## How many episodes of each podcast are gone from its server
def countMissing(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_title, COUNT(*) FROM episodes WHERE downloaded=0 AND missing_count>0 GROUP BY podcast_title;").fetchall()
    con.close()
    return dict(rows)

## Each podcast's own limit by feed link: None for the default, 0 for every episode, -1 for none
def gatherDownloadLimits(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_url, download_limit FROM podcasts;").fetchall()
    con.close()
    return dict(rows)

def setDownloadLimit(db_file, podcast_url, download_limit):
    executeDB(db_file, "UPDATE podcasts SET download_limit=? WHERE podcast_url=?", (download_limit, podcast_url))

# Skipping silence #
SILENCE_USED = 30 * 86400

## Remembers that someone wants to skip silence. Once a day is enough
def markSilenceUsed(db_file):
    executeDB(db_file, "UPDATE settings SET silence_used=? WHERE COALESCE(silence_used, 0)<?", (time.time(), time.time() - 86400))

## If someone did in the last 30 days, so new downloads can be ready for it
def usesSilence(db_file):
    return (gatherSettings(db_file)["silence_used"] or 0) > time.time() - SILENCE_USED

## If it is a download that nobody looked for pauses in yet
def needsScan(db_file, episode_id):
    con = sqlite3.connect(db_file)
    row = con.execute("SELECT 1 FROM episodes WHERE episode_id=? AND downloaded=1 AND silence IS NULL", (episode_id,)).fetchone()
    con.close()
    return row is not None

## Only if it is still the same file, because it can be deleted during the scan
def saveSilence(db_file, episode_id, file_path, silence):
    executeDB(db_file, "UPDATE episodes SET silence=? WHERE episode_id=? AND file_path=? AND downloaded=1", (silence, episode_id, file_path))

## None if nobody looked for them yet, or if the episode is not downloaded
def getSilence(db_file, episode_id):
    con = sqlite3.connect(db_file)
    row = con.execute("SELECT silence FROM episodes WHERE episode_id=? AND downloaded=1", (episode_id,)).fetchone()
    con.close()
    return json.loads(row[0]) if row and row[0] else None

# Support links #
## Pages where people support a podcast. Only plain names, because saved descriptions have "-" where lines ended
SUPPORT_PAGE = re.compile(r"\b(patreon\.com/(?:cw?/|join/)?(?!(?:posts|user|join|collection|cw?)\b)\w+|ko-fi\.com/\w+|buymeacoffee\.com/\w+)", re.ASCII | re.IGNORECASE)

def saveFeedSupportLink(db_file, podcast_url, link):
    executeDB(db_file, "UPDATE podcasts SET podcast_value_link=? WHERE podcast_url=? AND podcast_value_link IS NOT ?", (link, podcast_url, link))

## An empty link goes back to the one from the feed
def setSupportLink(db_file, podcast_url, link):
    executeDB(db_file, "UPDATE podcasts SET support_link=? WHERE podcast_url=?", (link, podcast_url))

## The support page that most of the newest episodes mention, and if it is safe to use without asking.
## A guest's page is only in an episode or two, the podcast's own is in nearly all of them
def findSupportLink(db_file, podcast_title):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT episode_description FROM episodes WHERE podcast_title=? ORDER BY episode_date DESC LIMIT 20", (podcast_title,)).fetchall()
    con.close()
    pages = Counter()
    names = {}
    for (description,) in rows:
        found = {page.lower(): page for page in SUPPORT_PAGE.findall(description or "")}
        names.update(found)
        pages.update(found.keys())
    if not pages:
        return "", False
    page, count = pages.most_common(1)[0]
    return "https://" + names[page], count >= 3 and count * 2 >= len(rows)

## The support links of each podcast by feed link, or of only one podcast. "used" is the one to show,
## "source" is where it came from, and "suggestion" is one that the user has to confirm first
def gatherSupportLinks(db_file, podcast_title=None):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_url, podcast_title, support_link, podcast_value_link FROM podcasts WHERE ? IS NULL OR podcast_title=?", (podcast_title, podcast_title)).fetchall()
    con.close()
    links = {}
    for podcast_url, title, added, feed in rows:
        podcast = {"title": title, "added": added or "", "used": "", "source": "", "suggestion": ""}
        if isWebLink(added):
            podcast.update(used=added, source="added")
        elif isWebLink(feed):
            podcast.update(used=feed, source="feed")
        else:
            found, sure = findSupportLink(db_file, title)
            podcast.update({"used": found, "source": "episodes"} if sure else {"suggestion": found})
        links[podcast_url] = podcast
    return links

# Order of the episode lists #
## Podcasts and groups that are listed and played oldest first. "" is the list of all podcasts
def gatherOldestFirst(db_file):
    con = sqlite3.connect(db_file)
    titles = [row[0] for row in con.execute("SELECT podcast_title FROM podcasts WHERE oldest_first=1")]
    if con.execute("SELECT oldest_first FROM settings").fetchone()[0]:
        titles.append("")
    con.close()
    return titles + oldestFirstGroups(db_file)

def setOldestFirst(db_file, podcast_title, oldest_first):
    if setGroupOrder(db_file, podcast_title, oldest_first):
        return
    if podcast_title:
        executeDB(db_file, "UPDATE podcasts SET oldest_first=? WHERE podcast_title=?", (oldest_first, podcast_title))
    else:
        executeDB(db_file, "UPDATE settings SET oldest_first=?", (oldest_first,))

# Speed of each podcast #
## The speeds to choose from. Smaller steps up to 2x, where they are easier to hear
SPEEDS = (0.75, 1, 1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.6, 1.7, 1.75, 1.8, 1.9, 2, 2.25, 2.5, 2.75, 3)

## Only the podcasts with a speed of their own, by title
def gatherSpeeds(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_title, speed FROM podcasts WHERE speed IS NOT NULL").fetchall()
    con.close()
    return dict(rows)

## None goes back to the speed of the browser or phone. Returns what is wrong, or None if it was saved
def setSpeed(db_file, podcast_title, speed):
    if not isinstance(podcast_title, str):
        return "podcast has to be a title"
    if speed is not None and (isinstance(speed, bool) or speed not in SPEEDS):
        return "speed has to be null, or one of " + ", ".join(map(str, SPEEDS))
    con = sqlite3.connect(db_file)
    found = con.execute("UPDATE podcasts SET speed=? WHERE podcast_title=?", (speed, podcast_title)).rowcount
    con.commit()
    con.close()
    return None if found else "No such podcast"

# Play queue #
## Changes the queue and returns it, or only returns it without an action. Takes one change at a time
## instead of a whole list, so that a window with an old list can't undo what another one did
def playQueue(db_file, action=None, episode_ids=(), step=0):
    con = sqlite3.connect(db_file, isolation_level=None)
    try:
        # Nothing can change it between reading and saving
        con.execute("BEGIN IMMEDIATE" if action else "BEGIN")
        queue = json.loads(con.execute("SELECT play_queue FROM settings").fetchone()[0])
        # Each one only once
        episode_ids = list(dict.fromkeys(episode_ids))
        if action in ("add", "next", "remove"):
            queue = [episode_id for episode_id in queue if episode_id not in episode_ids]
        if action == "add":
            queue = queue + episode_ids
        elif action == "next":
            queue = episode_ids + queue
        elif action == "move":
            for episode_id in episode_ids:
                if episode_id in queue:
                    place = queue.index(episode_id)
                    queue.pop(place)
                    queue.insert(max(place + step, 0), episode_id)
        # Leaves out episodes of podcasts that were removed
        queue = [episode_id for episode_id in queue if con.execute("SELECT 1 FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()]
        if action:
            con.execute("UPDATE settings SET play_queue=?", (json.dumps(queue),))
        con.execute("COMMIT")
        return queue
    finally:
        con.close()

## Updates a podcast as downloaded
def podcastDownloaded(db_file, episode_id, file_path):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    command = "UPDATE episodes SET downloaded=1, file_deleted=0, silence=NULL, file_path=? WHERE episode_id=?"
    cur.execute(command, (file_path, episode_id))
    # Replaces an entry that was restored from only the file name
    cur.execute("DELETE FROM episodes WHERE file_path=? AND episode_link='' AND episode_id!=?", (file_path, episode_id))
    con.commit()
    con.close()
    
## Adds an episode that is already on disk, or marks it as downloaded if it was still waiting.
## Returns False if the episode already has a file
def insertDownloadedEpisode(db_file, podcast_title, episode_link, episode_title, episode_date, episode_image, episode_description, file_path, episode_chapters):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    command = """INSERT INTO episodes(podcast_title, episode_link, episode_title, episode_date, episode_image, episode_description, file_path, episode_played, downloaded, current_progress, episode_chapters)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, 0, ?)
        ON CONFLICT(podcast_title, episode_title, episode_date)
        DO UPDATE SET downloaded=1, file_deleted=0, silence=NULL, file_path=excluded.file_path WHERE downloaded=0"""
    cur.execute(command, (podcast_title, episode_link, episode_title, episode_date, episode_image, str(episode_description).replace("\n","-"), file_path, episode_chapters))
    inserted = cur.rowcount == 1
    con.commit()
    con.close()
    return inserted

# Deleting downloads #
## Deletes the file of an episode, which stays listed. Returns False if it is not downloaded
def deleteDownload(db_file, episode_id):
    con = sqlite3.connect(db_file, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT file_path FROM episodes WHERE episode_id=? AND downloaded=1", (episode_id,)).fetchone()
        if not row:
            return False
        con.execute("UPDATE episodes SET downloaded=0, file_deleted=1, silence=NULL, file_path='', missing_count=0, retry_after=0 WHERE episode_id=?", (episode_id,))
        # Episodes with nearly the same name and date can share a file
        if not con.execute("SELECT 1 FROM episodes WHERE file_path=? AND downloaded=1", row).fetchone():
            try:
                os.remove(paths.onDisk(row[0]))
            except FileNotFoundError:
                pass
        con.execute("COMMIT")
        return True
    finally:
        # Closing without a commit rolls back, so it still counts as downloaded if deleting failed
        con.close()

## Ids and names of the played episodes that are due to be deleted. The days start over when one is listened to again.
## Leaves out ones in the queue, and ones without a link, because those could never be played again
def gatherOldPlayed(db_file):
    settings_dict = gatherSettings(db_file)
    if not settings_dict['delete_played']:
        return []
    oldest = time.time() - settings_dict['delete_played_days'] * 86400
    con = sqlite3.connect(db_file)
    rows = con.execute("""SELECT episode_id, podcast_title || ' - ' || episode_title FROM episodes
        WHERE downloaded=1 AND episode_played=1 AND played_time<? AND COALESCE(progress_time, 0)<?
        AND (episode_link LIKE 'http://%' OR episode_link LIKE 'https://%')""", (oldest, oldest)).fetchall()
    con.close()
    queue = json.loads(settings_dict['play_queue'])
    return [row for row in rows if row[0] not in queue]

## File paths of every downloaded episode
def gatherEpisodePaths(db_file):
    return {row[8] for row in gatherDownloadedPodcasts(db_file)}

## New podcast source
def insertPodcast(db_file, podcast_title, podcast_url):
    command = "INSERT OR IGNORE INTO podcasts(podcast_title, podcast_url, podcast_image) VALUES (?, ?, ?)"
    executeDB(db_file, command, (podcast_title, podcast_url, "static/image/" + podcast_title + ".jpg"))

def newPodcastSourceDB(db_file, podcast_title, new_podcast_source):
    insertPodcast(db_file, podcast_title, new_podcast_source)
    updatePodcastMetadata(db_file, podcast_title, new_podcast_source)

## Cover art and Podcast Index info are nice to have, so a failure here must not lose the subscription
def updatePodcastMetadata(db_file, podcast_title, podcast_url):
    try:
        imageDownload(podcast_title, readFeed(podcast_url, 0).feed.image['href'])
    except Exception as e:
        print(f"Could not get cover art for {podcast_title}: {e!r}")
    try:
        podcast_index_id = getPodcastID(podcast_title)
        podcast_description = getPodDesc(podcast_title)
        getPodV4V(db_file, podcast_title, podcast_index_id)
        command = "UPDATE podcasts SET podcast_description=?, podcast_index_id=? WHERE podcast_url=?"
        executeDB(db_file, command, (podcast_description, podcast_index_id, podcast_url))
    except Exception as e:
        print(f"Could not get Podcast Index info for {podcast_title}: {e!r}")

## Podcasts restored from OPML, or added while the network was down
def podcastsMissingMetadata(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_title, podcast_url, podcast_image, podcast_index_id FROM podcasts;").fetchall()
    con.close()
    return [(row[0], row[1]) for row in rows if row[3] is None or not Path(paths.onDisk(row[2])).exists()]

## Gather podcast source info from the DB
def gatherPodcastSources(db_file):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    result = cur.execute("SELECT podcast_title, podcast_image, podcast_url FROM podcasts;").fetchall()
    podcast_title = [row[0] for row in result]
    podcast_image = [row[1] for row in result]
    podcast_url = [row[2] for row in result]    
    con.close()
    return podcast_title, podcast_image, podcast_url

def gatherDownloadedPodcasts(db_file):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    command = "SELECT * FROM episodes WHERE downloaded=1;"
    cur.execute(command)
    downloaded_podcasts = cur.fetchall()
    con.close()
    return downloaded_podcasts

## Javascript DB Functions 
## Marks episodes as played, or as not played
def episodesPlayedDB(db_file, episode_ids, played=True):
    con = sqlite3.connect(db_file)
    command = "UPDATE episodes SET episode_played=?, played_time=? WHERE episode_id=?"
    con.executemany(command, [(1 if played else 0, time.time() if played else None, episode_id) for episode_id in episode_ids])
    con.commit()
    con.close()

## The age is how many seconds ago the player was at this position. Only the window that has the
## episode can save, unless it claims it. Returns True if another window has it
def currentTimeDB(db_file, episode_id, current_time_post, age=0, device=None, claim=False):
    current_time_post = int(current_time_post) 
    print(f"Current Time: {current_time_post}")
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    progress_time = time.time() - max(age, 0)
    # Pages from before windows had a name send none, and those can always save
    command = """UPDATE episodes SET current_progress=?, progress_time=?, progress_device=COALESCE(?, progress_device)
        WHERE episode_id=? AND COALESCE(progress_time, 0)<=? AND (? OR ? IS NULL OR COALESCE(progress_device, ?)=?)"""
    cur.execute(command, (current_time_post, progress_time, device, episode_id, progress_time, claim, device, device, device))
    con.commit()
    row = cur.execute("SELECT progress_device FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()
    con.close()
    return bool(device and row and row[0] and row[0] != device)

## Gives the episode to this window. Returns the saved position and if another window had it, or None
def takeOverDB(db_file, episode_id, device):
    con = sqlite3.connect(db_file, isolation_level=None)
    # Nothing can save between reading and changing it
    con.execute("BEGIN IMMEDIATE")
    row = con.execute("SELECT current_progress, progress_device FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()
    con.execute("UPDATE episodes SET progress_device=? WHERE episode_id=?", (device, episode_id))
    con.execute("COMMIT")
    con.close()
    return (row[0] or 0, row[1] != device) if row else None

def getCurrentTimeDB(db_file, episode_id):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    command = "SELECT current_progress FROM episodes WHERE episode_id=?"
    cur.execute(command, (episode_id,))
    result = cur.fetchone()
    current_time_get = result[0]
    con.close()
    return current_time_get

## Position and played mark of every episode that was started or played
def gatherProgress(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT episode_id, current_progress, episode_played FROM episodes WHERE current_progress>0 OR episode_played=1 ORDER BY episode_id").fetchall()
    con.close()
    return [{"id": row[0], "position": row[1] or 0, "played": bool(row[2])} for row in rows]

def getDescriptionDB(db_file, episode_id):
    con = sqlite3.connect(db_file)
    result = con.execute("SELECT episode_description FROM episodes WHERE episode_id=?", (episode_id,)).fetchone()
    con.close()
    return (result and result[0]) or ""

def getChaptersDB(db_file, episode_id):
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    command = "SELECT episode_chapters FROM episodes WHERE episode_id=?"
    cur.execute(command, (episode_id,))
    result = cur.fetchone()
    result = result[0]
    print(result)
    if result:
        result = json.loads(result)
        print(f"{result} is NOT Null")
    else:
        result = [{
            "title": "No Chapters",
            "startTime": 0
        }]
        print(result)
    con.close()
    return result

## How many episodes of each podcast have not been played, downloaded or not
def countUnplayed(db_file):
    con = sqlite3.connect(db_file)
    rows = con.execute("SELECT podcast_title, COUNT(*) FROM episodes WHERE " + PLAYABLE + " AND episode_played=0 GROUP BY podcast_title;").fetchall()
    con.close()
    return dict(rows)

# Settings #
## Gather all settings as a dictionary for use anywhere
def gatherSettings(db_file):
    settings_dict = {}
    con = sqlite3.connect(db_file)
    cur = con.cursor()
    column_command = "PRAGMA table_info(settings);"
    rows_command = "SELECT * FROM settings;"
    columns_pre = cur.execute(column_command).fetchall()
    rows_pre = cur.execute(rows_command).fetchall()

    for column in range(len(columns_pre)):
        settings_dict.update({columns_pre[column][1]: rows_pre[0][column]})
    con.close()
    # The start command goes before the setting, which stays saved for when it is started without
    if paths.DOWNLOADS:
        settings_dict["download_dir"] = paths.DOWNLOADS
    return settings_dict

## The lowest and highest value of the settings that are a number
SETTING_LIMITS = {"max_downloads": (0, 9999), "played_percent": (50, 100), "delete_played_days": (1, 365)}

def withinLimits(name, value):
    lowest, highest = SETTING_LIMITS[name]
    return min(max(value, lowest), highest)

## Only the settings in changes. Their names go into the command, so never pass on names from outside
def changeSettings(db_file, changes):
    if changes:
        executeDB(db_file, f"UPDATE settings SET {', '.join(name + '=?' for name in changes)}", tuple(changes.values()))

## Udate db, mainly for settings. Without a download_dir, that one stays as it is
def updateDB(db_file, max_downloads, download_all, download_dir, ntfy_url, played_percent, delete_played, delete_played_days):
    command = "UPDATE settings SET max_downloads=?, download_all=?, download_dir=COALESCE(?, download_dir), ntfy_url=?, played_percent=?, delete_played=?, delete_played_days=?"
    values = max_downloads, download_all, download_dir, ntfy_url, played_percent, delete_played, delete_played_days
    executeDB(db_file, command, (values))

## Keep in mind this should remove all EPISODES too!
def removePodcastSource(db_file, remove_podcast_source):
    source_command = "DELETE FROM podcasts WHERE podcast_title=?"
    episodes_command = "DELETE FROM episodes WHERE podcast_title=?"
    commands = source_command, episodes_command
    for i in commands:
        # what is going on here with the comma?
        executeDB(db_file, i, (remove_podcast_source,))
    leaveGroups(db_file, remove_podcast_source)
    # New episodes can get the same ids, so the old ones can't stay in the queue
    playQueue(db_file, "remove")