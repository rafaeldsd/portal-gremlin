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

HERE = Path(__file__).resolve().parent
VERSION = re.search(r'VERSION = "([^"]+)"', (HERE / "config.py").read_text(encoding="utf-8"))[1]  # without importing: config creates folders
USER_AGENT = {"User-Agent": f"portal-gremlin/{VERSION} (+https://github.com/rafaeldsd/portal-gremlin)"}  # same as in network.py
# how many entries have each of these, so a renamed field in their files doesn't pass as "no requirements"
CONTENT = {"gems": (lambda g: any(g["asks"]), lambda g: g["level"], lambda g: g.get("spirit")), "positions": (lambda p: p[3],)}
POB = Path(os.environ.get("POB_FOLDER") or Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)")
API = "https://api.github.com/repos/PathOfBuildingCommunity/PathOfBuilding-PoE2/"
RAW = "https://raw.githubusercontent.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/"
MAX_FILE, MAX_TOTAL = 12_000_000, 60_000_000
USEFUL = {"melee", "spell", "attack", "projectile", "minion", "fire", "cold", "lightning", "chaos", "physical", "totem", "warcry"}
# our name for each set of data -> its file in game/
FILES = {"gems": "gems", "nodes": "nodes", "links": "links", "bases": "bases", "positions": "positions", "pictures": "images"}
CLASSES = {"Staff": "Staves", "Quarterstaff": "Quarterstaves", "Focus": "Foci"}


def version_number(v):
    """"v0.28.1" -> (0, 28, 1); () if it isn't a version."""
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(v or ""))
    return tuple(map(int, m.groups())) if m else ()


# ---------- where the files come from: each source has list_files(folder) and read(file) ----------
class Local:
    def __init__(self, folder_path=POB):
        self.folder_path = Path(folder_path)
        f = self.folder_path / "manifest.xml"
        m = re.search(r'<Version [^>]*number="([\d.]+)"', f.read_text(encoding="utf-8", errors="replace")) if f.exists() else None
        self.version = m[1] if m else ""

    def list_files(self, folder_path):
        return [p.name for p in (self.folder_path / folder_path).iterdir()]

    def read(self, f):
        return (self.folder_path / f).read_text(encoding="utf-8")


class GitHub:
    def __init__(self):
        self.total = 0
        self.version = str(json.loads(self._fetch(API + "releases/latest")).get("tag_name", ""))
        if not version_number(self.version):
            raise ValueError("unknown version")

    def _fetch(self, url):
        r = urllib.request.Request(url, headers=USER_AGENT)
        with urllib.request.urlopen(r, timeout=20) as h:
            if urlsplit(h.url)[:2] != urlsplit(url)[:2]:
                raise ValueError("unexpected address")
            data = h.read(MAX_FILE + 1)
        self.total += len(data)
        if len(data) > MAX_FILE or self.total > MAX_TOTAL:
            raise ValueError("file too large")
        return data.decode("utf-8")

    def list_files(self, folder_path):
        return [str(x["name"]) for x in json.loads(self._fetch(f"{API}contents/src/{folder_path}?ref={self.version}"))]

    def read(self, f):
        return self._fetch(f"{RAW}{self.version}/src/{quote(f)}")


# ---------- reading ----------
def field(chunk, name):
    m = re.search(r"\b" + name + r' = "?([^",\n]+)', chunk)
    return m and m[1]


def lua(font_of, folder_path):
    return [font_of.read(f"{folder_path}/{x}") for x in sorted(font_of.list_files(folder_path)) if re.fullmatch(r"[\w -]+\.lua", x)]


def spirit_per_level(font_of):
    out = {}
    for t in lua(font_of, "Data/Skills"):
        for b in re.split(r'(?m)^skills\["', t)[1:]:
            r = {int(a): int(float(s)) for a, s in re.findall(r"\[(\d+)\] = \{[^\n]*?spiritReservationFlat = ([\d.]+)", b)}
            if r:
                out[b[:b.index('"')]] = r
    return out


def gems(font_of):
    out, spirit = {}, spirit_per_level(font_of)
    for b in re.split(r'(?m)^\t\["', font_of.read("Data/Gems.lua"))[1:]:
        tags = set(re.findall(r"(\w+) = true", re.search(r"tags = \{(.*?)\}", b, re.S)[1]))
        kind = "support" if "support" in tags else "spirit" if "persistent" in tags else "skill"
        level = int(field(b, "Tier") or 0)
        g = {"name": re.search(r'name = "([^"]*)"', b)[1], "kind": kind, "level": level,
             "asks": [int(field(b, "req" + a) or 0) for a in ("Str", "Dex", "Int")], "tags": sorted(USEFUL & tags)}
        weapons = re.search(r'weaponRequirements = "([^"]*)"', b)
        if weapons and weapons[1] and kind == "skill":
            g["weapons"] = weapons[1].split(", ")
        spends = spirit.get(field(b, "grantedEffectId"), {}).get(1 if kind == "support" else max(level, 1))
        if spends:
            g["spirit"] = spends
        out[re.search(r'gameId = "([^"]*)"', b)[1].rsplit("/", 1)[1]] = g
    return out


def passive_tree(font_of):
    version = max((p for p in font_of.list_files("TreeData") if re.fullmatch(r"\d+_\d+", p)), key=lambda p: tuple(map(int, p.split("_"))))
    return json.loads(font_of.read(f"TreeData/{version}/tree.json"))


def links(t):
    """Which nodes touch: {node: [neighbours]}, each link once. Plus "*start" (starting nodes) and "*notable" (notables)."""
    name = {k: str(x["stringId"]) for k, x in t["nodes"].items() if x.get("stringId")}
    out = {"*start": sorted(name[k] for k, x in t["nodes"].items() if k in name and (x.get("classesStart") or x.get("isAscendancyStart"))),
           "*notable": sorted(name[k] for k, x in t["nodes"].items() if k in name and (x.get("isNotable") or x.get("isKeystone")))}
    for k, x in t["nodes"].items():  # "*Warrior", "*Warrior1" and "*Titan": the node where each class starts
        for c in t["classes"] if k in name and x.get("classesStart") else []:
            if c["name"] in x["classesStart"]:
                out.update({"*" + str(y): [name[k]] for y in (c["name"], *(z for a in c["ascendancies"] for z in (a.get("internalId"), a.get("name")) if z))})
    for k, x in t["nodes"].items():
        if k in name and (v := sorted({name[str(c["id"])] for c in x.get("connections", []) if str(c["id"]) in name})):
            out[name[k]] = v
    return out


def nodes(t):
    out = {str(x["stringId"]): str(x["name"]) for x in t["nodes"].values() if x.get("stringId") and x.get("name")}
    out.update({"asc:" + str(a["internalId"]): str(a["name"]) for c in t["classes"] for a in c["ascendancies"] if a.get("internalId")})
    return out


def positions(t):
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


def pictures():
    """{name: file} of the item and skill pictures ("skill:Name"), from RePoE. Only used for the repository."""
    def read(f):
        r = urllib.request.Request(f"https://repoe-fork.github.io/poe2/{f}.min.json", headers=USER_AGENT)
        with urllib.request.urlopen(r, timeout=60) as h:
            return json.loads(h.read(MAX_FILE)).values()
    outside = re.compile(r"_OLD|Quest|Hidden|Heist|Microtransaction|Pantheon|Instance|Incursion|Convention|Trap|Delve|Incubator|GiftBox|Atlas")
    out, clean = {}, lambda f: re.sub(r"^Art/|\.dds$", "", f)
    for x in sorted(read("base_items"), key=lambda x: x["release_state"] == "released"):  # for repeated names, the one in the game wins
        f = (x.get("visual_identity") or {}).get("dds_file")
        if x["name"] and f and not outside.search(x["item_class"]) and "[" not in x["name"]:
            out[x["name"]] = clean(f)
    for x in read("uniques"):
        if not x["is_alternate_art"]:
            out[x["name"]] = clean(x["visual_identity"]["dds_file"])
    for x in read("skill_gems"):
        if x.get("icon_dds_file") and x["gem_type"] != "support":
            out["skill:" + x["base_item"]["display_name"]] = clean(x["icon_dds_file"])
    return out


def bases(font_of):
    out = {}
    for t in lua(font_of, "Data/Bases"):
        for b in re.split(r"(?m)^itemBases\[", t)[1:]:
            name, kind = re.search(r'name = "([^"]+)"', b), re.search(r'\btype = "([^"]+)"', b)
            if not name or not kind:
                continue
            num = lambda k: float(m[1]) if (m := re.search(k + r" = ([\d.]+)", b)) else 0
            char_class = CLASSES.get(kind[1], kind[1] + "s")
            if "weapon = {" in b:
                out[name[1]] = [char_class, num("PhysicalMin"), num("PhysicalMax"), num("AttackRateBase"),
                                [int(num(r"\b" + k)) for k in ("level", "str", "dex", "int")]]
            elif "flask = {" in b and (num("life") or num("mana")):
                out[name[1]] = ["Life Flasks" if num("life") else "Mana Flasks", num("life") or num("mana")]
            elif re.search(r"Shield|Buckler|Targe|Focus|Quiver", kind[1]):
                out[name[1]] = [char_class]
    return out


def generate(font_of):
    t = passive_tree(font_of)
    d = {"gems": gems(font_of), "nodes": nodes(t), "links": links(t), "bases": bases(font_of), "positions": positions(t)}
    for k, v in d.items():  # if their format changes, the read comes back almost empty: better old data than missing data
        f = HERE / "game" / f"{FILES[k]}.json"
        before = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        if len(v) < len(before) * .8:
            raise ValueError(f"{k}: only {len(v)} of {len(before)}")
        for has in CONTENT.get(k, ()):
            a, b = (sum(bool(has(x)) for x in y.values()) for y in (before, v))
            if b < a * .8:
                raise ValueError(f"{k}: content missing, {b} of {a}")
    return d


def save(f, text):
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, f)


def look_for(current):
    """The source that is newer than the current version, or None. Installed Path of Building first: it needs no internet."""
    near = Local()
    if version_number(near.version) > version_number(current):
        return near
    far = GitHub()
    return far if version_number(far.version) > version_number(current) else None


def main(args):
    if args == ["--repo"]:
        font_of = Local()
        if not font_of.version:
            sys.exit(f"Path of Building not found in {POB}")
        data = generate(font_of) | {"pictures": pictures()}
        f = HERE / "game/images.json"
        if f.exists() and len(data["pictures"]) < len(json.loads(f.read_text(encoding="utf-8"))) * .8:
            sys.exit("Too few pictures: RePoE's format may have changed")
        for k, d in data.items():
            lines = ",\n".join(f" {json.dumps(x, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}" for x, v in sorted(d.items()))
            save(HERE / "game" / f"{FILES[k]}.json", "{\n" + lines + "\n}\n")
            print(k, len(d))
        save(HERE / "game/version.json", json.dumps({"data": font_of.version}) + "\n")
        return
    folder_path, current = Path(args[0]), args[1]
    font_of = look_for(current)
    if font_of:
        version = ".".join(map(str, version_number(font_of.version)))
        failed, mark = folder_path / "update-failed.txt", f"{version} {VERSION}"
        # a version this app can't read is not downloaded again every day
        if "--force" not in args and failed.exists() and failed.read_text(encoding="utf-8") == mark:
            sys.exit(2)
        try:
            d = generate(font_of)
        except (ValueError, KeyError, TypeError, AttributeError, IndexError):
            save(failed, mark)
            raise
        save(folder_path / "game.json", json.dumps({"data": version, **d}, ensure_ascii=False))
        print(version)


if __name__ == "__main__":
    main(sys.argv[1:])
