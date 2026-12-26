"""Plays made-up builds from level 1 to 100 and checks the advice at every level.

Run: python tests/simulate_builds.py [how many] [seed]

The rules are checked against the raw .build file, without using the app's own sums: if the app is wrong,
it must not agree with itself. It touches neither the game nor anyone's files."""
import json
import os
import random
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    for x in ("DATA", "POB", "BUILDS", "DOWNLOADS"):
        os.environ["GREMLIN_" + x] = tempfile.mkdtemp()
    os.environ["GREMLIN_PORT"] = "8792"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import app as A  # noqa: E402
import core as n  # noqa: E402

GAME = Path(__file__).resolve().parent.parent / "app/game"
MARGIN = 3  # levels: anything leaving the build sooner than this no longer deserves materials


def read(name):
    return json.loads((GAME / name).read_text(encoding="utf-8"))


class World:
    def __init__(self):
        self.gems, self.nodes, area_map = read("gems.json"), read("nodes.json"), read("links.json")
        self.viz = {}
        for a, bs in area_map.items():
            if a.startswith("*"):
                continue
            for b in bs:
                self.viz.setdefault(a, set()).add(b)
                self.viz.setdefault(b, set()).add(a)
        self.starts = [x for x in area_map["*start"] if not x.startswith("Ascendancy")]
        self.start_of = {k[1:]: v[0] for k, v in area_map.items() if k.startswith("*")}
        self.classes = sorted(k[4:] for k in self.nodes if k.startswith("asc:") and k[4:] in self.start_of)
        unique_item = {}
        for k, g in self.gems.items():
            unique_item.setdefault(g["name"], []).append(k)
        self.ids = [k for k, g in self.gems.items() if len(unique_item[g["name"]]) == 1]  # no repeated names: the rule has to know which one it is


def made_up_build(r, m):
    """A .build file in one of these shapes: by phases, one lifetime per skill, without levels, with gaps."""
    shape = r.choice(["phases", "by skill", "no levels", "holes"])
    active_ones = [k for k in m.ids if m.gems[k]["kind"] != "support" and (m.gems[k]["level"] or r.random() < .08)]
    sups = [k for k in m.ids if m.gems[k]["kind"] == "support"]
    prefix = "Metadata/Items/Gems/"

    def skill(k, start, until):
        s = {"id": prefix + k, "support_skills": [r.choice([{"id": prefix + x}, prefix + x]) for x in r.sample(sups, r.randint(0, 5))]}
        if shape != "no levels":
            s["level_interval"] = [start, until]
        return s
    skills = []
    if shape == "no levels":
        skills = [skill(k, 1, 100) for k in r.sample(active_ones, r.randint(3, 9))]
    elif shape == "by skill":
        for k in r.sample(active_ones, r.randint(5, 14)):
            start = r.choice([1, 1, r.randint(1, 70)])
            skills.append(skill(k, start, r.choice([100, r.randint(start, 100)])))
    else:
        cuts = sorted(r.sample(range(4, 90), r.randint(1, 5)))
        has = r.sample(active_ones, r.randint(3, 8))
        for i, (start, until) in enumerate(zip([1] + cuts, [c - 1 for c in cuts] + [100])):
            if shape == "holes" and r.random() < .5:
                until = max(start, until - r.randint(1, 5))
            skills += [skill(k, start, until) for k in has]
            has = [k for k in has if r.random() > .3] + r.sample(active_ones, r.randint(1, 3))
            has = list(dict.fromkeys(has))
    # a connected tree from a class's start, sometimes unordered and sometimes with a part only for levelling
    char_class = r.choice(m.classes)
    root = m.start_of[char_class]
    def walk(count_how, inside):
        inside, new_items = set(inside), []
        while len(new_items) < count_how:
            near = sorted({v for x in inside for v in m.viz.get(x, ()) if v not in inside and v not in m.starts and not v.startswith("Ascendancy")})
            if not near:
                break
            new_items.append(r.choice(near))
            inside.add(new_items[-1])
        return new_items
    stays = walk(r.randint(20, 90), [root])
    passives = [{"id": x} for x in stays]
    if r.random() < .4:
        until = r.randint(15, 60)
        passives += [{"id": x, "level_interval": [1, until]} for x in walk(r.randint(3, 12), [root, *stays])]
    shuffled = r.random() < .5
    if shuffled:
        r.shuffle(passives)
    return {"name": f"Inventada {shape}", **({"ascendancy": char_class} if r.random() < .5 else {}), "game class": m.nodes["asc:" + char_class], "passives": passives, "skills": skills, "inventory_slots": []}, root


def life(b, key_of, max_level=100):
    """From the raw file: skill (or skill and support) -> levels the build asks for it. A gap in the guide keeps what came before."""
    uses = {}
    all = [(s.get("level_interval", [1, 100]), s) for s in b["skills"]]
    covered = {x for (start, until), _ in all for x in range(start, until + 1)}
    for (start, until), s in all:
        for x in range(start, until + 1):
            for k in key_of(s):
                uses.setdefault(k, set()).add(x)
    font_of = {}
    for x in range(1, max_level + 1):
        before = [c for c in covered if c <= x]
        font_of[x] = max(before) if before else min(covered)
    return {k: {x for x in font_of if font_of[x] in v} for k, v in uses.items()}


def material(char_class, name, count_how=1):
    return "\n".join([f"Item Class: {char_class}", "Rarity: Currency", name, "--------", f"Stack Size: {count_how}/20"])


class SimError(AssertionError):
    pass


def play(a, m, b, root, r):
    """Follows the advice to the letter and blows up at the first one that makes no sense."""
    name = lambda x: m.gems[(x["id"] if isinstance(x, dict) else x).rsplit("/", 1)[-1]]["name"]
    from_name = {m.gems[k]["name"]: m.gems[k] for k in m.ids}
    skills = life(b, lambda s: [name(s)])
    pairs = life(b, lambda s: [(name(s), name(x)) for x in s["support_skills"]])
    stays = lambda levels, lvl: any(x >= min(lvl + MARGIN, 100) for x in levels)
    level_of = a.data["gem_levels"]
    asks = lambda s: level_of[max(from_name[s]["level"], 1) - 1]
    passives = {p["id"]: p.get("level_interval", [1, 100]) for p in b["passives"]}
    a.sk = {"skill_bar": {}, "owned": {}, "gem": {}, "attr": {k: r.choice([15, 60, 400]) for k in n.ATTRS} if r.random() < .5 else {}, "attr_nodes": 0}
    a.cfg["characters"] = {}
    a.log.passives, a.log.act_points, a.log.char_class = {}, {}, b["game class"]  # with no ascendancy in the file, play as this one
    first_one = next(iter(skills), None)
    if first_one:
        a.sk["owned"][first_one] = True  # with nothing ticked, the app only asks to tick
    orbs = {}
    for lvl in sorted({1, 100, *r.sample(range(2, 100), 14)}):
        a.log.level = lvl
        maximum = sum(x <= lvl for x in level_of)
        gem = lambda: r.randint(max(1, maximum - 4), min(20, maximum + 1))
        bag = Counter([f"Uncut Skill Gem (Level {gem()})" for _ in range(r.randint(0, 4))] + [f"Uncut Spirit Gem (Level {gem()})" for _ in range(r.randint(0, 2))]
                       + [f"Uncut Support Gem (Level {r.randint(1, 5)})" for _ in range(r.randint(0, 4))] + ["Lesser Jeweller's Orb"] * (r.random() < .3))
        a.lists["materials"] = [material("Stackable Currency", x, q) for x, q in bag.items()]
        def failure(x):
            raise SimError(f"level {lvl}: {x}\n  materials {dict(bag)}\n  has {a.sk}\n  advice " + "\n            ".join(todo))
        screen = json.loads(json.dumps(a.view()))  # what the window receives
        todo = screen["skill_tasks"]
        now = [s for s, x in skills.items() if lvl in x]
        phase = [f for f in screen["phases"] if f["current"]]
        if len(phase) != 1:
            failure(f"{len(phase)} phases at once")
        shown_ones = [s["name"] for s in phase[0]["skills"] if not s.get("note_text")]
        if sorted(shown_ones) != sorted(now):
            failure(f"the window shows {sorted(shown_ones)} and the build asks for {sorted(now)}")
        if any(x in screen["gems"]["priority"] for x in skills if not stays(skills[x], lvl)):
            failure("the priority list has a skill that is leaving")

        def check_build(x, bag, went_up):
            """One piece of advice: what it spends must be in the bag and what it says to do must be in the build. Returns whether it's a level-up."""
            def spends(name, minimum=1):
                if not bag[name]:
                    failure(f"says to use {name}, which they don't have: {x}")
                if int((re.findall(r"Level (\d+)", name) or [99])[0]) < minimum:
                    failure(f"{name} isn't enough: {x}")
                bag[name] -= 1
            if c := re.match(r"Create (.+?) with your level (\d+) Uncut (Skill|Spirit) Gem\.", x):
                k = c[1]
                if went_up:
                    failure(f"says to level a skill before creating {k}")
                if lvl not in skills[k] or not stays(skills[k], lvl) or a.sk["owned"].get(k):
                    failure(f"creates {k}, which the build doesn't want")
                if asks(k) > lvl or not from_name[k]["level"] or from_name[k]["kind"] != c[3].lower():
                    failure(f"creates {k}, which can't be created that way")
                spends(f"Uncut {c[3]} Gem (Level {c[2]})", from_name[k]["level"])
            elif c := re.match(r"Keep the level (\d+) Uncut Spirit Gem for (.+?): I don't see you having any Spirit yet", x):
                if any(b["done"] and "Spirit" in b["gives"] for b in screen["bonus"]):
                    failure(f"says there is no Spirit, and there is: {x}")
                spends(f"Uncut Spirit Gem (Level {c[1]})", from_name[c[2]]["level"])
            elif c := re.match(r"Keep the level (\d+) Uncut (Skill|Spirit) Gem for (.+?), which joins the build at level (\d+)", x):
                spends(f"Uncut {c[2]} Gem (Level {c[1]})", from_name[c[3]]["level"])
                if int(c[4]) not in skills[c[3]] or not lvl < int(c[4]) <= lvl + MARGIN:
                    failure(f"{c[3]} doesn't join at level {c[4]}")
            elif c := re.match(r"Level (.+?) from (\d+) to (\d+) with your level \d+ Uncut (Skill|Spirit) Gem", x):
                k = c[1]
                if lvl not in skills[k] or not stays(skills[k], lvl) or a.sk["gem"].get(k) != int(c[2]):
                    failure(f"spends a gem on {k}, which is leaving")
                spends(f"Uncut {c[4]} Gem (Level {c[3]})", int(c[2]) + 1)
                return True
            elif c := re.match(r"(?:Put (.+?) in (.+?)(?: with your level (\d+) Uncut Support Gem)?|Move (.+?) from (.+?) to (.+?))\.(?: |$)", x):
                sup, k = c[1] or c[4], c[2] or c[6]
                if (k, sup) not in pairs or lvl not in pairs[k, sup] or not stays(pairs[k, sup], lvl):
                    failure(f"puts {sup} in {k}, which the build doesn't want")
                if not a.sk["owned"].get(k):
                    failure(f"puts a support in {k}, which they don't have")
                if c[5]:
                    if not a.sk["owned"].get(f"{c[5]}|{sup}") or lvl in pairs.get((c[5], sup), ()):
                        failure(f"takes {sup} out of {c[5]}, which needs it")
                else:
                    spends(f"Uncut Support Gem (Level {c[3]})" if c[3] else sup, from_name[sup]["level"])
                if o := re.search(r"Open the socket first with your (.+?)\.", x):
                    spends(o[1])
                if (y := re.search(r"Take out (.+?) to make room", x)) and lvl in pairs.get((k, y[1]), ()):
                    failure(f"takes out {y[1]}, which the build wants")
            elif bag or "Count your materials" not in x:
                failure(f"advice the simulator doesn't know: {x}")
            return went_up
        went_up, rest_of = False, Counter(bag)
        for x in todo:  # the whole list must fit in what the player has
            went_up = check_build(x, rest_of, went_up)
        for _ in range(80):  # and now do it all, one at a time, with the window's button
            if not screen["with_button"]:
                break
            x = screen["with_button"][0]
            check_build(x, bag, False)
            if not a.action({"a": "done_it", "t": x}):
                failure(f"the button did nothing: {x}")
            for k in skills:
                placed_list = [y for y, v in a.sk["owned"].items() if v and y.startswith(k + "|")]
                orbs[k] = orbs.get(k, 2) + ((f" in {k} " in x or f" to {k}." in x) and "Open the socket" in x)
                if len(placed_list) > orbs[k]:
                    failure(f"{k} ended up with {len(placed_list)} supports in {orbs[k]} sockets: {x}")
            screen = json.loads(json.dumps(a.view()))
            todo = screen["skill_tasks"]
            if +bag != Counter({y["name"]: y["total"] for y in screen["materials"]}):
                failure(f"the button spent something else: {x}")
        else:
            failure("the list never ends")
        # nothing that could be done was left unsaid
        for y in screen["waiting"]:  # gems saved until the attribute is there don't count
            if c := re.search(r"^(.+?): .*Save the level (\d+) Uncut for it", y["t"]):
                bag[f"Uncut {from_name[c[1]]["kind"].title()} Gem (Level {c[2]})"] -= 1
        waiting, said = " ".join(y["t"] for y in screen["waiting"]), " ".join(todo)
        spare = lambda kind, minimum: any(q > 0 and (y := re.match(rf"Uncut {kind} Gem \(Level (\d+)\)", g)) and minimum <= int(y[1]) and (kind == "Support" or int(y[1]) <= maximum) for g, q in bag.items())
        for k in now:
            g = from_name[k]
            if not stays(skills[k], lvl) or ("Keep the" in said or "Save the" in said) or k in waiting:
                continue
            if not a.sk["owned"].get(k) and g["level"] and asks(k) <= lvl and spare(g["kind"].title(), g["level"]):
                failure(f"doesn't say {k} can already be created")
            if a.sk["owned"].get(k) and a.sk["gem"].get(k) and (k in screen["gems"]["priority"] or g["kind"] == "spirit") and spare(g["kind"].title(), a.sk["gem"][k] + 1):
                failure(f"doesn't say {k} can already be levelled")
            placed_list = [y for y, v in a.sk["owned"].items() if v and y.startswith(k + "|")]
            for (k2, sup), levels in pairs.items():
                if k2 == k and a.sk["owned"].get(k) and asks(k) <= lvl and lvl in levels and stays(levels, lvl) and len(placed_list) < 2 and not a.sk["owned"].get(f"{k}|{sup}") \
                        and from_name[sup]["level"] and spare("Support", from_name[sup]["level"]) and sup not in waiting:
                    failure(f"doesn't say {sup} can already go in {k}")
        for g in screen["materials"]:
            if g["name"].startswith("Uncut Skill"):
                for s in skills:
                    if re.search(rf"(?:Create |then |: |, ){re.escape(s)}(?=[.,])", g["usage"]) and not stays(skills[s], lvl):
                        failure(f"{g["name"]} is for {s}, which is leaving")
        for e in screen["waiting"]:
            s = e["t"].split(":")[0].split(" no ")[-1]
            if s in skills and not stays(skills[s], lvl):
                failure(f"asks for attributes for {s}, which is leaving")
        # the tree: each node must be clickable now and stay in the build
        for _ in range(max(0, lvl - 1 - len(a.log.passives))):
            p = a.passive_tree()["next_ones"]
            if not p:
                break
            i = p[0]["id"]
            if not m.viz.get(i, set()) & ({root} | set(a.log.passives)):
                failure(f"node {i} isn't connected to what they have")
            if not passives[i][0] <= lvl or passives[i][1] < min(lvl + MARGIN, 100):
                failure(f"node {i} isn't for this level")
            a.log.passives[i] = m.nodes[i]
        finished = [i for i in a.log.passives if passives[i][1] < lvl]
        if len(a.passive_tree()["outside"]) != len(finished):
            failure("doesn't say which nodes can already be taken")
        for i in finished:
            a.log.passives.pop(i)
    was_missing = [i for i, (start, until) in passives.items() if until == 100 and i not in a.log.passives]
    if was_missing and len(a.log.passives) < 99:
        raise SimError(f"followed everything and still lacks {len(was_missing)} nodes")


def run_sim(a, how_many, seed=1):
    m = World()
    for i in range(how_many):
        r = random.Random(f"{seed}/{i}")
        b, root = made_up_build(r, m)
        f = A.BUILDS / "simulada.build"
        f.write_text(json.dumps(b), encoding="utf-8")
        try:
            a.use_build(n.read_build(f, a.gems, a.nodes, a.bases))
            play(a, m, b, root, r)
        except Exception as e:
            raise SimError(f"build {seed}/{i} ({b['name']}): {type(e).__name__}: {e}") from e
        finally:
            f.unlink()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    A.find_log = lambda: Path(os.environ["GREMLIN_DATA"]) / "Client.txt"
    A.k32.GetUserDefaultUILanguage = lambda: 0x409  # English, whatever the Windows language
    how_many, seed = (int(x) for x in (sys.argv[1:] + ["200", "1"][len(sys.argv) - 1:])[:2])
    app = A.App()
    errors = []
    for i in range(how_many):
        try:
            run_sim(app, 1, f"{seed}-{i}")
        except SimError as e:
            errors.append(str(e))
    for e in errors[:4]:
        print(e, "\n")
    print(f"{how_many} builds, {len(errors)} with wrong advice")
    sys.exit(bool(errors))
