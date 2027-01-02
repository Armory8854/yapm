import os
import threading
import time
import traceback
from datetime import date
from urllib.parse import quote
import nh3
import schedule
from flask import Flask, Response, render_template, request, url_for, flash, redirect, send_file, send_from_directory, jsonify
from werkzeug.exceptions import NotFound
from bin import paths
from bin.api import createApi
from bin.auth import initAuth
from bin.new_podcast_download import NO_DOWNLOADS, downloadEpisode, downloadNewFunction, downloading, removeDownload, updateFeedNow
from bin.new_podcast_source import newPodcastSource
from bin.episode_extras import fetchChaptersOnce
from bin.db import initDB, gatherSettings, updateDB, gatherPlayableEpisodes, removePodcastSource, gatherPodcastSources, episodesPlayedDB, currentTimeDB, takeOverDB, getCurrentTimeDB, getChaptersDB, getDescriptionDB, countUnplayed, countMissing, gatherDownloadLimits, setDownloadLimit, gatherSupportLinks, setSupportLink, getEpisodeDB, gatherOldestFirst, setOldestFirst, SPEEDS, gatherSpeeds, setSpeed, playQueue, withinLimits, getSilence
from bin.silence import canScan
from bin.groups import LONGEST_NAME, deleteGroup, findGroup, gatherGroups, saveGroup
from bin.stats import gatherStats, lengthText, listeningProblem, saveListening
from bin.streams import askForSilence, sendStream
from bin.util import isWebLink
from bin.parser import indexMetaGathering, exportToOPML, initOPML, importOPML
from bin.podcast_index import NoKey, searchForPodcasts
from bin.restore import syncOPML, restoreFromDisk

# YAPM's shield, for podcasts without a cover
NO_COVER = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 30"><path fill="#3c3836" d="M0 0h30v30H0z"/>
<g transform="translate(7.5 7.5) scale(.5)"><path fill="#928374" d="M3 4h24v13c0 5-6 8-12 11C9 25 3 22 3 17z"/><path fill="#3c3836" d="M12 9v11l9-5.5z"/></g></svg>'''

def create_app():
    app = Flask(__name__, static_url_path='/static', static_folder = 'static')

    db_file = paths.DATA + "/database.db"
    opml_file = paths.DATA + "/subscriptions.opml"
    auth_file = paths.DATA + "/auth.json"

    # Podcasts and pictures can be in another folder than the program's own files
    def staticFile(filename):
        for name, folder in (("podcasts/", paths.PODCASTS), ("image/", paths.IMAGES)):
            if filename.startswith(name):
                try:
                    return send_from_directory(os.path.abspath(folder), filename[len(name):])
                except NotFound:
                    if name != "image/":
                        raise
                    # Not a 404, because Firefox would not show it. Never kept, as the real cover can still come
                    return Response(NO_COVER, headers={"Cache-Control": "no-store"}, mimetype="image/svg+xml")
        return app.send_static_file(filename)
    app.view_functions["static"] = staticFile

    initDB(db_file)
    appLogins = initAuth(app, auth_file)
    app.register_blueprint(createApi(db_file))
    initOPML(opml_file)
    # A new database gets its subscriptions back from the OPML file
    syncOPML(db_file, opml_file)

    # Gunicorn's file wrapper can't seek, so resuming an episode would read the file from the start.
    # Hiding it makes Flask use its own, which goes straight to the right place
    flask_app = app.wsgi_app
    def seekableFiles(environ, start_response):
        # A copy, because Gunicorn still needs the original
        environ = {key: value for key, value in environ.items() if key != "wsgi.file_wrapper"}
        return flask_app(environ, start_response)
    app.wsgi_app = seekableFiles

    # An error here would otherwise kill the scheduler thread for good
    def safeDownload(wait=False):
        try:
            downloadNewFunction(db_file, wait)
        except Exception:
            traceback.print_exc()

    # Lets the page load right away while episodes download
    def backgroundDownload(wait=False):
        threading.Thread(target=safeDownload, kwargs={"wait": wait}, daemon=True).start()

    # Returns False if the feed can't be used, instead of showing an error page
    def addSource(podcast_url):
        try:
            podcast_title = newPodcastSource(db_file, podcast_url)
        except Exception:
            traceback.print_exc()
            flash("Could not read that feed. Check that it is a podcast RSS link.", "error")
            return False
        exportToOPML(db_file, opml_file)
        def listAndDownload():
            updateFeedNow(db_file, podcast_url)
            safeDownload(wait=True)
        threading.Thread(target=listAndDownload, daemon=True).start()
        flash(f"Added {podcast_title}. Its episodes show up in a moment.")
        return True

    @app.template_filter("episode_date")
    def episodeDate(value):
        try:
            parsed = date.fromisoformat(value)
        except (TypeError, ValueError):
            return value or ""
        text = f"{parsed:%b} {parsed.day}"
        return text if parsed.year == date.today().year else f"{text}, {parsed.year}"

    # Under the bars of the stats
    @app.template_filter("bar_date")
    def barDate(value, kind, short=False, weekday=False):
        parsed = date.fromisoformat(value)
        if kind == "month":
            return f"{parsed:%b}" if short else f"{parsed:%B %Y}"
        if short:
            return f"{parsed:%a}" if weekday else f"{parsed.day}"
        return f"{parsed:%a, %b} {parsed.day}"

    # The player is on every page
    @app.context_processor
    def playerOptions():
        return {"can_skip_silence": canScan(), "speeds": SPEEDS}

    def downloadSchedule():
        schedule.every().hour.do(safeDownload)

    @app.route("/")
    def index(name=None):
        meta_dict = indexMetaGathering(db_file)
        latest = gatherPlayableEpisodes(db_file, 6)
        groups = gatherGroups(db_file)
        # Podcasts in a group are only in there
        grouped = {title for group in groups for title in group["podcasts"]}
        unplayed = countUnplayed(db_file)
        for group in groups:
            group["unplayed"] = sum(unplayed.get(title, 0) for title in group["podcasts"])
        return render_template('index.html', meta_dict=meta_dict, groups=groups, grouped=grouped, images={podcast["title"]: podcast["image"] for podcast in meta_dict}, unplayed=unplayed, latest=latest)

    @app.route("/groups")
    def groups():
        return jsonify(gatherGroups(db_file))

    @app.route("/groups/<int:group_id>")
    def group(group_id):
        found = findGroup(db_file, group_id)
        if not found:
            flash("That group no longer exists.", "error")
            return redirect(url_for('index'))
        podcasts = [podcast for podcast in indexMetaGathering(db_file) if podcast["title"] in found["podcasts"]]
        latest = gatherPlayableEpisodes(db_file, 10, found["podcasts"])
        return render_template('group.html', group=found, podcasts=podcasts, unplayed=countUnplayed(db_file), latest=latest)

    @app.route("/groups/new", methods=["GET", "POST"])
    @app.route("/groups/<int:group_id>/edit", methods=["GET", "POST"])
    def edit_group(group_id=None):
        found = findGroup(db_file, group_id) if group_id is not None else {"name": "", "podcasts": []}
        if not found:
            flash("That group no longer exists.", "error")
            return redirect(url_for('index'))
        name, chosen, problem = found["name"], found["podcasts"], None
        if request.method == "POST":
            name, chosen = request.form.get("name", ""), request.form.getlist("podcast")
            saved, problem = saveGroup(db_file, name, chosen, group_id)
            if saved:
                return redirect(url_for('group', group_id=saved))
        # With what was typed, if something is wrong with it
        podcasts = sorted(indexMetaGathering(db_file), key=lambda podcast: podcast["title"].casefold())
        return render_template('edit_group.html', group_id=group_id, old_name=found["name"], name=name, chosen=chosen, problem=problem, podcasts=podcasts, longest=LONGEST_NAME)

    @app.route("/groups/<int:group_id>/delete", methods=["POST"])
    def delete_group(group_id):
        deleteGroup(db_file, group_id)
        flash("Deleted the group. Its podcasts are still here.")
        return redirect(url_for('index'))

    # Listening time, for a week, a month, a year or everything
    @app.route("/stats")
    def stats():
        days = request.args.get("days", 7, int)
        days = days if days in (7, 30, 365, 0) else 7
        return render_template('stats.html', stats=gatherStats(db_file, days), days=days, length_text=lengthText)

    # Players send this while they play
    @app.route("/listening", methods=["POST"])
    def listening():
        rows = request.json.get("listening")
        problem = listeningProblem(rows)
        if problem:
            return jsonify(error=problem), 400
        saveListening(db_file, rows)
        return jsonify(saved=len(rows))

    @app.route("/settings")
    def settings(name=None):
        settings_dict = gatherSettings(db_file)
        if settings_dict["download_dir"] == "static/podcasts":
            settings_dict["download_dir"] = paths.PODCASTS
        titles, _, urls = gatherPodcastSources(db_file)
        limits = gatherDownloadLimits(db_file)
        subscriptions = [{"title": title, "url": url, "limit": limits[url]} for title, url in zip(titles, urls)]
        links = gatherSupportLinks(db_file)
        for podcast in subscriptions:
            podcast["support"] = links[podcast["url"]]
        return render_template('settings.html', settings=settings_dict, subscriptions=subscriptions, missing=countMissing(db_file), fixed_folder=bool(paths.DOWNLOADS), apps=appLogins())

    @app.route("/search")
    def search(name=None):
        search_term = request.args.get('q', '').strip()
        search_list = []
        if search_term:
            try:
                search_list = searchForPodcasts(search_term)
            except NoKey:
                flash("Searching by name needs a Podcast Index key. You can still paste an RSS link.", "error")
            except Exception:
                traceback.print_exc()
                flash("Search is not working right now. You can still paste an RSS link.", "error")
        subscribed = gatherPodcastSources(db_file)[2]
        return render_template('search.html', search_term=search_term, search_list=search_list, subscribed=subscribed)

    # The search box takes a name or an RSS link
    @app.route("/search-index", methods=["POST"])
    def search_index(name=None):
        search_term = request.form.get('search-index', '').strip()
        if search_term.lower().startswith(("http://", "https://")):
            return redirect(url_for('index' if addSource(search_term) else 'search'))
        return redirect(url_for('search', q=search_term))

    @app.route("/podcasts")
    def podcasts(name=None):
        podcasts = sorted(gatherSupportLinks(db_file).values(), key=lambda podcast: podcast["title"].casefold())
        return render_template('podcasts.html', podcasts=podcasts, groups=gatherGroups(db_file))

    def audioLink(row):
        if not row["downloaded"]:
            return row["episode_link"]
        return "/" + quote(row["file_path"]) if row["file_path"].startswith("static/") else f"/episode-file/{row['episode_id']}"

    # Everything the player needs, newest first. Episodes that are not downloaded play from the podcast's own server
    @app.route("/episodes")
    def episodes(name=None):
        response = jsonify([{
            "id": row["episode_id"],
            "name": row["episode_title"],
            "artist": row["podcast_title"],
            "url": audioLink(row),
            "downloaded": bool(row["downloaded"]),
            "has_link": isWebLink(row["episode_link"]),
            "cover_art_url": "/" + quote(row["episode_image"]),
            "date_text": episodeDate(row["episode_date"]),
            "played": row["episode_played"],
            "length": row["episode_length"],
        } for row in gatherPlayableEpisodes(db_file)])
        # Whole feeds make this long, so the browser only gets it again if something changed
        response.headers["Cache-Control"] = "private, no-cache"
        response.add_etag()
        return response.make_conditional(request)

    # Episodes in a download folder that the user chose
    @app.route("/episode-file/<int:episode_id>")
    def episode_file(episode_id):
        episode = getEpisodeDB(db_file, episode_id)
        file_path = os.path.abspath(paths.onDisk(episode["file_path"])) if episode and episode["downloaded"] else ""
        if not os.path.isfile(file_path):
            return jsonify(error="No such episode"), 404
        return send_file(file_path, conditional=True)

    # An episode that is not downloaded, for browsers that skip silence. The browser makes up the code
    @app.route("/stream/<int:episode_id>/<code>")
    def stream(episode_id, code):
        episode = getEpisodeDB(db_file, episode_id)
        if not episode or not isWebLink(episode["episode_link"]):
            return jsonify(error="No such episode"), 404
        return sendStream(db_file, episode_id, code)

    # Which lists are shown and played oldest first
    @app.route("/oldest-first", methods=["GET", "POST"])
    def oldest_first(name=None):
        if request.method == "POST":
            setOldestFirst(db_file, request.json.get('podcast'), 1 if request.json.get('oldest_first') else 0)
        return jsonify(gatherOldestFirst(db_file))

    # The podcasts that have a speed of their own
    @app.route("/speeds", methods=["GET", "POST"])
    def speeds(name=None):
        if request.method == "POST":
            problem = setSpeed(db_file, request.json.get('podcast'), request.json.get('speed'))
            if problem:
                return jsonify(error=problem), 400
        return jsonify(gatherSpeeds(db_file))

    # Ids of the episodes that play next. The action is add, next (to the front), remove or move (by step places)
    @app.route("/queue", methods=["GET", "POST"])
    def queue(name=None):
        if request.method == "GET":
            return jsonify(playQueue(db_file))
        action, episode_ids, step = [request.json.get(key) for key in ('action', 'episode_ids', 'step')]
        if action not in ("add", "next", "remove", "move") or not isinstance(episode_ids, list) or not all(isinstance(value, int) for value in [*episode_ids, step or 0]):
            return jsonify(error="Not a change to the queue"), 400
        return jsonify(playQueue(db_file, action, episode_ids, step or 0))

    # How far into an episode the player marks it as played
    @app.route("/played-percent")
    def played_percent(name=None):
        return jsonify(gatherSettings(db_file)["played_percent"])

    # Ids of the episodes that are downloading or waiting to
    @app.route("/downloading")
    def downloading_now(name=None):
        return jsonify(sorted(downloading))

    @app.route("/download-episode", methods=["POST"])
    def download_episode(name=None):
        episode_id = request.json.get('episode_id')
        if not isinstance(episode_id, int) or not downloadEpisode(db_file, episode_id):
            return jsonify(error="No such episode"), 404
        return jsonify(episode_id=episode_id)

    # Deletes only the file. The episode stays listed and can be streamed
    @app.route("/delete-download", methods=["POST"])
    def delete_download(name=None):
        episode_id = request.json.get('episode_id')
        episode = getEpisodeDB(db_file, episode_id) if isinstance(episode_id, int) else None
        if not episode:
            return jsonify(error="No such episode"), 404
        if not removeDownload(db_file, episode, request.json.get('device')):
            return jsonify(error="Playing on another device"), 409
        return jsonify(episode_id=episode_id)

    # Could get a GET request to change how settings are queried
    # Not as urgent though compared to other sections
    @app.route("/settings-update", methods=[ 'POST' ])
    def settings_update(name=None):
        rfg = request.form.get
        max_downloads = withinLimits('max_downloads', rfg('max_downloads', 1, type=int))
        # A checkbox is only sent when it is checked
        download_all = 1 if rfg('download_all') else 0
        download_dir = None if paths.DOWNLOADS else paths.forDatabase(rfg('download_dir', '').strip().rstrip("/"))
        ntfy_url = rfg('ntfy_url', '').strip().rstrip("/")
        played_percent = withinLimits('played_percent', rfg('played_percent', 95, type=int))
        delete_played = 1 if rfg('delete_played') else 0
        delete_played_days = withinLimits('delete_played_days', rfg('delete_played_days', 7, type=int))
        flash("Settings saved.")
        updateDB(db_file, max_downloads, download_all, download_dir, ntfy_url, played_percent, delete_played, delete_played_days)
        return redirect(url_for('settings'))

    # How many episodes to get of one podcast
    @app.route("/download-limit", methods=["POST"])
    def download_limit(name=None):
        choice = request.form.get('choice')
        limit = None
        if choice == "all":
            limit = 0
        elif choice == "none":
            limit = NO_DOWNLOADS
        elif choice == "some":
            limit = max(request.form.get('limit', 1, type=int), 1)
        setDownloadLimit(db_file, request.form.get('podcast-url'), limit)
        backgroundDownload(wait=True)
        if limit == NO_DOWNLOADS:
            flash("Saved. New episodes are listed, but only download when you pick them.")
        else:
            flash("Saved. Any episodes that are missing are downloading now.")
        return redirect(url_for('settings') + "#podcasts")

    # Where the support button goes. Empty uses the link from the feed, if it has one
    @app.route("/support-link", methods=["POST"])
    def support_link(name=None):
        link = request.form.get('link', '').strip()
        if link and "://" not in link:
            link = "https://" + link
        if link and not (isWebLink(link) and "." in link):
            flash("That is not a link to a website.", "error")
        else:
            setSupportLink(db_file, request.form.get('podcast-url'), link)
            flash("Support link saved." if link else "Support link removed.")
        return redirect(url_for('settings') + "#podcasts")

    @app.route("/download-new", methods=["POST"])
    def download_new(name=None):
        backgroundDownload()
        flash("Checking for new episodes. They show up here in a moment.")
        return redirect(url_for('index'))

    # Takes one episode_id or a list of episode_ids. Marks them as played unless "played" is false
    @app.route("/episode-played",methods=['POST'])
    def episode_played(name=None):
        data = request.json.get
        episode_ids = data('episode_ids', [data('episode_id')])
        if not isinstance(episode_ids, list) or not all(isinstance(episode_id, int) for episode_id in episode_ids):
            return jsonify(error="No such episode"), 400
        episodesPlayedDB(db_file, episode_ids, data('played', True))
        return jsonify(episode_ids=episode_ids)

    @app.route("/current-time", methods=['POST', 'GET'])
    def current_time(name=None):
        if request.method == 'POST':
            data = request.json.get
            episode_id = data('episode_id')
            current_time_post = data('current_time')
            print(episode_id, current_time_post)
            taken = currentTimeDB(db_file, episode_id, current_time_post, float(data('age') or 0), data('device'), bool(data('claim')))
            return jsonify(current_time_post=current_time_post, taken=taken)
        if request.method == 'GET':
            episode_id = request.args.get('episode_id')
            current_time_get = getCurrentTimeDB(db_file, episode_id)
            return jsonify(current_time_get=current_time_get)

    # Sent when the user presses play. The window that was playing this episode stops at its next save
    @app.route("/take-over", methods=['POST'])
    def take_over(name=None):
        device = request.json.get('device')
        found = takeOverDB(db_file, request.json.get('episode_id'), device) if device else None
        if not found:
            return jsonify(error="No such episode"), 404
        return jsonify(position=found[0], other=found[1])

    # Sent while an episode plays, if this browser skips silence. Looks for the pauses if nobody did yet
    @app.route("/episode-silence", methods=['POST'])
    def episode_silence(name=None):
        return jsonify(askForSilence(db_file, request.json.get('episode_id'), str(request.json.get('stream') or '')))

    # I need to combine new & remove source to use a method variable
    # That said method should be "add" or "remove", with the method changing logic
    @app.route("/new-source",methods=['POST'])
    def new_source(name=None):
        new_podcast_source = request.form.get('podcast-rss-entry')
        return redirect(url_for('index' if addSource(new_podcast_source) else 'search'))

    @app.route("/remove-source",methods=['POST'])
    def remove_source(name=None):
        remove_podcast_source = request.form.get('podcast-source-removal')
        removePodcastSource(db_file, remove_podcast_source)
        exportToOPML(db_file, opml_file)
        flash(f"Removed {remove_podcast_source}.")
        return redirect(url_for('settings'))

    # I need to compbine opml export & import
    # Export could be a GET request
    @app.route("/opml-export")
    def opml_export(name=None):
        exportToOPML(db_file, opml_file)
        mimetype = "application/octet-stream" 
        return send_file(opml_file, mimetype=mimetype, as_attachment=True)

    @app.route("/opml-import",methods=['POST'])
    def opml_import(name=None):
        uploaded_opml_file = request.files['uploaded_opml_file']
        # Keep our own subscriptions file safe in case the upload is broken
        upload_path = opml_file + ".upload"
        uploaded_opml_file.save(upload_path)
        try:
            importOPML(db_file, upload_path)
        except Exception:
            traceback.print_exc()
            flash("Could not read that file. It needs to be an OPML export from a podcast app.", "error")
            return redirect(url_for('settings'))
        exportToOPML(db_file, opml_file)
        backgroundDownload(wait=True)
        flash("Podcasts imported. Their episodes show up in a moment.")
        return redirect(url_for('index'))

    # Future proofing this for any possible future additions
    @app.route("/episode-metadata",methods=['GET'])
    def episode_metadata(name=None):
        episode_id = request.args.get('episode_id')
        fetchChaptersOnce(db_file, episode_id)
        # Descriptions are shown as HTML, so strip anything that could run code
        description = nh3.clean(getDescriptionDB(db_file, episode_id))
        podcast_title = (getEpisodeDB(db_file, episode_id) or {}).get("podcast_title", "")
        support = next((podcast["used"] for podcast in gatherSupportLinks(db_file, podcast_title).values()), "")
        return jsonify(episode_id=episode_id, episode_chapters=getChaptersDB(db_file, episode_id), episode_description=description, support_link=support, silence=getSilence(db_file, episode_id))

    ## Hourly Downloads ##
    # Initiate the hourly scheduler here
    downloadSchedule()

    # Define how to run the scheduler here
    def runScheduled():
        while True:
            schedule.run_pending()
            time.sleep(1)

    # Find episodes that are on disk but not in the database
    threading.Thread(target=restoreFromDisk, args=(db_file,), daemon=True).start()

    # Start the scheduler here. Without daemon, YAPM could not stop while this runs
    threading.Thread(target=runScheduled, daemon=True).start()

    return app
