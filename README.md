# YAPM - Yet Another (python) Podcast Manager
A self hosted web app to download and manage podcast subscriptions.

This project started out as a way for me to learn how to make a python application, but has evolved into a full fledged flask application. This project is more of a learning exercise and personal goal of mine, If you want to use something like this, I highly suggest checking out the biggest inspiration to this project [Podgrab](https://www.google.com/search?client=firefox-b-1-d&q=podgrab+github). I have not actually looked at their source code, but the general layout was my inspiration.

**This application is extremely opinionated**. The envisioned workflow for podcast downloading and processing is this:
1. Add podcasts to a database
2. Download X episodes of said podcast, if not all episodes.
3. Keep the file in its original format, no conversion needed.
4. Use a web based player to consume the podcasts.
    - The player links to the podcast's support page, if it has one.

# Installation
## Container
The easiest way to get going (like always) is by using a container software. First, build the container:

First, clone the repo:

`$ git clone https://github.com/Armory8854/yapm.git && cd yapm`

Then, build the container.

`$ bash podman.sh --build`

Then, run it.

```
$ bash podman.sh --start
```

Everything is stored in the `yapm-data` folder in your home folder. ntfy is not started with it; use `--just-ntfy` for that. To use another drive, change `YAPM_PATH` at the top of the script.

### Windows
With podman installed, use the PowerShell script instead. It has the same options, but starts ntfy too:

```
> .\podman.ps1 -Build -Start
```

Everything is stored in the `yapm` folder in your user folder. If `localhost` does not load, use http://127.0.0.1:8000.

### Rebuilding
YAPM keeps `data/subscriptions.opml` up to date as you add and remove podcasts. If the database is missing on startup, YAPM restores your subscriptions from that file and finds the episodes you already have in the `podcasts` folder. Settings, playback positions and played markers are only in the database, so those start over.

## Virtual Environment
Follow typical python virtual environment creation steps

```
$ git clone https://github.com/Armory8854/yapm.git && cd yapm
$ python -m venv venv
$ source venv/bin/activate
$ pip install -r requirements.txt
```

Once in your virtual environment, start the app like so:

```
$ cd flask
$ gunicorn --bind "0.0.0.0:8000" \
  --workers 1 \
  --worker-class gthread \
  --threads 32 \
  --log-level info wsgi:app
```

# Streaming
Every episode in a podcast's feed is listed on the Episodes page. Episodes that are not downloaded have a Stream and a Download button. A stream plays straight from the podcast's own server to your browser, so nothing is saved on yours except your position, which carries over if you download the episode later.

To only stream, set "Newest episodes to get" to 0 in Settings, or choose "None, only list" for a single podcast.

# Freeing up space
YAPM keeps every download unless you turn on **Delete played episodes** in Settings. It then deletes the files of episodes you finished more than 7 days ago, or however many days you choose. Listening to one again starts its days over, and episodes in the queue are kept. YAPM checks this every hour.

To delete a single one, use **Delete download** in the ⋮ menu next to it. Deleted episodes stay listed and keep their position. You can stream or download them again for as long as the podcast has them, but YAPM won't download them again by itself.

# Notifications
YAPM checks for new episodes every hour. With an [ntfy](https://ntfy.sh) server set in Settings, it tells you which ones came out, in one message for each podcast. It also tells you when a download fails or the disk is almost full. Subscribe to the topic `yapm` in the ntfy app, or leave the address empty to turn this off.

# Listening on more than one device
You can leave YAPM open on several devices. Pressing play goes on from where you last listened, on any of them. If the same episode is still playing somewhere else, it pauses there within about 10 seconds.

# Finding episodes
The search box on the Episodes page looks for words in the names of episodes and podcasts. It only searches what the list is showing, so choose "All" to search every podcast.

# Lining up episodes
The ⋮ button next to an episode has **Play next** and **Add to queue**. To add several, use **Select** on the Episodes page. The queue is in the big player, where you can reorder it, and it is the same on all your devices. Episodes you line up play even if they have to be streamed. Once the queue is empty, playback goes on where it was before.

# Sleep timer
Open the player and choose a time next to **Sleep**, or "End of episode". The sound fades out over the last 10 seconds, and your position is saved. The timer only counts for the window you set it in.

# Marking episodes as played
YAPM marks an episode as played when you are 95% through it, so you can skip the credits. You can change that in Settings, where 100 means only at the very end. On the Episodes page you can also do it yourself:

- The ⋮ button next to an episode marks it as played or unplayed, or does the same for every episode of that podcast from before it.
- **Select** lets you pick several episodes and mark them together.
- **Mark all played** marks everything in the list you are looking at. Once all of it is played, the button marks it as unplayed instead.

You can undo each of these for 10 seconds.

# Supporting podcasts
Podcasts with a support link in their feed get a **Support this podcast** button in the player and on the Episodes page. For the others, YAPM uses the Patreon, Ko-fi or Buy Me a Coffee page that at least half of their newest episodes mention. If a page is only mentioned now and then, Settings suggests it instead, because it may be a guest's. You can also set the link yourself in Settings. YAPM only opens the page and never handles money.

# Listening on Android
If playback stops about a minute after you lock your phone, Android is probably cutting off the browser's internet. In Android's settings, open your browser's battery usage, tap the words "Allow background usage" (not the switch) and choose **Unrestricted**. The names can differ between phones.

# Login
The first time you open YAPM it asks you to create a username and password. Do this right after starting it, because whoever gets there first creates the login. Logins last 30 days.

Forgot your password? Stop YAPM, delete `data/auth.json` and start it again. Your podcasts are not affected.

If you access YAPM over the internet, put it behind a reverse proxy with HTTPS, such as [Caddy](https://caddyserver.com). Without HTTPS or a VPN, your password can be read in transit. The proxy must pass on the original `Host` header, which Caddy does by default.

# Apps
Other programs can use YAPM as their server, for example an app on your phone. They share your positions, played marks and queue with the web page. In Settings, **Add an app** shows a code to type in the app. It works once, for 10 minutes. Apps can't change your settings or password, and you can remove one there if you lose the device.

[API.md](API.md) explains how to make one. `tools/fake_phone.py` is a small one for the command line, to try it out.

# Special Thanks
This program utilizes many different libraries, and I wanted to give them a special mention here. Without them, this project would have taken a lot longer to get where it is today:

1. The Podcast Index, for providing an API and helping to push the Value 4 Value model.
2. feedparser for making handling RSS feeds a breeze.
3. Flask for making web applications easy.
4. Jupiter Broadcasting for inspiring me to use nixos, and pushing for giving back to developers and creators when possible

# License
YAPM is under the [GNU GPL, version 3](LICENSE). The letters are [National Park](https://nationalparktypeface.com), under the [SIL Open Font License](flask/static/national-park/OFL.txt).
