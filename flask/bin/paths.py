# Where YAPM keeps its files. In the container and from the source code they are next to the program.
# main.py moves them to other folders for the Linux version.
# The database always says static/podcasts and static/image, so it works for both
import os

DATA, PODCASTS, IMAGES = "data", "static/podcasts", "static/image"
API_CONFIG = "bin/api_config.ini"
# Set if the download folder comes from the start command, and can't be changed in Settings
DOWNLOADS = None

def useFolder(folder, podcasts=None, downloads=None, api_config=None):
    global DATA, PODCASTS, IMAGES, DOWNLOADS, API_CONFIG
    DATA, PODCASTS, IMAGES = [os.path.join(folder, name) for name in ("data", "podcasts", "image")]
    PODCASTS = podcasts or PODCASTS
    DOWNLOADS = downloads
    API_CONFIG = api_config or API_CONFIG

## The real place of a path from the database
def onDisk(path):
    path = str(path)
    for name, folder in (("static/podcasts", PODCASTS), ("static/image", IMAGES)):
        if path == name or path.startswith(name + "/"):
            return folder + path[len(name):]
    # Without a full path, it is in YAPM's own folder
    return os.path.join(os.path.dirname(DATA), os.path.expanduser(path))

## The download folder as the database has it, from what the user typed
def forDatabase(folder):
    return "static/podcasts" if folder in ("", PODCASTS) else folder
