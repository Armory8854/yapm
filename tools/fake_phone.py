#!/usr/bin/env python3
"""Pretends to be a phone app, to try YAPM's addresses for apps without a phone. Nothing is really played.

  fake_phone.py pair ADDRESS CODE     log in with the code from YAPM's settings
  fake_phone.py status                check that it still works
  fake_phone.py podcasts
  fake_phone.py episodes [WORDS]      the newest ones, or the ones with these words
  fake_phone.py info EPISODE          position, chapters and description
  fake_phone.py play EPISODE          act like it plays, until Ctrl+C or another device takes over
  fake_phone.py offline EPISODE SECONDS MINUTES
                                      send a position that was reached this many minutes ago
  fake_phone.py played EPISODE        or: unplayed
  fake_phone.py queue                 or: add, next, remove EPISODE
  fake_phone.py download EPISODE      to the server. Or: delete
  fake_phone.py unpair                log out

EPISODE is an id, or words from its name. The newest one that matches is used."""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

SAVE_FILE = os.environ.get("FAKE_PHONE_FILE", os.path.expanduser("~/.config/yapm-fake-phone.json"))
SAVE_INTERVAL = 5

def send(login, path, data=None, method=None):
    headers = {"Authorization": "Bearer " + login["key"]} if "key" in login else {}
    if data is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(data).encode()
    request = urllib.request.Request(login["address"] + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        try:
            reason = json.load(e)["error"]
        except (ValueError, KeyError, TypeError):
            reason = e.reason
        sys.exit(f"YAPM said no ({e.code}): {reason}")
    except OSError as e:
        sys.exit(f"Could not reach YAPM: {e}")

def readLogin():
    try:
        with open(SAVE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        sys.exit("Not logged in. Get a code in YAPM's settings, then use: fake_phone.py pair ADDRESS CODE")

def pair(address, *code):
    if "://" not in address:
        address = "http://" + address
    login = {"address": address.rstrip("/")}
    login["key"] = send(login, "/api/v1/pair", {"code": "".join(code), "name": "Fake phone"})["key"]
    os.makedirs(os.path.dirname(os.path.abspath(SAVE_FILE)), exist_ok=True)
    # Only for this user, because the key is as good as a login
    with open(os.open(SAVE_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(login, f)
    print("Logged in")

def clock(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"

def gatherProgress(login):
    return {entry["id"]: entry for entry in send(login, "/api/v1/progress")}

def matching(episodes, words):
    return [episode for episode in episodes if all(word.lower() in f"{episode['title']} {episode['podcast']}".lower() for word in words)]

def findEpisode(login, words):
    episodes = send(login, "/api/v1/episodes")
    if len(words) == 1 and words[0].isdigit():
        found = [episode for episode in episodes if episode["id"] == int(words[0])]
    else:
        found = matching(episodes, words)
    if not words or not found:
        sys.exit("No such episode")
    return found[0]

def show(episodes, progress):
    for episode in episodes:
        entry = progress.get(episode["id"], {"position": 0, "played": False})
        notes = [episode["date"], "downloaded" if episode["downloaded"] else "stream"]
        if entry["played"]:
            notes.append("played")
        if entry["position"]:
            notes.append("at " + clock(entry["position"]))
        print(f"{episode['id']:>6}  {episode['podcast']} - {episode['title']}  ({', '.join(notes)})")

def play(login, episode):
    started = send(login, f"/api/v1/episodes/{episode['id']}/play", {})
    print(f"Playing {episode['title']} from {clock(started['position'])}" + (", where another device left it" if started["other"] and started["position"] else ""))
    start = time.monotonic()
    position = lambda: started["position"] + time.monotonic() - start
    save = lambda: send(login, "/api/v1/progress", {"episodes": [{"id": episode["id"], "position": position()}]})["episodes"][0]
    try:
        while True:
            time.sleep(SAVE_INTERVAL)
            if save()["taken"]:
                print("\nAnother device plays it now, so this one stopped")
                return
            print("\rSaved", clock(position()), end="", flush=True)
    except KeyboardInterrupt:
        save()
        print("\nPaused at", clock(position()))

def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("help", "-h", "--help"):
        print(__doc__)
        return
    command, words = sys.argv[1], sys.argv[2:]
    if command == "pair":
        if len(words) < 2:
            sys.exit("Use: fake_phone.py pair ADDRESS CODE")
        pair(*words)
        return
    login = readLogin()
    if command == "status":
        print(send(login, "/api/v1/"))
    elif command == "podcasts":
        for podcast in send(login, "/api/v1/podcasts"):
            print(f"{podcast['title']}  ({podcast['unplayed']} unplayed)")
    elif command == "episodes":
        show(matching(send(login, "/api/v1/episodes"), words)[:20], gatherProgress(login))
    elif command == "queue":
        episodes = {episode["id"]: episode for episode in send(login, "/api/v1/episodes")}
        queue = [episodes[episode_id] for episode_id in send(login, "/api/v1/queue") if episode_id in episodes]
        show(queue, gatherProgress(login))
        if not queue:
            print("The queue is empty")
    elif command in ("add", "next", "remove"):
        episode = findEpisode(login, words)
        send(login, "/api/v1/queue", {"action": command, "episodes": [episode["id"]]})
        print(f"{'Removed' if command == 'remove' else 'Queued'} {episode['title']}")
    elif command == "info":
        episode = findEpisode(login, words)
        show([episode], gatherProgress(login))
        details = send(login, f"/api/v1/episodes/{episode['id']}")
        for chapter in details["chapters"]:
            print("       ", clock(chapter["startTime"]), chapter.get("title", ""))
        print(re.sub(r"<[^>]+>", " ", details["description"])[:600])
    elif command == "play":
        play(login, findEpisode(login, words))
    elif command == "offline":
        if len(words) < 3:
            sys.exit("Use: fake_phone.py offline EPISODE SECONDS MINUTES")
        episode = findEpisode(login, words[:-2])
        seconds, minutes = float(words[-2]), float(words[-1])
        send(login, "/api/v1/progress", {"episodes": [{"id": episode["id"], "position": seconds, "age": minutes * 60, "claim": True}]})
        now = gatherProgress(login).get(episode["id"], {"position": 0})["position"]
        print("Saved" if now == int(seconds) else f"Not used, because there is a newer position: {clock(now)}")
    elif command in ("played", "unplayed"):
        episode = findEpisode(login, words)
        send(login, "/api/v1/progress", {"episodes": [{"id": episode["id"], "played": command == "played"}]})
        print(f"Marked {episode['title']} as {command}")
    elif command in ("download", "delete"):
        episode = findEpisode(login, words)
        send(login, f"/api/v1/episodes/{episode['id']}/download", method="POST" if command == "download" else "DELETE")
        print(f"{'The server is downloading' if command == 'download' else 'Deleted the download of'} {episode['title']}")
    elif command == "unpair":
        send(login, "/api/v1/unpair", method="POST")
        os.remove(SAVE_FILE)
        print("Logged out")
    else:
        sys.exit(f"Unknown command: {command}. Use help to see them all")

if __name__ == "__main__":
    main()
