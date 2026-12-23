import feedparser
import gevent
import requests
from lxml import etree
from .util import REQUEST_HEADERS

## Drops all but the first episodes, in the order the feed has them
def trimFeed(contents, max_entries):
    xml_parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        root = etree.fromstring(contents, xml_parser)
    except etree.XMLSyntaxError:
        # feedparser copes with broken feeds, so let it have the whole thing
        return contents
    # RSS calls them item, Atom calls them entry
    entries = list(root.iter("{*}item", "{*}entry"))
    for entry in entries[max_entries:]:
        entry.getparent().remove(entry)
    return etree.tostring(root, encoding="utf-8", xml_declaration=True)

def parseFeed(contents, url, max_entries):
    if max_entries is not None:
        contents = trimFeed(contents, max_entries)
    return feedparser.parse(contents, response_headers={"content-location": url})

## Reading a feed with hundreds of episodes takes a Raspberry Pi over 30 seconds.
## That would freeze the player and make Gunicorn restart the app, so only read the
## episodes that are needed (None for all), and do it in a real thread
def readFeed(url, max_entries=None):
    response = requests.get(url, headers=REQUEST_HEADERS, timeout=(10, 60))
    response.raise_for_status()
    return gevent.get_hub().threadpool.apply(parseFeed, (response.content, response.url, max_entries))
