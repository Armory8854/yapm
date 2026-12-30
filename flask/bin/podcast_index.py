import podcastindex
import requests
import time
import hashlib
import json
import configparser
import sqlite3
from . import paths

## There is no Podcast Index key, or still the one from the example
class NoKey(Exception):
    pass

def getConfigKeys(config_file):
    # A key can have a % in it
    config = configparser.ConfigParser(interpolation=None)
    config.read(config_file)
    api_key = config.get('api', 'api_key', fallback='')
    api_secret = config.get('api', 'api_secret', fallback='')
    if api_key in ('', 'YOUR_KEY') or api_secret in ('', 'YOUR_SECRET'):
        raise NoKey(f"No Podcast Index key in {config_file}")
    api_config = {
        "api_key": api_key,
        "api_secret": api_secret
    }
    return api_config

def setHeaders(api_config):
    api_key = api_config['api_key']
    api_secret = api_config['api_secret']
    current_time = int(time.time())
    data_to_hash = api_key + api_secret + str(current_time)
    sha_1 = hashlib.sha1(data_to_hash.encode()).hexdigest()
    api_headers = {
        "User-Agent": "YAPM - Yet Another Podcast Manager",
        "X-Auth-Key": api_key,
        "X-Auth-Date": str(current_time), 
        "Authorization": sha_1 
    }
    return api_headers

def setIndex(api_config):
    index = podcastindex.init(api_config)
    return index

def getRequest(r_url):
    api_config = getConfigKeys(paths.API_CONFIG)
    api_headers = setHeaders(api_config)
    setIndex(api_config)
    r = requests.get(url=r_url, headers=api_headers, timeout=15)
    response = r.content.decode("utf-8")
    json_response = json.loads(response)
    return json_response

def getPodDesc(podcast_title):
    search_url = str(f"https://api.podcastindex.org/api/1.0/search/bytitle?q={podcast_title}&pretty")
    json_response = getRequest(search_url)
    try:
        description = json_response['feeds'][0]['description']
        return description
    except IndexError:
        print("Podcast has no description")

def getValLink(podcast_title):
    search_url = str(f"https://api.podcastindex.org/api/1.0/search/bytitle?q={podcast_title}&pretty")
    json_response = getRequest(search_url)
    description = json_response['feeds'][0]['description']
    return description

def searchForPodcasts(search_term):
    search_list = []
    search_dict = {}
    max_page_size = 10
    print(str(f"Searching for: {search_term}"))
    search_url = str(f"https://api.podcastindex.org/api/1.0/search/bytitle?q={search_term}&pretty&max={max_page_size}&similar=true")
    json_response = getRequest(search_url)
    for feed in json_response['feeds']:
        feed_title = feed['title']
        feed_id = feed['id']
        feed_url = feed['url']
        feed_image = feed['artwork']
        feed_description = feed['description']
        search_dict = {
            'title': feed_title,
            'id': feed_id,
            'feed_url': feed_url,
            'feed_image': feed_image,
            'feed_description': feed_description
        }
        search_list.append(search_dict)
    return search_list

def getPodcastID(podcast_title):
    print(str(f"Searching for {podcast_title} Podcast Index ID..."))
    api_config = getConfigKeys(paths.API_CONFIG)
    index = setIndex(api_config)
    results = index.search(query=podcast_title)
    try:
        pod_id = results['feeds'][0]['id']
        print(str("Podcast index id: " + str(pod_id)))
        return pod_id
    except IndexError:
        print(str("Podcast has no ID! Moving on..."))

def getPodV4V(db_file, podcast_title, pod_id):
    print(db_file)
    val_url = str(f"https://api.podcastindex.org/api/1.0/value/byfeedid?id={pod_id}&pretty")
    json_response = getRequest(val_url)
    try:
        value_list = []
        value_dict = {}
        ln_addresses = json_response['value']['destinations']
        for address in ln_addresses:
            split_name = address['name']
            split_address = address['address']
            split_type = address['type']
            split_percent = address['split']
            value_dict = {
                'name': split_name,
                'address': split_address,
                'type': split_type,
                'percent': split_percent
            }
            value_list.append(value_dict)
        newPodcastSourceLN(db_file, podcast_title, value_list)
    except KeyError as ke: 
        value_list = []
        print(str(f"{podcast_title} has no LN address. Key Error: {ke}"))
    except TypeError as te:
        value_list = []
        print(str(f"{podcast_title} has no ln address. Type Error: {te}"))
    return value_list

def newPodcastSourceLN(db_file, podcast_title, value_list):
    for entry in value_list:
        con = sqlite3.connect(db_file)
        cur = con.cursor() 
        split_name = entry['name']
        split_address = entry['address']
        split_type = entry['type']
        split_percent = entry['percent']
        command = "INSERT OR IGNORE INTO lightning(podcast_title, split_name, type, address, split_percent) VALUES (?, ?, ?, ?, ?)"
        values = [ podcast_title, split_name, split_type, split_address, split_percent ]
        cur.execute(command, (values))
        con.commit()
        con.close()
