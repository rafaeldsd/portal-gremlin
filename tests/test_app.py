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
BAIXADOS = Path(tempfile.mkdtemp())
os.environ["GREMLIN_DOWNLOADS"] = str(BAIXADOS)
G = "Metadata/Items/Gems/"
fase = lambda de, ate, *skills: [{"id": G + s, "level_interval": [de, ate], "support_skills": [{"id": G + x} for x in xs]} for s, *xs in skills]
TITAN = {"name": "Titan", "link": "https://maxroll.gg/poe2/planner/exemplo1", "ascendancy": "Warrior1",
         "passives": [{"id": "melee17", "additional_text": "<b>{<m>{Allocation Step #9}}"}],
         "skills": fase(1, 22, ["SkillGemBoneshatter", "SupportGemImpactShockwave"], ["SkillGemRollingSlam"]),
         "inventory_slots": [{"inventory_id": "Weapon1", "additional_text": "<b>{Leaden Greathammer (Str Base)}"}]}
ARCO = {"name": "Arco", "passives": [{"id": "melee17"}, {"id": "nao_existe"}],  # the minimum a file can have
        "skills": fase(1, 30, ["SkillGemLightningArrow", "SupportGemMartialTempo"], ["SkillGemHeraldOfAsh"]) + fase(31, 100, ["SkillGemLightningArrow"])}
(BUILDS / "arco.build").write_text(json.dumps(ARCO), encoding="utf-8")
(BUILDS / "titan.build").write_text(json.dumps(TITAN), encoding="utf-8")
os.utime(BUILDS / "arco.build", (1, 1))  # the newest is the Titan's
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import app as A  # noqa: E402
import update as U  # noqa: E402
import core as n  # noqa: E402
import network  # noqa: E402
import windows as W  # noqa: E402

A.achar_log = lambda: Path(TMP) / "Client.txt"  # never the game log of whoever runs the tests
A.k32.GetUserDefaultUILanguage = lambda: 0x816  # the tests read the source sentences, in Portuguese, whatever the Windows language


def item(classe, raridade, nome, *linhas):
    return "\n".join([f"Item Class: {classe}", f"Rarity: {raridade}", nome, "--------", *linhas])


MACA = item("Two Hand Maces", "Rare", "Iron Verdict\nOak Greathammer", "Physical Damage: 24-44 (augmented)",
            "Lightning Damage: 2-18 (lightning)", "Attacks per Second: 1.05", "--------", "Requires: Level 6, 11 Str",
            "--------", "Sockets: S ", "--------", "56(50-64)% increased Physical Damage")
BOTAS = item("Boots", "Rare", "Swift Path\nRough Greaves", "Armour: 27 (augmented)", "--------", "+26(20-29) to maximum Life",
             "+8(6-10)% to Lightning Resistance", "+10% to Cold Resistance (rune)")
GEM = item("Uncut Support Gems", "Currency", "Uncut Support Gem (Level 2)", "Creates a Support Gem")


class Itens(unittest.TestCase):
    def test_ler(self):
        m, b = n.ler_item(MACA), n.ler_item(BOTAS)
        self.assertEqual((m["dps"], m["sockets"], m["nivel"], m["slot"]), (46.2, 1, 6, "Arma"))
        self.assertEqual((b["stats"]["vida"], b["stats"]["Raio"], b["runas"]["Frio"]), (26, 8, 10))
        self.assertNotIn("Frio", b["stats"])
        self.assertTrue(n.e_item("\ufeffItem Class: Rings"))
        self.assertFalse(n.e_item("uma password qualquer"))

    def test_veredictos(self):
        eq = [n.ler_item(MACA), n.ler_item(BOTAS)]
        v = lambda t, nv=19: n.avaliar(n.ler_item(t), eq, nv, build={"armas": {"Two Hand Maces"}, "charms": []})[0]
        melhor = lambda req: item("Two Hand Maces", "Magic", "Boa", "Physical Damage: 50-80", "Attacks per Second: 1.05", f"Requires: Level {req}")
        self.assertEqual(v(melhor(16)), "EQUIPAR")
        self.assertEqual(v(melhor(28)), "GUARDAR")
        self.assertEqual(v(item("Daggers", "Magic", "Faca", "Quality: +5% (augmented)")), "SALVAGE")
        self.assertEqual(v(item("Daggers", "Magic", "Faca", "Sockets: S")), "SALVAGE")
        self.assertEqual(v(item("Daggers", "Magic", "Faca")), "DISENCHANT")
        self.assertEqual(v(item("Daggers", "Normal", "Faca")), "VENDER")
        self.assertEqual(v(item("Daggers", "Unique", "Faca\nX")), "GUARDAR")
        self.assertEqual(v(item("Boots", "Rare", "Botas", "Unidentified")), "IDENTIFICAR")
        self.assertEqual(v(GEM), "GUARDAR")
        self.assertEqual(v(BOTAS), "GUARDAR")  # already worn
        self.assertEqual(v(BOTAS.replace("Swift Path", "Irma")), "TALVEZ")
        self.assertEqual(v(item("Boots", "Magic", "Falta", "Requires: Level 5, 90 (unmet) Str", "+80 to maximum Life")), "GUARDAR")

    def test_runas_contam_dos_dois_lados(self):
        """What the swap loses includes the old item's runes, on armour and on weapons."""
        meu = item("Body Armours", "Rare", "Stone Shell\nX", "Armour: 240", "+10 to maximum Life", "+60 to maximum Life (rune)")
        novo = item("Body Armours", "Rare", "Novo\nX", "Armour: 300", "+30 to maximum Life")
        v, r = n.avaliar(n.ler_item(novo), [n.ler_item(meu)])
        self.assertEqual((v, "-40 vida" in r[0], "se lhe puseres runas" in " ".join(r)), ("TALVEZ", True, True))
        self.assertIn(["vida", 30, 70], n.comparar(n.ler_item(novo), [n.ler_item(meu)])[1])
        arma = lambda nome, dano, *m: n.ler_item(item("Two Hand Maces", "Rare", nome + "\nX", f"Physical Damage: {dano}", "Attacks per Second: 1.0", *m))
        minha = arma("Minha", "70-82", "50% increased Physical Damage", "28% increased Physical Damage (rune)")
        self.assertEqual((minha["dps"], minha["dps_sem_runas"]), (76, 64))
        v, r = n.avaliar(arma("Nova", "68-76"), [minha])
        self.assertEqual((v, "se lhe puseres runas" in " ".join(r)), ("TALVEZ", True))

    def test_nao_destruir_o_que_vale(self):
        mod = lambda *ts: [l for t in ts for l in (f'{{ Prefix Modifier "X" (Tier: {t}) }}', "+30 to maximum Life")]
        v = lambda *a: n.avaliar(n.ler_item(item(*a)), [], build={"armas": {"Two Hand Maces"}, "charms": []})[0]
        self.assertEqual(v("Bows", "Rare", "Bom\nX", *mod(1, 2, 9)), "VER PREÇO")
        self.assertEqual(v("Bows", "Rare", "Bom\nX", "Sockets: S", *mod(3, 3, 3)), "VER PREÇO")
        self.assertEqual(v("Bows", "Rare", "Fraco\nX", *mod(1, 5, 6)), "DISENCHANT")
        self.assertEqual(v("Bows", "Normal", "Bow", "Quality: +25% (augmented)"), "VER PREÇO")
        self.assertEqual(v("Bows", "Normal", "Bow", "Quality: +20% (augmented)"), "SALVAGE")
        self.assertEqual(v("Bows", "Rare", "Bom\nX", "Item Level: 82", *mod(1, 7, 8)), "DISENCHANT")  # only T1 life
        self.assertEqual(v("Boots", "Rare", "Bom\nX", "Item Level: 82", '{ Prefix Modifier "X" (Tier: 1) }', "35% increased Movement Speed (fractured)"), "EQUIPAR")
        self.assertIn("pseudo_total_elemental", str(n.filtros_trade(n.ler_item(item("Rings", "Rare", "A\nB", "+20% to all Elemental Resistances")), {"geral": {}, "local": {}})))
        self.assertEqual(v("Bows", "Rare", "Bom\nX", "Item Level: 82", *mod(5, 7, 8)), "DISENCHANT")
        self.assertEqual(v("Bows", "Rare", "Bom\nX", "+3(2-4) to Level of all Projectile Skills"), "VER PREÇO")
        self.assertEqual(v("Bows", "Rare", "Bom\nX", "+30 to maximum Life (fractured)"), "VER PREÇO")
        self.assertEqual((v("Bows", "Normal", "Bow", "Item Level: 82"), v("Bows", "Normal", "Bow", "Item Level: 80")), ("VER PREÇO", "VENDER"))

    def test_arma_conta_niveis_e_separa_o_fisico(self):
        arma = lambda nome, dano, *m: n.ler_item(item("Two Hand Maces", "Rare", nome + "\nX", f"Physical Damage: {dano}", "Attacks per Second: 1.0", *m))
        minha, b = arma("Minha", "90-110", "+4 to Level of all Melee Skills"), {"armas": {"Two Hand Maces"}, "charms": []}
        v = lambda x, e=minha, **k: n.avaliar(x, [e], build={**b, **k})
        self.assertEqual(v(arma("Sem", "98-118"))[0], "TALVEZ")
        self.assertEqual(v(arma("Mais", "88-108", "+7 to Level of all Melee Skills"))[0], "EQUIPAR")
        fogo, lisa = arma("Fogo", "40-60", "Fire Damage: 80-120"), arma("Lisa", "70-90")
        self.assertEqual((v(fogo, lisa)[0], "80 para 50" in " ".join(v(fogo, lisa)[1])), ("TALVEZ", True))
        self.assertEqual(v(fogo, lisa, elemental=True)[0], "EQUIPAR")
        self.assertIn(["DPS físico", 50, 80], n.comparar(fogo, [lisa])[1])

    def test_perdas_de_resistencia_e_requisitos(self):
        a, b = (n.ler_item(item("Gloves", "Rare", x + "\nX", *m)) for x, *m in (("Res", "+36% to Fire Resistance", "+6 to Intelligence"), ("Vida", "+600 to maximum Life")))
        botas = n.ler_item(item("Boots", "Rare", "Ghost\nX", "Requires: Level 20, 14 Int"))
        uso = lambda mapas: {"atr": {"Int": 18}, "pede": {}, "spirit": [], "mapas": mapas}
        r = " ".join(n.perdas(b, a, {"Fogo": 72}, uso(True), [botas]))
        self.assertEqual(("Fogo desce para 36%" in r, "Ghost pede 14" in r), (True, True))
        self.assertEqual(n.perdas(b, a, {"Fogo": 72}, {**uso(False), "atr": {}}, [botas]), [])
        self.assertIn("Fogo desce para 4%", " ".join(n.perdas(b, a, {"Fogo": 40}, uso(False))))

    def test_perdas_e_spirit(self):
        meu = item("Amulets", "Rare", "Meu\nX", "+22 to Dexterity", "+40 to Spirit", "+10 to maximum Life")
        uso = {"atr": {"Dex": 29}, "pede": {"Str": 0, "Dex": 25, "Int": 0}, "spirit": ["Herald of Ash"]}
        ava = lambda novo, velho=meu, res=None: n.avaliar(n.ler_item(novo), [n.ler_item(velho)], resist=res, uso=uso)
        v, r = ava(item("Amulets", "Rare", "Vida\nX", "+120 to maximum Life"))
        self.assertEqual((v, "Ficas com 7 Dex" in " ".join(r), "Perdes 40 Spirit" in " ".join(r)), ("TALVEZ", True, True))
        self.assertEqual(ava(item("Amulets", "Rare", "Tudo\nX", "+120 to maximum Life", "+22 to Dexterity", "+40 to Spirit"))[0], "EQUIPAR")
        v, r = ava(item("Body Armours", "Rare", "S\nX", "+36 to Spirit"), item("Body Armours", "Rare", "M\nX", "+150 to maximum Life"))
        self.assertEqual((v, "36 Spirit" in " ".join(r)), ("TALVEZ", True))
        fogo = item("Rings", "Rare", "F\nX", "+40% to Fire Resistance")
        v, r = n.avaliar(n.ler_item(item("Rings", "Rare", "V\nX", "+150 to maximum Life")), [n.ler_item(fogo)] * 2, resist={"Fogo": 80}, uso=uso)
        self.assertEqual((v, "Fogo desce para 40%" in " ".join(r)), ("TALVEZ", True))

    def test_mods_que_nao_sabe_contar(self):
        i = n.ler_item(item("Amulets", "Rare", "A\nX", "{ Suffix Modifier }", "20(10-28)% increased Cast Speed", "+20 to maximum Life", "--------", "Texto solto"))
        self.assertEqual(i["outros"], ["20% increased Cast Speed"])
        self.assertIn("Cast Speed", " ".join(n.avaliar(i, [n.ler_item(item("Amulets", "Rare", "B\nX", "+90 to maximum Life"))])[1]))
        self.assertEqual(n.ler_item(item("Boots", "Rare", "A\nX", "{ Prefix Modifier }", "21% increased Armour"))["outros"], [])

    def test_equipar_aneis(self):
        an = [item("Rings", "Rare", f"A{i}", f"+{i}0 to maximum Life") for i in (1, 2, 3)]
        l, s = n.equipar(an[:1], an[1])
        self.assertEqual((len(l), s), (2, None))
        l, s = n.equipar(l, an[2])
        self.assertEqual((len(l), s), (2, an[0]))


class Captura(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()

    def test_gems_repetidas_contam(self):
        for _ in range(3):  # in Loot mode: gems are recognised on their own
            self.a.receber(GEM)
        self.assertEqual(n.contar_materiais(n.ler_lista(A.F["materiais"]))[0]["total"], 3)
        self.a.acao({"a": "desfazer"})
        self.assertEqual(len(n.ler_lista(A.F["materiais"])), 2)
        self.a.mudar_modo("equipado")  # and in the other mode too
        self.a.receber(GEM)
        self.assertEqual(len(n.ler_lista(A.F["materiais"])), 3)
        self.assertTrue(self.a.acao({"a": "limpar_materiais"}))  # only the button clears, with a copy and with undo
        self.assertEqual((n.ler_lista(A.F["materiais"]), len(n.ler_lista(Path(TMP) / "materiais.anterior.txt"))), ([], 3))
        self.a.acao({"a": "desfazer"})
        self.assertEqual(len(n.ler_lista(A.F["materiais"])), 3)

    def test_precos_e_comparacao(self):
        unico = item("Two Hand Maces", "Unique", "Hoghunt\nFelled Greatclub", "Physical Damage: 5-6", "Attacks per Second: 1.0", "--------", "Requires: Level 1")
        self.a.listas["equipado"] = [MACA]
        self.assertIn("Vê por quanto", " ".join(self.a.avaliar(unico)[2]))  # no price: says to check
        self.a.precos = {"liga": "Liga & Cia", "divine": 300.0, "quando": time.time(), "itens": {"Hoghunt": 1, "Exalted Orb": 1, "Iron Verdict": 9}}
        self.assertEqual(self.a.avaliar(unico)[1], "TALVEZ")
        self.a.precos["itens"]["Hoghunt"] = 450
        _, v, r = self.a.avaliar(unico)
        self.assertEqual((v, "1.5 Divine Orb" in " ".join(r)), ("GUARDAR", True))
        self.a.listas["stash"] = [unico, MACA.replace("24-44", "1-2")]
        x, raro = self.a.ver()["stash"]
        self.assertEqual((x["contra"]["nome"], x["contra"]["linhas"][0][0], x["preco"]), ("Iron Verdict", "DPS", "1.5 Divine Orb"))
        self.assertTrue(x["trade"].startswith("https://www.pathofexile.com/trade2/search/poe2/Liga%20%26%20Cia?q=%7B"))
        self.assertIsNone(raro["preco"])  # a rare has no fixed price, even with another item's name
        self.a.acao({"a": "cfg", "k": "precos", "v": False})
        self.assertIsNone(self.a.ver()["stash"][0]["preco"])

    def test_trade_e_depois_da_troca(self):
        filtro = lambda url: json.loads(unquote(url.split("?q=")[1]))["query"]
        anel = item("Rings", "Rare", "Doom Loop\nRuby Ring", "+40 to maximum Life", "+30% to Fire Resistance", "10% increased Rarity of Items found")
        meu = item("Rings", "Rare", "Old Loop\nSapphire Ring", "+20 to maximum Life", "+25% to Cold Resistance")
        self.a.listas["equipado"], self.a.listas["loot"] = [meu, meu.replace("+20", "+90"), MACA], [anel, MACA.replace("Iron Verdict", "Outra")]
        self.a.sk["atr"] = {"Str": 50}
        v = self.a.ver()
        arma, x = sorted(v["loot"], key=lambda i: i["slot"] != "Arma")
        q = filtro(x["trade"])
        self.assertEqual(q["filters"]["type_filters"]["filters"]["category"]["option"], "accessory.ring")
        self.assertEqual({f["id"].split("_")[-1] if "life" in f["id"] else f["id"].split("_")[2]: f["value"]["min"] for f in q["stats"][0]["filters"]}, {"life": 32, "fire": 24})
        self.assertIn("pdps", filtro(arma["trade"])["filters"]["equipment_filters"]["filters"])
        d = {k: b - a for k, a, b in x["contra"]["depois"]}
        self.assertEqual((d["Fogo"], d["Frio"], "Str" in d), (30, -25, False))
        melhor = {s["slot"]: s["itens"][0]["trade"] for s in v["slots"] if s["itens"]}
        self.assertGreater(filtro(melhor["Arma"])["filters"]["equipment_filters"]["filters"]["pdps"]["min"], self.a.item(MACA)["dps_fis"])

    def test_conselhos_que_enganavam(self):
        botas = lambda mov, vida, nome: item("Boots", "Rare", f"{nome}\nIron Greaves", f"{mov}% increased Movement Speed", f"+{vida} to maximum Life")
        anel = lambda nome, vida: item("Rings", "Rare", f"{nome}\nIron Ring", f"+{vida} to maximum Life")
        v = lambda t: self.a.avaliar(t)[1:]
        self.a.listas["equipado"] = [botas(20, 10, "Velhas"), anel("Um", 10), MACA]
        self.assertEqual(v(botas(10, 90, "Novas"))[0], "TALVEZ")
        self.assertIn("velocidade de movimento", str(v(botas(10, 90, "Novas"))))
        self.assertEqual(v(botas(30, 1, "Rapidas"))[0], "EQUIPAR" if n.pontos(n.ler_item(botas(30, 1, "x"))) > n.pontos(n.ler_item(botas(20, 10, "x"))) * 1.05 + 2 else "TALVEZ")
        # two ring slots and one empty: no swap and no comparison
        self.a.listas["loot"] = [anel("Dois", 40)]
        x = self.a.ver()["loot"][0]
        self.assertEqual((x["v"], x["contra"], "lugar vazio" in str(x["r"])), ("EQUIPAR", None, True))
        self.assertIsNone(x["contra2"])
        self.a.listas["loot"], self.a.listas["equipado"] = [anel("Dois", 40), anel("Três", 50), anel("Quatro", 60)], [MACA]
        self.assertEqual(sorted((x["nome"], x["v"]) for x in self.a.ver()["loot"]), [("Dois", "GUARDAR"), ("Quatro", "EQUIPAR"), ("Três", "EQUIPAR")])
        self.assertEqual(n.ler_item(item("Rings", "Rare", "A\nB", "-10 to Strength"))["stats"], {"Strength": -10})
        self.assertIn("Trial", str(v(item("Trial Coins", "Currency", "Djinn Barya"))))
        way = item("Waystones", "Rare", "Mapa\nWaystone (Tier 10)", "-12% maximum Player Resistances", "Players are Cursed")
        self.assertEqual((v(way)[0], "-12%" in str(v(way)), "Cursed" in str(v(way))), ("TALVEZ", True, False))

    def test_armas_em_pe_de_igualdade(self):
        arma = lambda nome, dano, *m: n.ler_item(item("Two Hand Maces", "Rare", nome + "\nX", f"Physical Damage: {dano}", "Attacks per Second: 1.0", *m))
        v, r = n.avaliar(arma("Nova", "95-95"), [arma("Minha", "100-100", "Quality: +20% (augmented)")])
        self.assertEqual((v, "114 DPS" in str(r)), ("TALVEZ", True))
        # Path of Building doesn't include crit: not an upgrade
        v, r = n.avaliar(arma("Nova", "100-100", "Critical Hit Chance: 8.5%"), [arma("Minha", "100-100")])
        self.assertEqual((v, "crítico" in str(r)), ("TALVEZ", False))
        way = n.ler_item(item("Waystones", "Rare", "Mapa\nWaystone (Tier 15)", "-12% maximum Player Resistances"))
        self.assertEqual(n.avaliar_stash(way, [], 85), n.avaliar(way, [], 85))

    def test_novato_nao_guarda_lixo(self):
        self.a.log.nivel = 10
        self.assertEqual(self.a.atr_da_build(), {"Str"})
        v = lambda t: self.a.avaliar(t)[1:]
        luva = lambda pede, *m: item("Gloves", "Rare", "Grim\nLuvas", f"Requires: Level 8, {pede}", "+30 to maximum Life", *m)
        x = v(luva("90 (unmet) Dex"))
        self.assertEqual((x[0], "não usa" in str(x)), ("DISENCHANT", True))
        self.assertEqual(v(luva("90 (unmet) Str"))[0], "GUARDAR")
        self.assertEqual(v(item("Gloves", "Normal", "Luvas", "Requires: Level 28", "Armour: 90"))[0], "VENDER")
        eq = [n.ler_item(item("Wands", "Rare", "Minha\nX"))]
        self.assertIsNone(n.comparar(n.ler_item(item("Wands", "Rare", "Outra\nX")), eq))
        ha = self.a.so_o_que_ja_ha(["Usa Earthshatter.", "Rola depois de atacar."])
        self.assertEqual(ha, ["Rola depois de atacar."])

    def test_quase_igual_avisa_do_que_se_perde(self):
        self.a.log.nivel, self.a.sk["atr"] = 40, {"Str": 90}
        amu = lambda nome, *m: item("Amulets", "Rare", f"{nome}\nAmber Amulet", *m)
        maca = item("Two Hand Maces", "Rare", "Pesada\nX", "Requires: Level 30, 86 Str", "Physical Damage: 50-60", "Attacks per Second: 1.0")
        self.a.listas["equipado"] = [maca, amu("Velho", "+80 to maximum Life", "+15 to Strength")]
        x = self.a.avaliar(amu("Novo", "+86 to maximum Life"))[1:]
        self.assertEqual((x[0], "deixas de o poder usar" in str(x), "Troca só se" in str(x)), ("TALVEZ", True, False))
        # maps: the one-handed mace the guide asks for isn't to be destroyed
        self.a.log.mapas = True
        self.a.dados["armas_mapas"] = ["One Hand Maces"]
        uma = item("One Hand Maces", "Rare", "Curta\nX", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        self.assertEqual(self.a.avaliar(uma)[1], "GUARDAR")

    def test_filtros_do_trade(self):
        t = item("Amulets", "Rare", "Loath\nGold Amulet", "Item Level: 80", "--------", '{ Suffix Modifier "x" (Tier: 1) }', "19% increased Rarity of Items found",
                 '{ Prefix Modifier "y" (Tier: 1) }', "25% increased Light Radius", '{ Suffix Modifier "z" (Tier: 3) }', "+15% to Cold Resistance")
        i = n.ler_item(t)
        f = {x[1]: x for x in n.filtros_trade(i, self.a.tab_trade)}
        self.assertEqual((f["frio" if "frio" in f else "Frio"][2:], f["19% increased Rarity of Items found"][2:]), ([12, True], [15.2, True]))
        self.assertIn("melhor tier", n.topo(i))
        luz = n.ler_item(t.replace("19% increased Rarity of Items found", "+5 to maximum Mana"))
        self.assertEqual(n.topo(luz), "")  # a T1 of light is worth nothing
        peito = n.ler_item(item("Body Armours", "Rare", "Coat\nVaal Robe", "Energy Shield: 520 (augmented)", "+95 to maximum Energy Shield"))
        self.assertIn('"es": {"min": 416}', json.dumps(n.parecidos(peito, [])))

    def test_modo_equipado_nao_fica_esquecido(self):
        self.a.listas["equipado"] = [MACA]
        self.a.acao({"a": "modo", "v": "equipado"})
        fraca = MACA.replace("24-44", "1-2").replace("Iron Verdict", "Bad Stick")
        self.a.avisos.queue.clear()
        self.a.receber(fraca)
        self.assertIn("Iron Verdict era melhor", str(self.a.avisos.queue))
        self.diz('Generating level 5 area "G1_4" with seed 1', "[SCENE] Set Source [The Grelwood]")
        self.assertEqual(self.a.cfg["modo"], "loot")

    def test_unico_caro_diz_sempre_o_preco(self):
        self.a.precos = {"liga": "L", "divine": 300.0, "quando": time.time(), "itens": {"Headhunter": 90000}}
        hh = item("Belts", "Unique", "Headhunter\nHeavy Belt", "+50 to maximum Life")
        v, r = self.a.avaliar(hh)[1:]
        self.assertEqual((v, "300.0 Divine Orb" in " ".join(r)), ("EQUIPAR", True))

    def test_arma_por_agora(self):
        self.a.log.nivel = 3
        arma = lambda c, d, *m: item(c, "Magic", c, f"Physical Damage: {d}", "Attacks per Second: 1.0", *m)
        self.a.listas["equipado"] = [arma("Two Hand Maces", "10-14")]
        v = lambda *x: self.a.avaliar(arma(*x))[1]
        self.assertEqual((v("One Hand Maces", "20-24"), v("One Hand Maces", "12-14"), v("Bows", "20-24"), v("One Hand Maces", "20-24", "Requires: Level 9")),
                         ("USAR POR AGORA", "DISENCHANT", "DISENCHANT", "GUARDAR"))
        self.a.listas["equipado"] = [arma("One Hand Maces", "20-24")]  # and then compares with it, instead of saying there is no weapon
        self.assertEqual((v("Two Hand Maces", "10-14"), v("Two Hand Maces", "30-34")), ("DISENCHANT", "EQUIPAR"))

    def diz(self, *linhas):
        """Feeds these lines through the log and returns what appeared on top of the game."""
        self.a.cfg["lembrete"] = "nunca"  # with the reminder on, the zone, boss, bonus and town ones stay only there
        ev = [e for l in linhas if (e := self.a.log.linha("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l))]
        while not self.a.avisos.empty():
            self.a.avisos.get()
        self.a.novidades(ev)
        out = []
        while not self.a.avisos.empty():
            t, l, *_ = self.a.avisos.get()
            out.append(t + " | " + " ".join(l))
        return out

    def test_ajuda_nas_mortes(self):
        cena = lambda z, area: (f'Generating level 5 area "{area}" with seed 1', f"[SCENE] Set Source [{z}]")
        morre = ": Eu has been slain."
        self.a.listas["materiais"], self.a.listas["equipado"] = [item("Augment", "Currency", "Lesser Desert Rune")], [MACA]
        self.diz(": Eu (Warrior) is now level 5", *cena("The Red Vale", "G1_5"), *[morre] * 4, *cena("Hunting Grounds", "G1_7"), morre)
        self.assertEqual([x for x in self.diz(morre) if "Já morreste" in x], [])
        aviso = " ".join(self.diz(morre))  # third here, although there were more deaths in another zone
        self.assertIn("Já morreste 3 vezes em Hunting Grounds", aviso)
        self.assertIn("Lesser Desert Rune", aviso)
        alerta = lambda: [x[1] for x in self.a.ver()["alertas"] if x[0] == "mortes"]
        self.assertTrue(alerta())
        self.diz(*cena("Clearfell Encampment", "G1_town"))
        self.assertTrue(alerta())  # still in view in town
        self.diz(*cena("Freythorn", "G1_8"))
        self.assertEqual(alerta(), [])

    def test_mortes_so_fala_do_dano_do_boss(self):
        self.a.resist, self.a.listas["equipado"] = lambda: {"Fogo": -20, "Frio": 10, "Raio": 0}, [MACA]
        def diz(dano):
            b = next(b for b in self.a.dados["bosses"] if b["dano"] == dano)
            self.a.log.morreu_em = b["zonas"][0]
            return " ".join(self.a.ajuda_mortes())
        self.assertIn("mais baixa é frio, cerca de 10%", diz("Físico, frio"))
        self.assertIn("mais baixa é fogo, cerca de -20%", diz("Físico"))

    def test_guia_diz_que_skills_faltam(self):
        a, b = [x["skill"] for x in self.a.barra() if x["pode"]][:2]
        g = {"linhas": [f"Usa {a} e depois {b}."]}
        self.a.sk["tenho"] = {}
        self.assertEqual(self.a.falta_no_guia(g), [])  # nothing ticked: unknown
        self.a.sk["tenho"] = {a: True}
        self.assertEqual(self.a.falta_no_guia(g), [b])

    def test_build_de_outra_classe(self):
        fala = lambda classe: " ".join(self.diz("Async connecting to a.login.com", f": {classe} ({classe}) is now level 4"))
        self.assertNotIn("não é para a tua", fala("Warrior"))
        self.assertNotIn("não é para a tua", fala("Titan"))  # after ascending
        self.assertNotIn("não é para a tua", fala("Patrulheira"))  # game in another language: unknown, so no accusing
        aviso = fala("Sorceress")
        self.assertIn("A build é de Warrior e tu jogas com Sorceress", aviso)
        self.assertNotIn("Próximo nó", aviso)
        self.assertEqual((self.a.ver()["inicio"]["diz"][1][0], self.a.ver()["alertas"][0][0]), ("Esta build não é para a tua personagem.", "build"))
        self.assertIn("Sorceress", fala("Stormweaver"))

    def test_skill_nova_diz_o_que_gasta(self):
        self.a.sk["atr"] = {"Str": 10}
        x = self.a.precisa("Herald of Ash")
        self.assertEqual([p in x for p in ("Uncut Spirit Gem de nível 4", "21 Str", "Gasta 30 Spirit", "Só tens 10 Str")], [True] * 4)

    def test_nao_se_contradiz_com_a_arma(self):
        self.a.log.nivel = 15
        velha = item("Two Hand Maces", "Normal", "Wooden Club", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        self.a.listas["equipado"], self.a.listas["materiais"] = [velha], [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        v = self.a.ver()
        self.assertEqual(([x[0] for x in v["alertas"] if x[0] in ("arma", "vestir")], len(v["melhorias"])), (["arma"], 1))
        self.a.listas["loot"] = [MACA]
        v = self.a.ver()
        self.assertEqual(([x[0] for x in v["alertas"] if x[0] in ("arma", "vestir")], v["melhorias"]), (["vestir"], []))
        self.assertIn("Veste Iron Verdict.", [x[0] for x in v["inicio"]["diz"]])

    def test_diz_onde_arranjar_a_arma(self):
        self.a.log.nivel, self.a.log.ato_max, self.a.sk["atr"] = 28, 2, {"Str": 63}
        self.a.listas["equipado"] = [item("Two Hand Maces", "Rare", "Old Hammer", "Studded Greatclub", "Physical Damage: 53-79", "Attacks per Second: 1.15", "--------", "Requires: Level 16, 31 Str")]
        diz = lambda: next(x[1] for x in self.a.ver()["alertas"] if x[0] == "arma")
        self.assertEqual([x in diz() for x in ("Temple Maul (nível 28)", "76 DPS", "Shambrin", "Risu", "Transmutation")], [True] * 4 + [False])
        self.a.listas["materiais"] = [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        self.assertIn("a tua Orb of Transmutation", diz())
        self.a.sk["atr"] = {"Str": 45}  # doesn't send them looking for what they can't use yet
        self.assertIn("Cultist Greathammer (nível 22)", diz())
        self.a.bases = {k: v[:4] for k, v in self.a.bases.items()}  # data saved by an old version
        self.a.log.ato_max = 5
        self.assertIn("Vê os vendedores da cidade", diz())
        self.assertNotIn("Procura uma", diz())
        self.assertEqual(n.melhor_base({"X": ["Wands", 0, 0, 1.4, [1, 0, 0, 0]]}, {"Wands"}, 50, {}), None)

    def test_ficou_para_tras_so_ao_sair_a_serio(self):
        cena = lambda z: f"[SCENE] Set Source [{z}]"
        self.diz(": Eu (Warrior) is now level 2", cena("Clearfell"))
        self.assertNotIn("Ficou para trás", " ".join(self.diz(cena("Mud Burrow"))))
        self.assertNotIn("Ficou para trás", " ".join(self.diz(cena("The Grelwood"), cena("The Red Vale"))))  # doesn't interrupt halfway
        self.assertIn("Beira", " ".join(x for x in self.diz('Generating level 1 area "G1_town" with seed 1', cena("Clearfell Encampment")) if "Ficou para trás" in x))

    def test_trial(self):
        b = lambda: next(x for x in self.a.bonus() if x["id"] == "a2-sekhemas")
        self.diz(": Eu (Warrior) is now level 22", "[SCENE] Set Source [Traitor's Passage]", "[SCENE] Set Source [Trial of the Sekhemas]")
        self.assertEqual((b()["aqui"], b()["falhou"], "Balbala" in b()["como"]), (True, False, False))
        self.diz("[SCENE] Set Source [The Ardura Caravan]")
        self.assertEqual((b()["zona"], b()["falhou"]), ("Trial of the Sekhemas", True))
        self.diz("Successfully allocated passive skill id: AscendancyWarrior1Notable1, name: X")
        self.assertTrue(b()["feito"])

    def test_nos_de_atributo(self):
        no = lambda i: f"Successfully allocated passive skill id: strength{i}, name: Attribute"
        pede = lambda: [x for x in self.a.ver()["alertas"] if x[0] == "atributos"]
        self.diz(": Eu (Warrior) is now level 9", no(1))
        self.a.acao({"a": "atr", "k": "Str", "v": 30})
        self.assertEqual(pede(), [])
        self.diz(no(2))
        self.assertIn("atributos: 1.", pede()[0][1])
        self.a.acao({"a": "atr", "k": "Str", "v": 35})
        self.assertEqual(pede(), [])

    def test_em_mapas(self):
        self.assertEqual(n.resistencias([], [], 6)["Fogo"], -50)
        self.assertIn("campanha", self.a.uso("Vaal Orb"))
        self.a.listas["equipado"] = [item("Two Hand Maces", "Rare", "Velha\nX", "Physical Damage: 500-600", "Attacks per Second: 1.0", "Requires: Level 78")]
        self.diz(": Eu (Titan) is now level 92", 'Generating level 79 area "MapSteppe" with seed 1', "[SCENE] Set Source [Steppe]")
        v = self.a.ver()
        self.assertEqual((v["jogo"]["mapas"], v["resist"]["Fogo"], [x for x in v["alertas"] if x[0] == "arma"]), (True, -60, []))
        self.assertIn("Corrompe", self.a.uso("Vaal Orb"))

    def test_quanto_ja_jogaste(self):
        """The level changes the amount of help and never the verdict."""
        cena = "[SCENE] Set Source [Clearfell]"
        self.assertEqual(self.a.ver()["cfg"]["ajuda"], "")  # asks once
        self.assertFalse(self.a.acao({"a": "ajuda", "v": "mestre"}))
        faca, vistos, avisos = item("Daggers", "Magic", "Faca"), [], {}
        for k in ("novo", "joguei", "experiente"):
            self.assertTrue(self.a.acao({"a": "ajuda", "v": k}))
            vistos.append(self.a.avaliar(faca)[1])
            self.a.log.zona = ""
            avisos[k] = [self.diz(": Eu (Warrior) is now level 2", cena)]
            avisos[k].append(self.diz(": Eu (Warrior) is now level 3"))
        self.assertEqual(vistos, ["DISENCHANT"] * 3)
        self.assertIn("tecla P", str(avisos["novo"]))
        self.assertIn("ouves a Beira", str(avisos["novo"]))
        self.assertIn("Mata Beira", str(avisos["joguei"]))
        self.assertNotIn("ouves a Beira", str(avisos["joguei"]))
        self.assertIn("Próximo nó", str(avisos["joguei"]))
        self.assertEqual([len(x) for x in avisos["experiente"]], [1, 0])  # only the bonus
        self.assertEqual(json.loads((Path(TMP) / "config.json").read_text(encoding="utf-8"))["ajuda"], "experiente")
        self.assertEqual(A.App().cfg["avisos"]["boss"], False)

    def test_ajuda_ao_gosto(self):
        self.a.acao({"a": "ajuda", "v": "joguei"})
        self.a.acao({"a": "ajuda", "v": "experiente"})
        self.a.acao({"a": "aviso", "k": "boss", "v": True})
        self.assertFalse(A.AJUDA["experiente"]["avisos"]["boss"])  # changing an option doesn't spoil the original level
        self.assertEqual([self.a.acao({"a": "cfg", "k": "bosses", "v": v}) and self.a.cfg["bosses"] for v in ("principais", "x")], ["principais", "principais"])
        op = next(b for b in self.a.dados["bosses"] if b.get("opcional"))
        self.assertFalse(self.a.quer_boss(op))
        self.a.log.mortes = {op["zonas"][0]: 1}
        self.assertTrue(self.a.quer_boss(op))  # already died there: sees the tip again
        self.a.acao({"a": "cfg", "k": "explicar", "v": True})
        faca = item("Daggers", "Magic", "Faca")
        self.assertIn("vendedor", self.a.avaliar(faca)[2][-1])
        self.assertIn("Como se faz no jogo", [g["titulo"] for g in self.a.ver()["guia"]])
        self.a.acao({"a": "cfg", "k": "explicar", "v": False})
        self.assertNotIn("vendedor", self.a.avaliar(faca)[2][-1])
        self.assertNotIn("Como se faz no jogo", [g["titulo"] for g in self.a.ver()["guia"]])
        self.a.log.ato_max = 2
        self.assertTrue(self.a.acao({"a": "bonus_ato", "ato": 1}))
        self.assertEqual({b["feito"] for b in self.a.bonus() if b["ato"] == 1}, {True})
        self.assertFalse(self.a.acao({"a": "bonus_ato", "ato": 9}))

    def test_sugestoes_de_build(self):
        classes = lambda: {x["classe"] for x in self.a.ver()["sugestoes"]}
        self.assertGreater(len(classes()), 8)
        self.a.log.classe = "Deadeye"
        self.assertEqual(classes(), {"Ranger"})
        self.assertTrue(all(x["link"].startswith("https://maxroll.gg/poe2/build-guides/") for x in self.a.dados["sugestoes"]))

    def test_registar_guarda_a_peca_que_sai(self):
        outra = MACA.replace("Iron Verdict", "Outra Maca")
        self.a.mudar_modo("equipado")
        for t in (MACA, outra, outra.replace("24-44", "30-50")):  # the last is the same one, improved: leaves no copy in the loot
            self.a.receber(t)
        self.assertEqual((self.a.listas["loot"] + self.a.listas["stash"], len(self.a.listas["equipado"])), ([MACA], 1))

    def test_o_que_tiras_recebe_destino(self):
        self.a.log.nivel = 11
        fraca, meia = MACA.replace("Iron Verdict", "Fraca").replace("24-44", "2-4"), MACA.replace("Iron Verdict", "Meia").replace("24-44", "23-43")
        for velha, lista, v in ((fraca, "loot", self.a.avaliar(fraca, [n.ler_item(MACA)])[1]), (meia, "stash", "TALVEZ")):
            self.a.listas.update(equipado=[velha], loot=[MACA], stash=[])
            self.a.acao({"a": "vestir", "t": MACA})
            x = self.a.ver()["saiu"]
            self.assertEqual((x["t"], x["de"], x["v"], self.a.listas[lista]), (velha, lista, v, [velha]))
            self.assertEqual(n.ler_lista(A.F[lista]), [velha])
        self.assertTrue(self.a.acao({"a": "visto"}))
        self.assertEqual((self.a.ver()["saiu"], self.a.listas["stash"]), (None, [meia]))
        self.a.listas.update(equipado=[fraca], loot=[MACA])
        self.a.acao({"a": "vestir", "t": MACA})
        self.a.acao({"a": "stash", "t": fraca})  # preferred to keep it: already dealt with
        self.assertEqual((self.a.ver()["saiu"], fraca in self.a.listas["stash"]), (None, True))
        self.a.listas.update(equipado=[fraca], loot=[MACA], stash=[])
        self.a.acao({"a": "vestir", "t": MACA})
        self.a.acao({"a": "desfazer"})
        self.assertEqual((self.a.ver()["saiu"], self.a.listas["equipado"]), (None, [fraca]))

    def test_loja(self):
        self.a.log.nivel = 20
        faca = item("Daggers", "Magic", "Faca", "Quality: +5% (augmented)")
        velha = MACA.replace("Iron Verdict", "Velha").replace("24-44", "2-4")
        self.a.listas["equipado"] = [velha]
        self.a.mudar_modo("loja")
        for t in (MACA, MACA, faca, GEM):
            self.a.receber(t)
        self.assertEqual((self.a.listas["loja"], self.a.listas["loot"], self.a.listas["materiais"]), ([MACA, faca, GEM], [], []))
        v = self.a.ver()
        loja = {x["t"]: x for x in v["loja"]}
        self.assertEqual([loja[t]["v"] for t in (MACA, faca, GEM)], ["COMPRAR", "NÃO COMPRAR", "TALVEZ"])
        self.assertEqual(loja[MACA]["contra"]["nome"], "Velha")
        self.assertNotIn("qualidade", " ".join(loja[faca]["r"]))  # that is for whoever already has it
        self.assertNotIn("vestir", [x[0] for x in v["alertas"]])  # not the player's yet
        self.assertTrue(self.a.acao({"a": "comprei", "t": GEM}))
        self.assertTrue(self.a.acao({"a": "vestir", "de": "loja", "t": MACA}))
        self.assertEqual([self.a.listas[k] for k in ("loja", "materiais", "equipado", "loot")], [[faca], [GEM], [MACA], [velha]])
        self.assertTrue(self.a.acao({"a": "limpar_loja"}))
        self.a.acao({"a": "desfazer"})
        self.assertEqual(n.ler_lista(A.F["loja"]), [faca])
        self.a.receber(MACA)  # the one being worn, on sale
        self.diz('Generating level 5 area "G1_town" with seed 1', "[SCENE] Set Source [Clearfell Encampment]")
        self.assertEqual(self.a.cfg["modo"], "loja")
        self.diz('Generating level 5 area "G1_2" with seed 1', "[SCENE] Set Source [Clearfell]")
        self.assertEqual(self.a.cfg["modo"], "loot")
        self.a.mudar_modo("loja")
        a = A.App()
        self.assertEqual((a.cfg["modo"], a.listas["loja"]), ("loot", []))

    def test_loja_base_branca(self):
        self.a.log.nivel = 28
        arma = lambda r, nome, dano, pede: item("Two Hand Maces", r, nome, f"Physical Damage: {dano}", "Attacks per Second: 1.2", "--------", f"Requires: Level {pede}")
        self.a.listas["equipado"] = [arma("Magic", "Heavy Studded Greatclub", "53-79", 16)]
        v = lambda *x: self.a.avaliar_loja(arma("Normal", *x))[1]
        self.assertEqual(v("Temple Maul", "32-66", 28), "NÃO COMPRAR")  # nothing to improve it with
        self.a.listas["materiais"] = [item("Stackable Currency", "Currency", "Orb of Transmutation")]
        self.assertEqual((v("Temple Maul", "32-66", 28), v("Oak Greathammer", "14-25", 4)), ("TALVEZ", "NÃO COMPRAR"))

    def test_loja_nao_manda_comprar_o_que_nao_serve_ja(self):
        velha = n.ler_item(MACA.replace("24-44", "2-4"))
        v = lambda t, nivel=20, **k: n.avaliar_loja({**n.ler_item(t), **k}, [velha], nivel, None, self.a.build)
        self.assertEqual(v(MACA, 1)[0], "TALVEZ")
        self.assertEqual(v(MACA, por_identificar=True)[0], "TALVEZ")
        x, r = v(MACA.replace("24-44", "1-2"), tiers=[1, 1])
        self.assertEqual((x, "destruir" in " ".join(r)), ("TALVEZ", False))

    def test_anel_comparado_e_o_que_sai(self):
        anel = lambda nome, *m: item("Rings", "Rare", nome + "\nX", *m)
        a, b = anel("Fogo", "+29% to Fire Resistance"), anel("Vida", "+37 to maximum Life")  # without resistances the fire one comes off, with them the life one
        novo = anel("Novo", "+90 to maximum Life", "+20% to Cold Resistance")
        self.a.listas.update(equipado=[a, b], loot=[novo])
        self.assertEqual(n.trocado([n.ler_item(a), n.ler_item(b)])["nome"], "Fogo")
        contra = self.a.ver()["loot"][0]["contra"]["nome"]
        self.a.acao({"a": "vestir", "t": novo})
        x = self.a.ver()["saiu"]
        self.assertEqual((contra, x["nome"], x["outro"]), ("Vida", "Vida", "Fogo"))
        self.assertTrue(self.a.acao({"a": "outro_anel"}))  # in the game they took off the other
        self.assertEqual((sorted(self.a.listas["equipado"]), self.a.ver()["saiu"]["nome"]), (sorted([b, novo]), "Fogo"))
        self.assertEqual((self.a.listas["loot"] + self.a.listas["stash"]), [a])

    def test_um_so_por_lugar(self):
        self.a.log.nivel = 20
        m = lambda nome, dano: item("Two Hand Maces", "Rare", nome + "\nX", f"Physical Damage: {dano}", "Attacks per Second: 1.05")
        self.a.listas.update(equipado=[MACA], loot=[m("Um", "60-90")], stash=[m("Dois", "70-99")], loja=[m("Cara", "80-120"), m("Barata", "65-95")])
        v = self.a.ver()
        self.assertEqual([x[0] for x in v["na_cidade"] if x[0].startswith("Veste")], ["Veste: Dois."])
        self.assertEqual((v["loot"][0]["v"], {x["nome"]: x["v"] for x in v["loja"]}), ("GUARDAR", {"Cara": "COMPRAR", "Barata": "TALVEZ"}))
        self.a.mudar_modo("loot")
        self.a.avisos.get()
        self.a.receber(m("Tres", "50-70"))
        self.assertIn("GUARDAR", self.a.avisos.get()[0])
        self.a.listas["loot"].append(m("Dois", "70-99"))
        self.a.acao({"a": "vestir", "de": "stash", "t": m("Dois", "70-99")})  # it was in both: no copy left
        self.assertNotIn(m("Dois", "70-99"), self.a.listas["loot"] + self.a.listas["stash"])

    def test_branca_diz_o_mesmo_em_todo_o_lado(self):
        self.a.log.nivel = 28
        arma = lambda r, nome, dano, pede: item("Two Hand Maces", r, nome, f"Physical Damage: {dano}", "Attacks per Second: 1.2", "--------", f"Requires: Level {pede}")
        t = arma("Normal", "Temple Maul", "32-66", 28)
        self.a.listas.update(equipado=[arma("Magic", "Heavy Studded Greatclub", "53-79", 16)], loot=[t], stash=[t], loja=[t],
                             materiais=[item("Stackable Currency", "Currency", "Orb of Transmutation")])
        v = self.a.ver()
        self.assertEqual([v[k][0]["v"] for k in ("loot", "stash", "loja")], ["TALVEZ"] * 3)

    def test_modo_antigo(self):
        (Path(TMP) / "config.json").write_text('{"modo": "materiais"}', encoding="utf-8")
        self.assertEqual(A.App().cfg["modo"], "loot")

    def test_so_o_ultimo_monte(self):
        monte = lambda q: item("Stackable Currency", "Currency", "Regal Orb", f"Stack Size: {q}/20")
        for q in (10, 11):
            self.a.receber(monte(q))
        tem = lambda: {m["nome"]: m["total"] for m in self.a.ver()["materiais"]}
        self.assertEqual(tem(), {"Regal Orb": 21})
        self.a.acao({"a": "so_ultimo", "nome": "Regal Orb"})
        self.assertEqual(tem(), {"Regal Orb": 11})
        self.a.acao({"a": "desfazer"})
        self.assertEqual(tem(), {"Regal Orb": 21})
        self.assertFalse(self.a.acao({"a": "so_ultimo", "nome": "Nada"}))

    def test_lembrete(self):
        def ir(z, area, nivel=12):
            for l in (f'Generating level {nivel} area "{area}" with seed 1', f"[SCENE] Set Source [{z}]"):
                self.a.log.linha("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l)
            self.a.mudou()
            self.a.ver_cartao()
            return self.a.cartao
        self.a.listas["equipado"] = [BOTAS]
        c = ir("Freythorn", "G1_8")
        marcas, texto = [m for m, _ in c["linhas"]], " ".join(t for _, t in c["linhas"])
        self.assertEqual((c["titulo"], c["cidade"], marcas.count("ir"), marcas.count("bonus"), marcas.count("boss")), ("Freythorn", False, 1, 1, 1))
        self.assertIn("+30 Spirit", texto)
        self.assertLessEqual(max(len(t) for _, t in c["linhas"]), 96)
        self.a.escondido = True
        self.assertIs(ir("Freythorn", "G1_8"), c)
        self.assertTrue(self.a.escondido)  # in the same zone, whoever hid it doesn't see it again
        self.a.acao({"a": "bonus", "id": "a1-king", "v": True})
        self.a.ver_cartao()
        self.assertEqual([t for m, t in self.a.cartao["linhas"] if m in ("boss", "bonus")], [])  # reward ticked: the boss is dead
        c = ir("Ogham Manor", "G1_14")
        self.assertFalse(self.a.escondido)
        self.assertIn("frio (tens 10%)", str(c["linhas"]))  # Geonor hits with cold; the boots give 10%
        self.a.listas["loot"] = [item("Daggers", "Magic", f"Faca {i}") for i in range(9)] + [item("Daggers", "Normal", "Lisa"), item("Daggers", "Magic", "S", "Sockets: S")]
        self.a.log.nivel = 40
        c = ir("Clearfell Encampment", "G1_town")
        self.assertTrue(c["cidade"])
        self.assertLessEqual(len(c["linhas"]), 4)
        self.a.acao({"a": "cfg", "k": "lembrete", "v": "nunca"})
        self.a.ver_cartao()
        self.assertIsNone(self.a.cartao)

    def test_configuracao_antiga_ganha_os_avisos_novos(self):
        (Path(TMP) / "config.json").write_text(json.dumps({"ajuda": "novo", "avisos": {"boss": False}}), encoding="utf-8")
        self.assertEqual({k: v for k, v in A.App().cfg["avisos"].items() if k in ("boss", "zona")}, {"boss": False, "zona": True})

    def test_dicas_batem_certo_com_os_bosses(self):
        d = json.loads((A.AQUI / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(set(d["dicas_bosses"]), {b["nome"] for b in d["bosses"]})
        self.assertEqual([x for v in (*d["dicas_zonas"].values(), *d["dicas_bosses"].values()) for x in v if len(x) > 75], [])
        dicas = {n._z(z) for z in d["dicas_zonas"]}
        sem = {z for b in d["bosses"] for z in b["zonas"] if "(Past)" not in z and n._z(z) not in dicas}
        self.assertEqual(sem, {"Dreadnought Vanguard", "Trial of the Ancestors"})

    def test_na_cidade(self):
        cena = lambda z, area: (f'Generating level 5 area "{area}" with seed 1', f"[SCENE] Set Source [{z}]")
        faca = item("Daggers", "Magic", "Faca")
        self.a.log.nivel = 20
        self.a.listas["loot"], self.a.listas["stash"] = [MACA, faca], [faca.replace("Faca", "Outra")]
        linhas = {x[0]: x[1:] for x in self.a.ver()["na_cidade"]}
        self.assertEqual(linhas["Veste: Iron Verdict."], ["loot", "", "Veste: Iron Verdict.", 1])
        self.assertEqual(linhas["Faz Disenchant num vendedor: Faca, Outra."], ["loot", "DISENCHANT", "Faz Disenchant num vendedor: Faca (+1).", 2])
        self.assertIn("por tratar: 4", str([x for x in self.diz(*cena("Clearfell Encampment", "G1_town")) if "Na cidade" in x]))
        self.assertNotIn("Na cidade", str(self.diz(*cena("Clearfell", "G1_2"))))
        self.assertNotIn("Na cidade", str(self.diz(*cena("Clearfell Encampment", "G1_town"))))  # nothing changed: no repeat
        self.assertTrue(self.a.acao({"a": "tratados", "v": "DISENCHANT"}))
        self.assertEqual((self.a.listas["loot"], self.a.listas["stash"]), ([MACA], []))
        self.a.acao({"a": "desfazer"})
        self.assertEqual((len(self.a.listas["loot"]), len(self.a.listas["stash"])), (2, 1))
        self.assertFalse(self.a.acao({"a": "tratados", "v": "EQUIPAR"}))  # only what is to destroy or sell
        self.assertIn("Na cidade", str(self.a.ver()["avisos"]))

    LOGIN = "Async connecting to a.login.com"

    def entra(self, nome, classe, nivel):
        """Login and level-up, the way the log loop handles them."""
        with open(Path(TMP) / "Client.txt", "a", encoding="utf-8") as h:
            for l in (self.LOGIN, f": {nome} ({classe}) is now level {nivel}"):
                h.write("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + l + "\n")
        self.a.log.ler()
        if self.a.acertar_personagem():
            self.a.trocou()

    def test_cada_personagem_com_os_seus_dados(self):
        orb = item("Stackable Currency", "Currency", "Regal Orb")
        self.entra("Eu", "Titan", 20)
        self.a.mudar_modo("equipado")
        self.a.receber(MACA)
        self.a.receber(orb)
        self.a.acao({"a": "tenho", "k": "Boneshatter", "v": True})
        self.a.listas["stash"] = [BOTAS]
        self.a.gravar_lista("stash")
        meus = {f: (Path(TMP) / f).read_bytes() for f in ("inventario.txt", "stash.txt", "skills.json")}
        self.entra("Alt", "Ranger", 2)
        v = self.a.ver()
        self.assertEqual((self.a.listas["equipado"], self.a.listas["stash"], v["tenho"], len(v["materiais"])), ([], [], {}, 1))  # orbs belong to the account
        self.assertEqual((v["build"]["nome"], v["vida"], [x for x in v["alertas"] if x[0] == "build"]), ("Titan", 0, [["build", self.a.outra_classe()]]))
        self.a.receber(BOTAS)
        self.a.acao({"a": "tenho", "k": "Lightning Arrow", "v": True})
        self.assertFalse(self.a.desfazer and self.a.desfazer["equipado"])  # Undo doesn't cross characters
        self.assertEqual({f: (Path(TMP) / f).read_bytes() for f in meus}, meus)  # the main one stayed as it was
        self.entra("Eu", "Titan", 21)
        self.assertEqual((self.a.listas["equipado"], self.a.listas["stash"], self.a.sk["tenho"]), ([MACA], [BOTAS], {"Boneshatter": True}))
        b = A.App()  # reopen: still on the last one, with everything in place
        self.assertEqual((b.dono, b.listas["equipado"]), ("Eu", [MACA]))
        self.assertTrue(b.acao({"a": "personagem", "v": "Alt"}))
        self.assertEqual((b.listas["equipado"], b.sk["tenho"], b.log.nivel), ([BOTAS], {"Lightning Arrow": True}, 2))
        self.assertFalse(b.acao({"a": "personagem", "v": "../Alt"}))
        json.dumps(b.ver())

    def test_quem_ja_usava_fica_com_os_ficheiros(self):
        """Someone who updates after creating another character doesn't lose the first one's data to it."""
        n.gravar_lista(Path(TMP) / "inventario.txt", [MACA])
        (Path(TMP) / "config.json").write_text(json.dumps({"personagens": {"Eu": {"bonus": {}}}}), encoding="utf-8")
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        (Path(TMP) / "Client.txt").write_text("".join(P + l + "\n" for l in (": Eu (Titan) is now level 20", self.LOGIN, ": Alt (Ranger) is now level 2")), encoding="utf-8")
        a = A.App()
        self.assertEqual((a.dono, a.cfg["principal"], a.listas["equipado"]), ("Alt", "Eu", []))
        a.acao({"a": "personagem", "v": "Eu"})
        self.assertEqual(a.listas["equipado"], [MACA])

    def test_build_por_personagem(self):
        antes = {f.name for f in BUILDS.iterdir()}
        try:
            (BUILDS / "ranger.build").write_text(json.dumps({**ARCO, "name": "Ranger", "ascendancy": "Ranger1"}), encoding="utf-8")
            os.utime(BUILDS / "ranger.build", (2, 2))
            self.entra("Eu", "Titan", 20)
            self.assertEqual(self.a.build["nome"], "Titan")
            self.entra("Alt", "Ranger", 2)
            self.assertEqual(self.a.build["nome"], "Ranger")  # the one there is for its class
            self.a.acao({"a": "build", "v": "arco.build"})
            self.entra("Eu", "Titan", 21)
            self.assertEqual(self.a.build["nome"], "Titan")
            self.entra("Alt", "Ranger", 3)
            self.assertEqual(self.a.build["nome"], "Arco")
        finally:
            for f in BUILDS.iterdir():
                if f.name not in antes:
                    f.unlink()

    def test_painel_de_permanentes(self):
        cena = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        self.entra("Eu", "Titan", 20)
        for i in (1, 2):
            self.a.log.linha(cena + f"Successfully allocated passive skill id: AscendancyWarrior1Notable{i}, name: X")
        self.a.log.linha(cena + "[SCENE] Set Source [Clearfell]")
        self.a.log.linha(cena + "[SCENE] Set Source [The Grelwood]")
        self.a.acao({"a": "bonus", "id": "a1-king", "v": True})
        self.entra("Alt", "Ranger", 2)
        p = {x["nome"]: x for x in self.a.ver()["personagens"]}
        self.assertEqual((p["Eu"]["asc"], p["Eu"]["feitos"], p["Eu"]["atual"], p["Alt"]["feitos"], p["Alt"]["atual"]), (2, 2, False, 0, True))
        self.assertIn("Clearfell", p["Eu"]["faltam"][0])
        self.assertIn("Continuas com Alt?", str(self.diz(self.LOGIN)))

    def test_seis_charms(self):
        l = []
        for i in range(6):
            l, saiu = n.equipar(l, item("Charms", "Magic", f"Charm {i}"))
        self.assertEqual((len(l), saiu), (6, None))
        self.assertEqual(next(s["cabe"] for s in self.a.ver()["slots"] if s["slot"] == "Charm"), 1)  # doesn't say 5 are missing: not everyone has them

    def test_imagens(self):
        azul = n.ler_item(item("Boots", "Magic", "Runner's Padded Leggings of the Flatworm", "Armour: 20"))
        self.assertEqual(self.a.imagem(azul), "Padded Leggings")
        self.assertEqual(self.a.imagem_em("Cria Boneshatter com a tua gem."), "skill:Boneshatter")
        pedidos, certo, CERTA = [], network.pedir, b"RIFF\x04\x00\x00\x00WEBP"
        network.pedir = lambda url, maximo, **k: pedidos.append(url) or CERTA if "Briskwrap" in url else b"<html>"
        try:
            self.assertEqual([network.imagem("Briskwrap") for _ in range(2)], [CERTA] * 2)
            self.assertEqual(len(pedidos), 1)  # the second comes from disk
            self.assertIsNone(network.imagem("Ruby Ring"))  # not a picture
            self.assertIsNone(network.imagem("../config.json"))
        finally:
            network.pedir = certo
            shutil.rmtree(Path(TMP) / "imagens")

    def test_equipamento_e_unico(self):
        self.a.mudar_modo("loot")
        self.a.receber(MACA)
        self.a.receber(MACA)
        self.a.receber("texto qualquer")
        self.assertEqual(len(self.a.listas["loot"]), 1)
        self.a.acao({"a": "vestir", "t": MACA})
        self.assertEqual((self.a.listas["loot"], self.a.listas["equipado"]), ([], [MACA]))
        self.a.receber(MACA)  # what is already worn doesn't go to the loot
        self.assertEqual((self.a.listas["loot"], self.a.listas["materiais"]), ([], []))
        json.dumps(self.a.ver())

    def test_uma_so_copia_ouve_os_botoes(self):
        # its own mutex name: opening the real app while this runs must not find the buttons taken
        fora = ("import windows as W; real = W.k32.CreateMutexW; "
                f"W.k32.CreateMutexW = type('K', (), {{'__call__': lambda s, a, b, name: real(a, b, name + '-test{os.getpid()}')}})(); "
                "import app; print(app.so_eu())")
        corre = lambda: subprocess.run([sys.executable, "-c", fora], cwd=A.AQUI, capture_output=True, text=True, timeout=30).stdout.strip()
        if corre() == "False":
            self.skipTest("a aplicação está aberta")
        p = subprocess.Popen([sys.executable, "-c", fora + "; import sys; sys.stdout.flush(); sys.stdin.read()"], cwd=A.AQUI, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual((p.stdout.readline().strip(), corre()), ("True", "False"))
        finally:
            p.communicate("")
        self.assertEqual(corre(), "True")

    def test_estrutura_do_windows(self):
        self.assertEqual(ctypes.sizeof(W.INPUT), 40)


    def test_stash(self):
        self.a.log.nivel = 20
        velha = BOTAS.replace("Swift Path", "Irma").replace("+26(20-29)", "+27(20-29)")
        self.a.listas["equipado"] = [BOTAS]
        self.a.listas["loot"] = [velha.replace("Armour: 27", "Requires: Level 15\nArmour: 27"), item("Daggers", "Magic", "Faca")]
        self.assertTrue(self.a.acao({"a": "stash_todos"}))
        self.assertEqual((len(self.a.listas["loot"]), len(self.a.listas["stash"])), (1, 1))
        self.assertEqual(len(n.ler_lista(A.F["stash"])), 1)
        while not self.a.avisos.empty():
            self.a.avisos.get()
        self.a.log.nivel = 27  # 12 levels above: no longer makes sense, and says so only once
        self.a.rever_stash()
        self.a.rever_stash()
        self.assertEqual(self.a.avisos.qsize(), 1)
        self.assertIn("DISENCHANT", self.a.avisos.get()[0])
        self.assertEqual(self.a.ver()["stash"][0]["v"], "DISENCHANT")
        t = self.a.listas["stash"][0]
        self.a.acao({"a": "vestir", "de": "stash", "t": t})
        self.assertEqual((self.a.listas["stash"], self.a.listas["equipado"]), ([BOTAS], [t]))  # they swapped places

    def test_charm_nao_conta_como_resistencia(self):
        c = n.ler_item(item("Charms", "Normal", "Sapphire Charm", "+25% to Cold Resistance"))
        self.assertEqual(n.resistencias([c], [], 1)["Frio"], 0)

    def test_teclas_trocam(self):
        self.a.log.nivel = 20
        self.a.acao({"a": "barra", "skill": "Boneshatter", "v": "Q"})
        b = {x["skill"]: x["tecla"] for x in self.a.barra()}
        self.assertEqual((b["Boneshatter"], b["Rolling Slam"]), ("Q", "Rato dir."))

    def test_supports_e_atributos(self):
        self.a.log.nivel = 20
        self.a.build["fases"] = [{"de": 16, "ate": 100, "skills": [
            {"nome": "Mace Strike", "supports": ["Concentrated Area"]}, {"nome": "Rolling Slam", "supports": ["Rapid Attacks I"]},
            {"nome": "Boneshatter", "supports": ["Magnified Area I"]}, {"nome": "Leap Slam", "supports": ["Brink I"]}]}]
        self.a.sk["tenho"] = {k: True for k in ("Mace Strike", "Rolling Slam", "Boneshatter", "Boneshatter|Magnified Area I", "Rolling Slam|Brink I", "Perfect Strike")}
        self.a.sk["atr"] = {"Int": 7}
        self.a.listas["materiais"] = [item("Uncut Support Gems", "Currency", f"Uncut Support Gem (Level {i})") for i in (1, 1, 2, 5)]
        fazer, espera = self.a.tarefas_skills()
        self.assertFalse([x for x in fazer if "Brink" in x or "Concentrated" in x or "Frost" in x])
        self.assertEqual(sorted(x["falta"] for x in espera), [3])  # Concentrated Area asks for 10
        self.a.acao({"a": "atr", "k": "Int", "v": 12})
        fazer, espera = self.a.tarefas_skills()
        self.assertEqual(espera, [])
        self.assertTrue([x for x in fazer if "Concentrated Area no Mace Strike" in x])
        self.a.log.nivel = 22  # now Leap Slam can take Brink I
        self.a.sk["tenho"]["Leap Slam"] = True
        self.assertIn("Muda Brink I de Rolling Slam para Leap Slam.", self.a.tarefas_skills()[0])

    def test_requisitos_das_gems(self):
        self.a.log.nivel = 23
        self.assertEqual((self.a.pede("Earthshatter", 7), self.a.pede("War Banner", 4)), ({"Str": 41}, {"Str": 13, "Dex": 13}))
        self.a.build["fases"] = [{"de": 23, "ate": 100, "skills": [
            {"nome": x, "supports": []} for x in ("Boneshatter", "Earthshatter", "Leap Slam")]}]
        self.a.sk.update(tenho={"Boneshatter": True}, gem={"Boneshatter": 5}, atr={"Str": 40, "Int": 7})
        self.a.listas["materiais"] = [item("Uncut Skill Gems", "Currency", f"Uncut Skill Gem (Level {i})") for i in (6, 7)]
        fazer, espera = self.a.tarefas_skills()
        self.assertTrue([x for x in fazer if "Boneshatter de 5 para 6" in x])
        self.assertFalse([x for x in fazer if "Earthshatter" in x or "Leap Slam" in x or "para 7" in x])
        self.assertEqual(espera[0]["a"], "Str")
        self.assertTrue([x for x in espera if "Earthshatter" in x["t"] and "41 Str" in x["t"] and "Guarda" in x["t"]])
        self.assertIn("41 Str", self.a.uso("Uncut Skill Gem (Level 7)"))
        self.a.sk["atr"]["Str"] = 41
        fazer = self.a.tarefas_skills()[0]
        self.assertTrue([x for x in fazer if "Cria Earthshatter" in x])
        self.assertTrue([x for x in fazer if "Boneshatter de 5 para 6" in x])  # the level 7 one is for the new skill
        json.dumps(self.a.ver())

    def test_nada_se_gasta_no_que_vai_sair(self):
        """The build replaces Rolling Slam: with the new skills at hand, gems can't go into it."""
        f = lambda de, ate, *xs: {"de": de, "ate": ate, "skills": [{"nome": x, "supports": ["Brink I"] if x == "Rolling Slam" else []} for x in xs]}
        self.a.build["fases"] = [f(1, 15, "Boneshatter", "Rolling Slam", "Frost Bomb"), f(16, 22, "Boneshatter", "Rolling Slam", "Earthshatter", "Leap Slam"),
                                 f(23, 100, "Boneshatter", "Earthshatter", "Leap Slam")]
        self.a.sk.update(tenho={"Boneshatter": True, "Rolling Slam": True}, gem={"Boneshatter": 7, "Rolling Slam": 5}, atr={"Str": 60, "Int": 7})
        self.a.listas["materiais"] = [item("Uncut Skill Gems", "Currency", f"Uncut Skill Gem (Level {i})") for i in (6, 7)]
        for nivel in (22, 24, 100):
            self.a.log.nivel = nivel
            fazer, espera = self.a.tarefas_skills()
            self.assertNotIn("Rolling Slam", str(fazer), nivel)
            self.assertEqual(espera, [], nivel)  # nor an Int node because of Frost Bomb
            self.assertEqual(fazer, ["Cria Earthshatter com a tua Uncut Skill Gem de nível 7."], nivel)  # there's no gem for Leap Slam: it doesn't show
            self.assertNotIn("Rolling Slam", self.a.uso("Uncut Skill Gem (Level 6)") + str(self.a.ver()["gems"]["prioridade"]))
        self.a.log.nivel = 18  # far from the swap it's still worth it
        self.assertIn("Sobe Rolling Slam de 5 para 6", str(self.a.tarefas_skills()[0]))
        self.assertIn("Rolling Slam", self.a.uso("Uncut Skill Gem (Level 6)"))
        self.assertIn("Earthshatter (nível 22+)", self.a.ver()["gems"]["prioridade"])

    def test_so_manda_fazer_o_que_se_pode(self):
        """Without the gem it doesn't show; with it, it shows, and "Done" spends it."""
        um = lambda nome, q=1: item("Stackable Currency", "Currency", nome, f"Stack Size: {q}/20")
        self.a.log.nivel = 25
        self.a.build["fases"] = [{"de": 1, "ate": 100, "skills": [{"nome": "Boneshatter", "supports": ["Impact Shockwave", "Magnified Area I", "Heavy Swing"]},
                                                                  {"nome": "Leap Slam", "supports": []}, {"nome": "Herald of Ash", "supports": []}]}]
        self.a.meu("bonus")["a1-king"] = True  # they have Spirit
        self.a.sk.update(tenho={"Boneshatter": True}, gem={"Boneshatter": 6}, atr={})
        self.a.listas["materiais"] = []
        self.assertIn("Conta os teus materiais", self.a.tarefas_skills()[0][0])
        self.a.listas["materiais"] = [um("Uncut Skill Gem (Level 6)"), um("Exalted Orb", 3)]
        self.assertEqual(self.a.tarefas_skills(), ([], []))
        self.a.listas["materiais"] += [um("Uncut Skill Gem (Level 7)", 2), um("Uncut Spirit Gem (Level 5)"), um("Uncut Support Gem (Level 4)", 3)]
        fazer = self.a.tarefas_skills()[0]
        self.assertEqual(sorted(x.split(" com ")[0] for x in fazer), ["Cria Herald of Ash", "Cria Leap Slam", "Põe Impact Shockwave no Boneshatter",
                                                                      "Põe Magnified Area I no Boneshatter", "Sobe Boneshatter de 6 para 7"])  # the third support has no slot
        self.assertFalse(self.a.acao({"a": "fiz", "t": "outra coisa"}))
        for x in fazer:
            self.assertTrue(self.a.acao({"a": "fiz", "t": x}), x)
        tem = lambda: {m["nome"]: m["total"] for m in n.contar_materiais(self.a.listas["materiais"])}
        self.assertEqual(tem(), {"Exalted Orb": 3, "Uncut Skill Gem (Level 6)": 1, "Uncut Support Gem (Level 4)": 1})
        self.assertEqual((self.a.sk["gem"]["Leap Slam"], self.a.sk["gem"]["Boneshatter"], self.a.tarefas_skills()[0]), (7, 7, []))
        self.a.listas["materiais"].append(um("Lesser Jeweller's Orb"))
        self.assertIn("Abre primeiro o lugar", self.a.tarefas_skills()[0][0])
        self.a.acao({"a": "fiz", "t": self.a.tarefas_skills()[0][0]})
        self.assertEqual(tem(), {"Exalted Orb": 3, "Uncut Skill Gem (Level 6)": 1})
        self.a.acao({"a": "tenho", "k": "War Banner", "v": True})
        self.a.acao({"a": "desfazer"})  # undoes "Done" and not what was ticked afterwards
        self.assertEqual((self.a.sk["tenho"].get("Boneshatter|Heavy Swing"), self.a.sk["tenho"]["War Banner"], self.a.sk["tenho"]["Leap Slam"]), (None, True, True))

    def test_supports_somam_o_pedido(self):
        self.a.log.nivel = 23
        self.a.build["fases"] = [{"de": 23, "ate": 100, "skills": [{"nome": "Boneshatter", "supports": ["Impact Shockwave", "Heavy Swing"]}]}]
        self.a.sk.update(tenho={"Boneshatter": True}, gem={"Boneshatter": 1}, atr={"Str": 9})
        self.a.listas["materiais"] = [item("Uncut Support Gems", "Currency", f"Uncut Support Gem (Level {i})") for i in (1, 4)]
        fazer, espera = self.a.tarefas_skills()
        self.assertEqual((len([x for x in fazer if x.startswith("Põe")]), len([x for x in espera if "supports" in x["t"]])), (1, 1))

    def test_onde_na_zona(self):
        self.a.log.zona = "Clearfell"
        b = next(b for b in self.a.ver()["bonus"] if b["aqui"])
        self.assertIn("neve", b["onde"])

    def test_nivel_extra(self):
        self.a.listas["equipado"] = [item("Gloves", "Rare", "Talons", "+1 to Level of all Melee Skills"), BOTAS]
        self.assertEqual((self.a.nivel_extra("Boneshatter"), self.a.nivel_extra("Frost Bomb")), (1, 0))

    def test_unmet_com_atributos_novos(self):
        t = item("Boots", "Rare", "Spur", "Requires: Level 16, 14 (unmet) Int")
        self.a.sk["atr"] = {"Int": 7}
        self.assertTrue(self.a.item(t)["falta_atributo"])
        self.a.sk["atr"] = {"Int": 14}
        self.assertEqual(self.a.item(t)["falta_atributo"], [])

    def test_melhorias(self):
        maca = item("Two Hand Maces", "Magic", "Serrated", "Requires: Level 16", "{ Prefix Modifier }", "60% increased Physical Damage")
        m = n.melhorias([n.ler_item(maca)], {"Orb of Augmentation": 5, "Artificer's Orb": 1, "Lesser Iron Rune": 2}, 20, {"Fogo": 40, "Frio": 30, "Raio": 40})
        self.assertEqual([p[0] for p in m[0]["passos"]], ["Orb of Augmentation", "Artificer's Orb", "Lesser Iron Rune"])
        self.assertEqual(n.melhorias([n.ler_item(maca)], {}, 20, {"Fogo": 0, "Frio": 0, "Raio": 0}), [])


def pob_xml(nome="Eu", nos="1,2,3", vida="{range:0.667}+(20-29) to maximum Life"):
    """Excerpt of what Path of Building 0.27.0 saves."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<PathOfBuilding2>
<Build className="Warrior" level="23"><PlayerStat stat="Str" value="55"/><PlayerStat stat="Dex" value="45"/><PlayerStat stat="Int" value="7"/></Build>
<Import lastCharacterHash="{hashlib.sha1(nome.encode()).hexdigest()}"/>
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
{vida}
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
<Tree activeSpec="1"><Spec nodes="{nos}"/></Tree>
</PathOfBuilding2>"""


class Pob(unittest.TestCase):
    def setUp(self):
        for f in (*Path(TMP).iterdir(), *Path(POB).iterdir()):
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()
        self.a.log.nome, self.a.log.nivel, self.a.log.passivas = "Eu", 23, {"a": "A", "b": "B"}
        self.a.sk.update(tenho={"Frost Bomb": True}, gem={}, atr={"Str": 40})

    def test_importa(self):
        (Path(POB) / "eu.xml").write_text(pob_xml(), encoding="utf-8")
        self.a.ver_pob()
        eq = {i["slot"]: i for i in self.a.equipados()}
        self.assertEqual((eq["Arma"]["dps"], eq["Arma"]["sockets"], eq["Arma"]["n_runas"], eq["Arma"]["nivel"]), (75.9, 2, 1, 16))
        self.assertEqual((eq["Botas"]["stats"]["vida"], eq["Botas"]["stats"]["Raio"], eq["Botas"]["stats"]["armadura"]), (26, 8, 27))
        self.assertEqual(eq["Frasco de vida"]["recupera"], 372)
        self.assertEqual(self.a.sk["tenho"], {"Mace Strike": True, "Boneshatter": True, "Boneshatter|Impact Shockwave": True})
        self.assertEqual((self.a.sk["gem"]["Boneshatter"], self.a.sk["atr"]["Str"]), (6, 55))
        for f in ("inventario.anterior.txt", "skills.anterior.json"):  # what the import replaced can be recovered
            self.assertTrue((self.a.pasta / f).is_file(), f)
        json.dumps(self.a.ver())
        self.a.sk["atr"]["Str"] = 60  # the same file doesn't overwrite again what the player typed
        self.a.ver_pob()
        self.assertEqual(self.a.sk["atr"]["Str"], 60)

    def test_texto_do_jogo_vale_mais(self):
        jogo = item("Boots", "Rare", "Swift Path\nRough Greaves", "Armour: 27 (augmented)", "+26(20-29) to maximum Life", "+8(6-10)% to Lightning Resistance")
        self.a.listas["loot"] = [jogo, MACA]
        (Path(POB) / "eu.xml").write_text(pob_xml(), encoding="utf-8")
        self.a.ver_pob()
        self.assertIn(jogo, self.a.listas["equipado"])
        self.assertEqual(self.a.listas["loot"], [MACA])
        (Path(POB) / "eu.xml").write_text(pob_xml(vida="+90 to maximum Life"), encoding="utf-8")
        self.a.cfg["pob"]["visto"] = 0
        self.a.ver_pob()  # the item changed: the old text no longer counts
        self.assertNotIn(jogo, self.a.listas["equipado"])

    def test_o_que_nao_importa(self):
        self.a.listas["equipado"] = [BOTAS]
        (Path(POB) / "guia.xml").write_text(pob_xml(nome="Outro"), encoding="utf-8")
        (Path(POB) / "meio.xml").write_text(pob_xml()[:300], encoding="utf-8")
        self.a.ver_pob()
        self.assertEqual((self.a.listas["equipado"], self.a.sk["tenho"], self.a.sk["atr"]), ([BOTAS], {"Frost Bomb": True}, {"Str": 40}))
        (Path(POB) / "meio.xml").write_text(pob_xml(nos="1"), encoding="utf-8")  # tree not imported
        self.a.ver_pob()
        self.assertEqual((self.a.sk["atr"], len(self.a.listas["equipado"])), ({"Str": 40}, 3))
        self.assertIn("árvore", self.a.cfg["pob"]["msg"])


def ring(name, *lines):
    return item("Rings", "Rare", name, *lines)


def weapon(cls, name, damage, level=0):
    return item(cls, "Rare", name, f"Physical Damage: {damage}", "Attacks per Second: 1.20", "--------", f"Requires: Level {level}")


SHIELD = item("Shields", "Rare", "Old Wall\nTower Shield", "+90 to maximum Life", "+40% to Cold Resistance")


class ReviewItems(unittest.TestCase):
    """Advice that must never destroy or mislead: review wave 2."""
    def test_stash_keeps_jewellery_and_better_items(self):
        worn = [n.ler_item(ring("Old\nSapphire Ring", "+20 to maximum Life", "+30% to Fire Resistance"))] * 2
        stored = n.ler_item(ring("Doom\nRuby Ring", "+30 to maximum Life", "+20% to Cold Resistance"))
        res = {"Fogo": 30, "Frio": 0, "Raio": 0, "Caos": 0}
        self.assertEqual(n.avaliar_stash(stored, worn, 40, res)[0], n.avaliar(stored, worn, 40, res)[0])

    def test_second_weapon_set_is_never_junk(self):
        build = {"armas": {"Bows", "Spears"}, "charms": []}
        spear = [n.ler_item(weapon("Spears", "Big\nSpear", "60-90", 30))]
        bow = n.ler_item(weapon("Bows", "Plain\nBow", "10-20", 1))
        self.assertEqual(n.avaliar(bow, spear, 40, build=build)[0], "TALVEZ")
        self.assertEqual(n.avaliar_stash(bow, spear, 40, build=build)[0], "TALVEZ")

    def test_two_hands_and_shield(self):
        maul, shield = weapon("Two Hand Maces", "Big\nMaul", "60-90"), SHIELD
        one = weapon("One Hand Maces", "Small\nMace", "30-40")
        two_handed = {"armas": {"Two Hand Maces"}, "charms": []}
        self.assertEqual(n.equipar([one, shield], maul, build=two_handed)[0], [maul])
        self.assertEqual(n.equipar([maul], shield, build=two_handed)[0], [shield])
        both = {"armas": {"Two Hand Maces"}, "escudos": {"Shields"}, "charms": []}  # the build uses both
        self.assertEqual(n.equipar([shield], maul, build=both)[0], [shield, maul])
        v, r = n.avaliar(n.ler_item(shield.replace("Old Wall", "New Wall")), [n.ler_item(maul)], 40, build={"armas": set(), "charms": []})
        self.assertNotEqual(v, "EQUIPAR")
        v, r = n.avaliar(n.ler_item(maul), [n.ler_item(one), n.ler_item(shield)], 40, build={"armas": {"Two Hand Maces", "One Hand Maces"}, "charms": []})
        self.assertEqual(v, "TALVEZ")
        self.assertIn("Old Wall", " ".join(r))

    def test_spell_weapon_is_not_swapped_for_dps(self):
        wand = [n.ler_item(item("Wands", "Rare", "Spell\nWand", "+3 to Level of all Spell Skills"))]
        club = n.ler_item(item("One Hand Maces", "Normal", "Wooden Club", "Physical Damage: 6-10", "Attacks per Second: 1.45"))
        self.assertEqual(n.avaliar(club, wand, 10, build={"armas": set(), "charms": []})[0], "GUARDAR")

    def test_corrupted_and_socket_limits(self):
        chest = item("Body Armours", "Rare", "Bad\nPlate", "Armour: 100", "--------", "Requires: Level 30", "--------", "Corrupted")
        mats = {"Artificer's Orb": 3, "Orb of Augmentation": 1}
        res = {"Fogo": 0, "Frio": 0, "Raio": 0}
        self.assertEqual(n.melhorias([n.ler_item(chest)], mats, 32, res), [])
        mace = n.ler_item(weapon("One Hand Maces", "Small\nMace", "30-40", 30))
        got = n.melhorias([mace], {"Artificer's Orb": 3}, 32, res)
        self.assertEqual(len(got[0]["passos"]), 1)
        two = item("One Hand Maces", "Normal", "Exceptional Mace", "Physical Damage: 3-4", "Attacks per Second: 1.20", "--------", "Sockets: S S")
        self.assertEqual(n.descartar(n.ler_item(two))[0], "VER PREÇO")

    def test_random_items_keep_the_safety_rules(self):
        rnd = random.Random(1)
        classes = ["Rings", "Boots", "Helmets", "Two Hand Maces", "One Hand Maces", "Shields", "Amulets"]

        def one(i):
            cls = rnd.choice(classes)
            lines = [f"+{rnd.randint(5, 90)} to maximum Life", f"+{rnd.randint(5, 40)}% to {rnd.choice(['Fire', 'Cold', 'Lightning'])} Resistance"]
            if cls.endswith("Maces"):
                lines += [f"Physical Damage: {rnd.randint(5, 40)}-{rnd.randint(41, 90)}", "Attacks per Second: 1.20"]
            return n.ler_item(item(cls, rnd.choice(["Normal", "Magic", "Rare"]), f"Item {i}\nBase", *lines, "--------", f"Requires: Level {rnd.randint(1, 40)}"))
        for i in range(600):
            worn, x, level = [one(-k) for k in range(rnd.randint(1, 4))], one(i), rnd.randint(1, 60)
            loot, stored = n.avaliar(x, worn, level)[0], n.avaliar_stash(x, worn, level)[0]
            if stored in n.LIXO and loot not in n.LIXO:  # only age may demote, never jewellery nor something worth more points
                same = [e for e in worn if e["slot"] == x["slot"]]
                self.assertNotIn(x["slot"], ("Anel", "Amuleto", "Cinto"))
                self.assertGreaterEqual(level - x["nivel"], 12)
                self.assertTrue(same and not n.clearly_better(x, n.trocado(same)), x["texto"])
            if x["slot"] == "Escudo" and any(e["classe"] in n.DUAS_MAOS for e in worn):
                self.assertNotEqual(loot, "EQUIPAR")


class ReviewData(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def test_endgame_town_and_hideout_count_as_town(self):
        log = n.Log("x")
        for area, town in (("G_Endgame_Town", True), ("GuildHideout__", True), ("G1_town", True), ("MapHideoutX", False), ("G1_1", False)):
            log.linha(f'2026/12/22 14:35:07 1 a [INFO Client 1] Generating level 65 area "{area}" with seed 1')
            self.assertEqual(log.na_cidade(), town, area)

    def test_every_boss_has_tips_in_english(self):
        n.usar_lingua(A.AQUI / "languages/en.json")
        self.addCleanup(n.usar_lingua, None)
        d = n.juntar_dados((A.AQUI / "data.json").read_text(encoding="utf-8"), {"nome": "", "link": "", "fases": [], "asc": "x"}, ({}, {}), [])
        self.assertEqual([b["nome"] for b in d["bosses"] if b["nome"] not in d["dicas_bosses"]], [])

    def test_bad_advice_file_does_not_stop_the_app(self):
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice/broken.json").write_text("{,}", encoding="utf-8")
        (Path(TMP) / "advice/no_builds.json").write_text("{}", encoding="utf-8")
        (Path(TMP) / "advice/bom.json").write_text('{"builds": []}', encoding="utf-8-sig")
        a = A.App()
        self.assertEqual(a.build["nome"], "Titan")
        self.assertIn("broken.json", a.ver()["erro_build"])


class ReviewFailures(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()

    def test_interrupted_character_switch_keeps_both_apart(self):
        self.a.cfg["principal"] = "Alice"
        other = A.PASTA / "personagem-Bob"  # resolved: the temporary folder may have a short name (RUNNER~1)
        other.mkdir()
        (other / "loot.txt").write_text("x\n=====\n", encoding="utf-8")
        before, real = self.a.pasta, n.ler_lista
        with mock.patch.object(n, "ler_lista", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.a.abrir_dados("Bob")
        self.assertEqual((self.a.pasta, A.F["equipado"].parent), (before, before))
        self.a.abrir_dados("Bob")
        self.assertEqual(self.a.pasta, other)

    def test_state_file_that_cannot_be_written_does_not_stop_anything(self):
        with mock.patch.object(n, "gravar", side_effect=PermissionError):
            self.a.resumo()

    def test_spirit_skill_waits_for_spirit(self):
        self.a.build["fases"] = [{"de": 1, "ate": 100, "skills": [{"nome": "Herald of Ash", "supports": []}]}]
        self.a.sk.update(tenho={"Boneshatter": True})
        self.a.listas["materiais"] = [item("Uncut Spirit Gems", "Currency", "Uncut Spirit Gem (Level 5)")]
        self.a.log.nivel = 25
        fazer = self.a.tarefas_skills()[0]
        self.assertIn("ainda não te vejo Spirit", fazer[0])
        self.assertNotIn(fazer[0], self.a.como)  # no "Done" button for something that wasn't made
        self.a.meu("bonus")["a1-king"] = True
        self.assertTrue(self.a.tarefas_skills()[0][0].startswith("Cria Herald of Ash"))

    def test_done_on_an_upgrade_spends_what_was_shown(self):
        orb = item("Stackable Currency", "Currency", "Orb of Transmutation", "Stack Size: 2/40")
        self.a.listas["equipado"] = [item("Boots", "Normal", "Rough Greaves", "Armour: 20")]
        self.a.listas["materiais"] = [orb]
        key = next(m["slot"] + "|" + m["nome"] for m in self.a.ver()["melhorias"])
        self.assertTrue(self.a.acao({"a": "melhorei", "t": key}))
        self.assertIn("Stack Size: 1/", self.a.listas["materiais"][0])
        self.assertFalse(self.a.acao({"a": "melhorei", "t": "Luvas|nada"}))

    def test_two_handed_weapon_takes_the_shield_to_the_stash(self):
        mace = weapon("One Hand Maces", "Small\nMace", "30-40")
        self.a.listas["equipado"] = [mace, SHIELD]
        self.a.listas["loot"] = [weapon("Two Hand Maces", "Big\nMaul", "60-90")]
        self.assertTrue(self.a.acao({"a": "vestir", "t": self.a.listas["loot"][0]}))
        self.assertEqual(len(self.a.listas["equipado"]), 1)
        self.assertIn(SHIELD, self.a.listas["loot"] + self.a.listas["stash"])  # sorted, never lost

    def test_log_found_later_is_read_quietly(self):
        f = Path(TMP) / "Later.txt"
        f.write_text("".join(f"2026/12/22 14:35:07 1 a [INFO Client 1] {l}\n" for l in
                             ("Async connecting to a.login.com", ": Bob (Titan) is now level 33")), encoding="utf-8")
        while not self.a.avisos.empty():
            self.a.avisos.get()
        self.a.open_log(f)
        self.assertEqual((self.a.log.nivel, self.a.cfg["log"], self.a.avisos.empty()), (33, str(f), True))


def rings(n_, *mods):
    return item("Rings", "Rare", f"Ring {n_}\nIron Ring", *mods)


def boots(name, rarity="Normal", *mods):
    return item("Boots", rarity, name + ("\nRough Greaves" if rarity != "Normal" else ""), "Armour: 20", *mods)


def fresh():
    for f in Path(TMP).iterdir():
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    a = A.App()
    a.mudar_modo("loot")  # a first run starts by recording what is worn
    return a


def orbs(name, q):
    return item("Stackable Currency", "Currency", name, f"Stack Size: {q}/40")


class ReviewFlows(unittest.TestCase):
    def setUp(self):
        self.a = fresh()

    def queued(self):
        out = []
        while not self.a.avisos.empty():
            out.append(self.a.avisos.get())
        return out

    def test_out_of_date_attribute_does_not_stop_anything(self):
        self.a.sk["atr"] = {"Int": 7}
        self.a.listas["equipado"] = [item("Amulets", "Rare", "Old\nGold Amulet", "+12 to Intelligence")]
        self.a.receber(item("Amulets", "Rare", "New\nGold Amulet", "+90 to maximum Life"))
        self.assertEqual(len(self.a.listas["loot"]), 1)
        self.assertTrue(self.a.ver()["loot"])

    def test_done_upgrade_leaves_the_screen_until_the_piece_is_copied_again(self):
        self.a.listas["equipado"] = [boots("Rough Greaves")]
        self.a.listas["materiais"] = [orbs("Orb of Transmutation", 3)]
        m = self.a.ver()["melhorias"][0]
        self.assertTrue(self.a.acao({"a": "melhorei", "t": m["slot"] + "|" + m["nome"]}))
        v = self.a.ver()
        self.assertEqual((v["melhorias"], v["copiar_outra"]), ([], ["Rough Greaves"]))
        self.assertFalse(self.a.acao({"a": "melhorei", "t": m["slot"] + "|" + m["nome"]}))  # a second click spends nothing
        self.assertIn("Stack Size: 2/", self.a.listas["materiais"][0])
        self.a.acao({"a": "desfazer"})
        self.assertEqual((len(self.a.ver()["melhorias"]), self.a.ver()["copiar_outra"]), (1, []))

    def test_item_the_character_cannot_use_keeps_its_name(self):
        t = "Item Class: Boots\nRarity: Rare\nYou cannot use this item. Its stats will be ignored\n--------\nSwift Path\nRough Greaves\n--------\nArmour: 20"
        self.assertEqual((n.ler_item(t)["nome"], n.ler_item(t)["base"]), ("Swift Path", "Rough Greaves"))

    def test_stack_with_any_thousands_separator(self):
        for sep in ("\u202f", " ", "'", ".", ","):
            left = n.gastar([orbs("Regal Orb", f"2{sep}448")], "Regal Orb")
            self.assertEqual(n.ler_item(left[0])["pilha"], 2447, repr(sep))

    def test_half_an_emoji_in_a_build_still_reaches_the_window(self):
        f = Path(TMP) / "emoji.build"
        f.write_text(json.dumps(TITAN | {"name": "Titan \ud83d"}), encoding="utf-8")
        json.dumps(n.ler_build(f, self.a.gems, self.a.nos, self.a.bases)["nome"], ensure_ascii=False).encode("utf-8")

    def test_wrong_types_in_files_do_not_stop_the_start(self):
        (Path(TMP) / "skills.json").write_text('{"atr": {"Str": "50"}, "gem": {"X": "5"}}', encoding="utf-8")
        (Path(TMP) / "config.json").write_text('{"pob": {}, "personagens": {"Bob": 5}, "modo": "loja"}', encoding="utf-8-sig")
        a = A.App()
        a.ver()
        self.assertEqual((a.sk["atr"], a.cfg["personagens"].get("Bob"), a.cfg["modo"]), ({}, None, "loot"))
        self.assertFalse(list(Path(TMP).glob("*.estragado*")))  # a BOM is not damage

    def test_broken_advice_is_named_and_the_build_still_loads(self):
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice" / "mine.json").write_text('{"builds": [1]}', encoding="utf-8")
        a = A.App()
        self.assertIn("mine.json", a.ver()["erro_build"])
        self.assertTrue(a.build["passos"] or a.build["fases"])

    def test_record_mode_ends_outside_town_and_on_restart(self):
        self.a.listas["equipado"] = [boots("Rough Greaves")]
        self.a.gravar_lista("equipado")
        self.a.listas["loja"] = [boots("Old Offer")]
        self.a.mudar_modo("equipado")
        self.a.log.zona = "Clearfell"
        self.a.novidades(["zona"])  # back through a portal: not a "new" zone
        self.assertEqual((self.a.cfg["modo"], self.a.listas["loja"]), ("loot", []))
        self.a.mudar_modo("equipado")
        self.assertEqual(A.App().cfg["modo"], "loot")

    def test_undo_names_the_action_and_covers_the_ticks(self):
        act = self.a.ver()["bonus"][0]["ato"]
        self.assertEqual(self.a.ver()["desfazer"], "")
        self.a.acao({"a": "bonus_ato", "ato": act})
        self.assertEqual(self.a.ver()["desfazer"], "bónus marcados")
        self.a.acao({"a": "desfazer"})
        self.assertFalse(any(self.a.meu("bonus").values()))
        ids = [p["id"] for p in self.a.arvore()["passos"] if not p["asc"]]
        self.a.acao({"a": "passivas_ate", "id": ids[-1]})
        self.a.acao({"a": "desfazer"})
        self.assertFalse(any(self.a.meu("passivas").values()))

    def test_each_button_changes_only_what_it_says(self):
        ring = [rings(i, "+10 to maximum Life") for i in range(4)]
        orb, regal = orbs("Orb of Transmutation", 2), orbs("Regal Orb", 1)
        start = {"equipado": [ring[0]], "loot": [ring[1], ring[2]], "stash": [ring[3]], "loja": [], "materiais": [orb, orb, regal]}
        for action, expected in (
                ({"a": "tirar", "lista": "loot", "t": ring[2]}, {"loot": [ring[1]]}),
                ({"a": "limpar_loot"}, {"loot": []}),
                ({"a": "tirar_material", "nome": "Orb of Transmutation"}, {"materiais": [orb, regal]}),
                ({"a": "so_ultimo", "nome": "Orb of Transmutation"}, {"materiais": [regal, orb]}),
                ({"a": "use_one", "nome": "Regal Orb"}, {"materiais": [orb, orb]}),
                ({"a": "stash", "t": ring[1]}, {"loot": [ring[2]], "stash": [ring[3], ring[1]]})):
            self.a.listas = {k: list(v) for k, v in start.items()}
            self.assertTrue(self.a.acao(action), action)
            self.assertEqual(self.a.listas, start | expected, action)
            for k, v in expected.items():
                self.assertEqual(n.ler_lista(A.F[k]), self.a.listas[k], action)
            self.a.acao({"a": "desfazer"})
            self.assertEqual(self.a.listas, start, action)

    def test_window_views_never_say_to_destroy_what_is_protected(self):
        """Random rounds through what the window really shows; "Sorted out" takes off exactly the lines it counts."""
        r = random.Random(3)
        pool = [rings(1, "+10 to maximum Life"), rings(2, "+90 to maximum Life"), boots("Rough Greaves"), boots("B", "Rare", "+80 to maximum Life"),
                item("Boots", "Unique", "U\nRough Greaves", "Armour: 5"), item("Boots", "Rare", "Q\nRough Greaves", "Unidentified"),
                item("Charms", "Magic", "Charm", "Used when you are hit"), item("Tinctures", "Rare", "T\nStrange Tincture"),
                item("Boots", "Normal", "Old Greaves", "Armour: 1"), weapon("Two Hand Maces", "Big\nMaul", "60-90"), SHIELD]
        for _ in range(60):
            self.a.log.nivel = r.randint(1, 80)
            self.a.sk["atr"] = {k: r.randint(1, 300) for k in ("Str", "Dex", "Int") if r.random() < .5}
            self.a.listas.update(equipado=r.sample(pool, 3), loot=r.sample(pool, 4), stash=r.sample(pool, 3))
            v = self.a.ver()
            for x in v["loot"] + v["stash"]:
                if x["v"] in n.LIXO:
                    self.assertFalse(x["raridade"] == "Unique" or x["base"] in ("Charms", "Tinctures") or x["nome"] in ("Q", "Charm"), x)
            for line in v["na_cidade"]:
                if line[2]:
                    before = len(self.a.listas["loot"] + self.a.listas["stash"])
                    listed = sum(x["v"] == line[2] for x in self.a.ver()["loot"] + self.a.ver()["stash"])
                    self.a.acao({"a": "tratados", "v": line[2]})
                    self.assertEqual(before - len(self.a.listas["loot"] + self.a.listas["stash"]), listed, line)


class ReviewSaving(unittest.TestCase):
    def setUp(self):
        self.a = fresh()

    def test_interrupted_save_keeps_the_old_content(self):
        f = Path(TMP) / "x.txt"
        n.gravar(f, "old")
        told, real = [], n.falha_ao_gravar
        n.falha_ao_gravar = told.append
        try:
            with mock.patch.object(os, "fsync", side_effect=OSError), mock.patch.object(time, "sleep"):
                with self.assertRaises(OSError):
                    n.gravar(f, "new")
        finally:
            n.falha_ao_gravar = real
        self.assertEqual((f.read_text(encoding="utf-8"), told), ("old", [f]))

    def test_interrupted_move_duplicates_and_never_loses(self):
        for action in ("stash", "vestir"):
            t = rings(action, "+10 to maximum Life")
            self.a.listas["loot"] = [t]
            self.a.gravar_lista("loot")
            real, calls = self.a.gravar_lista, []

            def second_fails(k):
                calls.append(k)
                if len(calls) == 2:
                    raise OSError
                real(k)
            self.a.gravar_lista = second_fails
            try:
                with self.assertRaises(OSError):
                    self.a.acao({"a": action, "t": t})
            finally:
                self.a.gravar_lista = real
            self.assertTrue(any(t in n.ler_lista(A.F[k]) for k in ("loot", "stash", "equipado")), action)

    def test_everything_survives_a_restart_and_switching_keeps_the_loot(self):
        worn, kept, left = rings(1), rings(2), rings(3)
        for t in (worn, kept, left):
            self.a.receber(t)
        self.a.acao({"a": "vestir", "t": worn})
        self.a.acao({"a": "stash", "t": kept})
        again = A.App()
        self.assertEqual((again.listas["equipado"], again.listas["stash"]), ([worn], [kept]))
        self.assertEqual(n.ler_lista(Path(TMP) / "loot.anterior.txt"), [left])  # loot starts empty and a copy stays
        again.receber(left)
        again.cfg["principal"] = again.dono
        again.abrir_dados("Other")
        again.abrir_dados(again.cfg["principal"])
        self.assertEqual(again.listas["loot"], [left])

    def test_broken_state_file_is_set_aside_and_daily_copy_is_complete(self):
        (Path(TMP) / "skills.json").write_text("{broken", encoding="utf-8")
        other = Path(TMP) / "personagem-Bob"
        other.mkdir()
        for d in (Path(TMP), other):
            for f in ("inventario.txt", "stash.txt", "materiais.txt"):
                (d / f).write_text("x\n=====\n", encoding="utf-8")
        shutil.rmtree(Path(TMP) / "backups", ignore_errors=True)
        A.App()
        self.assertEqual((Path(TMP) / "skills.estragado.json").read_text(encoding="utf-8"), "{broken")
        copy = next((Path(TMP) / "backups").iterdir())
        for f in ("inventario.txt", "stash.txt", "materiais.txt", "personagem-Bob/inventario.txt", "personagem-Bob/stash.txt"):
            self.assertTrue((copy / f).is_file(), f)


class ReviewRules(unittest.TestCase):
    """Each rule that stops an item from being destroyed."""

    def setUp(self):
        self.a = fresh()

    def verdict(self, t, **k):
        return n.avaliar(n.ler_item(t) | {"texto": t}, [n.ler_item(x) | {"texto": x} for x in k.pop("worn", [])], **k)[0]

    def test_unknown_types_and_charms_are_never_junk(self):
        self.assertEqual(self.verdict(item("Tinctures", "Rare", "T\nStrange Tincture")), "GUARDAR")
        self.assertEqual(self.verdict(item("Charms", "Magic", "Charm")), "GUARDAR")

    def test_rare_without_tiers_and_corrupted_with_an_extra_mod_are_priced_first(self):
        worn = [rings(1, "+90 to maximum Life"), rings(2, "+90 to maximum Life")]
        plain = rings(3, "+5 to maximum Life", "--------", "Item Level: 70")
        corrupted = rings(4, "+5% to Cold Resistance (enchant)", "--------", "+5 to maximum Life", "--------", "Corrupted")
        for t in (plain, corrupted):
            self.assertNotIn(self.verdict(t, worn=worn, nivel=80), n.LIXO)

    def test_stash_keeps_old_movement_boots_and_spirit_pieces(self):
        worn = [n.ler_item(boots("W", "Rare", "+90 to maximum Life")) | {"texto": "w"}]
        for mod in ("10% increased Movement Speed", "+30 to Spirit"):
            t = boots("S", "Rare", mod)
            self.assertNotIn(n.avaliar_stash(n.ler_item(t) | {"texto": t}, worn, nivel=60)[0], n.LIXO, mod)

    def test_unique_is_only_cheap_at_one_exalted(self):
        i = n.ler_item(item("Boots", "Unique", "Cheap Boots\nRough Greaves")) | {"texto": "u"}
        for price, may_drop in ((1, True), (2, False)):
            self.a.precos = {"divine": 300, "quando": time.time(), "itens": {"Cheap Boots": price}}
            reasons = " ".join(self.a.com_preco(i, *n.descartar(i))[1])
            self.assertEqual("podes desfazer-te" in reasons, may_drop, price)

    def test_price_list_refuses_other_money_and_picks_the_softcore_league(self):
        leagues = [{"Value": "HC New", "IsCurrent": True, "DivinePrice": 100}, {"Value": "New", "IsCurrent": True, "DivinePrice": 200}]
        items = [{"Name": "", "Text": "Regal Orb", "CurrentPrice": 2}]
        with mock.patch.object(network, "pedir", side_effect=[json.dumps(leagues), json.dumps(items)]), mock.patch.object(n, "gravar"):
            self.assertEqual(network.procurar_precos()["liga"], "New")
        with mock.patch.object(network, "pedir", side_effect=[json.dumps([leagues[1] | {"BaseCurrencyApiId": "divine"}])]):
            with self.assertRaises(ValueError):
                network.procurar_precos()

    def test_build_without_weapons_keeps_shields_and_old_gear_gets_no_materials(self):
        self.assertTrue(n.serve_escudo("Shields", set(), {}))
        old = n.ler_item(boots("Old", "Rare", "+5 to maximum Life")) | {"nivel": 1}
        self.assertEqual(n.melhorias([old], {"Artificer's Orb": 3, "Iron Rune": 3}, 50, {"Fogo": 0}), [])


class ReviewOneClick(unittest.TestCase):
    def test_copy_shortcut_is_exactly_one_ctrl_alt_c(self):
        sent = []
        with mock.patch.object(W, "tecla", lambda scan, solta=False: sent.append((scan, solta))), mock.patch.object(W.time, "sleep"):
            W.copiar_item()
        self.assertEqual(sent, [(0x1D, False), (0x38, False), (0x2E, False), (0x2E, True), (0x38, True), (0x1D, True)])
        sent.clear()

        def fails(scan, solta=False):
            if (scan, solta) == (0x38, False):
                raise OSError
            sent.append((scan, solta))
        with mock.patch.object(W, "tecla", fails), mock.patch.object(W.time, "sleep"), self.assertRaises(OSError):
            W.copiar_item()
        self.assertEqual({s for s, up in sent if up}, {0x1D, 0x38, 0x2E})  # nothing stays held

    def test_a_key_counts_only_while_it_is_down(self):
        for state, down in ((-32767, True), (1, False), (0, False)):  # 1 = pressed some time since the last look
            with mock.patch.object(W, "u32") as u:
                u.GetAsyncKeyState.return_value = state
                self.assertEqual(W.premida(5), down, state)

    def test_every_modifier_blocks_sending(self):
        for key in (0x10, 0x11, 0x12):
            with mock.patch.object(W, "premida", lambda vk: vk == key):
                self.assertTrue(W.a_usar_modificadores())

    def test_only_the_button_loop_can_send(self):
        forbidden = {"copiar_item", "tecla", "SendInput", "keybd_event", "mouse_event", "PostMessageW", "PostMessageA", "SendMessageW", "SendMessageA"}
        used = []
        for f in sorted(A.AQUI.glob("*.py")):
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
        self.assertEqual(used, [("app.py", "ciclo_teclas", "copiar_item")])

    def test_main_starts_at_most_one_button_loop(self):
        def run(args, alone=True):
            started = []
            app = mock.MagicMock()
            thread = lambda target, daemon=None, args=(): types.SimpleNamespace(start=lambda: started.append(target))
            with mock.patch.object(A.sys, "argv", ["app.py", *args]), mock.patch.object(A, "pedir", return_value=None), \
                    mock.patch.object(A, "servidor", return_value=mock.MagicMock()), mock.patch.object(A, "App", return_value=app), \
                    mock.patch.object(A, "so_eu", return_value=alone), mock.patch.object(A.threading, "Thread", thread), \
                    mock.patch.object(A, "abrir_janela"), mock.patch.object(A, "avisos"), mock.patch.object(A.u32, "MessageBoxW") as box:
                A.main()
            self.assertFalse(box.called)
            return started.count(app.ciclo_teclas)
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
        with mock.patch.object(A, "jogo_a_frente", return_value=None):
            self.log("Async connecting to a.login.com", ": Alice (Titan) is now level 20")
            self.a.log_round()
            self.a.receber(rings("alice"))
            self.log("Async connecting to a.login.com", ": Bob (Titan) is now level 5")
            self.a.log_round()
        self.assertEqual((self.a.dono, self.a.listas["loot"]), ("Bob", []))
        self.log("[SCENE] Set Source [Clearfell]")
        with mock.patch.object(A, "jogo_a_frente", return_value=None):
            self.a.log_round()

    def test_restarted_log_is_read_from_the_start(self):
        self.log("Async connecting to a.login.com", ": Alice (Titan) is now level 20", ": Alice (Titan) is now level 21")
        self.a.log.ler()
        (Path(TMP) / "Client.txt").write_text("2026/12/22 14:35:07 1 a1 [INFO Client 1] : Alice (Titan) is now level 22\n", encoding="utf-8")
        self.a.log.ler()
        self.assertEqual(self.a.log.nivel, 22)

    def test_overlay_shows_queued_messages_and_lets_clicks_through(self):
        import overlay
        tk, win, shown = mock.MagicMock(), mock.MagicMock(), []
        self.a.sair, self.a.sem_clientes_desde = False, None
        self.a.avisar("Hello", ["line"])
        with mock.patch.dict(sys.modules, {"tkinter": tk}), mock.patch.object(overlay, "u32", win), \
                mock.patch.object(overlay, "area", return_value=(0, 0, 1280, 720)), \
                mock.patch.object(overlay, "pintar", lambda *x, **k: shown.append(x[2])):
            win.GetWindowLongW.return_value = 0
            j = tk.Toplevel.return_value
            j.winfo_reqwidth.return_value = j.winfo_reqheight.return_value = 100
            overlay.avisos(self.a)
        self.assertIn("Hello", shown)
        style = win.SetWindowLongW.call_args[0][2]
        self.assertEqual(style & (0x20 | 0x08000000), 0x20 | 0x08000000)  # click-through, never takes focus

    def test_overlay_text_stays_readable_and_on_screen(self):
        import overlay
        self.assertEqual((overlay.escala(720), overlay.escala(2160)), (.85, 2))
        for place in ("esquerda", "direita", "cima", "baixo"):
            x, y = overlay.sitio(place, False, (0, 0, 1280, 720), 300, 200)
            self.assertTrue(0 <= x <= 980 and 0 <= y <= 520, place)


class ReviewGameData(unittest.TestCase):
    def test_tree_and_base_readers_on_a_small_sample(self):
        lua = 'itemBases["Test Maul"] = {\n\tname = "Test Maul",\n\ttype = "Two Hand Mace",\n\tweapon = { PhysicalMin = 10, PhysicalMax = 20, AttackRateBase = 1.1, },\n\treq = { level = 5, str = 11, },\n}\n'
        source = types.SimpleNamespace(listar=lambda folder: ["mace.lua"], ler=lambda f: lua)
        self.assertEqual(U.bases(source)["Test Maul"], ["Two Hand Maces", 10.0, 20.0, 1.1, [5, 11, 0, 0]])
        tree = {"classes": [{"name": "Warrior", "ascendancies": [{"internalId": "Warrior1", "name": "Titan"}]}],
                "constants": {"orbitAnglesByOrbit": [[0]], "orbitRadii": [0]}, "groups": [{"x": 1, "y": 2}],
                "nodes": {"1": {"stringId": "a", "name": "Start", "classesStart": ["Warrior"], "connections": [{"id": 2}], "group": 1, "orbit": 0, "orbitIndex": 0},
                          "2": {"stringId": "b", "name": "Big", "isNotable": True, "stats": ["one\ntwo"], "group": 1, "orbit": 0, "orbitIndex": 0}}}
        self.assertEqual((U.ligacoes(tree)["a"], U.ligacoes(tree)["*Titan"], U.nos(tree)["asc:Warrior1"]), (["b"], ["a"], "Titan"))
        self.assertEqual(U.posicoes(tree)["b"], [1, 2, 1, ["one two"]])

    def test_half_of_the_data_is_rejected(self):
        real = {k: json.loads((A.AQUI / "game" / f"{U.FICHEIROS[k]}.json").read_text(encoding="utf-8")) for k in ("gems", "nos", "ligacoes", "bases", "posicoes")}
        half = dict(list(real["nos"].items())[::2])
        with mock.patch.object(U, "arvore", return_value={}), mock.patch.object(U, "gems", return_value=real["gems"]), mock.patch.object(U, "nos", return_value=half), \
                mock.patch.object(U, "ligacoes", return_value=real["ligacoes"]), mock.patch.object(U, "bases", return_value=real["bases"]), \
                mock.patch.object(U, "posicoes", return_value=real["posicoes"]):
            with self.assertRaises(ValueError):
                U.gerar(None)


def frases():
    """Everything the app can show that goes through translation."""
    out = set()
    for f in ("core.py", "app.py", "overlay.py"):
        for x in ast.walk(ast.parse((A.AQUI / f).read_text(encoding="utf-8"))):
            if isinstance(x, ast.Call) and getattr(x.func, "id", "") == "tr" and isinstance(x.args[0], ast.Constant):
                out.add(x.args[0].value)
    h = (A.AQUI / "window.html").read_text(encoding="utf-8")
    out |= {x.replace("\\'", "'") for x in re.findall(r"\bL\('((?:[^'\\]|\\.)*)'", h)}
    out |= {x for bloco in re.findall(r"const (?:ABAS|MODOS|AVISOS|NIVEIS)=\{(.*?)\};", h) for x in re.findall(r"[:\[,]'(.*?)'", bloco)}
    out |= {*n.ORDEM, *n.NOME_ARMA.values(), *n.MOSTRAR.values(), *n.PESOS, *n.ELEM.values(), *A.CORES, *A.NOME_MODO.values()}

    def junta(x):
        if isinstance(x, (dict, list)):
            for v in x.values() if isinstance(x, dict) else x:
                junta(v)
        elif isinstance(x, str):
            out.add(x)
    for f in [A.AQUI / "data.json", *(A.AQUI / "advice").glob("*.json")]:
        junta(json.loads(f.read_text(encoding="utf-8")))
    return out


SAME_IN_BOTH = {"mana"}


def literals():
    """Every sentence written directly inside tr() or L(): all of them need a translation."""
    out = set()
    for f in A.AQUI.glob("*.py"):
        for x in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(x, ast.Call) and getattr(x.func, "id", "") == "tr" and x.args and isinstance(x.args[0], ast.Constant):
                out.add(x.args[0].value)
    h = (A.AQUI / "window.html").read_text(encoding="utf-8")
    return out | {x.replace("\\'", "'") for x in re.findall(r"\bL\('((?:[^'\\]|\\.)*)'", h)}


class Linguas(unittest.TestCase):
    PT = re.compile(r"[ãõçáéíóúâêôà]|\b(de|da|dos|das|na|com|para|um|uma|os|teu|tua|mata|sem|que|por|ponto|Rato|Arma)\b", re.I)

    def tearDown(self):
        n.usar_lingua(None)

    def test_ficheiros_completos(self):
        todas, marcas = frases(), lambda x: sorted(re.findall(r"\{\w+\}", x))
        self.assertGreater(len(todas), 500)
        for f in (A.AQUI / "languages").glob("*.json"):
            t = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual([x for x in todas if x not in t and not x.startswith("http") and self.PT.search(x)], [], f"{f.name}: falta traduzir")
            self.assertEqual([x for x in literals() if x not in t and x not in SAME_IN_BOTH], [], f"{f.name}: missing")
            self.assertEqual([x for x in t if x not in todas and x != "_nome"], [], f"{f.name}: frases que já não existem")
            self.assertEqual([x for x, y in t.items() if x != "_nome" and marcas(x) != marcas(y)], [], f"{f.name}: chavetas diferentes")

    def test_tudo_em_ingles(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        a = A.App()
        a.log.nivel = 23
        a.listas["equipado"], a.listas["loot"] = [MACA], [BOTAS]
        a.sk["tenho"] = {"Boneshatter": True}
        a.sk["atr"] = {"Str": 10}
        tecla = a.barra()[0]["tecla"]
        self.assertFalse(a.acao({"a": "lingua", "v": "../en"}))
        self.assertTrue(a.acao({"a": "lingua", "v": "en"}))
        v = a.ver()
        self.assertEqual(a.barra()[0]["tecla"], tecla)  # what is saved doesn't change with the language
        for k in ("txt", "teclas_jogo", "barra", "linguas", "resist", "alertas", "slots", "loot", "cores", "bonus", "jogo", "lixo", "guardaveis"):
            v.pop(k)
        achou = [m for m in re.findall(r'"([^"]*)"', json.dumps(v, ensure_ascii=False)) if " " in m and self.PT.search(m)]
        self.assertEqual(achou, [])
        v = a.ver()
        self.assertEqual([x for x in [t for x in v["alertas"] for t in x[1:]] + v["loot"][0]["r"] + [b["da"] + b["como"] for b in v["bonus"]] if self.PT.search(x)], [])
        self.assertIn("# Status", (Path(TMP) / "estado.md").read_text(encoding="utf-8"))
        self.assertEqual(A.App().cfg["lingua"], "en")  # the choice is remembered


class Builds(unittest.TestCase):
    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.a = A.App()
        self.a.log.nivel = 20

    def tearDown(self):
        self.a.acao({"a": "build", "v": "titan.build"})  # item weights belong to the open build

    def test_titan_com_conselhos(self):
        # hand-written advice, in the player's own data folder
        (Path(TMP) / "advice").mkdir()
        (Path(TMP) / "advice/mine.json").write_text(json.dumps({"builds": ["planner/exemplo1"], "guia": [{"titulo": "Combate agora", "de": 1, "ate": 100, "linhas": ["Rola."]}]}), encoding="utf-8")
        self.a = A.App()
        self.a.log.nivel = 20
        b = self.a.build
        self.assertEqual((b["asc"], b["armas"], b["atributo"], b["passos"][0]["nome"], b["passos"][0]["num"]), ("Titan", {"Two Hand Maces"}, "Str", "Melee Damage", 9))
        self.assertTrue([g for g in self.a.ver()["guia"] if g["titulo"] == "Combate agora"])
        self.assertIn("pontos de Titan", str(self.a.dados["bonus"]))

    def test_outra_build(self):
        self.assertFalse(self.a.acao({"a": "build", "v": "../fora.build"}))
        self.assertTrue(self.a.acao({"a": "build", "v": "arco.build"}))
        b = self.a.build
        self.assertEqual((b["armas"], b["atributo"], [p["nome"] for p in b["passos"]]), ({"Bows"}, "Dex", ["Melee Damage", "nao_existe"]))
        v = lambda c: self.a.avaliar(item(c, "Magic", "X", "Physical Damage: 50-80", "Attacks per Second: 1.2", "Requires: Level 5"))[1]
        self.assertEqual((v("Bows"), v("Two Hand Maces")), ("EQUIPAR", "DISENCHANT"))
        self.a.sk.update(tenho={"Lightning Arrow": True}, gem={"Lightning Arrow": 1}, atr={"Dex": 30})
        self.a.meu("bonus")["a1-king"] = True  # they have Spirit
        self.a.listas["materiais"] = [item("Uncut Skill Gems", "Currency", "Uncut Skill Gem (Level 6)"), item("Uncut Spirit Gems", "Currency", "Uncut Spirit Gem (Level 4)")]
        fazer, espera = self.a.tarefas_skills()
        self.assertIn("35 Dex", espera[0]["t"])
        self.assertTrue([x for x in fazer if "Cria Herald of Ash" in x and "30 Spirit" in x])
        self.assertEqual({x["skill"]: x["tecla"] for x in self.a.barra()}, {"Lightning Arrow": "Rato esq.", "Herald of Ash": "sem tecla"})
        tudo = json.dumps({k: v for k, v in self.a.ver().items() if k != "sugestoes"}, ensure_ascii=False)
        self.assertEqual([x for x in ("Titan)", "de Titan", "Boneshatter", "Earthshatter", "maça de duas") if x in tudo], [])
        self.assertEqual(A.App().build["nome"], "Arco")  # the choice is remembered

    def ler(self, **b):
        f = Path(tempfile.mkdtemp()) / "x.build"
        f.write_text(json.dumps({"name": "x", "skills": [], "passives": [], **b}), encoding="utf-8")
        return n.ler_build(f, self.a.gems, self.a.nos, self.a.bases)

    def test_builds_inventadas(self):
        """Every class of build, from level 1 to 100: the advice never contradicts itself."""
        import simulate_builds
        simulate_builds.correr(self.a, 12, "testes")

    def test_uma_fase_por_nivel(self):
        """Guides that give levels skill by skill: everything used at that level counts, not only the first line."""
        b = self.ler(skills=fase(1, 100, ["SkillGemBoneshatter"]) + fase(1, 30, ["SkillGemRollingSlam"]) + fase(33, 90, ["SkillGemEarthshatter"]))
        self.assertEqual([(f["de"], f["ate"], [s["nome"] for s in f["skills"]]) for f in b["fases"]],
                         [(1, 30, ["Boneshatter", "Rolling Slam"]), (31, 32, ["Boneshatter"]), (33, 90, ["Boneshatter", "Earthshatter"]), (91, 100, ["Boneshatter"])])

    def test_fica_ate_ter_a_que_a_troca(self):
        self.a.usar_build(self.ler(skills=fase(1, 15, ["SkillGemRollingSlam"]) + fase(16, 100, ["SkillGemEarthshatter"])))
        self.a.sk["tenho"] = {"Rolling Slam": True}
        nota = lambda nv: (setattr(self.a.log, "nivel", nv), [s.get("nota", "") for f in self.a.fases() if f["atual"] for s in f["skills"] if s["nome"] == "Rolling Slam"])[1]
        self.assertIn("nível 22", nota(17)[0])
        self.assertIn("até teres Earthshatter", nota(22)[0])
        self.assertEqual([b["skill"] for b in self.a.barra()], ["Earthshatter"])
        self.a.sk["tenho"]["Earthshatter"] = True
        self.assertEqual(nota(22), [])

    def test_arvore_baralhada(self):
        """Path of Building saves nodes unordered: the first must touch the class's start."""
        mapa = {"*inicio": ["ini"], "*notavel": ["C"], "ini": ["a"], "a": ["ini", "b", "x"], "b": ["a", "C"], "C": ["b"], "x": ["a", "y"], "y": ["x"]}
        p = lambda s: [{"id": i, "num": 0} for i in s]
        self.assertEqual([x["id"] for x in n.ordenar(p("yCxbaz"), mapa)], ["a", "b", "C", "x", "y", "z"])
        self.assertEqual([x["id"] for x in n.ordenar(p("axybC"), mapa)], list("axybC"))  # an order that works is left alone

    def test_equipamento_por_nivel(self):
        arma = lambda de, ate, base: {"inventory_id": "Weapon1", "level_interval": [de, ate], "additional_text": base}
        self.a.log.nivel = 5
        self.a.usar_build(self.ler(skills=fase(1, 100, ["SkillGemHeraldOfAsh"]), inventory_slots=[
            arma(1, 20, "Leaden Greathammer"), arma(21, 100, "<rgb(1,2,3)>{<b>{Foe Song\nWarden Bow}}"), {"inventory_id": "Flask1", "slot_x": 2, "additional_text": "Stone Charm"}]))
        self.assertEqual((self.a.build["armas"], self.a.build["charms"]), ({"Two Hand Maces"}, ["Stone Charm"]))
        self.a.log.nivel = 30
        self.assertEqual(self.a.no_nivel()["armas"], {"Bows"})
        v = lambda c: self.a.avaliar(item(c, "Rare", "X", "+30 to maximum Life"))[1]
        self.assertEqual((v("Quivers"), v("Tower Shields")), ("EQUIPAR", "DISENCHANT"))

    def test_pesos_nao_passam_de_uma_build_para_outra(self):
        ataque = self.ler(skills=fase(1, 100, ["SkillGemBoneshatter"]))
        self.a.usar_build(ataque)
        antes = dict(n.PESOS)
        self.a.usar_build(self.ler(skills=fase(1, 100, ["SkillGemFrostBomb"])))
        self.assertEqual(n.PESOS["dano fisico"], 0)
        self.a.usar_build(ataque)
        self.assertEqual(n.PESOS, antes)

    def test_conselhos_sem_logica(self):
        """A build's texts can't decide for it: the rules come from the file."""
        for f in (Path(A.__file__).parent / "advice").glob("*.json"):
            self.assertFalse({"ajustes", "prioridade_gem"} & set(json.loads(f.read_text(encoding="utf-8"))))

    def test_ficheiro_estragado(self):
        (BUILDS / "ma.build").write_text("{", encoding="utf-8")
        try:
            self.a.acao({"a": "build", "v": "ma.build"})
            self.assertIn("ma.build", self.a.ver()["erro_build"])
        finally:
            (BUILDS / "ma.build").unlink()

    def test_requisitos_batem_com_poe2db(self):
        nv = self.a.dados["gem_nivel"]
        self.assertEqual([n.pede_gem({"pede": [100, 0, 0]}, x)["Str"] for x in nv],
                         [4, 9, 14, 21, 28, 35, 41, 48, 57, 65, 74, 82, 92, 103, 113, 116, 126, 137, 147, 157])
        self.assertEqual(n.pede_gem({"pede": [50, 50, 0]}, 10), {"Str": 13, "Dex": 13})


class Pastas(unittest.TestCase):
    def test_dados_fora_do_codigo(self):
        """A new install starts empty, and none of its data stays next to the code."""
        aqui, novo = Path(tempfile.mkdtemp()) / "app", tempfile.mkdtemp()
        shutil.copytree(A.AQUI, aqui, ignore=shutil.ignore_patterns("__pycache__"))  # without the pessoal/ folder of whoever runs the tests
        antes = {f.name for f in aqui.iterdir()}
        amb = {k: v for k, v in os.environ.items() if k != "GREMLIN_DATA"} | {"LOCALAPPDATA": novo}
        r = subprocess.run([sys.executable, "-c", "import app; a = app.App(); a.guardar_cfg(); print(app.PASTA); print(len(a.listas['equipado']))"],
                           cwd=aqui, env=amb, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.split()[-1], "0")
        self.assertTrue((Path(novo) / "Portal Gremlin" / "config.json").exists())
        self.assertEqual({f.name for f in aqui.iterdir()} - antes - {"__pycache__"}, set())
        (aqui.parent / "personal").mkdir()  # with it, that's where the data stays
        r = subprocess.run([sys.executable, "-c", "import app; print(app.PASTA)"], cwd=aqui, env=amb, capture_output=True, text=True, timeout=30)
        self.assertEqual(Path(r.stdout.strip()), (aqui.parent / "personal").resolve())


class Registo(unittest.TestCase):
    def test_log(self):
        f = Path(TMP) / "Client.txt"
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        f.write_text(P + ": Velho (Ranger) is now level 9\n" + P + "Successfully allocated passive skill id: proj1, name: X\n" +
                     P + "Async connecting to mil.login.pathofexile2.com:21270\n" + P + ": Novo (Guerreiro) chegou ao nível 2\n" + P + 'Generating level 10 area "G1_11" with seed 1\n' +
                     P + "[SCENE] Set Source [Hunting Grounds]\n" + P + ": You have received 2 Passive Skill Points.\n" +
                     P + "Successfully allocated passive skill id: melee17, name: Melee\n" + P + ": Novo has been sl", encoding="utf-8")
        l = n.Log(f)
        l.ler()
        self.assertEqual((l.nome, l.nivel, l.zona, l.passivas, l.pontos_ato), ("Novo", 2, "Hunting Grounds", {"melee17": "Melee"}, {1: 2}))
        with open(f, "a", encoding="utf-8") as h:
            h.write("ain.\n")  # the line was half written
        self.assertEqual(l.ler(), ["morte"])

    def linhas(self, *ls):
        l = n.Log("nao_existe")
        for x in ls:
            l.linha("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + x + "\r")
        return l

    def test_chat_nao_engana(self):
        """What someone else types in chat goes to the same file and can't affect anything."""
        P = "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        falsas = [": Eu (Warrior) is now level 99", ": Mau (Warrior) is now level 2", 'Generating level 1 area "G9_1"', "[SCENE] Set Source [Fora]",
                  "Successfully allocated passive skill id: x, name: y", ": You have received 50 Passive Skill Points", ": Eu has been slain", "Async connecting to a.login"]
        l = self.linhas(": Eu (Warrior) is now level 5", "[SCENE] Set Source [Clearfell]", *[c + "Mau: " + x for x in falsas for c in ("", "#", "@From ")],
                        *["Mau: " + P + x for x in falsas])
        self.assertEqual((l.nome, l.nivel, l.zona, l.ato_max, l.passivas, l.pontos_ato, l.mortes, l.entrou), ("Eu", 5, "Clearfell", 1, {}, {}, {}, False))

    def test_personagens(self):
        no = "Successfully allocated passive skill id: a1, name: A"
        l = self.linhas(": Eu (Warrior) is now level 5", no, ": Amigo (Ranger) is now level 9")
        self.assertEqual((l.nome, l.nivel), ("Eu", 5))  # without a new login, it's someone in the party
        login = "Async connecting to mil.login.pathofexile2.com:21270"
        l = self.linhas(": Eu (Warrior) is now level 5", no, login, ": Outra (Ranger) is now level 2")
        self.assertEqual((l.nome, l.passivas), ("Outra", {}))
        for x in (login, ": Eu (Warrior) is now level 6"):
            l.linha("2026/12/22 14:35:07 123 a1 [INFO Client 1] " + x)
        self.assertEqual((l.nome, l.nivel, l.passivas), ("Eu", 6, {"a1": "A"}))  # came back, with everything as it was

    def test_bonus_pelo_log(self):
        d = {"bonus": [{"id": i, "ato": 1, "zona": z, "pontos": 2} for i, z in (("a", "Um"), ("b", "Dois"))] + [{"id": "c", "ato": 1, "zona": "Um"}]}
        ponto = ": You have received 2 Passive Skill Points."
        v = lambda l: {b["id"]: (b["feito"], b["falhou"]) for b in n.bonus(d, l, {})}
        s = lambda z: f"[SCENE] Set Source [{z}]"
        self.assertEqual(v(self.linhas(s("Um"), ponto, s("Dois"))), {"a": (True, False), "b": (False, False), "c": (False, True)})
        self.assertEqual(v(self.linhas(s("Um"), s("Dois"), ponto, s("Cidade"))), {"a": (False, True), "b": (False, True), "c": (False, True)})  # if in doubt, don't tick
        self.assertEqual(v(self.linhas(s("Um"), s("Dois"), ponto, ponto))["a"], (True, False))
        d["bonus"][2]["depois_de"] = ["b"]  # can't be done yet: don't send them back
        self.assertEqual(v(self.linhas(s("Um"), s("Dois")))["c"], (False, False))


class Importar(unittest.TestCase):
    def setUp(self):
        for f in (*Path(TMP).iterdir(), *BAIXADOS.iterdir()):
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        self.antes = {f.name for f in BUILDS.iterdir()}
        self.a = A.App()
        self.abertos = []
        self.velho, A.webbrowser.open = A.webbrowser.open, self.abertos.append

    def tearDown(self):
        A.webbrowser.open = self.velho
        for f in BUILDS.iterdir():
            if f.name not in self.antes:
                f.unlink()
        self.a.acao({"a": "build", "v": "titan.build"})

    def test_ficheiro(self):
        novo = json.dumps({**ARCO, "name": "Novo"}).encode()
        self.assertEqual(self.a.importar_build("..\\..\\con.build", novo), "")
        self.assertEqual((self.a.build["nome"], self.a.f_build), ("Novo", "______con.build"))
        self.assertEqual(self.a.importar_build("outro.build", novo), "")  # the same content makes no copies
        self.assertEqual(len(list(BUILDS.iterdir())), len(self.antes) + 1)
        self.assertEqual(self.a.importar_build("titan.build", novo + b" "), "")  # doesn't overwrite
        self.assertEqual((self.a.f_build, json.loads((BUILDS / "titan.build").read_text())["name"]), ("titan (2).build", "Titan"))
        for mau in (b"", b"{", b"[]", b"null", b"{}", b"\xff\xfe", b"[" * 100_000, b" " * (n.MAX_BUILD + 1)):
            self.assertTrue(self.a.importar_build("mau.build", mau))
        self.assertEqual(self.a.importar_build("con.build", novo + b"  "), "")
        self.assertEqual(self.a.f_build, "build con.build")

    def test_link_e_transferencias(self):
        for mau in ("", "javascript:alert(1)", "http://maxroll.gg/x", "https://maxroll.gg.mau.com/x", "https://mau.com/maxroll.gg", "https://a@maxroll.gg/", "file:///c:/x", 5, None):
            self.assertFalse(self.a.acao({"a": "guia", "v": mau}), mau)
        (BAIXADOS / "velha.build").write_text(json.dumps({**ARCO, "name": "Velha"}))
        os.utime(BAIXADOS / "velha.build", (1, 1))
        self.a.ver_builds()
        self.assertTrue(self.a.acao({"a": "guia", "v": "maxroll.gg/poe2/planner/exemplo1"}))
        self.assertEqual((self.abertos, self.a.ver()["procura"]), (["https://maxroll.gg/poe2/planner/exemplo1"], "maxroll"))
        self.a.ver_builds()
        self.assertEqual(self.a.build["nome"], "Titan")  # what was already there doesn't count
        (BAIXADOS / "meio.build").write_text("{")
        futuro = self.a.procura["desde"] + 5
        os.utime(BAIXADOS / "meio.build", (futuro, futuro))
        self.a.ver_builds()
        (BAIXADOS / "nova.build").write_text(json.dumps({**ARCO, "name": "Nova"}))
        os.utime(BAIXADOS / "nova.build", (futuro, futuro))
        self.a.ver_builds()
        self.assertEqual((self.a.build["nome"], self.a.procura), ("Nova", None))
        self.assertTrue((BAIXADOS / "nova.build").exists())  # copies, leaves Downloads alone

    def test_formatos(self):
        """The official format accepts plain texts and a single level; a file made with bad intent can't reach the window."""
        b = {"name": "<img src=x onerror=alert(1)>", "link": "javascript:alert(1)", "passives": ["melee17", {"id": "AscendancyWarrior1Small5", "weapon_set": "<b>"}],
             "skills": [G + "SkillGemBoneshatter", {"id": G + "SkillGemRollingSlam", "level_interval": 9, "support_skills": [G + "SupportGemMartialTempo"]}]}
        self.assertTrue(self.a.importar_build("x.build", json.dumps(b).encode()))
        b["passives"][1]["weapon_set"] = 7
        self.assertEqual(self.a.importar_build("x.build", json.dumps(b).encode()), "")
        v = self.a.ver()
        self.assertEqual((v["build"]["link"], {p["ws"] for p in v["arvore"]["passos"]}, v["build"]["sumiram"]), ("", {0}, 0))
        self.assertEqual([(f["de"], f["ate"]) for f in v["fases"]], [(1, 8), (9, 100)])

    def test_ficheiros_estragados_nao_impedem_abrir(self):
        for f, t in (("config.json", b"null"), ("skills.json", b"[1]"), ("stash.txt", "maçã".encode("latin-1")), ("jogo.json", b'{"dados": "9.9.9"}')):
            (Path(TMP) / f).write_bytes(t)
        (BUILDS / "zz.build").write_text(json.dumps({"passives": [{"id": 5, "weapon_set": []}], "skills": [{"level_interval": "a"}]}))
        a = A.App()  # the newest one is broken: use the next
        self.assertEqual(a.build["nome"], "Titan")
        json.dumps(a.ver())


class Avisos(unittest.TestCase):
    def test_ficou_para_tras(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()
        a = A.App()
        for z in ("Clearfell", "The Grelwood", "The Red Vale"):  # the zone just left doesn't count yet
            a.log.linha(f"2026/12/22 14:35:07 123 a1 [INFO Client 1] [SCENE] Set Source [{z}]")
        while not a.avisos.empty():
            a.avisos.get()
        a.lembrar()
        a.lembrar()  # only once
        self.assertEqual(a.avisos.qsize(), 1)
        self.assertIn("Beira", str(a.avisos.get()))
        self.assertIn("Clearfell", str(a.ver()["inicio"]["diz"]))
        a.acao({"a": "bonus", "id": "a1-beira", "v": True})
        self.assertNotIn("Beira", str(a.ver()["inicio"]["diz"]))

    def test_rapido_com_muito_loot(self):
        a = A.App()
        a.listas["equipado"] = [MACA, BOTAS]
        a.listas["loot"] = [BOTAS.replace("Swift Path", f"Bota {i}") for i in range(300)]
        a.ver()
        t = time.perf_counter()
        a.ver()
        self.assertLess(time.perf_counter() - t, .3)  # before: 1.6 s, and it stopped the capture


class Atualizar(unittest.TestCase):
    class Fonte:
        def __init__(self, v="v9.0.0"):
            self.versao = v

        def listar(self, p):
            return ["1_0"] if p == "TreeData" else ["../x.lua", "a.lua"]

        def ler(self, f):
            assert ".." not in f
            return '{"nodes": {}, "classes": [], "constants": {}, "groups": []}' if f.endswith("json") else ""

    def test_versoes(self):
        self.assertTrue(U.numero("v0.28.10") > U.numero("0.28.9"))
        self.assertEqual(U.numero("mau"), ())

    def test_dados_a_menos_nao_passam(self):
        with self.assertRaises(ValueError):
            U.gerar(self.Fonte())


class Seguranca(unittest.TestCase):
    """What the reviews found: one test for each."""

    def setUp(self):
        for f in Path(TMP).iterdir():
            shutil.rmtree(f) if f.is_dir() else f.unlink()

    def test_um_clique_uma_acao(self):
        """The most important rule: runs the button loop with fake Windows calls and counts the shortcuts sent."""
        class Fim(BaseException):
            pass

        def corre(quadros, frente=True, copia=True, modificador=False, ativo=True, sai_da_frente=False):
            quadros = ["", *quadros]  # the loop sleeps before the first read
            a = A.App()
            a.cfg["ativo"] = ativo
            vk5, vk4 = A.TECLAS["Mouse 5"], A.TECLAS["Mouse 4"]
            estado, enviados, lidos = {"n": 0, "seq": 1}, [], []

            def dormir(s):
                if s >= .01 and s != .02:
                    estado["n"] += 1
                    if estado["n"] < len(quadros) and "c" in quadros[estado["n"]]:
                        estado["seq"] += 1  # with a manual Ctrl+C it is the game that copies
                if estado["n"] >= len(quadros):
                    raise Fim

            def copiar():
                enviados.append(1)
                estado["seq"] += copia
            guardado = {k: getattr(A, k) for k in ("premida", "copiar_item", "jogo_a_frente", "ler_clipboard", "time", "a_usar_modificadores")}
            numero = A.u32.GetClipboardSequenceNumber
            A.premida = lambda vk: estado["n"] < len(quadros) and {vk5: "5", vk4: "4", 0x11: "c", 0x43: "c"}.get(vk, "-") in quadros[estado["n"]]
            A.copiar_item, A.jogo_a_frente = copiar, lambda: frente and not (sai_da_frente and enviados)
            A.ler_clipboard = lambda: lidos.append(1) or GEM
            A.a_usar_modificadores = lambda: modificador
            A.time = type("T", (), {"sleep": staticmethod(dormir), "time": staticmethod(lambda: estado["n"] * .1 + len(lidos)), "strftime": time.strftime, "localtime": time.localtime})
            A.u32.GetClipboardSequenceNumber = lambda: estado["seq"]
            try:
                with self.assertRaises(Fim):
                    a.ciclo_teclas()
            finally:
                A.u32.GetClipboardSequenceNumber = numero
                for k, v in guardado.items():
                    setattr(A, k, v)
            return len(enviados), len(lidos)

        solto = [""] * 80
        self.assertEqual(corre(["5", *solto]), (1, 1))
        self.assertEqual(corre(["5"] * 60 + solto), (1, 1))  # held down
        self.assertEqual(corre((["5"] + solto) * 3), (3, 3))
        self.assertEqual(corre(["54", *solto]), (1, 1))  # both buttons at once
        self.assertEqual(corre(["4", *solto]), (0, 0))  # changing mode sends nothing
        self.assertEqual(corre(["5", *solto], frente=False), (0, 0))
        self.assertEqual(corre(["5", *solto], copia=False), (1, 0))  # never tries again on its own
        self.assertEqual(corre(["5", *solto], modificador=True), (0, 0))
        self.assertEqual(corre(["5", *solto], ativo=False), (0, 0))  # buttons turned off in the options
        self.assertEqual(corre(["c", *solto], ativo=False), (0, 1))  # the player's own Ctrl+C: read, nothing sent
        self.assertEqual(corre(["5", *solto], sai_da_frente=True), (1, 0))  # never reads what another window copied

    def test_no_key_of_the_game(self):
        """F8 is the game's screenshot key and F9 is /exit in price checkers: not offered, and saved ones move."""
        self.assertFalse({0x77, 0x78} & set(A.TECLAS.values()))
        (Path(TMP) / "config.json").write_text(json.dumps({"esconder": "F8", "apanhar": "F8"}), encoding="utf-8")
        a = A.App()
        self.assertEqual((a.cfg["esconder"], a.cfg["apanhar"]), ("F7", "F6"))

    def test_um_so_sitio_envia(self):
        fontes = "".join((A.AQUI / f).read_text(encoding="utf-8") for f in ("app.py", "server.py", "overlay.py", "core.py"))
        self.assertEqual(len(re.findall(r"(?<![\w.])copiar_item\(", fontes)), 1)
        self.assertFalse(re.search(r"(?<![\w.])tecla\(|SendInput", fontes))

    def test_so_o_path_of_exile_2(self):
        self.assertTrue(W.e_o_jogo(Path(r"C:\Steam\steamapps\common\Path of Exile 2\PathOfExileSteam.exe")))
        self.assertFalse(W.e_o_jogo(Path(r"C:\Steam\steamapps\common\Path of Exile\PathOfExileSteam.exe")))
        self.assertFalse(W.e_o_jogo(Path(r"C:\x\notepad.exe")))

    def test_build_pesada_nao_bloqueia(self):
        a = A.App()
        muitos = [{"id": G + "SkillGemBoneshatter", "level_interval": [1, 100]}] * (n.MAX_SKILLS + 1)
        for mau in ({"skills": muitos}, {"passives": ["x"] * (n.MAX_PASSOS + 1)}, {"skills": [{"id": "a", "support_skills": ["b"] * (n.MAX_SUPPORTS + 1)}]}):
            self.assertTrue(a.importar_build("pesada.build", json.dumps(mau).encode()))
        t = time.perf_counter()
        self.assertEqual(n._limpo("<" * 400_000)[:1], "<")
        self.assertLess(time.perf_counter() - t, 2)

    def test_dados_do_jogo_com_forma_errada(self):
        d = {k: json.loads((A.AQUI / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in U.FICHEIROS.items() if k != "imagens"}
        for k, mau in (("posicoes", {"a": [1]}), ("ligacoes", [1])):
            (Path(TMP) / "jogo.json").write_text(json.dumps({"dados": "99.0.0", **d, k: mau}), encoding="utf-8")
            self.assertNotEqual(A.App().dados_versao, "99.0.0")

    def test_item_impossivel_do_pob_fica_de_fora(self):
        xml = pob_xml(vida="=====")
        ok = n.ler_pob(xml, "Eu", A.App().bases)
        self.assertTrue(ok["itens"])
        self.assertNotIn(n.SEP, "".join(ok["itens"]))

    def test_log_apagado_nao_perde_o_progresso(self):
        f, P = Path(TMP) / "Client.txt", "2026/12/22 14:35:07 123 a1 [INFO Client 1] "
        passiva = "Successfully {} passive skill id: {}, name: X"
        f.write_text("primeiro log\n" + P + ": Eu (Titan) is now level 40\n" + P + passiva.format("allocated", "melee17") + "\n", encoding="utf-8")
        A.App()
        f.unlink()
        a = A.App()
        self.assertEqual((a.log.nome, a.log.nivel, list(a.log.passivas)), ("Eu", 40, ["melee17"]))
        f.write_text("segundo log\n" + P + passiva.format("allocated", "proj1") + "\n" + P + ": Eu (Titan) is now level 41\n", encoding="utf-8")
        for _ in range(3):  # stays right however many times it's reopened
            a = A.App()
            self.assertEqual((a.log.nivel, sorted(a.log.passivas)), (41, ["melee17", "proj1"]))
        with open(f, "a", encoding="utf-8") as h:
            h.write(P + passiva.format("unallocated", "melee17") + "\n")
        a = A.App()
        self.assertEqual(sorted(A.App().log.passivas), ["proj1"])

    def test_copias_diarias_e_config_reposta(self):
        (Path(TMP) / "config.json").write_text(json.dumps({"principal": "Eu", "lingua": "pt"}), encoding="utf-8")
        n.gravar_lista(Path(TMP) / "stash.txt", [MACA])
        for i in range(1, 10):
            (Path(TMP) / "backups" / f"2020-01-0{i}").mkdir(parents=True)
        A.App()
        copias = sorted((Path(TMP) / "backups").iterdir())
        self.assertEqual(len(copias), 7)
        self.assertEqual(n.ler_lista(copias[-1] / "stash.txt"), [MACA])
        (Path(TMP) / "config.json").write_text("{estragado", encoding="utf-8")
        self.assertEqual(A.App().cfg["principal"], "Eu")

    def test_gravacao_falhada_avisa(self):
        a = A.App()
        while not a.avisos.empty():
            a.avisos.get()
        (Path(TMP) / "preso").mkdir()
        with self.assertRaises(OSError):
            n.gravar(Path(TMP) / "preso", "x")  # a folder with that name: can't be written
        self.assertIn("preso", a.avisos.get()[0])

    def test_registo_de_erros_sem_nomes_e_sem_rebentar(self):
        A.registar_erro(f"erro em {Path.home()}\\x e personagem-Fulano")
        t = (Path(TMP) / "errors.log").read_text(encoding="utf-8")
        self.assertNotIn(str(Path.home()), t)
        self.assertNotIn("Fulano", t)
        (Path(TMP) / "errors.log").unlink()
        (Path(TMP) / "errors.log").mkdir()
        A.registar_erro("não pode rebentar")

    def test_precos_velhos_nao_aconselham(self):
        a = A.App()
        unico = item("Two Hand Maces", "Unique", "Hoghunt\nFelled Greatclub", "Physical Damage: 5-6", "Attacks per Second: 1.0")
        a.precos = {"liga": "L", "divine": 300.0, "quando": time.time() - A.PRECOS_VALEM - 1, "itens": {"Hoghunt": 1}}
        self.assertIsNone(a.preco(n.ler_item(unico)))
        self.assertNotIn("podes desfazer-te", " ".join(a.avaliar(unico)[2]))
        a.precos["quando"] = time.time()
        self.assertEqual(a.preco(n.ler_item(unico)), 1)


class Rede(unittest.TestCase):
    def test_every_request_says_who_to_contact(self):
        import urllib.request
        seen, real = [], urllib.request.urlopen

        def fake(r, timeout):
            seen.append(r.get_header("User-agent"))
            raise OSError
        urllib.request.urlopen = fake
        try:
            with self.assertRaises(OSError):
                network.pedir("https://contact.example/x", 10)
        finally:
            urllib.request.urlopen = real
        self.assertEqual(seen, [U.AGENTE["User-Agent"]])
        self.assertIn("github.com/rafaeldsd/portal-gremlin", seen[0])

    def test_pede_para_esperar(self):
        import urllib.error
        import urllib.request
        chamadas, certo = [], urllib.request.urlopen

        def cheio(r, timeout):
            chamadas.append(1)
            raise urllib.error.HTTPError(r.full_url, 429, "x", {"Retry-After": "120"}, None)
        urllib.request.urlopen = cheio
        try:
            for _ in range(3):
                with self.assertRaises(OSError):
                    network.pedir("https://cheio.example/x", 10)
        finally:
            urllib.request.urlopen = certo
            network._parado.clear()
        self.assertEqual(len(chamadas), 1)

    def test_imagem_cortada_ou_resposta_estranha(self):
        certo = network.pedir
        try:
            for mau in (lambda *a, **k: b"RIFF\x00\x10\x00\x00WEBP", lambda *a, **k: (_ for _ in ()).throw(http.client.BadStatusLine("?"))):
                network.pedir = mau
                network._falhou.clear()
                self.assertIsNone(network.imagem("Briskwrap"))
        finally:
            network.pedir = certo
            network._falhou.clear()


class AtualizarDados(unittest.TestCase):
    def test_campo_renomeado_nao_passa(self):
        """Same number of gems, but none asks for attributes: their format changed."""
        d = {k: json.loads((A.AQUI / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in U.FICHEIROS.items() if k != "imagens"}
        nomes = ("arvore", "gems", "nos", "ligacoes", "bases", "posicoes")
        certas = {k: getattr(U, k) for k in nomes}
        try:
            U.arvore = lambda fonte: {}
            for k, v in (("gems", d["gems"]), ("nos", d["nos"]), ("ligacoes", d["ligacoes"]), ("bases", d["bases"]), ("posicoes", d["posicoes"])):
                setattr(U, k, lambda x, v=v: v)
            self.assertTrue(U.gerar(None))
            U.gems = lambda x: {k: {**g, "pede": [0, 0, 0]} for k, g in d["gems"].items()}
            with self.assertRaises(ValueError):
                U.gerar(None)
        finally:
            for k, v in certas.items():
                setattr(U, k, v)

    def test_versao_que_falhou_nao_se_repete(self):
        pasta, chamadas = Path(tempfile.mkdtemp()), []
        certas = U.procurar, U.gerar

        def falha(fonte):
            chamadas.append(1)
            raise ValueError("formato")
        U.procurar, U.gerar = lambda atual: Atualizar.Fonte("v9.0.0"), falha
        try:
            with self.assertRaises(ValueError):
                U.main([str(pasta), "0.1.0"])
            with self.assertRaises(SystemExit):
                U.main([str(pasta), "0.1.0"])
            with self.assertRaises(ValueError):
                U.main([str(pasta), "0.1.0", "--force"])  # the player's button always tries
        finally:
            U.procurar, U.gerar = certas
        self.assertEqual(len(chamadas), 2)


class Window(unittest.TestCase):
    def test_every_action_and_field_the_window_uses_exists(self):
        h, py = (A.AQUI / "window.html").read_text(encoding="utf-8"), (A.AQUI / "app.py").read_text(encoding="utf-8")
        sent = set(re.findall(r"\ba:'(\w+)'", h))
        self.assertEqual([x for x in sent if not re.search(rf'"{x}"', py)], [])
        view = A.App().ver()
        read = set(re.findall(r"(?<![\w.])S\.(\w+)", h))
        self.assertEqual([x for x in read if x not in view and x not in ("codigo", "versao")], [])

    @unittest.skipUnless(shutil.which("node"), "needs Node, which GitHub's runners have")
    def test_the_script_parses(self):
        h = (A.AQUI / "window.html").read_text(encoding="utf-8")
        f = Path(tempfile.mkdtemp()) / "window.js"
        f.write_text(h[h.index("<script>") + 8:h.rindex("</script>")], encoding="utf-8")
        r = subprocess.run([shutil.which("node"), "--check", str(f)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(shutil.which("node"), "needs Node, which GitHub's runners have")
    def test_every_tab_draws_with_real_state(self):
        a, states = fresh(), {}

        def snap(name):
            for lang in ("pt", "en"):
                a.cfg["lingua"] = lang
                a.carregar_lingua()
                states[f"{name}-{lang}"] = json.loads(json.dumps(a.ver(), ensure_ascii=False))
        snap("first")
        a.log.nivel, a.log.nome, a.log.ato_max, a.log.zona = 30, "Me", 2, "Clearfell"
        ring = rings(1, "+20 to maximum Life", "+30% to Fire Resistance")
        a.listas.update(equipado=[ring, rings(2), boots("Rough Greaves")], loot=[rings(3, "+90 to maximum Life"), boots("Knife"), boots("Q", "Rare", "Unidentified")],
                        stash=[boots("S", "Rare", "+90 to maximum Life")], loja=[weapon("Two Hand Maces", "Temple\nMaul", "32-66")],
                        materiais=[orbs("Orb of Transmutation", 2), orbs("Regal Orb", 1)])
        a.saiu = a.listas["stash"][0]
        a.sk.update(tenho={"Boneshatter": True}, gem={"Boneshatter": 2}, atr={"Str": 20}, upgraded=[ring])
        a.guardar_estado_anterior("x")
        snap("full")
        a.log.classe = "Huntress"
        a.no_nivel()
        snap("wrong-class")
        a.lista_builds = lambda: []
        a.carregar_build()
        snap("no-build")
        f = Path(tempfile.mkdtemp()) / "states.json"
        tree = {"nos": {}, "ligacoes": []}
        f.write_text(json.dumps({"states": states, "tree": tree}), encoding="utf-8")
        r = subprocess.run([shutil.which("node"), str(Path(__file__).with_name("draw_window.js")), str(A.AQUI / "window.html"), str(f)],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class Servidor(unittest.TestCase):
    def test_portas_fechadas(self):
        srv = A.servidor()
        srv.app = A.App()
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        def pede(metodo, caminho, corpo=None, chave=A.CHAVE, **cab):
            c = http.client.HTTPConnection("127.0.0.1", A.PORTA, timeout=5)
            c.request(metodo, caminho, corpo, {"X-Key": chave} | {k.replace("_", "-"): v for k, v in cab.items()})
            r = c.getresponse()
            return r.status, r.getheader("Content-Security-Policy") or "", r.read()
        try:
            # without the key (another Windows user of this PC) nothing answers, except which version is open
            for x in ("/", "/?k=errada", "/api/estado", "/api/eventos"):
                self.assertEqual(pede("GET", x, chave="")[0], 403, x)
            self.assertEqual(pede("POST", "/api/accao", "{}", chave="", X_Gremlin="1")[0], 403)
            self.assertEqual(pede("GET", "/api/versao", chave="")[0], 200)
            self.assertEqual(pede("GET", "/api/estado", chave="", Cookie=f"gremlin{A.PORTA}={A.CHAVE}")[0], 200)
            self.assertEqual(pede("GET", f"/?k={A.CHAVE}", chave="")[0], 200)
            cod, csp, pagina = pede("GET", "/")
            nonce = re.search(r"nonce-([\w-]+)", csp)[1]
            self.assertEqual((cod, pagina.count(f'<script nonce="{nonce}">'.encode()), pagina.count(b"<script")), (200, 1, 1))
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertEqual(pede("GET", "/api/estado")[0], 200)
            self.assertEqual(pede("GET", "/api/estado", Host="mau.com")[0], 403)
            self.assertEqual(pede("GET", "/api/eventos", Sec_Fetch_Site="cross-site")[0], 403)
            for x in ("/../app.py", "/art/../app.py", "/art/%2e%2e/app.py", "/art/"):
                self.assertEqual(pede("GET", x)[0], 404)
            usadas = set(re.findall(r"/art/(\w+)\.webp", pagina.decode())) | set(re.findall(r"(?:pose|vazio)\('(\w+)'", pagina.decode())) | {f"act{i}" for i in range(1, 7)}
            for x in usadas - {"act"}:
                self.assertEqual(pede("GET", f"/art/{x}.webp")[2][8:12], b"WEBP", x)
            self.assertEqual(pede("POST", "/api/accao", "{}")[0], 403)  # a website can't set this header
            self.assertEqual(pede("POST", "/api/accao", "[" * 50_000, X_Gremlin="1")[0], 400)
            self.assertEqual(pede("POST", "/api/accao", b"", X_Gremlin="1", Content_Length="-1")[0], 413)
            self.assertEqual(pede("POST", "/api/importar", '{"nome": 1}', X_Gremlin="1")[0], 400)
            # and what the window really asks for is done
            self.assertEqual(pede("GET", "/api/arvore")[0], 200)
            self.assertEqual(pede("POST", "/api/accao", '{"a": "modo", "v": "loja"}', X_Gremlin="1")[0], 200)
            self.assertEqual(srv.app.cfg["modo"], "loja")
            code, _, body = pede("POST", "/api/importar", json.dumps({"nome": "titan.build", "texto": (BUILDS / "titan.build").read_text(encoding="utf-8")}), X_Gremlin="1")
            self.assertEqual((code, json.loads(body)), (200, {"erro": ""}))
            c = http.client.HTTPConnection("127.0.0.1", A.PORTA, timeout=5)
            c.request("GET", "/api/eventos", headers={"X-Key": A.CHAVE})
            self.assertTrue(c.getresponse().readline().startswith(b"data:"))
            c.close()
        finally:
            srv.shutdown()
            srv.server_close()


class ReviewProduct(unittest.TestCase):
    """The product and release findings."""
    setUp, diz = Captura.setUp, Captura.diz

    def test_first_loot_of_a_newcomer_is_not_recorded_as_worn(self):
        self.a.cfg["modo"], self.a.listas["equipado"] = "equipado", []
        self.diz('Generating level 2 area "G1_2" with seed 1', "[SCENE] Set Source [Clearfell]")
        self.assertEqual(self.a.cfg["modo"], "loot")

    def test_support_gem_waits_for_the_main_skill_being_created(self):
        self.a.log.nivel = 3
        self.a.build["fases"] = [{"de": 1, "ate": 100, "skills": [
            {"nome": "Mace Strike", "supports": ["Concentrated Area"]}, {"nome": "Boneshatter", "supports": ["Impact Shockwave"]}]}]
        self.a.dados["subir"] = ["Boneshatter"]
        self.a.sk.update(tenho={"Mace Strike": True}, gem={}, atr={})
        self.a.listas["materiais"] = [item("Uncut Skill Gems", "Currency", "Uncut Skill Gem (Level 1)"), item("Uncut Support Gems", "Currency", "Uncut Support Gem (Level 1)")]
        fazer = " ".join(self.a.tarefas_skills()[0])
        self.assertIn("Cria Boneshatter", fazer)
        self.assertNotIn("no Mace Strike", fazer)

    def test_bulk_stash_button_leaves_what_is_to_be_worn(self):
        self.a.listas["loot"] = [MACA]
        with mock.patch.object(self.a, "avaliar", return_value=(None, "EQUIPAR", [])):
            self.a.acao({"a": "stash_todos"})
        self.assertEqual(self.a.listas["loot"], [MACA])

    def test_newer_release_is_reported(self):
        for resposta, esperado in ((b'{"tag_name": "v99.0.0"}', "99.0.0"), (b'{"tag_name": "v0.0.1"}', ""), (b"<html>", ""), (b"[]", "")):
            with mock.patch.object(network, "pedir", return_value=resposta):
                self.assertEqual(network.versao_nova(), esperado)
        with mock.patch.object(network, "pedir", side_effect=OSError("404")):  # no release published yet
            self.assertEqual(network.versao_nova(), "")

    def test_readmes_show_the_app_version(self):
        root = Path(__file__).parent.parent
        for f in ("README.md", "README.pt.md", "CHANGELOG.md"):
            self.assertIn(A.VERSAO, (root / f).read_text(encoding="utf-8"), f)

    def test_opening_from_inside_the_zip_says_to_extract(self):
        for f in ("Portal Gremlin.cmd", "Create shortcut.cmd"):
            pasta = Path(tempfile.mkdtemp())
            shutil.copy(Path(__file__).parent.parent / f, pasta / f)
            r = subprocess.run(["cmd", "/c", str(pasta / f)], input=b"\n", capture_output=True, timeout=60)
            self.assertEqual(r.returncode, 1, f)
            self.assertIn(b"Extract the ZIP first", r.stdout, f)


if __name__ == "__main__":
    unittest.main()
