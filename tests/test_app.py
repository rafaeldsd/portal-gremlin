"""Run: python tests/test_app.py (touches neither the game nor your files)."""
import ast
import ctypes
import hashlib
import http.client
import json
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

TMP = tempfile.mkdtemp()
os.environ["GREMLIN_DATA"] = TMP
with socket.socket() as s:  # a free one: never the open app's, nor another test run's
    s.bind(("127.0.0.1", 0))
    os.environ["GREMLIN_PORT"] = str(s.getsockname()[1])
POB = tempfile.mkdtemp()
os.environ["GREMLIN_POB"] = POB
BUILDS = Path(tempfile.mkdtemp())
os.environ["GREMLIN_BUILDS"] = str(BUILDS)
DOWNLOADED = Path(tempfile.mkdtemp())
os.environ["GREMLIN_DOWNLOADS"] = str(DOWNLOADED)
G = "Metadata/Items/Gems/"
phase = lambda start, until, *skills: [{"id": G + s, "level_interval": [start, until], "support_skills": [{"id": G + x} for x in xs]} for s, *xs in skills]
TITAN = {"name": "Titan", "link": "https://maxroll.gg/poe2/planner/exemplo1", "ascendancy": "Warrior1",
         "passives": [{"id": "melee17", "additional_text": "<b>{<m>{Allocation Step #9}}"}],
         "skills": phase(1, 22, ["SkillGemBoneshatter", "SupportGemImpactShockwave"], ["SkillGemRollingSlam"]),
         "inventory_slots": [{"inventory_id": "Weapon1", "additional_text": "<b>{Leaden Greathammer (Str Base)}"}]}
BOW_BUILD = {"name": "Bow", "passives": [{"id": "melee17"}, {"id": "does_not_exist"}],  # the minimum a file can have
        "skills": phase(1, 30, ["SkillGemLightningArrow", "SupportGemMartialTempo"], ["SkillGemHeraldOfAsh"]) + phase(31, 100, ["SkillGemLightningArrow"])}
(BUILDS / "arco.build").write_text(json.dumps(BOW_BUILD), encoding="utf-8")
(BUILDS / "titan.build").write_text(json.dumps(TITAN), encoding="utf-8")
os.utime(BUILDS / "arco.build", (1, 1))  # the newest is the Titan's
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import app as A  # noqa: E402
import update as U  # noqa: E402
import core as n  # noqa: E402
import migrate  # noqa: E402
import network  # noqa: E402
import windows as W  # noqa: E402

A.find_log = lambda: Path(TMP) / "Client.txt"  # never the game log of whoever runs the tests
A.k32.GetUserDefaultUILanguage = lambda: 0x409  # the tests read the source sentences, in English, whatever the Windows language


def item(char_class, rarity, name, *lines):
    return "\n".join([f"Item Class: {char_class}", f"Rarity: {rarity}", name, "--------", *lines])


MACE = item("Two Hand Maces", "Rare", "Iron Verdict\nOak Greathammer", "Physical Damage: 24-44 (augmented)",
            "Lightning Damage: 2-18 (lightning)", "Attacks per Second: 1.05", "--------", "Requires: Level 6, 11 Str",
            "--------", "Sockets: S ", "--------", "56(50-64)% increased Physical Damage")
BOOTS = item("Boots", "Rare", "Swift Path\nRough Greaves", "Armour: 27 (augmented)", "--------", "+26(20-29) to maximum Life",
             "+8(6-10)% to Lightning Resistance", "+10% to Cold Resistance (rune)")
GEM = item("Uncut Support Gems", "Currency", "Uncut Support Gem (Level 2)", "Creates a Support Gem")


class Items(unittest.TestCase):
    def test_reading(self):
        m, b = n.parse_item(MACE), n.parse_item(BOOTS)
        self.assertEqual((m["dps"], m["sockets"], m["level"], m["slot"]), (46.2, 1, 6, "Weapon"))
        self.assertEqual((b["stats"]["life"], b["stats"]["Lightning"], b["runes"]["Cold"]), (26, 8, 10))
        self.assertNotIn("Cold", b["stats"])
        self.assertTrue(n.is_item("\ufeffItem Class: Rings"))
        self.assertFalse(n.is_item("any password"))

    def test_verdicts(self):
        eq = [n.parse_item(MACE), n.parse_item(BOOTS)]
        v = lambda t, lvl=19: n.judge(n.parse_item(t), eq, lvl, build={"weapons": {"Two Hand Maces"}, "charms": []})[0]
        better = lambda req: item("Two Hand Maces", "Magic", "Good", "Physical Damage: 50-80", "Attacks per Second: 1.05", f"Requires: Level {req}")
        self.assertEqual(v(better(16)), "EQUIP")
        self.assertEqual(v(better(28)), "KEEP")
        self.assertEqual(v(item("Daggers", "Magic", "Knife", "Quality: +5% (augmented)")), "SALVAGE")
        self.assertEqual(v(item("Daggers", "Magic", "Knife", "Sockets: S")), "SALVAGE")
        self.assertEqual(v(item("Daggers", "Magic", "Knife")), "DISENCHANT")
        self.assertEqual(v(item("Daggers", "Normal", "Knife")), "SELL")
        self.assertEqual(v(item("Daggers", "Unique", "Knife\nX")), "KEEP")
        self.assertEqual(v(item("Boots", "Rare", "Boots", "Unidentified")), "IDENTIFY")
        self.assertEqual(v(GEM), "KEEP")
        self.assertEqual(v(BOOTS), "KEEP")  # already worn
        self.assertEqual(v(BOOTS.replace("Swift Path", "Irma")), "MAYBE")
        self.assertEqual(v(item("Boots", "Magic", "Missing", "Requires: Level 5, 90 (unmet) Str", "+80 to maximum Life")), "KEEP")

    def test_runes_count_on_both_sides(self):
        """What the swap loses includes the old item's runes, on armour and on weapons."""
        mine = item("Body Armours", "Rare", "Stone Shell\nX", "Armour: 240", "+10 to maximum Life", "+60 to maximum Life (rune)")
        newcomer = item("Body Armours", "Rare", "New\nX", "Armour: 300", "+30 to maximum Life")
        v, r = n.judge(n.parse_item(newcomer), [n.parse_item(mine)])
        self.assertEqual((v, "-40 life" in r[0], "if you add runes to it" in " ".join(r)), ("MAYBE", True, True))
        self.assertIn(["life", 30, 70], n.compare(n.parse_item(newcomer), [n.parse_item(mine)])[1])
        weapon = lambda name, damage, *m: n.parse_item(item("Two Hand Maces", "Rare", name + "\nX", f"Physical Damage: {damage}", "Attacks per Second: 1.0", *m))
        my = weapon("Minha", "70-82", "50% increased Physical Damage", "28% increased Physical Damage (rune)")
        self.assertEqual((my["dps"], my["dps_no_runes"]), (76, 64))
        v, r = n.judge(weapon("Newer", "68-76"), [my])
        self.assertEqual((v, "if you add runes to it" in " ".join(r)), ("MAYBE", True))

    def test_never_destroy_what_is_worth_it(self):
        mod = lambda *ts: [l for t in ts for l in (f'{{ Prefix Modifier "X" (Tier: {t}) }}', "+30 to maximum Life")]
        v = lambda *a: n.judge(n.parse_item(item(*a)), [], build={"weapons": {"Two Hand Maces"}, "charms": []})[0]
        self.assertEqual(v("Bows", "Rare", "Good\nX", *mod(1, 2, 9)), "CHECK PRICE")
        self.assertEqual(v("Bows", "Rare", "Good\nX", "Sockets: S", *mod(3, 3, 3)), "CHECK PRICE")
        self.assertEqual(v("Bows", "Rare", "Fraco\nX", *mod(1, 5, 6)), "DISENCHANT")
        self.assertEqual(v("Bows", "Normal", "Bow", "Quality: +25% (augmented)"), "CHECK PRICE")
        self.assertEqual(v("Bows", "Normal", "Bow", "Quality: +20% (augmented)"), "SALVAGE")
        self.assertEqual(v("Bows", "Rare", "Good\nX", "Item Level: 82", *mod(1, 7, 8)), "DISENCHANT")  # only T1 life
        self.assertEqual(v("Boots", "Rare", "Good\nX", "Item Level: 82", '{ Prefix Modifier "X" (Tier: 1) }', "35% increased Movement Speed (fractured)"), "EQUIP")
        self.assertIn("pseudo_total_elemental", str(n.trade_filters(n.parse_item(item("Rings", "Rare", "A\nB", "+20% to all Elemental Resistances")), {"general": {}, "place": {}})))
        self.assertEqual(v("Bows", "Rare", "Good\nX", "Item Level: 82", *mod(5, 7, 8)), "DISENCHANT")
        self.assertEqual(v("Bows", "Rare", "Good\nX", "+3(2-4) to Level of all Projectile Skills"), "CHECK PRICE")
        self.assertEqual(v("Bows", "Rare", "Good\nX", "+30 to maximum Life (fractured)"), "CHECK PRICE")
        self.assertEqual((v("Bows", "Normal", "Bow", "Item Level: 82"), v("Bows", "Normal", "Bow", "Item Level: 80")), ("CHECK PRICE", "SELL"))

    def test_weapon_counts_levels_and_splits_physical(self):
        weapon = lambda name, damage, *m: n.parse_item(item("Two Hand Maces", "Rare", name + "\nX", f"Physical Damage: {damage}", "Attacks per Second: 1.0", *m))
        my, b = weapon("Minha", "90-110", "+4 to Level of all Melee Skills"), {"weapons": {"Two Hand Maces"}, "charms": []}
        v = lambda x, e=my, **k: n.judge(x, [e], build={**b, **k})
        self.assertEqual(v(weapon("Sem", "98-118"))[0], "MAYBE")
        self.assertEqual(v(weapon("More", "88-108", "+7 to Level of all Melee Skills"))[0], "EQUIP")
        fire, plain_one = weapon("Fire", "40-60", "Fire Damage: 80-120"), weapon("Lisa", "70-90")
        self.assertEqual((v(fire, plain_one)[0], "80 to 50" in " ".join(v(fire, plain_one)[1])), ("MAYBE", True))
        self.assertEqual(v(fire, plain_one, elemental=True)[0], "EQUIP")
        self.assertIn(["Physical DPS", 50, 80], n.compare(fire, [plain_one])[1])

    def test_resistance_and_requirement_losses(self):
        a, b = (n.parse_item(item("Gloves", "Rare", x + "\nX", *m)) for x, *m in (("Res", "+36% to Fire Resistance", "+6 to Intelligence"), ("Life", "+600 to maximum Life")))
        boots = n.parse_item(item("Boots", "Rare", "Ghost\nX", "Requires: Level 20, 14 Int"))
        usage = lambda maps: {"attr": {"Int": 18}, "asks": {}, "spirit": [], "maps": maps}
        r = " ".join(n.losses(b, a, {"Fire": 72}, usage(True), [boots]))
        self.assertEqual(("Fire drops to 36%" in r, "Ghost needs 14" in r), (True, True))
        self.assertEqual(n.losses(b, a, {"Fire": 72}, {**usage(False), "attr": {}}, [boots]), [])
        self.assertIn("Fire drops to 4%", " ".join(n.losses(b, a, {"Fire": 40}, usage(False))))

    def test_losses_and_spirit(self):
        mine = item("Amulets", "Rare", "Mine\nX", "+22 to Dexterity", "+40 to Spirit", "+10 to maximum Life")
        usage = {"attr": {"Dex": 29}, "asks": {"Str": 0, "Dex": 25, "Int": 0}, "spirit": ["Herald of Ash"]}
        ava = lambda newcomer, old_item=mine, res=None: n.judge(n.parse_item(newcomer), [n.parse_item(old_item)], resist=res, usage=usage)
        v, r = ava(item("Amulets", "Rare", "Life\nX", "+120 to maximum Life"))
        self.assertEqual((v, "You'd have 7 Dex" in " ".join(r), "You lose 40 Spirit" in " ".join(r)), ("MAYBE", True, True))
        self.assertEqual(ava(item("Amulets", "Rare", "All\nX", "+120 to maximum Life", "+22 to Dexterity", "+40 to Spirit"))[0], "EQUIP")
        v, r = ava(item("Body Armours", "Rare", "S\nX", "+36 to Spirit"), item("Body Armours", "Rare", "M\nX", "+150 to maximum Life"))
        self.assertEqual((v, "36 Spirit" in " ".join(r)), ("MAYBE", True))
        fire = item("Rings", "Rare", "F\nX", "+40% to Fire Resistance")
        v, r = n.judge(n.parse_item(item("Rings", "Rare", "V\nX", "+150 to maximum Life")), [n.parse_item(fire)] * 2, resist={"Fire": 80}, usage=usage)
        self.assertEqual((v, "Fire drops to 40%" in " ".join(r)), ("MAYBE", True))

    def test_mods_it_cannot_count(self):
        i = n.parse_item(item("Amulets", "Rare", "A\nX", "{ Suffix Modifier }", "20(10-28)% increased Cast Speed", "+20 to maximum Life", "--------", "Texto solto"))
        self.assertEqual(i["others"], ["20% increased Cast Speed"])
        self.assertIn("Cast Speed", " ".join(n.judge(i, [n.parse_item(item("Amulets", "Rare", "B\nX", "+90 to maximum Life"))])[1]))
        self.assertEqual(n.parse_item(item("Boots", "Rare", "A\nX", "{ Prefix Modifier }", "21% increased Armour"))["others"], [])

    def test_equipping_rings(self):
        an = [item("Rings", "Rare", f"A{i}", f"+{i}0 to maximum Life") for i in (1, 2, 3)]
        l, s = n.equip(an[:1], an[1])
        self.assertEqual((len(l), s), (2, None))
        l, s = n.equip(l, an[2])
        self.assertEqual((len(l), s), (2, an[0]))


class Capture(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()

    def test_repeated_gems_count(self):
        for _ in range(3):  # in Loot mode: gems are recognised on their own
            self.a.receive(GEM)
        self.assertEqual(n.count_materials(n.read_list(A.F["materials"]))[0]["total"], 3)
        self.a.action({"a": "undo"})
        self.assertEqual(len(n.read_list(A.F["materials"])), 2)
        self.a.switch_mode("equipped")  # and in the other mode too
        self.a.receive(GEM)
        self.assertEqual(len(n.read_list(A.F["materials"])), 3)
        self.assertTrue(self.a.action({"a": "clear_materials"}))  # only the button clears, with a copy and with undo
        self.assertEqual((n.read_list(A.F["materials"]), len(n.read_list(Path(TMP) / "materials.previous.txt"))), ([], 3))
        self.a.action({"a": "undo"})
        self.assertEqual(len(n.read_list(A.F["materials"])), 3)

    def test_prices_and_comparison(self):
        unique_item = item("Two Hand Maces", "Unique", "Hoghunt\nFelled Greatclub", "Physical Damage: 5-6", "Attacks per Second: 1.0", "--------", "Requires: Level 1")
        self.a.lists["equipped"] = [MACE]
        self.assertIn("See what other players", " ".join(self.a.judge(unique_item)[2]))  # no price: says to check
        self.a.prices = {"league": "Liga & Cia", "divine": 300.0, "fetched_at": time.time(), "items": {"Hoghunt": 1, "Exalted Orb": 1, "Iron Verdict": 9}}
        self.assertEqual(self.a.judge(unique_item)[1], "MAYBE")
        self.a.prices["items"]["Hoghunt"] = 450
        _, v, r = self.a.judge(unique_item)
        self.assertEqual((v, "1.5 Divine Orb" in " ".join(r)), ("KEEP", True))
        self.a.lists["stash"] = [unique_item, MACE.replace("24-44", "1-2")]
        x, rare_one = self.a.view()["stash"]
        self.assertEqual((x["versus"]["name"], x["versus"]["lines"][0][0], x["price"]), ("Iron Verdict", "DPS", "1.5 Divine Orb"))
        self.assertTrue(x["trade"].startswith("https://www.pathofexile.com/trade2/search/poe2/Liga%20%26%20Cia?q=%7B"))
        self.assertIsNone(rare_one["price"])  # a rare has no fixed price, even with another item's name
        self.a.action({"a": "cfg", "k": "prices", "v": False})
        self.assertIsNone(self.a.view()["stash"][0]["price"])

    def test_trade_and_after_the_swap(self):
        filter_of = lambda url: json.loads(unquote(url.split("?q=")[1]))["query"]
        ring = item("Rings", "Rare", "Doom Loop\nRuby Ring", "+40 to maximum Life", "+30% to Fire Resistance", "10% increased Rarity of Items found")
        mine = item("Rings", "Rare", "Old Loop\nSapphire Ring", "+20 to maximum Life", "+25% to Cold Resistance")
        self.a.lists["equipped"], self.a.lists["loot"] = [mine, mine.replace("+20", "+90"), MACE], [ring, MACE.replace("Iron Verdict", "Other")]
        self.a.sk["attr"] = {"Str": 50}
        v = self.a.view()
        weapon, x = sorted(v["loot"], key=lambda i: i["slot"] != "Weapon")
        q = filter_of(x["trade"])
        self.assertEqual(q["filters"]["type_filters"]["filters"]["category"]["option"], "accessory.ring")
        self.assertEqual({f["id"].split("_")[-1] if "life" in f["id"] else f["id"].split("_")[2]: f["value"]["min"] for f in q["stats"][0]["filters"]}, {"life": 32, "fire": 24})
        self.assertIn("pdps", filter_of(weapon["trade"])["filters"]["equipment_filters"]["filters"])
        d = {k: b - a for k, a, b in x["versus"]["after"]}
        self.assertEqual((d["Fire"], d["Cold"], "Str" in d), (30, -25, False))
        better = {s["slot"]: s["items"][0]["trade"] for s in v["slots"] if s["items"]}
        self.assertGreater(filter_of(better["Weapon"])["filters"]["equipment_filters"]["filters"]["pdps"]["min"], self.a.item(MACE)["phys_dps"])

    def test_misleading_advice(self):
        boots = lambda movement, life, name: item("Boots", "Rare", f"{name}\nIron Greaves", f"{movement}% increased Movement Speed", f"+{life} to maximum Life")
        ring = lambda name, life: item("Rings", "Rare", f"{name}\nIron Ring", f"+{life} to maximum Life")
        v = lambda t: self.a.judge(t)[1:]
        self.a.lists["equipped"] = [boots(20, 10, "Velhas"), ring("Um", 10), MACE]
        self.assertEqual(v(boots(10, 90, "Novas"))[0], "MAYBE")
        self.assertIn("movement speed", str(v(boots(10, 90, "Novas"))))
        self.assertEqual(v(boots(30, 1, "Rapidas"))[0], "EQUIP" if n.points(n.parse_item(boots(30, 1, "x"))) > n.points(n.parse_item(boots(20, 10, "x"))) * 1.05 + 2 else "MAYBE")
        # two ring slots and one empty: no swap and no comparison
        self.a.lists["loot"] = [ring("Two", 40)]
        x = self.a.view()["loot"][0]
        self.assertEqual((x["v"], x["versus"], "empty" in str(x["r"])), ("EQUIP", None, True))
        self.assertIsNone(x["versus2"])
        self.a.lists["loot"], self.a.lists["equipped"] = [ring("Two", 40), ring("Three", 50), ring("Four", 60)], [MACE]
        self.assertEqual(sorted((x["name"], x["v"]) for x in self.a.view()["loot"]), [("Four", "EQUIP"), ("Three", "EQUIP"), ("Two", "KEEP")])
        self.assertEqual(n.parse_item(item("Rings", "Rare", "A\nB", "-10 to Strength"))["stats"], {"Strength": -10})
        self.assertIn("Trial", str(v(item("Trial Coins", "Currency", "Djinn Barya"))))
        way = item("Waystones", "Rare", "Map\nWaystone (Tier 10)", "-12% maximum Player Resistances", "Players are Cursed")
        self.assertEqual((v(way)[0], "-12%" in str(v(way)), "Cursed" in str(v(way))), ("MAYBE", True, False))

    def test_weapons_on_equal_terms(self):
        weapon = lambda name, damage, *m: n.parse_item(item("Two Hand Maces", "Rare", name + "\nX", f"Physical Damage: {damage}", "Attacks per Second: 1.0", *m))
        v, r = n.judge(weapon("Newer", "95-95"), [weapon("Minha", "100-100", "Quality: +20% (augmented)")])
        self.assertEqual((v, "114 DPS" in str(r)), ("MAYBE", True))
        # Path of Building doesn't include crit: not an upgrade
        v, r = n.judge(weapon("Newer", "100-100", "Critical Hit Chance: 8.5%"), [weapon("Minha", "100-100")])
        self.assertEqual((v, "critical" in str(r)), ("MAYBE", False))
        way = n.parse_item(item("Waystones", "Rare", "Map\nWaystone (Tier 15)", "-12% maximum Player Resistances"))
        self.assertEqual(n.judge_stash(way, [], 85), n.judge(way, [], 85))

    def test_newcomer_keeps_no_junk(self):
        self.a.log.level = 10
        self.assertEqual(self.a.build_attrs(), {"Str"})
        v = lambda t: self.a.judge(t)[1:]
        glove = lambda asks, *m: item("Gloves", "Rare", "Grim\nGloves", f"Requires: Level 8, {asks}", "+30 to maximum Life", *m)
        x = v(glove("90 (unmet) Dex"))
        self.assertEqual((x[0], "doesn't use" in str(x)), ("DISENCHANT", True))
        self.assertEqual(v(glove("90 (unmet) Str"))[0], "KEEP")
        self.assertEqual(v(item("Gloves", "Normal", "Gloves", "Requires: Level 28", "Armour: 90"))[0], "SELL")
        eq = [n.parse_item(item("Wands", "Rare", "Minha\nX"))]
        self.assertIsNone(n.compare(n.parse_item(item("Wands", "Rare", "Other\nX")), eq))
        ha = self.a.only_what_exists(["Use Earthshatter.", "Roll after attacking."])
        self.assertEqual(ha, ["Roll after attacking."])

    def test_almost_equal_says_what_is_lost(self):
        self.a.log.level, self.a.sk["attr"] = 40, {"Str": 90}
        amulet = lambda name, *m: item("Amulets", "Rare", f"{name}\nAmber Amulet", *m)
        mace = item("Two Hand Maces", "Rare", "Pesada\nX", "Requires: Level 30, 86 Str", "Physical Damage: 50-60", "Attacks per Second: 1.0")
        self.a.lists["equipped"] = [mace, amulet("Velho", "+80 to maximum Life", "+15 to Strength")]
        x = self.a.judge(amulet("New", "+86 to maximum Life"))[1:]
        self.assertEqual((x[0], "you could no longer use it" in str(x), "Swap only if" in str(x)), ("MAYBE", True, False))
        # maps: the one-handed mace the guide asks for isn't to be destroyed
        self.a.log.maps = True
        self.a.data["weapon_maps"] = ["One Hand Maces"]
        one_item = item("One Hand Maces", "Rare", "Short\nX", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        self.assertEqual(self.a.judge(one_item)[1], "KEEP")

    def test_trade_filters(self):
        t = item("Amulets", "Rare", "Loath\nGold Amulet", "Item Level: 80", "--------", '{ Suffix Modifier "x" (Tier: 1) }', "19% increased Rarity of Items found",
                 '{ Prefix Modifier "y" (Tier: 1) }', "25% increased Light Radius", '{ Suffix Modifier "z" (Tier: 3) }', "+15% to Cold Resistance")
        i = n.parse_item(t)
        f = {x[1]: x for x in n.trade_filters(i, self.a.trade_table)}
        self.assertEqual((f["cold_res" if "cold_res" in f else "Cold"][2:], f["19% increased Rarity of Items found"][2:]), ([12, True], [15.2, True]))
        self.assertIn("best tier", n.top_tier(i))
        light_colour = n.parse_item(t.replace("19% increased Rarity of Items found", "+5 to maximum Mana"))
        self.assertEqual(n.top_tier(light_colour), "")  # a T1 of light is worth nothing
        chest_piece = n.parse_item(item("Body Armours", "Rare", "Coat\nVaal Robe", "Energy Shield: 520 (augmented)", "+95 to maximum Energy Shield"))
        self.assertIn('"es": {"min": 416}', json.dumps(n.similar(chest_piece, [])))

    def test_record_mode_is_not_forgotten(self):
        self.a.lists["equipped"] = [MACE]
        self.a.action({"a": "mode", "v": "equipped"})
        weak_one = MACE.replace("24-44", "1-2").replace("Iron Verdict", "Bad Stick")
        self.a.messages.queue.clear()
        self.a.receive(weak_one)
        self.assertIn("Iron Verdict was better", str(self.a.messages.queue))
        self.says('Generating level 5 area "G1_4" with seed 1', "[SCENE] Set Source [The Grelwood]")
        self.assertEqual(self.a.cfg["mode"], "loot")

    def test_expensive_unique_always_says_the_price(self):
        self.a.prices = {"league": "L", "divine": 300.0, "fetched_at": time.time(), "items": {"Headhunter": 90000}}
        hours = item("Belts", "Unique", "Headhunter\nHeavy Belt", "+50 to maximum Life")
        v, r = self.a.judge(hours)[1:]
        self.assertEqual((v, "300.0 Divine Orb" in " ".join(r)), ("EQUIP", True))

    def test_weapon_for_now(self):
        self.a.log.level = 3
        weapon = lambda c, d, *m: item(c, "Magic", c, f"Physical Damage: {d}", "Attacks per Second: 1.0", *m)
        self.a.lists["equipped"] = [weapon("Two Hand Maces", "10-14")]
        v = lambda *x: self.a.judge(weapon(*x))[1]
        self.assertEqual((v("One Hand Maces", "20-24"), v("One Hand Maces", "12-14"), v("Bows", "20-24"), v("One Hand Maces", "20-24", "Requires: Level 9")),
                         ("USE FOR NOW", "DISENCHANT", "DISENCHANT", "KEEP"))
        self.a.lists["equipped"] = [weapon("One Hand Maces", "20-24")]  # and then compares with it, instead of saying there is no weapon
        self.assertEqual((v("Two Hand Maces", "10-14"), v("Two Hand Maces", "30-34")), ("DISENCHANT", "EQUIP"))

    def says(self, *lines):
        """Feeds these lines through the log and returns what appeared on top of the game."""
        self.a.cfg["reminder"] = "never"  # with the reminder on, the zone, boss, bonus and town ones stay only there
        ev = [e for l in lines if (e := self.a.log.line("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l))]
        while not self.a.messages.empty():
            self.a.messages.get()
        self.a.news(ev)
        out = []
        while not self.a.messages.empty():
            t, l, *_ = self.a.messages.get()
            out.append(t + " | " + " ".join(l))
        return out

    def test_help_after_deaths(self):
        scene = lambda z, area: (f'Generating level 5 area "{area}" with seed 1', f"[SCENE] Set Source [{z}]")
        dies = ": Me has been slain."
        self.a.lists["materials"], self.a.lists["equipped"] = [item("Augment", "Currency", "Lesser Desert Rune")], [MACE]
        self.says(": Me (Warrior) is now level 5", *scene("The Red Vale", "G1_5"), *[dies] * 4, *scene("Hunting Grounds", "G1_7"), dies)
        self.assertEqual([x for x in self.says(dies) if "You've died" in x], [])
        message = " ".join(self.says(dies))  # third here, although there were more deaths in another zone
        self.assertIn("You've died 3 times in Hunting Grounds", message)
        self.assertIn("Lesser Desert Rune", message)
        alert = lambda: [x[1] for x in self.a.view()["alerts"] if x[0] == "deaths"]
        self.assertTrue(alert())
        self.says(*scene("Clearfell Encampment", "G1_town"))
        self.assertTrue(alert())  # still in view in town
        self.says(*scene("Freythorn", "G1_8"))
        self.assertEqual(alert(), [])

    def test_death_help_only_names_the_boss_damage(self):
        self.a.resist, self.a.lists["equipped"] = lambda: {"Fire": -20, "Cold": 10, "Lightning": 0}, [MACE]
        def says(damage):
            b = next(b for b in self.a.data["bosses"] if b["damage"] == damage)
            self.a.log.died_in = b["zones"][0]
            return " ".join(self.a.death_help())
        self.assertIn("lowest resistance is cold, about 10%", says("Physical, cold"))
        self.assertIn("lowest resistance is fire, about -20%", says("Physical"))

    def test_guide_says_which_skills_are_missing(self):
        a, b = [x["skill"] for x in self.a.skill_bar() if x["can"]][:2]
        g = {"lines": [f"Usa {a} e depois {b}."]}
        self.a.sk["owned"] = {}
        self.assertEqual(self.a.missing_in_guide(g), [])  # nothing ticked: unknown
        self.a.sk["owned"] = {a: True}
        self.assertEqual(self.a.missing_in_guide(g), [b])

    def test_build_of_another_class(self):
        speaks = lambda char_class: " ".join(self.says("Async connecting to a.login.com", f": {char_class} ({char_class}) is now level 4"))
        self.assertNotIn("isn't for your", speaks("Warrior"))
        self.assertNotIn("isn't for your", speaks("Titan"))  # after ascending
        self.assertNotIn("isn't for your", speaks("Patrulheira"))  # game in another language: unknown, so no accusing
        message = speaks("Sorceress")
        self.assertIn("The build is for Warrior and you're playing Sorceress", message)
        self.assertNotIn("Next node", message)
        self.assertEqual((self.a.view()["home"]["says"][1][0], self.a.view()["alerts"][0][0]), ("This build isn't for your character.", "build"))
        self.assertIn("Sorceress", speaks("Stormweaver"))

    def test_new_skill_says_what_it_spends(self):
        self.a.sk["attr"] = {"Str": 10}
        x = self.a.needs("Herald of Ash")
        self.assertEqual([p in x for p in ("level 4 Uncut Spirit Gem", "21 Str", "Uses 30 Spirit", "You only have 10 Str")], [True] * 4)

    def test_no_contradiction_about_the_weapon(self):
        self.a.log.level = 15
        old_one = item("Two Hand Maces", "Normal", "Wooden Club", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        self.a.lists["equipped"], self.a.lists["materials"] = [old_one], [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        v = self.a.view()
        self.assertEqual(([x[0] for x in v["alerts"] if x[0] in ("weapon", "wear")], len(v["upgrades"])), (["weapon"], 1))
        self.a.lists["loot"] = [MACE]
        v = self.a.view()
        self.assertEqual(([x[0] for x in v["alerts"] if x[0] in ("weapon", "wear")], v["upgrades"]), (["wear"], []))
        self.assertIn("Equip Iron Verdict.", [x[0] for x in v["home"]["says"]])

    def test_says_where_to_get_the_weapon(self):
        self.a.log.level, self.a.log.max_act, self.a.sk["attr"] = 28, 2, {"Str": 63}
        self.a.lists["equipped"] = [item("Two Hand Maces", "Rare", "Old Hammer", "Studded Greatclub", "Physical Damage: 53-79", "Attacks per Second: 1.15", "--------", "Requires: Level 16, 31 Str")]
        says = lambda: next(x[1] for x in self.a.view()["alerts"] if x[0] == "weapon")
        self.assertEqual([x in says() for x in ("Temple Maul (level 28)", "76 DPS", "Shambrin", "Risu", "Transmutation")], [True] * 4 + [False])
        self.a.lists["materials"] = [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        self.assertIn("your Orb of Transmutation", says())
        self.a.sk["attr"] = {"Str": 45}  # doesn't send them looking for what they can't use yet
        self.assertIn("Cultist Greathammer (level 22)", says())
        self.a.bases = {k: v[:4] for k, v in self.a.bases.items()}  # data saved by an old version
        self.a.log.max_act = 5
        self.assertIn("Check the vendors in town", says())
        self.assertNotIn("Look for a", says())
        self.assertEqual(n.best_base({"X": ["Wands", 0, 0, 1.4, [1, 0, 0, 0]]}, {"Wands"}, 50, {}), None)

    def test_left_behind_only_after_really_leaving(self):
        scene = lambda z: f"[SCENE] Set Source [{z}]"
        self.says(": Me (Warrior) is now level 2", scene("Clearfell"))
        self.assertNotIn("Left behind", " ".join(self.says(scene("Mud Burrow"))))
        self.assertNotIn("Left behind", " ".join(self.says(scene("The Grelwood"), scene("The Red Vale"))))  # doesn't interrupt halfway
        self.assertIn("Beira", " ".join(x for x in self.says('Generating level 1 area "G1_town" with seed 1', scene("Clearfell Encampment")) if "Left behind" in x))

    def test_trial(self):
        b = lambda: next(x for x in self.a.bonus() if x["id"] == "a2-sekhemas")
        self.says(": Me (Warrior) is now level 22", "[SCENE] Set Source [Traitor's Passage]", "[SCENE] Set Source [Trial of the Sekhemas]")
        self.assertEqual((b()["here"], b()["failed"], "Balbala" in b()["how"]), (True, False, False))
        self.says("[SCENE] Set Source [The Ardura Caravan]")
        self.assertEqual((b()["zone"], b()["failed"]), ("Trial of the Sekhemas", True))
        self.says("Successfully allocated passive skill id: AscendancyWarrior1Notable1, name: X")
        self.assertTrue(b()["done"])

    def test_attribute_nodes(self):
        no = lambda i: f"Successfully allocated passive skill id: strength{i}, name: Attribute"
        asks = lambda: [x for x in self.a.view()["alerts"] if x[0] == "attributes"]
        self.says(": Me (Warrior) is now level 9", no(1))
        self.a.action({"a": "attr", "k": "Str", "v": 30})
        self.assertEqual(asks(), [])
        self.says(no(2))
        self.assertIn("attributes: 1.", asks()[0][1])
        self.a.action({"a": "attr", "k": "Str", "v": 35})
        self.assertEqual(asks(), [])

    def test_in_maps(self):
        self.assertEqual(n.resistances([], [], 6)["Fire"], -50)
        self.assertIn("campaign", self.a.usage("Vaal Orb"))
        self.a.lists["equipped"] = [item("Two Hand Maces", "Rare", "Velha\nX", "Physical Damage: 500-600", "Attacks per Second: 1.0", "Requires: Level 78")]
        self.says(": Me (Titan) is now level 92", 'Generating level 79 area "MapSteppe" with seed 1', "[SCENE] Set Source [Steppe]")
        v = self.a.view()
        self.assertEqual((v["game"]["maps"], v["resist"]["Fire"], [x for x in v["alerts"] if x[0] == "weapon"]), (True, -60, []))
        self.assertIn("Corrupts", self.a.usage("Vaal Orb"))

    def test_how_much_have_you_played(self):
        """The level changes the amount of help and never the verdict."""
        scene = "[SCENE] Set Source [Clearfell]"
        self.assertEqual(self.a.view()["cfg"]["help_level"], "")  # asks once
        self.assertFalse(self.a.action({"a": "help_level", "v": "master"}))
        knife, seen_ids, messages = item("Daggers", "Magic", "Knife"), [], {}
        for k in ("newcomer", "played", "experienced"):
            self.assertTrue(self.a.action({"a": "help_level", "v": k}))
            seen_ids.append(self.a.judge(knife)[1])
            self.a.log.zone = ""
            messages[k] = [self.says(": Me (Warrior) is now level 2", scene)]
            messages[k].append(self.says(": Me (Warrior) is now level 3"))
        self.assertEqual(seen_ids, ["DISENCHANT"] * 3)
        self.assertIn("P key", str(messages["newcomer"]))
        self.assertIn("you hear Beira", str(messages["newcomer"]))
        self.assertIn("Kill Beira", str(messages["played"]))
        self.assertNotIn("you hear Beira", str(messages["played"]))
        self.assertIn("Next node", str(messages["played"]))
        self.assertEqual([len(x) for x in messages["experienced"]], [1, 0])  # only the bonus
        self.assertEqual(json.loads((Path(TMP) / "config.json").read_text(encoding="utf-8"))["help_level"], "experienced")
        self.assertEqual(A.App().cfg["messages"]["boss"], False)

    def test_help_to_taste(self):
        self.a.action({"a": "help_level", "v": "played"})
        self.a.action({"a": "help_level", "v": "experienced"})
        self.a.action({"a": "message", "k": "boss", "v": True})
        self.assertFalse(A.HELP_LEVELS["experienced"]["messages"]["boss"])  # changing an option doesn't spoil the original level
        self.assertEqual([self.a.action({"a": "cfg", "k": "bosses", "v": v}) and self.a.cfg["bosses"] for v in ("main_ones", "x")], ["main_ones", "main_ones"])
        op = next(b for b in self.a.data["bosses"] if b.get("optional"))
        self.assertFalse(self.a.wants_boss(op))
        self.a.log.deaths = {op["zones"][0]: 1}
        self.assertTrue(self.a.wants_boss(op))  # already died there: sees the tip again
        self.a.action({"a": "cfg", "k": "explain", "v": True})
        knife = item("Daggers", "Magic", "Knife")
        self.assertIn("vendor", self.a.judge(knife)[2][-1])
        self.assertIn("In-game how-to", [g["title"] for g in self.a.view()["guide"]])
        self.a.action({"a": "cfg", "k": "explain", "v": False})
        self.assertNotIn("vendor", self.a.judge(knife)[2][-1])
        self.assertNotIn("In-game how-to", [g["title"] for g in self.a.view()["guide"]])
        self.a.log.max_act = 2
        self.assertTrue(self.a.action({"a": "act_bonus", "act": 1}))
        self.assertEqual({b["done"] for b in self.a.bonus() if b["act"] == 1}, {True})
        self.assertFalse(self.a.action({"a": "act_bonus", "act": 9}))

    def test_build_suggestions(self):
        classes = lambda: {x["char_class"] for x in self.a.view()["suggestions"]}
        self.assertGreater(len(classes()), 8)
        self.a.log.char_class = "Deadeye"
        self.assertEqual(classes(), {"Ranger"})
        self.assertTrue(all(x["link"].startswith("https://maxroll.gg/poe2/build-guides/") for x in self.a.data["suggestions"]))

    def test_recording_keeps_the_piece_taken_off(self):
        other_one = MACE.replace("Iron Verdict", "Other Mace")
        self.a.switch_mode("equipped")
        for t in (MACE, other_one, other_one.replace("24-44", "30-50")):  # the last is the same one, improved: leaves no copy in the loot
            self.a.receive(t)
        self.assertEqual((self.a.lists["loot"] + self.a.lists["stash"], len(self.a.lists["equipped"])), ([MACE], 1))

    def test_what_you_take_off_gets_a_verdict(self):
        self.a.log.level = 11
        weak_one, half = MACE.replace("Iron Verdict", "Fraca").replace("24-44", "2-4"), MACE.replace("Iron Verdict", "Half").replace("24-44", "23-43")
        for old_one, item_list, v in ((weak_one, "loot", self.a.judge(weak_one, [n.parse_item(MACE)])[1]), (half, "stash", "MAYBE")):
            self.a.lists.update(equipped=[old_one], loot=[MACE], stash=[])
            self.a.action({"a": "wear", "t": MACE})
            x = self.a.view()["taken_off"]
            self.assertEqual((x["t"], x["source"], x["v"], self.a.lists[item_list]), (old_one, item_list, v, [old_one]))
            self.assertEqual(n.read_list(A.F[item_list]), [old_one])
        self.assertTrue(self.a.action({"a": "seen"}))
        self.assertEqual((self.a.view()["taken_off"], self.a.lists["stash"]), (None, [half]))
        self.a.lists.update(equipped=[weak_one], loot=[MACE])
        self.a.action({"a": "wear", "t": MACE})
        self.a.action({"a": "stash", "t": weak_one})  # preferred to keep it: already dealt with
        self.assertEqual((self.a.view()["taken_off"], weak_one in self.a.lists["stash"]), (None, True))
        self.a.lists.update(equipped=[weak_one], loot=[MACE], stash=[])
        self.a.action({"a": "wear", "t": MACE})
        self.a.action({"a": "undo"})
        self.assertEqual((self.a.view()["taken_off"], self.a.lists["equipped"]), (None, [weak_one]))

    def test_shop(self):
        self.a.log.level = 20
        knife = item("Daggers", "Magic", "Knife", "Quality: +5% (augmented)")
        old_one = MACE.replace("Iron Verdict", "Velha").replace("24-44", "2-4")
        self.a.lists["equipped"] = [old_one]
        self.a.switch_mode("shop")
        for t in (MACE, MACE, knife, GEM):
            self.a.receive(t)
        self.assertEqual((self.a.lists["shop"], self.a.lists["loot"], self.a.lists["materials"]), ([MACE, knife, GEM], [], []))
        v = self.a.view()
        shop = {x["t"]: x for x in v["shop"]}
        self.assertEqual([shop[t]["v"] for t in (MACE, knife, GEM)], ["BUY", "DON'T BUY", "MAYBE"])
        self.assertEqual(shop[MACE]["versus"]["name"], "Velha")
        self.assertNotIn("quality", " ".join(shop[knife]["r"]))  # that is for whoever already has it
        self.assertNotIn("wear", [x[0] for x in v["alerts"]])  # not the player's yet
        self.assertTrue(self.a.action({"a": "bought", "t": GEM}))
        self.assertTrue(self.a.action({"a": "wear", "source": "shop", "t": MACE}))
        self.assertEqual([self.a.lists[k] for k in ("shop", "materials", "equipped", "loot")], [[knife], [GEM], [MACE], [old_one]])
        self.assertTrue(self.a.action({"a": "clear_shop"}))
        self.a.action({"a": "undo"})
        self.assertEqual(n.read_list(A.F["shop"]), [knife])
        self.a.receive(MACE)  # the one being worn, on sale
        self.says('Generating level 5 area "G1_town" with seed 1', "[SCENE] Set Source [Clearfell Encampment]")
        self.assertEqual(self.a.cfg["mode"], "shop")
        self.says('Generating level 5 area "G1_2" with seed 1', "[SCENE] Set Source [Clearfell]")
        self.assertEqual(self.a.cfg["mode"], "loot")
        self.a.switch_mode("shop")
        a = A.App()
        self.assertEqual((a.cfg["mode"], a.lists["shop"]), ("loot", []))

    def test_shop_white_base(self):
        self.a.log.level = 28
        weapon = lambda r, name, damage, asks: item("Two Hand Maces", r, name, f"Physical Damage: {damage}", "Attacks per Second: 1.2", "--------", f"Requires: Level {asks}")
        self.a.lists["equipped"] = [weapon("Magic", "Heavy Studded Greatclub", "53-79", 16)]
        v = lambda *x: self.a.judge_shop(weapon("Normal", *x))[1]
        self.assertEqual(v("Temple Maul", "32-66", 28), "DON'T BUY")  # nothing to improve it with
        self.a.lists["materials"] = [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        self.assertEqual((v("Temple Maul", "32-66", 28), v("Oak Greathammer", "14-25", 4)), ("MAYBE", "DON'T BUY"))

    def test_shop_never_says_buy_what_cannot_be_used_yet(self):
        old_one = n.parse_item(MACE.replace("24-44", "2-4"))
        v = lambda t, level=20, **k: n.judge_shop({**n.parse_item(t), **k}, [old_one], level, None, self.a.build)
        self.assertEqual(v(MACE, 1)[0], "MAYBE")
        self.assertEqual(v(MACE, unidentified=True)[0], "MAYBE")
        x, r = v(MACE.replace("24-44", "1-2"), tiers=[1, 1])
        self.assertEqual((x, "destroy" in " ".join(r)), ("MAYBE", False))

    def test_compared_ring_is_the_one_leaving(self):
        ring = lambda name, *m: item("Rings", "Rare", name + "\nX", *m)
        a, b = ring("Fire", "+29% to Fire Resistance"), ring("Life", "+37 to maximum Life")  # without resistances the fire one comes off, with them the life one
        newcomer = ring("New", "+90 to maximum Life", "+20% to Cold Resistance")
        self.a.lists.update(equipped=[a, b], loot=[newcomer])
        self.assertEqual(n.swapped([n.parse_item(a), n.parse_item(b)])["name"], "Fire")
        versus = self.a.view()["loot"][0]["versus"]["name"]
        self.a.action({"a": "wear", "t": newcomer})
        x = self.a.view()["taken_off"]
        self.assertEqual((versus, x["name"], x["other"]), ("Life", "Life", "Fire"))
        self.assertTrue(self.a.action({"a": "other_ring"}))  # in the game they took off the other
        self.assertEqual((sorted(self.a.lists["equipped"]), self.a.view()["taken_off"]["name"]), (sorted([b, newcomer]), "Fire"))
        self.assertEqual((self.a.lists["loot"] + self.a.lists["stash"]), [a])

    def test_one_per_slot(self):
        self.a.log.level = 20
        m = lambda name, damage: item("Two Hand Maces", "Rare", name + "\nX", f"Physical Damage: {damage}", "Attacks per Second: 1.05")
        self.a.lists.update(equipped=[MACE], loot=[m("Um", "60-90")], stash=[m("Two", "70-99")], shop=[m("Expensive", "80-120"), m("Barata", "65-95")])
        v = self.a.view()
        self.assertEqual([x[0] for x in v["in_town"] if x[0].startswith("Equip")], ["Equip: Two."])
        self.assertEqual((v["loot"][0]["v"], {x["name"]: x["v"] for x in v["shop"]}), ("KEEP", {"Expensive": "BUY", "Barata": "MAYBE"}))
        self.a.switch_mode("loot")
        self.a.messages.get()
        self.a.receive(m("Tres", "50-70"))
        self.assertIn("KEEP", self.a.messages.get()[0])
        self.a.lists["loot"].append(m("Two", "70-99"))
        self.a.action({"a": "wear", "source": "stash", "t": m("Two", "70-99")})  # it was in both: no copy left
        self.assertNotIn(m("Two", "70-99"), self.a.lists["loot"] + self.a.lists["stash"])

    def test_white_item_says_the_same_everywhere(self):
        self.a.log.level = 28
        weapon = lambda r, name, damage, asks: item("Two Hand Maces", r, name, f"Physical Damage: {damage}", "Attacks per Second: 1.2", "--------", f"Requires: Level {asks}")
        t = weapon("Normal", "Temple Maul", "32-66", 28)
        self.a.lists.update(equipped=[weapon("Magic", "Heavy Studded Greatclub", "53-79", 16)], loot=[t], stash=[t], shop=[t],
                             materials=[item("Stackable Currency", "Currency", "Orb of Transmutation")])
        v = self.a.view()
        self.assertEqual([v[k][0]["v"] for k in ("loot", "stash", "shop")], ["MAYBE"] * 3)

    def test_old_mode(self):
        (Path(TMP) / "config.json").write_text('{"modo": "materiais"}', encoding="utf-8")
        self.assertEqual(A.App().cfg["mode"], "loot")

    def test_only_the_last_pile(self):
        pile = lambda q: item("Stackable Currency", "Currency", "Regal Orb", f"Stack Size: {q}/20")
        for q in (10, 11):
            self.a.receive(pile(q))
        has = lambda: {m["name"]: m["total"] for m in self.a.view()["materials"]}
        self.assertEqual(has(), {"Regal Orb": 21})
        self.a.action({"a": "only_last", "name": "Regal Orb"})
        self.assertEqual(has(), {"Regal Orb": 11})
        self.a.action({"a": "undo"})
        self.assertEqual(has(), {"Regal Orb": 21})
        self.assertFalse(self.a.action({"a": "only_last", "name": "Nothing"}))

    def test_reminder(self):
        def go(z, area, level=12):
            for l in (f'Generating level {level} area "{area}" with seed 1', f"[SCENE] Set Source [{z}]"):
                self.a.log.line("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l)
            self.a.changed()
            self.a.check_card()
            return self.a.card
        self.a.lists["equipped"] = [BOOTS]
        c = go("Freythorn", "G1_8")
        ticks, text = [m for m, _ in c["lines"]], " ".join(t for _, t in c["lines"])
        self.assertEqual((c["title"], c["town"], ticks.count("go"), ticks.count("bonus"), ticks.count("boss")), ("Freythorn", False, 1, 1, 1))
        self.assertIn("+30 Spirit", text)
        self.assertLessEqual(max(len(t) for _, t in c["lines"]), 96)
        self.a.hidden_card = True
        self.assertIs(go("Freythorn", "G1_8"), c)
        self.assertTrue(self.a.hidden_card)  # in the same zone, whoever hid it doesn't see it again
        self.a.action({"a": "bonus", "id": "a1-king", "v": True})
        self.a.check_card()
        self.assertEqual([t for m, t in self.a.card["lines"] if m in ("boss", "bonus")], [])  # reward ticked: the boss is dead
        c = go("Ogham Manor", "G1_14")
        self.assertFalse(self.a.hidden_card)
        self.assertIn("cold (you have 10%)", str(c["lines"]))  # Geonor hits with cold; the boots give 10%
        self.a.lists["loot"] = [item("Daggers", "Magic", f"Knife {i}") for i in range(9)] + [item("Daggers", "Normal", "Lisa"), item("Daggers", "Magic", "S", "Sockets: S")]
        self.a.log.level = 40
        c = go("Clearfell Encampment", "G1_town")
        self.assertTrue(c["town"])
        self.assertLessEqual(len(c["lines"]), 4)
        self.a.action({"a": "cfg", "k": "reminder", "v": "never"})
        self.a.check_card()
        self.assertIsNone(self.a.card)

    def test_old_config_gets_new_message_kinds(self):
        (Path(TMP) / "config.json").write_text(json.dumps({"help_level": "newcomer", "messages": {"boss": False}}), encoding="utf-8")
        self.assertEqual({k: v for k, v in A.App().cfg["messages"].items() if k in ("boss", "zone")}, {"boss": False, "zone": True})

    def test_tips_match_the_bosses(self):
        d = json.loads((A.HERE / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(set(d["boss_tips"]), {b["name"] for b in d["bosses"]})
        self.assertEqual([x for v in (*d["zone_tips"].values(), *d["boss_tips"].values()) for x in v if len(x) > 75], [])
        tips = {n._z(z) for z in d["zone_tips"]}
        without = {z for b in d["bosses"] for z in b["zones"] if "(Past)" not in z and n._z(z) not in tips}
        self.assertEqual(without, {"Dreadnought Vanguard", "Trial of the Ancestors"})

    def test_town_list(self):
        scene = lambda z, area: (f'Generating level 5 area "{area}" with seed 1', f"[SCENE] Set Source [{z}]")
        knife = item("Daggers", "Magic", "Knife")
        self.a.log.level = 20
        self.a.lists["loot"], self.a.lists["stash"] = [MACE, knife], [knife.replace("Knife", "Other")]
        lines = {x[0]: x[1:] for x in self.a.view()["in_town"]}
        self.assertIn("Equip: Iron Verdict.", lines, list(lines))
        self.assertEqual(lines["Equip: Iron Verdict."], ["loot", "", "Equip: Iron Verdict.", 1])
        self.assertEqual(lines["Disenchant at a vendor: Knife, Other."], ["loot", "DISENCHANT", "Disenchant at a vendor: Knife (+1).", 2])
        self.assertIn("to do: 4", str([x for x in self.says(*scene("Clearfell Encampment", "G1_town")) if "In town" in x]))
        self.assertNotIn("In town", str(self.says(*scene("Clearfell", "G1_2"))))
        self.assertNotIn("In town", str(self.says(*scene("Clearfell Encampment", "G1_town"))))  # nothing changed: no repeat
        self.assertTrue(self.a.action({"a": "handled", "v": "DISENCHANT"}))
        self.assertEqual((self.a.lists["loot"], self.a.lists["stash"]), ([MACE], []))
        self.a.action({"a": "undo"})
        self.assertEqual((len(self.a.lists["loot"]), len(self.a.lists["stash"])), (2, 1))
        self.assertFalse(self.a.action({"a": "handled", "v": "EQUIP"}))  # only what is to destroy or sell
        self.assertIn("In town", str(self.a.view()["messages"]))

    LOGIN = "Async connecting to a.login.com"

    def enters(self, name, char_class, level):
        """Login and level-up, the way the log loop handles them."""
        with open(Path(TMP) / "Client.txt", "a", encoding="utf-8") as h:
            for l in (self.LOGIN, f": {name} ({char_class}) is now level {level}"):
                h.write("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l + "\n")
        self.a.log.read()
        if self.a.sync_character():
            self.a.swapped_char()

    def test_each_character_has_its_own_data(self):
        orb = item("Stackable Currency", "Currency", "Regal Orb")
        self.enters("Me", "Titan", 20)
        self.a.switch_mode("equipped")
        self.a.receive(MACE)
        self.a.receive(orb)
        self.a.action({"a": "owned", "k": "Boneshatter", "v": True})
        self.a.lists["stash"] = [BOOTS]
        self.a.save_list("stash")
        my_pieces = {f: (Path(TMP) / f).read_bytes() for f in ("equipped.txt", "stash.txt", "skills.json")}
        self.enters("Alt", "Ranger", 2)
        v = self.a.view()
        self.assertEqual((self.a.lists["equipped"], self.a.lists["stash"], v["owned"], len(v["materials"])), ([], [], {}, 1))  # orbs belong to the account
        self.assertEqual((v["build"]["name"], v["life"], [x for x in v["alerts"] if x[0] == "build"]), ("Titan", 0, [["build", self.a.wrong_class()]]))
        self.a.receive(BOOTS)
        self.a.action({"a": "owned", "k": "Lightning Arrow", "v": True})
        self.assertFalse(self.a.undo and self.a.undo["equipped"])  # Undo doesn't cross characters
        self.assertEqual({f: (Path(TMP) / f).read_bytes() for f in my_pieces}, my_pieces)  # the main one stayed as it was
        self.enters("Me", "Titan", 21)
        self.assertEqual((self.a.lists["equipped"], self.a.lists["stash"], self.a.sk["owned"]), ([MACE], [BOOTS], {"Boneshatter": True}))
        b = A.App()  # reopen: still on the last one, with everything in place
        self.assertEqual((b.owner, b.lists["equipped"]), ("Me", [MACE]))
        self.assertTrue(b.action({"a": "character", "v": "Alt"}))
        self.assertEqual((b.lists["equipped"], b.sk["owned"], b.log.level), ([BOOTS], {"Lightning Arrow": True}, 2))
        self.assertFalse(b.action({"a": "character", "v": "../Alt"}))
        json.dumps(b.view())

    def test_earlier_users_keep_their_files(self):
        """Someone who updates after creating another character doesn't lose the first one's data to it."""
        n.save_list(Path(TMP) / "equipped.txt", [MACE])
        (Path(TMP) / "config.json").write_text(json.dumps({"characters": {"Me": {"bonus": {}}}}), encoding="utf-8")
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        (Path(TMP) / "Client.txt").write_text("".join(P + l + "\n" for l in (": Me (Titan) is now level 20", self.LOGIN, ": Alt (Ranger) is now level 2")), encoding="utf-8")
        a = A.App()
        self.assertEqual((a.owner, a.cfg["main_char"], a.lists["equipped"]), ("Alt", "Me", []))
        a.action({"a": "character", "v": "Me"})
        self.assertEqual(a.lists["equipped"], [MACE])

    def test_build_per_character(self):
        before = {f.name for f in BUILDS.iterdir()}
        try:
            (BUILDS / "ranger.build").write_text(json.dumps({**BOW_BUILD, "name": "Ranger", "ascendancy": "Ranger1"}), encoding="utf-8")
            os.utime(BUILDS / "ranger.build", (2, 2))
            self.enters("Me", "Titan", 20)
            self.assertEqual(self.a.build["name"], "Titan")
            self.enters("Alt", "Ranger", 2)
            self.assertEqual(self.a.build["name"], "Ranger")  # the one there is for its class
            self.a.action({"a": "build", "v": "arco.build"})
            self.enters("Me", "Titan", 21)
            self.assertEqual(self.a.build["name"], "Titan")
            self.enters("Alt", "Ranger", 3)
            self.assertEqual(self.a.build["name"], "Bow")
        finally:
            for f in BUILDS.iterdir():
                if f.name not in before:
                    f.unlink()

    def test_permanent_bonus_panel(self):
        scene = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        self.enters("Me", "Titan", 20)
        for i in (1, 2):
            self.a.log.line(scene + f"Successfully allocated passive skill id: AscendancyWarrior1Notable{i}, name: X")
        self.a.log.line(scene + "[SCENE] Set Source [Clearfell]")
        self.a.log.line(scene + "[SCENE] Set Source [The Grelwood]")
        self.a.action({"a": "bonus", "id": "a1-king", "v": True})
        self.enters("Alt", "Ranger", 2)
        p = {x["name"]: x for x in self.a.view()["characters"]}
        self.assertEqual((p["Me"]["asc"], p["Me"]["done_ids"], p["Me"]["current"], p["Alt"]["done_ids"], p["Alt"]["current"]), (2, 2, False, 0, True))
        self.assertIn("Clearfell", p["Me"]["missing_ones"][0])
        self.assertIn("Still playing Alt?", str(self.says(self.LOGIN)))

    def test_six_charms(self):
        l = []
        for i in range(6):
            l, taken_off = n.equip(l, item("Charms", "Magic", f"Charm {i}"))
        self.assertEqual((len(l), taken_off), (6, None))
        self.assertEqual(next(s["fits"] for s in self.a.view()["slots"] if s["slot"] == "Charm"), 1)  # doesn't say 5 are missing: not everyone has them

    def test_pictures(self):
        blue = n.parse_item(item("Boots", "Magic", "Runner's Padded Leggings of the Flatworm", "Armour: 20"))
        self.assertEqual(self.a.picture(blue), "Padded Leggings")
        self.assertEqual(self.a.picture_in("Create Boneshatter with your gem."), "skill:Boneshatter")
        requests, right, GOOD_PICTURE = [], network.fetch, b"RIFF\x04\x00\x00\x00WEBP"
        network.fetch = lambda url, maximum, **k: requests.append(url) or GOOD_PICTURE if "Briskwrap" in url else b"<html>"
        try:
            self.assertEqual([network.picture("Briskwrap") for _ in range(2)], [GOOD_PICTURE] * 2)
            self.assertEqual(len(requests), 1)  # the second comes from disk
            self.assertIsNone(network.picture("Ruby Ring"))  # not a picture
            self.assertIsNone(network.picture("../config.json"))
        finally:
            network.fetch = right
            shutil.rmtree(Path(TMP) / "pictures")

    def test_gear_and_uniques(self):
        self.a.switch_mode("loot")
        self.a.receive(MACE)
        self.a.receive(MACE)
        self.a.receive("any text")
        self.assertEqual(len(self.a.lists["loot"]), 1)
        self.a.action({"a": "wear", "t": MACE})
        self.assertEqual((self.a.lists["loot"], self.a.lists["equipped"]), ([], [MACE]))
        self.a.receive(MACE)  # what is already worn doesn't go to the loot
        self.assertEqual((self.a.lists["loot"], self.a.lists["materials"]), ([], []))
        json.dumps(self.a.view())

    def test_only_one_copy_listens(self):
        # its own mutex name: opening the real app while this runs must not find the buttons taken
        outside = ("import windows as W; real = W.k32.CreateMutexW; "
                f"W.k32.CreateMutexW = type('K', (), {{'__call__': lambda s, a, b, name: real(a, b, name + '-test{os.getpid()}')}})(); "
                "import app; print(app.only_me())")
        runs = lambda: subprocess.run([sys.executable, "-c", outside], cwd=A.HERE, capture_output=True, text=True, timeout=30).stdout.strip()
        if runs() == "False":
            self.skipTest("the app is open")
        p = subprocess.Popen([sys.executable, "-c", outside + "; import sys; sys.stdout.flush(); sys.stdin.read()"], cwd=A.HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual((p.stdout.readline().strip(), runs()), ("True", "False"))
        finally:
            p.communicate("")
        self.assertEqual(runs(), "True")

    def test_windows_structure(self):
        self.assertEqual(ctypes.sizeof(W.INPUT), 40)


    def test_stash(self):
        self.a.log.level = 20
        old_one = BOOTS.replace("Swift Path", "Irma").replace("+26(20-29)", "+27(20-29)")
        self.a.lists["equipped"] = [BOOTS]
        self.a.lists["loot"] = [old_one.replace("Armour: 27", "Requires: Level 15\nArmour: 27"), item("Daggers", "Magic", "Knife")]
        self.assertTrue(self.a.action({"a": "stash_all"}))
        self.assertEqual((len(self.a.lists["loot"]), len(self.a.lists["stash"])), (1, 1))
        self.assertEqual(len(n.read_list(A.F["stash"])), 1)
        while not self.a.messages.empty():
            self.a.messages.get()
        self.a.log.level = 27  # 12 levels above: no longer makes sense, and says so only once
        self.a.recheck_stash()
        self.a.recheck_stash()
        self.assertEqual(self.a.messages.qsize(), 1)
        self.assertIn("DISENCHANT", self.a.messages.get()[0])
        self.assertEqual(self.a.view()["stash"][0]["v"], "DISENCHANT")
        t = self.a.lists["stash"][0]
        self.a.action({"a": "wear", "source": "stash", "t": t})
        self.assertEqual((self.a.lists["stash"], self.a.lists["equipped"]), ([BOOTS], [t]))  # they swapped places

    def test_charm_is_not_resistance(self):
        c = n.parse_item(item("Charms", "Normal", "Sapphire Charm", "+25% to Cold Resistance"))
        self.assertEqual(n.resistances([c], [], 1)["Cold"], 0)

    def test_keys_swap(self):
        self.a.log.level = 20
        self.a.action({"a": "skill_bar", "skill": "Boneshatter", "v": "Q"})
        b = {x["skill"]: x["key_name"] for x in self.a.skill_bar()}
        self.assertEqual((b["Boneshatter"], b["Rolling Slam"]), ("Q", "Right mouse"))

    def test_supports_and_attributes(self):
        self.a.log.level = 20
        self.a.build["phases"] = [{"start": 16, "until": 100, "skills": [
            {"name": "Mace Strike", "supports": ["Concentrated Area"]}, {"name": "Rolling Slam", "supports": ["Rapid Attacks I"]},
            {"name": "Boneshatter", "supports": ["Magnified Area I"]}, {"name": "Leap Slam", "supports": ["Brink I"]}]}]
        self.a.sk["owned"] = {k: True for k in ("Mace Strike", "Rolling Slam", "Boneshatter", "Boneshatter|Magnified Area I", "Rolling Slam|Brink I", "Perfect Strike")}
        self.a.sk["attr"] = {"Int": 7}
        self.a.lists["materials"] = [item("Uncut Support Gems", "Currency", f"Uncut Support Gem (Level {i})") for i in (1, 1, 2, 5)]
        todo, waiting = self.a.skill_tasks()
        self.assertFalse([x for x in todo if "Brink" in x or "Concentrated" in x or "Frost" in x])
        self.assertEqual(sorted(x["missing"] for x in waiting), [3])  # Concentrated Area asks for 10
        self.a.action({"a": "attr", "k": "Int", "v": 12})
        todo, waiting = self.a.skill_tasks()
        self.assertEqual(waiting, [])
        self.assertTrue([x for x in todo if "Concentrated Area in Mace Strike" in x])
        self.a.log.level = 22  # now Leap Slam can take Brink I
        self.a.sk["owned"]["Leap Slam"] = True
        self.assertIn("Move Brink I from Rolling Slam to Leap Slam.", self.a.skill_tasks()[0])

    def test_gem_requirements(self):
        self.a.log.level = 23
        self.assertEqual((self.a.asks("Earthshatter", 7), self.a.asks("War Banner", 4)), ({"Str": 41}, {"Str": 13, "Dex": 13}))
        self.a.build["phases"] = [{"start": 23, "until": 100, "skills": [
            {"name": x, "supports": []} for x in ("Boneshatter", "Earthshatter", "Leap Slam")]}]
        self.a.sk.update(owned={"Boneshatter": True}, gem={"Boneshatter": 5}, attr={"Str": 40, "Int": 7})
        self.a.lists["materials"] = [item("Uncut Skill Gems", "Currency", f"Uncut Skill Gem (Level {i})") for i in (6, 7)]
        todo, waiting = self.a.skill_tasks()
        self.assertTrue([x for x in todo if "Boneshatter from 5 to 6" in x])
        self.assertFalse([x for x in todo if "Earthshatter" in x or "Leap Slam" in x or "to 7" in x])
        self.assertEqual(waiting[0]["a"], "Str")
        self.assertTrue([x for x in waiting if "Earthshatter" in x["t"] and "41 Str" in x["t"] and "Save" in x["t"]])
        self.assertIn("41 Str", self.a.usage("Uncut Skill Gem (Level 7)"))
        self.a.sk["attr"]["Str"] = 41
        todo = self.a.skill_tasks()[0]
        self.assertTrue([x for x in todo if "Create Earthshatter" in x])
        self.assertTrue([x for x in todo if "Boneshatter from 5 to 6" in x])  # the level 7 one is for the new skill
        json.dumps(self.a.view())

    def test_nothing_is_spent_on_what_is_leaving(self):
        """The build replaces Rolling Slam: with the new skills at hand, gems can't go into it."""
        f = lambda start, until, *xs: {"start": start, "until": until, "skills": [{"name": x, "supports": ["Brink I"] if x == "Rolling Slam" else []} for x in xs]}
        self.a.build["phases"] = [f(1, 15, "Boneshatter", "Rolling Slam", "Frost Bomb"), f(16, 22, "Boneshatter", "Rolling Slam", "Earthshatter", "Leap Slam"),
                                 f(23, 100, "Boneshatter", "Earthshatter", "Leap Slam")]
        self.a.sk.update(owned={"Boneshatter": True, "Rolling Slam": True}, gem={"Boneshatter": 7, "Rolling Slam": 5}, attr={"Str": 60, "Int": 7})
        self.a.lists["materials"] = [item("Uncut Skill Gems", "Currency", f"Uncut Skill Gem (Level {i})") for i in (6, 7)]
        for level in (22, 24, 100):
            self.a.log.level = level
            todo, waiting = self.a.skill_tasks()
            self.assertNotIn("Rolling Slam", str(todo), level)
            self.assertEqual(waiting, [], level)  # nor an Int node because of Frost Bomb
            self.assertEqual(todo, ["Create Earthshatter with your level 7 Uncut Skill Gem."], level)  # there's no gem for Leap Slam: it doesn't show
            self.assertNotIn("Rolling Slam", self.a.usage("Uncut Skill Gem (Level 6)") + str(self.a.view()["gems"]["priority"]))
        self.a.log.level = 18  # far from the swap it's still worth it
        self.assertIn("Level Rolling Slam from 5 to 6", str(self.a.skill_tasks()[0]))
        self.assertIn("Rolling Slam", self.a.usage("Uncut Skill Gem (Level 6)"))
        self.assertIn("Earthshatter (level 22+)", self.a.view()["gems"]["priority"])

    def test_only_asks_for_what_is_possible(self):
        """Without the gem it doesn't show; with it, it shows, and "Done" spends it."""
        one_of = lambda name, q=1: item("Stackable Currency", "Currency", name, f"Stack Size: {q}/20")
        self.a.log.level = 25
        self.a.build["phases"] = [{"start": 1, "until": 100, "skills": [{"name": "Boneshatter", "supports": ["Impact Shockwave", "Magnified Area I", "Heavy Swing"]},
                                                                  {"name": "Leap Slam", "supports": []}, {"name": "Herald of Ash", "supports": []}]}]
        self.a.mine("bonus")["a1-king"] = True  # they have Spirit
        self.a.sk.update(owned={"Boneshatter": True}, gem={"Boneshatter": 6}, attr={})
        self.a.lists["materials"] = []
        self.assertIn("Count your materials", self.a.skill_tasks()[0][0])
        self.a.lists["materials"] = [one_of("Uncut Skill Gem (Level 6)"), one_of("Exalted Orb", 3)]
        self.assertEqual(self.a.skill_tasks(), ([], []))
        self.a.lists["materials"] += [one_of("Uncut Skill Gem (Level 7)", 2), one_of("Uncut Spirit Gem (Level 5)"), one_of("Uncut Support Gem (Level 4)", 3)]
        todo = self.a.skill_tasks()[0]
        self.assertEqual(sorted(x.split(" with ")[0] for x in todo), ["Create Herald of Ash", "Create Leap Slam", "Level Boneshatter from 6 to 7", "Put Impact Shockwave in Boneshatter",
                                                                      "Put Magnified Area I in Boneshatter"])  # the third support has no slot
        self.assertFalse(self.a.action({"a": "done_it", "t": "something else"}))
        for x in todo:
            self.assertTrue(self.a.action({"a": "done_it", "t": x}), x)
        has = lambda: {m["name"]: m["total"] for m in n.count_materials(self.a.lists["materials"])}
        self.assertEqual(has(), {"Exalted Orb": 3, "Uncut Skill Gem (Level 6)": 1, "Uncut Support Gem (Level 4)": 1})
        self.assertEqual((self.a.sk["gem"]["Leap Slam"], self.a.sk["gem"]["Boneshatter"], self.a.skill_tasks()[0]), (7, 7, []))
        self.a.lists["materials"].append(one_of("Lesser Jeweller's Orb"))
        self.assertIn("Open the socket first", self.a.skill_tasks()[0][0])
        self.a.action({"a": "done_it", "t": self.a.skill_tasks()[0][0]})
        self.assertEqual(has(), {"Exalted Orb": 3, "Uncut Skill Gem (Level 6)": 1})
        self.a.action({"a": "owned", "k": "War Banner", "v": True})
        self.a.action({"a": "undo"})  # undoes "Done" and not what was ticked afterwards
        self.assertEqual((self.a.sk["owned"].get("Boneshatter|Heavy Swing"), self.a.sk["owned"]["War Banner"], self.a.sk["owned"]["Leap Slam"]), (None, True, True))

    def test_supports_add_up_requirements(self):
        self.a.log.level = 23
        self.a.build["phases"] = [{"start": 23, "until": 100, "skills": [{"name": "Boneshatter", "supports": ["Impact Shockwave", "Heavy Swing"]}]}]
        self.a.sk.update(owned={"Boneshatter": True}, gem={"Boneshatter": 1}, attr={"Str": 9})
        self.a.lists["materials"] = [item("Uncut Support Gems", "Currency", f"Uncut Support Gem (Level {i})") for i in (1, 4)]
        todo, waiting = self.a.skill_tasks()
        self.assertEqual((len([x for x in todo if x.startswith("Put")]), len([x for x in waiting if "supports" in x["t"]])), (1, 1))

    def test_where_in_the_zone(self):
        self.a.log.zone = "Clearfell"
        b = next(b for b in self.a.view()["bonus"] if b["here"])
        self.assertIn("snow", b["where"])

    def test_extra_level(self):
        self.a.lists["equipped"] = [item("Gloves", "Rare", "Talons", "+1 to Level of all Melee Skills"), BOOTS]
        self.assertEqual((self.a.extra_level("Boneshatter"), self.a.extra_level("Frost Bomb")), (1, 0))

    def test_unmet_with_new_attributes(self):
        t = item("Boots", "Rare", "Spur", "Requires: Level 16, 14 (unmet) Int")
        self.a.sk["attr"] = {"Int": 7}
        self.assertTrue(self.a.item(t)["missing_attribute"])
        self.a.sk["attr"] = {"Int": 14}
        self.assertEqual(self.a.item(t)["missing_attribute"], [])

    def test_upgrades(self):
        mace = item("Two Hand Maces", "Magic", "Serrated", "Requires: Level 16", "{ Prefix Modifier }", "60% increased Physical Damage")
        m = n.upgrades([n.parse_item(mace)], {"Orb of Augmentation": 5, "Artificer's Orb": 1, "Lesser Iron Rune": 2}, 20, {"Fire": 40, "Cold": 30, "Lightning": 40})
        self.assertEqual([p[0] for p in m[0]["steps"]], ["Orb of Augmentation", "Artificer's Orb", "Lesser Iron Rune"])
        self.assertEqual(n.upgrades([n.parse_item(mace)], {}, 20, {"Fire": 0, "Cold": 0, "Lightning": 0}), [])


def pob_xml(name="Me", nodes="1,2,3", life="{range:0.667}+(20-29) to maximum Life"):
    """Excerpt of what Path of Building 0.27.0 saves."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
<Build className="Warrior" level="23"><PlayerStat stat="Str" value="55"/><PlayerStat stat="Dex" value="45"/><PlayerStat stat="Int" value="7"/></Build>
<Import lastCharacterHash="{hashlib.sha1(name.encode()).hexdigest()}"/>
<Items activeItemSet="1">
<Item id="1">
Rarity: RARE
Old Hammer
Studded Greatclub
Unique ID: 8
Quality: 0
Sockets: S S
Rune: Lesser Iron Rune
Rune: Lesser Iron Rune
LevelReq: 16
Implicits: 2
{{enchant}}{{rune}}28% increased Physical Damage
{{enchant}}{{rune}}Bonded: 40% increased effect of Fully Broken Armour
60% increased Physical Damage
Gain 5 Mana per enemy killed
<ModRange id="1" range="0.5"/></Item>
<Item id="2">
Rarity: RARE
Swift Path
Rough Greaves
Armour: 27
LevelReq: 4
Implicits: 0
{life}
+8% to Lightning Resistance
</Item>
<Item id="3">
Rarity: MAGIC
Opaque Grand Life Flask of the Constant
Quality: 0
LevelReq: 16
Implicits: 0
43% increased Amount Recovered
</Item>
<ItemSet id="1"><Slot itemId="1" name="Weapon 1"/><Slot itemId="0" name="Weapon 2"/><Slot itemId="2" name="Boots"/><Slot itemId="3" name="Flask 1"/></ItemSet></Items>
<Skills activeSkillSet="1"><SkillSet id="1">
<Skill source="Default Attack"><Gem level="7" nameSpec="Mace Strike"/></Skill>
<Skill><Gem level="6" nameSpec="Boneshatter"/><Gem level="1" nameSpec="Impact Shockwave"/></Skill>
<Skill source="Item:1:Apron"><Gem level="3" nameSpec="Guillotine"/></Skill>
</SkillSet></Skills>
<Tree activeSpec="1"><Spec nodes="{nodes}"/></Tree>
</PathOfBuilding2>"""


class Pob(unittest.TestCase):
    def setUp(self):
        for f in (*Path(TMP).iterdir(), *Path(POB).iterdir()):
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()
        self.a.log.name, self.a.log.level, self.a.log.passives = "Me", 23, {"a": "A", "b": "B"}
        self.a.sk.update(owned={"Frost Bomb": True}, gem={}, attr={"Str": 40})

    def test_imports(self):
        (Path(POB) / "eu.xml").write_text(pob_xml(), encoding="utf-8")
        self.a.watch_pob()
        eq = {i["slot"]: i for i in self.a.equipped_items()}
        self.assertEqual((eq["Weapon"]["dps"], eq["Weapon"]["sockets"], eq["Weapon"]["rune_count"], eq["Weapon"]["level"]), (75.9, 2, 1, 16))
        self.assertEqual((eq["Boots"]["stats"]["life"], eq["Boots"]["stats"]["Lightning"], eq["Boots"]["stats"]["armour"]), (26, 8, 27))
        self.assertEqual(eq["Life Flask"]["recovers"], 372)
        self.assertEqual(self.a.sk["owned"], {"Mace Strike": True, "Boneshatter": True, "Boneshatter|Impact Shockwave": True})
        self.assertEqual((self.a.sk["gem"]["Boneshatter"], self.a.sk["attr"]["Str"]), (6, 55))
        for f in ("inventario.previous.txt", "skills.anterior.json"):  # what the import replaced can be recovered
            self.assertTrue((self.a.folder_path / f).is_file(), f)
        json.dumps(self.a.view())
        self.a.sk["attr"]["Str"] = 60  # the same file doesn't overwrite again what the player typed
        self.a.watch_pob()
        self.assertEqual(self.a.sk["attr"]["Str"], 60)

    def test_game_text_wins(self):
        game = item("Boots", "Rare", "Swift Path\nRough Greaves", "Armour: 27 (augmented)", "+26(20-29) to maximum Life", "+8(6-10)% to Lightning Resistance")
        self.a.lists["loot"] = [game, MACE]
        (Path(POB) / "eu.xml").write_text(pob_xml(), encoding="utf-8")
        self.a.watch_pob()
        self.assertIn(game, self.a.lists["equipped"])
        self.assertEqual(self.a.lists["loot"], [MACE])
        (Path(POB) / "eu.xml").write_text(pob_xml(life="+90 to maximum Life"), encoding="utf-8")
        self.a.cfg["pob"]["seen"] = 0
        self.a.watch_pob()  # the item changed: the old text no longer counts
        self.assertNotIn(game, self.a.lists["equipped"])

    def test_what_does_not_matter(self):
        self.a.lists["equipped"] = [BOOTS]
        (Path(POB) / "guia.xml").write_text(pob_xml(name="Other"), encoding="utf-8")
        (Path(POB) / "meio.xml").write_text(pob_xml()[:300], encoding="utf-8")
        self.a.watch_pob()
        self.assertEqual((self.a.lists["equipped"], self.a.sk["owned"], self.a.sk["attr"]), ([BOOTS], {"Frost Bomb": True}, {"Str": 40}))
        (Path(POB) / "meio.xml").write_text(pob_xml(nodes="1"), encoding="utf-8")  # tree not imported
        self.a.watch_pob()
        self.assertEqual((self.a.sk["attr"], len(self.a.lists["equipped"])), ({"Str": 40}, 3))
        self.assertIn("the tree", self.a.cfg["pob"]["msg"])


def ring(name, *lines):
    return item("Rings", "Rare", name, *lines)


def weapon(cls, name, damage, level=0):
    return item(cls, "Rare", name, f"Physical Damage: {damage}", "Attacks per Second: 1.20", "--------", f"Requires: Level {level}")


SHIELD = item("Shields", "Rare", "Old Wall\nTower Shield", "+90 to maximum Life", "+40% to Cold Resistance")


class ReviewItems(unittest.TestCase):
    """Advice that must never destroy or mislead: review wave 2."""
    def test_stash_keeps_jewellery_and_better_items(self):
        worn = [n.parse_item(ring("Old\nSapphire Ring", "+20 to maximum Life", "+30% to Fire Resistance"))] * 2
        stored = n.parse_item(ring("Doom\nRuby Ring", "+30 to maximum Life", "+20% to Cold Resistance"))
        res = {"Fire": 30, "Cold": 0, "Lightning": 0, "Chaos": 0}
        self.assertEqual(n.judge_stash(stored, worn, 40, res)[0], n.judge(stored, worn, 40, res)[0])

    def test_second_weapon_set_is_never_junk(self):
        build = {"weapons": {"Bows", "Spears"}, "charms": []}
        spear = [n.parse_item(weapon("Spears", "Big\nSpear", "60-90", 30))]
        bow = n.parse_item(weapon("Bows", "Plain\nBow", "10-20", 1))
        self.assertEqual(n.judge(bow, spear, 40, build=build)[0], "MAYBE")
        self.assertEqual(n.judge_stash(bow, spear, 40, build=build)[0], "MAYBE")

    def test_two_hands_and_shield(self):
        maul, shield = weapon("Two Hand Maces", "Big\nMaul", "60-90"), SHIELD
        one = weapon("One Hand Maces", "Small\nMace", "30-40")
        two_handed = {"weapons": {"Two Hand Maces"}, "charms": []}
        self.assertEqual(n.equip([one, shield], maul, build=two_handed)[0], [maul])
        self.assertEqual(n.equip([maul], shield, build=two_handed)[0], [shield])
        both = {"weapons": {"Two Hand Maces"}, "shields": {"Shields"}, "charms": []}  # the build uses both
        self.assertEqual(n.equip([shield], maul, build=both)[0], [shield, maul])
        v, r = n.judge(n.parse_item(shield.replace("Old Wall", "New Wall")), [n.parse_item(maul)], 40, build={"weapons": set(), "charms": []})
        self.assertNotEqual(v, "EQUIP")
        v, r = n.judge(n.parse_item(maul), [n.parse_item(one), n.parse_item(shield)], 40, build={"weapons": {"Two Hand Maces", "One Hand Maces"}, "charms": []})
        self.assertEqual(v, "MAYBE")
        self.assertIn("Old Wall", " ".join(r))

    def test_spell_weapon_is_not_swapped_for_dps(self):
        wand = [n.parse_item(item("Wands", "Rare", "Spell\nWand", "+3 to Level of all Spell Skills"))]
        club = n.parse_item(item("One Hand Maces", "Normal", "Wooden Club", "Physical Damage: 6-10", "Attacks per Second: 1.45"))
        self.assertEqual(n.judge(club, wand, 10, build={"weapons": set(), "charms": []})[0], "KEEP")

    def test_corrupted_and_socket_limits(self):
        chest = item("Body Armours", "Rare", "Bad\nPlate", "Armour: 100", "--------", "Requires: Level 30", "--------", "Corrupted")
        mats = {"Artificer's Orb": 3, "Orb of Augmentation": 1}
        res = {"Fire": 0, "Cold": 0, "Lightning": 0}
        self.assertEqual(n.upgrades([n.parse_item(chest)], mats, 32, res), [])
        mace = n.parse_item(weapon("One Hand Maces", "Small\nMace", "30-40", 30))
        got = n.upgrades([mace], {"Artificer's Orb": 3}, 32, res)
        self.assertEqual(len(got[0]["steps"]), 1)
        two = item("One Hand Maces", "Normal", "Exceptional Mace", "Physical Damage: 3-4", "Attacks per Second: 1.20", "--------", "Sockets: S S")
        self.assertEqual(n.discard(n.parse_item(two))[0], "CHECK PRICE")

    def test_random_items_keep_the_safety_rules(self):
        rnd = random.Random(1)
        classes = ["Rings", "Boots", "Helmets", "Two Hand Maces", "One Hand Maces", "Shields", "Amulets"]

        def one(i):
            cls = rnd.choice(classes)
            lines = [f"+{rnd.randint(5, 90)} to maximum Life", f"+{rnd.randint(5, 40)}% to {rnd.choice(['Fire', 'Cold', 'Lightning'])} Resistance"]
            if cls.endswith("Maces"):
                lines += [f"Physical Damage: {rnd.randint(5, 40)}-{rnd.randint(41, 90)}", "Attacks per Second: 1.20"]
            return n.parse_item(item(cls, rnd.choice(["Normal", "Magic", "Rare"]), f"Item {i}\nBase", *lines, "--------", f"Requires: Level {rnd.randint(1, 40)}"))
        for i in range(600):
            worn, x, level = [one(-k) for k in range(rnd.randint(1, 4))], one(i), rnd.randint(1, 60)
            loot, stored = n.judge(x, worn, level)[0], n.judge_stash(x, worn, level)[0]
            if stored in n.JUNK and loot not in n.JUNK:  # only age may demote, never jewellery nor something worth more points
                same = [e for e in worn if e["slot"] == x["slot"]]
                self.assertNotIn(x["slot"], ("Ring", "Amulet", "Belt"))
                self.assertGreaterEqual(level - x["level"], 12)
                self.assertTrue(same and not n.clearly_better(x, n.swapped(same)), x["text"])
            if x["slot"] == "Shield" and any(e["char_class"] in n.TWO_HANDED for e in worn):
                self.assertNotEqual(loot, "EQUIP")


class ReviewData(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def test_endgame_town_and_hideout_count_as_town(self):
        log = n.Log("x")
        for area, town in (("G_Endgame_Town", True), ("GuildHideout__", True), ("G1_town", True), ("MapHideoutX", False), ("G1_1", False)):
            log.line(f'2026/12/22 14:35:07 1 a [INFO Client 1] Generating level 65 area "{area}" with seed 1')
            self.assertEqual(log.in_town(), town, area)

    def test_every_boss_has_tips_in_english(self):
        n.use_language(None)
        self.addCleanup(n.use_language, None)
        d = n.merge_data((A.HERE / "data.json").read_text(encoding="utf-8"), {"name": "", "link": "", "phases": [], "asc": "x"}, ({}, {}), [])
        self.assertEqual([b["name"] for b in d["bosses"] if b["name"] not in d["boss_tips"]], [])

    def test_bad_advice_file_does_not_stop_the_app(self):
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice/broken.json").write_text("{,}", encoding="utf-8")
        (Path(TMP) / "advice/no_builds.json").write_text("{}", encoding="utf-8")
        (Path(TMP) / "advice/bom.json").write_text('{"builds": []}', encoding="utf-8-sig")
        a = A.App()
        self.assertEqual(a.build["name"], "Titan")
        self.assertIn("broken.json", a.view()["build_error"])


class ReviewFailures(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()

    def test_interrupted_character_switch_keeps_both_apart(self):
        self.a.cfg["main_char"] = "Alice"
        other = A.DATA_DIR / "character-Bob"  # resolved: the temporary folder may have a short name (RUNNER~1)
        other.mkdir()
        (other / "loot.txt").write_text("x\n=====\n", encoding="utf-8")
        before, real = self.a.folder_path, n.read_list
        with mock.patch.object(n, "read_list", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.a.open_data("Bob")
        self.assertEqual((self.a.folder_path, A.F["equipped"].parent), (before, before))
        self.a.open_data("Bob")
        self.assertEqual(self.a.folder_path, other)

    def test_state_file_that_cannot_be_written_does_not_stop_anything(self):
        with mock.patch.object(n, "save", side_effect=PermissionError):
            self.a.summary()

    def test_spirit_skill_waits_for_spirit(self):
        self.a.build["phases"] = [{"start": 1, "until": 100, "skills": [{"name": "Herald of Ash", "supports": []}]}]
        self.a.sk.update(owned={"Boneshatter": True})
        self.a.lists["materials"] = [item("Uncut Spirit Gems", "Currency", "Uncut Spirit Gem (Level 5)")]
        self.a.log.level = 25
        todo = self.a.skill_tasks()[0]
        self.assertIn("I don't see you having any Spirit yet", todo[0])
        self.assertNotIn(todo[0], self.a.how)  # no "Done" button for something that wasn't made
        self.a.mine("bonus")["a1-king"] = True
        self.assertTrue(self.a.skill_tasks()[0][0].startswith("Create Herald of Ash"))

    def test_done_on_an_upgrade_spends_what_was_shown(self):
        orb = item("Stackable Currency", "Currency", "Orb of Transmutation", "Stack Size: 2/40")
        self.a.lists["equipped"] = [item("Boots", "Normal", "Rough Greaves", "Armour: 20")]
        self.a.lists["materials"] = [orb]
        key = next(m["slot"] + "|" + m["name"] for m in self.a.view()["upgrades"])
        self.assertTrue(self.a.action({"a": "upgraded_it", "t": key}))
        self.assertIn("Stack Size: 1/", self.a.lists["materials"][0])
        self.assertFalse(self.a.action({"a": "upgraded_it", "t": "Gloves|nothing"}))

    def test_two_handed_weapon_takes_the_shield_to_the_stash(self):
        mace = weapon("One Hand Maces", "Small\nMace", "30-40")
        self.a.lists["equipped"] = [mace, SHIELD]
        self.a.lists["loot"] = [weapon("Two Hand Maces", "Big\nMaul", "60-90")]
        self.assertTrue(self.a.action({"a": "wear", "t": self.a.lists["loot"][0]}))
        self.assertEqual(len(self.a.lists["equipped"]), 1)
        self.assertIn(SHIELD, self.a.lists["loot"] + self.a.lists["stash"])  # sorted, never lost

    def test_log_found_later_is_read_quietly(self):
        f = Path(TMP) / "Later.txt"
        f.write_text("".join(f"2026/12/22 14:35:07 1 a [INFO Client 1] {l}\n" for l in
                             ("Async connecting to a.login.com", ": Bob (Titan) is now level 33")), encoding="utf-8")
        while not self.a.messages.empty():
            self.a.messages.get()
        self.a.open_log(f)
        self.assertEqual((self.a.log.level, self.a.cfg["log"], self.a.messages.empty()), (33, str(f), True))


def rings(count_n, *mods):
    return item("Rings", "Rare", f"Ring {count_n}\nIron Ring", *mods)


def boots(name, rarity="Normal", *mods):
    return item("Boots", rarity, name + ("\nRough Greaves" if rarity != "Normal" else ""), "Armour: 20", *mods)


def fresh():
    for f in Path(TMP).iterdir():
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    a = A.App()
    a.switch_mode("loot")  # a first run starts by recording what is worn
    return a


def orbs(name, q):
    return item("Stackable Currency", "Currency", name, f"Stack Size: {q}/40")


class ReviewFlows(unittest.TestCase):
    def setUp(self):
        self.a = fresh()

    def queued(self):
        out = []
        while not self.a.messages.empty():
            out.append(self.a.messages.get())
        return out

    def test_out_of_date_attribute_does_not_stop_anything(self):
        self.a.sk["attr"] = {"Int": 7}
        self.a.lists["equipped"] = [item("Amulets", "Rare", "Old\nGold Amulet", "+12 to Intelligence")]
        self.a.receive(item("Amulets", "Rare", "New\nGold Amulet", "+90 to maximum Life"))
        self.assertEqual(len(self.a.lists["loot"]), 1)
        self.assertTrue(self.a.view()["loot"])

    def test_done_upgrade_leaves_the_screen_until_the_piece_is_copied_again(self):
        self.a.lists["equipped"] = [boots("Rough Greaves")]
        self.a.lists["materials"] = [orbs("Orb of Transmutation", 3)]
        m = self.a.view()["upgrades"][0]
        self.assertTrue(self.a.action({"a": "upgraded_it", "t": m["slot"] + "|" + m["name"]}))
        v = self.a.view()
        self.assertEqual((v["upgrades"], v["copy_again"]), ([], ["Rough Greaves"]))
        self.assertFalse(self.a.action({"a": "upgraded_it", "t": m["slot"] + "|" + m["name"]}))  # a second click spends nothing
        self.assertIn("Stack Size: 2/", self.a.lists["materials"][0])
        self.a.action({"a": "undo"})
        self.assertEqual((len(self.a.view()["upgrades"]), self.a.view()["copy_again"]), (1, []))

    def test_item_the_character_cannot_use_keeps_its_name(self):
        t = "Item Class: Boots\nRarity: Rare\nYou cannot use this item. Its stats will be ignored\n--------\nSwift Path\nRough Greaves\n--------\nArmour: 20"
        self.assertEqual((n.parse_item(t)["name"], n.parse_item(t)["base"]), ("Swift Path", "Rough Greaves"))

    def test_stack_with_any_thousands_separator(self):
        for sep in ("\u202f", " ", "'", ".", ","):
            left = n.spend([orbs("Regal Orb", f"2{sep}448")], "Regal Orb")
            self.assertEqual(n.parse_item(left[0])["stack"], 2447, repr(sep))

    def test_half_an_emoji_in_a_build_still_reaches_the_window(self):
        f = Path(TMP) / "emoji.build"
        f.write_text(json.dumps(TITAN | {"name": "Titan \ud83d"}), encoding="utf-8")
        json.dumps(n.read_build(f, self.a.gems, self.a.nodes, self.a.bases)["name"], ensure_ascii=False).encode("utf-8")

    def test_wrong_types_in_files_do_not_stop_the_start(self):
        (Path(TMP) / "skills.json").write_text('{"atr": {"Str": "50"}, "gem": {"X": "5"}}', encoding="utf-8")
        (Path(TMP) / "config.json").write_text('{"pob": {}, "personagens": {"Bob": 5}, "modo": "loja"}', encoding="utf-8-sig")
        a = A.App()
        a.view()
        self.assertEqual((a.sk["attr"], a.cfg["characters"].get("Bob"), a.cfg["mode"]), ({}, None, "loot"))
        self.assertFalse(list(Path(TMP).glob("*.broken*")))  # a BOM is not damage

    def test_broken_advice_is_named_and_the_build_still_loads(self):
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice" / "mine.json").write_text('{"builds": [1]}', encoding="utf-8")
        a = A.App()
        self.assertIn("mine.json", a.view()["build_error"])
        self.assertTrue(a.build["steps"] or a.build["phases"])

    def test_record_mode_ends_outside_town_and_on_restart(self):
        self.a.lists["equipped"] = [boots("Rough Greaves")]
        self.a.save_list("equipped")
        self.a.lists["shop"] = [boots("Old Offer")]
        self.a.switch_mode("equipped")
        self.a.log.zone = "Clearfell"
        self.a.news(["zone"])  # back through a portal: not a "new" zone
        self.assertEqual((self.a.cfg["mode"], self.a.lists["shop"]), ("loot", []))
        self.a.switch_mode("equipped")
        self.assertEqual(A.App().cfg["mode"], "loot")

    def test_undo_names_the_action_and_covers_the_ticks(self):
        act = self.a.view()["bonus"][0]["act"]
        self.assertEqual(self.a.view()["undo"], "")
        self.a.action({"a": "act_bonus", "act": act})
        self.assertEqual(self.a.view()["undo"], "ticked bonuses")
        self.a.action({"a": "undo"})
        self.assertFalse(any(self.a.mine("bonus").values()))
        ids = [p["id"] for p in self.a.passive_tree()["steps"] if not p["asc"]]
        self.a.action({"a": "passives_up_to", "id": ids[-1]})
        self.a.action({"a": "undo"})
        self.assertFalse(any(self.a.mine("passives").values()))

    def test_each_button_changes_only_what_it_says(self):
        ring = [rings(i, "+10 to maximum Life") for i in range(4)]
        orb, regal = orbs("Orb of Transmutation", 2), orbs("Regal Orb", 1)
        start = {"equipped": [ring[0]], "loot": [ring[1], ring[2]], "stash": [ring[3]], "shop": [], "materials": [orb, orb, regal]}
        for action, expected in (
                ({"a": "remove", "item_list": "loot", "t": ring[2]}, {"loot": [ring[1]]}),
                ({"a": "clear_loot"}, {"loot": []}),
                ({"a": "remove_material", "name": "Orb of Transmutation"}, {"materials": [orb, regal]}),
                ({"a": "only_last", "name": "Orb of Transmutation"}, {"materials": [regal, orb]}),
                ({"a": "use_one", "name": "Regal Orb"}, {"materials": [orb, orb]}),
                ({"a": "stash", "t": ring[1]}, {"loot": [ring[2]], "stash": [ring[3], ring[1]]})):
            self.a.lists = {k: list(v) for k, v in start.items()}
            self.assertTrue(self.a.action(action), action)
            self.assertEqual(self.a.lists, start | expected, action)
            for k, v in expected.items():
                self.assertEqual(n.read_list(A.F[k]), self.a.lists[k], action)
            self.a.action({"a": "undo"})
            self.assertEqual(self.a.lists, start, action)

    def test_window_views_never_say_to_destroy_what_is_protected(self):
        """Random rounds through what the window really shows; "Sorted out" takes off exactly the lines it counts."""
        r = random.Random(3)
        pool = [rings(1, "+10 to maximum Life"), rings(2, "+90 to maximum Life"), boots("Rough Greaves"), boots("B", "Rare", "+80 to maximum Life"),
                item("Boots", "Unique", "U\nRough Greaves", "Armour: 5"), item("Boots", "Rare", "Q\nRough Greaves", "Unidentified"),
                item("Charms", "Magic", "Charm", "Used when you are hit"), item("Tinctures", "Rare", "T\nStrange Tincture"),
                item("Boots", "Normal", "Old Greaves", "Armour: 1"), weapon("Two Hand Maces", "Big\nMaul", "60-90"), SHIELD]
        for _ in range(60):
            self.a.log.level = r.randint(1, 80)
            self.a.sk["attr"] = {k: r.randint(1, 300) for k in ("Str", "Dex", "Int") if r.random() < .5}
            self.a.lists.update(equipped=r.sample(pool, 3), loot=r.sample(pool, 4), stash=r.sample(pool, 3))
            v = self.a.view()
            for x in v["loot"] + v["stash"]:
                if x["v"] in n.JUNK:
                    self.assertFalse(x["rarity"] == "Unique" or x["base"] in ("Charms", "Tinctures") or x["name"] in ("Q", "Charm"), x)
            for line in v["in_town"]:
                if line[2]:
                    before = len(self.a.lists["loot"] + self.a.lists["stash"])
                    listed = sum(x["v"] == line[2] for x in self.a.view()["loot"] + self.a.view()["stash"])
                    self.a.action({"a": "handled", "v": line[2]})
                    self.assertEqual(before - len(self.a.lists["loot"] + self.a.lists["stash"]), listed, line)


class ReviewSaving(unittest.TestCase):
    def setUp(self):
        self.a = fresh()

    def test_interrupted_save_keeps_the_old_content(self):
        f = Path(TMP) / "x.txt"
        n.save(f, "old")
        told, real = [], n.on_save_failure
        n.on_save_failure = told.append
        try:
            with mock.patch.object(os, "fsync", side_effect=OSError), mock.patch.object(time, "sleep"):
                with self.assertRaises(OSError):
                    n.save(f, "new")
        finally:
            n.on_save_failure = real
        self.assertEqual((f.read_text(encoding="utf-8"), told), ("old", [f]))

    def test_interrupted_move_duplicates_and_never_loses(self):
        for action in ("stash", "wear"):
            t = rings(action, "+10 to maximum Life")
            self.a.lists["loot"] = [t]
            self.a.save_list("loot")
            real, calls = self.a.save_list, []

            def second_fails(k):
                calls.append(k)
                if len(calls) == 2:
                    raise OSError
                real(k)
            self.a.save_list = second_fails
            try:
                with self.assertRaises(OSError):
                    self.a.action({"a": action, "t": t})
            finally:
                self.a.save_list = real
            self.assertTrue(any(t in n.read_list(A.F[k]) for k in ("loot", "stash", "equipped")), action)

    def test_everything_survives_a_restart_and_switching_keeps_the_loot(self):
        worn, kept, left = rings(1), rings(2), rings(3)
        for t in (worn, kept, left):
            self.a.receive(t)
        self.a.action({"a": "wear", "t": worn})
        self.a.action({"a": "stash", "t": kept})
        again = A.App()
        self.assertEqual((again.lists["equipped"], again.lists["stash"]), ([worn], [kept]))
        self.assertEqual(n.read_list(Path(TMP) / "loot.previous.txt"), [left])  # loot starts empty and a copy stays
        again.receive(left)
        again.cfg["main_char"] = again.owner
        again.open_data("Other")
        again.open_data(again.cfg["main_char"])
        self.assertEqual(again.lists["loot"], [left])

    def test_broken_state_file_is_set_aside_and_daily_copy_is_complete(self):
        (Path(TMP) / "skills.json").write_text("{broken", encoding="utf-8")
        other = Path(TMP) / "character-Bob"
        other.mkdir()
        for d in (Path(TMP), other):
            for f in ("equipped.txt", "stash.txt", "materials.txt"):
                (d / f).write_text("x\n=====\n", encoding="utf-8")
        shutil.rmtree(Path(TMP) / "backups", ignore_errors=True)
        A.App()
        self.assertEqual((Path(TMP) / "skills.broken.json").read_text(encoding="utf-8"), "{broken")
        copy = next((Path(TMP) / "backups").iterdir())
        for f in ("equipped.txt", "stash.txt", "materials.txt", "character-Bob/equipped.txt", "character-Bob/stash.txt"):
            self.assertTrue((copy / f).is_file(), f)


class ReviewRules(unittest.TestCase):
    """Each rule that stops an item from being destroyed."""

    def setUp(self):
        self.a = fresh()

    def verdict(self, t, **k):
        return n.judge(n.parse_item(t) | {"text": t}, [n.parse_item(x) | {"text": x} for x in k.pop("worn", [])], **k)[0]

    def test_unknown_types_and_charms_are_never_junk(self):
        self.assertEqual(self.verdict(item("Tinctures", "Rare", "T\nStrange Tincture")), "KEEP")
        self.assertEqual(self.verdict(item("Charms", "Magic", "Charm")), "KEEP")

    def test_rare_without_tiers_and_corrupted_with_an_extra_mod_are_priced_first(self):
        worn = [rings(1, "+90 to maximum Life"), rings(2, "+90 to maximum Life")]
        plain = rings(3, "+5 to maximum Life", "--------", "Item Level: 70")
        corrupted = rings(4, "+5% to Cold Resistance (enchant)", "--------", "+5 to maximum Life", "--------", "Corrupted")
        for t in (plain, corrupted):
            self.assertNotIn(self.verdict(t, worn=worn, level=80), n.JUNK)

    def test_stash_keeps_old_movement_boots_and_spirit_pieces(self):
        worn = [n.parse_item(boots("W", "Rare", "+90 to maximum Life")) | {"text": "w"}]
        for mod in ("10% increased Movement Speed", "+30 to Spirit"):
            t = boots("S", "Rare", mod)
            self.assertNotIn(n.judge_stash(n.parse_item(t) | {"text": t}, worn, level=60)[0], n.JUNK, mod)

    def test_unique_is_only_cheap_at_one_exalted(self):
        i = n.parse_item(item("Boots", "Unique", "Cheap Boots\nRough Greaves")) | {"text": "u"}
        for price, may_drop in ((1, True), (2, False)):
            self.a.prices = {"divine": 300, "fetched_at": time.time(), "items": {"Cheap Boots": price}}
            reasons = " ".join(self.a.with_price(i, *n.discard(i))[1])
            self.assertEqual("you can get rid of it" in reasons, may_drop, price)

    def test_price_list_refuses_other_money_and_picks_the_softcore_league(self):
        leagues = [{"Value": "HC New", "IsCurrent": True, "DivinePrice": 100}, {"Value": "New", "IsCurrent": True, "DivinePrice": 200}]
        items = [{"Name": "", "Text": "Regal Orb", "CurrentPrice": 2}]
        with mock.patch.object(network, "fetch", side_effect=[json.dumps(leagues), json.dumps(items)]), mock.patch.object(n, "save"):
            self.assertEqual(network.fetch_prices()["league"], "New")
        with mock.patch.object(network, "fetch", side_effect=[json.dumps([leagues[1] | {"BaseCurrencyApiId": "divine"}])]):
            with self.assertRaises(ValueError):
                network.fetch_prices()

    def test_build_without_weapons_keeps_shields_and_old_gear_gets_no_materials(self):
        self.assertTrue(n.fits_shield("Shields", set(), {}))
        old = n.parse_item(boots("Old", "Rare", "+5 to maximum Life")) | {"level": 1}
        self.assertEqual(n.upgrades([old], {"Artificer's Orb": 3, "Iron Rune": 3}, 50, {"Fire": 0}), [])


class ReviewOneClick(unittest.TestCase):
    def test_copy_shortcut_is_exactly_one_ctrl_alt_c(self):
        sent = []
        with mock.patch.object(W, "key_name", lambda scan, release=False: sent.append((scan, release))), mock.patch.object(W.time, "sleep"):
            W.copy_item()
        self.assertEqual(sent, [(0x1D, False), (0x38, False), (0x2E, False), (0x2E, True), (0x38, True), (0x1D, True)])
        sent.clear()

        def fails(scan, release=False):
            if (scan, release) == (0x38, False):
                raise OSError
            sent.append((scan, release))
        with mock.patch.object(W, "key_name", fails), mock.patch.object(W.time, "sleep"), self.assertRaises(OSError):
            W.copy_item()
        self.assertEqual({s for s, up in sent if up}, {0x1D, 0x38, 0x2E})  # nothing stays held

    def test_a_key_counts_only_while_it_is_down(self):
        for state, down in ((-32767, True), (1, False), (0, False)):  # 1 = pressed some time since the last look
            with mock.patch.object(W, "u32") as u:
                u.GetAsyncKeyState.return_value = state
                self.assertEqual(W.is_pressed(5), down, state)

    def test_every_modifier_blocks_sending(self):
        for key in (0x10, 0x11, 0x12):
            with mock.patch.object(W, "is_pressed", lambda vk: vk == key):
                self.assertTrue(W.modifiers_held())

    def test_only_the_button_loop_can_send(self):
        forbidden = {"copy_item", "key_name", "SendInput", "keybd_event", "mouse_event", "PostMessageW", "PostMessageA", "SendMessageW", "SendMessageA"}
        used = []
        for f in sorted(A.HERE.glob("*.py")):
            if f.name == "windows.py":
                continue
            tree = ast.parse(f.read_text(encoding="utf-8"))
            imported = {x.name for x in ast.walk(tree) if isinstance(x, ast.alias)}
            inside = {id(x): fn.name for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) for x in ast.walk(fn)}
            for x in ast.walk(tree):
                # a local variable that happens to be called "tecla" is not the function
                name = x.id if isinstance(x, ast.Name) and x.id in imported else x.attr if isinstance(x, ast.Attribute) else None
                if name in forbidden:
                    used.append((f.name, inside.get(id(x)), name))
                if isinstance(x, ast.alias) and x.name in forbidden and x.asname:
                    used.append((f.name, "renamed", x.name))
        self.assertEqual(used, [("app.py", "key_loop", "copy_item")])

    def test_main_starts_at_most_one_button_loop(self):
        def run(args, alone=True):
            started = []
            app = mock.MagicMock()
            thread = lambda target, daemon=None, args=(): types.SimpleNamespace(start=lambda: started.append(target))
            with mock.patch.object(A.sys, "argv", ["app.py", *args]), mock.patch.object(A, "fetch", return_value=None), \
                    mock.patch.object(A, "make_server", return_value=mock.MagicMock()), mock.patch.object(A, "App", return_value=app), \
                    mock.patch.object(A, "only_me", return_value=alone), mock.patch.object(A.threading, "Thread", thread), \
                    mock.patch.object(A, "open_window"), mock.patch.object(A, "messages"), mock.patch.object(A.u32, "MessageBoxW") as box:
                A.main()
            self.assertFalse(box.called)
            return started.count(app.key_loop)
        self.assertEqual((run([]), run(["--no-keys"]), run([], alone=False)), (1, 0, 0))
        with mock.patch.object(A.sys, "argv", ["app.py", "--nokeys"]), self.assertRaises(SystemExit):
            A.main()


class ReviewRounds(unittest.TestCase):
    """The background loops, run for one round."""

    def setUp(self):
        self.a = fresh()

    def log(self, *lines):
        with open(Path(TMP) / "Client.txt", "a", encoding="utf-8") as h:
            h.writelines(f"2026/12/22 14:35:07 1 a1 [INFO Client 1] {l}\n" for l in lines)

    def test_log_round_switches_character_before_the_news(self):
        with mock.patch.object(A, "game_in_front", return_value=None):
            self.log("Async connecting to a.login.com", ": Alice (Titan) is now level 20")
            self.a.log_round()
            self.a.receive(rings("alice"))
            self.log("Async connecting to a.login.com", ": Bob (Titan) is now level 5")
            self.a.log_round()
        self.assertEqual((self.a.owner, self.a.lists["loot"]), ("Bob", []))
        self.log("[SCENE] Set Source [Clearfell]")
        with mock.patch.object(A, "game_in_front", return_value=None):
            self.a.log_round()

    def test_restarted_log_is_read_from_the_start(self):
        self.log("Async connecting to a.login.com", ": Alice (Titan) is now level 20", ": Alice (Titan) is now level 21")
        self.a.log.read()
        (Path(TMP) / "Client.txt").write_text("2026/12/22 14:35:07 1 a1 [INFO Client 1] : Alice (Titan) is now level 22\n", encoding="utf-8")
        self.a.log.read()
        self.assertEqual(self.a.log.level, 22)

    def test_overlay_shows_queued_messages_and_lets_clicks_through(self):
        import overlay
        tk, win, shown = mock.MagicMock(), mock.MagicMock(), []
        self.a.quit_app, self.a.no_clients_since = False, None
        self.a.notify("Hello", ["line"])
        with mock.patch.dict(sys.modules, {"tkinter": tk}), mock.patch.object(overlay, "u32", win), \
                mock.patch.object(overlay, "area", return_value=(0, 0, 1280, 720)), \
                mock.patch.object(overlay, "paint", lambda *x, **k: shown.append(x[2])):
            win.GetWindowLongW.return_value = 0
            j = tk.Toplevel.return_value
            j.winfo_reqwidth.return_value = j.winfo_reqheight.return_value = 100
            overlay.messages(self.a)
        self.assertIn("Hello", shown)
        style = win.SetWindowLongW.call_args[0][2]
        self.assertEqual(style & (0x20 | 0x08000000), 0x20 | 0x08000000)  # click-through, never takes focus

    def test_overlay_text_stays_readable_and_on_screen(self):
        import overlay
        self.assertEqual((overlay.scale(720), overlay.scale(2160)), (.85, 2))
        for place in ("left", "right", "top", "bottom"):
            x, y = overlay.spot(place, False, (0, 0, 1280, 720), 300, 200)
            self.assertTrue(0 <= x <= 980 and 0 <= y <= 520, place)


class ReviewGameData(unittest.TestCase):
    def test_tree_and_base_readers_on_a_small_sample(self):
        lua = 'itemBases["Test Maul"] = {\n\tname = "Test Maul",\n\ttype = "Two Hand Mace",\n\tweapon = { PhysicalMin = 10, PhysicalMax = 20, AttackRateBase = 1.1, },\n\treq = { level = 5, str = 11, },\n}\n'
        source = types.SimpleNamespace(list_files=lambda folder: ["mace.lua"], read=lambda f: lua)
        self.assertEqual(U.bases(source)["Test Maul"], ["Two Hand Maces", 10.0, 20.0, 1.1, [5, 11, 0, 0]])
        tree = {"classes": [{"name": "Warrior", "ascendancies": [{"internalId": "Warrior1", "name": "Titan"}]}],
                "constants": {"orbitAnglesByOrbit": [[0]], "orbitRadii": [0]}, "groups": [{"x": 1, "y": 2}],
                "nodes": {"1": {"stringId": "a", "name": "Start", "classesStart": ["Warrior"], "connections": [{"id": 2}], "group": 1, "orbit": 0, "orbitIndex": 0},
                          "2": {"stringId": "b", "name": "Big", "isNotable": True, "stats": ["one\ntwo"], "group": 1, "orbit": 0, "orbitIndex": 0}}}
        self.assertEqual((U.links(tree)["a"], U.links(tree)["*Titan"], U.nodes(tree)["asc:Warrior1"]), (["b"], ["a"], "Titan"))
        self.assertEqual(U.positions(tree)["b"], [1, 2, 1, ["one two"]])

    def test_half_of_the_data_is_rejected(self):
        real = {k: json.loads((A.HERE / "game" / f"{U.FILES[k]}.json").read_text(encoding="utf-8")) for k in ("gems", "nodes", "links", "bases", "positions")}
        half = dict(list(real["nodes"].items())[::2])
        with mock.patch.object(U, "passive_tree", return_value={}), mock.patch.object(U, "gems", return_value=real["gems"]), mock.patch.object(U, "nodes", return_value=half), \
                mock.patch.object(U, "links", return_value=real["links"]), mock.patch.object(U, "bases", return_value=real["bases"]), \
                mock.patch.object(U, "positions", return_value=real["positions"]):
            with self.assertRaises(ValueError):
                U.generate(None)


def sentences():
    """Everything the app can show that goes through translation."""
    out = set()
    for f in ("core.py", "app.py", "overlay.py"):
        for x in ast.walk(ast.parse((A.HERE / f).read_text(encoding="utf-8"))):
            if isinstance(x, ast.Call) and getattr(x.func, "id", "") == "tr" and isinstance(x.args[0], ast.Constant):
                out.add(x.args[0].value)
    h = (A.HERE / "window.html").read_text(encoding="utf-8")
    out |= {x.replace("\\'", "'") for x in re.findall(r"\bL\('((?:[^'\\]|\\.)*)'", h)}
    out |= {x.replace("\\'", "'") for chunk in re.findall(r"const (?:TABS|MODES|MESSAGE_KINDS|LEVEL_TEXTS)=\{(.*?)\};", h) for x in re.findall(r"[:\[,]'((?:[^'\\]|\\.)*)'", chunk)}
    out |= {*n.SLOT_ORDER, *n.WEAPON_NAMES.values(), *n.SHOW.values(), *n.WEIGHTS, *n.ELEM.values(), *A.COLORS, *A.MODE_NAMES.values()}

    def join_it(x):
        if isinstance(x, (dict, list)):
            for v in x.values() if isinstance(x, dict) else x:
                join_it(v)
        elif isinstance(x, str):
            out.add(x)
    for f in [A.HERE / "data.json", *(A.HERE / "advice").glob("*.json")]:
        join_it(json.loads(f.read_text(encoding="utf-8")))
    return out


SAME_IN_BOTH = {"mana", "energy shield"}
# a sentence has a lowercase word; the game's own names ("The Red Vale") don't
SENTENCE = re.compile(r"(^|\s)(?!of\b|the\b|and\b|in\b)[a-z]{2,}.*\s|\s(?!of\b|the\b|and\b|in\b)[a-z]{2,}")


def literals():
    """Every sentence written directly inside tr() or L(): all of them need a translation."""
    out = set()
    for f in A.HERE.glob("*.py"):
        for x in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(x, ast.Call) and getattr(x.func, "id", "") == "tr" and x.args and isinstance(x.args[0], ast.Constant):
                out.add(x.args[0].value)
    h = (A.HERE / "window.html").read_text(encoding="utf-8")
    return out | {x.replace("\\'", "'") for x in re.findall(r"\bL\('((?:[^'\\]|\\.)*)'", h)}


class Languages(unittest.TestCase):
    PT = re.compile(r"[ãõçáéíóúâêôà]|\b(de|da|dos|das|na|com|para|um|uma|os|teu|tua|mata|sem|que|por|ponto|Rato|Arma)\b", re.I)

    def tearDown(self):
        n.use_language(None)

    def test_the_window_compares_only_verdicts_that_exist(self):
        h = (A.HERE / "window.html").read_text(encoding="utf-8")
        used = set(re.findall(r"\.v[!=]==?'([^']+)'", h)) | {x for c in re.findall(r"\[((?:'[A-Z' ]+',?)+)\]\.includes\(\w+\.v\)", h) for x in re.findall(r"'([^']+)'", c)}
        self.assertGreater(len(used), 3)
        self.assertEqual(sorted(used - set(A.COLORS)), [])

    def test_the_window_links_only_to_known_sites(self):
        h = (A.HERE / "window.html").read_text(encoding="utf-8")
        hosts = set(re.findall(r"https?://([A-Za-z0-9._-]+)", h))
        self.assertIn("github.com", hosts)
        self.assertEqual(sorted(hosts - {"github.com", "www.w3.org", "www.pathofexile.com", "poe2scout.com", "repoe-fork.github.io", "maxroll.gg", "mobalytics.gg", "poe.ninja", "pobb.in", "poe2db.tw"}), [])

    def test_complete_language_files(self):
        all_of, ticks = sentences(), lambda x: sorted(re.findall(r"\{\w+\}", x))
        self.assertGreater(len(all_of), 500)
        for f in (A.HERE / "languages").glob("*.json"):
            t = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual([x for x in all_of if x not in t and x not in SAME_IN_BOTH and not x.startswith("http") and SENTENCE.search(x)], [], f"{f.name}: missing translation")
            self.assertEqual([x for x in literals() if x not in t and x not in SAME_IN_BOTH], [], f"{f.name}: missing")
            self.assertEqual([x for x in t if x not in all_of and x != "_name"], [], f"{f.name}: sentences that no longer exist")
            self.assertEqual([x for x, y in t.items() if x != "_name" and ticks(x) != ticks(y)], [], f"{f.name}: different braces")

    def test_everything_in_english(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        a = A.App()
        a.log.level = 23
        a.lists["equipped"], a.lists["loot"] = [MACE], [BOOTS]
        a.sk["owned"] = {"Boneshatter": True}
        a.sk["attr"] = {"Str": 10}
        key_name = a.skill_bar()[0]["key_name"]
        self.assertFalse(a.action({"a": "language", "v": "../en"}))
        self.assertTrue(a.action({"a": "language", "v": "en"}))
        v = a.view()
        self.assertEqual(a.skill_bar()[0]["key_name"], key_name)  # what is saved doesn't change with the language
        for k in ("txt", "game_keys", "skill_bar", "languages", "resist", "alerts", "slots", "loot", "colors_map", "bonus", "game", "junk", "keepable_list"):
            v.pop(k)
        found = [m for m in re.findall(r'"([^"]*)"', json.dumps(v, ensure_ascii=False)) if " " in m and self.PT.search(m)]
        self.assertEqual(found, [])
        v = a.view()
        self.assertEqual([x for x in [t for x in v["alerts"] for t in x[1:]] + v["loot"][0]["r"] + [b["gives"] + b["how"] for b in v["bonus"]] if self.PT.search(x)], [])
        self.assertIn("# Status", (Path(TMP) / "status.md").read_text(encoding="utf-8"))
        self.assertEqual(A.App().cfg["language"], "en")  # the choice is remembered


class Builds(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()
        self.a.log.level = 20

    def tearDown(self):
        self.a.action({"a": "build", "v": "titan.build"})  # item weights belong to the open build

    def test_titan_with_advice(self):
        # hand-written advice, in the player's own data folder
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice/mine.json").write_text(json.dumps({"builds": ["planner/exemplo1"], "guide": [{"title": "Fight now", "start": 1, "until": 100, "lines": ["Roll."]}]}), encoding="utf-8")
        self.a = A.App()
        self.a.log.level = 20
        b = self.a.build
        self.assertEqual((b["asc"], b["weapons"], b["attribute"], b["steps"][0]["name"], b["steps"][0]["num"]), ("Titan", {"Two Hand Maces"}, "Str", "Melee Damage", 9))
        self.assertTrue([g for g in self.a.view()["guide"] if g["title"] == "Fight now"])
        self.assertIn("Titan points", str(self.a.data["bonus"]))

    def test_another_build(self):
        self.assertFalse(self.a.action({"a": "build", "v": "../fora.build"}))
        self.assertTrue(self.a.action({"a": "build", "v": "arco.build"}))
        b = self.a.build
        self.assertEqual((b["weapons"], b["attribute"], [p["name"] for p in b["steps"]]), ({"Bows"}, "Dex", ["Melee Damage", "does_not_exist"]))
        v = lambda c: self.a.judge(item(c, "Magic", "X", "Physical Damage: 50-80", "Attacks per Second: 1.2", "Requires: Level 5"))[1]
        self.assertEqual((v("Bows"), v("Two Hand Maces")), ("EQUIP", "DISENCHANT"))
        self.a.sk.update(owned={"Lightning Arrow": True}, gem={"Lightning Arrow": 1}, attr={"Dex": 30})
        self.a.mine("bonus")["a1-king"] = True  # they have Spirit
        self.a.lists["materials"] = [item("Uncut Skill Gems", "Currency", "Uncut Skill Gem (Level 6)"), item("Uncut Spirit Gems", "Currency", "Uncut Spirit Gem (Level 4)")]
        todo, waiting = self.a.skill_tasks()
        self.assertIn("35 Dex", waiting[0]["t"])
        self.assertTrue([x for x in todo if "Create Herald of Ash" in x and "30 free Spirit" in x])
        self.assertEqual({x["skill"]: x["key_name"] for x in self.a.skill_bar()}, {"Lightning Arrow": "Left mouse", "Herald of Ash": "no key"})
        everything = json.dumps({k: v for k, v in self.a.view().items() if k != "suggestions"}, ensure_ascii=False)
        self.assertEqual([x for x in ("Titan)", "de Titan", "Boneshatter", "Earthshatter", "two-handed mace") if x in everything], [])
        self.assertEqual(A.App().build["name"], "Bow")  # the choice is remembered

    def read(self, **b):
        f = Path(tempfile.mkdtemp()) / "x.build"
        f.write_text(json.dumps({"name": "x", "skills": [], "passives": [], **b}), encoding="utf-8")
        return n.read_build(f, self.a.gems, self.a.nodes, self.a.bases)

    def test_made_up_builds(self):
        """Every class of build, from level 1 to 100: the advice never contradicts itself."""
        import simulate_builds
        simulate_builds.run_sim(self.a, 12, "trials")

    def test_one_phase_per_level(self):
        """Guides that give levels skill by skill: everything used at that level counts, not only the first line."""
        b = self.read(skills=phase(1, 100, ["SkillGemBoneshatter"]) + phase(1, 30, ["SkillGemRollingSlam"]) + phase(33, 90, ["SkillGemEarthshatter"]))
        self.assertEqual([(f["start"], f["until"], [s["name"] for s in f["skills"]]) for f in b["phases"]],
                         [(1, 30, ["Boneshatter", "Rolling Slam"]), (31, 32, ["Boneshatter"]), (33, 90, ["Boneshatter", "Earthshatter"]), (91, 100, ["Boneshatter"])])

    def test_stays_until_replaced(self):
        self.a.use_build(self.read(skills=phase(1, 15, ["SkillGemRollingSlam"]) + phase(16, 100, ["SkillGemEarthshatter"])))
        self.a.sk["owned"] = {"Rolling Slam": True}
        note_text = lambda lvl: (setattr(self.a.log, "level", lvl), [s.get("note_text", "") for f in self.a.phases() if f["current"] for s in f["skills"] if s["name"] == "Rolling Slam"])[1]
        self.assertIn("level 22", note_text(17)[0])
        self.assertIn("until you have Earthshatter", note_text(22)[0])
        self.assertEqual([b["skill"] for b in self.a.skill_bar()], ["Earthshatter"])
        self.a.sk["owned"]["Earthshatter"] = True
        self.assertEqual(note_text(22), [])

    def test_shuffled_tree(self):
        """Path of Building saves nodes unordered: the first must touch the class's start."""
        area_map = {"*start": ["ini"], "*notable": ["C"], "ini": ["a"], "a": ["ini", "b", "x"], "b": ["a", "C"], "C": ["b"], "x": ["a", "y"], "y": ["x"]}
        p = lambda s: [{"id": i, "num": 0} for i in s]
        self.assertEqual([x["id"] for x in n.order_nodes(p("yCxbaz"), area_map)], ["a", "b", "C", "x", "y", "z"])
        self.assertEqual([x["id"] for x in n.order_nodes(p("axybC"), area_map)], list("axybC"))  # an order that works is left alone

    def test_gear_by_level(self):
        weapon = lambda start, until, base: {"inventory_id": "Weapon1", "level_interval": [start, until], "additional_text": base}
        self.a.log.level = 5
        self.a.use_build(self.read(skills=phase(1, 100, ["SkillGemHeraldOfAsh"]), inventory_slots=[
            weapon(1, 20, "Leaden Greathammer"), weapon(21, 100, "<rgb(1,2,3)>{<b>{Foe Song\nWarden Bow}}"), {"inventory_id": "Flask1", "slot_x": 2, "additional_text": "Stone Charm"}]))
        self.assertEqual((self.a.build["weapons"], self.a.build["charms"]), ({"Two Hand Maces"}, ["Stone Charm"]))
        self.a.log.level = 30
        self.assertEqual(self.a.at_level()["weapons"], {"Bows"})
        v = lambda c: self.a.judge(item(c, "Rare", "X", "+30 to maximum Life"))[1]
        self.assertEqual((v("Quivers"), v("Tower Shields")), ("EQUIP", "DISENCHANT"))

    def test_weights_do_not_leak_between_builds(self):
        attack = self.read(skills=phase(1, 100, ["SkillGemBoneshatter"]))
        self.a.use_build(attack)
        before = dict(n.WEIGHTS)
        self.a.use_build(self.read(skills=phase(1, 100, ["SkillGemFrostBomb"])))
        self.assertEqual(n.WEIGHTS["physical damage"], 0)
        self.a.use_build(attack)
        self.assertEqual(n.WEIGHTS, before)

    def test_advice_without_logic(self):
        """A build's texts can't decide for it: the rules come from the file."""
        for f in (Path(A.__file__).parent / "advice").glob("*.json"):
            self.assertFalse({"adjustments", "gem_priority"} & set(json.loads(f.read_text(encoding="utf-8"))))

    def test_spoiled_file(self):
        (BUILDS / "ma.build").write_text("{", encoding="utf-8")
        try:
            self.a.action({"a": "build", "v": "ma.build"})
            self.assertIn("ma.build", self.a.view()["build_error"])
        finally:
            (BUILDS / "ma.build").unlink()

    def test_requirements_match_poe2db(self):
        lvl = self.a.data["gem_levels"]
        self.assertEqual([n.gem_needs({"asks": [100, 0, 0]}, x)["Str"] for x in lvl],
                         [4, 9, 14, 21, 28, 35, 41, 48, 57, 65, 74, 82, 92, 103, 113, 116, 126, 137, 147, 157])
        self.assertEqual(n.gem_needs({"asks": [50, 50, 0]}, 10), {"Str": 13, "Dex": 13})


class Folders(unittest.TestCase):
    def test_data_outside_the_code(self):
        """A new install starts empty, and none of its data stays next to the code."""
        here, newcomer = Path(tempfile.mkdtemp()) / "app", tempfile.mkdtemp()
        shutil.copytree(A.HERE, here, ignore=shutil.ignore_patterns("__pycache__"))  # without the pessoal/ folder of whoever runs the tests
        before = {f.name for f in here.iterdir()}
        amb = {k: v for k, v in os.environ.items() if k != "GREMLIN_DATA"} | {"LOCALAPPDATA": newcomer}
        r = subprocess.run([sys.executable, "-c", "import app; a = app.App(); a.save_cfg(); print(app.DATA_DIR); print(len(a.lists['equipped']))"],
                           cwd=here, env=amb, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split()[-1], "0")
        self.assertTrue((Path(newcomer) / "Portal Gremlin" / "config.json").exists())
        self.assertEqual({f.name for f in here.iterdir()} - before - {"__pycache__"}, set())
        (here.parent / "personal").mkdir()  # with it, that's where the data stays
        r = subprocess.run([sys.executable, "-c", "import app; print(app.DATA_DIR)"], cwd=here, env=amb, capture_output=True, text=True, timeout=30)
        self.assertEqual(Path(r.stdout.strip()), (here.parent / "personal").resolve())


class GameLog(unittest.TestCase):
    def test_log(self):
        f = Path(TMP) / "Client.txt"
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        f.write_text(P + ": Velho (Ranger) is now level 9\n" + P + "Successfully allocated passive skill id: proj1, name: X\n" +
                     P + "Async connecting to mil.login.pathofexile2.com:21270\n" + P + ": Newcomer (Warrior) is now level 2\n" + P + 'Generating level 10 area "G1_11" with seed 1\n' +
                     P + "[SCENE] Set Source [Hunting Grounds]\n" + P + ": You have received 2 Passive Skill Points.\n" +
                     P + "Successfully allocated passive skill id: melee17, name: Melee\n" + P + ": Newcomer has been sl", encoding="utf-8")
        l = n.Log(f)
        l.read()
        self.assertEqual((l.name, l.level, l.zone, l.passives, l.act_points), ("Newcomer", 2, "Hunting Grounds", {"melee17": "Melee"}, {1: 2}))
        with open(f, "a", encoding="utf-8") as h:
            h.write("ain.\n")  # the line was half written
        self.assertEqual(l.read(), ["death"])

    def lines(self, *ls):
        l = n.Log("does_not_exist")
        for x in ls:
            l.line("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + x + "\r")
        return l

    def test_chat_cannot_fool_the_log(self):
        """What someone else types in chat goes to the same file and can't affect anything."""
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        fake_ones = [": Me (Warrior) is now level 99", ": Mau (Warrior) is now level 2", 'Generating level 1 area "G9_1"', "[SCENE] Set Source [Fora]",
                  "Successfully allocated passive skill id: x, name: y", ": You have received 50 Passive Skill Points", ": Me has been slain", "Async connecting to a.login"]
        l = self.lines(": Me (Warrior) is now level 5", "[SCENE] Set Source [Clearfell]", *[c + "Mau: " + x for x in fake_ones for c in ("", "#", "@From ")],
                        *["Mau: " + P + x for x in fake_ones])
        self.assertEqual((l.name, l.level, l.zone, l.max_act, l.passives, l.act_points, l.deaths, l.logged_in), ("Me", 5, "Clearfell", 1, {}, {}, {}, False))

    def test_characters(self):
        no = "Successfully allocated passive skill id: a1, name: A"
        l = self.lines(": Me (Warrior) is now level 5", no, ": Amigo (Ranger) is now level 9")
        self.assertEqual((l.name, l.level), ("Me", 5))  # without a new login, it's someone in the party
        login = "Async connecting to mil.login.pathofexile2.com:21270"
        l = self.lines(": Me (Warrior) is now level 5", no, login, ": Other (Ranger) is now level 2")
        self.assertEqual((l.name, l.passives), ("Other", {}))
        for x in (login, ": Me (Warrior) is now level 6"):
            l.line("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + x)
        self.assertEqual((l.name, l.level, l.passives), ("Me", 6, {"a1": "A"}))  # came back, with everything as it was

    def test_bonus_from_log(self):
        d = {"bonus": [{"id": i, "act": 1, "zone": z, "points": 2} for i, z in (("a", "Um"), ("b", "Two"))] + [{"id": "c", "act": 1, "zone": "Um"}]}
        point = ": You have received 2 Passive Skill Points."
        v = lambda l: {b["id"]: (b["done"], b["failed"]) for b in n.bonus(d, l, {})}
        s = lambda z: f"[SCENE] Set Source [{z}]"
        self.assertEqual(v(self.lines(s("Um"), point, s("Two"))), {"a": (True, False), "b": (False, False), "c": (False, True)})
        self.assertEqual(v(self.lines(s("Um"), s("Two"), point, s("Town"))), {"a": (False, True), "b": (False, True), "c": (False, True)})  # if in doubt, don't tick
        self.assertEqual(v(self.lines(s("Um"), s("Two"), point, point))["a"], (True, False))
        d["bonus"][2]["after_ids"] = ["b"]  # can't be done yet: don't send them back
        self.assertEqual(v(self.lines(s("Um"), s("Two")))["c"], (False, False))


class Import(unittest.TestCase):
    def setUp(self):
        for f in (*Path(TMP).iterdir(), *DOWNLOADED.iterdir()):
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.before = {f.name for f in BUILDS.iterdir()}
        self.a = A.App()
        self.open_ones = []
        self.old_item, A.webbrowser.open = A.webbrowser.open, self.open_ones.append

    def tearDown(self):
        A.webbrowser.open = self.old_item
        for f in BUILDS.iterdir():
            if f.name not in self.before:
                f.unlink()
        self.a.action({"a": "build", "v": "titan.build"})

    def test_the_file(self):
        newcomer = json.dumps({**BOW_BUILD, "name": "New"}).encode()
        self.assertEqual(self.a.import_build("..\\..\\con.build", newcomer), "")
        self.assertEqual((self.a.build["name"], self.a.build_file), ("New", "______con.build"))
        self.assertEqual(self.a.import_build("outro.build", newcomer), "")  # the same content makes no copies
        self.assertEqual(len(list(BUILDS.iterdir())), len(self.before) + 1)
        self.assertEqual(self.a.import_build("titan.build", newcomer + b" "), "")  # doesn't overwrite
        self.assertEqual((self.a.build_file, json.loads((BUILDS / "titan.build").read_text())["name"]), ("titan (2).build", "Titan"))
        for bad in (b"", b"{", b"[]", b"null", b"{}", b"\xff\xfe", b"[" * 100_000, b" " * (n.MAX_BUILD + 1)):
            self.assertTrue(self.a.import_build("mau.build", bad))
        self.assertEqual(self.a.import_build("con.build", newcomer + b"  "), "")
        self.assertEqual(self.a.build_file, "build con.build")

    def test_link_and_downloads(self):
        for bad in ("", "javascript:alert(1)", "http://maxroll.gg/x", "https://maxroll.gg.mau.com/x", "https://mau.com/maxroll.gg", "https://a@maxroll.gg/", "file:///c:/x", 5, None):
            self.assertFalse(self.a.action({"a": "guide", "v": bad}), bad)
        (DOWNLOADED / "velha.build").write_text(json.dumps({**BOW_BUILD, "name": "Velha"}))
        os.utime(DOWNLOADED / "velha.build", (1, 1))
        self.a.watch_builds()
        self.assertTrue(self.a.action({"a": "guide", "v": "maxroll.gg/poe2/planner/exemplo1"}))
        self.assertEqual((self.open_ones, self.a.view()["watching"]), (["https://maxroll.gg/poe2/planner/exemplo1"], "maxroll"))
        self.a.watch_builds()
        self.assertEqual(self.a.build["name"], "Titan")  # what was already there doesn't count
        (DOWNLOADED / "meio.build").write_text("{")
        future = self.a.watching["since"] + 5
        os.utime(DOWNLOADED / "meio.build", (future, future))
        self.a.watch_builds()
        (DOWNLOADED / "nova.build").write_text(json.dumps({**BOW_BUILD, "name": "Newer"}))
        os.utime(DOWNLOADED / "nova.build", (future, future))
        self.a.watch_builds()
        self.assertEqual((self.a.build["name"], self.a.watching), ("Newer", None))
        self.assertTrue((DOWNLOADED / "nova.build").exists())  # copies, leaves Downloads alone

    def test_formats(self):
        """The official format accepts plain texts and a single level; a file made with bad intent can't reach the window."""
        b = {"name": "<img src=x onerror=alert(1)>", "link": "javascript:alert(1)", "passives": ["melee17", {"id": "AscendancyWarrior1Small5", "weapon_set": "<b>"}],
             "skills": [G + "SkillGemBoneshatter", {"id": G + "SkillGemRollingSlam", "level_interval": 9, "support_skills": [G + "SupportGemMartialTempo"]}]}
        self.assertTrue(self.a.import_build("x.build", json.dumps(b).encode()))
        b["passives"][1]["weapon_set"] = 7
        self.assertEqual(self.a.import_build("x.build", json.dumps(b).encode()), "")
        v = self.a.view()
        self.assertEqual((v["build"]["link"], {p["ws"] for p in v["passive_tree"]["steps"]}, v["build"]["vanished"]), ("", {0}, 0))
        self.assertEqual([(f["start"], f["until"]) for f in v["phases"]], [(1, 8), (9, 100)])

    def test_spoiled_files_do_not_stop_the_start(self):
        for f, t in (("config.json", b"null"), ("skills.json", b"[1]"), ("stash.txt", "apple".encode("latin-1")), ("game.json", b'{"dados": "9.9.9"}')):
            (Path(TMP) / f).write_bytes(t)
        (BUILDS / "zz.build").write_text(json.dumps({"passives": [{"id": 5, "weapon_set": []}], "skills": [{"level_interval": "a"}]}))
        a = A.App()  # the newest one is broken: use the next
        self.assertEqual(a.build["name"], "Titan")
        json.dumps(a.view())


class Messages(unittest.TestCase):
    def test_left_behind(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        a = A.App()
        for z in ("Clearfell", "The Grelwood", "The Red Vale"):  # the zone just left doesn't count yet
            a.log.line(f"2026/12/22 14:35:07 123 a1 [INFO Client 1] [SCENE] Set Source [{z}]")
        while not a.messages.empty():
            a.messages.get()
        a.remind()
        a.remind()  # only once
        self.assertEqual(a.messages.qsize(), 1)
        self.assertIn("Beira", str(a.messages.get()))
        self.assertIn("Clearfell", str(a.view()["home"]["says"]))
        a.action({"a": "bonus", "id": "a1-beira", "v": True})
        self.assertNotIn("Beira", str(a.view()["home"]["says"]))

    def test_fast_with_lots_of_loot(self):
        a = A.App()
        a.lists["equipped"] = [MACE, BOOTS]
        a.lists["loot"] = [BOOTS.replace("Swift Path", f"Bota {i}") for i in range(300)]
        a.view()
        t = time.perf_counter()
        a.view()
        self.assertLess(time.perf_counter() - t, .3)  # before: 1.6 s, and it stopped the capture


class UpdateDownload(unittest.TestCase):
    class Source:
        def __init__(self, v="v9.0.0"):
            self.version = v

        def list_files(self, p):
            return ["1_0"] if p == "TreeData" else ["../x.lua", "a.lua"]

        def read(self, f):
            assert ".." not in f
            return '{"nodes": {}, "classes": [], "constants": {}, "groups": []}' if f.endswith("json") else ""

    def test_versions(self):
        self.assertTrue(U.version_number("v0.28.10") > U.version_number("0.28.9"))
        self.assertEqual(U.version_number("bad"), ())

    def test_short_data_is_refused(self):
        with self.assertRaises(ValueError):
            U.generate(self.Source())


class Security(unittest.TestCase):
    """What the reviews found: one test for each."""

    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def test_one_click_one_action(self):
        """The most important rule: runs the button loop with fake Windows calls and counts the shortcuts sent."""
        class End(BaseException):
            pass

        def runs(boxes, front=True, copy_of=True, modifier=False, active=True, step_aside=False):
            boxes = ["", *boxes]  # the loop sleeps before the first read
            a = A.App()
            a.cfg["active"] = active
            vk5, vk4 = A.KEYS["Mouse 5"], A.KEYS["Mouse 4"]
            state, sent_list, read_items = {"n": 0, "seq": 1}, [], []

            def sleep_for(s):
                if s >= .01 and s != .02:
                    state["n"] += 1
                    if state["n"] < len(boxes) and "c" in boxes[state["n"]]:
                        state["seq"] += 1  # with a manual Ctrl+C it is the game that copies
                if state["n"] >= len(boxes):
                    raise End

            def copy_keys():
                sent_list.append(1)
                state["seq"] += copy_of
            saved = {k: getattr(A, k) for k in ("is_pressed", "copy_item", "game_in_front", "read_clipboard", "time", "modifiers_held")}
            version_number = A.u32.GetClipboardSequenceNumber
            A.is_pressed = lambda vk: state["n"] < len(boxes) and {vk5: "5", vk4: "4", 0x11: "c", 0x43: "c"}.get(vk, "-") in boxes[state["n"]]
            A.copy_item, A.game_in_front = copy_keys, lambda: front and not (step_aside and sent_list)
            A.read_clipboard = lambda: read_items.append(1) or GEM
            A.modifiers_held = lambda: modifier
            A.time = type("T", (), {"sleep": staticmethod(sleep_for), "time": staticmethod(lambda: state["n"] * .1 + len(read_items)), "strftime": time.strftime, "localtime": time.localtime})
            A.u32.GetClipboardSequenceNumber = lambda: state["seq"]
            try:
                with self.assertRaises(End):
                    a.key_loop()
            finally:
                A.u32.GetClipboardSequenceNumber = version_number
                for k, v in saved.items():
                    setattr(A, k, v)
            return len(sent_list), len(read_items)

        loose = [""] * 80
        self.assertEqual(runs(["5", *loose]), (1, 1))
        self.assertEqual(runs(["5"] * 60 + loose), (1, 1))  # held down
        self.assertEqual(runs((["5"] + loose) * 3), (3, 3))
        self.assertEqual(runs(["54", *loose]), (1, 1))  # both buttons at once
        self.assertEqual(runs(["4", *loose]), (0, 0))  # changing mode sends nothing
        self.assertEqual(runs(["5", *loose], front=False), (0, 0))
        self.assertEqual(runs(["5", *loose], copy_of=False), (1, 0))  # never tries again on its own
        self.assertEqual(runs(["5", *loose], modifier=True), (0, 0))
        self.assertEqual(runs(["5", *loose], active=False), (0, 0))  # buttons turned off in the options
        self.assertEqual(runs(["c", *loose], active=False), (0, 1))  # the player's own Ctrl+C: read, nothing sent
        self.assertEqual(runs(["5", *loose], step_aside=True), (1, 0))  # never reads what another window copied

    def test_no_key_of_the_game(self):
        """F8 is the game's screenshot key and F9 is /exit in price checkers: not offered, and saved ones move."""
        self.assertFalse({0x77, 0x78} & set(A.KEYS.values()))
        (Path(TMP) / "config.json").write_text(json.dumps({"hide_key": "F8", "pickup": "F8"}), encoding="utf-8")
        a = A.App()
        self.assertEqual((a.cfg["hide_key"], a.cfg["pickup"]), ("F7", "F6"))

    def test_only_one_place_sends(self):
        sources = "".join((A.HERE / f).read_text(encoding="utf-8") for f in ("app.py", "server.py", "overlay.py", "core.py"))
        self.assertEqual(len(re.findall(r"(?<![\w.])copy_item\(", sources)), 1)
        self.assertFalse(re.search(r"(?<![\w.])key_name\(|SendInput", sources))

    def test_only_path_of_exile_2(self):
        self.assertTrue(W.is_the_game(Path(r"C:\Steam\steamapps\common\Path of Exile 2\PathOfExileSteam.exe")))
        self.assertFalse(W.is_the_game(Path(r"C:\Steam\steamapps\common\Path of Exile\PathOfExileSteam.exe")))
        self.assertFalse(W.is_the_game(Path(r"C:\x\notepad.exe")))

    def test_heavy_build_does_not_freeze(self):
        a = A.App()
        many = [{"id": G + "SkillGemBoneshatter", "level_interval": [1, 100]}] * (n.MAX_SKILLS + 1)
        for bad in ({"skills": many}, {"passives": ["x"] * (n.MAX_STEPS + 1)}, {"skills": [{"id": "a", "support_skills": ["b"] * (n.MAX_SUPPORTS + 1)}]}):
            self.assertTrue(a.import_build("pesada.build", json.dumps(bad).encode()))
        t = time.perf_counter()
        self.assertEqual(n._clean("<" * 400_000)[:1], "<")
        self.assertLess(time.perf_counter() - t, 2)

    def test_badly_shaped_game_data(self):
        d = {k: json.loads((A.HERE / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in U.FILES.items() if k != "pictures"}
        for k, bad in (("positions", {"a": [1]}), ("links", [1])):
            (Path(TMP) / "game.json").write_text(json.dumps({"data": "99.0.0", **d, k: bad}), encoding="utf-8")
            self.assertNotEqual(A.App().data_version, "99.0.0")

    def test_impossible_pob_item_is_left_out(self):
        xml = pob_xml(life="=====")
        ok = n.read_pob(xml, "Me", A.App().bases)
        self.assertTrue(ok["items"])
        self.assertNotIn(n.SEP, "".join(ok["items"]))

    def test_deleted_log_keeps_progress(self):
        f, P = Path(TMP) / "Client.txt", "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        passive = "Successfully {} passive skill id: {}, name: X"
        f.write_text("first log\n" + P + ": Me (Titan) is now level 40\n" + P + passive.format("allocated", "melee17") + "\n", encoding="utf-8")
        A.App()
        f.unlink()
        a = A.App()
        self.assertEqual((a.log.name, a.log.level, list(a.log.passives)), ("Me", 40, ["melee17"]))
        f.write_text("second log\n" + P + passive.format("allocated", "proj1") + "\n" + P + ": Me (Titan) is now level 41\n", encoding="utf-8")
        for _ in range(3):  # stays right however many times it's reopened
            a = A.App()
            self.assertEqual((a.log.level, sorted(a.log.passives)), (41, ["melee17", "proj1"]))
        with open(f, "a", encoding="utf-8") as h:
            h.write(P + passive.format("unallocated", "melee17") + "\n")
        a = A.App()
        self.assertEqual(sorted(A.App().log.passives), ["proj1"])

    def test_daily_backups_and_config_restored(self):
        (Path(TMP) / "config.json").write_text(json.dumps({"main_char": "Me", "language": "pt"}), encoding="utf-8")
        n.save_list(Path(TMP) / "stash.txt", [MACE])
        for i in range(1, 10):
            (Path(TMP) / "backups" / f"2020-01-0{i}").mkdir(parents=True)
        A.App()
        copies = sorted((Path(TMP) / "backups").iterdir())
        self.assertEqual(len(copies), 7)
        self.assertEqual(n.read_list(copies[-1] / "stash.txt"), [MACE])
        (Path(TMP) / "config.json").write_text("{estragado", encoding="utf-8")
        self.assertEqual(A.App().cfg["main_char"], "Me")

    def test_failed_save_warns(self):
        a = A.App()
        while not a.messages.empty():
            a.messages.get()
        (Path(TMP) / "stuck").mkdir()
        with self.assertRaises(OSError):
            n.save(Path(TMP) / "stuck", "x")  # a folder with that name: can't be written
        self.assertIn("stuck", a.messages.get()[0])

    def test_error_log_hides_names_and_never_raises(self):
        A.log_error(f"error in {Path.home()}\\x e character-Fulano")
        t = (Path(TMP) / "errors.log").read_text(encoding="utf-8")
        self.assertNotIn(str(Path.home()), t)
        self.assertNotIn("Fulano", t)
        (Path(TMP) / "errors.log").unlink()
        (Path(TMP) / "errors.log").mkdir()
        A.log_error("must not raise")

    def test_stale_prices_give_no_advice(self):
        a = A.App()
        unique_item = item("Two Hand Maces", "Unique", "Hoghunt\nFelled Greatclub", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        a.prices = {"league": "L", "divine": 300.0, "fetched_at": time.time() - A.PRICES_MAX_AGE - 1, "items": {"Hoghunt": 1}}
        self.assertIsNone(a.price(n.parse_item(unique_item)))
        self.assertNotIn("you can get rid of it", " ".join(a.judge(unique_item)[2]))
        a.prices["fetched_at"] = time.time()
        self.assertEqual(a.price(n.parse_item(unique_item)), 1)


class Network(unittest.TestCase):
    def test_every_request_says_who_to_contact(self):
        import urllib.request
        seen, real = [], urllib.request.urlopen

        def fake(r, timeout):
            seen.append(r.get_header("User-agent"))
            raise OSError
        urllib.request.urlopen = fake
        try:
            with self.assertRaises(OSError):
                network.fetch("https://contact.example/x", 10)
        finally:
            urllib.request.urlopen = real
        self.assertEqual(seen, [U.USER_AGENT["User-Agent"]])
        self.assertIn("github.com/rafaeldsd/portal-gremlin", seen[0])

    def test_asks_to_wait(self):
        import urllib.error
        import urllib.request
        calls_made, right = [], urllib.request.urlopen

        def full(r, timeout):
            calls_made.append(1)
            raise urllib.error.HTTPError(r.full_url, 429, "x", {"Retry-After": "120"}, None)
        urllib.request.urlopen = full
        try:
            for _ in range(3):
                with self.assertRaises(OSError):
                    network.fetch("https://cheio.example/x", 10)
        finally:
            urllib.request.urlopen = right
            network._paused.clear()
        self.assertEqual(len(calls_made), 1)

    def test_cut_picture_or_odd_reply(self):
        right = network.fetch
        try:
            for bad in (lambda *a, **k: b"RIFF\x00\x10\x00\x00WEBP", lambda *a, **k: (_ for _ in ()).throw(http.client.BadStatusLine("?"))):
                network.fetch = bad
                network._failed.clear()
                self.assertIsNone(network.picture("Briskwrap"))
        finally:
            network.fetch = right
            network._failed.clear()


class UpdateData(unittest.TestCase):
    def test_renamed_field_is_refused(self):
        """Same number of gems, but none asks for attributes: their format changed."""
        d = {k: json.loads((A.HERE / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in U.FILES.items() if k != "pictures"}
        names = ("passive_tree", "gems", "nodes", "links", "bases", "positions")
        right_ones = {k: getattr(U, k) for k in names}
        try:
            U.passive_tree = lambda font_of: {}
            for k, v in (("gems", d["gems"]), ("nodes", d["nodes"]), ("links", d["links"]), ("bases", d["bases"]), ("positions", d["positions"])):
                setattr(U, k, lambda x, v=v: v)
            self.assertTrue(U.generate(None))
            U.gems = lambda x: {k: {**g, "asks": [0, 0, 0]} for k, g in d["gems"].items()}
            with self.assertRaises(ValueError):
                U.generate(None)
        finally:
            for k, v in right_ones.items():
                setattr(U, k, v)

    def test_failed_version_is_not_retried(self):
        folder_path, calls_made = Path(tempfile.mkdtemp()), []
        right_ones = U.look_for, U.generate

        def failure(font_of):
            calls_made.append(1)
            raise ValueError("formato")
        U.look_for, U.generate = lambda current: UpdateDownload.Source("v9.0.0"), failure
        try:
            with self.assertRaises(ValueError):
                U.main([str(folder_path), "0.1.0"])
            with self.assertRaises(SystemExit):
                U.main([str(folder_path), "0.1.0"])
            with self.assertRaises(ValueError):
                U.main([str(folder_path), "0.1.0", "--force"])  # the player's button always tries
        finally:
            U.look_for, U.generate = right_ones
        self.assertEqual(len(calls_made), 2)


class Window(unittest.TestCase):
    def test_every_action_and_field_the_window_uses_exists(self):
        h, py = (A.HERE / "window.html").read_text(encoding="utf-8"), (A.HERE / "app.py").read_text(encoding="utf-8")
        sent = set(re.findall(r"\ba:'(\w+)'", h))
        self.assertEqual([x for x in sent if not re.search(rf'"{x}"', py)], [])
        view = A.App().view()
        read = set(re.findall(r"(?<![\w.])S\.(\w+)", h))
        self.assertEqual([x for x in read if x not in view and x not in ("codigo", "version")], [])

    @unittest.skipUnless(shutil.which("node"), "needs Node, which GitHub's runners have")
    def test_the_script_parses(self):
        h = (A.HERE / "window.html").read_text(encoding="utf-8")
        f = Path(tempfile.mkdtemp()) / "window.js"
        f.write_text(h[h.index("<script>") + 8:h.rindex("</script>")], encoding="utf-8")
        r = subprocess.run([shutil.which("node"), "--check", str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(shutil.which("node"), "needs Node, which GitHub's runners have")
    def test_every_tab_draws_with_real_state(self):
        a, states = fresh(), {}

        def snap(name):
            for lang in ("pt", "en"):
                a.cfg["language"] = lang
                a.load_language()
                states[f"{name}-{lang}"] = json.loads(json.dumps(a.view(), ensure_ascii=False))
        snap("first")
        a.log.level, a.log.name, a.log.max_act, a.log.zone = 30, "Me", 2, "Clearfell"
        ring = rings(1, "+20 to maximum Life", "+30% to Fire Resistance")
        a.lists.update(equipped=[ring, rings(2), boots("Rough Greaves")], loot=[rings(3, "+90 to maximum Life"), boots("Knife"), boots("Q", "Rare", "Unidentified")],
                        stash=[boots("S", "Rare", "+90 to maximum Life")], shop=[weapon("Two Hand Maces", "Temple\nMaul", "32-66")],
                        materials=[orbs("Orb of Transmutation", 2), orbs("Regal Orb", 1)])
        a.taken_off = a.lists["stash"][0]
        a.sk.update(owned={"Boneshatter": True}, gem={"Boneshatter": 2}, attr={"Str": 20}, upgraded=[ring])
        a.save_undo_state("x")
        snap("full")
        a.log.char_class = "Huntress"
        a.at_level()
        snap("wrong-class")
        a.list_builds = lambda: []
        a.load_build()
        snap("no-build")
        f = Path(tempfile.mkdtemp()) / "states.json"
        tree = {"nodes": {}, "links": []}
        f.write_text(json.dumps({"states": states, "tree": tree}), encoding="utf-8")
        r = subprocess.run([shutil.which("node"), str(Path(__file__).with_name("draw_window.js")), str(A.HERE / "window.html"), str(f)],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Server(unittest.TestCase):
    def test_closed_doors(self):
        srv = A.make_server()
        srv.app = A.App()
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def asks(method_name, path, body_text=None, key_of=A.KEY, **cab):
            c = http.client.HTTPConnection("127.0.0.1", A.PORT, timeout=5)
            c.request(method_name, path, body_text, {"X-Key": key_of} | {k.replace("_", "-"): v for k, v in cab.items()})
            r = c.getresponse()
            return r.status, r.getheader("Content-Security-Policy") or "", r.read()
        try:
            # without the key (another Windows user of this PC) nothing answers, except which version is open
            for x in ("/", "/?k=wrong", "/api/state", "/api/events"):
                self.assertEqual(asks("GET", x, key_of="")[0], 403, x)
            self.assertEqual(asks("POST", "/api/action", "{}", key_of="", X_Gremlin="1")[0], 403)
            self.assertEqual(asks("GET", "/api/version", key_of="")[0], 200)
            self.assertEqual(asks("GET", "/api/state", key_of="", Cookie=f"gremlin{A.PORT}={A.KEY}")[0], 200)
            self.assertEqual(asks("GET", f"/?k={A.KEY}", key_of="")[0], 200)
            code_str, csp, page = asks("GET", "/")
            nonce = re.search(r"nonce-([\w-]+)", csp)[1]
            self.assertEqual((code_str, page.count(f'<script nonce="{nonce}">'.encode()), page.count(b"<script")), (200, 1, 1))
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertEqual(asks("GET", "/api/state")[0], 200)
            self.assertEqual(asks("GET", "/api/state", Host="mau.com")[0], 403)
            self.assertEqual(asks("GET", "/api/events", Sec_Fetch_Site="cross-site")[0], 403)
            for x in ("/../app.py", "/art/../app.py", "/art/%2e%2e/app.py", "/art/"):
                self.assertEqual(asks("GET", x)[0], 404)
            used_list = set(re.findall(r"/art/(\w+)\.webp", page.decode())) | set(re.findall(r"(?:pose|empty_state)\('(\w+)'", page.decode())) | {f"act{i}" for i in range(1, 7)}
            for x in used_list - {"act"}:
                self.assertEqual(asks("GET", f"/art/{x}.webp")[2][8:12], b"WEBP", x)
            self.assertEqual(asks("POST", "/api/action", "{}")[0], 403)  # a website can't set this header
            self.assertEqual(asks("POST", "/api/action", "[" * 50_000, X_Gremlin="1")[0], 400)
            self.assertEqual(asks("POST", "/api/action", b"", X_Gremlin="1", Content_Length="-1")[0], 413)
            self.assertEqual(asks("POST", "/api/import", '{"nome": 1}', X_Gremlin="1")[0], 400)
            # and what the window really asks for is done
            self.assertEqual(asks("GET", "/api/tree")[0], 200)
            self.assertEqual(asks("POST", "/api/action", '{"a": "mode", "v": "shop"}', X_Gremlin="1")[0], 200)
            self.assertEqual(srv.app.cfg["mode"], "shop")
            code, _, body = asks("POST", "/api/import", json.dumps({"name": "titan.build", "text": (BUILDS / "titan.build").read_text(encoding="utf-8")}), X_Gremlin="1")
            self.assertEqual((code, json.loads(body)), (200, {"error": ""}))
            c = http.client.HTTPConnection("127.0.0.1", A.PORT, timeout=5)
            c.request("GET", "/api/events", headers={"X-Key": A.KEY})
            self.assertTrue(c.getresponse().readline().startswith(b"data:"))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()


class ReviewProduct(unittest.TestCase):
    """The product and release findings."""
    setUp, says = Capture.setUp, Capture.says

    def test_first_loot_of_a_newcomer_is_not_recorded_as_worn(self):
        self.a.cfg["mode"], self.a.lists["equipped"] = "equipped", []
        self.says('Generating level 2 area "G1_2" with seed 1', "[SCENE] Set Source [Clearfell]")
        self.assertEqual(self.a.cfg["mode"], "loot")

    def test_support_gem_waits_for_the_main_skill_being_created(self):
        self.a.log.level = 3
        self.a.build["phases"] = [{"start": 1, "until": 100, "skills": [
            {"name": "Mace Strike", "supports": ["Concentrated Area"]}, {"name": "Boneshatter", "supports": ["Impact Shockwave"]}]}]
        self.a.data["level_up_order"] = ["Boneshatter"]
        self.a.sk.update(owned={"Mace Strike": True}, gem={}, attr={})
        self.a.lists["materials"] = [item("Uncut Skill Gems", "Currency", "Uncut Skill Gem (Level 1)"), item("Uncut Support Gems", "Currency", "Uncut Support Gem (Level 1)")]
        todo = " ".join(self.a.skill_tasks()[0])
        self.assertIn("Create Boneshatter", todo)
        self.assertNotIn("no Mace Strike", todo)

    def test_weapon_set_node_taken_as_a_normal_one_costs_a_point(self):
        """Seen in the game: the first Weapon Set 1 node, after some Set 2 ones, took the last point."""
        steps = [{"n": k, "id": i, "num": k, "ws": ws, "asc": False, "name": i, "start": 1, "until": 100}
                  for k, (i, ws) in enumerate((("two", 2), ("one_of", 1), ("tres", 1), ("quatro", 1)), 1)]
        self.a.steps = (steps, [])
        self.a.log.level, self.a.log.act_points = 3, {}
        self.a.log.passives = {"two": "a", "one_of": "b"}
        self.a.seen_at = (3, self.a.log.char_class)
        self.assertEqual(self.a.passive_tree()["free_points"], 0)
        # more nodes than points only happens with the two weapon sets: from then on they share
        self.a.log.passives = {"two": "a", "one_of": "b", "tres": "c"}
        self.assertEqual(self.a.passive_tree()["free_points"], 0)
        self.a.log.level, self.a.seen_at = 4, (4, self.a.log.char_class)
        self.assertEqual(self.a.passive_tree()["free_points"], 1)  # remembered

    def test_bulk_stash_button_leaves_what_is_to_be_worn(self):
        self.a.lists["loot"] = [MACE]
        with mock.patch.object(self.a, "judge", return_value=(None, "EQUIP", [])):
            self.a.action({"a": "stash_all"})
        self.assertEqual(self.a.lists["loot"], [MACE])

    def test_newer_release_is_reported(self):
        for reply, expected in ((b'{"tag_name": "v99.0.0"}', "99.0.0"), (b'{"tag_name": "v0.0.1"}', ""), (b"<html>", ""), (b"[]", "")):
            with mock.patch.object(network, "fetch", return_value=reply):
                self.assertEqual(network.new_version(), expected)
        with mock.patch.object(network, "fetch", side_effect=OSError("404")):  # no release published yet
            self.assertEqual(network.new_version(), "")

    def test_readmes_show_the_app_version(self):
        root = Path(__file__).parent.parent
        for f in ("README.md", "README.pt.md", "CHANGELOG.md"):
            self.assertIn(A.VERSION, (root / f).read_text(encoding="utf-8"), f)

    def test_opening_from_inside_the_zip_says_to_extract(self):
        for f in ("Portal Gremlin.cmd", "Create shortcut.cmd"):
            folder_path = Path(tempfile.mkdtemp())
            shutil.copy(Path(__file__).parent.parent / f, folder_path / f)
            r = subprocess.run(["cmd", "/c", str(folder_path / f)], input=b"\n", capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 1, f)
            self.assertIn(b"Extract the ZIP first", r.stdout, f)


class Migration(unittest.TestCase):
    """Data saved up to 0.9.0 had Portuguese file names and keys: nothing of it may be lost."""
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def write(self, name, data):
        f = Path(TMP) / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def test_old_data_is_carried_over(self):
        self.write("config.json", {"apanhar": "Mouse 4", "modo": "equipado", "lingua": "pt", "ajuda": "joguei", "duracao": "longa", "lugar": "direita",
                                   "principal": "Ana", "dono": "Bea", "avisos": {"mortes": False}, "pob": {"visto": 7, "msg": "x"},
                                   "personagens": {"Ana": {"bonus": {"a1-king": True}, "passivas": {"melee17": True}, "conjuntos": {"sim": True}}}})
        self.write("inventario.txt", MACE)
        self.write("materiais.txt", GEM)
        self.write("precos.json", {"liga": "L", "ligas": ["L"], "quando": time.time(), "divine": 300.0, "unicos": True, "itens": {"Hoghunt": 450}})
        self.write("skills.json", {"barra": {"Boneshatter": "Rato dir.", "Leap Slam": "sem tecla"}, "tenho": {"Boneshatter": True}, "atr": {"Str": 50}, "atr_nos": 2})
        self.write("personagem-Bea/inventario.txt", KNIFE_TEXT)
        self.write("personagem-Bea/skills.json", {"tenho": {"Leap Slam": True}})
        self.write("progress.json", {"head": "h", "base": {}, "state": {"nome": "Bea", "nivel": 12, "pontos_ato": {"1": 2}, "outras": {"Ana": {"nivel": 30}}}})
        self.write("advice/mine.json", {"builds": [], "guia": [{"titulo": "T", "de": 1, "ate": 2, "linhas": ["l"]}], "ordem_skills": ["Boneshatter"],
                                        "barra": [["Boneshatter", "Rato esq.", 1, 100]]})
        a = A.App()
        for k, v in (("pickup", "Mouse 4"), ("language", "pt"), ("help_level", "played"), ("duration", "long"), ("place", "right"), ("main_char", "Ana")):
            self.assertEqual(a.cfg[k], v, k)
        self.assertEqual((a.cfg["messages"]["deaths"], a.cfg["pob"]), (False, {"seen": 7, "msg": "x"}))
        self.assertEqual(a.cfg["characters"]["Ana"], {"bonus": {"a1-king": True}, "passives": {"melee17": True}, "weapon_sets": {"yes": True}})
        self.assertEqual((n.read_list(Path(TMP) / "equipped.txt"), n.read_list(Path(TMP) / "materials.txt")), ([MACE], [GEM]))
        self.assertEqual(n.read_list(Path(TMP) / "character-Bea/equipped.txt"), [KNIFE_TEXT])
        self.assertEqual((a.log.name, a.log.level), ("Bea", 12))
        self.assertEqual((a.prices["league"], a.prices["items"], a.prices["uniques"]), ("L", {"Hoghunt": 450}, True))
        self.assertEqual((a.sk["owned"], a.lists["equipped"]), ({"Leap Slam": True}, [KNIFE_TEXT]))
        sk = json.loads((Path(TMP) / "skills.json").read_text(encoding="utf-8"))
        self.assertEqual(sk, {"skill_bar": {"Boneshatter": "Right mouse", "Leap Slam": "no key"}, "owned": {"Boneshatter": True}, "attr": {"Str": 50}, "attr_nodes": 2})
        advice = json.loads((Path(TMP) / "advice/mine.json").read_text(encoding="utf-8"))
        self.assertEqual((advice["guide"], advice["skill_order"], advice["skill_bar"]),
                         ([{"title": "T", "start": 1, "until": 2, "lines": ["l"]}], ["Boneshatter"], [["Boneshatter", "Left mouse", 1, 100]]))
        self.assertFalse((Path(TMP) / "inventario.txt").exists() or (Path(TMP) / "personagem-Bea").exists())
        old = Path(TMP) / "backups/before-english"
        self.assertEqual(json.loads((old / "config.json").read_text(encoding="utf-8"))["ajuda"], "joguei")
        self.assertTrue((old / "inventario.txt").exists() and (old / "personagem-Bea/skills.json").exists())
        before = {f: f.read_bytes() for f in Path(TMP).rglob("*.json")}
        migrate.migrate(Path(TMP))  # a second run changes nothing
        self.assertEqual({f: f.read_bytes() for f in Path(TMP).rglob("*.json")}, before)

    def test_a_copy_from_before_is_still_found_and_closed(self):
        with mock.patch.object(A, "fetch", side_effect=lambda path, **k: {"/api/versao": "7"}.get(path)):
            self.assertEqual(A.open_copy(), ("7", "/api/versao", "/api/sair"))
        with mock.patch.object(A, "fetch", return_value=None):
            self.assertEqual(A.open_copy(), (None, "/api/version", "/api/quit"))

    def test_the_window_asks_only_for_routes_the_server_has(self):
        served = (A.HERE / "server.py").read_text(encoding="utf-8")
        asked = set(re.findall(r"'(/api/[a-z_]+)", (A.HERE / "window.html").read_text(encoding="utf-8")))
        self.assertGreater(len(asked), 4)
        self.assertEqual([x for x in asked if f'"{x}"' not in served and x != "/api/action"], [])

    def test_a_file_is_never_renamed_over_another(self):
        self.write("inventario.txt", MACE)
        self.write("equipped.txt", KNIFE_TEXT)
        migrate.migrate(Path(TMP))
        self.assertEqual((n.read_list(Path(TMP) / "equipped.txt"), n.read_list(Path(TMP) / "inventario.txt")), ([KNIFE_TEXT], [MACE]))


KNIFE_TEXT = item("Daggers", "Magic", "Knife", "Physical Damage: 3-4", "Attacks per Second: 1.4")


if __name__ == "__main__":
    unittest.main()
