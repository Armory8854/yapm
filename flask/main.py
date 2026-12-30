# Starts the Linux version of YAPM. The container starts gunicorn itself, with the same options
import argparse
import configparser
import multiprocessing
import os
import sys
from gunicorn.app.base import BaseApplication
from bin import paths
from bin.podcast_index import NoKey, getConfigKeys

CONFIG_FILE = "/etc/yapm/yapm.conf"
DEFAULTS = {"host": "0.0.0.0", "port": "8000", "data": "", "downloads": ""}
# Used if data is not set. Episodes are the user's own files, so they go into the home folder.
# If it is set, everything goes in there, so that two YAPMs never share their episodes by accident
DATA = "/var/lib/yapm"
PODCASTS = "~/yapm-data/podcasts"

def version():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "version"), encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return "from source"

def readFlags(args=None):
    parser = argparse.ArgumentParser(prog="yapm", description="YAPM, a podcast manager with a web page.",
        epilog="Flags go before the config file, and the config file before the defaults.")
    parser.add_argument("--host", help="address to listen on. 127.0.0.1 is only this computer (default: 0.0.0.0, every address)")
    parser.add_argument("--port", help="port of the web page (default: 8000)")
    parser.add_argument("--data", metavar="FOLDER", help=f"where everything goes (default: {DATA}, and episodes in {PODCASTS})")
    parser.add_argument("--downloads", metavar="FOLDER", help="where new episodes go (default: what is chosen in Settings)")
    parser.add_argument("--config", metavar="FILE", help=f"config file, with api_config.ini next to it (default: {CONFIG_FILE})")
    parser.add_argument("--version", action="version", version=f"YAPM {version()}")
    return parser.parse_args(args)

def readConfig(file_name):
    config = configparser.ConfigParser(interpolation=None)
    with open(file_name, encoding="utf-8") as f:
        config.read_file(f)
    settings = dict(config["yapm"]) if "yapm" in config else {}
    unknown = [name for name in [*settings, *config.sections()] if name not in [*DEFAULTS, "yapm"]]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} is not a setting. There are: {', '.join(DEFAULTS)}")
    return {name: value for name, value in settings.items() if value}

## Raises ValueError or OSError if something can't work
def findSettings(flags):
    config_file = os.path.abspath(os.path.expanduser(flags.config or CONFIG_FILE))
    settings = dict(DEFAULTS)
    # It is fine without one, unless it was asked for
    if flags.config or os.path.exists(config_file):
        try:
            settings.update(readConfig(config_file))
        except configparser.MissingSectionHeaderError as e:
            raise ValueError(f"{config_file}: [yapm] has to be above the settings") from e
        except (configparser.Error, ValueError) as e:
            raise ValueError(f"{config_file}: {e}") from e
    settings.update({name: value for name in DEFAULTS if (value := getattr(flags, name)) is not None})
    if not settings["port"].isdecimal() or not 0 < int(settings["port"]) < 65536:
        raise ValueError(f"The port has to be a number from 1 to 65535, not {settings['port']}")
    settings["podcasts"] = os.path.join(settings["data"], "podcasts") if settings["data"] else PODCASTS
    if not settings["data"]:
        settings["data"] = DATA
        if not os.access(DATA, os.W_OK | os.X_OK) and not (os.geteuid() == 0 and not os.path.exists(DATA)):
            raise ValueError(f"Can't write to {DATA}. install.sh makes it for the user that YAPM runs as. To use another folder: yapm --data FOLDER")
    for name in ("data", "podcasts", "downloads"):
        if settings[name]:
            settings[name] = os.path.abspath(os.path.expanduser(settings[name]))
            os.makedirs(settings[name], exist_ok=True)
            if not os.access(settings[name], os.W_OK | os.X_OK):
                raise PermissionError(f"Can't write to {settings[name]}")
    settings["api_config"] = os.path.join(os.path.dirname(config_file), "api_config.ini")
    return settings

class Server(BaseApplication):
    def __init__(self, settings):
        self.settings = settings
        super().__init__()

    def load_config(self):
        host = self.settings["host"]
        self.cfg.set("bind", f"[{host}]:{self.settings['port']}" if ":" in host else f"{host}:{self.settings['port']}")
        # Always 1, because each worker would run its own hourly downloads. Every open player can keep a thread busy
        self.cfg.set("workers", 1)
        self.cfg.set("worker_class", "gthread")
        self.cfg.set("threads", 32)
        # A player can hold its connection open, and stopping should not wait for that
        self.cfg.set("graceful_timeout", 5)

        # Not used, and would put a folder in the user's home
        self.cfg.set("control_socket_disable", True)

    def load(self):
        from yapm import create_app
        return create_app()

def main():
    # Python starts its helpers by running this program again. This lets them do their own work instead
    multiprocessing.freeze_support()
    flags = readFlags()
    try:
        settings = findSettings(flags)
    except OSError as e:
        sys.exit(f"yapm: {e.strerror}: {e.filename}" if e.filename else f"yapm: {e}")
    except ValueError as e:
        sys.exit(f"yapm: {e}")
    # So that the logs show everything right away
    sys.stdout.reconfigure(line_buffering=True)
    paths.useFolder(settings["data"], settings["podcasts"], settings["downloads"] or None, settings["api_config"])
    print(f"YAPM {version()}: http://{'127.0.0.1' if settings['host'] == '0.0.0.0' else settings['host']}:{settings['port']}")
    print(f"Database: {paths.DATA}/database.db")
    print(f"Episodes: {settings['downloads'] or settings['podcasts']}")
    try:
        getConfigKeys(paths.API_CONFIG)
    except (NoKey, configparser.Error, OSError) as e:
        print(f"{e}. Searching for podcasts by name does not work without it, RSS links do")
    if os.geteuid() == 0:
        print("YAPM does not need root. It is safer to run it as a normal user")
    Server(settings).run()

if __name__ == "__main__":
    main()
