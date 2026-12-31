# For skipping silence in streams. YAPM fetches the episode into the temporary folder and passes it on while it comes in,
# so the player hears exactly the copy that was looked at. Fetching it twice could put other ads in it
import errno
import os
import tempfile
import threading
import time
import traceback
import requests
from flask import Response, redirect, request
from .db import getEpisodeDB, getSilence, markSilenceUsed, needsScan
from .downloader import CONTENT_TYPE_EXTENSIONS, audioExtension, getContentType
from .silence import canScan, scanSoon
from .util import REQUEST_HEADERS, isWebLink

# Seconds that a file stays after it was last used
KEEP = 3600
# For all of them together. The temporary folder is often in memory
MOST_SPACE = 500 * 1024 ** 2
MIN_FREE_SPACE = 300 * 1024 ** 2
# Seconds to use the podcast's own server after something went wrong
AVOID = 600
# Seconds that a player waits for a part that is not here yet
PATIENCE = 60
CHUNK = 256 * 1024

lock = threading.Lock()
streams = {}  # by episode id
choices = {}  # what each player got, by episode id and the player's own code. None is the podcast's own server
avoid = {}  # until when, by episode id

class Stream:
    def __init__(self, episode_id, response, size, extension):
        self.episode_id = episode_id
        self.response = response
        self.size = size
        self.extension = extension
        content_type = getContentType(response)
        self.type = content_type if content_type.startswith("audio/") else next(name for name, ending in CONTENT_TYPE_EXTENSIONS.items() if ending == extension)
        # Has no name, so it is gone when YAPM stops, even after a crash
        self.file = tempfile.TemporaryFile(prefix="yapm-", buffering=0)
        self.have = 0
        self.used = time.monotonic()
        self.silence = None
        self.closed = False
        self.arrived = threading.Condition()

    def isDone(self):
        return self.have == self.size

    def close(self):
        with self.arrived:
            if not self.closed:
                self.closed = True
                self.file.close()
            self.arrived.notify_all()

    ## Another way to open the file, that stays when this one is closed. None if it is closed already
    def copy(self):
        with self.arrived:
            return None if self.closed else os.dup(self.file.fileno())

    ## A part of the file, waiting for it if necessary. Empty if it is not going to come
    def read(self, start, size):
        with self.arrived:
            self.arrived.wait_for(lambda: self.closed or self.have > start, PATIENCE)
            if self.closed or self.have <= start:
                return b""
            self.used = time.monotonic()
            return os.pread(self.file.fileno(), min(size, self.have - start), start)

    ## Runs in the background, until the file is deleted
    def fetch(self, db_file):
        try:
            with self.response:
                # Whatever is there, instead of waiting until it is a whole chunk
                while chunk := self.response.raw.read1(CHUNK):
                    with self.arrived:
                        if self.closed or self.have + len(chunk) > self.size:
                            break
                        self.file.write(chunk)
                        self.have += len(chunk)
                        self.arrived.notify_all()
        except Exception as e:
            print(f"Could not fetch a stream: {e!r}")
        if self.isDone():
            scanSoon(db_file, self)
            while not self.closed and time.monotonic() - self.used < KEEP:
                time.sleep(min(KEEP / 10, 30))
        elif not self.closed:
            avoid[self.episode_id] = time.monotonic() + AVOID
        forget(self)

def forget(stream):
    with lock:
        if streams.get(stream.episode_id) is stream:
            del streams[stream.episode_id]
    stream.close()

## Deletes the ones that were not used for the longest time, if that is necessary. Returns False if it does not fit
def makeRoom(size):
    while True:
        with lock:
            others = sorted(streams.values(), key=lambda stream: stream.used)
        # What is still on its way also needs its space
        coming = sum(stream.size - stream.have for stream in others)
        folder = os.statvfs(tempfile.gettempdir())
        if sum(stream.size for stream in others) + size <= MOST_SPACE and folder.f_bavail * folder.f_frsize - coming - size >= MIN_FREE_SPACE:
            return True
        # Not one that is being listened to right now
        if not others or time.monotonic() - others[0].used < 10:
            return False
        forget(others[0])

starting = threading.Lock()

## The stream of an episode, or None if it can't be done and the player should go to the podcast's own server
def openStream(db_file, episode_id):
    with starting:
        with lock:
            stream = streams.get(episode_id)
        if stream:
            return stream
        episode = getEpisodeDB(db_file, episode_id)
        if not canScan() or avoid.get(episode_id, 0) > time.monotonic() or not isWebLink(episode["episode_link"]):
            return None
        response = None
        try:
            # Without compression, or the size would not be right
            response = requests.get(episode["episode_link"], headers=REQUEST_HEADERS | {"Accept-Encoding": "identity"}, stream=True, timeout=(5, 20))
            size = int(response.headers.get("Content-Length", 0))
            packed = response.headers.get("Content-Encoding", "identity") != "identity"
            if response.status_code != 200 or packed or getContentType(response).startswith("text/") or size <= 0 or not makeRoom(size):
                raise ValueError(f"status {response.status_code}, {size} bytes")
            stream = Stream(episode_id, response, size, audioExtension(response, episode["episode_link"]))
        except Exception as e:
            print(f"Playing {episode['episode_title']} from its own server: {e!r}")
            avoid[episode_id] = time.monotonic() + AVOID
            if response is not None:
                response.close()
            return None
        with lock:
            streams[episode_id] = stream
        threading.Thread(target=stream.fetch, args=(db_file,), daemon=True).start()
        return stream

## Answers a player that skips silence. code is made up by the player each time it loads the episode, so that it
## never gets a part of one copy and then a part of another
def sendStream(db_file, episode_id, code):
    asked = request.range
    if asked is not None and (asked.units != "bytes" or len(asked.ranges) != 1):
        asked = None
    key = (episode_id, code)
    with lock:
        known = key in choices
        stream = choices.get(key)
    if not known:
        # From before a restart, or from too long ago
        if asked is not None and asked.ranges[0][0] != 0:
            return Response(status=410)
        stream = openStream(db_file, episode_id)
        with lock:
            while len(choices) >= 200:
                del choices[next(iter(choices))]
            choices[key] = stream
    if stream is None:
        return redirect(getEpisodeDB(db_file, episode_id)["episode_link"])
    if stream.closed:
        return Response(status=410)
    start, end = 0, stream.size
    if asked is not None:
        part = asked.range_for_length(stream.size)
        if part is None:
            return Response(status=416, headers={"Content-Range": f"bytes */{stream.size}"})
        start, end = part

    def send():
        place = start
        while place < end:
            data = stream.read(place, min(CHUNK, end - place))
            if not data:
                # Cuts the answer short, so the player notices
                raise ConnectionResetError(errno.ECONNRESET, "The stream is gone")
            place += len(data)
            yield data
    headers = {"Content-Length": str(end - start), "Accept-Ranges": "bytes", "Cache-Control": "no-store"}
    if asked is not None:
        headers["Content-Range"] = f"bytes {start}-{end - 1}/{stream.size}"
    return Response(send(), 200 if asked is None else 206, headers, content_type=stream.type, direct_passthrough=True)

## A player that skips silence asks this when it plays an episode, and again later if it is pending.
## code is the one from sendStream, or empty for a download
def askForSilence(db_file, episode_id, code=""):
    markSilenceUsed(db_file)
    if not code:
        scanSoon(db_file, episode_id)
        # Pending first, or it could finish in between and look like there is nothing to wait for
        pending = canScan() and needsScan(db_file, episode_id)
        return {"silence": getSilence(db_file, episode_id), "pending": pending}
    with lock:
        stream = choices.get((episode_id, code))
    if stream is None or stream.closed:
        return {"silence": None, "pending": False}
    stream.used = time.monotonic()
    if stream.isDone():
        scanSoon(db_file, stream)
    return {"silence": stream.silence, "pending": stream.silence is None}
