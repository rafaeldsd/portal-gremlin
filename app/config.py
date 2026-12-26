"""Folders, port and constants shared by the rest of the app."""
import os
import re
import time
import traceback
import winreg
from pathlib import Path

VERSAO = "0.9.0"
AQUI = Path(__file__).resolve().parent


def pasta_windows(chave, nome):
    """Documents or Downloads, even when OneDrive or the player moved them."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, chave)[0]))
    except OSError:
        return Path.home() / nome


# player data never lives in the code folder, which is the one that goes to GitHub
PESSOAL = next((p for x in ("personal", "pessoal") if (p := AQUI.parent / x).is_dir()), AQUI.parent / "personal")  # anyone who creates this folder next to app/ keeps the data there instead of in the Windows folder
PASTA = Path(os.environ.get("GREMLIN_DATA") or (PESSOAL if PESSOAL.is_dir() else Path(os.environ["LOCALAPPDATA"]) / "Portal Gremlin")).resolve()
PASTA.mkdir(parents=True, exist_ok=True)
PORTA = int(os.environ.get("GREMLIN_PORT") or 8717)
DOCUMENTOS = pasta_windows("Personal", "Documents")
TRANSFERENCIAS = Path(os.environ.get("GREMLIN_DOWNLOADS") or pasta_windows("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"))
BUILDS = Path(os.environ.get("GREMLIN_BUILDS") or DOCUMENTOS / "My Games/Path of Exile 2/BuildPlanner")
POB = Path(os.environ.get("GREMLIN_POB") or DOCUMENTOS / "Path of Building (PoE2)/Builds")
F = {"equipado": PASTA / "inventario.txt", "loot": PASTA / "loot.txt", "materiais": PASTA / "materiais.txt",
     "stash": PASTA / "stash.txt", "loja": PASTA / "loja.txt"}
CODIGO = str(max(f.stat().st_mtime_ns for f in (*AQUI.iterdir(), *AQUI.glob("*/*.json")) if f.suffix in (".py", ".json", ".html")))
# sites a guide can be opened from; the app only opens the page, the player does the download
SITES = {"maxroll.gg": "maxroll", "mobalytics.gg": "mobalytics", "poe.ninja": "ninja", "pobb.in": "pob", "poe2db.tw": "pob",
         "pathofexile.com": "ggg", "pathofexile2.com": "ggg"}
ARTE = {f"/art/{f.name}": f for f in (AQUI / "art").glob("*.webp")}  # only these files can be requested
MODOS = ["loot", "loja", "equipado"]  # orbs, runes and gems are recognised in any mode; in the shop they don't count, as they aren't the player's yet
NOME_MODO = {"loot": "Avaliar o que apanho", "loja": "Ver se compro", "equipado": "Registar o que visto"}
TECLAS = {"": 0, "Mouse 3": 0x04, "Mouse 4": 0x05, "Mouse 5": 0x06, "F6": 0x75, "F7": 0x76}
# not F8 (the game's screenshot) nor F9 (/exit, which throws you out, in price checkers such as Exiled Exchange 2 and Sidekick)
# kinds of on-screen message that can be turned off one by one
AVISOS = ("ponto", "zona", "bonus", "boss", "mortes", "skill", "stash", "cidade")
# "How much have you played?": only changes the amount of help; the app's advice is the same for everyone
AJUDA = {"novo": {"explicar": True, "so_agora": True, "curtos": False, "bosses": "todos", "avisos": dict.fromkeys(AVISOS, True)},
         "joguei": {"explicar": False, "so_agora": False, "curtos": True, "bosses": "principais", "avisos": dict.fromkeys(AVISOS, True)},
         "experiente": {"explicar": False, "so_agora": False, "curtos": True, "bosses": "nenhum", "avisos": {k: k == "bonus" for k in AVISOS}}}
BOSSES = ("todos", "principais", "nenhum")
LEMBRETE = ("sempre", "breve", "nunca")  # the card that stays in view while in the zone
LUGAR = ("esquerda", "direita", "cima", "baixo")
DURACAO = {"curta": .6, "normal": 1, "longa": 1.6}
CORES = {"EQUIPAR": "#7fd18b", "COMPRAR": "#7fd18b", "NÃO COMPRAR": "#e0776a", "GUARDAR": "#7db4e6", "TALVEZ": "#e6c36a", "USAR POR AGORA": "#7fd18b", "VER PREÇO": "#e59a5e", "SALVAGE": "#e39a5b",
         "DISENCHANT": "#b79be8", "VENDER": "#c9c2b4", "IDENTIFICAR": "#e6c36a"}


def registar_erro(texto=None):
    """Never raises: a full disk must not stop the loops. Players paste this file in public issues, so names are hidden."""
    s, casa = texto or traceback.format_exc(), str(Path.home())
    for x in (casa.replace("\\", "\\\\"), casa, casa.replace("\\", "/")):
        s = s.replace(x, "~")
    s = re.sub(r"personagem-[\w-]+", "personagem-<character>", s)
    f = PASTA / "errors.log"
    try:
        grande = f.exists() and f.stat().st_size > 500_000  # a repeating error must not fill the disk
        with open(f, "w" if grande else "a", encoding="utf-8") as h:
            h.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + s + "\n")
    except OSError:
        pass
