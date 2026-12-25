"""Item prices and pictures, from the internet. Fixed addresses only, read only, and nothing about the player.

Prices: poe2scout.com, one list with everything, requested every 4 hours. GGG's trade site doesn't accept requests from programs.
Pictures: repoe-fork.github.io, one by one when needed; they are kept in the data folder."""
import json
import threading
import time
import urllib.request
from hashlib import sha1
from urllib.parse import quote, urlsplit

import core as n
from config import AQUI, PASTA, VERSAO

PRECOS = "https://api.poe2scout.com/poe2/Leagues"
IMAGENS = "https://repoe-fork.github.io/poe2/Art/"
F_PRECOS = PASTA / "precos.json"
CAMINHOS = json.loads((AQUI / "game/images.json").read_text(encoding="utf-8"))  # name -> file; only these can be requested
_vez, _falhou = threading.Semaphore(4), {}


def pedir(url, maximo):
    r = urllib.request.Request(url, headers={"User-Agent": f"portal-gremlin/{VERSAO}"})
    with urllib.request.urlopen(r, timeout=20) as h:
        if urlsplit(h.url)[:2] != urlsplit(url)[:2]:
            raise ValueError("unexpected address")
        d = h.read(maximo + 1)
    if len(d) > maximo:
        raise ValueError("file too large")
    return d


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
    try:
        with _vez:
            d = pedir(IMAGENS + quote(caminho) + ".webp", 1_000_000)
        if d[:4] != b"RIFF" or d[8:12] != b"WEBP":
            raise ValueError("not a picture")
    except (OSError, ValueError):
        _falhou[caminho] = time.time()
        return None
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
        return d if isinstance(d["itens"], dict) and d["divine"] > 0 else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def procurar_precos(liga=""):
    """Prices in Exalted for the requested league or, without one, the current league."""
    ligas = json.loads(pedir(PRECOS, 1_000_000))
    atuais = [x["Value"] for x in ligas if x["IsCurrent"]]
    outras = [x["Value"] for x in ligas if x["Value"] in ("Standard", "Hardcore")]
    escolhida = liga if liga in atuais + outras else next((x for x in atuais if not x.startswith("HC ")), "Standard")
    itens = json.loads(pedir(f"{PRECOS}/{quote(escolhida)}/Items", 12_000_000))
    d = {"liga": escolhida, "ligas": atuais + outras, "quando": time.time(),
         "divine": float(next(x["DivinePrice"] for x in ligas if x["Value"] == escolhida)),
         "itens": {str(x["Name"] or x["Text"]): float(x["CurrentPrice"]) for x in itens if x.get("CurrentPrice")}}
    if not d["itens"] or d["divine"] <= 0:
        raise ValueError("empty price list")
    n.gravar(F_PRECOS, json.dumps(d, ensure_ascii=False))
    return d
