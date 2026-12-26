"""Item prices and pictures, from the internet. Fixed addresses only, read only, and nothing about the player.

Prices: poe2scout.com, one list with everything, requested every 4 hours. GGG's trade site doesn't accept requests from programs.
Pictures: repoe-fork.github.io, one by one when needed; they are kept in the data folder."""
import json
import threading
import time
import urllib.error
import urllib.request
from hashlib import sha1
from http.client import HTTPException
from urllib.parse import quote, urlsplit

import core as n
from config import HERE, DATA_DIR, VERSION
from update import version_number

PRICES_URL = "https://api.poe2scout.com/poe2/Leagues"
PICTURES_URL = "https://repoe-fork.github.io/poe2/Art/"
PRICES_FILE = DATA_DIR / "prices.json"
PATHS = json.loads((HERE / "game/images.json").read_text(encoding="utf-8"))  # name -> file; only these can be requested
_turn, _failed, _paused = threading.Semaphore(4), {}, {}  # _paused: {site: don't ask again before}


def fetch(url, maximum, waiting=20):
    spot = urlsplit(url).netloc
    if time.time() < _paused.get(spot, 0):
        raise OSError(f"{spot} asked to wait")
    r = urllib.request.Request(url, headers={"User-Agent": f"portal-gremlin/{VERSION} (+https://github.com/rafaeldsd/portal-gremlin)"})
    try:
        with urllib.request.urlopen(r, timeout=waiting) as h:
            if urlsplit(h.url)[:2] != urlsplit(url)[:2]:
                raise ValueError("unexpected address")
            d = h.read(maximum + 1)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):  # too many requests: stop asking this site for a while
            s = str(e.headers.get("Retry-After") or "")
            _paused[spot] = time.time() + (min(max(int(s), 60), 86400) if s.isdigit() else 3600)
        raise
    if len(d) > maximum:
        raise ValueError("file too large")
    return d


def new_version():
    """The number of a newer published release of this app, or "". With no release yet GitHub answers 404."""
    try:
        v = json.loads(fetch("https://api.github.com/repos/rafaeldsd/portal-gremlin/releases/latest", 200_000))["tag_name"]
    except (OSError, ValueError, KeyError, TypeError, HTTPException):
        return ""
    return v.lstrip("v") if version_number(v) > version_number(VERSION) else ""


def picture(name):
    """An item's or skill's picture, or None."""
    path = PATHS.get(name)
    if not path:
        return None
    f = DATA_DIR / "pictures" / (sha1(path.encode()).hexdigest() + ".webp")
    if f.exists():
        return f.read_bytes()
    if time.time() - _failed.get(path, 0) < 600:
        return None
    # no waiting: the window has few connections, and a slow site must not hold them all. It asks again later
    if not _turn.acquire(blocking=False):
        return None
    try:
        d = fetch(PICTURES_URL + quote(path) + ".webp", 1_000_000, waiting=5)
        if d[:4] != b"RIFF" or d[8:12] != b"WEBP" or int.from_bytes(d[4:8], "little") + 8 != len(d):  # the last one: cut short
            raise ValueError("not a picture")
    except (OSError, ValueError, HTTPException):
        _failed[path] = time.time()
        return None
    finally:
        _turn.release()
    tmp = f.with_name(f"{f.stem}.{threading.get_ident()}.tmp")  # the same picture can be requested twice at once
    try:
        f.parent.mkdir(exist_ok=True)
        tmp.write_bytes(d)
        tmp.replace(f)
    except OSError:  # another request is reading it, or the disk is full: show it anyway
        tmp.unlink(missing_ok=True)
    return d


def read_prices():
    try:
        d = json.loads(PRICES_FILE.read_text(encoding="utf-8"))
        return d if isinstance(d["items"], dict) and d["divine"] > 0 and isinstance(d.get("fetched_at", 0), (int, float)) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def fetch_prices(league=""):
    """Prices in Exalted for the requested league or, without one, the current league."""
    leagues = json.loads(fetch(PRICES_URL, 1_000_000))
    current_ones = [x["Value"] for x in leagues if x["IsCurrent"]]
    other_ones = [x["Value"] for x in leagues if x["Value"] in ("Standard", "Hardcore")]
    chosen = league if league in current_ones + other_ones else next((x for x in current_ones if not x.startswith("HC ")), "Standard")
    league = next(x for x in leagues if x["Value"] == chosen)
    if league.get("BaseCurrencyApiId", "exalted") != "exalted":  # never show other money as Exalted
        raise ValueError("prices are no longer in Exalted")
    items = json.loads(fetch(f"{PRICES_URL}/{quote(chosen)}/Items", 12_000_000))
    d = {"league": chosen, "leagues": current_ones + other_ones, "fetched_at": time.time(),
         "divine": float(league["DivinePrice"]),
         "uniques": any(x.get("Name") and x.get("CurrentPrice") for x in items),  # only uniques have a Name
         "items": {str(x["Name"] or x["Text"]): float(x["CurrentPrice"]) for x in items if x.get("CurrentPrice") and 0 < float(x["CurrentPrice"]) < 1e9}}  # also drops NaN
    if not d["items"] or not 0 < d["divine"] < 1e9:
        raise ValueError("empty price list")
    n.save(PRICES_FILE, json.dumps(d, ensure_ascii=False))
    return d
