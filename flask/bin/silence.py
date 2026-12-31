# Finds the pauses in episodes, so the players can hurry through them. Needs ffmpeg, which is not a part of YAPM
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
from . import paths
from .db import getEpisodeDB, needsScan, saveSilence, usesSilence

# Quieter than this, for at least this many seconds. Music and room noise are usually louder
QUIET = "-35dB"
SHORTEST = 0.5
# What is left of each pause at its start and end, so words are not cut off and it still sounds natural
KEEP_START = 0.1
KEEP_END = 0.15
NOTHING = {"length": 0, "table": False, "pauses": []}

# Does not start above this many degrees. A Raspberry Pi 4 slows itself down from 80, and one episode adds about 7
HOT = 76
# Seconds to wait for it to cool down
LONGEST_WAIT = 1800

waiting = []
waiting_lock = threading.Lock()
scanning = False

def canScan():
    return shutil.which("ffmpeg") is not None

## The program for Linux brings its own libraries, which don't fit other programs
def cleanEnvironment():
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
        if "LD_LIBRARY_PATH_ORIG" in env:
            env["LD_LIBRARY_PATH"] = env.pop("LD_LIBRARY_PATH_ORIG")
    return env

## What an MP3 says about jumping. Xing and VBRI are for a changing bitrate, where players only guess where they are
## after a jump, so the pauses would be in the wrong place. Info is a constant one, but with a table of places in it.
## Browsers don't need that, but Android uses it and can be seconds off
def jumpTable(file_path):
    with open(file_path, "rb") as f:
        head = f.read(10)
        if head[:3] == b"ID3":
            # The tag in front can have a whole picture in it. Its size has 7 bits in each byte
            size = 0
            for byte in head[6:10]:
                size = size << 7 | byte & 127
            f.seek(10 + size)
        else:
            f.seek(0)
        start = f.read(4096)
    return next((name for name in ("Xing", "VBRI", "Info") if name.encode() in start), None)

## Returns the length of the file and its pauses, as [start, end] in seconds.
## Players compare the length, because the same episode can have other ads in it when it is downloaded again
def findPauses(file_path, extension, open_files=()):
    table = jumpTable(file_path) if extension == ".mp3" else None
    if table in ("Xing", "VBRI"):
        return NOTHING
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-progress", "pipe:1", "-threads", "1", "-i", "file:" + os.path.abspath(file_path),
        "-map", "0:a:0", "-af", f"silencedetect=noise={QUIET}:d={SHORTEST}", "-f", "null", "-"]
    if shutil.which("nice"):
        command = ["nice", "-n", "19"] + command
    result = subprocess.run(command, capture_output=True, text=True, errors="replace", pass_fds=open_files, env=cleanEnvironment(), timeout=3600)
    lengths = re.findall(r"^out_time_us=(\d+)", result.stdout, re.MULTILINE)
    if result.returncode or not lengths:
        raise ValueError(result.stderr.strip()[-300:] or "ffmpeg did not work")
    length = int(lengths[-1]) / 1000000
    pauses = []
    start = None
    for kind, seconds in re.findall(r"silence_(start|end): (-?[\d.]+)", result.stderr):
        if kind == "start":
            start = max(float(seconds), 0)
        elif start is not None:
            pauses.append((start, float(seconds)))
            start = None
    if start is not None:
        pauses.append((start, length))
    pauses = [[round(start + KEEP_START, 2), round(end - KEEP_END, 2)] for start, end in pauses]
    return {"length": round(length, 2), "table": table is not None, "pauses": pauses}

## Small computers without a fan get close to their limit just by being on. This is None if there is nothing to read
def temperature():
    hottest = None
    for zone in glob.glob("/sys/class/thermal/thermal_zone*"):
        try:
            with open(zone + "/type") as f:
                if "cpu" not in f.read():
                    continue
            with open(zone + "/temp") as f:
                hottest = max(hottest or 0, int(f.read()) / 1000)
        except (OSError, ValueError):
            pass
    return hottest

## Returns False if it stays hot
def coolDown():
    end = time.monotonic() + LONGEST_WAIT
    while (temperature() or 0) >= HOT:
        if time.monotonic() > end:
            return False
        time.sleep(10)
    return True

## If nobody looked for pauses in it yet. what is the id of a download, or a stream from streams.py
def isNew(db_file, what):
    return needsScan(db_file, what) if isinstance(what, int) else what.silence is None and not what.closed

def scanDownloaded(db_file, episode_id):
    episode = getEpisodeDB(db_file, episode_id)
    file_path = episode["file_path"]
    found = tryPauses(f"{episode['podcast_title']} - {episode['episode_title']}", paths.onDisk(file_path), os.path.splitext(file_path)[1].lower())
    saveSilence(db_file, episode_id, file_path, json.dumps(found, separators=(",", ":")))

def scanStream(stream):
    # Its file has no name, only a number. This one stays, even if the stream is deleted in the meantime
    number = stream.copy()
    if number is None:
        return
    try:
        stream.silence = tryPauses(f"the stream of episode {stream.episode_id}", f"/dev/fd/{number}", stream.extension, (number,))
    finally:
        os.close(number)

## Also returns something if it went wrong, or every play would try it again
def tryPauses(name, *file):
    try:
        found = findPauses(*file)
        print(f"Found {len(found['pauses'])} pauses in {name}")
        return found
    except Exception as e:
        print(f"Could not look for pauses in {name}: {e!r}")
        return NOTHING

## Runs until nothing is waiting, one episode at a time because each keeps a processor busy
def scanWaiting(db_file):
    global scanning
    while True:
        cool = coolDown()
        with waiting_lock:
            if not cool:
                # They get another chance when they are played
                print("Too hot to look for pauses")
                waiting.clear()
            if not waiting:
                scanning = False
                return
            what = waiting.pop()
        try:
            # It can be deleted or done by now
            if isNew(db_file, what):
                scanDownloaded(db_file, what) if isinstance(what, int) else scanStream(what)
        except Exception:
            traceback.print_exc()

## For one episode. Never for all of them at once, because that would keep a small computer hot for hours
def scanSoon(db_file, what):
    global scanning
    if not canScan() or not isNew(db_file, what):
        return
    with waiting_lock:
        # The last one goes first, because someone may be listening to it
        if what in waiting:
            waiting.remove(what)
        waiting.append(what)
        if scanning:
            return
        scanning = True
    threading.Thread(target=scanWaiting, args=(db_file,), daemon=True).start()

## After a download, so that skipping works from the start
def scanDownload(db_file, episode_id):
    if usesSilence(db_file):
        scanSoon(db_file, episode_id)
