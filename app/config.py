"""Pastas, porta e constantes que o resto da aplicação partilha."""
import os
import time
import traceback
import winreg
from pathlib import Path

VERSAO = "0.9.0"
AQUI = Path(__file__).resolve().parent


def pasta_windows(chave, nome):
    """Documentos ou Transferências, mesmo quando o OneDrive ou a pessoa as mudou de sítio."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, chave)[0]))
    except OSError:
        return Path.home() / nome


# os dados de quem joga nunca ficam na pasta do código, que é a que vai para o GitHub
PESSOAL = AQUI.parent / "pessoal"  # quem criar esta pasta ao lado da app/ guarda os dados aí, e não na pasta do Windows
PASTA = Path(os.environ.get("GREMLIN_PASTA") or (PESSOAL if PESSOAL.is_dir() else Path(os.environ["LOCALAPPDATA"]) / "Portal Gremlin")).resolve()
PASTA.mkdir(parents=True, exist_ok=True)
PORTA = int(os.environ.get("GREMLIN_PORTA") or 8717)
DOCUMENTOS = pasta_windows("Personal", "Documents")
TRANSFERENCIAS = Path(os.environ.get("GREMLIN_TRANSFERENCIAS") or pasta_windows("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads"))
BUILDS = Path(os.environ.get("GREMLIN_BUILDS") or DOCUMENTOS / "My Games/Path of Exile 2/BuildPlanner")
POB = Path(os.environ.get("GREMLIN_POB") or DOCUMENTOS / "Path of Building (PoE2)/Builds")
F = {"equipado": PASTA / "inventario.txt", "loot": PASTA / "loot.txt", "materiais": PASTA / "materiais.txt",
     "stash": PASTA / "stash.txt", "loja": PASTA / "loja.txt"}
CODIGO = str(max(f.stat().st_mtime_ns for f in (*AQUI.iterdir(), *AQUI.glob("*/*.json")) if f.suffix in (".py", ".json", ".html")))
# sites de onde se pode abrir um guia; a aplicação só abre a página, quem descarrega é a pessoa
SITES = {"maxroll.gg": "maxroll", "mobalytics.gg": "mobalytics", "poe.ninja": "ninja", "pobb.in": "pob", "poe2db.tw": "pob",
         "pathofexile.com": "ggg", "pathofexile2.com": "ggg"}
ARTE = {f"/arte/{f.name}": f for f in (AQUI / "arte").glob("*.webp")}  # só estes ficheiros podem ser pedidos
MODOS = ["loot", "loja", "equipado"]  # orbs, runas e gems reconhecem-se sozinhas em qualquer um; na loja não contam, ainda não são da pessoa
NOME_MODO = {"loot": "Avaliar o que apanho", "loja": "Ver se compro", "equipado": "Registar o que visto"}
TECLAS = {"": 0, "Mouse 3": 0x04, "Mouse 4": 0x05, "Mouse 5": 0x06, "F6": 0x75, "F7": 0x76, "F8": 0x77}
# tipos de aviso por cima do jogo que se podem desligar um a um
AVISOS = ("ponto", "zona", "bonus", "boss", "mortes", "skill", "stash", "cidade")
# "Quanto já jogaste?": só muda a quantidade de ajuda; o que a aplicação aconselha é igual para todos
AJUDA = {"novo": {"explicar": True, "so_agora": True, "curtos": False, "bosses": "todos", "avisos": dict.fromkeys(AVISOS, True)},
         "joguei": {"explicar": False, "so_agora": False, "curtos": True, "bosses": "principais", "avisos": dict.fromkeys(AVISOS, True)},
         "experiente": {"explicar": False, "so_agora": False, "curtos": True, "bosses": "nenhum", "avisos": {k: k == "bonus" for k in AVISOS}}}
BOSSES = ("todos", "principais", "nenhum")
LEMBRETE = ("sempre", "breve", "nunca")  # o cartão que fica à vista enquanto se está na zona
LUGAR = ("esquerda", "direita", "cima", "baixo")
DURACAO = {"curta": .6, "normal": 1, "longa": 1.6}
CORES = {"EQUIPAR": "#7fd18b", "COMPRAR": "#7fd18b", "NÃO COMPRAR": "#e0776a", "GUARDAR": "#7db4e6", "TALVEZ": "#e6c36a", "USAR POR AGORA": "#7fd18b", "VER PREÇO": "#e59a5e", "SALVAGE": "#e39a5b",
         "DISENCHANT": "#b79be8", "VENDER": "#c9c2b4", "IDENTIFICAR": "#e6c36a"}


def registar_erro():
    f = PASTA / "erros.log"
    grande = f.exists() and f.stat().st_size > 500_000  # um erro que se repita não pode encher o disco
    with open(f, "w" if grande else "a", encoding="utf-8") as h:
        h.write(time.strftime("%Y-%m-%d %H:%M:%S\n") + traceback.format_exc() + "\n")
