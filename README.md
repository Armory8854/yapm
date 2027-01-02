# YAPM - Yet Another (python) Podcast Manager
A self hosted podcast server with a web player. It checks your podcasts for new episodes, downloads or streams them, and keeps your position, played marks and queue the same on every device.

- Downloads in the original format, without converting
- Streams episodes you have not downloaded
- Hourly checks, with a number of episodes to keep up with for each podcast
- Chapters, playback speed, skipping silence, sleep timer, queue and episode search
- Listening stats, and groups of podcasts
- Notifications through [ntfy](https://ntfy.sh)
- OPML import and export
- An [API](API.md) for other apps, and an Android app: [yapm-phone](https://github.com/Armory8854/yapm-phone)

YAPM is made for one user. It runs on small computers like a Raspberry Pi.

## Contents
- [Installation](#installation)
- [First start](#first-start)
- [Settings](#settings)
- [Files and backups](#files-and-backups)
- [Access from outside your network](#access-from-outside-your-network)
- [How it works](#how-it-works)
- [API](#api)
- [Development](#development)
- [Troubleshooting](#troubleshooting)
- [License](#license)

# Installation
## Podcast Index key (optional)
Searching for podcasts by name uses the [Podcast Index API](https://api.podcastindex.org), which needs a free key. Without one everything else works, and you can add podcasts by their RSS link.

For the Linux program, put it in `/etc/yapm/api_config.ini`. For the other ways, copy the example before you build, and fill in your key:

```
cp flask/bin/api_config.example.ini flask/bin/api_config.ini
```

The key becomes part of the container image, so don't share an image you built with it.

## Program for Linux
One download with everything in it, so it needs no Python and no container. It runs as your own user, and only the installer needs root. Only [skipping silence](#skipping-silence) needs something else: `ffmpeg`, from your system's packages.

Get the file for your computer from the [releases](https://github.com/Armory8854/yapm/releases). `x86_64` is for normal PCs, and `aarch64` is for 64-bit ARM, like a Raspberry Pi.

| File | For |
|---|---|
| `glibc` | Most systems: Debian 10, Ubuntu 20.04, Fedora, Arch, Raspberry Pi OS, or newer |
| `musl` | Alpine |

```
tar -xzf yapm-*.tar.gz && cd yapm-*/
sudo ./install.sh
```

YAPM runs as the user who typed `sudo`. For another one, use `sudo ./install.sh USER`. Then start it, now and with the computer:

```
sudo systemctl enable --now yapm@USER                   # systemd
sudo rc-update add yapm && sudo rc-service yapm start   # OpenRC
```

| Where | |
|---|---|
| `/var/lib/yapm` | Database, login and pictures. Belongs to the user YAPM runs as |
| `~/yapm-data/podcasts` | Episodes |
| `/etc/yapm/yapm.conf` | Address, port and folders |
| `/etc/yapm/api_config.ini` | The [Podcast Index key](#podcast-index-key-optional). Only you and root can read it |
| `/etc/conf.d/yapm` | OpenRC only: the user, and extra flags |
| `/usr/local/lib/yapm` | The program, with a link in `/usr/local/bin` |

You can also start it yourself with `yapm`. These flags go before `yapm.conf`:

| Flag | Default | |
|---|---|---|
| `--host` | `0.0.0.0` | Every address. `127.0.0.1` is only this computer |
| `--port` | `8000` | |
| `--data` | `/var/lib/yapm` | Keeps everything in this one folder, episodes too |
| `--downloads` | | Another folder for new episodes. Without it, you can choose one in Settings. Older episodes stay where they are |
| `--config` | `/etc/yapm/yapm.conf` | The key is read from `api_config.ini` next to it |
| `--version` | | |

YAPM runs as you, so the episodes are your own files, and you can move or delete them without `sudo`. Which folders fit depends on the computer:

| | Database, login, pictures | Episodes |
|---|---|---|
| **Your own computer** (default) | `/var/lib/yapm` | `~/yapm-data/podcasts`, or any folder you choose |
| **Everything in one folder** | `data = ~/yapm-data` | The same folder |
| **A shared server**, with a separate user for YAPM | `/var/lib/yapm` | A big disk, like `downloads = /srv/podcasts`, that belongs to that user |

With a separate user, you can play and copy the episodes, but only that user and root can move or delete them. Deleting them on YAPM's page still works.

The service can write to your home folder and other drives, but not to system folders like `/usr` and `/etc`. The user it runs as has to be allowed to write to the folders you choose.

The logs are in `journalctl -u yapm@USER`, or with OpenRC in the system log.

**Updating:** download the new version, run `install.sh` again, and restart the service. Your settings are kept.

**Moving from the container:** the episodes can stay where they are. Before you start the service for the first time, stop the container and move the rest:

```
bash podman.sh --stop
mv ~/yapm-data/data ~/yapm-data/image /var/lib/yapm/
```

Or move nothing, and set `data = ~/yapm-data` in `yapm.conf`. Do that too if you changed `YAPM_PATH`, with that folder. Copy your key with `sudo cp flask/bin/api_config.ini /etc/yapm/`. If ntfy runs on the same computer, change its address in Settings to `http://127.0.0.1:8001`.

**Removing:** stop and disable the service, then delete `/usr/local/lib/yapm`, `/usr/local/bin/yapm`, `/etc/yapm` and `/etc/systemd/system/yapm@.service` (or `/etc/init.d/yapm` and `/etc/conf.d/yapm`). Your podcasts stay in `~/yapm-data`, and the database in `/var/lib/yapm`.

**Building it yourself:** `bash linux/build.sh glibc` or `musl` makes the file in `dist/`. It needs podman or docker, and builds for the kind of processor it runs on.

## Container on Linux
Needs [podman](https://podman.io).

```
git clone https://github.com/Armory8854/yapm.git && cd yapm
bash podman.sh --build
bash podman.sh --start
```

YAPM is then at `http://localhost:8000`. The port and the folder for your files are at the top of `podman.sh`.

| Option | |
|---|---|
| `--build` | Build the image. Needed after changing code or the API key |
| `--start` | Start the container, and replace the one that is running |
| `--stop` | Stop and remove the containers |
| `--logs` | Follow the output |
| `--just-ntfy` | Start an ntfy server on port 8001. [Change its address in Settings](#settings) too |
| `--full-rebuild` | Stop, delete the images, build and start |
| `--delete-all` | Stop, and delete the images |

None of these delete your files.

## Container on Windows
`podman.ps1` has the same options, but `-Start` also starts ntfy:

```
.\podman.ps1 -Build -Start
```

If `localhost` does not load, use `http://127.0.0.1:8000`.

## Without a container
The container uses Python 3.14.

```
git clone https://github.com/Armory8854/yapm.git && cd yapm
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cd flask
gunicorn --bind 0.0.0.0:8000 --workers 1 --worker-class gthread --threads 32 wsgi:app
```

Keep it at 1 worker. Each worker runs its own hourly check, and they would download the same episodes. Every open player can keep a thread busy, which is why there are 32.

## Updating
```
git pull
bash podman.sh --build
bash podman.sh --start
```

The database is upgraded when the new version starts. [Back it up](#files-and-backups) first, because an older version may not work with an upgraded one.

# First start
1. Open YAPM and create a username and password. Do this right away, because whoever gets there first creates the login.
2. Choose how much to download under **Settings**. The default is the newest episode of each podcast.
3. Press **Add podcast** and search for one, paste an RSS link, or import an OPML file in Settings.

# Settings
| Setting | Default | |
|---|---|---|
| Download every episode | Off | Gets the whole back catalog |
| Newest episodes to get | 1 | For each podcast. 0 only lists them, to stream or download by hand |
| Delete played episodes | Off | Deletes the files of played episodes after a number of days |
| Days to keep them | 7 | Counted from when you last listened, or marked them as played |
| Download folder | `podcasts` in the data folder | In the container this is `static/podcasts`, and to use another drive you change `YAPM_PATH` in `podman.sh` instead |
| Mark as played at | 95% | From 50 to 100, where 100 is the very end |
| ntfy server address | `http://127.0.0.1:8001` | Sends to the topic `yapm`. Empty turns notifications off |

Each podcast can have its own number of episodes and support link.

**Using podman? Change the ntfy address.** The default only works without a container, because inside one `127.0.0.1` is the container itself. If ntfy runs on the same computer, including the one that `--just-ntfy` starts, set it to:

```
http://host.containers.internal:8001
```

# Files and backups
With the container on Linux everything is in `~/yapm-data`, on Windows in the `yapm` folder in your user folder. The [Linux program](#program-for-linux) has `data/` and `image/` in `/var/lib/yapm`, and `podcasts/` in `~/yapm-data`.

| Path | In the container | |
|---|---|---|
| `data/database.db` | `/app/data` | SQLite. Podcasts, episodes, positions, played marks, queue and settings |
| `data/auth.json` | `/app/data` | Username, password hash, session key and app logins |
| `data/subscriptions.opml` | `/app/data` | Your podcasts, updated when you add or remove one |
| `podcasts/` | `/app/static/podcasts` | Episodes, in a folder for each podcast |
| `image/` | `/app/static/image` | Cover art |

To copy the database while YAPM runs:

```
podman exec podman_yapm python -c "import sqlite3; sqlite3.connect('data/database.db').backup(sqlite3.connect('data/backup.db'))"
```

With the Linux program, stop the service first, copy `/var/lib/yapm` with `cp -r`, and start it again.

If the database is missing when YAPM starts, it adds the podcasts from `subscriptions.opml` again, and finds the episodes that are in `podcasts/`. Settings, positions, played marks, groups, stats and the queue are only in the database, so those start over.

# Access from outside your network
YAPM itself only speaks HTTP, so your password can be read in transit unless something encrypts it. Use one of these:

- **A VPN** like [Tailscale](https://tailscale.com) or WireGuard. YAPM is then not open to the internet at all.
- **A reverse proxy with HTTPS**, like [Caddy](https://caddyserver.com). It has to pass on the original `Host` header, because YAPM refuses changes that come from another site. Caddy does this by default.

Every page, file and episode needs a login, except the login page and its styling. Browser logins last 30 days.

# How it works
## Updating podcasts
YAPM reads every feed once an hour. All episodes in a feed are listed, and the newest ones are downloaded up to the podcast's limit, 3 at a time. Choosing a lower limit later does not delete anything.

- Downloads stop when less than 2 GB is free, and you get a notification.
- Failed downloads are tried again at the next check. If the podcast's server says that an episode does not exist, YAPM waits 1 day before trying again, then 2, 4 and so on, up to 30.
- Files keep their original format. Their names start with the date of the episode.

## Streaming
Episodes that are not downloaded play from the podcast's own server, straight to your browser. That server sees your IP address, like in any podcast app. Your position carries over if you download the episode later.

## More than one device
The player saves its position every 10 seconds and when it pauses. Only the device that pressed play last can save, so when you press play somewhere else, the first one stops at its next save and the new one goes on from there. Positions that could not be sent are kept in the browser until YAPM can be reached.

The queue and played marks are shared. The playback speed, skipping silence and the sleep timer belong to each browser.

Tick **Only this podcast** next to the speed to give a podcast its own speed. That one is shared too, so it is the same on all your devices.

## Skipping silence
**Skip silence** is next to the speed in the player, and each browser and phone has its own. The player jumps over every pause longer than half a second, and leaves about a third of a second of it.

YAPM finds the pauses with `ffmpeg` the first time you play an episode this way. On a Raspberry Pi 4 that takes about 15 to 20 seconds for each hour of audio, and the episode plays normally until then. If anyone used it in the last 30 days, new downloads are looked at right away. It is one episode at a time at the lowest priority, and waits while the processor is at 76°C or more.

- Streams then go through YAPM instead of straight from the podcast's server, so away from home they use your home's upload. YAPM keeps a temporary copy in `/tmp` until nobody has used it for an hour, 500 MB at most for all of them. It is also gone when YAPM stops.
- If a stream can't go through YAPM, for example because there is no room, it plays normally from the podcast's server.
- MP3s with a changing bitrate (VBR) play normally, because players can't jump to an exact place in them. The Android app also leaves out other MP3s that have a seek table.
- How much it saves depends on the podcast. Edited ones often have hardly any pauses left.

## Groups
**New group** on the home page puts podcasts together in a folder. A podcast can be in more than one group, and is then only in its folders on the home page. An episode that you play from a folder is followed by the next one of that group. **Show** on the Episodes page has the groups too, and each one has its own order. Deleting a group keeps its podcasts.

## Listening stats
**Stats** on the home page shows how long you listened, to which podcasts, and how much time the speed and skipping silence saved. It only counts while something plays, on all your devices, and starts with the version that added it. The phone app counts from version 6. It stays in YAPM's own database, also after you remove a podcast.

## What plays next
First the queue, then the list that you started from, in the order it is shown. A downloaded episode is never followed by a stream from the list, to save mobile data.

## Deleting downloads
**Delete download** in the ⋮ menu deletes one file. **Delete played episodes** in Settings does it every hour for episodes you finished. Episodes in the queue are kept. Deleted episodes stay listed with their position, can be streamed or downloaded again for as long as the podcast has them, and are not downloaded again by themselves.

## Support links
**Support this podcast** opens the first of these that exists:

1. The link you set for the podcast in Settings
2. The `podcast:funding` link in its feed
3. The Patreon, Ko-fi or Buy Me a Coffee page that at least half of its 20 newest episodes mention, and no fewer than 3

YAPM only opens the page and never handles money.

# API
Other apps can use YAPM as their server. **Settings > Apps > Add an app** shows a code that works once, for 10 minutes, and the app swaps it for its own key. Apps can play, mark, queue and download episodes, and change how many are downloaded, when played ones are deleted, and when an episode counts as played. They can't change the password, the download folder or the ntfy address, or add and remove podcasts. Remove an app in the same place to lock it out.

[API.md](API.md) describes the addresses. `tools/fake_phone.py` is a command line client to try them with:

```
python3 tools/fake_phone.py pair localhost:8000 CODE
python3 tools/fake_phone.py episodes
```

# Development
A Flask app with SQLite, server side templates, and plain JavaScript without a build step.

| Path | |
|---|---|
| `flask/yapm.py` | The app, its pages and the hourly schedule |
| `flask/bin/db.py` | Everything that reads or changes the database |
| `flask/bin/auth.py` | Login, sessions and app logins |
| `flask/bin/api.py` | The API for apps |
| `flask/bin/new_podcast_download.py` | Checking feeds, limits and downloading |
| `flask/bin/silence.py` | Finding the pauses in downloads |
| `flask/bin/groups.py` | Groups of podcasts |
| `flask/bin/stats.py` | Listening stats |
| `flask/bin/restore.py` | Finding podcasts and episodes again without a database |
| `flask/static/js/media-player.js` | The player, on every page |
| `flask/static/js/pages.js` | Changes pages without reloading, so audio keeps playing |

After a change, build and start the container again.

# Troubleshooting
**Forgot your password.** Stop YAPM, delete `data/auth.json` and start it again, then create a new login. Your podcasts are not affected, but apps have to be added again.

**Playback stops about a minute after locking an Android phone.** Android is probably cutting off the browser's internet. In Android's settings, open your browser's battery usage, tap the words "Allow background usage" (not the switch) and choose **Unrestricted**. The names can differ between phones.

**Search is not working.** Check the [Podcast Index key](#podcast-index-key-optional), then build and start again.

**An episode does not download.** `bash podman.sh --logs` shows why.

# License
[GNU GPL, version 3](LICENSE). The letters are [National Park](https://nationalparktypeface.com), under the [SIL Open Font License](flask/static/national-park/OFL.txt).
