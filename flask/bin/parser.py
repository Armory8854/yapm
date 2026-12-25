from datetime import datetime
import dateutil.parser
from bs4 import BeautifulSoup
import json
import os
import requests
from opml import OpmlDocument
from pathlib import Path
from .db import gatherPodcastSources, newPodcastSourceDB
from .feed import readFeed
from .util import REQUEST_HEADERS

def jsonPrettyPrint(data):
    json_object = data
    json_pretty = json.dumps(json_object, indent=2)
    print(json_pretty)    

def htmlPrettyPrint(html):
    soup = BeautifulSoup(html, 'html.parser')
    html_pretty = soup.get_text()
    return html_pretty

def dateParser(date):
    date_string = date
    date_obj = dateutil.parser.parse(date_string) 
    parsed_date = date_obj.strftime('%Y-%m-%d')
    return parsed_date

def maxDownloadsCheck(feed_len, max_downloads):
    if max_downloads == "all":
        max_downloads = feed_len
    if feed_len < max_downloads:
        max_downloads = feed_len
        print("New max Downloads: " + str(max_downloads))
    return max_downloads

def urlPagination(url, max_downloads, page_number=1):
    d = readFeed(url, None if max_downloads == "all" else max_downloads * page_number)
    feed_len = len(d['entries'])
    max_downloads = maxDownloadsCheck(feed_len, max_downloads)
    page_size = max_downloads
    podcast_title = d['feed']['title']
    podcast_image = d.feed.image['href']
    start_index = (page_number - 1) * page_size
    end_index = start_index + page_size
    entries = d.entries[start_index:end_index]
    return entries, podcast_title, podcast_image

## Prefer an audio enclosure, then any enclosure, then whatever link there is
def getEpisodeLink(entry):
    enclosures = [link for link in entry['links'] if link.get('rel') == 'enclosure' and link.get('href')]
    for link in enclosures:
        if link.get('type', '').startswith('audio/'):
            return link['href']
    if enclosures:
        return enclosures[0]['href']
    return entry['links'][0]['href']

## Raises a RequestException if the server can't be reached
def fetchChapters(chapters_url, timeout=10):
    response = requests.get(chapters_url, headers=REQUEST_HEADERS, timeout=timeout)
    try:
        return bytes(json.dumps(response.json()['chapters']), 'utf-8')
    except (ValueError, KeyError, TypeError):
        print("JSON error for some reason")
        return ""

def dictCreation(entry, iteration):
    print(entry)
    episode_link = getEpisodeLink(entry)
    print(episode_link)
    episode_title = entry['title']
    episode_date = dateParser(entry['published'])
    episode_description = str(entry['description'])
    # Podcasts have chapters you know! but only sometimes :(
    try:
        episode_chapters = fetchChapters(entry['podcast_chapters']['url'])
    except (KeyError, requests.exceptions.RequestException) as e:
        print(f"{episode_title} has no chapters, or an error occured")
        print(f"{e}")
        episode_chapters = ""
    return episode_link, episode_title, episode_date, episode_description, episode_chapters

# This may need looked over again, it seems a lot more complicated than needed. 
def indexMetaGathering(db_file):
    # First define ARRAYS / LISTS to insert together later
    meta_array = []
    titles = []
    images = []
    # Should be made into entries. Also db_urls is not used as of 2023-05-16
    sources = gatherPodcastSources(db_file)
    db_titles = sources[0]
    db_images = sources[1]
    print(db_titles)
    print(db_images)
    # Define the DICT to store all values
    meta_dict = {}
    for i in range(len(db_titles)):
        # First gather the VALUES
        podcast_title = db_titles[i]
        podcast_image = db_images[i]
        # Then, append these to the proper arrays
        titles.append(podcast_title)
        images.append(podcast_image)
    # Finally, add them to the final dict
    for i in range(len(titles)):
        meta_dict = {
            'title':titles[i],
            'image':images[i]
        }
        meta_array.append(meta_dict)
    return meta_array


def initOPML(opml_file):
    print("INIT OPML STARTED")
    opml = OpmlDocument(title='YAPM Podcast Subscriptions')
    data_path = Path("./data")
    data_path.mkdir(parents=True, exist_ok=True)
    if not Path(opml_file).exists():
        opml.dump(opml_file, pretty=True)
    else:
        print('OPML FILE EXISTS')

def exportToOPML(db_file, opml_file):
    opml = OpmlDocument() 
    data = gatherPodcastSources(db_file)
    titles = data[0]
    urls = data[2]
    for i in range(len(titles)):
        opml.add_rss(
            title=titles[i], 
            text=titles[i],
            xml_url=urls[i]
        )
    # The database can be rebuilt from this file, so never leave it half written
    temp_file = opml_file + ".tmp"
    opml.dump(temp_file, pretty=True)
    os.replace(temp_file, opml_file)

## Returns a list of (title, url)
def readOPML(opml_file):
    with open(opml_file, 'rb') as f:
        contents = f.read()

    soup = BeautifulSoup(contents, features='xml')
    items = soup.find_all("outline")
    # Outlines without a url are folders
    return [(item.get("title") or item.get("text") or item["xmlUrl"], item["xmlUrl"]) for item in items if item.get("xmlUrl")]

def importOPML(db_file, opml_file):
    for podcast_title, podcast_url in readOPML(opml_file):
        newPodcastSourceDB(db_file, podcast_title, podcast_url)
