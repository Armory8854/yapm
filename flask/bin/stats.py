# How much was listened to. The players count this themselves, because positions don't show it: they also change by
# skipping, and a faster speed takes less time
import math
import re
import sqlite3
from datetime import date, timedelta

MOST_SECONDS = 86400 * 2
# The page has this many colors, and one for all other podcasts
COLORS = 8
COUNTS = ("seconds", "speed_saved", "silence_saved")

def initStats(db_file):
    con = sqlite3.connect(db_file)
    # One row for each episode that a player plays, and for each day. The title is also here, so that it still
    # counts after the podcast is removed
    con.execute("""CREATE TABLE IF NOT EXISTS listening(
        id TEXT PRIMARY KEY,
        day TEXT,
        episode_id INTEGER,
        podcast_title TEXT,
        seconds REAL,
        speed_saved REAL,
        silence_saved REAL
    )""")
    con.execute("CREATE INDEX IF NOT EXISTS listening_day ON listening(day)")
    con.commit()
    con.close()

## Returns what is wrong with the rows from a player, or None
def listeningProblem(rows):
    if not isinstance(rows, list) or len(rows) > 1000:
        return "listening has to be a list, of 1000 at most"
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not re.fullmatch(r"[\w-]{8,80}", row["id"]):
            return "Each one needs an id of 8 to 80 letters and numbers"
        if type(row.get("episode")) is not int or not 0 < row["episode"] < 2 ** 63:
            return "Each one needs an episode"
        try:
            if date.fromisoformat(row.get("day")).isoformat() != row["day"]:
                raise ValueError
        except (TypeError, ValueError):
            return "day has to be like 2026-12-31"
        for name in COUNTS:
            count = row.get(name, 0)
            if type(count) not in (int, float) or not math.isfinite(count) or not 0 <= count <= MOST_SECONDS:
                return f"{name} has to be in seconds"
    return None

## Players send the total of each row again and again, so it does no harm if one arrives twice or late
def saveListening(db_file, rows):
    con = sqlite3.connect(db_file, timeout=30)
    for row in rows:
        # Nothing is saved for episodes that no longer exist
        con.execute("""INSERT INTO listening(id, day, episode_id, podcast_title, seconds, speed_saved, silence_saved)
            SELECT ?, ?, episode_id, podcast_title, ?, ?, ? FROM episodes WHERE episode_id=?
            ON CONFLICT(id) DO UPDATE SET seconds=MAX(seconds, excluded.seconds), speed_saved=MAX(speed_saved, excluded.speed_saved),
            silence_saved=MAX(silence_saved, excluded.silence_saved)""", (row["id"], row["day"], *(row.get(name, 0) for name in COUNTS), row["episode"]))
    con.commit()
    con.close()

## For the last days including today, or everything if days is 0
def gatherStats(db_file, days=7):
    today = date.today()
    first = (today - timedelta(days=days - 1)).isoformat() if days else ""
    con = sqlite3.connect(db_file)
    con.row_factory = sqlite3.Row
    sums = ", ".join(f"COALESCE(SUM({name}), 0) AS {name}" for name in COUNTS)
    # Less than a minute of an episode is only trying it
    total = con.execute(f"SELECT {sums} FROM listening WHERE day>=?", (first,)).fetchone()
    episodes = con.execute("SELECT COUNT(*) FROM (SELECT 1 FROM listening WHERE day>=? GROUP BY podcast_title, episode_id HAVING SUM(seconds)>=60)", (first,)).fetchone()[0]
    podcasts = con.execute("SELECT podcast_title AS title, SUM(seconds) AS seconds FROM listening WHERE day>=? GROUP BY podcast_title HAVING SUM(seconds)>0 ORDER BY 2 DESC", (first,)).fetchall()
    by_day = con.execute("SELECT day, podcast_title, SUM(seconds) FROM listening WHERE day>=? GROUP BY day, podcast_title HAVING SUM(seconds)>0", (first,)).fetchall()
    colors = findColors(con)
    since = con.execute("SELECT MIN(day) FROM listening").fetchone()[0]
    con.close()
    return {**dict(total), "episodes": episodes, "since": since, "podcasts": [{**dict(row), "color": colors.get(row["title"], 0)} for row in podcasts],
        "bars": gatherBars(by_day, days, today, since, colors)}

## A number from 1 for each of the podcasts that were listened to the most, and 0 for the others. From everything, and in
## the order they were first played, so that a podcast has the same color for every period and usually keeps it
def findColors(con):
    rows = con.execute("SELECT podcast_title FROM (SELECT podcast_title, MIN(rowid) AS first FROM listening GROUP BY podcast_title ORDER BY SUM(seconds) DESC LIMIT ?) ORDER BY first", (COLORS,)).fetchall()
    return {row[0]: number for number, row in enumerate(rows, 1)}

## Days for a week or a month. Longer than that, months fit better
def gatherBars(by_day, days, today, since, colors):
    kind = "day" if 0 < days <= 31 else "month"
    if kind == "day":
        starts = [(today - timedelta(days=back)).isoformat() for back in range(days - 1, -1, -1)]
    else:
        # From the first month with something in it, 12 at most
        count = 12
        if since:
            count = min(max((today.year - int(since[:4])) * 12 + today.month - int(since[5:7]) + 1, 1), 12)
        months = [divmod(today.year * 12 + today.month - 1 - back, 12) for back in range(count - 1, -1, -1)]
        starts = [f"{year}-{month + 1:02}-01" for year, month in months]
    bars = {start: {} for start in starts}
    for day, title, seconds in by_day:
        bar = bars.get(day if kind == "day" else day[:7] + "-01")
        if bar is not None:
            bar[title] = bar.get(title, 0) + seconds
    return [{"start": start, "kind": kind, "seconds": sum(bar.values()), "parts": gatherParts(bar, colors)} for start, bar in bars.items()]

## The podcasts in one bar, always in the same order. The ones without a color are together at the end
def gatherParts(bar, colors):
    parts = [{"title": title, "seconds": bar[title], "color": color} for title, color in colors.items() if title in bar]
    others = sum(seconds for title, seconds in bar.items() if title not in colors)
    return parts + ([{"title": "Others", "seconds": others, "color": 0}] if others else [])

## Like 2 h 5 min
def lengthText(seconds):
    minutes = round(seconds / 60)
    if minutes < 1:
        return "0 min" if seconds < 1 else "under 1 min"
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"
