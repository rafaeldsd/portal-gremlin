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
from config import AQUI, PASTA, VERSAO
from update import numero

PRECOS = "https://api.poe2scout.com/poe2/Leagues"
IMAGENS = "https://repoe-fork.github.io/poe2/Art/"
F_PRECOS = PASTA / "precos.json"
CAMINHOS = json.loads((AQUI / "game/images.json").read_text(encoding="utf-8"))  # name -> file; only these can be requested
_vez, _falhou, _parado = threading.Semaphore(4), {}, {}  # _parado: {site: don't ask again before}


def pedir(url, maximo, espera=20):
    sitio = urlsplit(url).netloc
    if time.time() < _parado.get(sitio, 0):
        raise OSError(f"{sitio} asked to wait")
    r = urllib.request.Request(url, headers={"User-Agent": f"portal-gremlin/{VERSAO} (+https://github.com/rafaeldsd/portal-gremlin)"})
    try:
        with urllib.request.urlopen(r, timeout=espera) as h:
            if urlsplit(h.url)[:2] != urlsplit(url)[:2]:
                raise ValueError("unexpected address")
            d = h.read(maximo + 1)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):  # too many requests: stop asking this site for a while
            s = str(e.headers.get("Retry-After") or "")
            _parado[sitio] = time.time() + (min(max(int(s), 60), 86400) if s.isdigit() else 3600)
        raise
    if len(d) > maximo:
        raise ValueError("file too large")
    return d


def versao_nova():
    """The number of a newer published release of this app, or "". With no release yet GitHub answers 404."""
    try:
        v = json.loads(pedir("https://api.github.com/repos/rafaeldsd/portal-gremlin/releases/latest", 200_000))["tag_name"]
    except (OSError, ValueError, KeyError, TypeError, HTTPException):
        return ""
    return v.lstrip("v") if numero(v) > numero(VERSAO) else ""


def imagem(nome):
    """An item's or skill's picture, or None."""
    caminho = CAMINHOS.get(nome)
    if not caminho:
        return None
    f = PASTA / "imagens" / (sha1(caminho.encode()).hexdigest() + ".webp")
    if f.exists():
        return f.read_bytes()
    if time.time() - _falhou.get(caminho, 0) < 600:
        return None
    # no waiting: the window has few connections, and a slow site must not hold them all. It asks again later
    if not _vez.acquire(blocking=False):
        return None
    try:
        d = pedir(IMAGENS + quote(caminho) + ".webp", 1_000_000, espera=5)
        if d[:4] != b"RIFF" or d[8:12] != b"WEBP" or int.from_bytes(d[4:8], "little") + 8 != len(d):  # the last one: cut short
            raise ValueError("not a picture")
    except (OSError, ValueError, HTTPException):
        _falhou[caminho] = time.time()
        return None
    finally:
        _vez.release()
    tmp = f.with_name(f"{f.stem}.{threading.get_ident()}.tmp")  # the same picture can be requested twice at once
    try:
        f.parent.mkdir(exist_ok=True)
        tmp.write_bytes(d)
        tmp.replace(f)
    except OSError:  # another request is reading it, or the disk is full: show it anyway
        tmp.unlink(missing_ok=True)
    return d


def ler_precos():
    try:
        d = json.loads(F_PRECOS.read_text(encoding="utf-8"))
        return d if isinstance(d["itens"], dict) and d["divine"] > 0 and isinstance(d.get("quando", 0), (int, float)) else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def procurar_precos(liga=""):
    """Prices in Exalted for the requested league or, without one, the current league."""
    ligas = json.loads(pedir(PRECOS, 1_000_000))
    atuais = [x["Value"] for x in ligas if x["IsCurrent"]]
    outras = [x["Value"] for x in ligas if x["Value"] in ("Standard", "Hardcore")]
    escolhida = liga if liga in atuais + outras else next((x for x in atuais if not x.startswith("HC ")), "Standard")
    league = next(x for x in ligas if x["Value"] == escolhida)
    if league.get("BaseCurrencyApiId", "exalted") != "exalted":  # never show other money as Exalted
        raise ValueError("prices are no longer in Exalted")
    itens = json.loads(pedir(f"{PRECOS}/{quote(escolhida)}/Items", 12_000_000))
    d = {"liga": escolhida, "ligas": atuais + outras, "quando": time.time(),
         "divine": float(league["DivinePrice"]),
         "unicos": any(x.get("Name") and x.get("CurrentPrice") for x in itens),  # only uniques have a Name
         "itens": {str(x["Name"] or x["Text"]): float(x["CurrentPrice"]) for x in itens if x.get("CurrentPrice") and 0 < float(x["CurrentPrice"]) < 1e9}}  # also drops NaN
    if not d["itens"] or not 0 < d["divine"] < 1e9:
        raise ValueError("empty price list")
    n.gravar(F_PRECOS, json.dumps(d, ensure_ascii=False))
    return d
