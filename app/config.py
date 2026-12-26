"""Folders, port and constants shared by the rest of the app."""
import os
import re
import time
import traceback
import winreg
from pathlib import Path

VERSION = "0.9.0"
HERE = Path(__file__).resolve().parent


def windows_folder(key_of, name):
    """Documents or Downloads, even when OneDrive or the player moved them."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, key_of)[0]))
    except OSError:
        return Path.home() / name


# player data never lives in the code folder, which is the one that goes to GitHub
PERSONAL = next((p for x in ("personal", "pessoal") if (p := HERE.parent / x).is_dir()), HERE.parent / "personal")  # anyone who creates this folder next to app/ keeps the data there instead of in the Windows folder
DATA_DIR = Path(os.environ.get("GREMLIN_DATA") or (PERSONAL if PERSONAL.is_dir() else Path(os.environ["LOCALAPPDATA"]) / "Portal Gremlin")).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("GREMLIN_PORT") or 8717)
DOCUMENTS = windows_folder("Personal", "Documents")
DOWNLOADS_DIR = Path(os.environ.get("GREMLIN_DOWNLOADS") or windows_folder("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"))
BUILDS = Path(os.environ.get("GREMLIN_BUILDS") or DOCUMENTS / "My Games/Path of Exile 2/BuildPlanner")
POB = Path(os.environ.get("GREMLIN_POB") or DOCUMENTS / "Path of Building (PoE2)/Builds")
F = {"equipped": DATA_DIR / "equipped.txt", "loot": DATA_DIR / "loot.txt", "materials": DATA_DIR / "materials.txt",
     "stash": DATA_DIR / "stash.txt", "shop": DATA_DIR / "shop.txt"}
CODE_VERSION = str(max(f.stat().st_mtime_ns for f in (*HERE.iterdir(), *HERE.glob("*/*.json")) if f.suffix in (".py", ".json", ".html")))
# sites a guide can be opened from; the app only opens the page, the player does the download
SITES = {"maxroll.gg": "maxroll", "mobalytics.gg": "mobalytics", "poe.ninja": "ninja", "pobb.in": "pob", "poe2db.tw": "pob",
         "pathofexile.com": "ggg", "pathofexile2.com": "ggg"}
ART = {f"/art/{f.name}": f for f in (HERE / "art").glob("*.webp")}  # only these files can be requested
MODES = ["loot", "shop", "equipped"]  # orbs, runes and gems are recognised in any mode; in the shop they don't count, as they aren't the player's yet
MODE_NAMES = {"loot": "Check what I pick up", "shop": "Check what to buy", "equipped": "Record what I wear"}
KEYS = {"": 0, "Mouse 3": 0x04, "Mouse 4": 0x05, "Mouse 5": 0x06, "F6": 0x75, "F7": 0x76}
# not F8 (the game's screenshot) nor F9 (/exit, which throws you out, in price checkers such as Exiled Exchange 2 and Sidekick)
# kinds of on-screen message that can be turned off one by one
MESSAGE_KINDS = ("point", "zone", "bonus", "boss", "deaths", "skill", "stash", "town")
# "How much have you played?": only changes the amount of help; the app's advice is the same for everyone
HELP_LEVELS = {"newcomer": {"explain": True, "only_now": True, "short_texts": False, "bosses": "all", "messages": dict.fromkeys(MESSAGE_KINDS, True)},
         "played": {"explain": False, "only_now": False, "short_texts": True, "bosses": "main_ones", "messages": dict.fromkeys(MESSAGE_KINDS, True)},
         "experienced": {"explain": False, "only_now": False, "short_texts": True, "bosses": "none", "messages": {k: k == "bonus" for k in MESSAGE_KINDS}}}
BOSSES = ("all", "main_ones", "none")
REMINDER = ("always", "brief", "never")  # the card that stays in view while in the zone
PLACES = ("left", "right", "top", "bottom")
DURATION = {"short": .6, "normal": 1, "long": 1.6}
COLORS = {"EQUIP": "#7fd18b", "BUY": "#7fd18b", "DON'T BUY": "#e0776a", "KEEP": "#7db4e6", "MAYBE": "#e6c36a", "USE FOR NOW": "#7fd18b", "CHECK PRICE": "#e59a5e", "SALVAGE": "#e39a5b",
         "DISENCHANT": "#b79be8", "SELL": "#c9c2b4", "IDENTIFY": "#e6c36a"}


def log_error(text=None):
    """Never raises: a full disk must not stop the loops. Players paste this file in public issues, so names are hidden."""
    s, home_dir = text or traceback.format_exc(), str(Path.home())
    for x in (home_dir.replace("\\", "\\\\"), home_dir, home_dir.replace("\\", "/")):
        s = s.replace(x, "~")
    s = re.sub("character-[\\w-]+", "character-<character>", s)
    f = DATA_DIR / "errors.log"
    try:
        big = f.exists() and f.stat().st_size > 500_000  # a repeating error must not fill the disk
        with open(f, "w" if big else "a", encoding="utf-8") as h:
            h.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + s + "\n")
    except OSError:
        pass
