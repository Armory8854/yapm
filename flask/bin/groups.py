# Groups of podcasts, which are folders on the home page. A podcast can be in more than one
import sqlite3

LONGEST_NAME = 60
# In front of the id where a list can be a podcast or a group, like in the order of the lists
PREFIX = "group:"

def initGroups(db_file):
    con = sqlite3.connect(db_file)
    # An id is never used again, or a player could go on with the wrong group
    con.execute("CREATE TABLE IF NOT EXISTS groups(group_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, oldest_first INTEGER DEFAULT 0)")
    con.execute("CREATE TABLE IF NOT EXISTS group_podcasts(group_id INTEGER, podcast_title TEXT, PRIMARY KEY(group_id, podcast_title))")
    con.commit()
    con.close()

## All groups by name, with the titles of their podcasts
def gatherGroups(db_file):
    con = sqlite3.connect(db_file)
    groups = {row[0]: {"id": row[0], "name": row[1], "oldest_first": bool(row[2]), "podcasts": []}
        for row in con.execute("SELECT group_id, name, oldest_first FROM groups")}
    for group_id, title in con.execute("SELECT group_id, podcast_title FROM group_podcasts JOIN podcasts USING(podcast_title) GROUP BY group_id, podcast_title"):
        if group_id in groups:
            groups[group_id]["podcasts"].append(title)
    con.close()
    for group in groups.values():
        group["podcasts"].sort(key=str.casefold)
    return sorted(groups.values(), key=lambda group: group["name"].casefold())

def findGroup(db_file, group_id):
    return next((group for group in gatherGroups(db_file) if group["id"] == group_id), None)

## Makes a group, or changes the one with that id. Returns its id and what is wrong, one of them is None
def saveGroup(db_file, name, titles, group_id=None):
    name = " ".join((name or "").split())
    if not name:
        return None, "A group needs a name."
    if len(name) > LONGEST_NAME:
        return None, f"That name is too long. {LONGEST_NAME} letters is the most."
    if any(group["name"].casefold() == name.casefold() and group["id"] != group_id for group in gatherGroups(db_file)):
        return None, f"There is already a group called {name}."
    # All of it or nothing
    with sqlite3.connect(db_file, timeout=30) as con:
        if group_id is None:
            group_id = con.execute("INSERT INTO groups(name) VALUES(?)", (name,)).lastrowid
        elif not con.execute("UPDATE groups SET name=? WHERE group_id=?", (name, group_id)).rowcount:
            return None, "That group no longer exists."
        con.execute("DELETE FROM group_podcasts WHERE group_id=?", (group_id,))
        con.executemany("INSERT INTO group_podcasts SELECT ?, podcast_title FROM podcasts WHERE podcast_title=? LIMIT 1", [(group_id, title) for title in set(titles)])
    con.close()
    return group_id, None

## The podcasts stay
def deleteGroup(db_file, group_id):
    with sqlite3.connect(db_file, timeout=30) as con:
        con.execute("DELETE FROM group_podcasts WHERE group_id=?", (group_id,))
        con.execute("DELETE FROM groups WHERE group_id=?", (group_id,))
    con.close()

def leaveGroups(db_file, podcast_title):
    with sqlite3.connect(db_file, timeout=30) as con:
        con.execute("DELETE FROM group_podcasts WHERE podcast_title=?", (podcast_title,))
    con.close()

## The lists of groups that are oldest first, like group:3
def oldestFirstGroups(db_file):
    return [f"{PREFIX}{group['id']}" for group in gatherGroups(db_file) if group["oldest_first"]]

## Returns False if the list is not a group
def setGroupOrder(db_file, name, oldest_first):
    group_id = (name or "").removeprefix(PREFIX)
    if group_id == name or not group_id.isdecimal():
        return False
    with sqlite3.connect(db_file, timeout=30) as con:
        changed = con.execute("UPDATE groups SET oldest_first=? WHERE group_id=?", (oldest_first, int(group_id))).rowcount
    con.close()
    return bool(changed)
