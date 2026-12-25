import feedparser
import gevent
import requests
from lxml import etree
from .util import REQUEST_HEADERS, isWebLink

## True if the episode's audio link is one of these
def hasLink(entry, links):
    urls = [e.get("url") or e.get("href") for e in entry.iter("{*}enclosure", "{*}link")]
    return any(url and url.strip() in links for url in urls)

## Drops all but the first episodes, in the order the feed has them.
## With known_links, later episodes are only dropped if their link is in there
def trimFeed(contents, max_entries, known_links=None):
    xml_parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(contents, xml_parser)
    except etree.XMLSyntaxError:
        # feedparser copes with broken feeds, so let it have the whole thing
        return contents
    # RSS calls them item, Atom calls them entry
    entries = list(root.iter("{*}item", "{*}entry"))
    for entry in entries[max_entries:]:
        if known_links is not None and not hasLink(entry, known_links):
            continue
        entry.getparent().remove(entry)
    return etree.tostring(root, encoding="utf-8", xml_declaration=True)

## The podcast's own support link, "" if it has none, or None if the feed can't be read.
## feedparser only keeps the last one, but the first is the main one
def findSupportLink(contents):
    try:
        root = etree.fromstring(contents, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None
    for channel in root.iter("{*}channel"):
        links = [(funding.get("url") or "").strip() for funding in channel.findall("{*}funding")]
        return next(filter(isWebLink, links), "")
    return ""

def parseFeed(contents, url, max_entries, known_links):
    if max_entries is not None:
        contents = trimFeed(contents, max_entries, known_links)
    feed = feedparser.parse(contents, response_headers={"content-location": url})
    feed["support_link"] = findSupportLink(contents)
    return feed

## Reading a feed with hundreds of episodes takes a Raspberry Pi over 30 seconds.
## That would freeze the player and make Gunicorn restart the app, so only read the
## episodes that are needed (None for all), and do it in a real thread
def readFeed(url, max_entries=None, known_links=None):
    response = requests.get(url, headers=REQUEST_HEADERS, timeout=(10, 60))
    response.raise_for_status()
    return gevent.get_hub().threadpool.apply(parseFeed, (response.content, response.url, max_entries, known_links))
