# The addresses for apps, described in API.md. Apps can be older than the server, so don't change
# or remove anything here that they may use. auth.py checks who is asking before any of this runs
import hashlib
import hmac
import math
import os
import threading
from urllib.parse import quote
import nh3
from flask import Blueprint, abort, current_app, g, jsonify, redirect, request, send_file
from . import paths
from .db import SETTING_LIMITS, changeSettings, countUnplayed, currentTimeDB, episodesPlayedDB, gatherDownloadLimits, gatherOldestFirst, gatherPlayableEpisodes, gatherPodcastSources, gatherProgress, gatherSettings, gatherSpeeds, gatherSupportLinks, getChaptersDB, getDescriptionDB, getEpisodeDB, getSilence, playQueue, setDownloadLimit, setOldestFirst, setSpeed, takeOverDB
from .episode_extras import fetchChaptersOnce
from .new_podcast_download import NO_DOWNLOADS, downloadEpisode, downloadNewFunction, downloading, removeDownload
from .silence import canScan
from .groups import PREFIX, deleteGroup, findGroup, gatherGroups, saveGroup
from .stats import gatherStats, listeningProblem, saveListening
from .streams import askForSilence, sendStream
from .util import isWebLink

## A phone's player often can't send a key along, so it is in the link instead.
## It only opens this one episode, and stops working when the app is removed
def audioKey(device_id, episode_id):
    return hmac.new(current_app.secret_key.encode(), f"audio {device_id} {episode_id}".encode(), hashlib.sha256).hexdigest()[:32]

## True, False and numbers that don't fit in the database are not ids
def isId(value):
    return type(value) is int and 0 < value < 2 ** 63

def isSeconds(value):
    return type(value) in (int, float) and math.isfinite(value) and 0 <= value < 2 ** 40

## Apps get this instead of the feed's address, which can have a key for paid episodes in it
def podcastId(url):
    return hashlib.sha256(url.encode()).hexdigest()[:16]

## What apps may change. The download folder and the ntfy address are only on the web page,
## so a lost phone can't make the server write or connect somewhere else
SWITCHES = ("download_all", "delete_played")
LIMIT_NAMES = {None: "default", 0: "all", NO_DOWNLOADS: "none"}

def readBody():
    body = request.get_json()
    if not isinstance(body, dict):
        abort(400, "Send a JSON object")
    return body

def createApi(db_file):
    api = Blueprint("api", __name__, url_prefix="/api/v1")

    def findEpisode(episode_id):
        episode = getEpisodeDB(db_file, episode_id) if isId(episode_id) else None
        if not episode:
            abort(404, "No such episode")
        return episode

    # Long lists are only sent again if something changed
    def unlessSame(data):
        response = jsonify(data)
        response.headers["Cache-Control"] = "private, no-cache"
        response.add_etag()
        return response.make_conditional(request)

    @api.route("/")
    def status():
        return jsonify(name="YAPM", version=1, device=g.device["name"], played_percent=gatherSettings(db_file)["played_percent"], can_skip_silence=canScan(), can_edit_groups=True, oldest_first=gatherOldestFirst(db_file), speeds=gatherSpeeds(db_file))

    @api.route("/podcasts")
    def podcasts():
        unplayed = countUnplayed(db_file)
        oldest_first = gatherOldestFirst(db_file)
        support = gatherSupportLinks(db_file)
        titles, images, urls = gatherPodcastSources(db_file)
        return unlessSame([{
            "title": title,
            "image": "/" + quote(image),
            "unplayed": unplayed.get(title, 0),
            "oldest_first": title in oldest_first,
            "support_link": support[url]["used"],
        } for title, image, url in zip(titles, images, urls)])

    # Folders of podcasts, by name
    @api.route("/groups")
    def groups():
        return unlessSame(gatherGroups(db_file))

    # Makes one, or changes what is sent of an existing one
    @api.route("/groups", methods=["POST"])
    @api.route("/groups/<int:group_id>", methods=["POST"])
    def save_group(group_id=None):
        body = readBody()
        old = {"name": "", "podcasts": []}
        if group_id is not None:
            old = findGroup(db_file, group_id) or abort(404, "That group no longer exists.")
        name, titles = body.get("name", old["name"]), body.get("podcasts", old["podcasts"])
        if not isinstance(name, str):
            abort(400, "name has to be text")
        if not isinstance(titles, list) or not all(isinstance(title, str) for title in titles):
            abort(400, "podcasts has to be a list of titles")
        saved, problem = saveGroup(db_file, name, titles, group_id)
        if problem:
            abort(400, problem)
        return jsonify(id=saved, groups=gatherGroups(db_file))

    @api.route("/groups/<int:group_id>", methods=["DELETE"])
    def delete_group(group_id):
        if findGroup(db_file, group_id):
            deleteGroup(db_file, group_id)
        return jsonify(groups=gatherGroups(db_file))

    # The list is the title of a podcast, group:ID, or empty for all podcasts
    @api.route("/order", methods=["POST"])
    def change_order():
        body = readBody()
        name, oldest_first = body.get("list"), body.get("oldest_first")
        if not isinstance(name, str) or not isinstance(oldest_first, bool):
            abort(400, "list has to be text, and oldest_first true or false")
        if name and name not in gatherPodcastSources(db_file)[0] and name not in [f"{PREFIX}{group['id']}" for group in gatherGroups(db_file)]:
            abort(404, "No such list")
        setOldestFirst(db_file, name, int(oldest_first))
        return jsonify(oldest_first=gatherOldestFirst(db_file))

    # A podcast's own speed, for every device. null removes it
    @api.route("/speed", methods=["POST"])
    def change_speed():
        body = readBody()
        if "speed" not in body:
            abort(400, "speed is missing")
        problem = setSpeed(db_file, body.get("podcast"), body["speed"])
        if problem:
            abort(404 if problem == "No such podcast" else 400, problem)
        return jsonify(speeds=gatherSpeeds(db_file))

    # Every episode that can be played, newest first
    @api.route("/episodes")
    def episodes():
        return unlessSame([{
            "id": row["episode_id"],
            "title": row["episode_title"],
            "podcast": row["podcast_title"],
            "date": row["episode_date"],
            "length": row["episode_length"],
            "image": "/" + quote(row["episode_image"]),
            "downloaded": bool(row["downloaded"]),
            "audio": f"/api/v1/episodes/{row['episode_id']}/audio?device={g.device['id']}&key={audioKey(g.device['id'], row['episode_id'])}",
        } for row in gatherPlayableEpisodes(db_file)])

    @api.route("/episodes/<int:episode_id>")
    def details(episode_id):
        episode = findEpisode(episode_id)
        fetchChaptersOnce(db_file, episode_id)
        chapters = getChaptersDB(db_file, episode_id)
        # The database's way of saying there are none
        if len(chapters) == 1 and chapters[0].get("title") == "No Chapters":
            chapters = []
        support = next((podcast["used"] for podcast in gatherSupportLinks(db_file, episode["podcast_title"]).values()), "")
        # HTML, without anything that could run code
        return jsonify(id=episode_id, description=nh3.clean(getDescriptionDB(db_file, episode_id)), chapters=chapters, support_link=support, silence=getSilence(db_file, episode_id))

    # The file, or the podcast's own server if it is not downloaded. auth.py checks the key in the link
    @api.route("/episodes/<int:episode_id>/audio")
    def audio(episode_id):
        episode = findEpisode(episode_id)
        if episode["downloaded"] and os.path.isfile(paths.onDisk(episode["file_path"])):
            return send_file(os.path.abspath(paths.onDisk(episode["file_path"])), conditional=True)
        if not isWebLink(episode["episode_link"]):
            abort(404, "This episode has no audio")
        # Made up by apps that skip silence. See streams.py
        code = request.args.get("skip")
        if code:
            return sendStream(db_file, episode_id, code)
        return redirect(episode["episode_link"])

    # Only the episodes that were started or played
    @api.route("/progress")
    def progress():
        return jsonify(gatherProgress(db_file))

    # Takes a list, so an app can send everything from while it was offline at once
    @api.route("/progress", methods=["POST"])
    def save_progress():
        updates = readBody().get("episodes")
        if not isinstance(updates, list):
            abort(400, "episodes has to be a list")
        # Checked before anything is saved, so that it is never half done
        for update in updates:
            if not isinstance(update, dict) or not isId(update.get("id")):
                abort(400, "Each episode needs an id")
            if "position" in update and not isSeconds(update["position"]):
                abort(400, "position has to be in seconds")
            if not isSeconds(update.get("age", 0)):
                abort(400, "age has to be in seconds")
            if not all(isinstance(update.get(key, False), bool) for key in ("played", "claim")):
                abort(400, "played and claim have to be true or false")
        results = []
        for update in updates:
            episode_id = update["id"]
            # It may have been removed while the app was offline, which should not stop the others
            if not getEpisodeDB(db_file, episode_id):
                results.append({"id": episode_id, "found": False, "taken": False})
                continue
            taken = False
            if "position" in update:
                taken = currentTimeDB(db_file, episode_id, update["position"], update.get("age", 0), g.device["id"], update.get("claim", False))
            if "played" in update:
                episodesPlayedDB(db_file, [episode_id], update["played"])
            results.append({"id": episode_id, "found": True, "taken": taken})
        return jsonify(episodes=results)

    # What was listened to, which the app counts itself
    @api.route("/listening")
    def listening():
        days = request.args.get("days", 7, int)
        if not 0 <= days <= 3650:
            abort(400, "days has to be 0 to 3650")
        return jsonify(gatherStats(db_file, days))

    @api.route("/listening", methods=["POST"])
    def save_listening():
        rows = readBody().get("listening")
        problem = listeningProblem(rows)
        if problem:
            abort(400, problem)
        saveListening(db_file, rows)
        return jsonify(saved=len(rows))

    # Sent when the user presses play. Another device that plays this episode stops at its next save
    @api.route("/episodes/<int:episode_id>/play", methods=["POST"])
    def play(episode_id):
        findEpisode(episode_id)
        position, other = takeOverDB(db_file, episode_id, g.device["id"])
        return jsonify(id=episode_id, position=position, other=other)

    # Sent while an episode plays, if the app skips silence. Looks for the pauses if nobody did yet
    @api.route("/episodes/<int:episode_id>/silence", methods=["POST"])
    def silence(episode_id):
        findEpisode(episode_id)
        code = (request.get_json(silent=True) or {}).get("stream", "")
        return jsonify(askForSilence(db_file, episode_id, str(code)))

    @api.route("/queue")
    def queue():
        return jsonify(playQueue(db_file))

    @api.route("/queue", methods=["POST"])
    def change_queue():
        body = readBody()
        action, ids, step = body.get("action"), body.get("episodes"), body.get("step", 0)
        if action not in ("add", "next", "remove", "move"):
            abort(400, "action has to be add, next, remove or move")
        if not isinstance(ids, list) or not all(isId(episode_id) for episode_id in ids):
            abort(400, "episodes has to be a list of ids")
        if type(step) is not int or abs(step) > 10000:
            abort(400, "step has to be a whole number, up to 10000")
        return jsonify(playQueue(db_file, action, ids, step))

    def showSettings():
        saved = gatherSettings(db_file)
        limits = gatherDownloadLimits(db_file)
        titles, _, urls = gatherPodcastSources(db_file)
        return jsonify({name: bool(saved[name]) for name in SWITCHES} | {name: saved[name] for name in SETTING_LIMITS} | {"podcasts": [
            {"id": podcastId(url), "title": title, "download_limit": LIMIT_NAMES.get(limits.get(url), limits.get(url))} for title, url in zip(titles, urls)]})

    @api.route("/settings")
    def settings():
        return showSettings()

    # Takes only the ones to change
    @api.route("/settings", methods=["POST"])
    def change_settings():
        changes = readBody()
        # All checked before anything is saved
        for name, value in changes.items():
            if name in SWITCHES:
                if not isinstance(value, bool):
                    abort(400, f"{name} has to be true or false")
            elif name in SETTING_LIMITS:
                lowest, highest = SETTING_LIMITS[name]
                if type(value) is not int or not lowest <= value <= highest:
                    abort(400, f"{name} has to be a whole number from {lowest} to {highest}")
            else:
                abort(400, "Apps can't change that setting")
        changeSettings(db_file, {name: int(value) for name, value in changes.items()})
        return showSettings()

    # How many episodes to get of one podcast
    @api.route("/podcasts/<podcast_id>/download-limit", methods=["POST"])
    def download_limit(podcast_id):
        limit = readBody().get("limit")
        highest = SETTING_LIMITS["max_downloads"][1]
        url = next((url for url in gatherPodcastSources(db_file)[2] if podcastId(url) == podcast_id), None)
        if url is None:
            abort(404, "No such podcast")
        if limit in LIMIT_NAMES.values():
            limit = next(number for number, name in LIMIT_NAMES.items() if name == limit)
        elif type(limit) is not int or not 1 <= limit <= highest:
            abort(400, f"limit has to be default, all, none or a whole number from 1 to {highest}")
        setDownloadLimit(db_file, url, limit)
        # Gets the missing ones now, like on the web page
        threading.Thread(target=downloadNewFunction, args=(db_file, True), daemon=True).start()
        return showSettings()

    # These are downloads to the server, not to the app
    @api.route("/downloads")
    def downloads():
        return jsonify(sorted(downloading))

    @api.route("/episodes/<int:episode_id>/download", methods=["POST"])
    def download(episode_id):
        findEpisode(episode_id)
        downloadEpisode(db_file, episode_id)
        return jsonify(id=episode_id), 202

    @api.route("/episodes/<int:episode_id>/download", methods=["DELETE"])
    def delete_download(episode_id):
        if not removeDownload(db_file, findEpisode(episode_id), g.device["id"]):
            abort(409, "Playing on another device")
        return jsonify(id=episode_id)

    return api
