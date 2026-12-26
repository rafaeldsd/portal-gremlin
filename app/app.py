"""Portal Gremlin: a local window that follows the game.

GGG rules this file must respect (pathofexile.com/developer/docs#policy):
one manual click = one single action in the game (copy the item), always the same, and one clipboard read
per click. No timers that send keys, and no memory reading.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from types import SimpleNamespace
from pathlib import Path
from urllib.parse import quote, urlsplit


def falha_no_arranque(tipo, erro, rasto):
    """Anything that fails while loading: pythonw has no console, so without this a double click does nothing."""
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, f"Could not start / Não consegui abrir:\n\n{tipo.__name__}: {erro}", "Portal Gremlin", 0x10)


if __name__ == "__main__":
    sys.excepthook = falha_no_arranque

import core as n
import network
from config import (AJUDA, AVISOS, BOSSES, DURACAO, LEMBRETE, LUGAR, AQUI, BUILDS, CODIGO, CORES, F, MODOS, NOME_MODO, PASTA, POB, PORTA, SITES, TECLAS, TRANSFERENCIAS,
                    VERSAO, registar_erro)
from core import tr
from overlay import avisos
from server import CHAVE, servidor
from update import FICHEIROS, numero
from windows import a_copiar, a_usar_modificadores, achar_log, copiar_item, jogo_a_frente, k32, ler_clipboard, premida, so_eu, u32

PRECOS_VALEM = 48 * 3600  # older prices could tell the player to throw away something that went up


class App:
    def __init__(self):
        self.lock = threading.RLock()
        self.versao, self.nova = 0, threading.Condition()
        self.avisos = queue.Queue()
        self.historico = deque(maxlen=8)  # to read calmly what went by in the middle of a fight
        self.clientes, self.sem_clientes_desde = 0, None
        self.sair = False
        self.cartao, self.cartao_desde, self.cartao_versao = None, 0, -1  # the reminder on top of the game
        self.escondido, self.demo_ate = False, 0
        self.janela_jogo = None
        self.procura, self.recusados, self.builds_vistas = None, set(), None  # waiting for the .build file the player went to get
        self.a_atualizar = self.falhou_atualizar = False
        self.precos, self.a_ver_precos, self.falhou_precos = network.ler_precos(), False, 0
        self.falhas_precos = 0
        self.carregar_jogo()
        self.f_cfg = PASTA / "config.json"
        self.cfg = {"apanhar": "Mouse 5", "mudar": "Mouse 4", "ativo": True, "modo": "loot", "personagens": {}, "build": "", "lingua": "", "pob": {"visto": 0, "msg": ""},
                    "atualizar": True, "procurou": 0, "versao_nova": "", "precos": True, "imagens": True, "liga": "",
                    "principal": "", "dono": "", "builds": {},  # who owns the files in the main folder, who played last, and each character's build
                    "ajuda": "", "explicar": True, "so_agora": False, "curtos": False, "bosses": "todos", "duracao": "normal", "perigos": n.PERIGOS, "lembrete": "sempre", "lugar": "esquerda", "esconder": "F7", "avisos": dict.fromkeys(AVISOS, True)}
        ja_usava = self.f_cfg.exists()
        self.repor_cfg()
        self.copiar_dados()
        self.ler_json(self.f_cfg, self.cfg)
        for k, nova in (("apanhar", "F6"), ("mudar", "F7"), ("esconder", "F7")):  # saved by earlier versions, see TECLAS
            if self.cfg[k] in ("F8", "F9"):
                self.cfg[k] = nova
        if self.cfg["esconder"] in (self.cfg["apanhar"], self.cfg["mudar"]):  # one key, one thing
            self.cfg["esconder"] = ""
        self.cfg["pob"] = {"visto": 0, "msg": ""} | self.cfg["pob"]  # a hand-edited file can have the right keys with the wrong contents
        self.cfg["personagens"] = {k: v for k, v in self.cfg["personagens"].items() if isinstance(v, dict)}
        self.cfg["builds"] = {k: v for k, v in self.cfg["builds"].items() if isinstance(v, str)}
        self.cfg["avisos"] = {**AJUDA.get(self.cfg["ajuda"], AJUDA["novo"])["avisos"], **self.cfg["avisos"]}  # the kinds that didn't exist yet when it was saved
        if not self.cfg["lingua"]:  # earlier users had the app in Portuguese; everyone else gets the Windows language
            self.cfg["lingua"] = "pt" if ja_usava or k32.GetUserDefaultUILanguage() & 0x3ff == 0x16 else "en"
            if not ja_usava:
                self.cfg["modo"] = "equipado"  # newcomers start by showing what they are wearing
        if self.cfg["modo"] not in MODOS or self.cfg["modo"] == "loja":  # someone opening the app is no longer at the shop
            self.cfg["modo"] = "loot"
        self.carregar_lingua()
        n.falha_ao_gravar = lambda f: self.avisar(tr("Não consegui gravar {x}", x=f.name), [tr("Fecha o programa que o tem aberto, ou liberta espaço no disco, e repete.")], "#e0776a", 6)
        self.pasta, self.abertas, self.written = None, set(), ""
        self.bosses_vistos, self.classes_avisadas = set(), set()
        log = achar_log()
        if not log.is_file() and (saved := self.cfg.get("log")) and Path(saved).is_file():
            log = Path(saved)
        self.log = n.Log(log)
        self.retomar_log()
        self.log.ler()
        antigas = [x for x in self.cfg["personagens"] if x]
        if not self.cfg["principal"] and len(antigas) == 1:  # the files used to be shared by all characters: they stay with whoever was using them
            self.cfg["principal"] = self.cfg["dono"] = antigas[0]
        self.dono = self.cfg["dono"]
        self.acertar_personagem()
        if self.cfg["modo"] == "equipado" and self.listas["equipado"]:  # left on yesterday: the next pickup would replace the gear
            self.cfg["modo"] = "loot"
        if "bonus" in self.cfg:  # there used to be a single character
            self.cfg["personagens"].setdefault(self.log.nome, {"bonus": self.cfg.pop("bonus"), "passivas": self.cfg.pop("passivas", {})})
        self.lembrados = {b["id"] for b in self.bonus() if b["falhou"]}  # the ones already left behind are shown on Home
        self.rever_stash(False)
        self.resumo()

    @staticmethod
    def ler_json(f, alvo):
        if f.exists():
            try:
                alvo.update({k: v for k, v in dict(json.loads(f.read_text(encoding="utf-8-sig"))).items()
                             if k not in alvo or isinstance(v, type(alvo[k]))})
            except (ValueError, TypeError):
                posto = f.with_suffix(".estragado.json")  # an earlier spoiled one is kept too
                os.replace(f, f.with_suffix(f".estragado-{int(time.time())}.json") if posto.exists() else posto)

    # -- safety nets
    def repor_cfg(self):
        """A lost or spoiled config.json could give one character's files to another: bring back the last good copy."""
        def bom(f):
            try:
                return isinstance(json.loads(f.read_text(encoding="utf-8-sig")), dict)
            except (OSError, ValueError):
                return False
        if bom(self.f_cfg):
            return
        for f in sorted(PASTA.glob("backups/*/config.json"), reverse=True):
            if bom(f):
                if self.f_cfg.exists():
                    os.replace(self.f_cfg, self.f_cfg.with_suffix(".estragado.json"))
                shutil.copy2(f, self.f_cfg)
                return

    def copiar_dados(self):
        """Once a day, a copy of what would be hard to redo. The last 7 are kept, in backups/."""
        destino = PASTA / "backups" / time.strftime("%Y-%m-%d")
        if destino.exists():
            return
        try:
            for d in (PASTA, *PASTA.glob("personagem-*")):
                for nome in ("inventario.txt", "stash.txt", "materiais.txt", "skills.json", "config.json", "progress.json"):
                    try:
                        if (f := d / nome).is_file() and f.stat().st_size:
                            (para := destino / d.relative_to(PASTA)).mkdir(parents=True, exist_ok=True)
                            shutil.copy2(f, para / nome)
                    except OSError:
                        registar_erro()
            for velha in sorted((PASTA / "backups").glob("????-??-??"))[:-7]:
                shutil.rmtree(velha, ignore_errors=True)
        except OSError:
            registar_erro()

    def cabeca_log(self):
        """The log's first line: it only changes when the file was deleted and started again."""
        try:
            with open(self.log.f, "rb") as h:
                return h.readline(200).decode("utf-8", "replace")
        except OSError:
            return ""

    def retomar_log(self):
        """"base" is what came from logs that no longer exist; the current one is read on top of it."""
        self.prog = {"head": "", "base": {}, "state": {}}
        self.ler_json(PASTA / "progress.json", self.prog)
        cabeca = self.cabeca_log()
        if cabeca and cabeca != self.prog["head"]:
            self.prog.update(head=cabeca, base=self.prog["state"])
        try:
            self.log.repor(self.prog["base" if cabeca else "state"])  # no log to read: show what was last known
        except (ValueError, TypeError, AttributeError):
            registar_erro()

    def guardar_progresso(self):
        if (cabeca := self.cabeca_log()) and cabeca != self.prog["head"]:
            self.prog.update(head=cabeca, base=self.prog["state"])
        if self.log.nome and (estado := self.log.estado()) != self.prog["state"]:  # never swaps what is known for nothing
            self.prog["state"] = estado
            n.gravar(PASTA / "progress.json", json.dumps(self.prog, ensure_ascii=False))

    # -- game data
    def carregar_jogo(self):
        """The data that ships with the app or, if newer, the data update.py fetched."""
        d = {k: json.loads((AQUI / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in FICHEIROS.items() if k != "imagens"}
        versao = json.loads((AQUI / "game/version.json").read_text(encoding="utf-8"))["dados"]
        self.tab_trade = json.loads((AQUI / "game/trade.json").read_text(encoding="utf-8"))
        f = PASTA / "jogo.json"
        if f.exists():
            try:
                x = json.loads(f.read_text(encoding="utf-8"))
                if numero(x["dados"]) > numero(versao):
                    return self.montar_jogo({k: x[k] if k != "posicoes" else x.get(k, d[k]) for k in d}, x["dados"])  # it didn't include the positions before
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                registar_erro()
        self.montar_jogo(d, versao)

    def montar_jogo(self, d, versao):
        self.gems, self.nos, self.bases = n.ler_gems(d["gems"]), d["nos"], d["bases"]
        self.asc = {k: v for k, v in self.nos.items() if k.startswith("asc:")}
        self.mapa = {k: list(v) for k, v in d["ligacoes"].items()}
        self.posicoes = d["posicoes"]
        perto = [k for k in self.posicoes if not k.startswith("Ascendancy")]  # the ascendancy has its own drawing
        self.desenho = json.dumps({"nos": {k: [*self.posicoes[k][:3], self.nos.get(k, ""), self.posicoes[k][3]] for k in perto},
                                   "ligacoes": [[a, b] for a, v in d["ligacoes"].items() if not a.startswith("*") for b in v]}, ensure_ascii=False).encode()
        for k, v in d["ligacoes"].items():
            if not k.startswith("*"):
                for x in v:
                    self.mapa.setdefault(x, []).append(k)
        self.dados_versao = versao

    def atualizar(self, forcar=False):
        """Looks for new data in another process, at the lowest priority, so it takes no time from the game."""
        self.mudou()
        self.cfg["versao_nova"] = network.versao_nova() or self.cfg["versao_nova"]
        try:
            r = subprocess.run([sys.executable, str(AQUI / "update.py"), str(PASTA), self.dados_versao, *(["--force"] if forcar else [])], capture_output=True, timeout=600,
                               creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)
            self.falhou_atualizar = r.returncode != 0  # no internet, for example: keep the data we have
            if r.returncode not in (0, 2):  # 2: a version that had already failed
                registar_erro("update.py: " + r.stderr.decode("utf-8", "replace")[-2000:])
            with self.lock:
                if r.stdout.strip():
                    self.carregar_jogo()
                    self.carregar_build()
                    self.avisar(tr("Dados do jogo atualizados"), [tr("Versão {x}.", x=self.dados_versao)], CORES["EQUIPAR"], 6)
        except subprocess.TimeoutExpired:
            self.falhou_atualizar = True
        finally:
            with self.lock:
                self.cfg["procurou"] = int(time.time())
                self.a_atualizar = False  # before saving: a failed save must not leave it stuck
                self.guardar_cfg()
                self.mudou()

    # -- character
    def abrir_dados(self, nome):
        """This character's gear, loot, stash and skills. The main one uses the usual folder; the others have one each.

        Nothing is copied or moved when switching: an interruption can't mix or lose data."""
        pasta = PASTA if nome in ("", self.cfg["principal"]) else PASTA / ("personagem-" + re.sub(r"[^\w-]", "_", nome))
        if pasta == self.pasta:
            return
        pasta.mkdir(exist_ok=True)
        # read into locals first: if a file is busy, nothing changes and the next try starts over
        files = {k: pasta / F[k].name for k in ("equipado", "loot", "stash", "loja")} | {"materiais": PASTA / F["materiais"].name}
        sk = {"barra": {}, "tenho": {}, "gem": {}, "atr": {}, "atr_nos": -1, "upgraded": []}  # keys, what they already have, gem levels, attributes, and how many Attribute nodes were already counted
        self.ler_json(pasta / "skills.json", sk)
        for k in ("atr", "gem"):
            sk[k] = {x: v for x, v in sk[k].items() if isinstance(v, int)}
        velhos = self.dados["nomes_antigos"]  # names corrected from the build's page
        sk["tenho"] = {"|".join(velhos.get(x, x) for x in k.split("|")): v for k, v in sk["tenho"].items()}
        if pasta not in self.abertas:
            n.copia_anterior(files["loot"])  # loot is temporary: it starts empty, and a copy is kept
            n.gravar_lista(files["loja"], [])
            self.abertas.add(pasta)
        listas = {k: n.ler_lista(f) for k, f in files.items()}
        F.update(files)
        self.pasta, self.f_sk, self.sk, self.listas = pasta, pasta / "skills.json", sk, listas
        self.desfazer, self.stash_antes, self.cidade_dita = None, {}, []
        self.saiu = ""  # the last piece taken off, until the player deals with it

    def acertar_personagem(self):
        """If the log switched character, move to that character's data and build. Returns whether it switched from one to another."""
        nome = self.log.nome or self.dono
        if nome and not self.cfg["principal"]:
            self.cfg["principal"] = nome
        antes, mudou = self.dono, bool(self.dono and nome != self.dono)
        if mudou and self.f_build:
            self.cfg["builds"][antes] = self.f_build
        self.abrir_dados(nome)  # first: if it fails, the files are still the previous character's
        self.dono = self.cfg["dono"] = nome
        if mudou:
            self.cfg["build"] = self.cfg["builds"].get(nome) or self.build_da_classe()
            self.carregar_build()
        if nome != antes:
            self.guardar_cfg()
        return mudou

    def build_da_classe(self):
        """The newest build made for the character's class, or "" if none says so."""
        for f in self.lista_builds():
            try:
                if n.classe_base(n.ler_build(f, self.gems, self.nos, self.bases).get("classe") or "", self.asc) == n.classe_base(self.log.classe, self.asc):
                    return f.name
            except Exception:  # broken file: carregar_build() is the one that reports it
                continue
        return ""

    def trocou(self):
        self.lembrados = {b["id"] for b in self.bonus() if b["falhou"]}
        self.bosses_vistos = set()
        self.rever_stash(False)
        self.avisar(tr("A jogar com {x}", x=self.log.nome), [tr("Equipamento, loot, stash, skills e build são só desta personagem.")], "#7cc7b2", 7)

    def personagens(self):
        """The permanent bonuses each character already has, so nothing is left behind on any of them."""
        out = []
        for nome, l in [(self.log.nome, self.log), *((k, SimpleNamespace(zona="", **v)) for k, v in self.log.outras.items())]:
            if nome:
                b = n.bonus(self.dados, l, self.cfg["personagens"].get(nome, {}).get("bonus", {}))
                out.append({"nome": nome, "classe": l.classe, "nivel": l.nivel, "atual": nome == self.log.nome, "feitos": sum(x["feito"] for x in b), "total": len(b),
                            "asc": n.pontos_asc(l.passivas), "faltam": [f"{x['zona']}: {x['como']}" for x in b if x["falhou"]]})
        return out

    def meu(self, k):
        """What the player ticked by hand ("bonus" or "passivas") for the current character."""
        p = self.cfg["personagens"]
        if self.log.nome and "" in p and self.log.nome not in p:
            p[self.log.nome] = p.pop("")  # ticked before the game gave the name
        return p.setdefault(self.log.nome, {}).setdefault(k, {})

    # -- language
    def linguas(self):
        return {f.stem: json.loads(f.read_text(encoding="utf-8")).get("_nome", f.stem) for f in sorted((AQUI / "languages").glob("*.json"))} | {"pt": "Português"}

    def carregar_lingua(self):
        f = AQUI / "languages" / f"{self.cfg['lingua']}.json"
        n.usar_lingua(f if f.exists() else None)
        self.carregar_build()

    # -- build
    def lista_builds(self):
        return sorted(BUILDS.glob("*.build"), key=lambda f: -f.stat().st_mtime) if BUILDS.exists() else []

    def carregar_build(self):
        """The chosen build or, with no choice, the newest one that can be read."""
        ha = self.lista_builds()
        escolhida = next((x for x in ha if x.name == self.cfg["build"]), None)
        self.erro_build, self.f_build, self.data_build = "", "", ""
        for f in [escolhida] if escolhida else ha:
            try:  # the file comes from the internet: whatever happens, the app has to open
                self.usar_build(n.ler_build(f, self.gems, self.nos, self.bases))
                self.f_build, self.data_build = f.name, time.strftime("%Y-%m-%d", time.localtime(f.stat().st_mtime))
                return
            except Exception as e:
                self.f_build = self.f_build or f.name
                self.erro_build = self.erro_build or tr("Não consegui ler {f}: {e}", f=f.name, e=f"{type(e).__name__}: {e}")
        self.usar_build({"nome": "", "link": "", "passos": [], "fases": [], "slots": {}, "atributo": "Str", "asc": tr("ascendência"), "sumiram": 0})

    def read_advice(self):
        """The hand-written advice files, the player's own ones first. A broken one is left out and named."""
        out, broken = [], []
        for x in (x for d in (PASTA, AQUI) for x in sorted((d / "advice").glob("*.json"))):
            try:
                c = json.loads(x.read_text(encoding="utf-8-sig"))
                if not isinstance(c.get("builds"), list):
                    raise ValueError('"builds"')
                out.append(c | {"_file": x.name})
            except (OSError, ValueError, AttributeError) as e:
                broken.append(tr("Não consegui ler {f}: {e}", f=x.name, e=f"{type(e).__name__}: {e}"))
        self.advice_error = " ".join(broken)
        return out

    def usar_build(self, build):
        conselhos = self.read_advice()
        base = (AQUI / "data.json").read_text(encoding="utf-8")
        try:
            dados = n.juntar_dados(base, build, self.gems, conselhos)
        except Exception:  # one of the advice files, not the build: keep the good ones and name the bad one
            boas, dados = [], n.juntar_dados(base, build, self.gems, [])
            for c in conselhos:
                try:
                    dados, boas = n.juntar_dados(base, build, self.gems, boas + [c]), boas + [c]
                except Exception as e:
                    self.advice_error += " " + tr("Não consegui ler {f}: {e}", f=c["_file"], e=f"{type(e).__name__}: {e}")
        json.dumps({k: v for k, v in build.items() if k not in ("armas", "aceitam", "escudos")})  # if something can't be shown, fail here and not in the window
        self.build, self.dados, self.visto_no = build, dados, None
        self.no_nivel()

    def no_nivel(self):
        """Fits the build to the level: weapons, gear, mod values and node order change along the guide."""
        nv, classe = (self.log.nivel, self.log.classe) if hasattr(self, "log") else (1, "")
        if self.visto_no != (nv, classe):
            self.build.update(n.no_nivel(self.build, nv, self.gems[1]))
            self.passos = n.passos_no_nivel(self.build, nv, self.mapa, classe)
            n.PESOS.clear()
            n.PESOS.update(self.build["pesos"])
            self.visto_no = (nv, classe)
        return self.build

    def importar_build(self, nome, conteudo):
        """Saves a .build file in the game's folder and starts using it. Returns the error, or ""."""
        if len(conteudo) > n.MAX_BUILD:
            return tr("ficheiro demasiado grande")
        BUILDS.mkdir(parents=True, exist_ok=True)
        tmp = PASTA / "importar.tmp"
        tmp.write_bytes(conteudo)
        try:
            n.ler_build(tmp, self.gems, self.nos, self.bases)
        except Exception as e:
            return str(e) if isinstance(e, n.BuildInvalida) else tr("não é uma build do Path of Exile 2")
        finally:
            tmp.unlink(missing_ok=True)
        igual = next((f for f in self.lista_builds() if f.stat().st_size == len(conteudo) and f.read_bytes() == conteudo), None)
        if not igual:
            base = re.sub(r"[^\w ()-]", "_", re.sub(r"\.build$", "", nome, flags=re.I)).strip()[:80] or "build"
            if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", base):  # names Windows reserves
                base = "build " + base
            livres = (BUILDS / f"{base}{x}.build" for x in ("", *(f" ({i})" for i in range(2, 1000))))
            igual = next(f for f in livres if not f.exists())  # never overwrites a build that is already there
            igual.write_bytes(conteudo)
        self.cfg["build"], self.procura = igual.name, None
        self.builds_vistas = self.assinatura_builds()
        self.carregar_build()
        self.guardar_cfg()
        self.avisar(tr("Build pronta: {x}", x=self.build["nome"] or igual.stem), [], CORES["EQUIPAR"], 6)
        self.resumo()
        self.mudou()
        return ""

    def assinatura_builds(self):
        return {(f.name, f.stat().st_mtime_ns) for f in self.lista_builds()}

    def ver_builds(self):
        """A new build in the game's folder shows up on its own; Downloads is only searched after the player opens a guide here."""
        agora = self.assinatura_builds()
        if self.builds_vistas is not None and agora != self.builds_vistas:
            novos = {x[0] for x in agora - self.builds_vistas}
            self.builds_vistas = agora
            if self.procura and novos:
                self.cfg["build"], self.procura = max(novos, key=lambda x: (BUILDS / x).stat().st_mtime), None
                self.guardar_cfg()
            self.carregar_build()
            self.mudou()
        self.builds_vistas = agora
        if self.procura:
            if time.time() - self.procura["desde"] > 1800:
                self.procura = None
                return self.mudou()
            for f in TRANSFERENCIAS.glob("*.build"):
                st = f.stat()
                if st.st_mtime > self.procura["desde"] and (f.name, st.st_mtime_ns) not in self.recusados and st.st_size <= n.MAX_BUILD:
                    if not self.importar_build(f.name, f.read_bytes()):
                        return
                    self.recusados.add((f.name, st.st_mtime_ns))

    def gem(self, nome):
        """(minimum Uncut level, character level needed to use it)"""
        g = self.dados["gem_min"].get(nome) or max(self.gems[1].get(nome, {}).get("nivel", 1), 1)
        return g, self.dados["gem_nivel"][g - 1]

    def support(self, nome):
        """(attribute it asks for, Uncut Support Gem level)"""
        g = self.gems[1].get(nome)
        return (max(zip(g["pede"], n.ATR))[1] if g and any(g["pede"]) else "", g["nivel"] if g else 0)

    # -- helpers
    def mudou(self):
        with self.nova:
            self.versao += 1
            self.nova.notify_all()

    def guardar_cfg(self):
        n.gravar(self.f_cfg, json.dumps(self.cfg, ensure_ascii=False, indent=1))

    def guardar_skills(self):
        self.pasta.mkdir(exist_ok=True)
        n.gravar(self.f_sk, json.dumps(self.sk, ensure_ascii=False, indent=1))

    def gravar_lista(self, k):
        self.pasta.mkdir(exist_ok=True)
        n.gravar_lista(F[k], self.listas[k])

    def avisar(self, titulo, linhas=(), cor="#e39a5b", segundos=4, tipo=None, no_lembrete=False):
        """tipo = one of AVISOS, for messages the player can turn off or shorten; the others answer something they did.

        no_lembrete = already on the card that stays in view: only shown here if the player turned that card off."""
        if tipo:
            self.historico.appendleft([time.strftime("%H:%M"), titulo, " ".join(linhas)])
            if not self.cfg["avisos"].get(tipo, True) or no_lembrete and self.cfg["lembrete"] != "nunca":
                return
            linhas = list(linhas)[:1] if self.cfg["curtos"] else linhas
            segundos = max(6.1, segundos * DURACAO.get(self.cfg["duracao"], 1))  # up to 6 s it would jump ahead of the others
        elif segundos <= 6:  # an answer to a click: long enough to read, and still ahead of the others
            segundos = min(6, max(4, segundos * DURACAO.get(self.cfg["duracao"], 1)))
        # nobody reads more than this mid-fight; the full text is in the window
        self.avisos.put((n.corta(titulo, 70), [n.corta(x, 200) for x in linhas][:3], cor, segundos))

    def linhas_da_zona(self):
        """What matters in this zone, in short sentences: [mark, text]. Empty mark = continues the line above."""
        quer, curtos, out, arv = self.cfg["avisos"], self.cfg["curtos"], [], self.arvore()
        ja_passou = self.log.ato < self.log.ato_max  # they came back: the path and the main bosses are already done
        if quer["ponto"] and arv["livres"] and arv["proximos"] and not self.outra_classe():
            out.append(["ponto", tr("Pontos por gastar: {n}. Próximo: {x}", n=arv["livres"], x=arv["proximos"][0]["nome"])])
        zonas = {n._z(k): v for k, v in self.dados["dicas_zonas"].items()}
        if quer["zona"] and not ja_passou and (dica := zonas.get(n._z(re.sub(r" \(Past\)$", "", self.log.zona)))):
            out += [["ir" if k == 0 else "", x] for k, x in enumerate(dica[:1 if curtos else 2])]
        elif quer["zona"] and not ja_passou and self.sem_dicas() and not self.log.na_cidade():
            out.append(["ir", tr("Ainda não tenho dicas de zonas nem de bosses para este ato.")])
        bonus = self.bonus()
        bosses = [b for b in self.bosses_aqui() if quer["boss"]] if not ja_passou else []
        for b in bonus:
            if b["aqui"] and not b["feito"] and quer["bonus"]:
                out.append(["bonus", n.corta(f"{b['da']}: {b['como']}", 200)])
                if b.get("onde") and not curtos:
                    out.append(["", n.corta(b["onde"].split(". ")[0].rstrip("."), 95)])
        res = self.resist()
        baixas = [f"{tr(k)} {v}%" for k, v in res.items() if v < 75]
        if self.log.mapas and baixas and self.listas["equipado"]:
            out.append(["risco", tr("Em mapas o objetivo é 75%: {x}.", x=", ".join(baixas))])
        for b in bosses:
            if any(x["feito"] and (x.get("boss") == b["nome"] or b["nome"] in x["como"]) for x in bonus):
                continue  # its reward is already ticked: it's dead
            out.append(["boss", b["nome"] + (f" ({tr('opcional')})" if b.get("opcional") else "")])
            out += [["", x] for x in self.dados["dicas_bosses"].get(b["nome"], [n.corta(b["como"], 95)])[:1 if curtos else 2]]
            fraco = [k for k, v in res.items() if tr(k).lower() in b["dano"].lower() and v < (75 if self.log.mapas else 30) and (res[k] or self.log.ato_max > 1)]
            if fraco and self.listas["equipado"]:
                out.append(["risco", tr("Faz dano de {x}.", x=", ".join(tr("{e} (tens {n}%)", e=tr(k).lower(), n=res[k]) for k in fraco))])
        return out

    def sem_dicas(self):
        """A campaign act with no boss tips written yet."""
        return not self.log.mapas and not any(b["ato"] == self.log.ato for b in self.dados["bosses"])

    def lembrete(self):
        """The small card that stays on top of the game: {"titulo", "cidade", "linhas"}, or None if there is nothing to say."""
        if self.cfg["lembrete"] == "nunca" or not self.log.zona:
            return None
        if not self.log.na_cidade():
            linhas = self.linhas_da_zona()
            return {"titulo": self.log.zona, "cidade": False, "linhas": linhas} if linhas else None
        ha = self.ver()["na_cidade"] if self.cfg["avisos"]["cidade"] else []
        cabem = 2 if self.cfg["curtos"] else 3
        linhas = [["fazer", n.corta(x[3], 110)] for x in ha[:cabem]]
        if len(ha) > cabem:
            linhas.append(["", tr("Mais {n} coisas a tratar: vê o Início", n=len(ha) - cabem)])
        return {"titulo": tr("Na cidade"), "cidade": True, "linhas": linhas} if linhas else None

    def ver_cartao(self):
        """Rebuilds the reminder when something changed. If its content is the same, it doesn't show up again."""
        if self.cartao_versao != self.versao:
            self.cartao_versao, novo = self.versao, self.lembrete()
            if novo != self.cartao:
                if not (novo and self.cartao and novo["titulo"] == self.cartao["titulo"]):
                    self.escondido = False  # new zone: show it again
                self.cartao, self.cartao_desde = novo, time.time()

    def equipados(self):
        return [n.ler_item(t) for t in self.listas["equipado"]]

    def bonus(self):
        return n.bonus(self.dados, self.log, self.meu("bonus"))

    def resist(self):
        return n.resistencias(self.equipados(), self.bonus(), self.log.ato_max, self.log.mapas)

    def avaliar(self, t, eq=None, res=None):
        i = self.item(t)
        if i["material"]:
            return i, "GUARDAR", [self.uso(i["nome"]) or tr("Material. Já o contei.")]
        eq = eq or self.equipados()
        return i, *self.destino(*self.branca(i, eq, *self.com_preco(i, *n.avaliar(i, eq, self.log.nivel, res or self.resist(), self.no_nivel(), self.uso_atual()))))

    def avaliar_loja(self, t, eq=None, res=None):
        i = self.item(t)
        if i["material"]:
            return i, "TALVEZ", [x for x in (self.uso(i["nome"]), tr("Não o contei nos materiais: ainda não é teu.")) if x]
        eq = eq or self.equipados()
        v, r = n.avaliar_loja(i, eq, self.log.nivel, res or self.resist(), self.no_nivel(), self.uso_atual())
        return i, *self.branca(i, eq, v, r)

    def branca(self, i, eq, v, r):
        """A white weapon with a better base isn't junk if there is something to improve it with. Same answer in shop, loot and stash."""
        if v not in (*n.LIXO, "NÃO COMPRAR") or not self.branca_serve(i, eq):
            return v, r
        fora = n.descartar(i)[1]
        return "TALVEZ", [x for x in r if x not in fora] + [tr("Agora bate menos do que a tua, mas a base é melhor. É uma aposta: só compensa se a tua Orb of Transmutation lhe der dano.")]

    def disputar(self, res, *grupos):
        """One winner per slot: of the items better than what is worn, only the best one says equip or buy."""
        serve, melhor, usados = ("EQUIPAR", "USAR POR AGORA", "COMPRAR"), {}, [n.ler_item(t)["slot"] for t in self.listas["equipado"]]
        valor = lambda x: (x[2] != "USAR POR AGORA", n.pontos(x[1], res))
        for x in sorted((x for g in grupos for x in g if x[2] in serve), key=valor, reverse=True):
            fica = melhor.setdefault(x[1]["slot"], [])
            if x[0] not in [m[0] for m in fica] and len(fica) < max(1, n.LUGARES.get(x[1]["slot"], 1) - usados.count(x[1]["slot"])):  # two rings still missing: both are useful
                fica.append(list(x))
        for x in (x for g in grupos for x in g if x[2] in serve):
            if x[0] not in [m[0] for m in melhor[x[1]["slot"]]]:
                m = melhor[x[1]["slot"]][0]
                if x[1]["raridade"] == "Normal" and x[2] != "COMPRAR":  # white and already beaten: not worth a stash slot
                    x[2:] = [*n.descartar(x[1])]
                    x[3] = [tr("Melhor do que o teu, mas {x} é ainda melhor.", x=m[1]["nome"])] + x[3]
                    continue
                x[2:] = "TALVEZ" if x[2] == "COMPRAR" else "GUARDAR", [tr("Já tens melhor à espera, do tipo que a build pede: {x}.", x=m[1]["nome"]) if x[2] == "USAR POR AGORA" != m[2] else
                                                                      tr("Melhor do que o teu, mas {x} é ainda melhor.", x=m[1]["nome"])] + x[3]

    def avaliadas(self, eq=None, res=None):
        """Loot, stash and shop, newest to oldest: [[text, item, verdict, reasons]]."""
        eq, res = eq or self.equipados(), res or self.resist()
        loot = [[t, *self.avaliar(t, eq, res)] for t in reversed(self.listas["loot"])]
        stash = [list(x) for x in self.ver_stash()]
        loja = [[t, *self.avaliar_loja(t, eq, res)] for t in reversed(self.listas["loja"])]
        self.disputar(res, loot, stash)
        # what the player owns counts against the shop, but the shop doesn't affect what they own
        self.disputar(res, [list(x) for x in loot + stash], loja)
        return loot, stash, loja

    def outro_anel(self):
        """The ring that stayed when one was replaced: if the player took off that one in the game, they can swap them."""
        aneis = [t for t in self.listas["equipado"] if n.ler_item(t)["slot"] == "Anel"]
        return aneis[0] if self.saiu and n.ler_item(self.saiu)["slot"] == "Anel" and len(aneis) == 2 else ""

    def branca_serve(self, i, eq):
        """A white weapon with a better base than the current one, when there is something to improve it with."""
        def dps(x):  # on a blue item the base is in the middle of the name
            b = self.bases.get(max((b for b in self.bases if b in (x["base"] or x["nome"])), key=len, default=""), [])
            return (b[1] + b[2]) * b[3] if len(b) >= 4 else 0
        minha = next((e for e in eq if e["slot"] == "Arma" and e["classe"] == i["classe"]), None)
        return bool(minha and i["raridade"] == "Normal" and i["nivel"] <= self.log.nivel and not i["falta_atributo"] and dps(i) > dps(minha) > 0
                    and self.tem_transmutation())

    def tem_transmutation(self):
        return any(m["nome"] == "Orb of Transmutation" for m in n.contar_materiais(self.listas["materiais"]))

    # -- prices
    def preco(self, i):
        """What other players ask, in Exalted; None if there is no price. Only uniques and materials have a fixed price."""
        if not self.cfg["precos"] or i["raridade"] != "Unique" and not i["material"] or i["por_identificar"]:
            return None
        return self.tabela_precos().get(i["nome"])

    def precos_velhos(self):
        return bool(self.precos) and time.time() - self.precos.get("quando", 0) > PRECOS_VALEM

    def tabela_precos(self):
        return {} if self.precos_velhos() else self.precos.get("itens", {})

    def moedas(self, x):
        if x >= self.precos["divine"]:
            return f"{x / self.precos['divine']:.1f} Divine Orb"
        return f"{max(x, .1):.1f} Exalted Orb" if x < 1 else f"{x:.0f} Exalted Orb"

    def com_preco(self, i, v, r):
        """Gives the price of uniques, whatever the verdict, and replaces "check the price" with it."""
        x, frase = self.preco(i), n.unico()
        if x is None or i["raridade"] != "Unique":
            return v, r
        if frase not in r:
            return v, r + ([tr("Os outros jogadores pedem cerca de {x} por um igual.", x=self.moedas(x))] if x > 1 else [])
        r = [y for y in r if y != frase]
        if x <= 1:  # it's the minimum price: many for sale and hardly anyone buys them
            return "TALVEZ", r + [tr("Único que vale pouco: os outros jogadores pedem cerca de {x}. Se precisares do espaço, podes desfazer-te dele.", x=self.moedas(x))]
        if i["corrompido"]:
            r = r + [tr("Está corrompido: os mods dele mudam muito o preço.")]
        return v, r + [tr("Único que dá para vender a outros jogadores: pedem cerca de {x}.", x=self.moedas(x))]

    def destino(self, v, r):
        """For beginners: where to do what the verdict says."""
        vestir = tr("Para o vestir: abre o inventário (tecla I, se não a mudaste), clica nele e depois no lugar dele.")
        onde = {"VENDER": tr("Vende-o a qualquer vendedor da cidade."), "DISENCHANT": tr("Na cidade, fala com um vendedor e escolhe Disenchant."),
                "SALVAGE": tr("Na cidade, leva-o ao Salvage Bench.") + " " + tr("Ainda não o tens? Guarda-o até devolveres as ferramentas ao Renly."),
                "EQUIPAR": vestir, "USAR POR AGORA": vestir}
        return v, r + ([onde[v]] if self.cfg["explicar"] and v in onde else [])

    def trade(self, i):
        """The search that shows this item's price: the item itself if unique, or items with similar mods."""
        if i["por_identificar"] or i["material"] or i["raridade"] == "Unique" and not i["base"] or i["raridade"] == "Normal" and not n.topo(i):
            return ""
        return self.no_trade({"type": i["base"], "name": i["nome"]} if i["raridade"] == "Unique" else n.parecidos(i, n.filtros_trade(i, self.tab_trade)))

    def no_trade(self, q):
        """Address of the search on the official site. It only opens in the browser, on the player's click: GGG doesn't accept requests from programs."""
        if not q:
            return ""
        q = {"status": {"option": "available"}, **q}  # only what can be bought right now
        liga = self.precos.get("liga") or "Standard"
        return f"https://www.pathofexile.com/trade2/search/poe2/{quote(liga)}?q=" + quote(json.dumps({"query": q, "sort": {"price": "asc"}}))

    def procurar_precos(self):
        def corre():
            try:
                novos, falhou = network.procurar_precos(self.cfg["liga"]), 0
                self.falhas_precos = 0
            except Exception:  # no internet, or the format changed: keep the ones we have
                if not self.falhas_precos:  # offline must not fill errors.log
                    registar_erro()
                self.falhas_precos += 1
                novos, falhou = None, time.time()
            with self.lock:
                self.precos, self.falhou_precos, self.a_ver_precos = novos or self.precos, falhou, False
                self.rever_stash()
            self.mudou()
        self.a_ver_precos = True
        threading.Thread(target=corre, daemon=True).start()

    # -- pictures
    def imagem(self, i):
        """Name of an item's picture. On a blue item the base is in the middle of the name: "Runner's Padded Leggings of the Flatworm"."""
        return next((x for x in (i["nome"], i["base"]) if x in network.CAMINHOS), None) or self.imagem_em(i["base"] or i["nome"])

    def imagem_em(self, frase):
        """The longest item or skill name found in a sentence, or ""."""
        p = re.findall(r"[\w'’()-]+", frase)
        for tam in range(min(6, len(p)), 0, -1):
            for k in range(len(p) - tam + 1):
                x = " ".join(p[k:k + tam])
                if (achou := next((y for y in ("skill:" + x, x) if y in network.CAMINHOS), None)) and (tam > 1 or len(x) > 5):
                    return achou
        return ""

    def ver_stash(self):
        eq, res, uso = self.equipados(), self.resist(), self.uso_atual()
        self.no_nivel()
        return [(t, i := self.item(t), *self.destino(*self.branca(i, eq, *self.com_preco(i, *n.avaliar_stash(i, eq, self.log.nivel, res, self.build, uso))))) for t in self.listas["stash"]]

    def rever_stash(self, avisar=True):
        """Says when a stored item becomes useful, or stops making sense."""
        agora = {t: (v, i, r) for t, i, v, r in self.ver_stash()}
        for t, (v, i, r) in agora.items():
            if avisar and v not in n.GUARDAVEIS and self.stash_antes.get(t, v) != v:
                self.avisar(f"Stash: {tr(v)}  ·  {i['nome']}", r[:1], CORES[v], 8, "stash")
        self.stash_antes = {t: x[0] for t, x in agora.items()}

    def barra(self):
        """Skill on each key, for the current level."""
        out = []
        teclas = {b[0]: b[1] for b in self.dados["barra"]}
        for s in next((f["skills"] for f in self.fases() if f["atual"]), []):
            if "nota" not in s:  # the ones on their way out stay where the player has them
                out.append({"skill": s["nome"], "tecla": self.sk["barra"].get(s["nome"], teclas.get(s["nome"], "sem tecla")), "tenho": bool(self.sk["tenho"].get(s["nome"])), "pode": s["pode"]})
        return out

    def pede(self, skill, gem):
        """Attributes this skill's gem asks for at this level: {"Str": 41}."""
        return n.pede_gem(self.gems[1].get(skill), self.dados["gem_nivel"][min(max(gem, 1), 20) - 1])

    def precisa(self, skill):
        """Everything still needed to create a skill, with the Spirit and attributes that fall short."""
        g, spirit = self.gem(skill)[0], self.gems[1].get(skill, {}).get("spirit")
        frases = [tr("{s}: precisas de uma Uncut {tipo} Gem de nível {n}.", s=skill, tipo="Spirit" if self.tipo(skill) == "spirit" else "Skill", n=g)]
        if atr := tr(" e ").join(f"{v} {a}" for a, v in self.pede(skill, g).items()):
            frases.append(tr("Pede {atr}.", atr=atr))
        if self.cfg["explicar"]:
            frases.append(tr("Clica nela com o botão direito para a criar."))
        if spirit:
            frases.append(tr("Gasta {n} Spirit: vê se tens livre.", n=spirit))
        frases += [tr("Só tens {n} {a}.", n=self.sk["atr"][x["a"]], a=x["a"]) for x in self.falta_atr(skill, g)]
        return " ".join(frases)

    def falta_atr(self, skill, gem):
        """What is missing to use the gem; empty if it's enough or the player never gave the attribute."""
        atr = self.sk["atr"]
        return [{"a": a, "falta": v - atr[a], "t": tr("{skill}: a gem de nível {gem} pede {v} {a} e tens {tens}.", skill=skill, gem=gem, v=v, a=a, tens=atr[a])}
                for a, v in self.pede(skill, gem).items() if a in atr and atr[a] < v]

    # Skill rules. They all come from the build file: none of them knows a skill by name.
    def de_saida(self):
        """Skills and "skill|support" the build has dropped or drops within a few levels. Nothing is spent on them."""
        limite = min(self.log.nivel + n.MARGEM, 100)
        return {k for k, ate in n.ultimos(self.build["fases"]).items() if ate < limite}

    def da_build(self):
        """The current phase's skills that stay, with the supports that stay."""
        saem = self.de_saida()
        return [{**s, "supports": [x for x in s["supports"] if s["nome"] + "|" + x not in saem]}
                for f in self.fases() if f["atual"] for s in f["skills"] if s["nome"] not in saem and "nota" not in s]

    def tipo(self, skill):
        return self.gems[1].get(skill, {}).get("tipo", "skill")

    def criavel(self, skill):
        """False for those that come from the ascendancy, an item or the weapon: no gem creates them."""
        return skill not in self.gems[1] or self.gems[1][skill]["nivel"] > 0

    def a_subir(self):
        """Where gems are worth putting, in order: the build advice's order or, without it, the ones that last longest first."""
        fase, ate = [s["nome"] for s in self.da_build()], n.ultimos(self.build["fases"])
        if self.dados["subir"]:
            return [x for x in self.dados["subir"] if x in fase]
        serve = [x for x in fase if self.tipo(x) == "skill" and self.criavel(x) and "warcry" not in self.gems[1].get(x, {}).get("tags", [])]
        return sorted(serve, key=lambda x: -ate[x])[:5]

    def chegam(self):
        """Skills that join the build a few levels from now and could already be created: [(skill, level it joins at)]."""
        nv, tem = self.log.nivel, {s["nome"] for f in self.fases() if f["atual"] for s in f["skills"] if "nota" not in s}
        out = {}
        for f in self.fases():
            if nv < f["de"] <= nv + n.MARGEM:
                for s in f["skills"]:
                    if s["nome"] not in tem and s["pode"] and self.criavel(s["nome"]) \
                            and not self.sk["tenho"].get(s["nome"]) and s["nome"] not in self.de_saida():
                        out.setdefault(s["nome"], f["de"])
        return list(out.items())

    def reservar(self):
        """(gem saved for each new skill, gems left over of each kind). New skills choose first, and take the lowest that will do."""
        maximo, subir = sum(x <= self.log.nivel for x in self.dados["gem_nivel"]), self.a_subir()
        uncut = {"skill": [], "spirit": []}
        for m in n.contar_materiais(self.listas["materiais"]):
            if (x := re.match(r"Uncut (Skill|Spirit) Gem \(Level (\d+)\)", m["nome"])) and int(x[2]) <= maximo:
                uncut[x[1].lower()] += [int(x[2])] * m["total"]
        novas = [s["nome"] for s in self.da_build() if s["pode"] and not self.sk["tenho"].get(s["nome"]) and self.criavel(s["nome"])]
        reserva = {}
        for s in sorted(novas, key=lambda x: x not in subir) + [x for x, _ in self.chegam()]:
            if serve := sorted(x for x in uncut[self.tipo(s)] if x >= self.gem(s)[0]):
                reserva[s] = serve[0]
                uncut[self.tipo(s)].remove(serve[0])
        return reserva, uncut

    def tarefas_skills(self):
        """(what the player can do right now with what they have, what is waiting for an attribute).

        Only what the counted materials allow goes in. self.como says what changes once it is done."""
        tenho, atr = self.sk["tenho"], self.sk["atr"]
        if not self.build["fases"]:  # no build yet: nothing to tick
            self.como = {}
            return [], []
        custo = lambda x: self.gems[1].get(x, {}).get("spirit")
        self.como = {}
        if not any(tenho.values()):
            return [tr("No separador Skills, marca as skills e os supports que já tens.")], []
        fazer, espera = [], []

        def tarefa(frases, gasta=(), tenho=(), gem=()):
            fazer.append(" ".join(frases))
            self.como[fazer[-1]] = {"gasta": list(gasta), "tenho": dict(tenho), "gem": dict(gem)}
        fase = [s for s in self.da_build() if s["pode"]]
        reserva, uncut = self.reservar()
        ordem, nome_tipo = self.dados["ordem_skills"], {"skill": "Skill", "spirit": "Spirit"}
        sources = [b for b in self.bonus() if "Spirit" in b["da"]]
        has_spirit = any(b["feito"] for b in sources) or any(i["stats"].get("spirit") or i["runas"].get("spirit") or i["classe"] == "Sceptres" for i in self.equipados())
        for s in sorted((s["nome"] for s in fase if s["nome"] in reserva), key=lambda s: ordem.index(s) if s in ordem else -1):
            x, tipo = reserva[s], nome_tipo[self.tipo(s)]
            if falta := self.falta_atr(s, x):
                falta[0]["t"] += " " + tr("Guarda a Uncut de nível {n} para ela.", n=x)
                espera += falta
                continue
            if tipo == "Spirit" and not has_spirit and sources:
                fazer.append(tr("Guarda a Uncut Spirit Gem de nível {n} para {s}: ainda não te vejo Spirit nenhum. O primeiro ganha-se em {z}: {x}. Se já o fizeste, marca-o no separador Bónus.", n=x, s=s, z=sources[0]["zona"], x=sources[0]["como"]))
                continue
            frases = [tr("Cria {s} com a tua Uncut {tipo} Gem de nível {n}.", s=s, tipo=tipo, n=x)]
            if tipo == "Spirit":
                frases.append(tr("Precisa de {n} Spirit livre.", n=custo(s)) if custo(s) else tr("Precisa de Spirit livre."))
            tarefa(frases, [f"Uncut {tipo} Gem (Level {x})"], {s: True}, {s: x})
        spirit = [s["nome"] for s in fase if self.tipo(s["nome"]) == "spirit" and self.criavel(s["nome"])]
        for s in [s["nome"] for s in fase if tenho.get(s["nome"])]:
            espera += self.falta_atr(s, self.sk["gem"].get(s) or self.gem(s)[0])
        for s in self.a_subir() + spirit:
            g, tipo = self.sk["gem"].get(s, 0), self.tipo(s)
            sobe = sorted(x for x in uncut[tipo] if x > g) if tenho.get(s) and g and not self.falta_atr(s, g) else []
            if pode := [x for x in sobe if not self.falta_atr(s, x)]:
                uncut[tipo].remove(pode[-1])  # each gem is good for one skill only
                tarefa([tr("Sobe {s} de {a} para {b} com a tua Uncut {tipo} Gem de nível {b}.", s=s, a=g, b=pode[-1], tipo=nome_tipo[tipo])],
                       [f"Uncut {nome_tipo[tipo]} Gem (Level {pode[-1]})"], gem={s: pode[-1]})
            elif sobe:
                espera += self.falta_atr(s, sobe[0])
        fazer += [tr("Guarda a Uncut {tipo} Gem de nível {n} para {s}, que entra no nível {x}.", tipo=nome_tipo[self.tipo(s)], n=reserva[s], s=s, x=x)
                  for s, x in self.chegam() if s in reserva]
        self.tarefas_supports(fase, tarefa, espera)
        if not self.listas["materiais"]:
            fazer.append(tr("Conta os teus materiais: copia cada orb, runa e gem no jogo e digo-te o que podes criar e subir."))
        conta = [x["a"] for x in espera]  # first the attribute that blocks the most things: it's the one the tree advice points to
        return fazer, sorted(espera, key=lambda x: -conta.count(x["a"]))

    ORBS = {3: "Lesser Jeweller's Orb", 4: "Greater Jeweller's Orb", 5: "Perfect Jeweller's Orb"}

    def tarefas_supports(self, fase, tarefa, espera):
        tenho, atr, usa = self.sk["tenho"], self.sk["atr"], self.atr_usado()
        custo = lambda x: self.gems[1].get(x, {}).get("spirit")
        mats = {m["nome"]: m["total"] for m in n.contar_materiais(self.listas["materiais"])}
        precisa = {s["nome"]: s["supports"] for f in self.fases() if f["atual"] for s in f["skills"] if "nota" not in s}
        postos = {s["nome"]: [k.split("|")[1] for k, v in tenho.items() if v and k.startswith(s["nome"] + "|")] for s in fase}
        lugares = {s: max(2, len(x)) for s, x in postos.items()}  # a new gem has 2; more than that only if already in use
        faltam = [(x, s["nome"]) for s in fase if tenho.get(s["nome"]) for x in s["supports"] if not tenho.get(s["nome"] + "|" + x)]
        mudou = set()
        sobe = self.a_subir()  # the main skill first
        ordem = lambda s: sobe.index(s) if s in sobe else 99
        # an Uncut Support isn't spent on a lesser skill while the list above says to create a better one
        limite = min((ordem(s) for c in self.como.values() for s in c["tenho"]), default=99)
        for x, s in sorted(faltam, key=lambda p: (ordem(p[1]), self.support(p[0])[1] or 99)):
            a, nivel = self.support(x)
            # a skill that no longer asks for this support can give it up
            de = next((k.split("|")[0] for k, v in tenho.items() if v and k not in mudou and k.endswith("|" + x) and x not in precisa.get(k.split("|")[0], [])), None)
            gem = next((g for g in (f"Uncut Support Gem (Level {i})" for i in range(nivel, 21)) if mats.get(g)), None) if nivel else x if mats.get(x) else None
            if not de and (not gem or nivel and ordem(s) > limite):
                continue
            gasta, muda, frases = [] if de else [gem], {f"{s}|{x}": True}, []
            if len(postos[s]) >= lugares[s]:
                velho = next((y for y in postos[s] if y not in precisa.get(s, [])), None)
                orb = self.ORBS.get(lugares[s] + 1)
                if velho:
                    frases, muda[f"{s}|{velho}"] = [tr("Tira {y} para lhe dar lugar.", y=velho)], False
                elif mats.get(orb):
                    gasta.append(orb)
                    frases = [tr("Abre primeiro o lugar com a tua {y}.", y=orb)]
                else:
                    continue
            livra = self.support(velho)[0] if len(muda) > 1 else ""
            conta = usa.get(a, 0) + 5 * (1 - (livra == a) - bool(de))  # moving a support to another skill doesn't change the total
            if a in atr and conta > atr[a] and not de:
                espera.append({"a": a, "falta": conta - atr[a], "t": tr("{x} no {s}: os supports passam a pedir {v} {a} e tens {tens}.", x=x, s=s, v=conta, a=a, tens=atr[a])})
                continue
            if livra:
                usa[livra] -= 5
            if a and not de:
                usa[a] += 5  # requirements add up: the next support already counts this one
            for g in gasta:
                mats[g] -= 1
            if len(postos[s]) >= lugares[s] and len(muda) == 1:
                lugares[s] += 1
            postos[s] = [y for y in postos[s] if muda.get(f"{s}|{y}", True)] + [x]
            if de:
                mudou.add(f"{de}|{x}")
                muda[f"{de}|{x}"] = False
                frases.insert(0, tr("Muda {x} de {de} para {s}.", x=x, de=de, s=s))
            else:
                frases.insert(0, tr("Põe {x} no {s} com a tua Uncut Support Gem de nível {n}.", x=x, s=s, n=re.search(r"\d+", gem)[0]) if nivel else tr("Põe {x} no {s}. Já o tens.", x=x, s=s))
            if custo(x):
                frases.append(tr("Gasta mais {n} Spirit.", n=custo(x)))
            tarefa(frases, gasta, muda)

    def nivel_extra(self, skill):
        """+N that gear gives this skill, such as "all Melee Skills"; the game adds it to the gem's level."""
        tags = set(self.gems[1].get(skill, {}).get("tags", []))
        return sum(int(x) for t in self.listas["equipado"] for x, y in re.findall(r"^\+(\d+)(?:\(.*?\))? to Level of all ((?:\w+ )*)Skills", t, re.M)
                   if set(y.lower().split()) <= tags)

    def atr_usado(self):
        """Each support in place asks for +5 of its attribute, and the requirements add up."""
        usa = {"Str": 0, "Dex": 0, "Int": 0}
        for k, v in self.sk["tenho"].items():
            if v and "|" in k and (a := self.support(k.split("|")[1])[0]):
                usa[a] += 5
        return usa

    def arvore(self, espera=None):
        """The next Attribute node goes to the attribute that is blocking a skill."""
        self.no_nivel()
        arv = n.arvore(self.build, self.log, self.meu("passivas"), passos=self.passos)
        espera = self.tarefas_skills()[1] if espera is None else espera
        if espera:
            a = n.ATR[espera[0]["a"]]
            p = next((p for p in arv["proximos"] if p["nome"].startswith("Attribute")), None)
            for q in (p, next((q for q in arv["passos"] if p and q["id"] == p["id"]), None)):
                if q:
                    q["nome"] = tr("Attribute (escolhe {x})", x=a)
        return arv

    def nos_atributo(self):
        """Attribute nodes taken. The log doesn't say which attribute was chosen on each."""
        return sum(x == "Attribute" for x in self.log.passivas.values())

    def atr_da_build(self):
        """The attributes this build lives on: the ones its skills ask for most. Empty if unknown."""
        conta = {"Str": 0, "Dex": 0, "Int": 0}
        for s in self.da_build():
            for a, v in self.pede(s["nome"], 10).items():
                conta[a] = conta.get(a, 0) + v
        return {a for a, v in conta.items() if v and v >= max(conta.values()) / 3}

    def uso_atual(self):
        """What the player's skills use up, so a gear swap doesn't turn them off."""
        minhas = [k for k, v in self.sk["tenho"].items() if v and "|" not in k]
        pede = self.atr_usado()
        for s in minhas:
            if s in self.sk["gem"]:
                for a, v in self.pede(s, self.sk["gem"][s]).items():
                    pede[a] = max(pede[a], v)
        return {"atr": self.sk["atr"], "pede": pede, "usa": self.atr_da_build(), "mapas": self.log.mapas, "perigos": self.cfg["perigos"], "guarda": self.dados.get("armas_mapas", ()) if self.log.mapas else (), "spirit": [s for s in minhas if self.gems[1].get(s, {}).get("spirit")]}

    def item(self, t):
        """Reads the item and checks "(unmet)" again with the current attributes."""
        i, atr = n.ler_item(t), self.sk["atr"]
        i["falta_atributo"] = [x for x in i["falta_atributo"] if (p := x.split())[-1] not in atr or atr[p[-1]] < int(p[0])]
        return i

    # -- capture
    def guardar_estado_anterior(self, nome, repor=None):
        """nome = what Undo will say; repor = what else it has to put back besides the lists."""
        self.desfazer = {k: list(v) for k, v in self.listas.items()}
        self.desfazer_nome, self.desfazer_extra = nome, repor

    def marcas(self, alvo):
        """For Undo: puts this dictionary of ticks back the way it is now."""
        antes = dict(alvo)

        def repor():
            alvo.clear()
            alvo.update(antes)
            self.guardar_cfg()
        return repor

    def receber(self, texto):
        texto = texto.replace("\r\n", "\n").strip()
        with self.lock:
            if not n.e_item(texto) and "--------" in texto:
                self.avisar(tr("Copiaste um item noutra língua"), [tr("Só sei ler os itens e as zonas em inglês. Muda nas opções do jogo, em Language.")], "#c96a5a", 6)
                return
            if not n.e_item(texto):
                self.avisar(tr("Nada copiado"), [tr("Põe o rato em cima de um item.")], "#c96a5a", 2)
                return
            i, modo = n.ler_item(texto), self.cfg["modo"]
            if modo == "loja":
                if texto not in self.listas["loja"]:
                    self.guardar_estado_anterior(i["nome"])
                    self.listas["loja"].append(texto)
                v, r = next(x[2:] for x in self.avaliadas()[2] if x[0] == texto)
                self.avisar(f"{tr(v)}  ·  {i['nome']}", r, CORES[v], 6)
            elif i["material"]:
                modo = "materiais"
                self.guardar_estado_anterior(i["nome"])
                self.listas["materiais"].append(texto)
                tot = next(r for r in n.contar_materiais(self.listas["materiais"]) if r["nome"] == i["nome"])
                vale = self.cfg["precos"] and self.log.mapas and self.tabela_precos().get(i["nome"])
                self.avisar(f"{i['nome']}  ×{tot['total']}", [x for x in (vale and tr("Vale cerca de {x}", x=self.moedas(vale)), self.uso(i["nome"]), tot["cliques"] > 1 and (tr("Se já o tinhas copiado, carrega em \"Só o último\" nos Materiais.") if tot["cliques"] < tot["total"] else
                                                                                       tr("Se já o tinhas copiado, carrega em \"Tirar um clique\" nos Materiais."))) if x], CORES["GUARDAR"], 4)
            elif modo == "equipado":
                if not i["slot"]:
                    self.avisar(i["nome"], [tr("Isto não se equipa. Muda de modo.")], "#c96a5a")
                    return
                self.guardar_estado_anterior(i["nome"])
                saiu = self.put_on(texto)
                chave = lambda t: [n.ler_item(t)[k] for k in ("nome", "base", "slot")]
                v = self.arrumar(saiu if saiu and chave(saiu) != chave(texto) else "")  # same name means same item, improved
                for k in ("loot", "stash", "loja"):  # no longer waiting: it's being worn
                    if texto in self.listas[k]:
                        self.listas[k].remove(texto)
                        self.gravar_lista(k)
                self.rever_stash()
                if i["slot"] == "Escudo" and saiu and n.ler_item(saiu)["slot"] == "Arma":
                    self.avisar(f"{tr(i['slot'])}: {i['nome']}", [tr("Tirei o {x}, que ocupa as duas mãos. Se o escudo é do teu outro conjunto de armas, carrega em Desfazer.", x=n.ler_item(saiu)["nome"])], "#e0776a", 6)
                elif v and n.pontos(n.ler_item(saiu), self.resist()) > n.pontos(i, self.resist()) * 1.05 + 2:
                    self.avisar(f"{tr(i['slot'])}: {i['nome']}", [tr("Registei-o como vestido, mas o {x} era melhor. Se não o vestiste, carrega em Desfazer.", x=n.ler_item(saiu)["nome"])], "#e0776a", 6)
                else:
                    self.avisar(f"{tr(i['slot'])}: {i['nome']}", [tr("Substitui {x}", x=n.ler_item(saiu)["nome"]) + (f": {tr(v)}" if v else "")] if saiu else [tr("Registado")], CORES["EQUIPAR"], 2.5)
            else:
                _, v, r = self.avaliar(texto)
                if texto not in self.listas["loot"] + self.listas["equipado"]:
                    self.guardar_estado_anterior(i["nome"])
                    self.listas["loot"].append(texto)
                v, r = next((x[2:] for x in self.avaliadas()[0] if x[0] == texto), (v, r))  # an even better one may be waiting
                caro = self.preco(i) and self.preco(i) >= self.precos.get("divine", 1e9)
                self.avisar(tr("VALE MUITO: {x}", x=i["nome"]) if caro else f"{tr(v)}  ·  {i['nome']}", r, "#ffd75e" if caro else CORES[v], 6)
            self.gravar_lista(modo)
            self.mudou()

    def mudar_modo(self, modo):
        self.cfg["modo"] = modo
        self.guardar_cfg()
        self.mudou()
        self.avisar(tr(NOME_MODO[modo]), [], "#e6c36a", 2)

    # -- window actions
    def acao(self, d):
        a = d.get("a")
        with self.lock:
            if a == "modo" and d.get("v") in MODOS:
                self.mudar_modo(d["v"])
            elif a == "limpar_materiais":
                self.guardar_estado_anterior(tr("limpar materiais"))
                n.copia_anterior(F["materiais"])
                self.listas["materiais"] = []
                self.gravar_lista("materiais")
            elif a == "precos" and not self.a_ver_precos:
                self.procurar_precos()
            elif a == "liga" and d.get("v") in self.precos.get("ligas", []) and not self.a_ver_precos:
                self.cfg["liga"] = d["v"]
                self.guardar_cfg()
                self.procurar_precos()
            elif a == "cfg":
                if d.get("k") in ("apanhar", "mudar", "esconder") and d.get("v") in TECLAS and (d["k"], d["v"]) != ("apanhar", "Mouse 3"):
                    for outro in {"apanhar", "mudar", "esconder"} - {d["k"]}:
                        if d["v"] and self.cfg[outro] == d["v"]:
                            self.cfg[outro] = ""
                    self.cfg[d["k"]] = d["v"]
                elif d.get("k") in ("ativo", "atualizar", "precos", "imagens", "explicar", "so_agora", "curtos"):
                    self.cfg[d["k"]] = bool(d.get("v"))
                elif d.get("k") == "bosses" and d.get("v") in BOSSES or d.get("k") == "duracao" and d.get("v") in DURACAO \
                        or d.get("k") == "lembrete" and d.get("v") in LEMBRETE or d.get("k") == "lugar" and d.get("v") in LUGAR:
                    self.cfg[d["k"]] = d["v"]
                self.guardar_cfg()
            elif a == "perigos" and isinstance(d.get("v"), str):
                self.cfg["perigos"] = d["v"][:400]
                self.guardar_cfg()
            elif a == "mostrar_lembrete":
                self.demo_ate = time.time() + 12
            elif a == "ajuda" and d.get("v") in AJUDA:
                if d["v"] != self.cfg["ajuda"]:  # clicking the level already chosen must not reset the options
                    self.cfg.update({**AJUDA[d["v"]], "avisos": dict(AJUDA[d["v"]]["avisos"]), "ajuda": d["v"]})
                self.guardar_cfg()
            elif a == "aviso" and d.get("k") in AVISOS:
                self.cfg["avisos"][d["k"]] = bool(d.get("v"))
                self.guardar_cfg()
            elif a == "bonus_ato" and d.get("ato") in {b["ato"] for b in self.dados["bonus"]}:
                self.guardar_estado_anterior(tr("bónus marcados"), self.marcas(self.meu("bonus")))
                self.meu("bonus").update({b["id"]: True for b in self.dados["bonus"] if b["ato"] == d["ato"]})
                self.guardar_cfg()
            elif a == "personagem" and d.get("v") in self.log.outras:
                # shortcut: holds until the app reopens; then it's again whoever levelled up last
                self.log._trocar(d["v"])
                self.acertar_personagem()
                self.trocou()
            elif a == "lingua" and d.get("v") in self.linguas():
                self.cfg["lingua"] = d["v"]
                self.carregar_lingua()
                self.guardar_cfg()
            elif a == "build" and d.get("v") in [f.name for f in self.lista_builds()]:
                self.cfg["build"] = d["v"]
                self.carregar_build()
                self.guardar_cfg()
            elif a == "guia":
                link = str(d.get("v") or "").strip()
                link = n.ligacao(link if "://" in link else "https://" + link)
                site = next((v for k, v in SITES.items() if (h := urlsplit(link).hostname or "") == k or h.endswith("." + k)), None)
                if not site:
                    return False
                self.procura = {"desde": time.time(), "site": site}
                webbrowser.open(link)
            elif a == "nao_procurar":
                self.procura = None
            elif a == "atualizar" and not self.a_atualizar:
                self.a_atualizar = True
                threading.Thread(target=self.atualizar, args=(True,), daemon=True).start()
            elif a == "abrir_pasta":
                os.startfile(PASTA)
            elif a == "bonus" and d.get("id") in {b["id"] for b in self.dados["bonus"]}:
                self.guardar_estado_anterior(tr("bónus marcados"), self.marcas(self.meu("bonus")))
                self.meu("bonus")[d["id"]] = bool(d.get("v"))
                self.guardar_cfg()
            elif a == "passiva" and d.get("id") in {p["id"] for p in self.build["passos"]}:
                self.meu("passivas")[d["id"]] = bool(d.get("v"))
                self.guardar_cfg()
            elif a == "passivas_ate" and d.get("id") in (ids := [p["id"] for p in self.arvore()["passos"] if not p["asc"]]):
                self.guardar_estado_anterior(tr("passos da árvore"), self.marcas(self.meu("passivas")))
                self.meu("passivas").update(dict.fromkeys(ids[:ids.index(d["id"]) + 1], True))
                self.guardar_cfg()
            elif a == "desfazer" and self.desfazer:
                self.listas, self.desfazer = self.desfazer, None
                if self.desfazer_extra:
                    self.desfazer_extra()
                for k in F:
                    self.gravar_lista(k)
            elif a == "tirar" and d.get("lista") in F and d.get("t") in self.listas[d["lista"]]:
                self.guardar_estado_anterior(tr("apagar {x}", x=n.ler_item(d["t"])["nome"]))
                self.listas[d["lista"]].remove(d["t"])
                self.gravar_lista(d["lista"])
            elif a == "tratados" and d.get("v") in n.LIXO:  # already broken down or sold in town
                self.guardar_estado_anterior(tr("já tratei"))
                loot, stash, _ = self.avaliadas()  # the verdicts the window shows, not a second opinion
                for k, rows in (("loot", loot), ("stash", stash)):
                    fora = {x[0] for x in rows if x[2] == d["v"]}
                    self.listas[k] = [t for t in self.listas[k] if t not in fora]
                    self.gravar_lista(k)
            elif a == "so_ultimo" and (iguais := [t for t in self.listas["materiais"] if n.ler_item(t)["nome"] == d.get("nome")]):
                self.guardar_estado_anterior(tr("só o último de {x}", x=d["nome"]))
                self.listas["materiais"] = [t for t in self.listas["materiais"] if n.ler_item(t)["nome"] != d["nome"]] + iguais[-1:]
                self.gravar_lista("materiais")
            elif a == "tirar_material":
                alvo = next((t for t in reversed(self.listas["materiais"]) if n.ler_item(t)["nome"] == d.get("nome")), None)
                if alvo:
                    self.guardar_estado_anterior(tr("tirar um clique de {x}", x=d["nome"]))
                    ult = len(self.listas["materiais"]) - 1 - self.listas["materiais"][::-1].index(alvo)
                    del self.listas["materiais"][ult]
                    self.gravar_lista("materiais")
            elif a == "use_one" and any(n.ler_item(t)["nome"] == d.get("nome") for t in self.listas["materiais"]):
                self.guardar_estado_anterior(tr("usar {x}", x=d["nome"]))
                self.listas["materiais"] = n.gastar(self.listas["materiais"], d["nome"])
                self.gravar_lista("materiais")
            elif a == "stash" and d.get("t") in self.listas["loot"]:
                self.guardar_estado_anterior(tr("guardar {x}", x=n.ler_item(d["t"])["nome"]))
                self.para_stash([d["t"]])
            elif a == "stash_todos":
                self.guardar_estado_anterior(tr("guardar no stash"))
                self.para_stash([t for t in self.listas["loot"] if self.avaliar(t)[1] in n.GUARDAVEIS])
            elif a == "barra" and d.get("skill") in {b[0] for b in self.dados["barra"]} and d.get("v") in self.dados["teclas_jogo"]:
                antes = next((b["tecla"] for b in self.barra() if b["skill"] == d["skill"]), None)
                for b in self.barra():  # two skills don't fit on one key: they swap
                    if antes and b["tecla"] == d["v"] and d["v"] != "sem tecla":
                        self.sk["barra"][b["skill"]] = antes
                self.sk["barra"][d["skill"]] = d["v"]
                self.guardar_skills()
            elif a == "tenho" and isinstance(d.get("k"), str) and len(d["k"]) < 100:
                self.sk["tenho"][d["k"]] = bool(d.get("v"))
                self.guardar_skills()
            elif a == "gem" and d.get("skill") in {b[0] for b in self.dados["barra"]} and str(d.get("v")).isdigit():
                self.sk["gem"][d["skill"]] = min(int(d["v"]), 20)
                self.guardar_skills()
            elif a == "fiz" and (feito := (self.tarefas_skills(), self.como.get(d.get("t")))[1]):
                antes, sk = {k: {x: self.sk[k].get(x) for x in feito[k]} for k in ("tenho", "gem")}, self.sk

                def repor():  # only what "Done" changed, not what was ticked afterwards
                    for k, velhos in antes.items():
                        for x, v in velhos.items():
                            sk[k].pop(x, None) if v is None else sk[k].update({x: v})
                    self.guardar_skills()
                self.guardar_estado_anterior(tr("já fiz"), repor)
                for x in feito["gasta"]:
                    self.listas["materiais"] = n.gastar(self.listas["materiais"], x)
                self.sk["tenho"].update(feito["tenho"])
                self.sk["gem"].update(feito["gem"])
                self.gravar_lista("materiais")
                self.guardar_skills()
            elif a == "melhorei" and isinstance(d.get("t"), str):  # the player used what an upgrade asked for
                upgrade = next((m for m in self.ver()["melhorias"] if m["slot"] + "|" + m["nome"] == d["t"]), None)  # exactly what the window showed
                if not upgrade:
                    return False
                antes, sk = self.sk["upgraded"], self.sk

                def repor():
                    sk["upgraded"] = antes
                    self.guardar_skills()
                self.guardar_estado_anterior(tr("já fiz"), repor)
                for material, _ in upgrade["passos"]:
                    self.listas["materiais"] = n.gastar(self.listas["materiais"], material)
                self.gravar_lista("materiais")
                # the recorded text doesn't change until the piece is copied again: without this the same upgrade stays on screen
                self.sk["upgraded"] = [t for t in antes if t in self.listas["equipado"]] + \
                    [e["texto"] for e in self.equipados() if e["slot"] == upgrade["slot"] and e["nome"] == upgrade["nome"]]
                self.guardar_skills()
            elif a == "atr" and d.get("k") in ("Str", "Dex", "Int") and str(d.get("v")).isdigit():
                self.sk["atr_nos"] = self.nos_atributo()
                if int(d["v"]):
                    self.sk["atr"][d["k"]] = min(int(d["v"]), 999)
                else:
                    self.sk["atr"].pop(d["k"], None)
                self.guardar_skills()
            elif a == "comprei" and d.get("t") in self.listas["loja"]:
                self.guardar_estado_anterior(tr("compra de {x}", x=n.ler_item(d["t"])["nome"]))
                para = "materiais" if n.ler_item(d["t"])["material"] else "loot"
                self.listas["loja"].remove(d["t"])
                if para == "materiais" or d["t"] not in self.listas[para]:
                    self.listas[para].append(d["t"])
                self.gravar_lista(para)
                self.gravar_lista("loja")
            elif a == "vestir" and d.get("de", "loot") in ("loot", "stash", "loja") and d.get("t") in self.listas[d.get("de", "loot")]:
                self.guardar_estado_anterior(tr("vestir {x}", x=n.ler_item(d["t"])["nome"]))
                for k in ("loot", "stash", "loja"):  # it can be in more than one
                    self.listas[k] = [t for t in self.listas[k] if t != d["t"]]
                self.arrumar(self.put_on(d["t"]))
                for k in ("loot", "stash", "loja"):
                    self.gravar_lista(k)
            elif a == "outro_anel" and (outro := self.outro_anel()):
                self.guardar_estado_anterior(tr("troca de anel"))
                volta = self.saiu
                self.listas["equipado"] = [volta if t == outro else t for t in self.listas["equipado"]]
                self.gravar_lista("equipado")
                for k in ("loot", "stash"):
                    self.listas[k] = [t for t in self.listas[k] if t != volta]
                    self.gravar_lista(k)
                self.arrumar(outro)
            elif a == "visto":
                self.saiu = ""
            elif a in ("limpar_loot", "limpar_loja"):
                self.guardar_estado_anterior(tr("limpar loot") if a == "limpar_loot" else tr("limpar loja"))
                self.listas[a[7:]] = []
                self.gravar_lista(a[7:])
            else:
                return False
            if a != "vestir" and d.get("t") == self.saiu:  # already dealt with
                self.saiu = ""
            self.rever_stash(a in ("vestir", "atr"))
            self.resumo()
            self.mudou()
            return True

    def put_on(self, texto):
        """Records the item as worn. Returns the piece that came off; a second one (a shield with a two-handed weapon) is sorted here."""
        before = self.listas["equipado"]
        self.listas["equipado"], saiu = n.equipar(before, texto, self.resist(), self.build)
        self.gravar_lista("equipado")  # first: an interruption duplicates, never loses
        extra = [t for t in before if t not in self.listas["equipado"] and t != saiu]
        if not saiu and extra:
            saiu = extra.pop(0)
        for t in extra:
            self.arrumar(t)
        return saiu

    def arrumar(self, saiu):
        """The piece taken off goes to the stash if worth keeping, or to the loot with what to do with it. Returns the verdict."""
        self.saiu = saiu or ""
        if not saiu:
            return ""
        v = self.avaliar(saiu)[1]
        k = "loot" if v in n.LIXO else "stash"
        if saiu not in self.listas[k]:
            self.listas[k].append(saiu)
            self.gravar_lista(k)
        return v if k == "loot" else next(x[2] for x in self.ver_stash() if x[0] == saiu)  # the same thing the window shows

    def para_stash(self, textos):
        self.listas["loot"] = [t for t in self.listas["loot"] if t not in textos]
        self.listas["stash"] += [t for t in textos if t not in self.listas["stash"]]
        self.gravar_lista("stash")  # stash first: an interruption duplicates, never loses
        self.gravar_lista("loot")

    # -- what the window shows
    def ver(self):
        with self.lock:
            fazer, espera = self.tarefas_skills()
            com_botao = list(self.como)
            log, arv, bon, res, eq = self.log, self.arvore(espera), self.bonus(), self.resist(), self.equipados()
            loot, stash, loja = [], [], []
            for alvo, (t, i, v, r) in [(alvo, x) for alvo, l in zip((loot, stash, loja), self.avaliadas(eq, res)) for x in l]:
                contra, preco = n.comparar(i, eq, res, self.build), self.preco(i)
                ja_dito = tr("Contra {x}: {dif}.").split("{")[0]  # the table shows it better
                aneis = [e for e in eq if contra and i["slot"] == "Anel" == e["slot"] and e["texto"] != contra[0]["texto"]]
                outro = n.comparar(i, [aneis[0], aneis[0]], res) if aneis else None  # repeated: only compare with filled slots
                alvo.append({"t": t, "corrompido": i["corrompido"], "contra2": outro and {"nome": outro[0]["nome"], "raridade": outro[0]["raridade"], "img": self.imagem(outro[0]), "linhas": outro[1],
                                                       "depois": n.depois(i, outro[0], res, self.sk["atr"])}, "nome": i["nome"], "base": i["base"] or i["classe"], "raridade": i["raridade"],
                             "slot": i["slot"], "v": v, "r": [x for x in r if not contra or not x.startswith(ja_dito)], "mods": i["mods"], "dps": i["dps"], "vestir": bool(i["slot"]),
                             "img": self.imagem(i), "preco": preco and self.moedas(preco), "trade": self.trade(i), "filtros": n.filtros_trade(i, self.tab_trade), "todos": i["todos"], "outros": i["outros"], "ilvl": i["ilvl"], "nivel": i["nivel"], "falta": i["falta_atributo"],
                             "contra": contra and {"nome": contra[0]["nome"], "raridade": contra[0]["raridade"], "img": self.imagem(contra[0]), "linhas": contra[1],
                                                   "depois": n.depois(i, contra[0], res, self.sk["atr"])}})
            outro = self.outro_anel()
            saiu = next(({**x, "de": k, "outro": outro and n.ler_item(outro)["nome"]} for k, l in (("loot", loot), ("stash", stash)) for x in l if x["t"] == self.saiu), None)
            mats = n.contar_materiais(self.listas["materiais"])
            vestir = [(x["slot"], x["nome"], k) for k, l in (("loot", loot), ("stash", stash)) for x in l if x["v"] in ("EQUIPAR", "USAR POR AGORA")]
            for m in mats:
                m["uso"], x = self.uso(m["nome"]), self.tabela_precos().get(m["nome"]) if self.cfg["precos"] else None
                m["preco"] = x and self.moedas(x * m["total"])
            chave = {"Arma": "Weapon", "Capacete": "Helm", "Peito": "BodyArmour", "Luvas": "Gloves", "Botas": "Boots",
                     "Cinto": "Belt", "Amuleto": "Amulet", "Anel": "Ring", "Charm": "Trinket"}
            slots = []
            for s in n.ORDEM:
                if s == "Escudo":
                    continue
                meus = [{"t": t, "nome": i["nome"], "raridade": i["raridade"], "nivel": i["nivel"], "mods": i["mods"], "dps": i["dps"], "img": self.imagem(i),
                         "trade": self.no_trade(n.melhor_que(s, i, self.build, res, log.nivel)), "recupera": i["recupera"], "armadura": i["stats"].get("armadura", 0)}
                        for t, i in zip(self.listas["equipado"], eq) if i["slot"] == s]
                q = self.build["slots_agora"].get(chave.get(s, ""), [])
                slots.append({"slot": s, "itens": meus, "cabe": 1 if s == "Charm" else n.LUGARES.get(s, 1), "quer": q[0]["quer"] if q else [],
                              "base": " / ".join(dict.fromkeys(x["base"] for x in q))})
            for p in arv["passos"] + arv["proximos"]:
                p["efeito"] = self.posicoes.get(p["id"], [0, 0, 0, []])[3]
            arv |= {"tem": list(log.passivas), "inicio": next(iter(self.mapa.get("*" + self.build["asc"], [])), "")}
            far = self.far_skills()
            return {
                "lixo": n.LIXO, "guardaveis": n.GUARDAVEIS,
                "precos": {"liga": self.precos.get("liga", ""), "ligas": self.precos.get("ligas", []), "a_procurar": self.a_ver_precos, "falhou": bool(self.falhou_precos), "velhos": self.precos_velhos(), "sem_unicos": not self.precos.get("unicos", True),
                           "quando": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.precos["quando"])) if self.precos else ""},
                "imgs": {x: self.imagem_em(x) for x in [*fazer, *(y for g in self.dados["guia"] for y in g["linhas"])]}
                        | {y: x for g in self.dados["guia"] for y, x in zip(g["linhas"], g.get("imgs", [])) if x},
                "personagens": self.personagens(), "asc_passos": self.dados["asc_passos"],
                "jogo": {"nome": log.nome, "nivel": log.nivel, "zona": log.zona, "nivel_zona": log.nivel_zona,
                         "cidade": log.na_cidade(), "ato": log.ato_max, "mapas": log.mapas, "mortes": log.mortes,
                         "log": log.f.exists(), "ingles": log.ingles, "log_caminho": str(log.f)},
                "arvore": arv, "bonus": bon, "resist": res, "loot": loot, "loja": loja, "saiu": saiu, "materiais": mats, "slots": slots,
                "vida": sum(i["stats"].get("vida", 0) + i["runas"].get("vida", 0) for i in eq),
                "alertas": (alertas := self.alertas(arv, bon, res, eq, vestir)), "fases": self.fases(),
                "stash": stash, "barra": self.barra(), "teclas_jogo": self.dados["teclas_jogo"], "tenho": self.sk["tenho"],
                "nivel_gem": self.sk["gem"], "tarefas_skills": fazer, "com_botao": com_botao, "espera": espera,
                "atr": self.sk["atr"], "atr_usado": self.atr_usado(), "supports": {x: self.support(x) for f in self.build["fases"] for s in f["skills"] for x in s["supports"]}, "codigo": CODIGO,
                "pob": self.cfg["pob"]["msg"],
                "extra": {b[0]: self.nivel_extra(b[0]) for b in self.dados["barra"]},
                "melhorias": (melhorar := n.melhorias([e for e in eq if e["texto"] not in self.sk["upgraded"]], {m["nome"]: m["total"] for m in mats}, log.nivel, res, {x[0] for x in vestir})),
                "copiar_outra": [e["nome"] for e in eq if e["texto"] in self.sk["upgraded"]], "classe_errada": self.outra_classe() or "",
                "na_cidade": self.na_cidade(loot, stash, melhorar, fazer, alertas), "avisos": list(self.historico),
                "inicio": {"diz": self.dizer(arv, bon, fazer, eq, melhorar, vestir), "passos": self.primeiros_passos(eq)},
                "bosses_aqui": self.bosses_aqui(),
                "onde_arma": next((self.onde_arma(i) for i in eq if i["slot"] == "Arma"), ""),
                "bosses": [{**b, "visto": any(n._z(z) in {n._z(x) for x in log.zonas} for z in b["zonas"])}
                           for b in self.dados["bosses"] if b["ato"] == log.ato_max and self.quer_boss(b)], "pesquisas": self.dados["pesquisas"],
                "tipo_gem": {x: self.tipo(x) for x in {b["skill"] for b in self.barra()} | {s["nome"] for f in self.build["fases"] for s in f["skills"]}},
                "cfg": {k: self.cfg[k] for k in ("apanhar", "mudar", "ativo", "modo", "atualizar", "precos", "imagens", "ajuda", "explicar", "so_agora", "curtos", "bosses", "duracao", "lembrete", "lugar", "esconder", "perigos")}
                       | {"avisos": {k: self.cfg["avisos"].get(k, True) for k in AVISOS}}, "teclas": list(TECLAS),
                "desfazer": self.desfazer_nome if self.desfazer else "", "erro_build": self.erro_build or self.advice_error,
                "build": {"nome": self.build["nome"], "link": self.build["link"], "ficheiro": self.f_build, "asc": self.build["asc"], "data": self.data_build, "sumiram": self.build["sumiram"]},
                "procura": self.procura and self.procura["site"], "versao": VERSAO, "versao_nova": self.cfg["versao_nova"] if numero(self.cfg["versao_nova"]) > numero(VERSAO) else "", "sem_dicas": self.sem_dicas(), "jogo_dados": {"versao": self.dados_versao, "a_procurar": self.a_atualizar, "falhou": self.falhou_atualizar,
                                                                               "quando": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.cfg["procurou"])) if self.cfg["procurou"] else ""},
                "builds": [f.name for f in self.lista_builds()],
                "guia": [{**g, "linhas": self.so_o_que_ja_ha(g["linhas"], far), "falta": self.falta_no_guia(g)} for g in self.dados["guia"] if g["de"] <= log.nivel <= g["ate"] and (self.cfg["explicar"] or not g.get("so_explicar"))],
                "glossario": self.dados["glossario"], "sugestoes": [x for x in self.dados["sugestoes"] if x["classe"] == n.classe_base(log.classe, self.asc)] or self.dados["sugestoes"],
                "gems": {"prioridade": [x if (pede := self.gem(x)[1]) <= log.nivel else tr("{s} (nível {n}+)", s=x, n=pede) for x in self.a_subir()], "nao": self.dados["nao_subir"],
                         "max": sum(x <= log.nivel for x in self.dados["gem_nivel"]),
                         "atr": n.ATR[self.build["atributo"]], "tem": self.sk["atr"].get(self.build["atributo"]), "max_atr": self.max_atr()},
                "asc_nota": self.dados["asc_nota"], "fontes": self.dados["fontes"], "cores": CORES,
                "txt": n.TEXTOS, "lingua": self.cfg["lingua"], "linguas": self.linguas()}

    def na_cidade(self, loot, stash, melhorar, fazer, alertas):
        """Everything to sort out on a town visit, in order: [sentence, tab, verdict it settles, short sentence]."""
        out = []

        worn = [n.ler_item(t)["nome"] for t in self.listas["equipado"]]

        def itens(frase, *vs, mostra=1):
            kept = {x["nome"] for x in loot + stash if x["v"] not in n.LIXO} | set(worn)
            quais = list(dict.fromkeys(x["nome"] + (" " + tr("(há outro com o mesmo nome: confirma qual é)") if x["v"] in n.LIXO and x["nome"] in kept else "")
                                       for x in loot + stash if x["v"] in vs))
            if quais:
                out.append([frase.format(x=", ".join(quais[:4]) + (f" (+{len(quais) - 4})" if len(quais) > 4 else "")),
                            "loot" if any(x["v"] in vs for x in loot) else "stash", vs[0] if vs[0] in n.LIXO else "",
                            frase.format(x=", ".join(quais[:mostra]) + (f" (+{len(quais) - mostra})" if len(quais) > mostra else "")),
                            sum(x["v"] in vs for x in loot + stash)])  # how many "Done" takes off
        por_tipo = lambda *ks: [[x[1], aba, "", x[2] if len(x) > 2 else x[1]] for k, aba in ks for x in alertas if x[0] == k]
        itens(tr("Veste: {x}."), "EQUIPAR", "USAR POR AGORA", mostra=3)
        out += por_tipo(("árvore", "arvore"))
        out += [[x, "skills", "", x.split(". ")[0]] for x in ([] if self.outra_classe() else fazer[:3])]
        out += [[frase := tr("Melhora {x}: {y}.", x=m["nome"], y=", ".join(p[0] for p in m["passos"])), "equipado", "", frase] for m in melhorar[:3]]
        itens(tr("Identifica no The Hooded One: {x}."), "IDENTIFICAR")
        out += por_tipo(("frasco", "equipado"), ("arma", "equipado"), ("botas", "equipado"))
        itens(tr("Vê o preço antes de destruir: {x}."), "VER PREÇO")
        itens(tr("Leva ao Salvage Bench: {x}."), "SALVAGE")
        itens(tr("Faz Disenchant num vendedor: {x}."), "DISENCHANT")
        itens(tr("Vende: {x}."), "VENDER")
        return out

    def far_skills(self):
        """Skills more than 5 levels away."""
        return {s for s in self.gems[1] if self.gem(s)[1] > self.log.nivel + 5}

    def so_o_que_ja_ha(self, linhas, longe=None):
        """Removes sentences about skills that are more than 5 levels away."""
        longe = self.far_skills() if longe is None else longe
        return [l for l in linhas if not any(s in l for s in longe)] or linhas

    def falta_no_guia(self, g):
        """The skills a text mentions that the player could have by now and doesn't. If none are ticked, we can't know."""
        barra, texto = self.barra(), " ".join(g["linhas"])
        return [b["skill"] for b in barra if b["pode"] and not b["tenho"] and b["skill"] in texto] if any(b["tenho"] for b in barra) else []

    def quer_boss(self, b):
        """Without the optional ones, but anyone who died in that zone sees the tip again."""
        return self.cfg["bosses"] == "todos" or self.cfg["bosses"] == "principais" and (not b.get("opcional") or any(z in self.log.mortes for z in b["zonas"]))

    def bosses_aqui(self):
        return [b for b in self.dados["bosses"] if n._z(self.log.zona) in [n._z(z) for z in b["zonas"]] and self.quer_boss(b)]

    def primeiros_passos(self, eq):
        """What the app still needs before it can help; the window shows these only until all are done."""
        return [["build", bool(self.build["passos"] or self.build["fases"])], ["jogo", self.log.f.exists() and bool(self.log.nome) and self.log.ingles],
                ["equipado", len({i["slot"] for i in eq}) >= 5], ["skills", any(self.sk["tenho"].values())]]

    def dizer(self, arv, bon, fazer, eq, melhorar, vestir):
        """Most important first: [sentence, detail, tab where it's handled]."""
        l, out = self.log, []
        if not (self.build["passos"] or self.build["fases"]):
            return [[tr("Escolhe uma build e eu digo-te o próximo passo."), tr("Serve o ficheiro .build de qualquer guia."), ""]]
        if not l.f.exists():
            out.append([tr("Ainda não encontrei o jogo."), tr("Abre o Path of Exile 2 e deixa-o à frente uns segundos. Eu descubro onde está."), ""])
        elif not l.ingles:
            out.append([tr("Põe o jogo em inglês."), tr("Só sei ler os itens e as zonas em inglês. Muda nas opções do jogo, em Language."), ""])
        if x := self.outra_classe():
            out.append([tr("Esta build não é para a tua personagem."), x, ""])
        for b in bon:
            if b["aqui"] and not b["feito"]:
                out.append([b["como"] + ".", tr("Estás em {z} e dá {x}.", z=l.zona, x=b["da"]), ""])
        if self.outra_classe():
            fazer = []
        elif arv["livres"] and arv["proximos"]:
            out.append([tr("Gasta um ponto em {x}.", x=arv["proximos"][0]["nome"]), tr("Pontos por gastar: {n}", n=arv["livres"]), "arvore"])
        if not eq:
            out.append([tr("Mostra-me o que tens vestido."), tr("Escolhe \"Registar o que visto\" em cima e copia cada peça no jogo."), "equipado"])
        for b in [b for b in bon if b["falhou"]][:2]:  # the full list is further down on Home
            out.append([tr("Volta a {z}: {x}.", z=b["zona"], x=b["como"]), tr("Dá {x} e ainda não está marcado como feito.", x=b["da"]), "bonus"])
        if vestir:
            out.append([tr("Veste {x}.", x=vestir[0][1]), tr("É melhor do que o que tens vestido."), vestir[0][2]])
        out += [[x, "", "skills"] for x in fazer[:2]]
        if melhorar:
            out.append([tr("Melhora {x}.", x=melhorar[0]["nome"]), tr("Já tens os materiais."), "equipado"])
        return out[:4] or [[tr("Está tudo em dia. Bons mapas.") if l.mapas else tr("Está tudo em dia. Continua a campanha."), "", ""]]

    def max_atr(self):
        """Gem level the main attribute can reach."""
        tem = self.sk["atr"].get(self.build["atributo"])
        return None if tem is None else sum(n.pede_gem({"pede": [100]}, x)["Str"] <= tem for x in self.dados["gem_nivel"])

    def outra_classe(self):
        x = n.outra_classe(self.build, self.log, self.asc)
        return x and tr("A build é de {a} e tu jogas com {b}. Os meus conselhos não te servem: escolhe outra em \"Mudar de build\", no Início.", a=x[0], b=x[1])

    def uso(self, nome):
        if self.log.mapas and nome in self.dados["uso_mapas"]:
            return self.dados["uso_mapas"][nome]
        if nome in self.dados["uso_material"]:
            return self.dados["uso_material"][nome]
        for k, v in self.dados["uso_runa"].items():
            if k in nome:
                return v
        if m := re.match(r"Uncut Skill Gem \(Level (\d+)\)", nome):
            nv = int(m[1])
            pede = self.dados["gem_nivel"][min(nv, 20) - 1]
            if pede > self.log.nivel:
                return tr("Precisa de nível {n}: guarda.", n=pede)
            reserva, tenho = self.reservar()[0], self.sk["tenho"]
            livre = lambda s: reserva.get(s, nv) == nv  # the others already have a gem saved
            criar = sorted((s["nome"] for s in self.da_build() if s["pode"] and s["gem"] <= nv and not tenho.get(s["nome"]) and livre(s["nome"])
                            and self.tipo(s["nome"]) == "skill" and self.criavel(s["nome"])), key=lambda x: x not in self.a_subir())
            sobe = [s for s in self.a_subir() if tenho.get(s) and self.sk["gem"].get(s, 0) < nv]
            pode = [s for s in criar + sobe if not self.falta_atr(s, nv)]
            if novas := [s for s in criar if s in pode]:
                have = sum(m["total"] for m in n.contar_materiais(self.listas["materiais"]) if m["nome"] == nome) or 1
                return tr("Cria {s}.", s=tr(", depois ").join(novas[:have])) + \
                    (" " + tr("Com outra gem igual: {x}.", x=", ".join(novas[have:])) if novas[have:] else "")
            if vem := [(s, x) for s, x in self.chegam() if self.gem(s)[0] <= nv and livre(s)]:
                return tr("Guarda-a para {s}, que entra no nível {n}.", s=vem[0][0], n=vem[0][1])
            if pode:
                return tr("Sobe uma skill que esteja abaixo de {n}: {x}.", n=nv, x=", ".join(pode))
            if criar + sobe:
                f = self.falta_atr((criar + sobe)[0], nv)[0]
                return tr("Pede {v} {a} e tens {tens}: guarda.", v=f["falta"] + self.sk["atr"][f["a"]], a=f["a"], tens=self.sk["atr"][f["a"]])
            return tr("Não precisas dela agora.")
        if nome.startswith("Uncut Spirit"):
            nv = int(m[1]) if (m := re.search(r"Level (\d+)", nome)) else 20
            fase = [s for s in self.da_build() if self.tipo(s["nome"]) == "spirit" and self.criavel(s["nome"])]
            if criar := [s["nome"] for s in fase if s["pode"] and s["gem"] <= nv and not self.sk["tenho"].get(s["nome"]) and not self.falta_atr(s["nome"], nv)]:
                return tr("Cria {s}.", s=tr(", depois ").join(criar))
            if sobe := [s["nome"] for s in fase if self.sk["tenho"].get(s["nome"]) and self.sk["gem"].get(s["nome"], 0) < nv]:
                return tr("Sobe uma skill que esteja abaixo de {n}: {x}.", n=nv, x=", ".join(sobe))
            return tr("Não precisas dela agora.") if any(self.tipo(s["nome"]) == "spirit" for f in self.build["fases"] for s in f["skills"]) else tr("A tua build não usa.")
        if nome.startswith("Uncut Support"):
            return tr("Vê no separador Skills que supports te faltam.")
        if "Shard" in nome:
            return tr("10 fazem uma orb. Junta-se sozinho.")
        return ""

    def fases(self):
        nv, out = self.log.nivel, []
        for f in self.build["fases"]:
            sk = []
            for s in f["skills"]:
                g, pede = self.gem(s["nome"])
                sk.append({**s, "gem": g, "pede": pede, "pode": pede <= nv, "atr": tr(" e ").join(f"{v} {a}" for a, v in self.pede(s["nome"], g).items())})
            atual = f["de"] <= nv <= f["ate"]
            if atual:
                sk += self.a_manter({s["nome"] for s in sk})
            out.append({**f, "skills": sk, "atual": atual})
        return out

    def a_manter(self, pedidas):
        """Skills the build has dropped, but still in use because their replacements are missing."""
        nv, out, fases = self.log.nivel, [], self.build["fases"]
        for nome in [k for k, v in self.sk["tenho"].items() if v and "|" not in k and k not in pedidas and self.tipo(k) == "skill" and self.criavel(k)]:
            com = [i for i, f in enumerate(fases) if f["ate"] < nv and any(s["nome"] == nome for s in f["skills"])]
            if not com:
                continue
            antes = {s["nome"] for s in fases[com[0]]["skills"]}
            trocam = [s["nome"] for s in fases[com[-1] + 1]["skills"] if s["nome"] not in antes and s["nome"] in pedidas
                      and self.tipo(s["nome"]) == "skill" and self.criavel(s["nome"])]
            podem = [x for x in trocam if self.gem(x)[1] <= nv]
            faltam = [x for x in podem if not self.sk["tenho"].get(x)]
            if faltam:
                nota = tr("A build já não a usa. Fica com ela até teres {x}.", x=tr(" e ").join(faltam))
            elif trocam and not podem:
                nota = tr("A build já não a usa, mas as que a trocam só se usam a partir do nível {n}. Até lá, fica com ela.", n=min(self.gem(x)[1] for x in trocam))
            else:
                continue
            tinha = next(s["supports"] for s in fases[com[-1]]["skills"] if s["nome"] == nome)
            out.append({"nome": nome, "supports": tinha, "gem": self.gem(nome)[0], "pede": 0, "pode": True, "atr": "", "nota": nota})
        return out

    def ajuda_mortes(self):
        """What may be killing the player, from what the app knows: the boss, the lowest resistance and unspent points."""
        out, res, arv = [], self.resist(), self.arvore()
        if b := next(iter(b for b in self.dados["bosses"] if n._z(self.log.morreu_em) in map(n._z, b["zonas"])), None):
            out.append(f"{b['nome']}: {b['como']}")
            res = {k: v for k, v in res.items() if tr(k).lower() in b["dano"].lower()} or res  # if the boss only deals physical damage, it may have been another enemy in the zone
        pior = min(res, key=res.get)
        if self.listas["equipado"] and res[pior] < (75 if self.log.mapas else 30):  # without the gear, the sum means nothing
            runa = next((m["nome"] for m in n.contar_materiais(self.listas["materiais"]) if n.RUNA_RES[pior] in m["nome"]), None)
            out.append(tr("Uma estimativa: a tua resistência mais baixa é {x}, cerca de {v}%.", x=tr(pior).lower(), v=res[pior]) +
                       (" " + tr("Tens uma {r}: põe-na num socket livre de uma armadura.", r=runa) if runa else ""))
        if arv["livres"]:
            out.append(tr("Pontos por gastar na árvore: {n}.", n=arv["livres"]))
        if self.cfg["explicar"]:
            out.append(tr("Para rebolar e fugir de um golpe: barra de espaço, se não a mudaste."))
        out.append(tr("Vê os mods do mapa antes de entrar, e faz um de nível mais baixo.") if self.log.mapas else tr("Se não chegar, sobe um ou dois níveis noutra zona e volta."))
        return out

    def onde_arma(self, arma):
        """Which weapon to look for and where, with the vendors of the current act."""
        classes, out = self.build["armas"] or {arma["classe"]}, []
        magia = classes <= n.SEM_DPS
        base = n.melhor_base(self.bases, classes, self.log.nivel, self.sk["atr"])
        if base and base[1] > arma["nivel"]:
            out.append(tr("Procura uma {x} (nível {n}): branca dá cerca de {d} DPS, com mods dá mais.", x=base[0], n=base[1], d=base[2]))
        if arma["dps"] and not magia:
            out.append(tr("Só compensa se passar os {n} DPS da tua.", n=round(arma["dps"])))
        v = self.dados["vendedores"].get("" if self.log.mapas else str(self.log.ato_max))
        out.append(tr("Vê primeiro {x}, na cidade: o que vende muda quando sobes de nível.", x=v["magia" if magia else "armas"]) if v else
                   tr("Vê os vendedores da cidade: o que vendem muda quando sobes de nível."))
        if v:
            out.append(tr("Com gold a mais, tenta a sorte com {x}: escolhes o tipo de arma e só vês o que saiu depois de pagar.", x=v["sorte"]))
        orbs = sum(m["total"] for m in n.contar_materiais(self.listas["materiais"]) if "Orb of Transmutation" in m["nome"])
        if orbs > sum(i["raridade"] == "Normal" and not i["corrompido"] for i in self.equipados()):
            out.append(tr("Uma branca também serve: usa nela a tua Orb of Transmutation."))
        return " ".join(out)

    def com_tudo(self, vestir, res):
        """Resistances with every new piece on at once: one by one they may look fine and together not."""
        if len(vestir) < 2:
            return ""
        lista = list(self.listas["equipado"])
        for t in [t for k in ("loot", "stash") for t in self.listas[k] if n.ler_item(t)["nome"] in {x[1] for x in vestir}]:
            lista = n.equipar(lista, t, res, self.build)[0]
        fica = n.resistencias([n.ler_item(t) for t in lista], self.bonus(), self.log.ato_max, self.log.mapas)
        return tr("Com tudo vestido ficas com {x}.", x=", ".join(f"{tr(k)} {min(v, 75)}%" for k, v in fica.items()))

    def alertas(self, arv, bon, res, eq, vestir=()):
        out, nv = [], self.log.nivel
        if x := self.outra_classe():
            out.append(["build", x])
        if vestir:
            nomes = ", ".join(dict.fromkeys(x[1] for x in vestir))
            frase = tr("Tens melhor no teu inventário: {x}.", x=nomes) if all(x[2] == "loot" for x in vestir) else tr("Tens melhor à espera no Loot ou no Stash: {x}.", x=nomes)
            out.append(["vestir", frase + (" " + depois if (depois := self.com_tudo(vestir, res)) else "")])
        if self.sk["atr_nos"] < 0 and self.log.nome:  # only known from now on
            self.sk["atr_nos"] = self.nos_atributo()
        if self.sk["atr"] and self.sk["atr_nos"] >= 0 and (gastos := self.nos_atributo() - self.sk["atr_nos"]) > 0:
            out.append(["atributos", tr("Nós Attribute gastos desde que me disseste os teus atributos: {n}. Acerta-os no separador Skills: posso estar a travar uma skill que já podes usar.", n=gastos)])
        if arv["livres"] and arv["proximos"] and not self.outra_classe():
            out.append(["árvore", tr("Pontos por gastar: {n}. O próximo é {x}.", n=arv["livres"], x=arv["proximos"][0]["nome"]), tr("Gasta os teus pontos ({n}): {x}", n=arv["livres"], x=arv["proximos"][0]["nome"])])
        if nv <= 5 and self.listas["materiais"] and self.cfg["principal"] and self.log.nome and self.log.nome != self.cfg["principal"]:
            out.append(["materiais", tr("Personagem nova. Se é de uma liga nova, o baú é outro: limpa os materiais no separador Materiais.")])
        falta = [b for b in bon if not b["feito"] and b["ato"] < self.log.ato_max]
        if falta:
            out.append(["bónus", tr("{n} bónus de atos anteriores por confirmar. Vê o separador Bónus.", n=len(falta))])
        enough = len({i["slot"] for i in eq}) >= 5  # same bar as the first steps
        for e, v in res.items():
            if v < 0 and not self.log.mapas and enough:
                out.append(["resistência", tr("{x} em {v}%. Usa uma runa ou um anel para o pôr acima de 0.", x=tr(e), v=v)])
        if self.log.mapas and eq and (baixas := [f"{tr(k)} {v}%" for k, v in res.items() if v < 75]):
            out.append(["resistência", tr("Em mapas o objetivo é 75%: {x}.", x=", ".join(baixas))])
        arma = next((i for i in eq if i["slot"] == "Arma"), None)
        # from level 65 on, bases are already endgame ones: age no longer tells whether the weapon is bad
        if arma and nv - arma["nivel"] >= 10 and arma["nivel"] < 65 and "Arma" not in [x[0] for x in vestir] and \
                not ((base := n.melhor_base(self.bases, self.build["armas"] or {arma["classe"]}, nv, self.sk["atr"])) and arma["dps"] > base[2] * 2.5):  # good mods beat age
            out.append(["arma", tr("A {x} é de nível {a} e tu és {b}. Está na hora de procurar uma nova ({armas}).", x=arma["nome"], a=arma["nivel"] or 1, b=nv,
                                    armas=n.nome_armas(self.build["armas"] or {arma["classe"]})) + " " + self.onde_arma(arma),
                        tr("Procura arma nova: passa os {n} DPS da tua", n=round(arma["dps"])) if arma["dps"] else tr("Procura uma arma nova nos vendedores")])
        for s, nomes in (("Frasco de vida", tr("vida")), ("Frasco de mana", tr("mana"))):
            fr = next((i for i in eq if i["slot"] == s), None)
            tier = [(4, "Medium"), (10, "Greater"), (16, "Grand"), (23, "Giant"), (30, "Colossal"), (40, "Gargantuan"), (50, "Transcendent"), (60, "Ultimate")]
            bom = [t for t in tier if t[0] <= nv]
            if fr and bom and fr["nivel"] < bom[-1][0]:
                out.append(["frasco", tr("Já podes usar um frasco de {x} {tier} (nível {n}). Vê nos vendedores.", x=nomes, tier=bom[-1][1], n=bom[-1][0]), tr("Compra um frasco de {x} {tier}", x=nomes, tier=bom[-1][1])])
        # 16: the first boots with movement speed in the guide's table of buying levels
        if nv >= 16 and not next((i for i in eq if i["slot"] == "Botas" and i["stats"].get("movimento")), None) and any(i["slot"] == "Botas" for i in eq):
            out.append(["botas", tr("As tuas botas não têm velocidade de movimento. É a melhor troca para fugires de ataques."), tr("Procura botas com velocidade de movimento")])
        onde = self.log.morreu_em if self.log.na_cidade() else self.log.zona  # town is where missing things get sorted out
        # in town, a death already left behind (a level or a new zone since) is old news
        if (mortes := self.log.mortes.get(onde, 0)) >= 3 and not (self.log.na_cidade() and self.log.superou):
            out.append(["mortes", " ".join([tr("Já morreste {n} vezes em {z}.", n=mortes, z=onde), *(self.ajuda_mortes() if onde == self.log.morreu_em else [])])])
        return out

    def resumo(self):
        """Short file with the current state, to read outside the app."""
        arv, res = self.arvore(), self.resist()
        l, p = self.log, arv["proximos"]
        try:
            self.guardar_progresso()
        except OSError:
            registar_erro()
        text = "\n".join([
            tr("# Estado (escrito pela aplicação; não editar)"), "",
            tr("- Atualizado: {x}", x=time.strftime("%Y-%m-%d %H:%M")), tr("- Personagem: {x} ({c}); dados em {p}", x=self.log.nome or "-", c=self.log.classe or "-", p=self.pasta.name), tr("- Nível {n}, ato {a}, zona {z} (nível {nz})", n=l.nivel, a=l.ato_max, z=l.zona, nz=l.nivel_zona),
            tr("- Árvore: {a}/{b} passos da build, {c} pontos livres; ascendência {d}/{e}", a=arv["feitos"], b=arv["total"], c=arv["livres"], d=arv["asc_feitos"], e=arv["asc_total"]),
            tr("- Próximos nós: ") + ", ".join(f"{x['nome']}" + (f" [Weapon Set {x['ws']}]" if x["ws"] else "") for x in p),
            tr("- Nós fora da build: ") + (", ".join(arv["fora"]) or "-"),
            tr("- Resistências estimadas: ") + ", ".join(f"{tr(k)} {min(v, 75)}%" + (f" (+{v - 75})" if v > 75 else "") for k, v in res.items()),
            tr("- Bónus permanentes por confirmar: ") + (", ".join(f"{b['da']} ({b['zona']})" for b in self.bonus() if not b["feito"] and b["ato"] <= l.ato_max) or "-"),
            "- Stash: " + ("; ".join(f"{i['nome']} ({tr(v)})" for _, i, v, _ in self.ver_stash()) or "-"),
            tr("- Skills por tratar: ") + (" ".join(self.tarefas_skills()[0]) or "-"),
            tr("- À espera de atributo: ") + (" ".join(x["t"] for x in self.tarefas_skills()[1]) or "-"),
            tr("- Atributos (escritos à mão ou do Path of Building): ") + (", ".join(f"{k} {v}" for k, v in self.sk["atr"].items()) or "-"),
            tr("- Mortes: {n}", n=sum(l.mortes.values())), ""])
        body = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "", text, count=1)  # without the time it was written
        if body != self.written or not (PASTA / "estado.md").exists():
            try:
                n.gravar(PASTA / "estado.md", text)
                self.written = body
            except OSError:
                registar_erro()

    # -- Path of Building
    def ver_pob(self):
        """Reads the last import the player saved in Path of Building. It only reads files; it never talks to the account or the game."""
        novos = sorted((f.stat().st_mtime, f) for f in POB.rglob("*.xml")) if POB.exists() else []
        novos = [x for x in novos if x[0] > self.cfg["pob"]["visto"]]
        if not novos:
            return
        lido = None
        for quando, f in novos:
            try:
                lido = n.ler_pob(f.read_text(encoding="utf-8"), self.log.nome, self.bases) or lido
            except (n.ET.ParseError, UnicodeDecodeError):
                if time.time() - quando < 10:
                    return  # still being saved: try again next round
            except Exception:  # unknown format: leave everything alone
                registar_erro()
        self.cfg["pob"]["visto"] = novos[-1][0]
        if lido:
            self.aplicar_pob(lido)
        self.guardar_cfg()

    def aplicar_pob(self, lido):
        feito, falta = [], []
        if lido["itens"]:
            antes, livres = list(self.listas["equipado"]), {k: list(self.listas[k]) for k in ("equipado", "loot", "stash")}
            novo = []
            for t in lido["itens"]:  # if already copied from the game and unchanged, the game's text wins
                k, igual = next(((k, x) for k, l in livres.items() for x in l if n.mesmo_item(x, t)), (None, t))
                if k:
                    livres[k].remove(igual)
                novo.append(igual)
            if sorted(novo) != sorted(antes):
                self.guardar_estado_anterior(tr("importação do Path of Building"))
                n.gravar_lista(self.pasta / "inventario.anterior.txt", antes)
                self.listas.update(equipado=novo, loot=livres["loot"], stash=livres["stash"])
                for k in ("equipado", "loot", "stash"):
                    self.gravar_lista(k)
                self.rever_stash()
            feito.append(tr("{n} itens", n=len(novo)))
        else:
            falta.append(tr("itens"))
        if lido["tenho"]:
            n.gravar(self.pasta / "skills.anterior.json", json.dumps(self.sk, ensure_ascii=False, indent=1))
            self.sk["tenho"] = lido["tenho"]
            self.sk["gem"] = {k: min(v, 20) for k, v in lido["gem"].items()}
            feito.append(f"{sum('|' not in k for k in lido['tenho'])} skills")
        else:
            falta.append("skills")
        # without the current tree, Path of Building's sums give too few attributes
        if lido["atr"] and lido["itens"] and lido["nos"] >= len(self.log.passivas):
            self.sk["atr"], self.sk["atr_nos"] = lido["atr"], self.nos_atributo()
            feito.append(", ".join(f"{k} {v}" for k, v in lido["atr"].items()))
        else:
            falta.append(tr("atributos (importa também a árvore)"))
        self.guardar_skills()
        self.cfg["pob"]["msg"] = f"{time.strftime('%Y-%m-%d %H:%M')}: {', '.join(feito) or '-'}." + (" " + tr("Faltou: {x}.", x=", ".join(falta)) if falta else "")
        self.avisar(tr("Atualizado pelo Path of Building"), [", ".join(feito)] + ([tr("Faltou: {x}.", x=", ".join(falta))] if falta else []), "#7fd18b", 7)
        self.resumo()
        self.mudou()

    # -- background loops
    def ciclo_pob(self):
        arranque = time.time() - 86400 + 30  # the first check waits half a minute, so it doesn't slow down opening
        while True:
            time.sleep(2)
            try:
                with self.lock:
                    self.ver_pob()
                    self.ver_builds()
                if self.cfg["atualizar"] and not self.a_atualizar and time.time() - max(self.cfg["procurou"], arranque) > 86400:
                    self.a_atualizar = True
                    threading.Thread(target=self.atualizar, daemon=True).start()
                # every 4 hours; on failure, wait half an hour, then twice as long each time, up to a day
                espera = min(1800 * 2 ** min(self.falhas_precos - 1, 10), 86400) if self.falhas_precos else 0
                if self.cfg["precos"] and not self.a_ver_precos and time.time() > max(self.precos.get("quando", 0) + 14400, self.falhou_precos + espera):
                    self.procurar_precos()
            except Exception:
                registar_erro()

    def lembrar(self):
        """When moving on to a new zone, says once what was left undone in the earlier ones."""
        # the zone just left doesn't count yet: they may only have stepped into one of its caves
        perto = {n._z(z) for z in self.log.zonas[-2:]}
        falta = [b for b in self.bonus() if b["falhou"] and "asc" not in b and b["id"] not in self.lembrados and n._z(b["zona"]) not in perto]
        if falta:
            self.lembrados |= {b["id"] for b in falta}
            self.avisar(tr("Ficou para trás"), [" · ".join(f"{b['zona']}: {b['da']}" for b in falta[:3])] if self.cfg["curtos"] else
                        [f"{b['zona']}: {b['como']} ({b['da']})" for b in falta[:3]] + [tr("Se já fizeste, marca no separador Bónus.")], "#e39a5b", 12, "bonus")

    def novidades(self, ev):
        """What to say on top of the game when the log brings something new."""
        arv = self.arvore()
        if "entrou" in ev and self.log.entrou and self.log.outras:
            self.avisar(tr("Continuas com {x}?", x=self.log.nome), [tr("Se entraste com outra personagem, muda-a no topo da janela.")], "#e6c36a", 9)
        if {"zona", "zona nova"} & set(ev) and not self.log.na_cidade():
            if self.cfg["modo"] == "loja":
                self.mudar_modo("loot")  # otherwise the next pickup would land in the shop
            elif self.cfg["modo"] == "equipado":
                self.mudar_modo("loot")  # if this mode were forgotten on, the next pickup would replace what is being worn
                self.avisar(tr("Voltei a avaliar o que apanhas"), [tr("Para registar o que vestes, muda de modo na cidade.")], CORES["EQUIPAR"], 5)
            if self.listas["loja"]:  # the vendor was left behind
                self.listas["loja"] = []
                self.gravar_lista("loja")
                self.avisar(tr("Saíste da cidade: limpei a lista da loja."), [], CORES["EQUIPAR"], 2)
        if {"zona", "zona nova"} & set(ev) and self.log.na_cidade():
            self.lembrar()  # town is where there is time to stop and go back
        if {"zona", "zona nova"} & set(ev):
            for b in self.bonus():
                if b["aqui"] and not b["feito"]:
                    self.avisar(tr("Nesta zona: {x}", x=b["da"]), [b["como"] + "."] + ([b["onde"]] if b.get("onde") else []), "#e6c36a", 14, "bonus", no_lembrete=True)
            for b in self.bosses_aqui():
                if b["nome"] not in self.bosses_vistos:
                    self.bosses_vistos.add(b["nome"])
                    self.avisar("Boss: " + b["nome"], [b["como"]] + ([b["onde"]] if b.get("onde") else []), "#e0776a", 9, "boss", no_lembrete=True)
        if {"zona", "zona nova"} & set(ev) and self.log.na_cidade():
            ha = [x[3] for x in self.ver()["na_cidade"]]
            if ha and ha != self.cidade_dita:  # coming and going with no change doesn't repeat the message
                self.avisar(tr("Na cidade, por tratar: {n}", n=len(ha)), ha[:3], "#7cc7b2", 12, "cidade", no_lembrete=True)
            self.cidade_dita = ha
        if "nivel" in ev:
            self.rever_stash()
        vezes = self.log.mortes.get(self.log.morreu_em, 0) if "morte" in ev else 0
        if vezes and vezes % 3 == 0:
            ajuda = self.ajuda_mortes()
            # only three lines fit on screen: the rest goes together on the third
            self.avisar(tr("Já morreste {n} vezes em {z}.", n=vezes, z=self.log.morreu_em), ajuda[:2] + [" ".join(ajuda[2:])] if len(ajuda) > 3 else ajuda, "#e0776a", 12, "mortes")
        elif vezes == 1 and self.cfg["explicar"] and (b := next((b for b in self.dados["bosses"] if n._z(self.log.morreu_em) in map(n._z, b["zonas"])), None)):
            self.avisar(b["nome"], self.dados["dicas_bosses"].get(b["nome"], [b["como"]])[:2] + [tr("Para rebolar e fugir de um golpe: barra de espaço, se não a mudaste.")], "#e0776a", 9, "mortes")
        errada = self.outra_classe()
        if errada and "nivel" in ev and self.log.nome not in self.classes_avisadas:
            self.classes_avisadas.add(self.log.nome)
            self.avisar(tr("Esta build não é para a tua personagem."), [errada], "#e0776a", 12)
        if not errada and {"nivel", "pontos"} & set(ev) and arv["livres"] and arv["proximos"]:
            p = arv["proximos"][0]
            if self.cfg["explicar"]:
                self.avisar(tr("Pontos por gastar: {n}", n=arv["livres"]), [tr("Abre a árvore de passivas (tecla P, se não a mudaste) e escolhe {x}. É o círculo aceso no separador Árvore.", x=p["nome"])] +
                            ([tr("Antes, escolhe Weapon Set {ws} no topo da árvore.", ws=p["ws"])] if p["ws"] else []), "#7fd18b", 9, "ponto")
            else:
                self.avisar(tr("Próximo nó: {x}", x=p["nome"]),
                            [(tr("Passo {n} do Weapon Set {ws}.", n=p["num"], ws=p["ws"]) if p["ws"] else tr("Passo {n}.", n=p["num"])) + " " + tr("Pontos por gastar: {n}", n=arv["livres"])], "#7fd18b", 7, "ponto")
        if "nivel" in ev and not errada:
            novas = [s["nome"] for s in self.da_build() if s["pede"] == self.log.nivel and self.criavel(s["nome"])]
            if novas:
                tem = self.reservar()[0]  # the ones a counted gem can already create
                diz = lambda s: tr("Cria {s} com a tua Uncut {tipo} Gem de nível {n}.", s=s, tipo="Spirit" if self.tipo(s) == "spirit" else "Skill", n=tem[s]) if s in tem else self.precisa(s)
                self.avisar(tr("Já tens nível para: {x}", x=", ".join(novas)), [" ".join(map(diz, novas))] if self.cfg["curtos"] else [diz(s) for s in novas], "#7db4e6", 9, "skill")
        self.resumo()
        self.mudou()

    def open_log(self, f):
        """A log found after opening: what is already in it is history, not news."""
        self.log = n.Log(f)
        self.cfg["log"] = str(f)
        self.guardar_cfg()
        self.retomar_log()
        self.log.ler()
        if self.acertar_personagem():
            self.trocou()
        self.resumo()
        self.mudou()

    def log_round(self):
        if jogo := jogo_a_frente():
            self.janela_jogo = jogo[0]
            if not self.log.f.exists() and (f := jogo[1].parent / "logs/Client.txt").exists():
                with self.lock:  # installed outside the usual places
                    self.open_log(f)
        with self.lock:
            if ev := self.log.ler():
                if self.acertar_personagem():
                    self.trocou()  # before the news: they belong to the character now playing
                self.novidades(ev)
            self.ver_cartao()

    def ciclo_log(self):
        while True:
            time.sleep(1)
            try:
                self.log_round()
            except Exception:
                registar_erro()

    def jogo_aberto(self):
        return bool(self.janela_jogo and u32.IsWindow(self.janela_jogo))

    def ciclo_teclas(self):
        antes, seq = {}, u32.GetClipboardSequenceNumber()

        def carregou(nome, agora):
            novo = agora and not antes.get(nome)
            antes[nome] = agora
            return novo

        while True:
            time.sleep(.01 if self.jogo_aberto() else .25)
            try:
                apanhar = carregou("apanhar", premida(TECLAS[self.cfg["apanhar"]]))
                mudar = carregou("mudar", premida(TECLAS[self.cfg["mudar"]]))
                manual = carregou("manual", premida(0x11) and premida(0x43))
                if carregou("esconder", premida(TECLAS[self.cfg["esconder"]])) and jogo_a_frente():  # only changes our own window, nothing goes to the game
                    self.escondido = not self.escondido
                    self.cartao_desde = time.time()
                if not (apanhar or mudar or manual) or not jogo_a_frente():
                    seq = u32.GetClipboardSequenceNumber()  # only the number, not the content
                    continue
                if manual or (apanhar and self.cfg["ativo"]):
                    # for a manual copy the previous round's number counts: the game may have copied already
                    if not manual:
                        if a_usar_modificadores():
                            self.avisar(tr("Larga Ctrl, Alt e Shift e carrega outra vez."), [], "#c96a5a", 2)
                            continue
                        copiar_item()
                    # the number changes even if the text is the same: that is how repeated gems count
                    fim = time.time() + .5
                    while u32.GetClipboardSequenceNumber() == seq and time.time() < fim:
                        time.sleep(.01)
                    time.sleep(.02)
                    copiou = u32.GetClipboardSequenceNumber() != seq and jogo_a_frente()  # not what another window copied
                    try:
                        self.receber(ler_clipboard() if copiou else "")
                    except Exception:  # silence would look like the button stopped working
                        registar_erro()
                        self.avisar(tr("Não consegui ler este item."), [tr("O erro ficou em errors.log, na pasta dos dados.")], "#e0776a", 6)
                    seq = u32.GetClipboardSequenceNumber()
                    antes["manual"] = premida(0x11) and premida(0x43)
                elif mudar and self.cfg["ativo"]:
                    with self.lock:
                        self.mudar_modo(MODOS[(MODOS.index(self.cfg["modo"]) + 1) % len(MODOS)])
            except Exception:
                registar_erro()


def abrir_janela():
    url = f"http://127.0.0.1:{PORTA}/?k={CHAVE}"
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        exe = Path(base) / "Microsoft/Edge/Application/msedge.exe"
        if exe.exists():
            subprocess.Popen([str(exe), f"--app={url}", "--window-size=1180,820"])
            return
    webbrowser.open(url)


def pedir(caminho, espera=1, **k):
    """Talks to a copy that is already open; None if there is none or it predates this function."""
    k["headers"] = {"X-Key": CHAVE, **k.get("headers", {})}
    try:  # never through a proxy: it's this computer
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(f"http://127.0.0.1:{PORTA}{caminho}", **k), timeout=espera) as r:
            return r.read().decode()
    except OSError:
        return None


def main():
    if outros := set(sys.argv[1:]) - {"--no-keys", "--no-window"}:  # a mistyped --no-keys must not start listening to the mouse
        sys.exit(f"Unknown option: {' '.join(sorted(outros))}")
    try:
        aberta = pedir("/api/versao")
        if aberta and not aberta.isdigit():
            raise RuntimeError(f"Port {PORTA} is used by another program / A porta {PORTA} está ocupada por outro programa")
        if aberta == CODIGO:  # already open: show the window and leave
            if pedir("/api/arvore", espera=10) is None:  # refused: it has another key
                raise RuntimeError("Another Windows user has Portal Gremlin open / Outro utilizador do Windows tem o Portal Gremlin aberto")
            abrir_janela()
            return
        if aberta:  # older version: close it and carry on with the new one
            pedir("/api/sair", data=b"{}", headers={"X-Gremlin": "1"})
            fim = time.time() + 10
            while pedir("/api/versao") and time.time() < fim:
                time.sleep(.2)
            if pedir("/api/versao"):  # it has another key: it was opened from another folder, with other data
                raise RuntimeError("Portal Gremlin is already open from another folder. Close it first (Options, Close everything). / "
                                   "O Portal Gremlin já está aberto a partir de outra pasta. Fecha-o primeiro (Opções, Fechar tudo).")
        try:
            srv = servidor()  # the port first: of two copies opened at once, only one ever touches the files
        except OSError:  # the other copy has the port but is still reading the game's log
            fim = time.time() + 30
            while not (aberta := pedir("/api/versao")) and time.time() < fim:
                time.sleep(.5)
            if aberta != CODIGO:
                raise
            abrir_janela()
            return
        app = srv.app = App()
        teclas = [app.ciclo_teclas] if "--no-keys" not in sys.argv and so_eu() else []
        if "--no-keys" not in sys.argv and not teclas:
            app.avisar(tr("Os botões do rato estão noutra janela do Portal Gremlin"), [tr("Nesta, o Mouse 5 não responde. Fecha a outra e abre esta outra vez.")], "#e0776a", 8)
        for alvo in (srv.serve_forever, app.ciclo_log, app.ciclo_pob, *teclas):
            threading.Thread(target=alvo, daemon=True).start()
        if "--no-window" not in sys.argv:
            abrir_janela()
        elif sys.stdout:  # test copies: the address carries the key
            print(f"http://127.0.0.1:{PORTA}/?k={CHAVE}", flush=True)
        avisos(app)
        with a_copiar:  # don't end in the middle of the shortcut
            pass
    except Exception as e:
        registar_erro()
        u32.MessageBoxW(None, f"Could not start / Não consegui abrir:\n\n{type(e).__name__}: {e}\n\n{PASTA / 'errors.log'}", "Portal Gremlin", 0x10)
        sys.exit(1)


if __name__ == "__main__":
    main()
