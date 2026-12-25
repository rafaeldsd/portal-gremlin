"""Regras do Portal Gremlin: ler itens, log e build, e decidir o que fazer. Sem janelas nem teclas."""
import hashlib
import json
import os
import re
from functools import lru_cache
import xml.etree.ElementTree as ET
from pathlib import Path

SEP = "====="

# ---------- línguas ----------
# O português está no código; linguas/<código>.json traduz cada frase. Frase sem tradução fica em português.
TEXTOS = {}


def usar_lingua(f):
    """f = ficheiro da língua, ou None para português."""
    TEXTOS.clear()
    if f:
        TEXTOS.update(json.loads(Path(f).read_text(encoding="utf-8")))


def tr(frase, **v):
    frase = TEXTOS.get(frase, frase)
    return frase.format(**v) if v else frase


def corta(s, maximo):
    """Encurta uma frase para caber por cima do jogo, sem partir palavras."""
    return s if len(s) <= maximo else s[:maximo].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def traduzir(x):
    """Traduz as frases dentro de listas e dicionários; as chaves e as teclas, que se gravam e comparam, não mudam."""
    if isinstance(x, dict):
        return {k: v if k in ("teclas_jogo", "barra") else traduzir(v) for k, v in x.items()}
    if isinstance(x, list):
        return [traduzir(v) for v in x]
    return tr(x) if isinstance(x, str) else x


MATERIAIS = {"Stackable Currency", "Uncut Skill Gems", "Uncut Support Gems", "Uncut Spirit Gems",
             "Augment", "Support Gems", "Skill Gems", "Spirit Gems", "Omens", "Essences", "Runes", "Soul Cores"}
SLOTS = {"Two Hand Maces": "Arma", "Body Armours": "Peito", "Helmets": "Capacete", "Gloves": "Luvas",
         "Boots": "Botas", "Belts": "Cinto", "Rings": "Anel", "Amulets": "Amuleto",
         "Life Flasks": "Frasco de vida", "Mana Flasks": "Frasco de mana", "Charms": "Charm"}
ARMAS = {"Two Hand Maces", "One Hand Maces", "One Hand Swords", "Two Hand Swords", "One Hand Axes", "Two Hand Axes", "Daggers",
              "Claws", "Spears", "Flails", "Bows", "Crossbows", "Quarterstaves", "Staves", "Wands", "Sceptres",
              "Talismans", "Traps"}
SEM_DPS = {"Wands", "Staves", "Sceptres"}  # valem pelos feitiços, não pelo dano da arma
NOME_ARMA = {"Two Hand Maces": "maça de duas mãos", "One Hand Maces": "maça de uma mão", "Two Hand Swords": "espada de duas mãos",
             "One Hand Swords": "espada de uma mão", "Two Hand Axes": "machado de duas mãos", "One Hand Axes": "machado de uma mão",
             "Bows": "arco", "Crossbows": "besta", "Spears": "lança", "Daggers": "adaga", "Claws": "garra", "Flails": "mangual"}
DUAS_MAOS = {"Two Hand Maces", "Two Hand Swords", "Two Hand Axes", "Bows", "Crossbows", "Quarterstaves", "Staves", "Talismans"}
ESCUDOS = {"Bucklers", "Targes", "Foci", "Quivers"}  # e tudo o que acabe em "Shields"
LUGARES = {"Anel": 2, "Charm": 6}  # charms: o máximo do jogo; quantos a pessoa tem depende do cinto e das missões
ORDEM = ["Arma", "Escudo", "Capacete", "Peito", "Luvas", "Botas", "Cinto", "Amuleto", "Anel",
         "Frasco de vida", "Frasco de mana", "Charm"]
LIXO = ("SALVAGE", "DISENCHANT", "VENDER")
GUARDAVEIS = ("GUARDAR", "TALVEZ", "VER PREÇO")  # os veredictos que mandam ficar com o item
ELEM = {"Fire": "Fogo", "Cold": "Frio", "Lightning": "Raio", "Chaos": "Caos"}


# ---------- itens ----------
RE_LOCAL = re.compile(r"\d+% increased (Physical Damage|Attack Speed|Armour|Evasion|Energy Shield|Critical Hit Chance$)|"
                      r"\+[\d.]+%? to (Armour|Evasion Rating|maximum Energy Shield|Critical Hit Chance)$|Adds \d+ to \d+ \w+ Damage$")

def e_item(t):
    return bool(re.match(r"\ufeff?\s*(Item Class|Rarity):", t or ""))


def _num(s):
    return float(s.replace(",", "."))


def ler_item(texto):
    """Cópia por cima: quem chama pode trocar campos sem estragar a versão guardada."""
    return dict(_ler_item(texto))


@lru_cache(maxsize=2048)  # o mesmo texto é lido muitas vezes por segundo a cada mudança
def _ler_item(texto):
    linhas = [l.strip().replace("\u200b", "") for l in texto.strip().lstrip("\ufeff").splitlines()]
    it = {"classe": "", "raridade": "", "nome": "", "base": "", "nivel": 0, "sockets": 0, "qualidade": 0,
          "pilha": 1, "por_identificar": False, "falta_atributo": [], "dps": 0.0, "stats": {}, "runas": {},
          "recupera": 0.0, "critico": 0.0, "ilvl": 0, "pede": {}, "mods": [], "todos": [], "afixos": 0, "tiers": [], "outros": []}
    cab = []
    for l in linhas:
        if l.startswith("---"):
            break
        if l.startswith("Item Class:"):
            it["classe"] = l.split(":", 1)[1].strip()
        elif l.startswith("Rarity:"):
            it["raridade"] = l.split(":", 1)[1].strip()
        elif l:
            cab.append(l)
    it["nome"] = cab[0] if cab else "?"
    it["base"] = cab[1] if len(cab) > 1 else ""

    fis = ele = aps = 0.0
    inc = inc_runa = ele_runa = 0.0  # para saber o dano da arma sem as runas
    no_mod, dono = False, None

    def soma(alvo, k, v):
        alvo[k] = alvo.get(k, 0) + v

    for l in linhas:
        if l == "Unidentified":
            it["por_identificar"] = True
        if l.startswith("{"):
            no_mod = True
            m = re.search(r"\(Tier: (\d+)\)", l)
            # todos = [texto, tier, "P" prefixo, "S" sufixo ou "" implícito]; um afixo pode ter duas linhas
            dono = [int(m[1]) if m else 0, "P" if "Prefix" in l else "S" if "Suffix" in l else ""]
            it["afixos"] += (afixo := l.startswith(("{ Prefix", "{ Suffix")))
            if afixo and (m := re.search(r"\(Tier: (\d+)\)", l)):
                it["tiers"].append(int(m[1]))
            continue
        if l.startswith("---"):
            no_mod, dono = False, None
        e_runa = l.endswith("(rune)")
        # "24(20-30)" -> "24"; o intervalo só interessa ao jogador
        c = re.sub(r"(?<=\d)\(-?[\d.,]+-[\d.,]+\)", "", l).replace("(rune)", "").split(" — ")[0]
        preso = "(fractured)" in c
        c = re.sub(r" \((fractured|crafted|desecrated|enchant)\)$", "", c.strip())
        if dono and c and not c.startswith("(") and not e_runa:
            it["todos"].append([c, *dono, preso])  # preso = fraturado
        if m := re.match(r"(\d+)% increased Physical Damage$", c):
            inc, inc_runa = inc + int(m[1]) * (not e_runa), inc_runa + int(m[1]) * e_runa
        elif e_runa and (m := re.match(r"Adds (\d+) to (\d+) (?:Fire|Cold|Lightning|Chaos) Damage$", c)):
            ele_runa += (int(m[1]) + int(m[2])) / 2
        if m := re.match(r"Quality: \+(\d+)%", c):
            it["qualidade"] = int(m[1])
        elif m := re.match(r"Sockets: (.+)", c):
            it["sockets"] = len(m[1].split())
        elif m := re.match(r"Stack Size: ([\d.,\s]+)/", c):
            it["pilha"] = int(re.sub(r"\D", "", m[1]))
        elif c.startswith("Requires:"):
            if m := re.search(r"Level (\d+)", c):
                it["nivel"] = int(m[1])
            it["pede"] = {b: int(a) for a, b in re.findall(r"(\d+)(?: \(\w+\))? (Str|Dex|Int)", c)}
            it["falta_atributo"] = [f"{a} {b}" for a, b in re.findall(r"(\d+) \(unmet\) (Str|Dex|Int)", c)]
        elif m := re.match(r"(Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage: (.+)", c):
            med = sum((_num(a) + _num(b)) / 2 for a, b in re.findall(r"(\d+)-(\d+)", m[2]))
            if m[1] == "Physical":
                fis += med
            else:
                ele += med
        elif m := re.match(r"Item Level: (\d+)", c):
            it["ilvl"] = int(m[1])
        elif m := re.match(r"Critical Hit Chance: ([\d.,]+)%", c):
            it["critico"] = _num(m[1])
        elif m := re.match(r"Attacks per Second: ([\d.,]+)", c):
            aps = _num(m[1])
        elif m := re.match(r"(Armour|Evasion Rating|Energy Shield): (\d+)", c):
            soma(it["stats"], {"Armour": "armadura", "Evasion Rating": "evasao", "Energy Shield": "es"}[m[1]], int(m[2]))
        elif m := re.match(r"Recovers ([\d.,]+)", c):
            it["recupera"] = _num(m[1])
        else:
            alvo = it["runas"] if e_runa else it["stats"]
            achou = True
            if m := re.match(r"([+-]\d+) to maximum Life$", c):
                soma(alvo, "vida", int(m[1]))
            elif m := re.match(r"([+-]\d+) to maximum Mana$", c):
                soma(alvo, "mana", int(m[1]))
            elif m := re.match(r"([+-]\d+)% to (.+?) Resistances?$", c):
                quais = list(ELEM)[:3] if "all" in m[2] else [e for e in ELEM if e in m[2]]
                for e in quais:
                    soma(alvo, ELEM[e], int(m[1]))
            elif m := re.match(r"([+-]\d+) to (.+)", c):
                if m[2] == "all Attributes":
                    for a in ("Strength", "Dexterity", "Intelligence"):
                        soma(alvo, a, int(m[1]))
                elif m[2] in ("Strength", "Dexterity", "Intelligence"):
                    soma(alvo, m[2], int(m[1]))
                elif m[2] == "Spirit":
                    soma(alvo, "spirit", int(m[1]))
                elif "Level of all Melee" in m[2] or m[2] == "Level of all Skills":
                    soma(alvo, "niveis de melee", int(m[1]))
                elif x := re.match(r"Level of all (Projectile|Spell|Minion) Skills$", m[2]):
                    soma(alvo, "niveis de " + x[1].lower(), int(m[1]))
                else:
                    achou = False
            elif m := re.match(r"(\d+)% increased Movement Speed", c):
                soma(alvo, "movimento", int(m[1]))
            elif (m := re.match(r"(\d+)% increased Attack Speed", c)) and not aps:
                soma(alvo, "vel. de ataque", int(m[1]))
            elif m := re.match(r"Adds (\d+) to (\d+) (\w+) damage to Attacks", c, re.I):
                soma(alvo, "dano fisico" if m[3] == "Physical" else "dano elemental", (int(m[1]) + int(m[2])) / 2)
            elif m := re.match(r"([\d.,]+) Life Regeneration per second", c):
                soma(alvo, "regen de vida", _num(m[1]))
            elif m := re.match(r"Leeche?s? ([\d.,]+)% of Physical.* as (Life|Mana)", c, re.I):
                soma(alvo, "leech", _num(m[1]))
            else:
                achou = False
            if achou:
                it["mods"].append(c)
            elif no_mod and not e_runa and not c.startswith("(") and "Light Radius" not in c:
                it["outros"].append(c)
    it["texto"] = texto.strip()
    it["corrompido"] = bool(re.search(r"(?m)^(Twice )?Corrupted$", it["texto"]))
    it["n_runas"] = sum(l.endswith("(rune)") for l in linhas)
    it["dps"] = round((fis + ele) * aps, 1)
    it["dps_fis"] = round(fis * aps, 1)
    # shortcut: dano físico fixo dado por uma runa fica na conta; tratar dele se aparecerem runas dessas
    sem = fis * (100 + inc) / (100 + inc + inc_runa)
    it["dps_sem_runas"], it["dps_fis_sem_runas"] = round((sem + max(ele - ele_runa, 0)) * aps, 1), round(sem * aps, 1)
    cl = it["classe"]
    it["slot"] = "Escudo" if cl in ESCUDOS or cl.endswith("Shields") else "Arma" if cl in ARMAS else SLOTS.get(cl, "")
    it["material"] = cl in MATERIAIS
    if it["slot"] not in ("Anel", "Amuleto", "Cinto"):  # numa arma ou armadura, estes já estão nos números do topo do item
        it["outros"] = [x for x in it["outros"] if not RE_LOCAL.match(x)]
    return it


PESOS_BASE = {"vida": 1, "Fogo": 1.2, "Frio": 1.2, "Raio": 1.2, "Caos": .5, "armadura": .25, "evasao": .08, "es": .4,
         "Strength": .6, "Dexterity": .2, "Intelligence": .2, "mana": .2, "movimento": 4, "vel. de ataque": 4,
         "dano fisico": 6, "dano elemental": 3, "niveis de melee": 60, "niveis de projectile": 0, "niveis de spell": 0, "niveis de minion": 0, "spirit": 1, "regen de vida": 2, "leech": 5}
# shortcut: um só conjunto de pesos, o da build aberta; passar por parâmetro se algum dia houver duas ao mesmo tempo
PESOS = dict(PESOS_BASE)


def a_vinte(it):
    """Quanto sobe o dano físico de uma arma se a qualidade for a 20%."""
    return 1.2 / (1 + it["qualidade"] / 100) if it["qualidade"] < 20 and not it.get("corrompido") else 1


def com_vinte(it):
    """Os pontos de uma arma com a qualidade a 20%, para comparar armas em pé de igualdade."""
    x, d = a_vinte(it), it["dps_fis"]
    return pontos(it | {"dps_fis": d * x, "dps": it["dps"] - d + d * x})


def com_runas(it):
    """O que o item dá tal como está, com as runas que já tem."""
    return {k: it["stats"].get(k, 0) + it["runas"].get(k, 0) for k in {**it["stats"], **it["runas"]}}


def pontos(it, resist=None, runas=True):
    """Valor do item para esta build, com as runas que tem ou sem elas."""
    if it["slot"] == "Arma":
        # o guia dá prioridade ao dano físico
        dps, fis = (it["dps"], it["dps_fis"]) if runas else (it["dps_sem_runas"], it["dps_fis_sem_runas"])
        # shortcut: 5% por nível é o mínimo que os dados do jogo mostram (vai até 10%); o crítico conta com o bónus normal de +100%
        niveis = sum(v for k, v in (com_runas(it) if runas else it["stats"]).items() if k.startswith("niveis de") and PESOS.get(k))
        return (fis + .7 * (dps - fis)) * 1.05 ** niveis * (1 + it["critico"] / 100)
    if it["slot"].startswith("Frasco"):
        return it["recupera"]
    total = 0
    # shortcut: a armadura que uma runa aumenta em % continua contada; o valor dela é pequeno
    for k, v in (com_runas(it) if runas else it["stats"]).items():
        p = PESOS.get(k, 0)
        if resist and k in ("Fogo", "Frio", "Raio"):
            p *= 1.8 if resist[k] < 0 else 1.4 if resist[k] < 30 else 1 if resist[k] < 75 else .2
        total += p * v
    return total


MOSTRAR = {"es": "energy shield", "evasao": "evasão", "dano fisico": "dano físico", "niveis de melee": "nível de skills melee",
           "niveis de projectile": "nível de skills projectile", "niveis de spell": "nível de skills spell", "niveis de minion": "nível de skills minion", "spirit": "Spirit"}


def diferencas(novo, velho):
    out = []
    if novo["slot"] == "Arma":
        out.append(f"{novo['dps'] - velho['dps']:+.0f} DPS ({velho['dps']:.0f} → {novo['dps']:.0f})")
        if any(x["dps"] - x["dps_fis"] >= 1 for x in (novo, velho)):
            out.append(tr("{d} DPS físico", d=f"{novo['dps_fis'] - velho['dps_fis']:+.0f}"))
        if abs(d := novo["critico"] - velho["critico"]) >= .5:
            out.append(tr("{d}% de crítico", d=f"{d:+.1f}"))
    if novo["slot"].startswith("Frasco"):
        return [tr("recupera {a} → {b}", a=round(velho["recupera"]), b=round(novo["recupera"]))]
    a, b = com_runas(novo), com_runas(velho)
    for k in PESOS:
        d = a.get(k, 0) - b.get(k, 0)
        if abs(d) >= 1:
            out.append(f"{d:+.0f} {tr(MOSTRAR.get(k, k))}")
    return out


def trocado(meus, resist=None):
    """Dos que estão no mesmo lugar, o que sai. É só aqui que se escolhe, para o item comparado ser o que sai mesmo."""
    return min(meus, key=lambda e: pontos(e, resist))


def comparar(it, equipados, resist=None):
    """O item lado a lado com o que ele trocaria: (item equipado, [[o quê, novo, equipado]]), ou None se não há com que comparar."""
    meus = [e for e in equipados if it["slot"] and e["slot"] == it["slot"]]
    if len(meus) < LUGARES.get(it["slot"], 1) or it["slot"] == "Charm" or it["por_identificar"] or it["classe"] in SEM_DPS or any(e["texto"] == it["texto"] for e in meus):
        return None
    meu = trocado(meus, resist)
    if it["slot"] == "Arma":
        linhas = [["DPS", round(it["dps"]), round(meu["dps"])]]
        if any(x["dps"] - x["dps_fis"] >= 1 for x in (it, meu)):
            linhas += [[tr("DPS físico"), round(it["dps_fis"]), round(meu["dps_fis"])], [tr("DPS elemental"), round(it["dps"] - it["dps_fis"]), round(meu["dps"] - meu["dps_fis"])]]
        if it["critico"] and meu["critico"] and abs(it["critico"] - meu["critico"]) >= .5:
            linhas.append([tr("% de crítico"), it["critico"], meu["critico"]])
        return meu, linhas + _lado_a_lado(it, meu)
    if it["slot"].startswith("Frasco"):
        return meu, [[tr("recupera"), round(it["recupera"]), round(meu["recupera"])]]
    return meu, _lado_a_lado(it, meu)


def depois(it, sai, resist, atr):
    """Como a pessoa fica com a troca: [[o quê, agora, depois]], só o que muda. As resistências vêm sem o limite de 75%."""
    a, b = com_runas(it), com_runas(sai)
    linhas = [[tr(k), v, v - b.get(k, 0) + a.get(k, 0)] for k, v in (resist or {}).items()]
    linhas += [[k, atr[k], atr[k] - b.get(nome, 0) + a.get(nome, 0)] for k, nome in ATR.items() if atr.get(k) is not None]
    return [[k, round(x), round(y)] for k, x, y in linhas if round(x) != round(y)]


# nomes que o site oficial de trade usa nos filtros
TRADE_TIPO = {"Capacete": "armour.helmet", "Peito": "armour.chest", "Luvas": "armour.gloves", "Botas": "armour.boots", "Cinto": "accessory.belt",
              "Amuleto": "accessory.amulet", "Anel": "accessory.ring", "Two Hand Maces": "weapon.twomace", "One Hand Maces": "weapon.onemace",
              "Two Hand Swords": "weapon.twosword", "One Hand Swords": "weapon.onesword", "Two Hand Axes": "weapon.twoaxe", "One Hand Axes": "weapon.oneaxe",
              "Bows": "weapon.bow", "Crossbows": "weapon.crossbow", "Spears": "weapon.spear", "Flails": "weapon.flail", "Daggers": "weapon.dagger",
              "Claws": "weapon.claw", "Quarterstaves": "weapon.warstaff", "Staves": "weapon.staff", "Wands": "weapon.wand", "Sceptres": "weapon.sceptre",
              "Jewels": "jewel", "Talismans": "weapon.talisman", "Quivers": "armour.quiver", "Foci": "armour.focus", "Bucklers": "armour.buckler"}
TRADE_MOD = {"Strength": "pseudo.pseudo_total_strength", "Dexterity": "pseudo.pseudo_total_dexterity", "Intelligence": "pseudo.pseudo_total_intelligence",
             "vida": "pseudo.pseudo_total_life", "Fogo": "pseudo.pseudo_total_fire_resistance", "Frio": "pseudo.pseudo_total_cold_resistance",
             "Raio": "pseudo.pseudo_total_lightning_resistance", "Caos": "pseudo.pseudo_total_chaos_resistance", "movimento": "explicit.stat_2250533757",
             "spirit": "explicit.stat_3981240776", "niveis de melee": "explicit.stat_9187492", "niveis de projectile": "explicit.stat_1202301673",
             "niveis de spell": "explicit.stat_124131830", "niveis de minion": "explicit.stat_2162097452"}


def filtros_trade(it, tabela):
    """Os mods deste item como filtros do trade, dos que mais valem para os que menos: [id, texto, mínimo, ligado]."""
    if it["raridade"] not in ("Magic", "Rare"):
        return []
    # vida e resistências: o site soma o implícito e os mods, por isso conta o total
    out = [[TRADE_MOD[k], tr(MOSTRAR.get(k, k)), round(v * .8), True] for k, v in it["stats"].items() if k in ("vida", "Fogo", "Frio", "Raio", "Caos") and v * .8 >= 1]
    fogo, frio, raio = (it["stats"].get(k, 0) for k in ("Fogo", "Frio", "Raio"))
    if min(fogo, frio, raio) > 0:  # um só filtro para as três, senão um mod ocupa três lugares
        out = [x for x in out if x[0] not in (TRADE_MOD["Fogo"], TRADE_MOD["Frio"], TRADE_MOD["Raio"])]
        out.append(["pseudo.pseudo_total_elemental_resistance", tr("Resistências a fogo, frio e raio, somadas"), round((fogo + frio + raio) * .8), True])
    linhas = [x for x in it["todos"] if x[2]] or [[c, 0, "P", False] for c in it["mods"] + it["outros"]]
    for c, tier, _, preso in sorted(linhas, key=lambda x: (not RE_VALE.search(x[0]), x[1] or 9)):
        if re.search(r"maximum Life$|(Fire|Cold|Lightning|Chaos|Elemental).* Resistances?$", c) or it["slot"] in MAX_SOCKETS and RE_LOCAL.match(c) and "Critical" not in c:
            continue  # já está na soma, no DPS ou na defesa total
        nums = [abs(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", c)]
        molde = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", c)
        local = it["slot"] not in ("Anel", "Amuleto", "Cinto", "")
        achou = (local and tabela["local"].get(molde)) or tabela["geral"].get(molde) or tabela["local"].get(molde)
        if achou and nums:
            out.append([("fractured.stat_" if preso else "explicit.stat_") + achou, c, round(sum(nums) / len(nums) * .8, 1), bool(RE_VALE.search(c))])
    ligados = 0
    for x in out:  # com mais de cinco ligados, a pesquisa quase nunca encontra nada
        ligados += x[3]
        x[3] = x[3] and ligados <= 5
    return out


def pesquisa(tipo, minimos, dps=0, fisico=True, nivel=0, defesas=None):
    """A pesquisa do trade: tipo de item, valores mínimos por mod, DPS mínimo e nível máximo."""
    f = {"type_filters": {"filters": {"category": {"option": TRADE_TIPO[tipo]}}}}
    if dps:
        f["equipment_filters"] = {"filters": {"pdps" if fisico else "dps": {"min": round(dps)}}}
    if defesas:
        f.setdefault("equipment_filters", {"filters": {}})["filters"].update({k: {"min": round(v)} for k, v in defesas.items()})
    if nivel:
        f["req_filters"] = {"filters": {"lvl": {"max": nivel}}}
    return {"filters": f, "stats": [{"type": "and", "filters": [{"id": TRADE_MOD[k], "value": {"min": round(v)}} for k, v in minimos.items() if round(v) > 0]}]}


def defesas(it):
    return {b: it["stats"][a] * .8 for a, b in (("armadura", "ar"), ("evasao", "ev"), ("es", "es")) if it["slot"] in MAX_SOCKETS and it["stats"].get(a, 0) >= 20}


def parecidos(it, filtros=()):
    """Itens com os mesmos mods importantes, a partir de 80% do valor deste: é por aí que se vê o preço de um raro."""
    tipo = it["classe"] if it["classe"] in TRADE_TIPO else it["slot"]
    if tipo not in TRADE_TIPO:
        return None
    if it["raridade"] == "Normal":  # uma base vale pelo tipo e pelo item level
        return {"type": re.sub(r"^(Superior|Exceptional) ", "", it["base"] or it["nome"]), "filters": {"type_filters": {"filters": {"ilvl": {"min": it["ilvl"]}, "rarity": {"option": "normal"}}}}}
    fisico = it["dps_fis"] >= it["dps"] * .7
    dps = 0 if it["classe"] in SEM_DPS else (it["dps_fis"] if fisico else it["dps"]) * .8
    q = pesquisa(tipo, {}, dps, fisico, defesas=defesas(it))
    q["stats"][0]["filters"] = [{"id": x[0], "value": {"min": x[2]}} for x in filtros if x[3]]
    return q


def melhor_que(slot, meu, build, resist, nivel):
    """O que procurar para trocar esta peça: mais DPS, ou a mesma vida e a resistência que mais falta."""
    if slot == "Arma":
        tipo = meu["classe"] if meu["classe"] in (build["armas"] or {meu["classe"]}) else sorted(build["armas"])[0]
        if tipo not in TRADE_TIPO or tipo in SEM_DPS or not meu["dps"]:
            return None
        fisico = not build.get("elemental")
        return pesquisa(tipo, {}, (meu["dps_fis"] if fisico else meu["dps"]) * 1.2, fisico, nivel)
    if slot not in TRADE_TIPO:
        return None
    tem = com_runas(meu)
    pior = min((k for k in resist if k != "Caos"), key=resist.get, default=None)
    # o que a peça já dá não se pode perder na troca
    quer = {"vida": max(tem.get("vida", 0), 10), **({"movimento": max(tem.get("movimento", 0), 10)} if slot == "Botas" else {}),
            **{k: tem[k] * .8 for k in ("Fogo", "Frio", "Raio", "Strength", "Dexterity", "Intelligence", "spirit") if tem.get(k, 0) > 0},
            **{k: tem[k] for k in tem if k.startswith("niveis de") and PESOS.get(k) and tem[k] > 0}}
    if pior and resist[pior] < 75:
        quer[pior] = tem.get(pior, 0) + 10
    return pesquisa(slot, quer, nivel=nivel, defesas=defesas(meu))


def _lado_a_lado(a, b):
    a, b = com_runas(a), com_runas(b)
    pares = [(k, round(a.get(k, 0), 1), round(b.get(k, 0), 1)) for k in PESOS_BASE]
    return [[tr(MOSTRAR.get(k, k)), x, y] for k, x, y in pares if x or y]


def unico():
    return tr("Único: pode valer moedas. Vê por quanto os outros jogadores o vendem antes de o destruir.")


# os mods por que os jogadores pagam: um T1 de outra coisa (luz, thorns, mana) não faz um item valer
RE_VALE = re.compile(r"maximum Life$|maximum Energy Shield$|Resistances?$|Movement Speed$|to Spirit$|increased Spirit$|Level of all|Rarity of Items|"
                     r"(Cast|Attack) Speed$|increased (Spell|Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage$|as Extra|Critical|^Adds |"
                     r"increased (Armour|Evasion|Energy Shield)|all Attributes")


RE_CARO = re.compile(r"Movement Speed$|Level of all|Spirit$|Rarity of Items|as Extra|Critical Damage")


def topo(it):
    """Porque é que este item pode valer moedas a outra pessoa, mesmo que não sirva à build; vazio se nada o indica."""
    if it["todos"]:
        it = it | {"tiers": [t for c, t, tipo, _ in it["todos"] if t and tipo and RE_VALE.search(c)]}
    elif it["raridade"] == "Rare" and it["ilvl"] >= 65 and it["slot"] and not it["slot"].startswith(("Frasco", "Charm")):
        return tr("Não vejo os tiers: copia-o com o meu botão ou com Ctrl+Alt+C.")
    # shortcut: os tiers só vêm na cópia avançada, que é a que o Mouse 5 pede; sem eles não há como saber
    if it["raridade"] in ("Magic", "Rare") and (sum(t <= 2 for t in it["tiers"]) >= 2 or sum(t <= 3 for t in it["tiers"]) >= 3):
        return tr("Tem vários mods dos melhores que existem.")
    # um T1 sozinho só vale se for dos mais procurados; vida ou uma resistência há em todo o lado
    if it["raridade"] in ("Magic", "Rare") and it["ilvl"] >= 65 and any(t == 1 and tipo and RE_CARO.search(c) for c, t, tipo, _ in it["todos"]):
        return tr("Tem um mod do melhor tier que existe.")
    if it["raridade"] in ("Magic", "Rare") and re.search(r"(?m)^\+[2-9](\(.*?\))? to Level of all .*Skills", it["texto"]):
        return tr("Sobe vários níveis de skills, que outra classe pode querer.")
    # shortcut: só vi estas marcas nos ficheiros do Path of Building, não numa cópia do jogo
    if "(fractured)" in it["texto"] or re.search(r"(?m)^Fractured Item$", it["texto"]):
        return tr("Tem um mod fraturado, que serve para craft.")
    if re.search(r"(?m)^(Twice )?Corrupted$", it["texto"]) and it["raridade"] in ("Magic", "Rare") and "(enchant)" in it["texto"]:
        return tr("Está corrompido e ganhou um mod extra.")
    if it["raridade"] == "Normal" and it["ilvl"] >= 81 and it["slot"] and not it["slot"].startswith(("Frasco", "Charm")):
        return tr("Base branca de item level {n}: há quem a compre para craft.", n=it["ilvl"])
    if it["slot"] in MAX_SOCKETS and (it["qualidade"] > 20 or it["sockets"] > MAX_SOCKETS[it["slot"]]):
        return tr("Tem mais qualidade ou sockets do que o normal.")
    return ""


def descartar(it):
    if it["raridade"] == "Unique":
        return "GUARDAR", [unico()]
    if porque := topo(it):
        return "VER PREÇO", [porque, tr("Pode valer moedas: vê por quanto se vendem parecidos antes de o destruir.")]
    if it["slot"].startswith("Frasco") or it["slot"] == "Charm":
        return "VENDER", [tr("Pior do que o teu.")]
    if it["qualidade"] or it["sockets"]:
        o = [x for x in (tr("{n}% de qualidade", n=it["qualidade"]) if it["qualidade"] else "",
                         f"{it['sockets']} socket(s)" if it["sockets"] else "") if x]
        return "SALVAGE", [tr("Tem {x}.", x=tr(" e ").join(o))]
    if it["raridade"] in ("Magic", "Rare"):
        return "DISENCHANT", [tr("Dá shards. Se te faltar gold, vende.")]
    return "VENDER", [tr("Sem qualidade nem sockets.")]


def nome_armas(armas):
    return tr(" ou ").join(tr(NOME_ARMA.get(x, x)) for x in sorted(armas))


def melhor_base(bases, classes, nivel, atr):
    """(nome, nível, DPS) da base branca com mais DPS que já se pode usar, ou None. As Runeforged não aparecem à venda como as outras."""
    # len: os dados de uma versão antiga não trazem os requisitos
    podem = [((b[1] + b[2]) * b[3], nome, b[4][0]) for nome, b in bases.items()
             if len(b) == 5 and b[0] in classes and b[0] not in SEM_DPS and b[4][0] <= nivel and not nome.startswith(("Runeforged", "Runemastered"))
             and all(pede <= atr.get(a, pede) for a, pede in zip(("Str", "Dex", "Int"), b[4][1:]))]
    if not podem:
        return None
    dano, nome, pede = max(podem)
    return nome, pede, round(dano / 2)


def serve_escudo(classe, armas, build):
    """O que vai na outra mão. Se a build não o diz, tem de caber com as armas dela."""
    if build.get("escudos"):
        return classe in build["escudos"]
    if not armas:
        return True
    return "Bows" in armas if classe == "Quivers" else bool(armas - DUAS_MAOS)


def _alguns(xs):
    return "; ".join(xs[:2]) + (f" (+{len(xs) - 2})" if len(xs) > 2 else "")


def perdas(it, sai, resist, uso, outras=()):
    """O que deixa de funcionar com a troca. uso = {"atr": o que tem, "pede": o que as gems pedem, "spirit": skills que o gastam, "mapas"}; outras = as peças que ficam."""
    a, b, out = com_runas(it), com_runas(sai), []
    if it["slot"] == "Botas" and (d := b.get("movimento", 0) - a.get("movimento", 0)) >= 5:
        out.append(tr("Perdes {n}% de velocidade de movimento, o mais importante numas botas.", n=round(d)))
    for k, nome in ATR.items():
        d, tem, pede = a.get(nome, 0) - b.get(nome, 0), uso["atr"].get(k), uso["pede"].get(k, 0)
        if d < 0 and tem is not None and tem + d < pede:
            out.append(tr("Ficas com {n} {a} e as tuas gems pedem {p}: algumas deixam de funcionar.", n=tem + d, a=k, p=pede))
        for e in (it, *outras) if d < 0 and tem is not None else ():
            if tem + d < e["pede"].get(k, 0) <= tem:
                out.append(tr("Ficas com {n} {a} e {x} pede {p}: deixas de o poder usar.", n=tem + d, a=k, x=e["nome"], p=e["pede"][k]))
    if (d := b.get("spirit", 0) - a.get("spirit", 0)) > 0 and uso["spirit"]:
        out.append(tr("Perdes {n} Spirit, que pode desligar {x}. Confirma no jogo se te chega.", n=d, x=", ".join(uso["spirit"])))
    for k, v in (resist or {}).items():
        fica = v - b.get(k, 0) + a.get(k, 0)
        # em mapas todas devem estar a 75%; na campanha só avisa de uma queda grande que deixe a pessoa fraca
        if fica < 70 and (v >= 75 or uso.get("mapas") and v - fica >= 5) or v - fica >= 15 and fica < 30:
            out.append(tr("{x} desce para {n}%, abaixo do máximo de 75%.", x=tr(k), n=fica))
    return out


def por_agora(it, equipados, nivel, build):
    """Uma arma que a build não pede, mas que as skills deste nível aceitam e bate bem mais do que a que tem na mão."""
    minhas = [e for e in equipados if e["slot"] == "Arma" and e["classe"] not in SEM_DPS]
    if it["slot"] != "Arma" or it["classe"] in SEM_DPS or it["classe"] not in build.get("aceitam", ()) or not minhas:
        return None
    minha = max(minhas, key=pontos)
    if pontos(it) <= pontos(minha) * 1.2:
        return None
    razoes = [tr("Contra {x}: {dif}.", x=minha["nome"], dif=", ".join(diferencas(it, minha)))]
    if it["nivel"] > nivel:
        return "GUARDAR", [tr("Melhor do que o teu, mas só a partir do nível {n}.", n=it["nivel"])] + razoes
    if it["falta_atributo"]:
        return "GUARDAR", [tr("Melhor, mas falta-te atributo: precisa de {x}.", x=", ".join(it["falta_atributo"]))] + razoes
    return "USAR POR AGORA", razoes + [tr("A build prefere {x}: troca quando encontrares uma melhor do que esta.", x=nome_armas(build["armas"]))]


def para_que_serve(it):
    """O que não se veste mas serve para alguma coisa; vazio se não se sabe."""
    nome, c = it["nome"] + " " + it["base"], it["classe"]
    return tr("Chave do Trial of the Sekhemas: é lá que ganhas pontos de ascendência. Não a vendas.") if "Barya" in nome else \
        tr("Chave do Trial of Chaos: é lá que ganhas pontos de ascendência. Não a vendas.") if "Ultimatum" in nome else \
        tr("Põe-se nas torres dos mapas, depois da campanha. Guarda-o.") if c in ("Tablet", "Tablets") else \
        tr("Encaixa num socket da árvore de passivas. Vê se os mods servem à tua build.") if c == "Jewels" else \
        tr("É de uma missão: não dá para vender. Leva-o a quem o pediu.") if c == "Quest Items" else ""


PERIGOS = "maximum Player Resist, maximum Resist, Recovery Rate, Penetrate, Critical, as Extra, Monster Damage"


def avaliar_waystone(it, perigos=""):
    """Um mapa: diz que mods da lista de perigos traz, antes de a pessoa o abrir."""
    maus = [c for c in it["texto"].splitlines() if not c.startswith("{") and any(p.strip().lower() in c.lower() for p in (perigos or PERIGOS).split(",") if p.strip())]
    return ("TALVEZ", [tr("Mods perigosos: {x}.", x="; ".join(maus))]) if maus else ("GUARDAR", [tr("Abre um mapa. Não vi mods da tua lista de perigos.")])


def avaliar(it, equipados, nivel=100, resist=None, build=None, uso=None):
    """Devolve (veredicto, razões)."""
    if it["material"]:
        return "GUARDAR", [tr("Material. Já o contei.")]
    if it["por_identificar"]:
        return "IDENTIFICAR", [tr("The Hooded One, na cidade, identifica de graça.")]
    if any(e["texto"] == it["texto"] for e in equipados):
        return "GUARDAR", [tr("É o que tens vestido.")]
    if it["classe"] == "Waystones":
        return avaliar_waystone(it, (uso or {}).get("perigos", ""))
    if it["classe"] == "Jewels" and topo(it):
        return "VER PREÇO", [topo(it), para_que_serve(it)]
    if x := para_que_serve(it):
        return "GUARDAR", [x]
    if not it["slot"]:
        return "GUARDAR", [tr("Tipo de item que não sei avaliar. Vê se te serve antes de o venderes.")]
    armas = build["armas"] if build else set()  # vazio: a build não diz, serve qualquer uma
    if it["slot"] == "Arma" and armas and it["classe"] not in armas or it["slot"] == "Escudo" and not serve_escudo(it["classe"], armas, build or {}):
        if x := por_agora(it, equipados, nivel, build):
            return x
        if it["classe"] in (uso or {}).get("guarda", ()):
            return "GUARDAR", [tr("O guia da tua build pede uma destas nos mapas. Guarda a melhor que tiveres.")]
        v, r = descartar(it)
        return v, [tr("Não serve: a build usa {x}.", x=nome_armas(armas))] + ([tr("Se vais mudar de build nos mapas, muda-a primeiro no Início.")] if (uso or {}).get("mapas") else []) + r
    no_lugar = [e for e in equipados if e["slot"] == it["slot"]]
    meus = [e for e in no_lugar if e["slot"] != "Arma" or not armas or e["classe"] in armas] or \
        [e for e in no_lugar if e["classe"] in (build or {}).get("aceitam", ())]
    graves = []
    if it["classe"] in SEM_DPS:
        return "GUARDAR", [tr("Arma de feitiços: ainda não a sei comparar. Vê se sobe o dano ou o nível dos teus feitiços.")]
    cabe = LUGARES.get(it["slot"], 1)
    if it["slot"] == "Charm":
        return "GUARDAR", [tr("Charm: escolhe pelo efeito.")] + ([tr("A build pede {x}.", x=tr(" e ").join(build["charms"]))] if build and build["charms"] else [])
    if len(meus) < cabe:
        melhor, razoes = True, [tr("É o tipo de arma da tua build, e o que tens na mão não é.") if no_lugar and it["slot"] == "Arma" else
                                tr("Tens um lugar vazio em {x}.", x=tr(it["slot"])) if meus else tr("Não tens nada registado em {x}.", x=tr(it["slot"]))]
    else:
        pior = trocado(meus, resist)
        if not (it["critico"] and pior["critico"]):  # o Path of Building não diz o crítico da arma: sem os dois, não se compara
            it, pior = it | {"critico": 0}, pior | {"critico": 0}
        graves = perdas(it, pior, resist, uso, [e for e in equipados if e["texto"] != pior["texto"]]) if uso else []
        if it["slot"] == "Arma" and build and not build.get("elemental") and it["dps_fis"] < pior["dps_fis"] * .85:
            graves.append(tr("O DPS físico desce de {a} para {b}, e é dele que a tua build mais vive.", a=round(pior["dps_fis"]), b=round(it["dps_fis"])))
        if resist:  # a troca começa sem o item antigo, por isso as resistências dele não contam
            resist = {k: v - com_runas(pior).get(k, 0) for k, v in resist.items()}
        a, b = pontos(it, resist), pontos(pior, resist)
        razoes = [tr("Contra {x}: {dif}.", x=pior["nome"], dif=", ".join(diferencas(it, pior)) or tr("igual"))]
        ganha = lambda a, b: a > b * 1.05 + (0 if it["slot"] == "Arma" else 2)
        melhor = ganha(a, b)
        if it["outros"]:
            razoes.append(tr("Não sei contar: {x}.", x=_alguns(it["outros"])))
        if pior["outros"]:
            razoes.append(tr("Do que perdes, não sei contar: {x}.", x=_alguns(pior["outros"])))
        cedo = [tr("Só a partir do nível {n}.", n=it["nivel"])] if it["nivel"] > nivel else [tr("Falta-te atributo: precisa de {x}.", x=", ".join(it["falta_atributo"]))] if it["falta_atributo"] else []
        if not melhor:
            tem, tinha = com_runas(it), com_runas(pior)
            niveis = 0 if it["slot"] == "Arma" else sum(tem.get(k, 0) - tinha.get(k, 0) for k in PESOS if k.startswith("niveis de") and PESOS[k])
            porque = tr("Dá mais níveis às tuas skills do que o teu (+{n}), e isso é dano. Perdes no resto: vê a comparação.", n=niveis) if niveis > 0 else \
                tr("Tem mais {n}% de velocidade de movimento do que as tuas. Vê se compensa o que perdes.", n=round(mais)) \
                if it["slot"] == "Botas" and (mais := tem.get("movimento", 0) - tinha.get("movimento", 0)) >= 10 else \
                tr("Só fica melhor se lhe puseres runas: as do item antigo não passam para este.") \
                if pior["n_runas"] and ganha(pontos(it, resist, False), pontos(pior, resist, False)) else \
                tr("Com 20% de qualidade fica melhor do que a tua: cerca de {n} DPS. Usa Blacksmith's Whetstones.", n=round(it["dps"] - it["dps_fis"] + it["dps_fis"] * a_vinte(it))) \
                if it["slot"] == "Arma" and ganha(com_vinte(it), com_vinte(pior)) else \
                tr("Bate mais em DPS, mas perdes noutras coisas de que a build precisa. Vê a comparação.") if it["slot"] == "Arma" and it["dps"] > pior["dps"] else \
                ("" if cedo else tr("Quase igual à tua: não compensa trocar.")) if it["slot"] == "Arma" and a > b * .9 and a > 0 else \
                tr("Quase igual. Troca só se precisares da resistência ou do atributo.") if a > b * .9 and a > 0 else \
                tr("Dá mais {n} Spirit do que o teu. Guarda-o se te faltar Spirit para uma skill.", n=mais) \
                if (mais := com_runas(it).get("spirit", 0) - com_runas(pior).get("spirit", 0)) >= SPIRIT_UTIL else ""
            if porque and graves and niveis <= 0 and a <= b * 1.05 + 2:
                porque = tr("Não compensa trocar.")
            if porque:
                return "TALVEZ", cedo + graves + razoes + [porque] + [x for x in [topo(it)] if x]
    if melhor:
        usa = (uso or {}).get("usa")
        alheio = [x for x in it["falta_atributo"] if usa and x.split()[-1] not in usa]
        if alheio or it["raridade"] == "Normal" and it["nivel"] >= nivel + 5:
            v, r = descartar(it)
            return v, [tr("Pede {x}, que a tua build não usa.", x=", ".join(alheio)) if alheio else
                       tr("É branco e só serve a partir do nível {n}: até lá encontras outros.", n=it["nivel"])] + r
        if it["nivel"] > nivel:
            return "GUARDAR", [tr("Melhor do que o teu, mas só a partir do nível {n}.", n=it["nivel"]) if len(meus) >= cabe else tr("Só a partir do nível {n}.", n=it["nivel"])] + razoes
        if it["falta_atributo"]:
            return "GUARDAR", [tr("Melhor, mas falta-te atributo: precisa de {x}.", x=", ".join(it["falta_atributo"]))] + razoes
        if graves:
            return "TALVEZ", [tr("Melhor, mas atenção ao que perdes.")] + graves + razoes
        return "EQUIPAR", razoes
    v, r = descartar(it)
    return v, razoes + r


def avaliar_loja(it, equipados, nivel=100, resist=None, build=None, uso=None):
    """Como avaliar(), mas de um item à venda: (COMPRAR, TALVEZ ou NÃO COMPRAR, razões)."""
    if it["por_identificar"]:
        return "TALVEZ", [tr("Por identificar: não dá para saber se é bom.")]
    if not it["slot"]:
        return "TALVEZ", [para_que_serve(it) or tr("Não sei avaliar este tipo de item.")]
    v, r = avaliar(it, equipados, nivel, resist, build, uso)
    if v in ("EQUIPAR", "USAR POR AGORA"):
        return "COMPRAR", r
    fora, porque = descartar(it)
    if v == fora and r[-len(porque):] == porque:  # não serve; o que fazer com o lixo não interessa a quem ainda não o comprou
        r = r[:-len(porque)] or [tr("Pior do que o teu.")]
        return ("TALVEZ", r + [topo(it), tr("Não é para ti, mas podes conseguir vendê-lo a outros jogadores.")]) if topo(it) else ("NÃO COMPRAR", r)
    return "TALVEZ", r


def avaliar_stash(it, equipados, nivel=100, resist=None, build=None, uso=None):
    """Como avaliar(), mas um item guardado deixa de valer a pena quando o nível o ultrapassa."""
    v, r = avaliar(it, equipados, nivel, resist, build, uso)
    sem_mov = it["stats"].get("movimento") and not any(
        e["stats"].get("movimento") for e in equipados if e["slot"] == "Botas")
    arma = next((e for e in equipados if e["slot"] == "Arma" and it["slot"] == "Arma"), None)
    bate_mais = arma and it["dps"] > arma["dps"] and it["nivel"] >= arma["nivel"]
    if v == "TALVEZ" and it["slot"] and nivel - it["nivel"] >= 12 and not bate_mais and not sem_mov and it["stats"].get("spirit", 0) < SPIRIT_UTIL:
        v, r2 = descartar(it)
        return v, [tr("É de nível {a} e tu já és {b}: já não faz sentido guardá-lo.", a=it["nivel"] or 1, b=nivel)] + r2
    return v, r


SPIRIT_UTIL = 30  # o que gastam muitas das skills permanentes: menos do que isto raramente chega para mais uma
MAX_SOCKETS = {"Arma": 2, "Peito": 2, "Capacete": 1, "Luvas": 1, "Botas": 1}
RUNA_RES = {"Fogo": "Desert Rune", "Frio": "Glacial Rune", "Raio": "Storm Rune"}


def melhorias(equipados, materiais, nivel, resist, saem=()):
    """O que fazer já com os materiais que tem, do item mais importante para o menos. saem = lugares cujo item está para ser trocado."""
    tem, out = dict(materiais), []

    def gasta(nome):
        achou = next((k for k in tem if nome in k and tem[k] > 0), None)
        if achou:
            tem[achou] -= 1
        return achou

    ordem = ["Arma", "Peito", "Botas", "Capacete", "Luvas", "Anel", "Amuleto", "Cinto", "Frasco de vida", "Frasco de mana"]
    for it in sorted((e for e in equipados if e["slot"] in ordem and e["slot"] not in saem), key=lambda e: ordem.index(e["slot"])):
        passos, dura = [], nivel - it["nivel"] < 12  # não gastar em itens quase a ser trocados
        if it["raridade"] == "Normal" and gasta("Orb of Transmutation"):
            passos.append(["Orb of Transmutation", tr("Está branco. Fica azul, com um mod.")])
        if it["raridade"] == "Magic" and it["afixos"] < 2 and gasta("Orb of Augmentation"):
            passos.append(["Orb of Augmentation", tr("Só tem um mod e cabe outro.")])
        elif it["raridade"] == "Magic" and it["afixos"] == 2 and dura and not it["slot"].startswith("Frasco") and gasta("Regal Orb"):
            passos.append(["Regal Orb", tr("Junta um terceiro mod. Usa só se os dois que tem forem bons.")])
        cabe = MAX_SOCKETS.get(it["slot"], 0)
        if cabe and dura:
            # shortcut: o texto não diz quantos sockets estão vazios; só conta como vazio se não houver runa nenhuma
            vazios = it["sockets"] if not it["n_runas"] else 0
            for _ in range(cabe - it["sockets"]):
                if (it["raridade"] in ("Rare", "Unique") or it["nivel"] >= 16) and gasta("Artificer's Orb"):  # nas primeiras peças é desperdício
                    vazios += 1
                    passos.append(["Artificer's Orb", tr("Abre um socket.")])
            for _ in range(vazios):
                pior = min(resist, key=resist.get)
                quais = ([] if it["classe"] in SEM_DPS else [("Iron Rune", tr("+dano físico"))]) if it["slot"] == "Arma" else \
                    ([(RUNA_RES[pior], tr("+{x}, a tua resistência mais baixa", x=tr(pior).lower()))] if resist[pior] < 20 else []) + \
                    [("Body Rune", tr("+vida")), ("Iron Rune", tr("+armadura"))]
                for nome, porque in quais:
                    if r := gasta(nome):
                        passos.append([r, porque])
                        break
        if passos:
            out.append({"nome": it["nome"], "slot": it["slot"], "raridade": it["raridade"], "passos": passos})
    return out


# ---------- ficheiros ----------

def ler_lista(f):
    f = Path(f)
    if not f.exists():
        return []
    t = f.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    return [b.strip() for b in re.split(rf"^{SEP}$", t, flags=re.M) if b.strip()]


def gravar(f, texto):
    """Escreve num temporário e troca, para um corte a meio não estragar o ficheiro."""
    f = Path(f)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(texto, encoding="utf-8")
    os.replace(tmp, f)


def gravar_lista(f, itens):
    gravar(f, "".join(f"{i}\n{SEP}\n" for i in itens))


def copia_anterior(f):
    f = Path(f)
    if f.exists() and f.stat().st_size:
        os.replace(f, f.with_name(f.stem + ".anterior.txt"))


def contar_materiais(textos):
    tot = {}
    for t in textos:
        i = ler_item(t)
        r = tot.setdefault(i["nome"], {"nome": i["nome"], "classe": i["classe"], "total": 0, "cliques": 0})
        r["total"] += i["pilha"]
        r["cliques"] += 1
    return sorted(tot.values(), key=lambda r: (r["classe"], r["nome"]))


def gastar(lista, nome):
    """Tira uma unidade deste material: baixa a pilha ou, se era a última, tira o item."""
    for i in reversed(range(len(lista))):
        it = ler_item(lista[i])
        if it["nome"] == nome:
            menos = [re.sub(r"(Stack Size: )[\d.,\u00a0]+", rf"\g<1>{it['pilha'] - 1}", lista[i], count=1)] if it["pilha"] > 1 else []
            return lista[:i] + menos + lista[i + 1:]
    return lista


def equipar(lista, texto, resist=None):
    """Põe o item no seu lugar, no fim da lista. Devolve (lista nova, texto que saiu ou None)."""
    novo = ler_item(texto)
    mesmos = [t for t in lista if ler_item(t)["slot"] == novo["slot"]]
    if texto in lista:
        return lista, None
    sai = None
    if len(mesmos) >= LUGARES.get(novo["slot"], 1):
        sai = trocado([ler_item(t) | {"lista": t} for t in mesmos], resist)["lista"]
    return [t for t in lista if t != sai] + [texto], sai


# ---------- Path of Building ----------
POB_SLOTS = {"Weapon 1": "", "Weapon 2": "Shields", "Helmet": "Helmets", "Body Armour": "Body Armours", "Gloves": "Gloves", "Boots": "Boots",
             "Amulet": "Amulets", "Ring 1": "Rings", "Ring 2": "Rings", "Belt": "Belts", "Flask 1": "Life Flasks", "Flask 2": "Mana Flasks",
             "Charm 1": "Charms", "Charm 2": "Charms", "Charm 3": "Charms", "Charm 4": "Charms", "Charm 5": "Charms", "Charm 6": "Charms"}


def _valor(linha):
    """"{range:0.5}+(20-30) to X" -> "+25 to X"; tira também as outras etiquetas."""
    m = re.match(r"((?:\{[^}]*\})*)(.*)", linha)
    r = re.search(r"\{range:([\d.]+)", m[1])

    def troca(x):
        a, b = float(x[1]), float(x[2])
        v = a + (float(r[1]) if r else .5) * (b - a)
        return f"{v:.1f}".rstrip("0").rstrip(".") if "." in x[0] else str(int(v + .5))
    return re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", troca, m[2]), "{rune}" in m[1]


def item_pob(raw, slot, bases):
    """Texto do Path of Building -> o mesmo formato que o jogo copia."""
    linhas = [l.strip() for l in raw.strip().splitlines() if l.strip()]
    fim = next((k for k, l in enumerate(linhas) if l.startswith("Implicits: ")), len(linhas))
    cab, mods = linhas[:fim], [_valor(l) for l in linhas[fim + 1:]]
    mods = [(t, runa) for t, runa in mods if not t.startswith("Bonded:")]  # só contam para outra classe
    raridade = cab[0].split(":", 1)[1].strip().capitalize()
    nomes = cab[1:3] if raridade in ("Rare", "Unique") else cab[1:2]
    base = max((b for b in bases if b in nomes[-1]), key=len, default="")
    info = bases.get(base, [])
    classe = info[0] if info and slot in ("Weapon 1", "Weapon 2", "Flask 1", "Flask 2") else POB_SLOTS[slot] or "One Hand Maces"
    campo = {k: v.strip() for k, _, v in (l.partition(":") for l in cab[1 + len(nomes):])}
    q = int(campo.get("Quality") or 0)
    inc = lambda padrao: sum(float(m[1]) for t, _ in mods if (m := re.match(padrao, t)))
    out = [f"Item Class: {classe}", f"Rarity: {raridade}", *nomes, "--------"]
    if q:
        out.append(f"Quality: +{q}% (augmented)")
    for de, para in (("Armour", "Armour"), ("Evasion", "Evasion Rating"), ("Energy Shield", "Energy Shield")):
        if campo.get(de):
            out.append(f"{para}: {campo[de]}")
    if len(info) >= 4:  # o ficheiro não traz o dano da arma: conta-se a partir da base
        mult = (1 + inc(r"(\d+)% increased Physical Damage$") / 100) * (1 + q / 100)
        mais = [[int(x) for x in m.groups()] for t, _ in mods if (m := re.match(r"Adds (\d+) to (\d+) Physical Damage$", t))]
        a, b = (int((info[k] + sum(x[k - 1] for x in mais)) * mult + .5) for k in (1, 2))
        out.append(f"Physical Damage: {a}-{b}")
        for t, _ in mods:
            if m := re.match(r"Adds (\d+) to (\d+) (Fire|Cold|Lightning|Chaos) Damage$", t):
                out.append(f"{m[3]} Damage: {m[1]}-{m[2]}")
        out.append(f"Attacks per Second: {info[3] * (1 + inc(r'(\d+)% increased Attack Speed$') / 100):.2f}")
    if len(info) == 2:
        out.append(f"Recovers {int(info[1] * (1 + q / 100) * (1 + inc(r'(\d+)% increased Amount Recovered$') / 100) + .5)} {classe.split()[0]}")
    if int(campo.get("LevelReq") or 0):
        out += ["--------", f"Requires: Level {campo['LevelReq']}"]
    if campo.get("Sockets"):
        out += ["--------", f"Sockets: {campo['Sockets']}"]
    out += ["--------", *(t + " (rune)" for t, runa in mods if runa), "--------"]
    # shortcut: sem os afixos no ficheiro, cada mod conta como um; pode contar a mais num mod de duas linhas
    afixos = [l.split(":")[0] for l in cab if re.match(r"(Prefix|Suffix): (?!None)", l)]
    normais = [t for t, runa in mods if not runa]
    if raridade in ("Magic", "Rare"):
        afixos = afixos or ["Prefix"] * min(len(normais), 2 if raridade == "Magic" else 6)
    out += [f"{{ {a} Modifier }}" for a in afixos] + normais
    return "\n".join(out)


def mesmo_item(a, b):
    """O mesmo item, sem ter sido mudado desde a última cópia do jogo."""
    a, b = ler_item(a), ler_item(b)
    if a["slot"] == b["slot"] == "Charm":  # o ficheiro não traz o efeito do charm
        return a["nome"] == b["nome"]
    fora = ("armadura", "evasao", "es")
    limpa = lambda i: {k: v for k, v in {**i["stats"], **{"r " + k: v for k, v in i["runas"].items()}}.items() if k not in fora}
    x, y = limpa(a), limpa(b)
    return ((a["nome"], a["base"], a["raridade"], a["sockets"], a["qualidade"]) == (b["nome"], b["base"], b["raridade"], b["sockets"], b["qualidade"])
            and x.keys() == y.keys() and all(abs(x[k] - y[k]) <= 1 for k in x) and abs(a["dps"] - b["dps"]) <= 1 + a["dps"] * .03)


def ler_pob(texto, personagem, bases):
    """Lê uma build gravada pelo Path of Building. None se não for uma importação desta personagem."""
    raiz = ET.fromstring(texto)
    imp = raiz.find("Import")
    if imp is None or not personagem or (imp.get("lastCharacterHash") or "").lower() != hashlib.sha1(personagem.encode()).hexdigest():
        return None
    ativo = lambda pai, filho, attr: next((x for x in pai.findall(filho) if x.get("id") == pai.get(attr)), None) if pai is not None else None
    out = {"itens": [], "tenho": {}, "gem": {}, "atr": {}, "nos": 0}
    itens = raiz.find("Items")
    if (conj := ativo(itens, "ItemSet", "activeItemSet")) is not None:
        por_id = {i.get("id"): i.text or "" for i in itens.findall("Item")}
        out["itens"] = [item_pob(por_id[s.get("itemId")], s.get("name"), bases) for s in conj.findall("Slot")
                        if s.get("name") in POB_SLOTS and s.get("itemId") in por_id]
    skills = raiz.find("Skills")
    conj = ativo(skills, "SkillSet", "activeSkillSet")
    for s in conj.findall("Skill") if conj is not None else []:
        gems = s.findall("Gem")
        if not gems or s.get("removed") or (s.get("source") or "").startswith("Item"):
            continue
        nome = gems[0].get("nameSpec")
        if not nome:
            continue
        out["tenho"][nome] = True
        out["gem"][nome] = max(int(gems[0].get("level") or 1), out["gem"].get(nome, 0))
        for g in gems[1:]:
            if g.get("nameSpec"):
                out["tenho"][f"{nome}|{g.get('nameSpec')}"] = True
    arv = raiz.find("Tree")
    specs = arv.findall("Spec") if arv is not None else []
    if specs:
        out["nos"] = len([x for x in specs[int(arv.get("activeSpec") or 1) - 1].get("nodes", "").split(",") if x])
    for p in raiz.findall("Build/PlayerStat"):
        if p.get("stat") in ("Str", "Dex", "Int"):
            out["atr"][p.get("stat")] = int(float(p.get("value")))
    return out


# ---------- log do jogo ----------

class Log:
    """Lê só o que o jogo escreve em Client.txt; nunca escreve lá."""
    # o que os outros escrevem no chat também vai para este ficheiro, sempre com o nome antes do texto:
    # cada acontecimento tem de vir logo a seguir ao prefixo do jogo, senão qualquer pessoa o podia imitar
    RE_PREFIXO = re.compile(r"\S+ \S+ \d+ \w+ \[(?:INFO|DEBUG) Client \d+\] (.*)", re.S)
    RE_ENTRADA = re.compile(r"Async connecting to \S*login")
    RE_NIVEL = re.compile(r": (\S+) \(([^)]+)\) (is now level|chegou ao nível) (\d+)\s*$")
    RE_PASSIVA = re.compile(r"Successfully (allocated|unallocated|deallocated|refunded) passive skill id: (\S+?),? name: (.*)")
    RE_AREA = re.compile(r'Generating level (\d+) area "([^"]+)"')
    RE_ZONA = re.compile(r"\[SCENE\] Set Source \[([^\]]+)\]")
    RE_PONTOS = re.compile(r": You have received (\d+) Passive Skill Points")
    RE_MORTE = re.compile(r": (\S+) has been slain")
    DA_PERSONAGEM = ("classe", "nivel", "passivas", "pontos_ato", "premios", "ato_max", "zonas", "mortes", "morreu_em", "mapas")
    BLOCO = 1 << 20

    def __init__(self, ficheiro):
        self.f = Path(ficheiro)
        self._recomecar()

    def _recomecar(self):
        self.pos, self.resto = 0, b""
        self.nome, self.outras, self.entrou, self.ingles = "", {}, False, True
        self.zona, self.nivel_zona, self.area, self.ato = "", 0, "", 1
        self._limpar()

    def _limpar(self):
        self.classe, self.nivel = "", 1
        self.passivas, self.pontos_ato, self.premios = {}, {}, []
        self.ato_max, self.zonas, self.mortes = self.ato, [self.zona] if self.zona else [], {}
        self.morreu_em, self.mapas = "", False

    def na_cidade(self):
        return self.area.endswith("town") or self.area.startswith("Hideout")

    def _trocar(self, nome):
        """Cada personagem tem o seu nível, árvore e zonas; ao voltar a uma antiga, está tudo como ficou."""
        if self.nome:
            self.outras[self.nome] = {k: getattr(self, k) for k in self.DA_PERSONAGEM}
            if nome in self.outras:
                vars(self).update(self.outras.pop(nome))
            else:
                self._limpar()
        self.nome, self.entrou = nome, False

    def linha(self, l):
        """Processa uma linha; devolve o tipo de acontecimento, ou None."""
        if not (m := self.RE_PREFIXO.match(l)):
            return None
        l = m[1]
        if self.RE_ENTRADA.match(l):
            self.entrou = True
            return "entrou"
        elif m := self.RE_NIVEL.match(l):
            if m[1] != self.nome:
                # shortcut: o jogo não diz que personagem entrou. Um nome novo só conta depois de um login: antes disso é
                # alguém do grupo. O que se faz entre o login e o primeiro nível ainda fica na personagem anterior.
                if self.nome and not self.entrou:
                    return None
                self._trocar(m[1])
            self.entrou = False
            self.classe, self.nivel, self.ingles = m[2], int(m[4]), m[3] == "is now level"
            return "nivel"
        elif m := self.RE_PASSIVA.match(l):
            if m[1] == "allocated":
                self.passivas[m[2]] = m[3].strip()
            else:
                self.passivas.pop(m[2], None)
            return "passiva"
        elif m := self.RE_AREA.match(l):
            self.nivel_zona, self.area = int(m[1]), m[2]
            self.mapas = self.mapas or m[2].startswith("Map")
            if a := re.match(r"G(\d+)_", m[2]):
                self.ato = int(a[1])
                self.ato_max = max(self.ato_max, self.ato)
        elif m := self.RE_ZONA.match(l):
            z = m[1]
            if z in ("(null)", "(unknown)") or re.match(r"(Act|Ato) \d", z) or z == self.zona:
                return None
            self.zona = z
            if z not in self.zonas:
                self.zonas.append(z)
                return "zona nova"
            return "zona"
        elif m := self.RE_PONTOS.match(l):
            self.pontos_ato[self.ato] = self.pontos_ato.get(self.ato, 0) + int(m[1])
            self.premios.append((self.ato, int(m[1]), len(self.zonas)))
            return "pontos"
        elif (m := self.RE_MORTE.match(l)) and m[1] == self.nome:
            self.morreu_em, self.mortes[self.zona] = self.zona, self.mortes.get(self.zona, 0) + 1
            return "morte"

    def ler(self):
        """Lê o que há de novo, aos bocados. Devolve a lista de acontecimentos."""
        try:
            tam = self.f.stat().st_size
        except OSError:
            return []
        if tam < self.pos:  # o jogo recomeçou o ficheiro
            self.pos, self.resto = 0, b""
        if tam == self.pos:
            return []
        out = []
        with open(self.f, "rb") as h:
            h.seek(self.pos)
            while bloco := h.read(self.BLOCO):
                *linhas, self.resto = (self.resto + bloco).split(b"\n")
                self.resto = self.resto[-self.BLOCO:]
                out += [e for l in linhas if (e := self.linha(l.decode("utf-8", "replace")))]
            self.pos = h.tell()
        return out


# ---------- build ----------

def _limpo(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>|[{}]", "", s or "")).strip()


def ler_gems(por_id):
    """Dados das gems: (por id do ficheiro da build, por nome). Entre nomes iguais fica a que se cria com uma Uncut."""
    return por_id, {g["nome"]: g for g in sorted(por_id.values(), key=lambda g: g["nivel"])}


ATR = {"Str": "Strength", "Dex": "Dexterity", "Int": "Intelligence"}


def pede_gem(gem, nivel_personagem):
    """Atributos que a gem pede. Fórmula do Path of Building, igual às tabelas do poe2db."""
    return {a: int((5 + (nivel_personagem - 3) * 1.7) * (m / 100) ** .9 + .5) + 4
            for a, m in zip(ATR, gem["pede"] if gem else ()) if m}


class BuildInvalida(ValueError):
    """Com uma frase que se pode mostrar."""


MAX_BUILD = 5_000_000  # um ficheiro .build normal tem 40 KB


def ligacao(x):
    """Só endereços https normais chegam à janela ou ao browser."""
    return x if isinstance(x, str) and re.fullmatch(r"https://[\w.-]+(/[^\s\"'<>\\]*)?", x) and len(x) < 500 else ""


def ler_build(f, gems, nos, bases):
    """Ficheiro .build do jogo. Só "passives" e "skills" são precisos; o resto pode faltar.

    Vem da internet: os números passam por int() e os textos por str(), e quem chama apanha qualquer erro."""
    if Path(f).stat().st_size > MAX_BUILD:
        raise BuildInvalida(tr("ficheiro demasiado grande"))
    b = json.loads(Path(f).read_text(encoding="utf-8-sig"))
    if not isinstance(b, dict) or not (b.get("passives") or b.get("skills")):
        raise BuildInvalida(tr("não é uma build do Path of Exile 2"))
    por_id, por_nome = gems
    sumiram = set()  # o que a build pede e o jogo já não tem: sinal de que é de antes de uma atualização

    def ident(x):  # o formato aceita "id" ou {"id": "id", ...}
        return str(x["id"] if isinstance(x, dict) else x)

    def niveis(x):  # [de, até], ou só o primeiro nível
        v = x.get("level_interval", (1, 100)) if isinstance(x, dict) else (1, 100)
        a, z = map(int, v if isinstance(v, (list, tuple)) else (v, 100))
        a = min(max(a, 1), 100)
        return a, min(z, 100) if z >= a else 100

    def gem(x):
        k = ident(x).rsplit("/", 1)[-1]
        if k not in por_id:
            sumiram.add(k)
        return por_id[k]["nome"] if k in por_id else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"^(SupportGem|SkillGem)", "", k))

    pedidas = []
    for s in b.get("skills", []):
        de, ate = niveis(s)
        sups = [(gem(x), *(niveis(x) if isinstance(x, dict) and "level_interval" in x else (de, ate))) for x in (s.get("support_skills") or [] if isinstance(s, dict) else [])]
        pedidas.append((gem(s), de, ate, sups))
    fases = partir(pedidas)
    skills = [por_nome[x] for x in dict.fromkeys(s["nome"] for f in fases for s in f["skills"]) if x in por_nome]
    peso = {a: sum(g["pede"][k] for g in skills if g["tipo"] == "skill") for k, a in enumerate(ATR)}
    atributo = max(peso, key=peso.get)

    passos = {}
    for n, p in enumerate(b.get("passives", []), 1):
        (de, ate), i, p = niveis(p), ident(p), p if isinstance(p, dict) else {}
        if i in passos:  # o mesmo nó em dois intervalos: vale do primeiro ao último nível
            passos[i].update(de=min(de, passos[i]["de"]), ate=max(ate, passos[i]["ate"]))
            continue
        texto = _limpo(p.get("additional_text"))
        num = re.search(r"Step #(\d+)", texto)
        nome = nos.get(i, i)
        if i not in nos:
            sumiram.add(i)
        if nome == "Attribute":
            diz = re.search("|".join(ATR.values()), texto)  # o Path of Building escreve qual se escolhe
            nome = f"Attribute ({diz[0]})" if diz else tr("Attribute ({x}, se não te faltar outro)", x=ATR[atributo])
        passos[i] = {"n": n, "id": i, "num": int(num[1]) if num else n, "ws": ws if (ws := int(p.get("weapon_set") or 0)) in (1, 2) else 0,
                     "asc": i.startswith("Ascendancy"), "nome": nome, "de": de, "ate": ate}
    slots = {}
    for s in b.get("inventory_slots", []):
        linhas = [x for x in (_limpo(x) for x in (s.get("additional_text") or s.get("unique_name") or "").splitlines()) if x]
        tipo = re.sub(r"\d", "", str(s.get("inventory_id") or ""))
        if tipo == "Flask" and int(s.get("slot_x") or 0) >= 2:  # o Path of Building põe os charms ao lado dos frascos
            tipo = "Trinket"
        limpas = [re.sub(r" \([^)]*\)$", "", x) for x in linhas[:3]]  # num item raro a base vem depois do nome
        classe = next((bases[x][0] for x in limpas if x in bases), "")
        if not classe and tipo in ("Weapon", "Offhand"):  # num item mágico a base vem no meio do nome
            classe = next((bases[k][0] for k in sorted(bases, key=len, reverse=True) if any(k in x for x in limpas)), "")
        de, ate = niveis(s)
        slots.setdefault(tipo, []).append(
            {"base": linhas[0] if linhas else "", "classe": classe, "de": de, "ate": ate,
             "quer": [re.sub(r"^\d+\. |#%? (to )?|Adds # to |\(local\)", "", x).strip() for x in linhas if re.match(r"\d+\. ", x)]})
    build = {"nome": str(b.get("name") or ""), "link": ligacao(b.get("link")), "passos": list(passos.values()), "atributo": atributo,
             "classe": str(b.get("ascendancy") or ""), "asc": nos.get("asc:" + str(b.get("ascendancy") or ""), tr("ascendência")), "fases": fases, "slots": slots, "sumiram": len(sumiram)}
    return {**build, **no_nivel(build, 1, por_nome)}


def partir(pedidas):
    """[(skill, de, até, [(support, de, até)])] -> fases seguidas do nível 1 ao 100, sem sobreposições.

    Cada guia corta os níveis à sua maneira: por fases, skill a skill, com buracos. Aqui fica sempre uma só fase por nível.
    Num buraco continua a valer o que havia antes."""
    todas = [x[1:3] for x in pedidas] + [y[1:] for x in pedidas for y in x[3]]
    cortes = sorted({de for de, _ in todas} | {ate + 1 for _, ate in todas if ate < 100})
    out = []
    for de, ate in zip(cortes, [c - 1 for c in cortes[1:]] + [100]):
        skills = {}
        for nome, a, z, sups in pedidas:
            if a <= de <= z:
                skills[nome] = list(dict.fromkeys(skills.get(nome, []) + [x for x, a2, z2 in sups if a2 <= de <= z2]))
        lista = [{"nome": k, "supports": v} for k, v in skills.items()]
        if out and (not lista or lista == out[-1]["skills"]):
            out[-1]["ate"] = ate
        elif lista:
            out.append({"de": de if out else 1, "ate": ate, "skills": lista})
    return out


MARGEM = 3  # níveis: o que sai da build antes disto já não merece materiais nem pontos


def ultimos(fases):
    """Até que nível a build pede cada skill, e cada "skill|support"."""
    out = {}
    for f in fases:
        for s in f["skills"]:
            for k in (s["nome"], *(s["nome"] + "|" + x for x in s["supports"])):
                out[k] = max(f["ate"], out.get(k, 0))
    return out


def no_nivel(build, nivel, por_nome):
    """O que a build pede ao equipamento neste nível: armas, outra mão, charms e o que vale mais num item."""
    slots = {}
    for tipo, xs in build["slots"].items():
        agora = [x for x in xs if x["de"] <= nivel <= x["ate"]]
        perto = min(xs, key=lambda x: (x["ate"] < nivel, abs(x["de"] - nivel)))  # num buraco vale o que vem a seguir
        slots[tipo] = agora or [perto]
    fase = next((f["skills"] for f in build["fases"] if f["de"] <= nivel <= f["ate"]), [])
    skills = [por_nome[s["nome"]] for s in fase if s["nome"] in por_nome]
    armas = {x["classe"] for x in slots.get("Weapon", [])} & ARMAS
    aceita = [a for g in skills if (a := {{"Quarterstaff": "Quarterstaves", "Staff": "Staves"}.get(x, x + "s") for x in g.get("armas", [])} & ARMAS)]
    if not armas:  # o ficheiro não diz a arma: serve a que todas as skills aceitam ou, com dois conjuntos de armas, a de cada uma
        armas = (set.intersection(*aceita) or set.union(*aceita)) if aceita else set()
    escudos = {x["classe"] for x in slots.get("Offhand", [])} - {""}
    corpo = slots.get("BodyArmour", [{"base": ""}])[0]["base"]
    defesa = m[1] if (m := re.search(r"\((.*) Base\)$", corpo)) else build["atributo"]
    ataque = any("attack" in g["tags"] for g in skills if g["tipo"] == "skill") or not skills
    return {"armas": armas | (escudos & ARMAS), "aceitam": set.intersection(*aceita) if aceita else set(), "escudos": escudos - ARMAS, "charms": [x["base"] for x in slots.get("Trinket", []) if x["base"]],
            "elemental": e_elemental(skills), "slots_agora": slots, "pesos": pesos(build["atributo"], defesa, ataque, skills)}


def e_elemental(skills):
    """Se a maior parte dos ataques da build é de fogo, frio ou raio."""
    ataques = [g for g in skills if "attack" in g["tags"]]
    return sum(bool({"fire", "cold", "lightning"} & set(g["tags"])) for g in ataques) * 2 > len(ataques)


def pesos(atributo, defesa, ataque, skills):
    p = {**PESOS_BASE, **{ATR[a]: .6 if a == atributo else .2 for a in ATR},
         "armadura": .25 if "Str" in defesa else .08, "evasao": .25 if "Dex" in defesa else .08}
    if skills:
        p.update({"niveis de " + t: 25 * any(t in g["tags"] for g in skills) for t in ("melee", "projectile", "spell", "minion")})
    if not ataque:
        p.update({"dano fisico": 0, "dano elemental": 0, "vel. de ataque": 0, "leech": 0})
    return p


FIXAS = ["Rato esq.", "Rato dir.", "Q", "E", "R", "T", "F", "Rato meio", "Ctrl+Q", "Ctrl+E", "Ctrl+R", "Ctrl+T"]


def juntar_dados(texto, build, gems, conselhos):
    """Dados do jogo + o que se tira da build + os conselhos escritos à mão para ela, se houver."""
    com_asc = lambda x: json.loads(json.dumps(traduzir(x)).replace("{asc}", build["asc"]))
    d = com_asc(json.loads(texto))
    por_nome = gems[1]
    vida = {}  # skill -> (primeiro nível, último nível)
    for f in build["fases"]:
        for s in f["skills"]:
            de, ate = vida.get(s["nome"], (f["de"], f["ate"]))
            vida[s["nome"]] = (min(de, f["de"]), max(ate, f["ate"]))
    tipo = lambda x: por_nome.get(x, {}).get("tipo", "skill")
    barra = []
    for x, (de, ate) in vida.items():
        usadas = {t for _, t, a, z in barra if a <= ate and de <= z}
        barra.append([x, "sem tecla" if tipo(x) == "spirit" else next((t for t in FIXAS if t not in usadas), "sem tecla"), de, ate])
    c = next((c for c in conselhos if build["link"] and any(l in build["link"] for l in c["builds"])), {})
    c = com_asc(c)
    guia = c.get("guia", [])
    titulos = {g["titulo"] for g in d["guia"]}
    return {**d, "gem_min": {}, "asc_nota": "", "nao_subir": "", "barra": barra, "subir": [],
            "ordem_skills": list(vida), "pesquisas": [[tr("Botas com movimento"), '"movement speed"'],
                                                      [tr("Resistências"), '"(fire|cold|lightning|all elemental) resistance"'], [tr("Vida"), '"maximum life"']],
            **{k: v for k, v in c.items() if k != "builds"},
            "uso_material": {**d["uso_material"], **c.get("uso_material", {})},
            "uso_runa": {**d["uso_runa"], **c.get("uso_runa", {})}, "fontes": c.get("fontes", []) + d["fontes"],
            "guia": [g for g in guia if g["titulo"] not in titulos] + [next((x for x in guia if x["titulo"] == g["titulo"]), g) for g in d["guia"]],
            "bonus": [{**b, "da": c.get("bonus", {}).get(b["id"], b["da"])} for b in d["bonus"]]}


def ordenar(passos, mapa, classe=""):
    """Os nós por uma ordem que se possa clicar: cada um toca num que já se tem.

    A ordem do ficheiro vale, se der. O Path of Building grava-os baralhados: aí segue-se sempre para o notável mais perto."""
    dentro, viz = {p["id"]: p for p in passos}, lambda i: mapa.get(i, ())

    def alcance(raizes):
        visto, fila = {}, [(r, None) for r in raizes]
        for i, de in fila:  # a fila cresce enquanto se percorre: do mais perto para o mais longe
            if i not in visto:
                visto[i] = de
                fila += [(v, i) for v in viz(i) if v in dentro and v not in visto]
        return visto
    asc = [i for i in mapa.get("*inicio", ()) if i.startswith("Ascendancy")]
    # sem saber a classe, começa-se por onde se chega a mais nós
    inicio = next(iter(mapa.get("*" + classe, ())), None) or max((i for i in mapa.get("*inicio", ()) if i not in asc), key=lambda i: len(alcance([i])), default=None)
    raizes = {*asc, inicio}
    chega, tem, serve = alcance(raizes), set(raizes), True
    for p in passos:
        serve = serve and (p["id"] not in chega or any(v in tem for v in viz(p["id"])))
        tem.add(p["id"])
    if serve:
        return passos
    notavel, ordem, tem = set(mapa.get("*notavel", ())), [], dict.fromkeys(raizes)
    while True:
        perto = alcance(tem)
        faltam = [i for i in perto if i not in tem]
        if not faltam:
            break
        i, caminho = next((i for i in faltam if i in notavel), faltam[0]), []
        while i not in tem:
            caminho.append(i)
            i = perto[i]
        ordem += reversed(caminho)
        tem.update(dict.fromkeys(caminho))
    ordem = [i for i in ordem if i in dentro] + [i for i in dentro if i not in tem]  # no fim, os que a árvore que conheço não liga
    return [{**dentro[i], "num": k} for k, i in enumerate(ordem, 1)]


def passos_no_nivel(build, nivel, mapa, classe=""):
    """(os nós para já, os que só vêm mais tarde ou estão de saída)"""
    limite = min(nivel + MARGEM, 100)
    ja = [p for p in build["passos"] if p["de"] <= nivel and p["ate"] >= limite]
    return ordenar(ja, mapa, build.get("classe") or classe), [p for p in build["passos"] if p["ate"] >= nivel and not (p["de"] <= nivel and p["ate"] >= limite)]


def arvore(build, log, manual, mapa=None, passos=None):
    """Junta o log com as correções do utilizador e diz o que falta."""
    feitos = {i for i in log.passivas if manual.get(i) is not False} | {i for i, v in manual.items() if v}
    ja, outros = passos or passos_no_nivel(build, log.nivel, mapa or {})
    marca = lambda ps: [{**p, "nome": log.passivas.get(p["id"]) or p["nome"], "feito": p["id"] in feitos} for p in ps]
    ja, outros = marca(ja), marca(outros)
    passos = ja + outros
    normais = [p for p in passos if not p["asc"]]
    asc = [p for p in passos if p["asc"]]
    usa = {0: 0, 1: 0, 2: 0}
    for p in normais:
        usa[p["ws"]] += p["feito"]
    fora = [f"{n} ({i})" for i, n in log.passivas.items()
            if i in feitos and i not in {p["id"] for p in passos}]
    ganhos = log.nivel - 1 + sum(log.pontos_ato.values())
    livres = ganhos - usa[0] - max(usa[1], usa[2]) - len(fora)
    return {"passos": passos, "proximos": [p for p in ja if not p["asc"] and not p["feito"]][:6],
            "asc_proximo": next((p for p in ja if p["asc"] and not p["feito"]), None),
            "asc_feitos": sum(p["feito"] for p in asc), "asc_total": len(asc), "feitos": sum(p["feito"] for p in normais),
            "total": len(normais), "ganhos": ganhos, "livres": max(0, livres), "fora": fora}


def classe_base(x, nos):
    """"Titan" ou "Warrior1" -> "Warrior". Depois de ascender, o jogo escreve o nome da ascendência no lugar da classe."""
    return re.sub(r"\d\w*$", "", next((k[4:] for k, v in nos.items() if k.startswith("asc:") and v == x), x))


def outra_classe(build, log, nos):
    """(classe da build, classe da personagem) quando não são a mesma; None se são, ou se não se sabe."""
    da_build, minha = classe_base(build.get("classe") or "", nos), classe_base(log.classe, nos)
    conhecidas = {classe_base(k[4:], nos) for k in nos if k.startswith("asc:")}  # noutra língua o jogo escreve "Patrulheira": não dá para comparar
    return (da_build, minha) if da_build and minha in conhecidas and da_build != minha else None


def _z(s):
    return re.sub(r"^the ", "", s.lower().strip())


def premiados(lista, log):
    """Bónus de pontos que o log prova. O jogo diz quantos pontos deu, não por que missão."""
    feitos = set()
    com_pontos = [b for b in lista if b.get("pontos")]
    for ato, pontos_, ate in log.premios:
        # só pode ser uma missão deste ato, com estes pontos, de uma zona onde já tinha estado; se houver dúvida, não marca
        vistas = {_z(z) for z in log.zonas[:ate]}
        pode = [b["id"] for b in com_pontos if b["ato"] == ato and b["pontos"] == pontos_ and _z(b["zona"]) in vistas and b["id"] not in feitos]
        if len(pode) == 1:
            feitos.add(pode[0])
    for ato, total in log.pontos_ato.items():
        do_ato = [b for b in com_pontos if b["ato"] == ato]
        if total >= sum(b["pontos"] for b in do_ato):
            feitos |= {b["id"] for b in do_ato}
    asc = pontos_asc(log.passivas)  # quem gastou pontos da ascendência já acabou o Trial que os deu
    return feitos | {b["id"] for b in lista if asc >= b.get("asc", 99)}


def bonus(dados, log, marcados):
    out, provados, vistas = [], premiados(dados["bonus"], log), {_z(z) for z in log.zonas}
    feita = lambda i: marcados.get(i, i in provados)
    for b in dados["bonus"]:
        if s := next((s for s in sorted(b.get("segue", []), key=lambda s: _z(s["zona"]) != _z(log.zona)) if _z(s["zona"]) in vistas), None):  # já fez a primeira parte
            b = {**b, "onde": "", **s}
        m, pelo_log = marcados.get(b["id"]), b["id"] in provados
        visitada, aqui = _z(b["zona"]) in vistas, _z(b["zona"]) == _z(log.zona)
        feito = pelo_log if m is None else m
        out.append({**b, "feito": feito, "pelo_log": pelo_log and m is None, "visitada": visitada, "aqui": aqui,
                    "falhou": not feito and not aqui and (visitada or b["ato"] < log.ato_max) and all(map(feita, b.get("depois_de", [])))})
    return out


def pontos_asc(passivas):
    return sum(i.startswith("Ascendancy") for i in passivas)


def resistencias(equipados, lista_bonus, ato_max, mapas=False):
    """Cada ato acabado tira 10%; em mapas são 60%."""
    out = {}
    for e in ("Fogo", "Frio", "Raio"):
        # a resistência de um charm só vale nos segundos em que está ativo
        eq = sum(i["stats"].get(e, 0) + i["runas"].get(e, 0) for i in equipados if i["slot"] != "Charm")
        bo = sum(b["res"].get(e, 0) for b in lista_bonus if b["feito"] and b.get("res"))
        out[e] = eq + bo - (60 if mapas else 10 * (ato_max - 1))
    return out
