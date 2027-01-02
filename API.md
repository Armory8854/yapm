# YAPM for apps
Addresses for programs that use YAPM as their server. They all start with `/api/v1`, and send and receive JSON. Within version 1 things can be added, but not changed or removed, so ignore anything you don't know. `tools/fake_phone.py` is a working example.

## Logging in
The user presses **Add an app** in Settings and types the code in the app. Swap it for a key:

```
POST /api/v1/pair    {"code": "12345678", "name": "My phone"}
                     {"key": "...", "id": "app-...", "name": "My phone"}
```

Keep the key secret, and send it with everything else as `Authorization: Bearer KEY`. It works until the user removes the app, or the app sends `POST /api/v1/unpair`.

## Errors
Errors have a status and a reason, like `{"error": "No such episode"}`. 401 means the key is not valid (anymore), so ask for a new code. 400 is a mistake in what was sent, 403 a wrong code, 404 something that does not exist, and 409 an episode that is playing on another device.

## Reading
| Address | What you get |
|---|---|
| `GET /api/v1/` | Version, the name of this app, and `played_percent`: how far into an episode to mark it as played. `can_edit_groups` is true if apps can make and change groups. `oldest_first` has the lists that are shown and played oldest first: titles of podcasts, `group:ID`, or an empty text for the list of all podcasts. Older servers leave it out, and then apps can't change it. `speeds` has the podcasts with a speed of their own, like `{"Title": 1.5}`. Play the others at the speed that was chosen on the device. Older servers leave it out too |
| `GET /api/v1/podcasts` | `title`, `image`, `unplayed`, `oldest_first`, `support_link` |
| `GET /api/v1/groups` | `id`, `name`, `oldest_first`, and `podcasts` with their titles. Older servers answer 404 |
| `GET /api/v1/episodes` | Every episode, newest first: `id`, `title`, `podcast`, `date`, `length` in seconds or null, `image`, `downloaded`, `audio` |
| `GET /api/v1/episodes/ID` | `description` as HTML, `chapters` with `title` and `startTime`, `support_link`, and `silence`, see below |
| `GET /api/v1/progress` | `id`, `position` in seconds and `played`, only for episodes that were started or played |
| `GET /api/v1/queue` | Ids of the episodes that play next |
| `GET /api/v1/downloads` | Ids of the episodes that the server is downloading |
| `GET /api/v1/settings` | The settings that apps can change, see below. Older servers answer 404 |

The lists of podcasts, groups and episodes have an `ETag`. Send it back as `If-None-Match`, and you get an empty 304 if nothing changed.

`image` and `audio` are on the same server. Images need the key like everything else. The `audio` link works without it, because many players can't send one, so don't share it. It supports `Range`, and goes to the podcast's own server if YAPM did not download the episode.

## Playing
1. When the user presses play, send `POST /api/v1/episodes/ID/play`. The answer has the newest `position` to start from.
2. Every 10 seconds, and when it pauses, send the position:

```
POST /api/v1/progress    {"episodes": [{"id": 12, "position": 340}]}
                         {"episodes": [{"id": 12, "found": true, "taken": false}]}
```

`taken` means that play was pressed on another device since. The position was not saved, and the app should pause. `found` is false if the episode no longer exists.

Each episode in the list can have:
- `position` in seconds
- `age`: how many seconds ago it was reached. The server ignores it if it has a newer one
- `claim`: true saves it even if another device has the episode. Use it with `age` for what was played while offline
- `played`: true or false

## Changing things
| Address | What it does |
|---|---|
| `POST /api/v1/queue` | `{"action": "add", "episodes": [12, 15]}`. The actions are `add` (to the end), `next` (to the front), `remove`, and `move` with a `step` like -1. Returns the new queue |
| `POST /api/v1/groups` | `{"name": "News", "podcasts": ["Title"]}` makes a group. Returns its `id`, and all `groups` |
| `POST /api/v1/groups/ID` | Changes the `name`, the `podcasts` or both. `podcasts` is the whole new list. Returns the same |
| `DELETE /api/v1/groups/ID` | Deletes the group, its podcasts stay. Returns all `groups` |
| `POST /api/v1/order` | `{"list": "Title", "oldest_first": true}` changes the order of one list, named like in `oldest_first` above. Returns the new `oldest_first` |
| `POST /api/v1/speed` | `{"podcast": "Title", "speed": 1.5}` gives a podcast its own speed on every device, and `null` removes it. It can be 0.75, 1, 1.1, 1.2, 1.25, 1.3, 1.4, 1.5, 1.6, 1.7, 1.75, 1.8, 1.9, 2, 2.25, 2.5, 2.75 or 3. Returns the new `speeds` |
| `POST /api/v1/episodes/ID/download` | Downloads it to the server |
| `DELETE /api/v1/episodes/ID/download` | Deletes that download. The episode stays listed |
| `POST /api/v1/episodes/ID/silence` | Asks for the pauses of an episode, see below |
| `POST /api/v1/settings` | Changes the settings you send, like `{"max_downloads": 3}`. Returns all of them |
| `POST /api/v1/podcasts/ID/download-limit` | `{"limit": 5}` gets the newest 5 episodes of this podcast. Or `"all"`, `"none"`, or `"default"` to follow the settings. Returns all settings |

## Silence
For apps that jump over the pauses in episodes. `GET /api/v1/` has `can_skip_silence`, which is false if the server has no ffmpeg.

`silence` in an episode's details is `null` if it is not downloaded, or if YAPM has not looked for its pauses yet. Otherwise:
- `pauses`: a list of `[start, end]` in seconds. Jump to `end` when you get to `start`. Don't play them faster instead: players prepare sound ahead of time, so that cuts off words
- `length`: of the file in seconds. If yours is not the same, it has other ads in it and the pauses are in the wrong places
- `table`: true if the MP3 has a table for jumping. Android uses it and lands seconds away, so don't skip there

If it is `null` and the user wants to skip silence, send `POST /api/v1/episodes/ID/silence` while the episode plays. It answers with `silence`, and `pending` if YAPM is still looking. Then ask again every 15 seconds or so.

An episode that is not downloaded has to go through YAPM for this. Make up a code each time you load it, like the time in milliseconds, and add it to the `audio` link: `&skip=CODE`. Then send `{"stream": "CODE"}` with `POST /api/v1/episodes/ID/silence`, which is the only place that has the pauses of a stream.
- YAPM passes the episode on while it comes in. A part that is not there yet takes a moment
- It goes to the podcast's own server if this does not work. Then `silence` stays `null` and `pending` is false
- `410` means that YAPM deleted its copy, an hour after it was last used or after a restart. Load the episode again with a new code

## Listening stats
The app counts how long something really played, because YAPM can't tell from the positions. Send it now and then while it plays, and when it pauses:

```
POST /api/v1/listening    {"listening": [{"id": "k3v9x2mq", "day": "2026-12-31", "episode": 12, "seconds": 600, "speed_saved": 150, "silence_saved": 12}]}
```

- `id`: made up by the app, 8 to 80 letters, numbers, `-` or `_`. Use a new one for each episode and each day
- `day`: where the user is
- `seconds`: how long it played by the clock, so 10 minutes of an episode at 2x are 300
- `speed_saved` and `silence_saved`: how much longer it would have taken without the speed, and without skipping silence. Can be left out

These are totals and not additions: send the same `id` again with higher numbers. It does no harm if one arrives twice. An app can keep them while it is offline, and send up to 1000 at once.

`GET /api/v1/listening?days=7` returns the sums of the last days, the `podcasts` with the most first, and `bars` for each day, or for each month if `days` is more than 31. `parts` of a bar are its podcasts, and `color` is 1 to 8 for the ones with a color of their own. `days=0` is everything.

## Settings
These are for the server, so they count for every device:
- `download_all`: true downloads every episode, false only the newest
- `max_downloads`: how many of the newest, 0 to 9999
- `delete_played`: true deletes the downloads of played episodes
- `delete_played_days`: after this many days, 1 to 365
- `played_percent`: how far into an episode it counts as played, 50 to 100
- `podcasts`: `id`, `title` and `download_limit` of each podcast. The `id` is only for changing its limit, and `download_limit` is `"default"`, `"all"`, `"none"` or a number

The other settings are only on the web page.
