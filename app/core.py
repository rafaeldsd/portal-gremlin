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
TEXTS = {}


def use_language(f):
    """f = the language file, or None for Portuguese."""
    TEXTS.clear()
    if f:
        TEXTS.update(json.loads(Path(f).read_text(encoding="utf-8")))


def tr(sentence, **v):
    sentence = TEXTS.get(sentence, sentence)
    return sentence.format(**v) if v else sentence


def shorten(s, maximum):
    """Shortens a sentence to fit on top of the game, without splitting words."""
    return s if len(s) <= maximum else s[:maximum].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


def translate(x):
    """Translates the sentences inside lists and dicts; dict keys and key names, which are saved and compared, don't change."""
    if isinstance(x, dict):
        return {k: v if k in ("game_keys", "skill_bar") else translate(v) for k, v in x.items()}
    if isinstance(x, list):
        return [translate(v) for v in x]
    return tr(x) if isinstance(x, str) else x


MATERIAL_CLASSES = {"Stackable Currency", "Uncut Skill Gems", "Uncut Support Gems", "Uncut Spirit Gems",
             "Augment", "Support Gems", "Skill Gems", "Spirit Gems", "Omens", "Essences", "Runes", "Soul Cores"}
SLOTS = {"Two Hand Maces": "Weapon", "Body Armours": "Body Armour", "Helmets": "Helmet", "Gloves": "Gloves",
         "Boots": "Boots", "Belts": "Belt", "Rings": "Ring", "Amulets": "Amulet",
         "Life Flasks": "Life Flask", "Mana Flasks": "Mana Flask", "Charms": "Charm"}
WEAPON_CLASSES = {"Two Hand Maces", "One Hand Maces", "One Hand Swords", "Two Hand Swords", "One Hand Axes", "Two Hand Axes", "Daggers",
              "Claws", "Spears", "Flails", "Bows", "Crossbows", "Quarterstaves", "Staves", "Wands", "Sceptres",
              "Talismans", "Traps"}
NO_DPS = {"Wands", "Staves", "Sceptres"}  # worth it for their spells, not their weapon damage
WEAPON_NAMES = {"Two Hand Maces": "two-handed mace", "One Hand Maces": "one-handed mace", "Two Hand Swords": "two-handed sword",
             "One Hand Swords": "one-handed sword", "Two Hand Axes": "two-handed axe", "One Hand Axes": "one-handed axe",
             "Bows": "bow", "Crossbows": "crossbow", "Spears": "spear", "Daggers": "dagger", "Claws": "claw", "Flails": "flail"}
TWO_HANDED = {"Two Hand Maces", "Two Hand Swords", "Two Hand Axes", "Bows", "Crossbows", "Quarterstaves", "Staves", "Talismans"}
OFF_HANDS = {"Bucklers", "Targes", "Foci", "Quivers"}  # plus anything ending in "Shields"
SLOT_COUNTS = {"Ring": 2, "Charm": 6}  # charms: the game's maximum; how many a player has depends on the belt and quests
SLOT_ORDER = ["Weapon", "Shield", "Helmet", "Body Armour", "Gloves", "Boots", "Belt", "Amulet", "Ring",
         "Life Flask", "Mana Flask", "Charm"]
JUNK = ("SALVAGE", "DISENCHANT", "SELL")
KEEPABLE = ("KEEP", "MAYBE", "CHECK PRICE")  # the verdicts that say to keep the item
ELEM = {"Fire": "Fire", "Cold": "Cold", "Lightning": "Lightning", "Chaos": "Chaos"}


# ---------- items ----------
RE_LOCAL = re.compile(r"\d+% increased (Physical Damage|Attack Speed|Armour|Evasion|Energy Shield|Critical Hit Chance$)|"
                      r"\+[\d.]+%? to (Armour|Evasion Rating|maximum Energy Shield|Critical Hit Chance)$|Adds \d+ to \d+ \w+ Damage$")

def is_item(t):
    return bool(re.match(r"\ufeff?\s*(Item Class|Rarity):", t or ""))


def _num(s):
    return float(s.replace(",", "."))


def parse_item(text):
    """Shallow copy: callers can change fields without spoiling the cached version."""
    return dict(_parse_item(text))


@lru_cache(maxsize=8192)  # every list is read again on every change; a smaller cache never hits with a long materials file
def _parse_item(text):
    text = re.sub(r"(?m)^You cannot use this item\..*\n\s*-{3,}\s*\n", "", text)
    lines = [l.strip().replace("\u200b", "") for l in text.strip().lstrip("\ufeff").splitlines()]
    it = {"char_class": "", "rarity": "", "name": "", "base": "", "level": 0, "sockets": 0, "quality": 0,
          "stack": 1, "unidentified": False, "missing_attribute": [], "dps": 0.0, "stats": {}, "runes": {},
          "recovers": 0.0, "critical": 0.0, "ilvl": 0, "asks": {}, "mods": [], "all": [], "affixes": 0, "tiers": [], "others": []}
    cab = []
    for l in lines:
        if l.startswith("---"):
            break
        if l.startswith("Item Class:"):
            it["char_class"] = l.split(":", 1)[1].strip()
        elif l.startswith("Rarity:"):
            it["rarity"] = l.split(":", 1)[1].strip()
        elif l:
            cab.append(l)
    it["name"] = cab[0] if cab else "?"
    it["base"] = cab[1] if len(cab) > 1 else ""

    fis = element_of = aps = 0.0
    increased = increased_rune = rune_element = 0.0  # to know the weapon's damage without its runes
    in_mod, owner = False, None

    def total_of(target, k, v):
        target[k] = target.get(k, 0) + v

    for l in lines:
        if l == "Unidentified":
            it["unidentified"] = True
        if l.startswith("{"):
            in_mod = True
            m = re.search(r"\(Tier: (\d+)\)", l)
            # all = [text, tier, "P" prefix, "S" suffix or "" implicit]; one affix can have two lines
            owner = [int(m[1]) if m else 0, "P" if "Prefix" in l else "S" if "Suffix" in l else ""]
            it["affixes"] += (affix := l.startswith(("{ Prefix", "{ Suffix")))
            if affix and (m := re.search(r"\(Tier: (\d+)\)", l)):
                it["tiers"].append(int(m[1]))
            continue
        if l.startswith("---"):
            in_mod, owner = False, None
        is_rune = l.endswith("(rune)")
        # "24(20-30)" -> "24"; only the player cares about the range
        c = re.sub(r"(?<=\d)\(-?[\d.,]+-[\d.,]+\)", "", l).replace("(rune)", "").split(" — ")[0]
        stuck = "(fractured)" in c
        c = re.sub(r" \((fractured|crafted|desecrated|enchant)\)$", "", c.strip())
        if owner and c and not c.startswith("(") and not is_rune:
            it["all"].append([c, *owner, stuck])  # stuck = fractured
        if m := re.match(r"(\d+)% increased Physical Damage$", c):
            increased, increased_rune = increased + int(m[1]) * (not is_rune), increased_rune + int(m[1]) * is_rune
        elif is_rune and (m := re.match(r"Adds (\d+) to (\d+) (?:Fire|Cold|Lightning|Chaos) Damage$", c)):
            rune_element += (int(m[1]) + int(m[2])) / 2
        if m := re.match(r"Quality: \+(\d+)%", c):
            it["quality"] = int(m[1])
        elif m := re.match(r"Sockets: (.+)", c):
            it["sockets"] = len(m[1].split())
        elif m := re.match(r"Stack Size: ([^/]*\d[^/]*)/", c):
            it["stack"] = int(re.sub(r"\D", "", m[1]))
        elif c.startswith("Requires:"):
            if m := re.search(r"Level (\d+)", c):
                it["level"] = int(m[1])
            it["asks"] = {b: int(a) for a, b in re.findall(r"(\d+)(?: \(\w+\))? (Str|Dex|Int)", c)}
            it["missing_attribute"] = [f"{a} {b}" for a, b in re.findall(r"(\d+) \(unmet\) (Str|Dex|Int)", c)]
        elif m := re.match(r"(Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage: (.+)", c):
            med = sum((_num(a) + _num(b)) / 2 for a, b in re.findall(r"(\d+)-(\d+)", m[2]))
            if m[1] == "Physical":
                fis += med
            else:
                element_of += med
        elif m := re.match(r"Item Level: (\d+)", c):
            it["ilvl"] = int(m[1])
        elif m := re.match(r"Critical Hit Chance: ([\d.,]+)%", c):
            it["critical"] = _num(m[1])
        elif m := re.match(r"Attacks per Second: ([\d.,]+)", c):
            aps = _num(m[1])
        elif m := re.match(r"(Armour|Evasion Rating|Energy Shield): (\d+)", c):
            total_of(it["stats"], {"Armour": "armour", "Evasion Rating": "evasion", "Energy Shield": "es"}[m[1]], int(m[2]))
        elif m := re.match(r"Recovers ([\d.,]+)", c):
            it["recovers"] = _num(m[1])
        else:
            target = it["runes"] if is_rune else it["stats"]
            found = True
            if m := re.match(r"([+-]\d+) to maximum Life$", c):
                total_of(target, "life", int(m[1]))
            elif m := re.match(r"([+-]\d+) to maximum Mana$", c):
                total_of(target, "mana", int(m[1]))
            elif m := re.match(r"([+-]\d+)% to (.+?) Resistances?$", c):
                which = list(ELEM)[:3] if "all" in m[2] else [e for e in ELEM if e in m[2]]
                for e in which:
                    total_of(target, ELEM[e], int(m[1]))
            elif m := re.match(r"([+-]\d+) to (.+)", c):
                if m[2] == "all Attributes":
                    for a in ("Strength", "Dexterity", "Intelligence"):
                        total_of(target, a, int(m[1]))
                elif m[2] in ("Strength", "Dexterity", "Intelligence"):
                    total_of(target, m[2], int(m[1]))
                elif m[2] == "Spirit":
                    total_of(target, "spirit", int(m[1]))
                elif "Level of all Melee" in m[2] or m[2] == "Level of all Skills":
                    total_of(target, "melee levels", int(m[1]))
                elif x := re.match(r"Level of all (Projectile|Spell|Minion) Skills$", m[2]):
                    total_of(target, x[1].lower() + " levels", int(m[1]))
                else:
                    found = False
            elif m := re.match(r"(\d+)% increased Movement Speed", c):
                total_of(target, "movement speed", int(m[1]))
            elif (m := re.match(r"(\d+)% increased Attack Speed", c)) and not aps:
                total_of(target, "attack speed", int(m[1]))
            elif m := re.match(r"Adds (\d+) to (\d+) (\w+) damage to Attacks", c, re.I):
                total_of(target, "physical damage" if m[3] == "Physical" else "elemental damage", (int(m[1]) + int(m[2])) / 2)
            elif m := re.match(r"([\d.,]+) Life Regeneration per second", c):
                total_of(target, "life regeneration", _num(m[1]))
            elif m := re.match(r"Leeche?s? ([\d.,]+)% of Physical.* as (Life|Mana)", c, re.I):
                total_of(target, "leech", _num(m[1]))
            else:
                found = False
            if found:
                it["mods"].append(c)
            elif in_mod and not is_rune and not c.startswith("(") and "Light Radius" not in c:
                it["others"].append(c)
    it["text"] = text.strip()
    it["corrupted_item"] = bool(re.search(r"(?m)^(Twice )?Corrupted$", it["text"]))
    it["rune_count"] = sum(l.endswith("(rune)") for l in lines)
    it["dps"] = round((fis + element_of) * aps, 1)
    it["phys_dps"] = round(fis * aps, 1)
    # shortcut: flat physical damage from a rune stays in the sum; handle it if such runes appear
    without = fis * (100 + increased) / (100 + increased + increased_rune)
    it["dps_no_runes"], it["phys_dps_no_runes"] = round((without + max(element_of - rune_element, 0)) * aps, 1), round(without * aps, 1)
    cl = it["char_class"]
    it["slot"] = "Shield" if cl in OFF_HANDS or cl.endswith("Shields") else "Weapon" if cl in WEAPON_CLASSES else SLOTS.get(cl, "")
    it["material"] = cl in MATERIAL_CLASSES
    if it["slot"] not in ("Ring", "Amulet", "Belt"):  # on a weapon or armour, these are already in the numbers at the top of the item
        it["others"] = [x for x in it["others"] if not RE_LOCAL.match(x)]
    return it


BASE_WEIGHTS = {"life": 1, "Fire": 1.2, "Cold": 1.2, "Lightning": 1.2, "Chaos": .5, "armour": .25, "evasion": .08, "es": .4,
         "Strength": .6, "Dexterity": .2, "Intelligence": .2, "mana": .2, "movement speed": 4, "attack speed": 4,
         "physical damage": 6, "elemental damage": 3, "melee levels": 60, "projectile levels": 0, "spell levels": 0, "minion levels": 0, "spirit": 1, "life regeneration": 2, "leech": 5}
# shortcut: a single set of weights, the open build's; pass it as a parameter if two are ever needed at once
WEIGHTS = dict(BASE_WEIGHTS)


def at_twenty(it):
    """How much a weapon's physical damage rises if quality goes to 20%."""
    return 1.2 / (1 + it["quality"] / 100) if it["quality"] < 20 and not it.get("corrupted_item") else 1


def with_twenty(it):
    """A weapon's score at 20% quality, to compare weapons on equal terms."""
    x, d = at_twenty(it), it["phys_dps"]
    return points(it | {"phys_dps": d * x, "dps": it["dps"] - d + d * x})


def with_runes(it):
    """What the item gives as it is, with the runes it already has."""
    return {k: it["stats"].get(k, 0) + it["runes"].get(k, 0) for k in {**it["stats"], **it["runes"]}}


def points(it, resist=None, runes=True):
    """The item's value for this build, with or without its runes."""
    if it["slot"] == "Weapon":
        # the guide puts physical damage first
        dps, fis = (it["dps"], it["phys_dps"]) if runes else (it["dps_no_runes"], it["phys_dps_no_runes"])
        # shortcut: 5% per level is the least the game data shows (it goes up to 10%); crit assumes the normal +100% bonus
        levels = sum(v for k, v in (with_runes(it) if runes else it["stats"]).items() if k.endswith(" levels") and WEIGHTS.get(k))
        return (fis + .7 * (dps - fis)) * 1.05 ** levels * (1 + it["critical"] / 100)
    if it["slot"].endswith("Flask"):
        return it["recovers"]
    total = 0
    # shortcut: armour a rune increases by % is still counted; it's a small amount
    for k, v in (with_runes(it) if runes else it["stats"]).items():
        p = WEIGHTS.get(k, 0)
        if resist and k in ("Fire", "Cold", "Lightning"):
            p *= 1.8 if resist[k] < 0 else 1.4 if resist[k] < 30 else 1 if resist[k] < 75 else .2
        total += p * v
    return total


SHOW = {"es": "energy shield", "evasion": "evasion", "physical damage": "physical damage", "melee levels": "melee skill levels",
           "projectile levels": "projectile skill levels", "spell levels": "spell skill levels", "minion levels": "minion skill levels", "spirit": "Spirit"}


def differences(newcomer, old_item):
    out = []
    if newcomer["slot"] == "Weapon":
        out.append(f"{newcomer['dps'] - old_item['dps']:+.0f} DPS ({old_item['dps']:.0f} → {newcomer['dps']:.0f})")
        if any(x["dps"] - x["phys_dps"] >= 1 for x in (newcomer, old_item)):
            out.append(tr("{d} physical DPS", d=f"{newcomer["phys_dps"] - old_item["phys_dps"]:+.0f}"))
        if abs(d := newcomer["critical"] - old_item["critical"]) >= .5:
            out.append(tr("{d}% critical chance", d=f"{d:+.1f}"))
    if newcomer["slot"].endswith("Flask"):
        return [tr("recovers {a} → {b}", a=round(old_item["recovers"]), b=round(newcomer["recovers"]))]
    a, b = with_runes(newcomer), with_runes(old_item)
    for k in WEIGHTS:
        d = a.get(k, 0) - b.get(k, 0)
        if abs(d) >= 1:
            out.append(f"{d:+.0f} {tr(SHOW.get(k, k))}")
    return out


def swapped(my_pieces, resist=None):
    """Of those in the same slot, the one that comes off. Chosen only here, so the item compared is the one that really comes off."""
    return min(my_pieces, key=lambda e: points(e, resist))


def compare(it, equipped_items, resist=None, build=None):
    """The item side by side with the one it would replace: (worn item, [[what, new, worn]]), or None if there's nothing to compare."""
    my_pieces = [e for e in equipped_items if it["slot"] and e["slot"] == it["slot"]]
    if len(my_pieces) < SLOT_COUNTS.get(it["slot"], 1) or it["slot"] == "Charm" or it["unidentified"] or it["char_class"] in NO_DPS or any(e["text"] == it["text"] for e in my_pieces):
        return None
    mine = with_off_hand(it, swapped(my_pieces, resist), equipped_items, build)[0]
    if it["slot"] == "Weapon":
        lines = [["DPS", round(it["dps"]), round(mine["dps"])]]
        if any(x["dps"] - x["phys_dps"] >= 1 for x in (it, mine)):
            lines += [[tr("Physical DPS"), round(it["phys_dps"]), round(mine["phys_dps"])], [tr("Elemental DPS"), round(it["dps"] - it["phys_dps"]), round(mine["dps"] - mine["phys_dps"])]]
        if it["critical"] and mine["critical"] and abs(it["critical"] - mine["critical"]) >= .5:
            lines.append([tr("% critical chance"), it["critical"], mine["critical"]])
        return mine, lines + _side_by_side(it, mine)
    if it["slot"].endswith("Flask"):
        return mine, [[tr("recovers"), round(it["recovers"]), round(mine["recovers"])]]
    return mine, _side_by_side(it, mine)


def after(it, leaves, resist, attr):
    """What the player ends up with after the swap: [[what, now, after]], changes only. Resistances come without the 75% cap."""
    a, b = with_runes(it), with_runes(leaves)
    lines = [[tr(k), v, v - b.get(k, 0) + a.get(k, 0)] for k, v in (resist or {}).items()]
    lines += [[k, attr[k], attr[k] - b.get(name, 0) + a.get(name, 0)] for k, name in ATTRS.items() if attr.get(k) is not None]
    return [[k, round(x), round(y)] for k, x, y in lines if round(x) != round(y)]


# names the official trade site uses in its filters
TRADE_KIND = {"Helmet": "armour.helmet", "Body Armour": "armour.chest", "Gloves": "armour.gloves", "Boots": "armour.boots", "Belt": "accessory.belt",
              "Amulet": "accessory.amulet", "Ring": "accessory.ring", "Two Hand Maces": "weapon.twomace", "One Hand Maces": "weapon.onemace",
              "Two Hand Swords": "weapon.twosword", "One Hand Swords": "weapon.onesword", "Two Hand Axes": "weapon.twoaxe", "One Hand Axes": "weapon.oneaxe",
              "Bows": "weapon.bow", "Crossbows": "weapon.crossbow", "Spears": "weapon.spear", "Flails": "weapon.flail", "Daggers": "weapon.dagger",
              "Claws": "weapon.claw", "Quarterstaves": "weapon.warstaff", "Staves": "weapon.staff", "Wands": "weapon.wand", "Sceptres": "weapon.sceptre",
              "Jewels": "jewel", "Talismans": "weapon.talisman", "Quivers": "armour.quiver", "Foci": "armour.focus", "Bucklers": "armour.buckler"}
TRADE_MOD = {"Strength": "pseudo.pseudo_total_strength", "Dexterity": "pseudo.pseudo_total_dexterity", "Intelligence": "pseudo.pseudo_total_intelligence",
             "life": "pseudo.pseudo_total_life", "Fire": "pseudo.pseudo_total_fire_resistance", "Cold": "pseudo.pseudo_total_cold_resistance",
             "Lightning": "pseudo.pseudo_total_lightning_resistance", "Chaos": "pseudo.pseudo_total_chaos_resistance", "movement speed": "explicit.stat_2250533757",
             "spirit": "explicit.stat_3981240776", "melee levels": "explicit.stat_9187492", "projectile levels": "explicit.stat_1202301673",
             "spell levels": "explicit.stat_124131830", "minion levels": "explicit.stat_2162097452"}


def trade_filters(it, table_of):
    """This item's mods as trade filters, most valuable first: [id, text, minimum, on]."""
    if it["rarity"] not in ("Magic", "Rare"):
        return []
    # life and resistances: the site adds the implicit and the mods, so the total counts
    out = [[TRADE_MOD[k], tr(SHOW.get(k, k)), round(v * .8), True] for k, v in it["stats"].items() if k in ("life", "Fire", "Cold", "Lightning", "Chaos") and v * .8 >= 1]
    fire, cold_res, lightning_res = (it["stats"].get(k, 0) for k in ("Fire", "Cold", "Lightning"))
    if min(fire, cold_res, lightning_res) > 0:  # a single filter for all three, or one mod would take three places
        out = [x for x in out if x[0] not in (TRADE_MOD["Fire"], TRADE_MOD["Cold"], TRADE_MOD["Lightning"])]
        out.append(["pseudo.pseudo_total_elemental_resistance", tr("Fire, cold and lightning resistance, added up"), round((fire + cold_res + lightning_res) * .8), True])
    lines = [x for x in it["all"] if x[2]] or [[c, 0, "P", False] for c in it["mods"] + it["others"]]
    for c, tier, _, stuck in sorted(lines, key=lambda x: (not RE_WORTH.search(x[0]), x[1] or 9)):
        if re.search(r"maximum Life$|(Fire|Cold|Lightning|Chaos|Elemental).* Resistances?$", c) or it["slot"] in MAX_SOCKETS and RE_LOCAL.match(c) and "Critical" not in c:
            continue  # already in the sum, the DPS or the total defence
        nums = [abs(float(x)) for x in re.findall(r"\d+(?:\.\d+)?", c)]
        template = re.sub(r"[+-]?\d+(?:\.\d+)?", "#", c)
        local = it["slot"] not in ("Ring", "Amulet", "Belt", "")
        found = (local and table_of["local"].get(template)) or table_of["general"].get(template) or table_of["local"].get(template)
        if found and nums:
            out.append([("fractured.stat_" if stuck else "explicit.stat_") + found, c, round(sum(nums) / len(nums) * .8, 1), bool(RE_WORTH.search(c))])
    linked = 0
    for x in out:  # with more than five on, the search hardly ever finds anything
        linked += x[3]
        x[3] = x[3] and linked <= 5
    return out


def search(kind, minimums, dps=0, physical=True, level=0, defences=None):
    """The trade search: item type, minimum value per mod, minimum DPS and maximum level."""
    f = {"type_filters": {"filters": {"category": {"option": TRADE_KIND[kind]}}}}
    if dps:
        f["equipment_filters"] = {"filters": {"pdps" if physical else "dps": {"min": round(dps)}}}
    if defences:
        f.setdefault("equipment_filters", {"filters": {}})["filters"].update({k: {"min": round(v)} for k, v in defences.items()})
    if level:
        f["req_filters"] = {"filters": {"lvl": {"max": level}}}
    return {"filters": f, "stats": [{"type": "and", "filters": [{"id": TRADE_MOD[k], "value": {"min": round(v)}} for k, v in minimums.items() if round(v) > 0]}]}


def defences(it):
    return {b: it["stats"][a] * .8 for a, b in (("armour", "ar"), ("evasion", "ev"), ("es", "es")) if it["slot"] in MAX_SOCKETS and it["stats"].get(a, 0) >= 20}


def similar(it, filters_of=()):
    """Items with the same important mods, from 80% of this one's values: that's how to see a rare's price."""
    kind = it["char_class"] if it["char_class"] in TRADE_KIND else it["slot"]
    if kind not in TRADE_KIND:
        return None
    if it["rarity"] == "Normal":  # a base is worth its type and item level
        return {"type": re.sub(r"^(Superior|Exceptional) ", "", it["base"] or it["name"]), "filters": {"type_filters": {"filters": {"ilvl": {"min": it["ilvl"]}, "rarity": {"option": "normal"}}}}}
    physical = it["phys_dps"] >= it["dps"] * .7
    dps = 0 if it["char_class"] in NO_DPS else (it["phys_dps"] if physical else it["dps"]) * .8
    q = search(kind, {}, dps, physical, defences=defences(it))
    q["stats"][0]["filters"] = [{"id": x[0], "value": {"min": x[2]}} for x in filters_of if x[3]]
    return q


def better_than(slot, mine, build, resist, level):
    """What to search for to replace this piece: more DPS, or the same life and the resistance that's most needed."""
    if slot == "Weapon":
        kind = mine["char_class"] if mine["char_class"] in (build["weapons"] or {mine["char_class"]}) else sorted(build["weapons"])[0]
        if kind not in TRADE_KIND or kind in NO_DPS or not mine["dps"]:
            return None
        physical = not build.get("elemental")
        return search(kind, {}, (mine["phys_dps"] if physical else mine["dps"]) * 1.2, physical, level)
    if slot not in TRADE_KIND:
        return None
    has = with_runes(mine)
    worst = min((k for k in resist if k != "Chaos"), key=resist.get, default=None)
    # what the piece already gives can't be lost in the swap
    wants = {"life": max(has.get("life", 0), 10), **({"movement speed": max(has.get("movement speed", 0), 10)} if slot == "Boots" else {}),
            **{k: has[k] * .8 for k in ("Fire", "Cold", "Lightning", "Strength", "Dexterity", "Intelligence", "spirit") if has.get(k, 0) > 0},
            **{k: has[k] for k in has if k.endswith(" levels") and WEIGHTS.get(k) and has[k] > 0}}
    if worst and resist[worst] < 75:
        wants[worst] = has.get(worst, 0) + 10
    return search(slot, wants, level=level, defences=defences(mine))


def _side_by_side(a, b):
    a, b = with_runes(a), with_runes(b)
    pairs = [(k, round(a.get(k, 0), 1), round(b.get(k, 0), 1)) for k in BASE_WEIGHTS]
    return [[tr(SHOW.get(k, k)), x, y] for k, x, y in pairs if x or y]


def unique_item():
    return tr("Unique: it may be worth currency. See what other players sell it for before you destroy it.")


# the mods players pay for: a T1 of something else (light, thorns, mana) doesn't make an item valuable
RE_WORTH = re.compile(r"maximum Life$|maximum Energy Shield$|Resistances?$|Movement Speed$|to Spirit$|increased Spirit$|Level of all|Rarity of Items|"
                     r"(Cast|Attack) Speed$|increased (Spell|Physical|Elemental|Fire|Cold|Lightning|Chaos) Damage$|as Extra|Critical|^Adds |"
                     r"increased (Armour|Evasion|Energy Shield)|all Attributes")


RE_EXPENSIVE = re.compile(r"Movement Speed$|Level of all|Spirit$|Rarity of Items|as Extra|Critical Damage")


def top_tier(it):
    """Why this item may be worth currency to someone else, even if it doesn't suit the build; empty if nothing suggests it."""
    if it["all"]:
        it = it | {"tiers": [t for c, t, kind, _ in it["all"] if t and kind and RE_WORTH.search(c)]}
    elif it["rarity"] == "Rare" and it["ilvl"] >= 65 and it["slot"] and not it["slot"].endswith(("Flask", "Charm")):
        return tr("I can't see the tiers: copy it with my button or with Ctrl+Alt+C.")
    # shortcut: tiers only come with the advanced copy, which is what Mouse 5 asks for; without them there's no way to know
    if it["rarity"] in ("Magic", "Rare") and (sum(t <= 2 for t in it["tiers"]) >= 2 or sum(t <= 3 for t in it["tiers"]) >= 3):
        return tr("It has several of the best mods there are.")
    # a single T1 is only worth something if it's a sought-after one; life or one resistance is everywhere
    if it["rarity"] in ("Magic", "Rare") and it["ilvl"] >= 65 and any(t == 1 and kind and RE_EXPENSIVE.search(c) for c, t, kind, _ in it["all"]):
        return tr("It has a mod of the best tier there is.")
    if it["rarity"] in ("Magic", "Rare") and re.search(r"(?m)^\+[2-9](\(.*?\))? to Level of all .*Skills", it["text"]):
        return tr("It raises several skill levels, which another class may want.")
    # shortcut: these marks were only seen in Path of Building files, not in a copy from the game
    if "(fractured)" in it["text"] or re.search(r"(?m)^Fractured Item$", it["text"]):
        return tr("It has a fractured mod, which is useful for crafting.")
    if re.search(r"(?m)^(Twice )?Corrupted$", it["text"]) and it["rarity"] in ("Magic", "Rare") and "(enchant)" in it["text"]:
        return tr("It's corrupted and gained an extra mod.")
    if it["rarity"] == "Normal" and it["ilvl"] >= 81 and it["slot"] and not it["slot"].endswith(("Flask", "Charm")):
        return tr("White base with item level {n}: some players buy these for crafting.", n=it["ilvl"])
    if max_sockets(it) and (it["quality"] > 20 or it["sockets"] > max_sockets(it)):
        return tr("It has more quality or sockets than usual.")
    return ""


def discard(it):
    if it["rarity"] == "Unique":
        return "KEEP", [unique_item()]
    if why := top_tier(it):
        return "CHECK PRICE", [why, tr("It may be worth currency: check what similar ones sell for before destroying it.")]
    if it["slot"].endswith("Flask") or it["slot"] == "Charm":
        return "SELL", [tr("Worse than yours.")]
    if it["quality"] or it["sockets"]:
        o = [x for x in (tr("{n}% quality", n=it["quality"]) if it["quality"] else "",
                         f"{it['sockets']} socket(s)" if it["sockets"] else "") if x]
        return "SALVAGE", [tr("It has {x}.", x=tr(" and ").join(o))]
    if it["rarity"] in ("Magic", "Rare"):
        return "DISENCHANT", [tr("Gives shards. If you're short on gold, sell it.")]
    return "SELL", [tr("No quality or sockets.")]


def weapon_names(weapons):
    return tr(" or ").join(tr(WEAPON_NAMES.get(x, x)) for x in sorted(weapons))


def best_base(bases, classes, level, attr):
    """(name, level, DPS) of the white base with the most DPS that can already be used, or None. Runeforged ones aren't sold like the others."""
    # len: data from an old version doesn't include the requirements
    can_be = [((b[1] + b[2]) * b[3], name, b[4][0]) for name, b in bases.items()
             if len(b) == 5 and b[0] in classes and b[0] not in NO_DPS and b[4][0] <= level and not name.startswith(("Runeforged", "Runemastered"))
             and all(asks <= attr.get(a, asks) for a, asks in zip(("Str", "Dex", "Int"), b[4][1:]))]
    if not can_be:
        return None
    damage, name, asks = max(can_be)
    return name, asks, round(damage / 2)


def max_sockets(it):
    """How many sockets this item can normally have: 0 if none, or if it isn't gear with sockets."""
    if it["slot"] == "Weapon":
        return 2 if it["char_class"] in TWO_HANDED else 1
    return 0 if it["char_class"] == "Quivers" else 1 if it["slot"] == "Shield" else MAX_SOCKETS.get(it["slot"], 0)


def hands_clash(weapon, off_hand, build):
    """Whether these two classes can't be worn together: a two-handed weapon takes both hands, except for bow and quiver.

    A build that lists both a two-handed weapon and a shield uses both (some passives allow it), or keeps each in its own set."""
    if weapon not in TWO_HANDED:
        return False
    if off_hand == "Quivers":
        return weapon != "Bows"
    return not (build and build.get("shields") and weapon in build.get("weapons", ()))


def other_set(it, equipped_items, build):
    """A weapon the build uses, of a different kind from the one worn: it may belong to the player's other weapon set."""
    weapons = build["weapons"] if build else set()
    return it["slot"] == "Weapon" and it["char_class"] in weapons and any(e["slot"] == "Weapon" and e["char_class"] != it["char_class"] and e["char_class"] in weapons for e in equipped_items)


def with_off_hand(it, worn, equipped_items, build):
    """(what really comes off when this weapon replaces that one, the shield that comes off with it or None)."""
    off = next((e for e in equipped_items if e["slot"] == "Shield" and it["slot"] == "Weapon" and hands_clash(it["char_class"], e["char_class"], build)), None)
    if not off:
        return worn, None
    a, b = with_runes(worn), with_runes(off)
    return worn | {"stats": {k: a.get(k, 0) + b.get(k, 0) for k in {**a, **b}}, "runes": {}}, off


def fits_shield(char_class, weapons, build):
    """What goes in the other hand. If the build doesn't say, it has to fit its weapons."""
    if build.get("shields"):
        return char_class in build["shields"]
    if not weapons:
        return True
    return "Bows" in weapons if char_class == "Quivers" else bool(weapons - TWO_HANDED)


def _some(xs):
    return "; ".join(xs[:2]) + (f" (+{len(xs) - 2})" if len(xs) > 2 else "")


def losses(it, leaves, resist, usage, other_ones=()):
    """What stops working after the swap. usage = {"attr": what they have, "asks": what the gems need, "spirit": skills using it, "mapas"}; outras = the pieces that stay."""
    a, b, out = with_runes(it), with_runes(leaves), []
    if it["slot"] == "Boots" and (d := b.get("movement speed", 0) - a.get("movement speed", 0)) >= 5:
        out.append(tr("You lose {n}% movement speed, the most important thing on boots.", n=round(d)))
    for k, name in ATTRS.items():
        d, has, asks = a.get(name, 0) - b.get(name, 0), usage["attr"].get(k), usage["asks"].get(k, 0)
        if d >= 0 or has is None or has + d < 0:  # below zero the typed value is certainly out of date
            continue
        if has + d < asks:
            out.append(tr("You'd have {n} {a} and your gems need {p}: some will stop working.", n=has + d, a=k, p=asks))
        for e in (it, *other_ones):
            if has + d < e["asks"].get(k, 0) <= has:
                out.append(tr("You'd have {n} {a} and {x} needs {p}: you could no longer use it.", n=has + d, a=k, x=e["name"], p=e["asks"][k]))
    if (d := b.get("spirit", 0) - a.get("spirit", 0)) > 0 and usage["spirit"]:
        out.append(tr("You lose {n} Spirit, which may turn off {x}. Check in game that you have enough.", n=d, x=", ".join(usage["spirit"])))
    for k, v in (resist or {}).items():
        stays = v - b.get(k, 0) + a.get(k, 0)
        # in maps all should be at 75%; in the campaign only warn about a big drop that leaves the player weak
        if stays < 70 and (v >= 75 or usage.get("maps") and v - stays >= 5) or v - stays >= 15 and stays < 30:
            out.append(tr("{x} drops to {n}%, below the 75% maximum.", x=tr(k), n=stays))
    return out


def for_now(it, equipped_items, level, build):
    """A weapon the build doesn't ask for, but that this level's skills accept and that hits much harder than the current one."""
    my_list = [e for e in equipped_items if e["slot"] == "Weapon" and e["char_class"] not in NO_DPS]
    if it["slot"] != "Weapon" or it["char_class"] in NO_DPS or it["char_class"] not in build.get("accepted", ()) or not my_list:
        return None
    my = max(my_list, key=points)
    if points(it) <= points(my) * 1.2:
        return None
    reasons_list = [tr("Compared with {x}: {diff}.", x=my["name"], diff=", ".join(differences(it, my)))]
    if it["level"] > level:
        return "KEEP", [tr("Better than yours, but only from level {n}.", n=it["level"])] + reasons_list
    if it["missing_attribute"]:
        return "KEEP", [tr("Better, but you're short on an attribute: it needs {x}.", x=", ".join(it["missing_attribute"]))] + reasons_list
    return "USE FOR NOW", reasons_list + [tr("The build prefers {x}: swap when you find one better than this.", x=weapon_names(build["weapons"]))]


def what_it_is_for(it):
    """What isn't worn but is good for something; empty if unknown."""
    name, c = it["name"] + " " + it["base"], it["char_class"]
    return tr("Key to the Trial of the Sekhemas, where you earn ascendancy points. Don't sell it.") if "Barya" in name else \
        tr("Key to the Trial of Chaos, where you earn ascendancy points. Don't sell it.") if "Ultimatum" in name else \
        tr("Goes into map towers, after the campaign. Keep it.") if c in ("Tablet", "Tablets") else \
        tr("Goes into a jewel socket on the passive tree. See if its mods suit your build.") if c == "Jewels" else \
        tr("It's for a quest: you can't sell it. Take it to whoever asked for it.") if c == "Quest Items" else ""


DANGERS = "maximum Player Resist, maximum Resist, Recovery Rate, Penetrate, Critical, as Extra, Monster Damage"


def judge_waystone(it, dangers=""):
    """A map: says which mods from the danger list it has, before the player opens it."""
    bad_ones = [c for c in it["text"].splitlines() if not c.startswith("{") and any(p.strip().lower() in c.lower() for p in (dangers or DANGERS).split(",") if p.strip())]
    return ("MAYBE", [tr("Dangerous mods: {x}.", x="; ".join(bad_ones))]) if bad_ones else ("KEEP", [tr("Opens a map. I saw no mods from your danger list.")])


def clearly_better(new, old, resist=None):
    """Worth swapping: a few points more than the old one, not a rounding difference."""
    return points(new, resist) > points(old, resist) * 1.05 + (0 if new["slot"] == "Weapon" else 2)


def judge(it, equipped_items, level=100, resist=None, build=None, usage=None):
    """Returns (verdict, reasons)."""
    if it["material"]:
        return "KEEP", [tr("Material. Counted.")]
    if it["unidentified"]:
        return "IDENTIFY", [tr("The Hooded One, in town, identifies for free.")]
    if any(e["text"] == it["text"] for e in equipped_items):
        return "KEEP", [tr("It's what you're wearing.")]
    if it["char_class"] == "Waystones":
        return judge_waystone(it, (usage or {}).get("dangers", ""))
    if it["char_class"] == "Jewels" and top_tier(it):
        return "CHECK PRICE", [top_tier(it), what_it_is_for(it)]
    if x := what_it_is_for(it):
        return "KEEP", [x]
    if not it["slot"]:
        return "KEEP", [tr("I can't judge this type of item. Check whether you can use it before you sell it.")]
    weapons = build["weapons"] if build else set()  # empty: the build doesn't say, any will do
    if it["slot"] == "Weapon" and weapons and it["char_class"] not in weapons or it["slot"] == "Shield" and not fits_shield(it["char_class"], weapons, build or {}):
        if x := for_now(it, equipped_items, level, build):
            return x
        if it["char_class"] in (usage or {}).get("keep_classes", ()):
            return "KEEP", [tr("Your build's guide wants one of these in maps. Keep the best one you have.")]
        v, r = discard(it)
        return v, [tr("Not usable: the build uses {x}.", x=weapon_names(weapons))] + ([tr("If you're changing build for maps, change it first on the Home tab.")] if (usage or {}).get("maps") else []) + r
    in_place = [e for e in equipped_items if e["slot"] == it["slot"]]
    my_pieces = [e for e in in_place if e["slot"] != "Weapon" or not weapons or e["char_class"] in weapons] or \
        [e for e in in_place if e["char_class"] in (build or {}).get("accepted", ())]
    serious = []
    if it["char_class"] in NO_DPS or it["slot"] == "Weapon" and any(e["char_class"] in NO_DPS and (not weapons or e["char_class"] in weapons) for e in in_place):
        return "KEEP", [tr("Caster weapon: I can't compare these yet. Check whether it raises your spells' damage or level.")]
    if it["slot"] == "Shield" and any(e["slot"] == "Weapon" and hands_clash(e["char_class"], it["char_class"], build) for e in equipped_items):
        return "KEEP", [tr("Your weapon takes both hands: you can't use this at the same time. Keep it for when you change weapons.")]
    fits = SLOT_COUNTS.get(it["slot"], 1)
    if it["slot"] == "Charm":
        return "KEEP", [tr("Charm: choose it by its effect.")] + ([tr("The build asks for {x}.", x=tr(" and ").join(build["charms"]))] if build and build["charms"] else [])
    if len(my_pieces) < fits:
        better, reasons_list = True, [tr("It's your build's weapon type, and the one you're holding isn't.") if in_place and it["slot"] == "Weapon" else
                                tr("You have an empty {x} slot.", x=tr(it["slot"])) if my_pieces else tr("You have nothing recorded for {x}.", x=tr(it["slot"]))]
        if off := with_off_hand(it, it, equipped_items, build)[1]:
            reasons_list.append(tr("It takes both hands: {x} comes off too.", x=off["name"]))
    else:
        worst = swapped(my_pieces, resist)
        worst, off = with_off_hand(it, worst, equipped_items, build)
        if not (it["critical"] and worst["critical"]):  # Path of Building doesn't give the weapon's crit: without both, don't compare
            it, worst = it | {"critical": 0}, worst | {"critical": 0}
        serious = losses(it, worst, resist, usage, [e for e in equipped_items if e["text"] not in (worst["text"], off and off["text"])]) if usage else []
        if off:
            serious.insert(0, tr("It takes both hands: {x} comes off too.", x=off["name"]))
        if it["slot"] == "Weapon" and build and not build.get("elemental") and it["phys_dps"] < worst["phys_dps"] * .85:
            serious.append(tr("Physical DPS drops from {a} to {b}, and that's what your build relies on most.", a=round(worst["phys_dps"]), b=round(it["phys_dps"])))
        if resist:  # the swap starts without the old item, so its resistances don't count
            resist = {k: v - with_runes(worst).get(k, 0) for k, v in resist.items()}
        a, b = points(it, resist), points(worst, resist)
        reasons_list = [tr("Compared with {x}: {diff}.", x=worst["name"], diff=", ".join(differences(it, worst)) or tr("the same"))]
        gains = lambda a, b: a > b * 1.05 + (0 if it["slot"] == "Weapon" else 2)
        better = gains(a, b)
        if it["others"]:
            reasons_list.append(tr("I can't score: {x}.", x=_some(it["others"])))
        if worst["others"]:
            reasons_list.append(tr("Of what you lose, I can't score: {x}.", x=_some(worst["others"])))
        early = [tr("Only from level {n}.", n=it["level"])] if it["level"] > level else [tr("You lack an attribute: it needs {x}.", x=", ".join(it["missing_attribute"]))] if it["missing_attribute"] else []
        if not better:
            has, had = with_runes(it), with_runes(worst)
            levels = 0 if it["slot"] == "Weapon" else sum(has.get(k, 0) - had.get(k, 0) for k in WEIGHTS if k.endswith(" levels") and WEIGHTS[k])
            why = tr("It gives your skills more levels than yours (+{n}), and that is damage. You lose elsewhere: see the comparison.", n=levels) if levels > 0 else \
                tr("It has {n}% more movement speed than yours. See if it makes up for what you lose.", n=round(more)) \
                if it["slot"] == "Boots" and (more := has.get("movement speed", 0) - had.get("movement speed", 0)) >= 10 else \
                tr("It's only better if you add runes to it: the old item's runes don't carry over.") \
                if worst["rune_count"] and gains(points(it, resist, False), points(worst, resist, False)) else \
                tr("At 20% quality it beats yours: about {n} DPS. Use Blacksmith's Whetstones.", n=round(it["dps"] - it["phys_dps"] + it["phys_dps"] * at_twenty(it))) \
                if it["slot"] == "Weapon" and gains(with_twenty(it), with_twenty(worst)) else \
                tr("It has more DPS, but you lose other things your build needs. See the comparison.") if it["slot"] == "Weapon" and it["dps"] > worst["dps"] else \
                ("" if early else tr("Almost the same as yours: not worth swapping.")) if it["slot"] == "Weapon" and a > b * .9 and a > 0 else \
                tr("Almost the same. Swap only if you need the resistance or the attribute.") if a > b * .9 and a > 0 else \
                tr("It gives {n} more Spirit than yours. Keep it if you're short on Spirit for a skill.", n=more) \
                if (more := with_runes(it).get("spirit", 0) - with_runes(worst).get("spirit", 0)) >= SPIRIT_UTIL else ""
            if why and serious and levels <= 0 and a <= b * 1.05 + 2:
                why = tr("Not worth swapping.")
            if why:
                return "MAYBE", early + serious + reasons_list + [why] + [x for x in [top_tier(it)] if x]
    if not better and other_set(it, equipped_items, build):
        return "MAYBE", reasons_list + [tr("It may be the weapon of your other weapon set: your build uses more than one kind. Check in the game before destroying it.")]
    if better:
        uses = (usage or {}).get("uses")
        foreign = [x for x in it["missing_attribute"] if uses and x.split()[-1] not in uses]
        if foreign or it["rarity"] == "Normal" and it["level"] >= level + 5:
            v, r = discard(it)
            return v, [tr("It needs {x}, which your build doesn't use.", x=", ".join(foreign)) if foreign else
                       tr("It's a normal item and only works from level {n}: you'll find others by then.", n=it["level"])] + r
        if it["level"] > level:
            return "KEEP", [tr("Better than yours, but only from level {n}.", n=it["level"]) if len(my_pieces) >= fits else tr("Only from level {n}.", n=it["level"])] + reasons_list
        if it["missing_attribute"]:
            return "KEEP", [tr("Better, but you're short on an attribute: it needs {x}.", x=", ".join(it["missing_attribute"]))] + reasons_list
        if serious:
            return "MAYBE", [tr("Better, but mind what you lose.")] + serious + reasons_list
        return "EQUIP", reasons_list
    v, r = discard(it)
    return v, reasons_list + r


def judge_shop(it, equipped_items, level=100, resist=None, build=None, usage=None):
    """Like judge(), but for an item on sale: (BUY, MAYBE or DON'T BUY, reasons)."""
    if it["unidentified"]:
        return "MAYBE", [tr("Unidentified: there's no way to know if it's good.")]
    if not it["slot"]:
        return "MAYBE", [what_it_is_for(it) or tr("I can't judge this type of item.")]
    v, r = judge(it, equipped_items, level, resist, build, usage)
    if v in ("EQUIP", "USE FOR NOW"):
        return "BUY", r
    outside, why = discard(it)
    if v == outside and r[-len(why):] == why:  # not useful; what to do with junk doesn't matter to someone who hasn't bought it
        r = r[:-len(why)] or [tr("Worse than yours.")]
        return ("MAYBE", r + [top_tier(it), tr("Not for you, but you may be able to sell it to other players.")]) if top_tier(it) else ("DON'T BUY", r)
    return "MAYBE", r


def judge_stash(it, equipped_items, level=100, resist=None, build=None, usage=None):
    """Like judge(), but a stored item stops being worth it once the player outlevels it."""
    v, r = judge(it, equipped_items, level, resist, build, usage)
    without_movement = it["stats"].get("movement speed") and not any(
        e["stats"].get("movement speed") for e in equipped_items if e["slot"] == "Boots")
    worn = [e for e in equipped_items if e["slot"] == it["slot"]]
    # jewellery asks for little or no level, so its level says nothing about its age
    old = it["slot"] not in ("", "Ring", "Amulet", "Belt") and level - it["level"] >= 12 and not other_set(it, equipped_items, build) \
        and worn and not clearly_better(it, swapped(worn, resist), resist)
    if v == "MAYBE" and old and not without_movement and it["stats"].get("spirit", 0) < SPIRIT_UTIL:
        v, r2 = discard(it)
        return v, [tr("It's level {a} and you're already {b}: no longer worth keeping.", a=it["level"] or 1, b=level)] + r2
    return v, r


SPIRIT_UTIL = 30  # what many permanent skills use: less than this is rarely enough for one more
MAX_SOCKETS = {"Weapon": 2, "Body Armour": 2, "Helmet": 1, "Gloves": 1, "Boots": 1}
RUNE_RES = {"Fire": "Desert Rune", "Cold": "Glacial Rune", "Lightning": "Storm Rune"}


def upgrades(equipped_items, materials, level, resist, leave=()):
    """What to do right now with the materials at hand, most important item first. leaving = slots whose item is about to be replaced."""
    has, out = dict(materials), []

    def spends(name):
        found = next((k for k in has if name in k and has[k] > 0), None)
        if found:
            has[found] -= 1
        return found

    order_of = ["Weapon", "Body Armour", "Boots", "Helmet", "Gloves", "Ring", "Amulet", "Belt", "Life Flask", "Mana Flask"]
    for it in sorted((e for e in equipped_items if e["slot"] in order_of and e["slot"] not in leave), key=lambda e: order_of.index(e["slot"])):
        steps, lasts = [], level - it["level"] < 12  # don't spend on items about to be replaced
        if it["corrupted_item"]:
            pass  # the game refuses orbs on it; runes still go into the sockets it has
        elif it["rarity"] == "Normal" and spends("Orb of Transmutation"):
            steps.append(["Orb of Transmutation", tr("It's white. Turns blue, with one mod.")])
        if it["corrupted_item"]:
            pass
        elif it["rarity"] == "Magic" and it["affixes"] < 2 and spends("Orb of Augmentation"):
            steps.append(["Orb of Augmentation", tr("It has only one mod, with room for another.")])
        elif it["rarity"] == "Magic" and it["affixes"] == 2 and lasts and not it["slot"].endswith("Flask") and spends("Regal Orb"):
            steps.append(["Regal Orb", tr("Adds a third mod. Use it only if both current mods are good.")])
        fits = max_sockets(it)
        if fits and lasts:
            # shortcut: the text doesn't say how many sockets are empty; only counted as empty if there's no rune at all
            empty_ones = it["sockets"] if not it["rune_count"] else 0
            for _ in range(0 if it["corrupted_item"] else fits - it["sockets"]):
                if (it["rarity"] in ("Rare", "Unique") or it["level"] >= 16) and spends("Artificer's Orb"):  # wasted on the first few pieces
                    empty_ones += 1
                    steps.append(["Artificer's Orb", tr("Adds a socket.")])
            for _ in range(empty_ones):
                worst = min(resist, key=resist.get)
                which = ([] if it["char_class"] in NO_DPS else [("Iron Rune", tr("+physical damage"))]) if it["slot"] == "Weapon" else \
                    ([(RUNE_RES[worst], tr("+{x}, your lowest resistance", x=tr(worst).lower()))] if resist[worst] < 20 else []) + \
                    [("Body Rune", tr("+life")), ("Iron Rune", tr("+armour"))]
                for name, why in which:
                    if r := spends(name):
                        steps.append([r, why])
                        break
        if steps:
            out.append({"name": it["name"], "slot": it["slot"], "rarity": it["rarity"], "steps": steps})
    return out


# ---------- files ----------

def read_list(f):
    f = Path(f)
    if not f.exists():
        return []
    t = f.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
    return [b.strip() for b in re.split(rf"^{SEP}$", t, flags=re.M) if b.strip()]


on_save_failure = lambda f: None  # the app sets it, to warn the player


def save(f, text):
    """Writes to a temporary file and swaps it in, so an interruption can't spoil the file."""
    f = Path(f)
    tmp = f.with_name(f.name + ".tmp")
    for left_over in range(5, -1, -1):  # an antivirus or an editor may hold the file for a moment
        try:
            with open(tmp, "w", encoding="utf-8") as h:
                h.write(text)
                h.flush()
                os.fsync(h.fileno())  # or a power cut could leave the swapped file empty
            return os.replace(tmp, f)
        except OSError:
            if not left_over:
                on_save_failure(f)
                raise
            time.sleep(.05)


def save_list(f, items):
    save(f, "".join(f"{i}\n{SEP}\n" for i in items))


def previous_copy(f):
    f = Path(f)
    if f.exists() and f.stat().st_size:
        os.replace(f, f.with_name(f.stem + ".previous.txt"))


def count_materials(texts):
    tot = {}
    for t in texts:
        i = parse_item(t)
        r = tot.setdefault(i["name"], {"name": i["name"], "char_class": i["char_class"], "total": 0, "clicks": 0})
        r["total"] += i["stack"]
        r["clicks"] += 1
    return sorted(tot.values(), key=lambda r: (r["char_class"], r["name"]))


def spend(item_list, name):
    """Takes one unit of this material: lowers the stack or, if it was the last, removes the item."""
    for i in reversed(range(len(item_list))):
        it = parse_item(item_list[i])
        if it["name"] == name:
            less = [re.sub(r"(Stack Size: )[^/\n]+", rf"\g<1>{it["stack"] - 1}", item_list[i], count=1)] if it["stack"] > 1 else []
            return item_list[:i] + less + item_list[i + 1:]
    return item_list


def equip(item_list, text, resist=None, build=None):
    """Puts the item in its slot, at the end of the list. Returns (new list, text that came off or None)."""
    newcomer = parse_item(text)
    same_ones = [t for t in item_list if parse_item(t)["slot"] == newcomer["slot"]]
    if text in item_list:
        return item_list, None
    leaves = None
    if len(same_ones) >= SLOT_COUNTS.get(newcomer["slot"], 1):
        leaves = swapped([parse_item(t) | {"item_list": t} for t in same_ones], resist)["item_list"]

    def clashes(t):  # the game takes off what can't be held together with the new piece
        old = parse_item(t)
        pair = {newcomer["slot"]: newcomer, old["slot"]: old}
        return set(pair) == {"Weapon", "Shield"} and hands_clash(pair["Weapon"]["char_class"], pair["Shield"]["char_class"], build)
    return [t for t in item_list if t != leaves and not clashes(t)] + [text], leaves


# ---------- Path of Building ----------
POB_SLOTS = {"Weapon 1": "", "Weapon 2": "Shields", "Helmet": "Helmets", "Body Armour": "Body Armours", "Gloves": "Gloves", "Boots": "Boots",
             "Amulet": "Amulets", "Ring 1": "Rings", "Ring 2": "Rings", "Belt": "Belts", "Flask 1": "Life Flasks", "Flask 2": "Mana Flasks",
             "Charm 1": "Charms", "Charm 2": "Charms", "Charm 3": "Charms", "Charm 4": "Charms", "Charm 5": "Charms", "Charm 6": "Charms"}


def _value(line):
    """"{range:0.5}+(20-30) to X" -> "+25 to X"; also strips the other tags."""
    m = re.match(r"((?:\{[^}]*\})*)(.*)", line)
    r = re.search(r"\{range:([\d.]+)", m[1])

    def swap(x):
        a, b = float(x[1]), float(x[2])
        v = a + (float(r[1]) if r else .5) * (b - a)
        return f"{v:.1f}".rstrip("0").rstrip(".") if "." in x[0] else str(int(v + .5))
    return re.sub(r"\((-?[\d.]+)-(-?[\d.]+)\)", swap, m[2]), "{rune}" in m[1]


def pob_item(raw, slot, bases):
    """Path of Building text -> the same format the game copies."""
    lines = [l.strip() for l in raw.strip().splitlines() if l.strip() not in ("", SEP)]  # SEP would split the item in the lists
    end_time = next((k for k, l in enumerate(lines) if l.startswith("Implicits: ")), len(lines))
    cab, mods = lines[:end_time], [_value(l) for l in lines[end_time + 1:]]
    mods = [(t, rune) for t, rune in mods if not t.startswith("Bonded:")]  # only count for another class
    rarity = cab[0].split(":", 1)[1].strip().capitalize()
    names = cab[1:3] if rarity in ("Rare", "Unique") else cab[1:2]
    base = max((b for b in bases if b in names[-1]), key=len, default="")
    info = bases.get(base, [])
    char_class = info[0] if info and slot in ("Weapon 1", "Weapon 2", "Flask 1", "Flask 2") else POB_SLOTS[slot] or "One Hand Maces"
    field = {k: v.strip() for k, _, v in (l.partition(":") for l in cab[1 + len(names):])}
    q = int(field.get("Quality") or 0)
    increased = lambda default_one: sum(float(m[1]) for t, _ in mods if (m := re.match(default_one, t)))
    out = [f"Item Class: {char_class}", f"Rarity: {rarity}", *names, "--------"]
    if q:
        out.append(f"Quality: +{q}% (augmented)")
    for start, to_list in (("Armour", "Armour"), ("Evasion", "Evasion Rating"), ("Energy Shield", "Energy Shield")):
        if field.get(start):
            out.append(f"{to_list}: {field[start]}")
    if len(info) >= 4:  # the file doesn't include the weapon's damage: work it out from the base
        mult = (1 + increased(r"(\d+)% increased Physical Damage$") / 100) * (1 + q / 100)
        more = [[int(x) for x in m.groups()] for t, _ in mods if (m := re.match(r"Adds (\d+) to (\d+) Physical Damage$", t))]
        a, b = (int((info[k] + sum(x[k - 1] for x in more)) * mult + .5) for k in (1, 2))
        out.append(f"Physical Damage: {a}-{b}")
        for t, _ in mods:
            if m := re.match(r"Adds (\d+) to (\d+) (Fire|Cold|Lightning|Chaos) Damage$", t):
                out.append(f"{m[3]} Damage: {m[1]}-{m[2]}")
        out.append(f"Attacks per Second: {info[3] * (1 + increased(r'(\d+)% increased Attack Speed$') / 100):.2f}")
    if len(info) == 2:
        out.append(f"Recovers {int(info[1] * (1 + q / 100) * (1 + increased(r'(\d+)% increased Amount Recovered$') / 100) + .5)} {char_class.split()[0]}")
    if int(field.get("LevelReq") or 0):
        out += ["--------", f"Requires: Level {field['LevelReq']}"]
    if field.get("Sockets"):
        out += ["--------", f"Sockets: {field['Sockets']}"]
    out += ["--------", *(t + " (rune)" for t, rune in mods if rune), "--------"]
    # shortcut: without affixes in the file, each mod counts as one; a two-line mod may be counted twice
    affixes = [l.split(":")[0] for l in cab if re.match(r"(Prefix|Suffix): (?!None)", l)]
    normal_ones = [t for t, rune in mods if not rune]
    if rarity in ("Magic", "Rare"):
        affixes = affixes or ["Prefix"] * min(len(normal_ones), 2 if rarity == "Magic" else 6)
    out += [f"{{ {a} Modifier }}" for a in affixes] + normal_ones
    return "\n".join(out)


def same_item(a, b):
    """The same item, unchanged since it was last copied from the game."""
    a, b = parse_item(a), parse_item(b)
    if a["slot"] == b["slot"] == "Charm":  # the file doesn't include the charm's effect
        return a["name"] == b["name"]
    outside = ("armour", "evasion", "es")
    cleared = lambda i: {k: v for k, v in {**i["stats"], **{"r " + k: v for k, v in i["runes"].items()}}.items() if k not in outside}
    x, y = cleared(a), cleared(b)
    return ((a["name"], a["base"], a["rarity"], a["sockets"], a["quality"]) == (b["name"], b["base"], b["rarity"], b["sockets"], b["quality"])
            and x.keys() == y.keys() and all(abs(x[k] - y[k]) <= 1 for k in x) and abs(a["dps"] - b["dps"]) <= 1 + a["dps"] * .03)


def read_pob(text, character, bases):
    """Reads a build saved by Path of Building. None if it isn't an import of this character."""
    root = ET.fromstring(text)
    imp = root.find("Import")
    if imp is None or not character or (imp.get("lastCharacterHash") or "").lower() != hashlib.sha1(character.encode()).hexdigest():
        return None
    active = lambda parent_win, child, attr: next((x for x in parent_win.findall(child) if x.get("id") == parent_win.get(attr)), None) if parent_win is not None else None
    out = {"items": [], "owned": {}, "gem": {}, "attr": {}, "nodes": 0}
    items = root.find("Items")
    if (weapon_set_of := active(items, "ItemSet", "activeItemSet")) is not None:
        by_id = {i.get("id"): i.text or "" for i in items.findall("Item")}
        for s in weapon_set_of.findall("Slot"):
            if s.get("name") in POB_SLOTS and s.get("itemId") in by_id:
                try:  # an item that can't be read must never reach the saved lists
                    t = pob_item(by_id[s.get("itemId")], s.get("name"), bases)
                    parse_item(t)
                except (ValueError, KeyError, IndexError):
                    continue
                out["items"].append(t)
    skills = root.find("Skills")
    weapon_set_of = active(skills, "SkillSet", "activeSkillSet")
    for s in weapon_set_of.findall("Skill") if weapon_set_of is not None else []:
        gems = s.findall("Gem")
        if not gems or s.get("removed") or (s.get("source") or "").startswith("Item"):
            continue
        name = gems[0].get("nameSpec")
        if not name:
            continue
        out["owned"][name] = True
        out["gem"][name] = max(int(gems[0].get("level") or 1), out["gem"].get(name, 0))
        for g in gems[1:]:
            if g.get("nameSpec"):
                out["owned"][f"{name}|{g.get('nameSpec')}"] = True
    tree = root.find("Tree")
    specs = tree.findall("Spec") if tree is not None else []
    if specs:
        out["nodes"] = len([x for x in specs[int(tree.get("activeSpec") or 1) - 1].get("nodes", "").split(",") if x])
    for p in root.findall("Build/PlayerStat"):
        if p.get("stat") in ("Str", "Dex", "Int"):
            out["attr"][p.get("stat")] = int(float(p.get("value")))
    return out


# ---------- game log ----------

class Log:
    """Only reads what the game writes to Client.txt; never writes there."""
    # what others type in chat also goes to this file, always with the name before the text:
    # every event must come right after the game's prefix, or anyone could fake it
    RE_PREFIX = re.compile(r"\S+ \S+ \d+ \w+ \[(?:INFO|DEBUG) Client \d+\] (.*)", re.S)
    RE_LOGIN = re.compile(r"Async connecting to \S*login")
    RE_LEVEL = re.compile(r": (\S+) \(([^)]+)\) (is now level|chegou ao nível) (\d+)\s*$")
    RE_PASSIVE = re.compile(r"Successfully (allocated|unallocated|deallocated|refunded) passive skill id: (\S+?),? name: (.*)")
    RE_AREA = re.compile(r'Generating level (\d+) area "([^"]+)"')
    RE_ZONE = re.compile(r"\[SCENE\] Set Source \[([^\]]+)\]")
    RE_POINTS = re.compile(r": You have received (\d+) Passive Skill Points")
    RE_DEATH = re.compile(r": (\S+) has been slain")
    PER_CHARACTER = ("char_class", "level", "passives", "act_points", "rewards", "max_act", "zones", "deaths", "died_in", "maps", "moved_past")
    CHUNK = 1 << 20

    def __init__(self, file_path):
        self.f = Path(file_path)
        self._restart()

    def _restart(self):
        self.pos, self.rest_of = 0, b""
        self.name, self.other_ones, self.logged_in, self.english = "", {}, False, True
        self.zone, self.zone_level, self.area, self.act = "", 0, "", 1
        self._clear()

    def _clear(self):
        self.char_class, self.level = "", 1
        self.passives, self.act_points, self.rewards = {}, {}, []
        self.max_act, self.zones, self.deaths = self.act, [self.zone] if self.zone else [], {}
        self.died_in, self.maps = "", False
        self.moved_past = False  # a level or a new zone since the last death

    PERSISTED = ("name", "other_ones", "zone", "zone_level", "area", "act", "english", *PER_CHARACTER)

    def state(self):
        """Everything learnt from the log, as plain JSON."""
        return json.loads(json.dumps({k: getattr(self, k) for k in self.PERSISTED}))

    def restore(self, state):
        """Starts from what was saved: the game's log may have been deleted since."""
        clean = {k: v for k, v in state.items() if k in self.PERSISTED and isinstance(v, type(getattr(self, k)))}
        blank = Log(self.f)
        for name, d in list(clean.get("other_ones", {}).items()):
            clean["other_ones"][name] = d = {k: getattr(blank, k) for k in self.PER_CHARACTER} | d  # older files may miss a field
        for d in (clean, *clean.get("other_ones", {}).values()):
            if "act_points" in d:
                d["act_points"] = {int(k): v for k, v in d["act_points"].items()}
        vars(self).update(clean)

    def in_town(self):
        a = self.area.lower()
        return a.endswith("town") or "hideout" in a and not a.startswith("map")

    def _switch(self, name):
        """Each character has its own level, tree and zones; going back to an old one finds everything as it was."""
        if self.name:
            self.other_ones[self.name] = {k: getattr(self, k) for k in self.PER_CHARACTER}
            if name in self.other_ones:
                vars(self).update(self.other_ones.pop(name))
            else:
                self._clear()
        self.name, self.logged_in = name, False

    def line(self, l):
        """Processes one line; returns the kind of event, or None."""
        if not (m := self.RE_PREFIX.match(l)):
            return None
        l = m[1]
        if self.RE_LOGIN.match(l):
            self.logged_in = True
            return "logged_in"
        elif m := self.RE_LEVEL.match(l):
            if m[1] != self.name:
                # shortcut: the game doesn't say which character entered. A new name only counts after a login: before that it's
                # someone in the party. Anything done between the login and the first level still goes to the previous character.
                if self.name and not self.logged_in:
                    return None
                self._switch(m[1])
            self.logged_in = False
            self.char_class, self.level, self.english = m[2], int(m[4]), m[3] == "is now level"
            self.moved_past = True
            return "level"
        elif m := self.RE_PASSIVE.match(l):
            if m[1] == "allocated":
                self.passives[m[2]] = m[3].strip()
            else:
                self.passives.pop(m[2], None)
            return "passive"
        elif m := self.RE_AREA.match(l):
            self.zone_level, self.area = int(m[1]), m[2]
            self.maps = self.maps or m[2].startswith(("Map", "G_Endgame"))  # the campaign is over
            if a := re.match(r"G(\d+)_", m[2]):
                self.act = int(a[1])
                self.max_act = max(self.max_act, self.act)
        elif m := self.RE_ZONE.match(l):
            z = m[1]
            if z in ("(null)", "(unknown)") or re.match(r"(Act|Ato) \d", z) or z == self.zone:
                return None
            self.zone = z
            if z not in self.zones:
                self.zones.append(z)
                self.moved_past = self.moved_past or not self.in_town()
                return "new zone"
            return "zone"
        elif m := self.RE_POINTS.match(l):
            self.act_points[self.act] = self.act_points.get(self.act, 0) + int(m[1])
            self.rewards.append((self.act, int(m[1]), len(self.zones)))
            return "points"
        elif (m := self.RE_DEATH.match(l)) and m[1] == self.name:
            self.died_in, self.deaths[self.zone], self.moved_past = self.zone, self.deaths.get(self.zone, 0) + 1, False
            return "death"

    def read(self):
        """Reads what is new, in chunks. Returns the list of events."""
        try:
            size_of = self.f.stat().st_size
        except OSError:
            return []
        if size_of < self.pos:  # the game restarted the file
            self.pos, self.rest_of = 0, b""
        if size_of == self.pos:
            return []
        out = []
        with open(self.f, "rb") as h:
            h.seek(self.pos)
            while chunk := h.read(self.CHUNK):
                *lines, self.rest_of = (self.rest_of + chunk).split(b"\n")
                self.rest_of = self.rest_of[-self.CHUNK:]
                out += [e for l in lines if (e := self.line(l.decode("utf-8", "replace")))]
            self.pos = h.tell()
        return out


# ---------- build ----------

def _clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^<>]*>|[{}]", "", s or "")).strip()  # [^<>]: many "<" must not take hours


def read_gems(by_id):
    """Gem data: (by the build file's id, by name). Among equal names, the one an Uncut can create stays."""
    return by_id, {g["name"]: g for g in sorted(by_id.values(), key=lambda g: g["level"])}


ATTRS = {"Str": "Strength", "Dex": "Dexterity", "Int": "Intelligence"}


def gem_needs(gem, char_level):
    """Attributes the gem asks for. Path of Building's formula, same as poe2db's tables."""
    return {a: int((5 + (char_level - 3) * 1.7) * (m / 100) ** .9 + .5) + 4
            for a, m in zip(ATTRS, gem["asks"] if gem else ()) if m}


class InvalidBuild(ValueError):
    """With a sentence that can be shown."""


MAX_BUILD = 500_000  # a normal .build file is 40 KB
# a file made with bad intent must not freeze the app: the time grows with the square of these
MAX_STEPS, MAX_SKILLS, MAX_SUPPORTS, MAX_PIECES = 1000, 300, 20, 200


def link_of(x):
    """Only normal https addresses reach the window or the browser."""
    return x if isinstance(x, str) and re.fullmatch(r"https://[\w.-]+(/[^\s\"'<>\\]*)?", x) and len(x) < 500 else ""


def read_build(f, gems, nodes, bases):
    """The game's .build file. Only "passives" and "skills" are needed; the rest may be missing.

    It comes from the internet: numbers go through int() and texts through str(), and the caller catches any error."""
    if Path(f).stat().st_size > MAX_BUILD:
        raise InvalidBuild(tr("file too large"))
    b = json.loads(Path(f).read_text(encoding="utf-8-sig"))
    b = json.loads(json.dumps(b, ensure_ascii=False).encode("utf-8", "replace"))
    if not isinstance(b, dict) or not (b.get("passives") or b.get("skills")):
        raise InvalidBuild(tr("not a Path of Exile 2 build"))
    if any(len(b.get(k) or []) > m for k, m in (("passives", MAX_STEPS), ("skills", MAX_SKILLS), ("inventory_slots", MAX_PIECES))) or \
            any(isinstance(s, dict) and len(s.get("support_skills") or []) > MAX_SUPPORTS for s in b.get("skills") or []):
        raise InvalidBuild(tr("file too large"))
    by_id, by_name = gems
    vanished = set()  # what the build asks for and the game no longer has: a sign it predates an update

    def ident(x):  # the format accepts "id" or {"id": "id", ...}
        return str(x["id"] if isinstance(x, dict) else x)

    def levels(x):  # [from, to], or just the first level
        v = x.get("level_interval", (1, 100)) if isinstance(x, dict) else (1, 100)
        a, z = map(int, v if isinstance(v, (list, tuple)) else (v, 100))
        a = min(max(a, 1), 100)
        return a, min(z, 100) if z >= a else 100

    def gem(x):
        k = ident(x).rsplit("/", 1)[-1]
        if k not in by_id:
            vanished.add(k)
        return by_id[k]["name"] if k in by_id else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"^(SupportGem|SkillGem)", "", k))

    asked = []
    for s in b.get("skills", []):
        start, until = levels(s)
        sups = [(gem(x), *(levels(x) if isinstance(x, dict) and "level_interval" in x else (start, until))) for x in (s.get("support_skills") or [] if isinstance(s, dict) else [])]
        asked.append((gem(s), start, until, sups))
    phases = split_phases(asked)
    skills = [by_name[x] for x in dict.fromkeys(s["name"] for f in phases for s in f["skills"]) if x in by_name]
    weight = {a: sum(g["asks"][k] for g in skills if g["kind"] == "skill") for k, a in enumerate(ATTRS)}
    attribute = max(weight, key=weight.get)

    steps = {}
    for n, p in enumerate(b.get("passives", []), 1):
        (start, until), i, p = levels(p), ident(p), p if isinstance(p, dict) else {}
        if i in steps:  # the same node in two ranges: valid from the first to the last level
            steps[i].update(start=min(start, steps[i]["start"]), until=max(until, steps[i]["until"]))
            continue
        text = _clean(p.get("additional_text"))
        num = re.search(r"Step #(\d+)", text)
        name = nodes.get(i) or _clean(i)[:80]  # ends up in status.md: no line breaks from the file
        if i not in nodes:
            vanished.add(i)
        if name == "Attribute":
            says = re.search("|".join(ATTRS.values()), text)  # Path of Building writes which one is chosen
            name = f"Attribute ({says[0]})" if says else tr("Attribute ({x}, unless you need another)", x=ATTRS[attribute])
        steps[i] = {"n": n, "id": i, "num": int(num[1]) if num else n, "ws": ws if (ws := int(p.get("weapon_set") or 0)) in (1, 2) else 0,
                     "asc": i.startswith("Ascendancy"), "name": name, "start": start, "until": until}
    slots = {}
    for s in b.get("inventory_slots", []):
        lines = [x for x in (_clean(x) for x in (s.get("additional_text") or s.get("unique_name") or "").splitlines()) if x]
        kind = re.sub(r"\d", "", str(s.get("inventory_id") or ""))
        if kind == "Flask" and int(s.get("slot_x") or 0) >= 2:  # Path of Building puts charms next to the flasks
            kind = "Trinket"
        clean_ones = [re.sub(r" \([^)]*\)$", "", x) for x in lines[:3]]  # on a rare item the base comes after the name
        char_class = next((bases[x][0] for x in clean_ones if x in bases), "")
        if not char_class and kind in ("Weapon", "Offhand"):  # on a magic item the base is in the middle of the name
            char_class = next((bases[k][0] for k in sorted(bases, key=len, reverse=True) if any(k in x for x in clean_ones)), "")
        start, until = levels(s)
        slots.setdefault(kind, []).append(
            {"base": lines[0] if lines else "", "char_class": char_class, "start": start, "until": until,
             "wants": [re.sub(r"^\d+\. |#%? (to )?|Adds # to |\(local\)", "", x).strip() for x in lines if re.match(r"\d+\. ", x)]})
    build = {"name": str(b.get("name") or ""), "link": link_of(b.get("link")), "steps": list(steps.values()), "attribute": attribute,
             "char_class": str(b.get("ascendancy") or ""), "asc": nodes.get("asc:" + str(b.get("ascendancy") or ""), tr("ascendancy")), "phases": phases, "slots": slots, "vanished": len(vanished)}
    return {**build, **at_level(build, 1, by_name)}


def split_phases(asked):
    """[(skill, from, to, [(support, from, to)])] -> consecutive phases from level 1 to 100, without overlaps.

    Every guide splits levels its own way: by phases, skill by skill, with gaps. Here there is always one phase per level.
    In a gap, whatever came before still holds."""
    all_of = [x[1:3] for x in asked] + [y[1:] for x in asked for y in x[3]]
    cuts = sorted({start for start, _ in all_of} | {until + 1 for _, until in all_of if until < 100})
    out = []
    for start, until in zip(cuts, [c - 1 for c in cuts[1:]] + [100]):
        skills = {}
        for name, a, z, sups in asked:
            if a <= start <= z:
                skills[name] = list(dict.fromkeys(skills.get(name, []) + [x for x, a2, z2 in sups if a2 <= start <= z2]))
        item_list = [{"name": k, "supports": v} for k, v in skills.items()]
        if out and (not item_list or item_list == out[-1]["skills"]):
            out[-1]["until"] = until
        elif item_list:
            out.append({"start": start if out else 1, "until": until, "skills": item_list})
    return out


MARGIN = 3  # levels: anything leaving the build sooner than this no longer deserves materials or points


def last_ones(phases):
    """Up to which level the build asks for each skill, and each "skill|support"."""
    out = {}
    for f in phases:
        for s in f["skills"]:
            for k in (s["name"], *(s["name"] + "|" + x for x in s["supports"])):
                out[k] = max(f["until"], out.get(k, 0))
    return out


def at_level(build, level, by_name):
    """What the build asks of the gear at this level: weapons, other hand, charms and what matters most on an item."""
    slots = {}
    for kind, xs in build["slots"].items():
        now = [x for x in xs if x["start"] <= level <= x["until"]]
        near = min(xs, key=lambda x: (x["until"] < level, abs(x["start"] - level)))  # in a gap, what comes next holds
        slots[kind] = now or [near]
    phase = next((f["skills"] for f in build["phases"] if f["start"] <= level <= f["until"]), [])
    skills = [by_name[s["name"]] for s in phase if s["name"] in by_name]
    weapons = {x["char_class"] for x in slots.get("Weapon", [])} & WEAPON_CLASSES
    accepts = [a for g in skills if (a := {{"Quarterstaff": "Quarterstaves", "Staff": "Staves"}.get(x, x + "s") for x in g.get("weapons", [])} & WEAPON_CLASSES)]
    if not weapons:  # the file doesn't name the weapon: use the one every skill accepts or, with two weapon sets, one for each
        weapons = (set.intersection(*accepts) or set.union(*accepts)) if accepts else set()
    shields = {x["char_class"] for x in slots.get("Offhand", [])} - {""}
    body_text = slots.get("BodyArmour", [{"base": ""}])[0]["base"]
    defence = m[1] if (m := re.search(r"\((.*) Base\)$", body_text)) else build["attribute"]
    attack = any("attack" in g["tags"] for g in skills if g["kind"] == "skill") or not skills
    return {"weapons": weapons | (shields & WEAPON_CLASSES), "accepted": set.intersection(*accepts) if accepts else set(), "shields": shields - WEAPON_CLASSES, "charms": [x["base"] for x in slots.get("Trinket", []) if x["base"]],
            "elemental": is_elemental(skills), "slots_now": slots, "weights": weights(build["attribute"], defence, attack, skills)}


def is_elemental(skills):
    """Whether most of the build's attacks are fire, cold or lightning."""
    attacks = [g for g in skills if "attack" in g["tags"]]
    return sum(bool({"fire", "cold", "lightning"} & set(g["tags"])) for g in attacks) * 2 > len(attacks)


def weights(attribute, defence, attack, skills):
    p = {**BASE_WEIGHTS, **{ATTRS[a]: .6 if a == attribute else .2 for a in ATTRS},
         "armour": .25 if "Str" in defence else .08, "evasion": .25 if "Dex" in defence else .08}
    if skills:
        p.update({t + " levels": 25 * any(t in g["tags"] for g in skills) for t in ("melee", "projectile", "spell", "minion")})
    if not attack:
        p.update({"physical damage": 0, "elemental damage": 0, "attack speed": 0, "leech": 0})
    return p


FIXED = ["Left mouse", "Right mouse", "Q", "E", "R", "T", "F", "Middle mouse", "Ctrl+Q", "Ctrl+E", "Ctrl+R", "Ctrl+T"]


def merge_data(text, build, gems, advice_list):
    """Game data + what comes from the build + the hand-written advice for it, if any."""
    with_asc = lambda x: json.loads(json.dumps(translate(x)).replace("{asc}", build["asc"]))
    d = with_asc(json.loads(text))
    by_name = gems[1]
    life = {}  # skill -> (first level, last level)
    for f in build["phases"]:
        for s in f["skills"]:
            start, until = life.get(s["name"], (f["start"], f["until"]))
            life[s["name"]] = (min(start, f["start"]), max(until, f["until"]))
    kind = lambda x: by_name.get(x, {}).get("kind", "skill")
    skill_bar = []
    for x, (start, until) in life.items():
        used_list = {t for _, t, a, z in skill_bar if a <= until and start <= z}
        skill_bar.append([x, "no key" if kind(x) == "spirit" else next((t for t in FIXED if t not in used_list), "no key"), start, until])
    c = next((c for c in advice_list if build["link"] and any(l in build["link"] for l in c["builds"])), {})
    c = with_asc(c)
    guide = c.get("guide", [])
    titles = {g["title"] for g in d["guide"]}
    return {**d, "gem_min": {}, "asc_note": "", "do_not_level": "", "skill_bar": skill_bar, "level_up_order": [],
            "skill_order": list(life), "searches": [[tr("Movement speed boots"), '"movement speed"'],
                                                      [tr("Resistances"), '"(fire|cold|lightning|all elemental) resistance"'], [tr("Life"), '"maximum life"']],
            **{k: v for k, v in c.items() if k != "builds"},
            "material_use": {**d["material_use"], **c.get("material_use", {})},
            "rune_use": {**d["rune_use"], **c.get("rune_use", {})}, "sources": c.get("sources", []) + d["sources"],
            "guide": [g for g in guide if g["title"] not in titles] + [next((x for x in guide if x["title"] == g["title"]), g) for g in d["guide"]],
            "bonus": [{**b, "gives": c.get("bonus", {}).get(b["id"], b["gives"])} for b in d["bonus"]]}


def order_nodes(steps, area_map, char_class=""):
    """The nodes in an order that can be clicked: each touches one already taken.

    The file's order holds, if it works. Path of Building saves them shuffled: then always go to the nearest notable."""
    inside, viz = {p["id"]: p for p in steps}, lambda i: area_map.get(i, ())

    def reach(roots):
        seen, queue_of = {}, [(r, None) for r in roots]
        for i, start in queue_of:  # the queue grows while being walked: nearest to farthest
            if i not in seen:
                seen[i] = start
                queue_of += [(v, i) for v in viz(i) if v in inside and v not in seen]
        return seen
    asc = [i for i in area_map.get("*start", ()) if i.startswith("Ascendancy")]
    # without knowing the class, start from where the most nodes can be reached
    home = next(iter(area_map.get("*" + char_class, ())), None) or max((i for i in area_map.get("*start", ()) if i not in asc), key=lambda i: len(reach([i])), default=None)
    roots = {*asc, home}
    arrives, has, fits_it = reach(roots), set(roots), True
    for p in steps:
        fits_it = fits_it and (p["id"] not in arrives or any(v in has for v in viz(p["id"])))
        has.add(p["id"])
    if fits_it:
        return steps
    notable, order_of, has = set(area_map.get("*notable", ())), [], dict.fromkeys(roots)
    while True:
        near = reach(has)
        missing_ones = [i for i in near if i not in has]
        if not missing_ones:
            break
        i, path = next((i for i in missing_ones if i in notable), missing_ones[0]), []
        while i not in has:
            path.append(i)
            i = near[i]
        order_of += reversed(path)
        has.update(dict.fromkeys(path))
    order_of = [i for i in order_of if i in inside] + [i for i in inside if i not in has]  # last, the ones the known tree doesn't connect
    return [{**inside[i], "num": k} for k, i in enumerate(order_of, 1)]


def steps_at_level(build, level, area_map, char_class=""):
    """(the nodes for now, the ones that only come later or are on their way out)"""
    limit = min(level + MARGIN, 100)
    already = [p for p in build["steps"] if p["start"] <= level and p["until"] >= limit]
    return order_nodes(already, area_map, build.get("char_class") or char_class), [p for p in build["steps"] if p["until"] >= level and not (p["start"] <= level and p["until"] >= limit)]


def passive_tree(build, log, manual, area_map=None, steps=None, weapon_sets=False):
    """Joins the log with the player's corrections and says what is missing."""
    done_ids = {i for i in log.passives if manual.get(i) is not False} | {i for i, v in manual.items() if v}
    already, others = steps or steps_at_level(build, log.level, area_map or {})
    mark = lambda ps: [{**p, "name": log.passives.get(p["id"]) or p["name"], "done": p["id"] in done_ids} for p in ps]
    already, others = mark(already), mark(others)
    steps = already + others
    normal_ones = [p for p in steps if not p["asc"]]
    asc = [p for p in steps if p["asc"]]
    uses = {0: 0, 1: 0, 2: 0}
    for p in normal_ones:
        uses[p["ws"]] += p["done"]
    outside = [f"{n} ({i})" for i, n in log.passives.items()
            if i in done_ids and i not in {p["id"] for p in steps}]
    earned = log.level - 1 + sum(log.act_points.values())
    # the log doesn't say which weapon set a node was taken in, and a node taken as a normal one costs a point like any other.
    # Only more nodes than points proves the two sets are being used, and then a point pays for one node in each.
    weapon_sets = weapon_sets or sum(not i.startswith("Ascendancy") for i in log.passives) > earned
    free_points = earned - uses[0] - (max(uses[1], uses[2]) if weapon_sets else uses[1] + uses[2]) - sum("(Ascendancy" not in x for x in outside)
    return {"steps": steps, "next_ones": [p for p in already if not p["asc"] and not p["done"]][:6],
            "asc_next": next((p for p in already if p["asc"] and not p["done"]), None),
            "asc_done": sum(p["done"] for p in asc), "asc_total": len(asc), "done_ids": sum(p["done"] for p in normal_ones),
            "total": len(normal_ones), "earned": earned, "free_points": max(0, free_points), "outside": outside, "weapon_sets": weapon_sets}


def base_class(x, nodes):
    """"Titan" or "Warrior1" -> "Warrior". After ascending, the game writes the ascendancy's name in place of the class."""
    return re.sub(r"\d\w*$", "", next((k[4:] for k, v in nodes.items() if k.startswith("asc:") and v == x), x))


def wrong_class(build, log, nodes):
    """(build's class, character's class) when they differ; None if they match, or if unknown."""
    in_build, my = base_class(build.get("char_class") or "", nodes), base_class(log.char_class, nodes)
    known = {base_class(k[4:], nodes) for k in nodes if k.startswith("asc:")}  # in another language the game writes "Patrulheira": can't be compared
    return (in_build, my) if in_build and my in known and in_build != my else None


def _z(s):
    return re.sub(r"^the | \(past\)$", "", s.lower().strip())


def rewarded(item_list, log):
    """Point bonuses the log proves. The game says how many points it gave, not for which quest."""
    done_ids = set()
    with_points = [b for b in item_list if b.get("points")]
    for act, points_given, until in log.rewards:
        # it has to be a quest from this act, with this many points, in a zone already visited; if in doubt, don't tick it
        seen_zones = {_z(z) for z in log.zones[:until]}
        can = [b["id"] for b in with_points if b["act"] == act and b["points"] == points_given and _z(b["zone"]) in seen_zones and b["id"] not in done_ids]
        if len(can) == 1:
            done_ids.add(can[0])
    for act, total in log.act_points.items():
        of_act = [b for b in with_points if b["act"] == act]
        if total >= sum(b["points"] for b in of_act):
            done_ids |= {b["id"] for b in of_act}
    asc = asc_points(log.passives)  # whoever spent ascendancy points has already finished the Trial that gave them
    return done_ids | {b["id"] for b in item_list if asc >= b.get("asc", 99)}


def bonus(data, log, ticked):
    out, proven, seen_zones = [], rewarded(data["bonus"], log), {_z(z) for z in log.zones}
    done_fn = lambda i: ticked.get(i, i in proven)
    for b in data["bonus"]:
        if s := next((s for s in sorted(b.get("follows", []), key=lambda s: _z(s["zone"]) != _z(log.zone)) if _z(s["zone"]) in seen_zones), None):  # the first part is already done
            b = {**b, "where": "", **s}
        m, from_log = ticked.get(b["id"]), b["id"] in proven
        visited, here = _z(b["zone"]) in seen_zones, _z(b["zone"]) == _z(log.zone)
        done = from_log if m is None else m
        out.append({**b, "done": done, "from_log": from_log and m is None, "visited": visited, "here": here,
                    "failed": not done and not here and (visited or b["act"] < log.max_act) and all(map(done_fn, b.get("after_ids", [])))})
    return out


def asc_points(passives):
    return sum(i.startswith("Ascendancy") for i in passives)


def resistances(equipped_items, bonus_list, max_act, maps=False):
    """Each finished act takes 10%; in maps it's 60%."""
    out = {}
    for e in ("Fire", "Cold", "Lightning"):
        # a charm's resistance only holds for the seconds it's active
        eq = sum(i["stats"].get(e, 0) + i["runes"].get(e, 0) for i in equipped_items if i["slot"] != "Charm")
        bo = sum(b["res"].get(e, 0) for b in bonus_list if b["done"] and b.get("res"))
        out[e] = eq + bo - (60 if maps else 10 * (max_act - 1))
    return out
