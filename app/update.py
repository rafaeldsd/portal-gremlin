"""Updates the game data (gems, tree nodes, bases) from Path of Building (PoE2), a public project under the MIT licence.

The app runs this on its own, in another process at low priority: python update.py <data folder> <current version>
To update the repository's files: python update.py --repo

Security: it only asks two fixed GitHub addresses for files, with a size limit. The files are read as text and
never run. The result only replaces the previous one if it is complete.
"""
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

AQUI = Path(__file__).resolve().parent
VERSAO = re.search(r'VERSAO = "([^"]+)"', (AQUI / "config.py").read_text(encoding="utf-8"))[1]  # without importing: config creates folders
AGENTE = {"User-Agent": f"portal-gremlin/{VERSAO} (+https://github.com/rafaeldsd/portal-gremlin)"}  # same as in network.py
# how many entries have each of these, so a renamed field in their files doesn't pass as "no requirements"
CONTEUDO = {"gems": (lambda g: any(g["pede"]), lambda g: g["nivel"], lambda g: g.get("spirit")), "posicoes": (lambda p: p[3],)}
POB = Path(os.environ.get("POB_PASTA") or Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)")
API = "https://api.github.com/repos/PathOfBuildingCommunity/PathOfBuilding-PoE2/"
RAW = "https://raw.githubusercontent.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/"
MAX_FICHEIRO, MAX_TOTAL = 12_000_000, 60_000_000
UTEIS = {"melee", "spell", "attack", "projectile", "minion", "fire", "cold", "lightning", "chaos", "physical", "totem", "warcry"}
# our name for each set of data -> its file in game/
FICHEIROS = {"gems": "gems", "nos": "nodes", "ligacoes": "links", "bases": "bases", "posicoes": "positions", "imagens": "images"}
CLASSES = {"Staff": "Staves", "Quarterstaff": "Quarterstaves", "Focus": "Foci"}


def numero(v):
    """"v0.28.1" -> (0, 28, 1); () if it isn't a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v or ""))
    return tuple(map(int, m.groups())) if m else ()


# ---------- where the files come from: each source has listar(folder) and ler(file) ----------
class Local:
    def __init__(self, pasta=POB):
        self.pasta = Path(pasta)
        f = self.pasta / "manifest.xml"
        m = re.search(r'<Version [^>]*number="([\d.]+)"', f.read_text(encoding="utf-8", errors="replace")) if f.exists() else None
        self.versao = m[1] if m else ""

    def listar(self, pasta):
        return [p.name for p in (self.pasta / pasta).iterdir()]

    def ler(self, f):
        return (self.pasta / f).read_text(encoding="utf-8")


class GitHub:
    def __init__(self):
        self.total = 0
        self.versao = str(json.loads(self._pedir(API + "releases/latest")).get("tag_name", ""))
        if not numero(self.versao):
            raise ValueError("unknown version")

    def _pedir(self, url):
        r = urllib.request.Request(url, headers=AGENTE)
        with urllib.request.urlopen(r, timeout=20) as h:
            if urlsplit(h.url)[:2] != urlsplit(url)[:2]:
                raise ValueError("unexpected address")
            dados = h.read(MAX_FICHEIRO + 1)
        self.total += len(dados)
        if len(dados) > MAX_FICHEIRO or self.total > MAX_TOTAL:
            raise ValueError("file too large")
        return dados.decode("utf-8")

    def listar(self, pasta):
        return [str(x["name"]) for x in json.loads(self._pedir(f"{API}contents/src/{pasta}?ref={self.versao}"))]

    def ler(self, f):
        return self._pedir(f"{RAW}{self.versao}/src/{quote(f)}")


# ---------- reading ----------
def campo(bloco, nome):
    m = re.search(r"\b" + nome + r' = "?([^",\n]+)', bloco)
    return m and m[1]


def lua(fonte, pasta):
    return [fonte.ler(f"{pasta}/{x}") for x in sorted(fonte.listar(pasta)) if re.fullmatch(r"[\w -]+\.lua", x)]


def spirit_por_nivel(fonte):
    out = {}
    for t in lua(fonte, "Data/Skills"):
        for b in re.split(r'(?m)^skills\["', t)[1:]:
            r = {int(a): int(float(s)) for a, s in re.findall(r"\[(\d+)\] = \{[^\n]*?spiritReservationFlat = ([\d.]+)", b)}
            if r:
                out[b[:b.index('"')]] = r
    return out


def gems(fonte):
    out, spirit = {}, spirit_por_nivel(fonte)
    for b in re.split(r'(?m)^\t\["', fonte.ler("Data/Gems.lua"))[1:]:
        tags = set(re.findall(r"(\w+) = true", re.search(r"tags = \{(.*?)\}", b, re.S)[1]))
        tipo = "support" if "support" in tags else "spirit" if "persistent" in tags else "skill"
        nivel = int(campo(b, "Tier") or 0)
        g = {"nome": re.search(r'name = "([^"]*)"', b)[1], "tipo": tipo, "nivel": nivel,
             "pede": [int(campo(b, "req" + a) or 0) for a in ("Str", "Dex", "Int")], "tags": sorted(UTEIS & tags)}
        armas = re.search(r'weaponRequirements = "([^"]*)"', b)
        if armas and armas[1] and tipo == "skill":
            g["armas"] = armas[1].split(", ")
        gasta = spirit.get(campo(b, "grantedEffectId"), {}).get(1 if tipo == "support" else max(nivel, 1))
        if gasta:
            g["spirit"] = gasta
        out[re.search(r'gameId = "([^"]*)"', b)[1].rsplit("/", 1)[1]] = g
    return out


def arvore(fonte):
    versao = max((p for p in fonte.listar("TreeData") if re.fullmatch(r"\d+_\d+", p)), key=lambda p: tuple(map(int, p.split("_"))))
    return json.loads(fonte.ler(f"TreeData/{versao}/tree.json"))


def ligacoes(t):
    """Which nodes touch: {node: [neighbours]}, each link once. Plus "*inicio" (starting nodes) and "*notavel" (notables)."""
    nome = {k: str(x["stringId"]) for k, x in t["nodes"].items() if x.get("stringId")}
    out = {"*inicio": sorted(nome[k] for k, x in t["nodes"].items() if k in nome and (x.get("classesStart") or x.get("isAscendancyStart"))),
           "*notavel": sorted(nome[k] for k, x in t["nodes"].items() if k in nome and (x.get("isNotable") or x.get("isKeystone")))}
    for k, x in t["nodes"].items():  # "*Warrior", "*Warrior1" and "*Titan": the node where each class starts
        for c in t["classes"] if k in nome and x.get("classesStart") else []:
            if c["name"] in x["classesStart"]:
                out.update({"*" + str(y): [nome[k]] for y in (c["name"], *(z for a in c["ascendancies"] for z in (a.get("internalId"), a.get("name")) if z))})
    for k, x in t["nodes"].items():
        if k in nome and (v := sorted({nome[str(c["id"])] for c in x.get("connections", []) if str(c["id"]) in nome})):
            out[nome[k]] = v
    return out


def nos(t):
    out = {str(x["stringId"]): str(x["name"]) for x in t["nodes"].values() if x.get("stringId") and x.get("name")}
    out.update({"asc:" + str(a["internalId"]): str(a["name"]) for c in t["classes"] for a in c["ascendancies"] if a.get("internalId")})
    return out


def posicoes(t):
    """Where each node is on the tree drawing and what it gives: {node: [x, y, type, [effects]]}. Type: 0 small, 1 notable, 2 keystone, 3 jewel."""
    c, out = t["constants"], {}
    for x in t["nodes"].values():
        if not x.get("stringId") or not x.get("group"):
            continue
        g, o = t["groups"][x["group"] - 1], x["orbit"]
        a, r = c["orbitAnglesByOrbit"][o][x["orbitIndex"]], c["orbitRadii"][o]
        out[str(x["stringId"])] = [round(g["x"] + math.sin(a) * r), round(g["y"] - math.cos(a) * r),
                                   2 if x.get("isKeystone") else 1 if x.get("isNotable") else 3 if x.get("isJewelSocket") else 0,
                                   [str(s).replace("\n", " ") for s in x.get("stats", [])]]
    return out


def imagens():
    """{name: file} of the item and skill pictures ("skill:Name"), from RePoE. Only used for the repository."""
    def ler(f):
        r = urllib.request.Request(f"https://repoe-fork.github.io/poe2/{f}.min.json", headers=AGENTE)
        with urllib.request.urlopen(r, timeout=60) as h:
            return json.loads(h.read(MAX_FICHEIRO)).values()
    fora = re.compile(r"_OLD|Quest|Hidden|Heist|Microtransaction|Pantheon|Instance|Incursion|Convention|Trap|Delve|Incubator|GiftBox|Atlas")
    out, limpo = {}, lambda f: re.sub(r"^Art/|\.dds$", "", f)
    for x in sorted(ler("base_items"), key=lambda x: x["release_state"] == "released"):  # for repeated names, the one in the game wins
        f = (x.get("visual_identity") or {}).get("dds_file")
        if x["name"] and f and not fora.search(x["item_class"]) and "[" not in x["name"]:
            out[x["name"]] = limpo(f)
    for x in ler("uniques"):
        if not x["is_alternate_art"]:
            out[x["name"]] = limpo(x["visual_identity"]["dds_file"])
    for x in ler("skill_gems"):
        if x.get("icon_dds_file") and x["gem_type"] != "support":
            out["skill:" + x["base_item"]["display_name"]] = limpo(x["icon_dds_file"])
    return out


def bases(fonte):
    out = {}
    for t in lua(fonte, "Data/Bases"):
        for b in re.split(r"(?m)^itemBases\[", t)[1:]:
            nome, tipo = re.search(r'name = "([^"]+)"', b), re.search(r'\btype = "([^"]+)"', b)
            if not nome or not tipo:
                continue
            num = lambda k: float(m[1]) if (m := re.search(k + r" = ([\d.]+)", b)) else 0
            classe = CLASSES.get(tipo[1], tipo[1] + "s")
            if "weapon = {" in b:
                out[nome[1]] = [classe, num("PhysicalMin"), num("PhysicalMax"), num("AttackRateBase"),
                                [int(num(r"\b" + k)) for k in ("level", "str", "dex", "int")]]
            elif "flask = {" in b and (num("life") or num("mana")):
                out[nome[1]] = ["Life Flasks" if num("life") else "Mana Flasks", num("life") or num("mana")]
            elif re.search(r"Shield|Buckler|Targe|Focus|Quiver", tipo[1]):
                out[nome[1]] = [classe]
    return out


def gerar(fonte):
    t = arvore(fonte)
    d = {"gems": gems(fonte), "nos": nos(t), "ligacoes": ligacoes(t), "bases": bases(fonte), "posicoes": posicoes(t)}
    for k, v in d.items():  # if their format changes, the read comes back almost empty: better old data than missing data
        f = AQUI / "game" / f"{FICHEIROS[k]}.json"
        antes = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        if len(v) < len(antes) * .8:
            raise ValueError(f"{k}: only {len(v)} of {len(antes)}")
        for tem in CONTEUDO.get(k, ()):
            a, b = (sum(bool(tem(x)) for x in y.values()) for y in (antes, v))
            if b < a * .8:
                raise ValueError(f"{k}: content missing, {b} of {a}")
    return d


def gravar(f, texto):
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8", newline="\n")
    os.replace(tmp, f)


def procurar(atual):
    """The source that is newer than the current version, or None. Installed Path of Building first: it needs no internet."""
    perto = Local()
    if numero(perto.versao) > numero(atual):
        return perto
    longe = GitHub()
    return longe if numero(longe.versao) > numero(atual) else None


def main(args):
    if args == ["--repo"]:
        fonte = Local()
        if not fonte.versao:
            sys.exit(f"Path of Building not found in {POB}")
        dados = gerar(fonte) | {"imagens": imagens()}
        f = AQUI / "game/images.json"
        if f.exists() and len(dados["imagens"]) < len(json.loads(f.read_text(encoding="utf-8"))) * .8:
            sys.exit("Too few pictures: RePoE's format may have changed")
        for k, d in dados.items():
            linhas = ",\n".join(f" {json.dumps(x, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for x, v in sorted(d.items()))
            gravar(AQUI / "game" / f"{FICHEIROS[k]}.json", "{\n" + linhas + "\n}\n")
            print(k, len(d))
        gravar(AQUI / "game/version.json", json.dumps({"dados": fonte.versao}) + "\n")
        return
    pasta, atual = Path(args[0]), args[1]
    fonte = procurar(atual)
    if fonte:
        versao = ".".join(map(str, numero(fonte.versao)))
        falhou, marca = pasta / "update-failed.txt", f"{versao} {VERSAO}"
        # a version this app can't read is not downloaded again every day
        if "--force" not in args and falhou.exists() and falhou.read_text(encoding="utf-8") == marca:
            sys.exit(2)
        try:
            d = gerar(fonte)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            gravar(falhou, marca)
            raise
        gravar(pasta / "jogo.json", json.dumps({"dados": versao, **d}, ensure_ascii=False))
        print(versao)


if __name__ == "__main__":
    main(sys.argv[1:])
