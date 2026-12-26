"""Portal Gremlin's rules: read items, log and build, and decide what to do. No windows or keys here."""
import hashlib
import json
import os
import re
import time
from functools import lru_cache
import xml.etree.ElementTree as ET
from pathlib import Path

SEP = "====="

# ---------- languages ----------
# The source sentences are Portuguese; languages/<code>.json translates each one. The tests fail if English lacks any.
TEXTOS = {}


def usar_lingua(f):
    """f = the language file, or None for Portuguese."""
    TEXTOS.clear()
    if f:
        TEXTOS.update(json.loads(Path(f).read_text(encoding="utf-8")))


def tr(frase, **v):
    frase = TEXTOS.get(frase, frase)
    return frase.format(**v) if v else frase


def corta(s, maximo):
    """Shortens a sentence to fit on top of the game, without splitting words."""
    return s if len(s) <= maximo else s[:maximo].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def traduzir(x):
    """Translates the sentences inside lists and dicts; dict keys and key names, which are saved and compared, don't change."""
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
SEM_DPS = {"Wands", "Staves", "Sceptres"}  # worth it for their spells, not their weapon damage
NOME_ARMA = {"Two Hand Maces": "maça de duas mãos", "One Hand Maces": "maça de uma mão", "Two Hand Swords": "espada de duas mãos",
             "One Hand Swords": "espada de uma mão", "Two Hand Axes": "machado de duas mãos", "One Hand Axes": "machado de uma mão",
             "Bows": "arco", "Crossbows": "besta", "Spears": "lança", "Daggers": "adaga", "Claws": "garra", "Flails": "mangual"}
DUAS_MAOS = {"Two Hand Maces", "Two Hand Swords", "Two Hand Axes", "Bows", "Crossbows", "Quarterstaves", "Staves", "Talismans"}
ESCUDOS = {"Bucklers", "Targes", "Foci", "Quivers"}  # plus anything ending in "Shields"
LUGARES = {"Anel": 2, "Charm": 6}  # charms: the game's maximum; how many a player has depends on the belt and quests
ORDEM = ["Arma", "Escudo", "Capacete", "Peito", "Luvas", "Botas", "Cinto", "Amuleto", "Anel",
         "Frasco de vida", "Frasco de mana", "Charm"]
LIXO = ("SALVAGE", "DISENCHANT", "VENDER")
GUARDAVEIS = ("GUARDAR", "TALVEZ", "VER PREÇO")  # the verdicts that say to keep the item
ELEM = {"Fire": "Fogo", "Cold": "Frio", "Lightning": "Raio", "Chaos": "Caos"}


# ---------- items ----------
RE_LOCAL = re.compile(r"\d+% increased (Physical Damage|Attack Speed|Armour|Evasion|Energy Shield|Critical Hit Chance$)|"
                      r"\+[\d.]+%? to (Armour|Evasion Rating|maximum Energy Shield|Critical Hit Chance)$|Adds \d+ to \d+ \w+ Damage$")

def e_item(t):
    return bool(re.match(r"\ufeff?\s*(Item Class|Rarity):", t or ""))


def _num(s):
    return float(s.replace(",", "."))


def ler_item(texto):
    """Shallow copy: callers can change fields without spoiling the cached version."""
    return dict(_ler_item(texto))


@lru_cache(maxsize=8192)  # every list is read again on every change; a smaller cache never hits with a long materials file
def _ler_item(texto):
    texto = re.sub(r"(?m)^You cannot use this item\..*\n\s*-{3,}\s*\n", "", texto)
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
    inc = inc_runa = ele_runa = 0.0  # to know the weapon's damage without its runes
    no_mod, dono = False, None

    def soma(alvo, k, v):
        alvo[k] = alvo.get(k, 0) + v

    for l in linhas:
        if l == "Unidentified":
            it["por_identificar"] = True
        if l.startswith("{"):
            no_mod = True
            m = re.search(r"\(Tier: (\d+)\)", l)
            # todos = [text, tier, "P" prefix, "S" suffix or "" implicit]; one affix can have two lines
            dono = [int(m[1]) if m else 0, "P" if "Prefix" in l else "S" if "Suffix" in l else ""]
            it["afixos"] += (afixo := l.startswith(("{ Prefix", "{ Suffix")))
            if afixo and (m := re.search(r"\(Tier: (\d+)\)", l)):
                it["tiers"].append(int(m[1]))
            continue
        if l.startswith("---"):
            no_mod, dono = False, None
        e_runa = l.endswith("(rune)")
        # "24(20-30)" -> "24"; only the player cares about the range
        c = re.sub(r"(?<=\d)\(-?[\d.,]+-[\d.,]+\)", "", l).replace("(rune)", "").split(" — ")[0]
        preso = "(fractured)" in c
        c = re.sub(r" \((fractured|crafted|desecrated|enchant)\)$", "", c.strip())
        if dono and c and not c.startswith("(") and not e_runa:
            it["todos"].append([c, *dono, preso])  # preso = fractured
        if m := re.match(r"(\d+)% increased Physical Damage$", c):
            inc, inc_runa = inc + int(m[1]) * (not e_runa), inc_runa + int(m[1]) * e_runa
        elif e_runa and (m := re.match(r"Adds (\d+) to (\d+) (?:Fire|Cold|Lightning|Chaos) Damage$", c)):
            ele_runa += (int(m[1]) + int(m[2])) / 2
        if m := re.match(r"Quality: \+(\d+)%", c):
            it["qualidade"] = int(m[1])
        elif m := re.match(r"Sockets: (.+)", c):
            it["sockets"] = len(m[1].split())
        elif m := re.match(r"Stack Size: ([^/]*\d[^/]*)/", c):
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
    # shortcut: flat physical damage from a rune stays in the sum; handle it if such runes appear
    sem = fis * (100 + inc) / (100 + inc + inc_runa)
    it["dps_sem_runas"], it["dps_fis_sem_runas"] = round((sem + max(ele - ele_runa, 0)) * aps, 1), round(sem * aps, 1)
    cl = it["classe"]
    it["slot"] = "Escudo" if cl in ESCUDOS or cl.endswith("Shields") else "Arma" if cl in ARMAS else SLOTS.get(cl, "")
    it["material"] = cl in MATERIAIS
    if it["slot"] not in ("Anel", "Amuleto", "Cinto"):  # on a weapon or armour, these are already in the numbers at the top of the item
        it["outros"] = [x for x in it["outros"] if not RE_LOCAL.match(x)]
    return it


PESOS_BASE = {"vida": 1, "Fogo": 1.2, "Frio": 1.2, "Raio": 1.2, "Caos": .5, "armadura": .25, "evasao": .08, "es": .4,
         "Strength": .6, "Dexterity": .2, "Intelligence": .2, "mana": .2, "movimento": 4, "vel. de ataque": 4,
         "dano fisico": 6, "dano elemental": 3, "niveis de melee": 60, "niveis de projectile": 0, "niveis de spell": 0, "niveis de minion": 0, "spirit": 1, "regen de vida": 2, "leech": 5}
# shortcut: a single set of weights, the open build's; pass it as a parameter if two are ever needed at once
PESOS = dict(PESOS_BASE)


def a_vinte(it):
    """How much a weapon's physical damage rises if quality goes to 20%."""
    return 1.2 / (1 + it["qualidade"] / 100) if it["qualidade"] < 20 and not it.get("corrompido") else 1


def com_vinte(it):
    """A weapon's score at 20% quality, to compare weapons on equal terms."""
    x, d = a_vinte(it), it["dps_fis"]
    return pontos(it | {"dps_fis": d * x, "dps": it["dps"] - d + d * x})


def com_runas(it):
    """What the item gives as it is, with the runes it already has."""
    return {k: it["stats"].get(k, 0) + it["runas"].get(k, 0) for k in {**it["stats"], **it["runas"]}}


def pontos(it, resist=None, runas=True):
    """The item's value for this build, with or without its runes."""
    if it["slot"] == "Arma":
        # the guide puts physical damage first
        dps, fis = (it["dps"], it["dps_fis"]) if runas else (it["dps_sem_runas"], it["dps_fis_sem_runas"])
        # shortcut: 5% per level is the least the game data shows (it goes up to 10%); crit assumes the normal +100% bonus
        niveis = sum(v for k, v in (com_runas(it) if runas else it["stats"]).items() if k.startswith("niveis de") and PESOS.get(k))
        return (fis + .7 * (dps - fis)) * 1.05 ** niveis * (1 + it["critico"] / 100)
    if it["slot"].startswith("Frasco"):
        return it["recupera"]
    total = 0
    # shortcut: armour a rune increases by % is still counted; it's a small amount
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
    """Of those in the same slot, the one that comes off. Chosen only here, so the item compared is the one that really comes off."""
    return min(meus, key=lambda e: pontos(e, resist))


def comparar(it, equipados, resist=None, build=None):
    """The item side by side with the one it would replace: (worn item, [[what, new, worn]]), or None if there's nothing to compare."""
    meus = [e for e in equipados if it["slot"] and e["slot"] == it["slot"]]
    if len(meus) < LUGARES.get(it["slot"], 1) or it["slot"] == "Charm" or it["por_identificar"] or it["classe"] in SEM_DPS or any(e["texto"] == it["texto"] for e in meus):
        return None
    meu = with_off_hand(it, trocado(meus, resist), equipados, build)[0]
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
    """What the player ends up with after the swap: [[what, now, after]], changes only. Resistances come without the 75% cap."""
    a, b = com_runas(it), com_runas(sai)
    linhas = [[tr(k), v, v - b.get(k, 0) + a.get(k, 0)] for k, v in (resist or {}).items()]
    linhas += [[k, atr[k], atr[k] - b.get(nome, 0) + a.get(nome, 0)] for k, nome in ATR.items() if atr.get(k) is not None]
    return [[k, round(x), round(y)] for k, x, y in linhas if round(x) != round(y)]


# names the official trade site uses in its filters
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
    """This item's mods as trade filters, most valuable first: [id, text, minimum, on]."""
    if it["raridade"] not in ("Magic", "Rare"):
        return []
    # life and resistances: the site adds the implicit and the mods, so the total counts
    out = [[TRADE_MOD[k], tr(MOSTRAR.get(k, k)), round(v * .8), True] for k, v in it["stats"].items() if k in ("vida", "Fogo", "Frio", "Raio", "Caos") and v * .8 >= 1]
    fogo, frio, raio = (it["stats"].get(k, 0) for k in ("Fogo", "Frio", "Raio"))
    if min(fogo, frio, raio) > 0:  # a single filter for all three, or one mod would take three places
        out = [x for x in out if x[0] not in (TRADE_MOD["Fogo"], TRADE_MOD["Frio"], TRADE_MOD["Raio"])]
        out.append(["pseudo.pseudo_total_elemental_resistance", tr("Resistências a fogo, frio e raio, somadas"), round((fogo + frio + raio) * .8), True])
    linhas = [x for x in it["todos"] if x[2]] or [[c, 0, "P", False] for c in it["mods"] + it["outros"]]
    for c, tier, _, preso in sorted(linhas, key=lambda x: (not RE_VALE.search(x[0]), x[1] or 9)):
        if re.search(r"maximum Life$|(Fire|Cold|Lightning|Chaos|Elemental).* Resistances?$", c) or it["slot"] in MAX_SOCKETS and RE_LOCAL.match(c) and "Critical" not in c:
            continue  # already in the sum, the DPS or the total defence
        nums = [abs(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", c)]
        molde = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", c)
        local = it["slot"] not in ("Anel", "Amuleto", "Cinto", "")
        achou = (local and tabela["local"].get(molde)) or tabela["geral"].get(molde) or tabela["local"].get(molde)
        if achou and nums:
            out.append([("fractured.stat_" if preso else "explicit.stat_") + achou, c, round(sum(nums) / len(nums) * .8, 1), bool(RE_VALE.search(c))])
    ligados = 0
    for x in out:  # with more than five on, the search hardly ever finds anything
        ligados += x[3]
        x[3] = x[3] and ligados <= 5
    return out


def pesquisa(tipo, minimos, dps=0, fisico=True, nivel=0, defesas=None):
    """The trade search: item type, minimum value per mod, minimum DPS and maximum level."""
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
    """Items with the same important mods, from 80% of this one's values: that's how to see a rare's price."""
    tipo = it["classe"] if it["classe"] in TRADE_TIPO else it["slot"]
    if tipo not in TRADE_TIPO:
        return None
    if it["raridade"] == "Normal":  # a base is worth its type and item level
        return {"type": re.sub(r"^(Superior|Exceptional) ", "", it["base"] or it["nome"]), "filters": {"type_filters": {"filters": {"ilvl": {"min": it["ilvl"]}, "rarity": {"option": "normal"}}}}}
    fisico = it["dps_fis"] >= it["dps"] * .7
    dps = 0 if it["classe"] in SEM_DPS else (it["dps_fis"] if fisico else it["dps"]) * .8
    q = pesquisa(tipo, {}, dps, fisico, defesas=defesas(it))
    q["stats"][0]["filters"] = [{"id": x[0], "value": {"min": x[2]}} for x in filtros if x[3]]
    return q


def melhor_que(slot, meu, build, resist, nivel):
    """What to search for to replace this piece: more DPS, or the same life and the resistance that's most needed."""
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
    # what the piece already gives can't be lost in the swap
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


# the mods players pay for: a T1 of something else (light, thorns, mana) doesn't make an item valuable
RE_VALE = re.compile(r"maximum Life$|maximum Energy Shield$|Resistances?$|Movement Speed$|to Spirit$|increased Spirit$|Level of all|Rarity of Items|"
                     r"(Cast|Attack) Speed$|increased (Spell|Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage$|as Extra|Critical|^Adds |"
                     r"increased (Armour|Evasion|Energy Shield)|all Attributes")


RE_CARO = re.compile(r"Movement Speed$|Level of all|Spirit$|Rarity of Items|as Extra|Critical Damage")


def topo(it):
    """Why this item may be worth currency to someone else, even if it doesn't suit the build; empty if nothing suggests it."""
    if it["todos"]:
        it = it | {"tiers": [t for c, t, tipo, _ in it["todos"] if t and tipo and RE_VALE.search(c)]}
    elif it["raridade"] == "Rare" and it["ilvl"] >= 65 and it["slot"] and not it["slot"].startswith(("Frasco", "Charm")):
        return tr("Não vejo os tiers: copia-o com o meu botão ou com Ctrl+Alt+C.")
    # shortcut: tiers only come with the advanced copy, which is what Mouse 5 asks for; without them there's no way to know
    if it["raridade"] in ("Magic", "Rare") and (sum(t <= 2 for t in it["tiers"]) >= 2 or sum(t <= 3 for t in it["tiers"]) >= 3):
        return tr("Tem vários mods dos melhores que existem.")
    # a single T1 is only worth something if it's a sought-after one; life or one resistance is everywhere
    if it["raridade"] in ("Magic", "Rare") and it["ilvl"] >= 65 and any(t == 1 and tipo and RE_CARO.search(c) for c, t, tipo, _ in it["todos"]):
        return tr("Tem um mod do melhor tier que existe.")
    if it["raridade"] in ("Magic", "Rare") and re.search(r"(?m)^\+[2-9](\(.*?\))? to Level of all .*Skills", it["texto"]):
        return tr("Sobe vários níveis de skills, que outra classe pode querer.")
    # shortcut: these marks were only seen in Path of Building files, not in a copy from the game
    if "(fractured)" in it["texto"] or re.search(r"(?m)^Fractured Item$", it["texto"]):
        return tr("Tem um mod fraturado, que serve para craft.")
    if re.search(r"(?m)^(Twice )?Corrupted$", it["texto"]) and it["raridade"] in ("Magic", "Rare") and "(enchant)" in it["texto"]:
        return tr("Está corrompido e ganhou um mod extra.")
    if it["raridade"] == "Normal" and it["ilvl"] >= 81 and it["slot"] and not it["slot"].startswith(("Frasco", "Charm")):
        return tr("Base branca de item level {n}: há quem a compre para craft.", n=it["ilvl"])
    if max_sockets(it) and (it["qualidade"] > 20 or it["sockets"] > max_sockets(it)):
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
    """(name, level, DPS) of the white base with the most DPS that can already be used, or None. Runeforged ones aren't sold like the others."""
    # len: data from an old version doesn't include the requirements
    podem = [((b[1] + b[2]) * b[3], nome, b[4][0]) for nome, b in bases.items()
             if len(b) == 5 and b[0] in classes and b[0] not in SEM_DPS and b[4][0] <= nivel and not nome.startswith(("Runeforged", "Runemastered"))
             and all(pede <= atr.get(a, pede) for a, pede in zip(("Str", "Dex", "Int"), b[4][1:]))]
    if not podem:
        return None
    dano, nome, pede = max(podem)
    return nome, pede, round(dano / 2)


def max_sockets(it):
    """How many sockets this item can normally have: 0 if none, or if it isn't gear with sockets."""
    if it["slot"] == "Arma":
        return 2 if it["classe"] in DUAS_MAOS else 1
    return 0 if it["classe"] == "Quivers" else 1 if it["slot"] == "Escudo" else MAX_SOCKETS.get(it["slot"], 0)


def hands_clash(weapon, off_hand, build):
    """Whether these two classes can't be worn together: a two-handed weapon takes both hands, except for bow and quiver.

    A build that lists both a two-handed weapon and a shield uses both (some passives allow it), or keeps each in its own set."""
    if weapon not in DUAS_MAOS:
        return False
    if off_hand == "Quivers":
        return weapon != "Bows"
    return not (build and build.get("escudos") and weapon in build.get("armas", ()))


def other_set(it, equipados, build):
    """A weapon the build uses, of a different kind from the one worn: it may belong to the player's other weapon set."""
    armas = build["armas"] if build else set()
    return it["slot"] == "Arma" and it["classe"] in armas and any(e["slot"] == "Arma" and e["classe"] != it["classe"] and e["classe"] in armas for e in equipados)


def with_off_hand(it, worn, equipados, build):
    """(what really comes off when this weapon replaces that one, the shield that comes off with it or None)."""
    off = next((e for e in equipados if e["slot"] == "Escudo" and it["slot"] == "Arma" and hands_clash(it["classe"], e["classe"], build)), None)
    if not off:
        return worn, None
    a, b = com_runas(worn), com_runas(off)
    return worn | {"stats": {k: a.get(k, 0) + b.get(k, 0) for k in {**a, **b}}, "runas": {}}, off


def serve_escudo(classe, armas, build):
    """What goes in the other hand. If the build doesn't say, it has to fit its weapons."""
    if build.get("escudos"):
        return classe in build["escudos"]
    if not armas:
        return True
    return "Bows" in armas if classe == "Quivers" else bool(armas - DUAS_MAOS)


def _alguns(xs):
    return "; ".join(xs[:2]) + (f" (+{len(xs) - 2})" if len(xs) > 2 else "")


def perdas(it, sai, resist, uso, outras=()):
    """What stops working after the swap. uso = {"atr": what they have, "pede": what the gems need, "spirit": skills using it, "mapas"}; outras = the pieces that stay."""
    a, b, out = com_runas(it), com_runas(sai), []
    if it["slot"] == "Botas" and (d := b.get("movimento", 0) - a.get("movimento", 0)) >= 5:
        out.append(tr("Perdes {n}% de velocidade de movimento, o mais importante numas botas.", n=round(d)))
    for k, nome in ATR.items():
        d, tem, pede = a.get(nome, 0) - b.get(nome, 0), uso["atr"].get(k), uso["pede"].get(k, 0)
        if d >= 0 or tem is None or tem + d < 0:  # below zero the typed value is certainly out of date
            continue
        if tem + d < pede:
            out.append(tr("Ficas com {n} {a} e as tuas gems pedem {p}: algumas deixam de funcionar.", n=tem + d, a=k, p=pede))
        for e in (it, *outras):
            if tem + d < e["pede"].get(k, 0) <= tem:
                out.append(tr("Ficas com {n} {a} e {x} pede {p}: deixas de o poder usar.", n=tem + d, a=k, x=e["nome"], p=e["pede"][k]))
    if (d := b.get("spirit", 0) - a.get("spirit", 0)) > 0 and uso["spirit"]:
        out.append(tr("Perdes {n} Spirit, que pode desligar {x}. Confirma no jogo se te chega.", n=d, x=", ".join(uso["spirit"])))
    for k, v in (resist or {}).items():
        fica = v - b.get(k, 0) + a.get(k, 0)
        # in maps all should be at 75%; in the campaign only warn about a big drop that leaves the player weak
        if fica < 70 and (v >= 75 or uso.get("mapas") and v - fica >= 5) or v - fica >= 15 and fica < 30:
            out.append(tr("{x} desce para {n}%, abaixo do máximo de 75%.", x=tr(k), n=fica))
    return out


def por_agora(it, equipados, nivel, build):
    """A weapon the build doesn't ask for, but that this level's skills accept and that hits much harder than the current one."""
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
    """What isn't worn but is good for something; empty if unknown."""
    nome, c = it["nome"] + " " + it["base"], it["classe"]
    return tr("Chave do Trial of the Sekhemas: é lá que ganhas pontos de ascendência. Não a vendas.") if "Barya" in nome else \
        tr("Chave do Trial of Chaos: é lá que ganhas pontos de ascendência. Não a vendas.") if "Ultimatum" in nome else \
        tr("Põe-se nas torres dos mapas, depois da campanha. Guarda-o.") if c in ("Tablet", "Tablets") else \
        tr("Encaixa num socket da árvore de passivas. Vê se os mods servem à tua build.") if c == "Jewels" else \
        tr("É de uma missão: não dá para vender. Leva-o a quem o pediu.") if c == "Quest Items" else ""


PERIGOS = "maximum Player Resist, maximum Resist, Recovery Rate, Penetrate, Critical, as Extra, Monster Damage"


def avaliar_waystone(it, perigos=""):
    """A map: says which mods from the danger list it has, before the player opens it."""
    maus = [c for c in it["texto"].splitlines() if not c.startswith("{") and any(p.strip().lower() in c.lower() for p in (perigos or PERIGOS).split(",") if p.strip())]
    return ("TALVEZ", [tr("Mods perigosos: {x}.", x="; ".join(maus))]) if maus else ("GUARDAR", [tr("Abre um mapa. Não vi mods da tua lista de perigos.")])


def clearly_better(new, old, resist=None):
    """Worth swapping: a few points more than the old one, not a rounding difference."""
    return pontos(new, resist) > pontos(old, resist) * 1.05 + (0 if new["slot"] == "Arma" else 2)


def avaliar(it, equipados, nivel=100, resist=None, build=None, uso=None):
    """Returns (verdict, reasons)."""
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
    armas = build["armas"] if build else set()  # empty: the build doesn't say, any will do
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
    if it["classe"] in SEM_DPS or it["slot"] == "Arma" and any(e["classe"] in SEM_DPS and (not armas or e["classe"] in armas) for e in no_lugar):
        return "GUARDAR", [tr("Arma de feitiços: ainda não a sei comparar. Vê se sobe o dano ou o nível dos teus feitiços.")]
    if it["slot"] == "Escudo" and any(e["slot"] == "Arma" and hands_clash(e["classe"], it["classe"], build) for e in equipados):
        return "GUARDAR", [tr("A arma que tens vestida ocupa as duas mãos: não podes usar isto ao mesmo tempo. Guarda-o para quando mudares de arma.")]
    cabe = LUGARES.get(it["slot"], 1)
    if it["slot"] == "Charm":
        return "GUARDAR", [tr("Charm: escolhe pelo efeito.")] + ([tr("A build pede {x}.", x=tr(" e ").join(build["charms"]))] if build and build["charms"] else [])
    if len(meus) < cabe:
        melhor, razoes = True, [tr("É o tipo de arma da tua build, e o que tens na mão não é.") if no_lugar and it["slot"] == "Arma" else
                                tr("Tens um lugar vazio em {x}.", x=tr(it["slot"])) if meus else tr("Não tens nada registado em {x}.", x=tr(it["slot"]))]
        if off := with_off_hand(it, it, equipados, build)[1]:
            razoes.append(tr("Ocupa as duas mãos: {x} sai também.", x=off["nome"]))
    else:
        pior = trocado(meus, resist)
        pior, off = with_off_hand(it, pior, equipados, build)
        if not (it["critico"] and pior["critico"]):  # Path of Building doesn't give the weapon's crit: without both, don't compare
            it, pior = it | {"critico": 0}, pior | {"critico": 0}
        graves = perdas(it, pior, resist, uso, [e for e in equipados if e["texto"] not in (pior["texto"], off and off["texto"])]) if uso else []
        if off:
            graves.insert(0, tr("Ocupa as duas mãos: {x} sai também.", x=off["nome"]))
        if it["slot"] == "Arma" and build and not build.get("elemental") and it["dps_fis"] < pior["dps_fis"] * .85:
            graves.append(tr("O DPS físico desce de {a} para {b}, e é dele que a tua build mais vive.", a=round(pior["dps_fis"]), b=round(it["dps_fis"])))
        if resist:  # the swap starts without the old item, so its resistances don't count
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
    if not melhor and other_set(it, equipados, build):
        return "TALVEZ", razoes + [tr("Pode ser a arma do teu outro conjunto de armas: a tua build usa mais do que um tipo. Não a destruas sem confirmar no jogo.")]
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
    """Like avaliar(), but for an item on sale: (COMPRAR buy, TALVEZ maybe or NÃO COMPRAR don't buy, reasons)."""
    if it["por_identificar"]:
        return "TALVEZ", [tr("Por identificar: não dá para saber se é bom.")]
    if not it["slot"]:
        return "TALVEZ", [para_que_serve(it) or tr("Não sei avaliar este tipo de item.")]
    v, r = avaliar(it, equipados, nivel, resist, build, uso)
    if v in ("EQUIPAR", "USAR POR AGORA"):
        return "COMPRAR", r
    fora, porque = descartar(it)
    if v == fora and r[-len(porque):] == porque:  # not useful; what to do with junk doesn't matter to someone who hasn't bought it
        r = r[:-len(porque)] or [tr("Pior do que o teu.")]
        return ("TALVEZ", r + [topo(it), tr("Não é para ti, mas podes conseguir vendê-lo a outros jogadores.")]) if topo(it) else ("NÃO COMPRAR", r)
    return "TALVEZ", r


def avaliar_stash(it, equipados, nivel=100, resist=None, build=None, uso=None):
    """Like avaliar(), but a stored item stops being worth it once the player outlevels it."""
    v, r = avaliar(it, equipados, nivel, resist, build, uso)
    sem_mov = it["stats"].get("movimento") and not any(
        e["stats"].get("movimento") for e in equipados if e["slot"] == "Botas")
    worn = [e for e in equipados if e["slot"] == it["slot"]]
    # jewellery asks for little or no level, so its level says nothing about its age
    old = it["slot"] not in ("", "Anel", "Amuleto", "Cinto") and nivel - it["nivel"] >= 12 and not other_set(it, equipados, build) \
        and worn and not clearly_better(it, trocado(worn, resist), resist)
    if v == "TALVEZ" and old and not sem_mov and it["stats"].get("spirit", 0) < SPIRIT_UTIL:
        v, r2 = descartar(it)
        return v, [tr("É de nível {a} e tu já és {b}: já não faz sentido guardá-lo.", a=it["nivel"] or 1, b=nivel)] + r2
    return v, r


SPIRIT_UTIL = 30  # what many permanent skills use: less than this is rarely enough for one more
MAX_SOCKETS = {"Arma": 2, "Peito": 2, "Capacete": 1, "Luvas": 1, "Botas": 1}
RUNA_RES = {"Fogo": "Desert Rune", "Frio": "Glacial Rune", "Raio": "Storm Rune"}


def melhorias(equipados, materiais, nivel, resist, saem=()):
    """What to do right now with the materials at hand, most important item first. saem = slots whose item is about to be replaced."""
    tem, out = dict(materiais), []

    def gasta(nome):
        achou = next((k for k in tem if nome in k and tem[k] > 0), None)
        if achou:
            tem[achou] -= 1
        return achou

    ordem = ["Arma", "Peito", "Botas", "Capacete", "Luvas", "Anel", "Amuleto", "Cinto", "Frasco de vida", "Frasco de mana"]
    for it in sorted((e for e in equipados if e["slot"] in ordem and e["slot"] not in saem), key=lambda e: ordem.index(e["slot"])):
        passos, dura = [], nivel - it["nivel"] < 12  # don't spend on items about to be replaced
        if it["corrompido"]:
            pass  # the game refuses orbs on it; runes still go into the sockets it has
        elif it["raridade"] == "Normal" and gasta("Orb of Transmutation"):
            passos.append(["Orb of Transmutation", tr("Está branco. Fica azul, com um mod.")])
        if it["corrompido"]:
            pass
        elif it["raridade"] == "Magic" and it["afixos"] < 2 and gasta("Orb of Augmentation"):
            passos.append(["Orb of Augmentation", tr("Só tem um mod e cabe outro.")])
        elif it["raridade"] == "Magic" and it["afixos"] == 2 and dura and not it["slot"].startswith("Frasco") and gasta("Regal Orb"):
            passos.append(["Regal Orb", tr("Junta um terceiro mod. Usa só se os dois que tem forem bons.")])
        cabe = max_sockets(it)
        if cabe and dura:
            # shortcut: the text doesn't say how many sockets are empty; only counted as empty if there's no rune at all
            vazios = it["sockets"] if not it["n_runas"] else 0
            for _ in range(0 if it["corrompido"] else cabe - it["sockets"]):
                if (it["raridade"] in ("Rare", "Unique") or it["nivel"] >= 16) and gasta("Artificer's Orb"):  # wasted on the first few pieces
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


# ---------- files ----------

def ler_lista(f):
    f = Path(f)
    if not f.exists():
        return []
    t = f.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    return [b.strip() for b in re.split(rf"^{SEP}$", t, flags=re.M) if b.strip()]


falha_ao_gravar = lambda f: None  # the app sets it, to warn the player


def gravar(f, texto):
    """Writes to a temporary file and swaps it in, so an interruption can't spoil the file."""
    f = Path(f)
    tmp = f.with_name(f.name + ".tmp")
    for resta in range(5, -1, -1):  # an antivirus or an editor may hold the file for a moment
        try:
            with open(tmp, "w", encoding="utf-8") as h:
                h.write(texto)
                h.flush()
                os.fsync(h.fileno())  # or a power cut could leave the swapped file empty
            return os.replace(tmp, f)
        except OSError:
            if not resta:
                falha_ao_gravar(f)
                raise
            time.sleep(.05)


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
    """Takes one unit of this material: lowers the stack or, if it was the last, removes the item."""
    for i in reversed(range(len(lista))):
        it = ler_item(lista[i])
        if it["nome"] == nome:
            menos = [re.sub(r"(Stack Size: )[^/\n]+", rf"\g<1>{it['pilha'] - 1}", lista[i], count=1)] if it["pilha"] > 1 else []
            return lista[:i] + menos + lista[i + 1:]
    return lista


def equipar(lista, texto, resist=None, build=None):
    """Puts the item in its slot, at the end of the list. Returns (new list, text that came off or None)."""
    novo = ler_item(texto)
    mesmos = [t for t in lista if ler_item(t)["slot"] == novo["slot"]]
    if texto in lista:
        return lista, None
    sai = None
    if len(mesmos) >= LUGARES.get(novo["slot"], 1):
        sai = trocado([ler_item(t) | {"lista": t} for t in mesmos], resist)["lista"]

    def clashes(t):  # the game takes off what can't be held together with the new piece
        old = ler_item(t)
        pair = {novo["slot"]: novo, old["slot"]: old}
        return set(pair) == {"Arma", "Escudo"} and hands_clash(pair["Arma"]["classe"], pair["Escudo"]["classe"], build)
    return [t for t in lista if t != sai and not clashes(t)] + [texto], sai


# ---------- Path of Building ----------
POB_SLOTS = {"Weapon 1": "", "Weapon 2": "Shields", "Helmet": "Helmets", "Body Armour": "Body Armours", "Gloves": "Gloves", "Boots": "Boots",
             "Amulet": "Amulets", "Ring 1": "Rings", "Ring 2": "Rings", "Belt": "Belts", "Flask 1": "Life Flasks", "Flask 2": "Mana Flasks",
             "Charm 1": "Charms", "Charm 2": "Charms", "Charm 3": "Charms", "Charm 4": "Charms", "Charm 5": "Charms", "Charm 6": "Charms"}


def _valor(linha):
    """"{range:0.5}+(20-30) to X" -> "+25 to X"; also strips the other tags."""
    m = re.match(r"((?:\{[^}]*\})*)(.*)", linha)
    r = re.search(r"\{range:([\d.]+)", m[1])

    def troca(x):
        a, b = float(x[1]), float(x[2])
        v = a + (float(r[1]) if r else .5) * (b - a)
        return f"{v:.1f}".rstrip("0").rstrip(".") if "." in x[0] else str(int(v + .5))
    return re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", troca, m[2]), "{rune}" in m[1]


def item_pob(raw, slot, bases):
    """Path of Building text -> the same format the game copies."""
    linhas = [l.strip() for l in raw.strip().splitlines() if l.strip() not in ("", SEP)]  # SEP would split the item in the lists
    fim = next((k for k, l in enumerate(linhas) if l.startswith("Implicits: ")), len(linhas))
    cab, mods = linhas[:fim], [_valor(l) for l in linhas[fim + 1:]]
    mods = [(t, runa) for t, runa in mods if not t.startswith("Bonded:")]  # only count for another class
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
    if len(info) >= 4:  # the file doesn't include the weapon's damage: work it out from the base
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
    # shortcut: without affixes in the file, each mod counts as one; a two-line mod may be counted twice
    afixos = [l.split(":")[0] for l in cab if re.match(r"(Prefix|Suffix): (?!None)", l)]
    normais = [t for t, runa in mods if not runa]
    if raridade in ("Magic", "Rare"):
        afixos = afixos or ["Prefix"] * min(len(normais), 2 if raridade == "Magic" else 6)
    out += [f"{{ {a} Modifier }}" for a in afixos] + normais
    return "\n".join(out)


def mesmo_item(a, b):
    """The same item, unchanged since it was last copied from the game."""
    a, b = ler_item(a), ler_item(b)
    if a["slot"] == b["slot"] == "Charm":  # the file doesn't include the charm's effect
        return a["nome"] == b["nome"]
    fora = ("armadura", "evasao", "es")
    limpa = lambda i: {k: v for k, v in {**i["stats"], **{"r " + k: v for k, v in i["runas"].items()}}.items() if k not in fora}
    x, y = limpa(a), limpa(b)
    return ((a["nome"], a["base"], a["raridade"], a["sockets"], a["qualidade"]) == (b["nome"], b["base"], b["raridade"], b["sockets"], b["qualidade"])
            and x.keys() == y.keys() and all(abs(x[k] - y[k]) <= 1 for k in x) and abs(a["dps"] - b["dps"]) <= 1 + a["dps"] * .03)


def ler_pob(texto, personagem, bases):
    """Reads a build saved by Path of Building. None if it isn't an import of this character."""
    raiz = ET.fromstring(texto)
    imp = raiz.find("Import")
    if imp is None or not personagem or (imp.get("lastCharacterHash") or "").lower() != hashlib.sha1(personagem.encode()).hexdigest():
        return None
    ativo = lambda pai, filho, attr: next((x for x in pai.findall(filho) if x.get("id") == pai.get(attr)), None) if pai is not None else None
    out = {"itens": [], "tenho": {}, "gem": {}, "atr": {}, "nos": 0}
    itens = raiz.find("Items")
    if (conj := ativo(itens, "ItemSet", "activeItemSet")) is not None:
        por_id = {i.get("id"): i.text or "" for i in itens.findall("Item")}
        for s in conj.findall("Slot"):
            if s.get("name") in POB_SLOTS and s.get("itemId") in por_id:
                try:  # an item that can't be read must never reach the saved lists
                    t = item_pob(por_id[s.get("itemId")], s.get("name"), bases)
                    ler_item(t)
                except (ValueError, KeyError, IndexError):
                    continue
                out["itens"].append(t)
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


# ---------- game log ----------

class Log:
    """Only reads what the game writes to Client.txt; never writes there."""
    # what others type in chat also goes to this file, always with the name before the text:
    # every event must come right after the game's prefix, or anyone could fake it
    RE_PREFIXO = re.compile(r"\S+ \S+ \d+ \w+ \[(?:INFO|DEBUG) Client \d+\] (.*)", re.S)
    RE_ENTRADA = re.compile(r"Async connecting to \S*login")
    RE_NIVEL = re.compile(r": (\S+) \(([^)]+)\) (is now level|chegou ao nível) (\d+)\s*$")
    RE_PASSIVA = re.compile(r"Successfully (allocated|unallocated|deallocated|refunded) passive skill id: (\S+?),? name: (.*)")
    RE_AREA = re.compile(r'Generating level (\d+) area "([^"]+)"')
    RE_ZONA = re.compile(r"\[SCENE\] Set Source \[([^\]]+)\]")
    RE_PONTOS = re.compile(r": You have received (\d+) Passive Skill Points")
    RE_MORTE = re.compile(r": (\S+) has been slain")
    DA_PERSONAGEM = ("classe", "nivel", "passivas", "pontos_ato", "premios", "ato_max", "zonas", "mortes", "morreu_em", "mapas", "superou")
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
        self.superou = False  # a level or a new zone since the last death

    PERSISTE = ("nome", "outras", "zona", "nivel_zona", "area", "ato", "ingles", *DA_PERSONAGEM)

    def estado(self):
        """Everything learnt from the log, as plain JSON."""
        return json.loads(json.dumps({k: getattr(self, k) for k in self.PERSISTE}))

    def repor(self, estado):
        """Starts from what was saved: the game's log may have been deleted since."""
        limpo = {k: v for k, v in estado.items() if k in self.PERSISTE and isinstance(v, type(getattr(self, k)))}
        blank = Log(self.f)
        for name, d in list(limpo.get("outras", {}).items()):
            limpo["outras"][name] = d = {k: getattr(blank, k) for k in self.DA_PERSONAGEM} | d  # older files may miss a field
        for d in (limpo, *limpo.get("outras", {}).values()):
            if "pontos_ato" in d:
                d["pontos_ato"] = {int(k): v for k, v in d["pontos_ato"].items()}
        vars(self).update(limpo)

    def na_cidade(self):
        a = self.area.lower()
        return a.endswith("town") or "hideout" in a and not a.startswith("map")

    def _trocar(self, nome):
        """Each character has its own level, tree and zones; going back to an old one finds everything as it was."""
        if self.nome:
            self.outras[self.nome] = {k: getattr(self, k) for k in self.DA_PERSONAGEM}
            if nome in self.outras:
                vars(self).update(self.outras.pop(nome))
            else:
                self._limpar()
        self.nome, self.entrou = nome, False

    def linha(self, l):
        """Processes one line; returns the kind of event, or None."""
        if not (m := self.RE_PREFIXO.match(l)):
            return None
        l = m[1]
        if self.RE_ENTRADA.match(l):
            self.entrou = True
            return "entrou"
        elif m := self.RE_NIVEL.match(l):
            if m[1] != self.nome:
                # shortcut: the game doesn't say which character entered. A new name only counts after a login: before that it's
                # someone in the party. Anything done between the login and the first level still goes to the previous character.
                if self.nome and not self.entrou:
                    return None
                self._trocar(m[1])
            self.entrou = False
            self.classe, self.nivel, self.ingles = m[2], int(m[4]), m[3] == "is now level"
            self.superou = True
            return "nivel"
        elif m := self.RE_PASSIVA.match(l):
            if m[1] == "allocated":
                self.passivas[m[2]] = m[3].strip()
            else:
                self.passivas.pop(m[2], None)
            return "passiva"
        elif m := self.RE_AREA.match(l):
            self.nivel_zona, self.area = int(m[1]), m[2]
            self.mapas = self.mapas or m[2].startswith(("Map", "G_Endgame"))  # the campaign is over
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
                self.superou = self.superou or not self.na_cidade()
                return "zona nova"
            return "zona"
        elif m := self.RE_PONTOS.match(l):
            self.pontos_ato[self.ato] = self.pontos_ato.get(self.ato, 0) + int(m[1])
            self.premios.append((self.ato, int(m[1]), len(self.zonas)))
            return "pontos"
        elif (m := self.RE_MORTE.match(l)) and m[1] == self.nome:
            self.morreu_em, self.mortes[self.zona], self.superou = self.zona, self.mortes.get(self.zona, 0) + 1, False
            return "morte"

    def ler(self):
        """Reads what is new, in chunks. Returns the list of events."""
        try:
            tam = self.f.stat().st_size
        except OSError:
            return []
        if tam < self.pos:  # the game restarted the file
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
    return re.sub(r"\s+", " ", re.sub(r"<[^<>]*>|[{}]", "", s or "")).strip()  # [^<>]: many "<" must not take hours


def ler_gems(por_id):
    """Gem data: (by the build file's id, by name). Among equal names, the one an Uncut can create stays."""
    return por_id, {g["nome"]: g for g in sorted(por_id.values(), key=lambda g: g["nivel"])}


ATR = {"Str": "Strength", "Dex": "Dexterity", "Int": "Intelligence"}


def pede_gem(gem, nivel_personagem):
    """Attributes the gem asks for. Path of Building's formula, same as poe2db's tables."""
    return {a: int((5 + (nivel_personagem - 3) * 1.7) * (m / 100) ** .9 + .5) + 4
            for a, m in zip(ATR, gem["pede"] if gem else ()) if m}


class BuildInvalida(ValueError):
    """With a sentence that can be shown."""


MAX_BUILD = 500_000  # a normal .build file is 40 KB
# a file made with bad intent must not freeze the app: the time grows with the square of these
MAX_PASSOS, MAX_SKILLS, MAX_SUPPORTS, MAX_PECAS = 1000, 300, 20, 200


def ligacao(x):
    """Only normal https addresses reach the window or the browser."""
    return x if isinstance(x, str) and re.fullmatch(r"https://[\w.-]+(/[^\s\"'<>\\]*)?", x) and len(x) < 500 else ""


def ler_build(f, gems, nos, bases):
    """The game's .build file. Only "passives" and "skills" are needed; the rest may be missing.

    It comes from the internet: numbers go through int() and texts through str(), and the caller catches any error."""
    if Path(f).stat().st_size > MAX_BUILD:
        raise BuildInvalida(tr("ficheiro demasiado grande"))
    b = json.loads(Path(f).read_text(encoding="utf-8-sig"))
    b = json.loads(json.dumps(b, ensure_ascii=False).encode("utf-8", "replace"))
    if not isinstance(b, dict) or not (b.get("passives") or b.get("skills")):
        raise BuildInvalida(tr("não é uma build do Path of Exile 2"))
    if any(len(b.get(k) or []) > m for k, m in (("passives", MAX_PASSOS), ("skills", MAX_SKILLS), ("inventory_slots", MAX_PECAS))) or \
            any(isinstance(s, dict) and len(s.get("support_skills") or []) > MAX_SUPPORTS for s in b.get("skills") or []):
        raise BuildInvalida(tr("ficheiro demasiado grande"))
    por_id, por_nome = gems
    sumiram = set()  # what the build asks for and the game no longer has: a sign it predates an update

    def ident(x):  # the format accepts "id" or {"id": "id", ...}
        return str(x["id"] if isinstance(x, dict) else x)

    def niveis(x):  # [from, to], or just the first level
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
        if i in passos:  # the same node in two ranges: valid from the first to the last level
            passos[i].update(de=min(de, passos[i]["de"]), ate=max(ate, passos[i]["ate"]))
            continue
        texto = _limpo(p.get("additional_text"))
        num = re.search(r"Step #(\d+)", texto)
        nome = nos.get(i) or _limpo(i)[:80]  # ends up in estado.md: no line breaks from the file
        if i not in nos:
            sumiram.add(i)
        if nome == "Attribute":
            diz = re.search("|".join(ATR.values()), texto)  # Path of Building writes which one is chosen
            nome = f"Attribute ({diz[0]})" if diz else tr("Attribute ({x}, se não te faltar outro)", x=ATR[atributo])
        passos[i] = {"n": n, "id": i, "num": int(num[1]) if num else n, "ws": ws if (ws := int(p.get("weapon_set") or 0)) in (1, 2) else 0,
                     "asc": i.startswith("Ascendancy"), "nome": nome, "de": de, "ate": ate}
    slots = {}
    for s in b.get("inventory_slots", []):
        linhas = [x for x in (_limpo(x) for x in (s.get("additional_text") or s.get("unique_name") or "").splitlines()) if x]
        tipo = re.sub(r"\d", "", str(s.get("inventory_id") or ""))
        if tipo == "Flask" and int(s.get("slot_x") or 0) >= 2:  # Path of Building puts charms next to the flasks
            tipo = "Trinket"
        limpas = [re.sub(r" \([^)]*\)$", "", x) for x in linhas[:3]]  # on a rare item the base comes after the name
        classe = next((bases[x][0] for x in limpas if x in bases), "")
        if not classe and tipo in ("Weapon", "Offhand"):  # on a magic item the base is in the middle of the name
            classe = next((bases[k][0] for k in sorted(bases, key=len, reverse=True) if any(k in x for x in limpas)), "")
        de, ate = niveis(s)
        slots.setdefault(tipo, []).append(
            {"base": linhas[0] if linhas else "", "classe": classe, "de": de, "ate": ate,
             "quer": [re.sub(r"^\d+\. |#%? (to )?|Adds # to |\(local\)", "", x).strip() for x in linhas if re.match(r"\d+\. ", x)]})
    build = {"nome": str(b.get("name") or ""), "link": ligacao(b.get("link")), "passos": list(passos.values()), "atributo": atributo,
             "classe": str(b.get("ascendancy") or ""), "asc": nos.get("asc:" + str(b.get("ascendancy") or ""), tr("ascendência")), "fases": fases, "slots": slots, "sumiram": len(sumiram)}
    return {**build, **no_nivel(build, 1, por_nome)}


def partir(pedidas):
    """[(skill, from, to, [(support, from, to)])] -> consecutive phases from level 1 to 100, without overlaps.

    Every guide splits levels its own way: by phases, skill by skill, with gaps. Here there is always one phase per level.
    In a gap, whatever came before still holds."""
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


MARGEM = 3  # levels: anything leaving the build sooner than this no longer deserves materials or points


def ultimos(fases):
    """Up to which level the build asks for each skill, and each "skill|support"."""
    out = {}
    for f in fases:
        for s in f["skills"]:
            for k in (s["nome"], *(s["nome"] + "|" + x for x in s["supports"])):
                out[k] = max(f["ate"], out.get(k, 0))
    return out


def no_nivel(build, nivel, por_nome):
    """What the build asks of the gear at this level: weapons, other hand, charms and what matters most on an item."""
    slots = {}
    for tipo, xs in build["slots"].items():
        agora = [x for x in xs if x["de"] <= nivel <= x["ate"]]
        perto = min(xs, key=lambda x: (x["ate"] < nivel, abs(x["de"] - nivel)))  # in a gap, what comes next holds
        slots[tipo] = agora or [perto]
    fase = next((f["skills"] for f in build["fases"] if f["de"] <= nivel <= f["ate"]), [])
    skills = [por_nome[s["nome"]] for s in fase if s["nome"] in por_nome]
    armas = {x["classe"] for x in slots.get("Weapon", [])} & ARMAS
    aceita = [a for g in skills if (a := {{"Quarterstaff": "Quarterstaves", "Staff": "Staves"}.get(x, x + "s") for x in g.get("armas", [])} & ARMAS)]
    if not armas:  # the file doesn't name the weapon: use the one every skill accepts or, with two weapon sets, one for each
        armas = (set.intersection(*aceita) or set.union(*aceita)) if aceita else set()
    escudos = {x["classe"] for x in slots.get("Offhand", [])} - {""}
    corpo = slots.get("BodyArmour", [{"base": ""}])[0]["base"]
    defesa = m[1] if (m := re.search(r"\((.*) Base\)$", corpo)) else build["atributo"]
    ataque = any("attack" in g["tags"] for g in skills if g["tipo"] == "skill") or not skills
    return {"armas": armas | (escudos & ARMAS), "aceitam": set.intersection(*aceita) if aceita else set(), "escudos": escudos - ARMAS, "charms": [x["base"] for x in slots.get("Trinket", []) if x["base"]],
            "elemental": e_elemental(skills), "slots_agora": slots, "pesos": pesos(build["atributo"], defesa, ataque, skills)}


def e_elemental(skills):
    """Whether most of the build's attacks are fire, cold or lightning."""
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
    """Game data + what comes from the build + the hand-written advice for it, if any."""
    com_asc = lambda x: json.loads(json.dumps(traduzir(x)).replace("{asc}", build["asc"]))
    d = com_asc(json.loads(texto))
    por_nome = gems[1]
    vida = {}  # skill -> (first level, last level)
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
    """The nodes in an order that can be clicked: each touches one already taken.

    The file's order holds, if it works. Path of Building saves them shuffled: then always go to the nearest notable."""
    dentro, viz = {p["id"]: p for p in passos}, lambda i: mapa.get(i, ())

    def alcance(raizes):
        visto, fila = {}, [(r, None) for r in raizes]
        for i, de in fila:  # the queue grows while being walked: nearest to farthest
            if i not in visto:
                visto[i] = de
                fila += [(v, i) for v in viz(i) if v in dentro and v not in visto]
        return visto
    asc = [i for i in mapa.get("*inicio", ()) if i.startswith("Ascendancy")]
    # without knowing the class, start from where the most nodes can be reached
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
    ordem = [i for i in ordem if i in dentro] + [i for i in dentro if i not in tem]  # last, the ones the known tree doesn't connect
    return [{**dentro[i], "num": k} for k, i in enumerate(ordem, 1)]


def passos_no_nivel(build, nivel, mapa, classe=""):
    """(the nodes for now, the ones that only come later or are on their way out)"""
    limite = min(nivel + MARGEM, 100)
    ja = [p for p in build["passos"] if p["de"] <= nivel and p["ate"] >= limite]
    return ordenar(ja, mapa, build.get("classe") or classe), [p for p in build["passos"] if p["ate"] >= nivel and not (p["de"] <= nivel and p["ate"] >= limite)]


def arvore(build, log, manual, mapa=None, passos=None):
    """Joins the log with the player's corrections and says what is missing."""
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
    livres = ganhos - usa[0] - max(usa[1], usa[2]) - sum("(Ascendancy" not in x for x in fora)
    return {"passos": passos, "proximos": [p for p in ja if not p["asc"] and not p["feito"]][:6],
            "asc_proximo": next((p for p in ja if p["asc"] and not p["feito"]), None),
            "asc_feitos": sum(p["feito"] for p in asc), "asc_total": len(asc), "feitos": sum(p["feito"] for p in normais),
            "total": len(normais), "ganhos": ganhos, "livres": max(0, livres), "fora": fora}


def classe_base(x, nos):
    """"Titan" or "Warrior1" -> "Warrior". After ascending, the game writes the ascendancy's name in place of the class."""
    return re.sub(r"\d\w*$", "", next((k[4:] for k, v in nos.items() if k.startswith("asc:") and v == x), x))


def outra_classe(build, log, nos):
    """(build's class, character's class) when they differ; None if they match, or if unknown."""
    da_build, minha = classe_base(build.get("classe") or "", nos), classe_base(log.classe, nos)
    conhecidas = {classe_base(k[4:], nos) for k in nos if k.startswith("asc:")}  # in another language the game writes "Patrulheira": can't be compared
    return (da_build, minha) if da_build and minha in conhecidas and da_build != minha else None


def _z(s):
    return re.sub(r"^the | \(past\)$", "", s.lower().strip())


def premiados(lista, log):
    """Point bonuses the log proves. The game says how many points it gave, not for which quest."""
    feitos = set()
    com_pontos = [b for b in lista if b.get("pontos")]
    for ato, pontos_, ate in log.premios:
        # it has to be a quest from this act, with this many points, in a zone already visited; if in doubt, don't tick it
        vistas = {_z(z) for z in log.zonas[:ate]}
        pode = [b["id"] for b in com_pontos if b["ato"] == ato and b["pontos"] == pontos_ and _z(b["zona"]) in vistas and b["id"] not in feitos]
        if len(pode) == 1:
            feitos.add(pode[0])
    for ato, total in log.pontos_ato.items():
        do_ato = [b for b in com_pontos if b["ato"] == ato]
        if total >= sum(b["pontos"] for b in do_ato):
            feitos |= {b["id"] for b in do_ato}
    asc = pontos_asc(log.passivas)  # whoever spent ascendancy points has already finished the Trial that gave them
    return feitos | {b["id"] for b in lista if asc >= b.get("asc", 99)}


def bonus(dados, log, marcados):
    out, provados, vistas = [], premiados(dados["bonus"], log), {_z(z) for z in log.zonas}
    feita = lambda i: marcados.get(i, i in provados)
    for b in dados["bonus"]:
        if s := next((s for s in sorted(b.get("segue", []), key=lambda s: _z(s["zona"]) != _z(log.zona)) if _z(s["zona"]) in vistas), None):  # the first part is already done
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
    """Each finished act takes 10%; in maps it's 60%."""
    out = {}
    for e in ("Fogo", "Frio", "Raio"):
        # a charm's resistance only holds for the seconds it's active
        eq = sum(i["stats"].get(e, 0) + i["runas"].get(e, 0) for i in equipados if i["slot"] != "Charm")
        bo = sum(b["res"].get(e, 0) for b in lista_bonus if b["feito"] and b.get("res"))
        out[e] = eq + bo - (60 if mapas else 10 * (ato_max - 1))
    return out
