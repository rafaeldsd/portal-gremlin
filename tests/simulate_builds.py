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

JOGO = Path(__file__).resolve().parent.parent / "app/game"
MARGEM = 3  # levels: anything leaving the build sooner than this no longer deserves materials


def ler(nome):
    return json.loads((JOGO / nome).read_text(encoding="utf-8"))


class Mundo:
    def __init__(self):
        self.gems, self.nos, mapa = ler("gems.json"), ler("nodes.json"), ler("links.json")
        self.viz = {}
        for a, bs in mapa.items():
            if a.startswith("*"):
                continue
            for b in bs:
                self.viz.setdefault(a, set()).add(b)
                self.viz.setdefault(b, set()).add(a)
        self.inicios = [x for x in mapa["*inicio"] if not x.startswith("Ascendancy")]
        self.inicio_de = {k[1:]: v[0] for k, v in mapa.items() if k.startswith("*")}
        self.classes = sorted(k[4:] for k in self.nos if k.startswith("asc:") and k[4:] in self.inicio_de)
        unico = {}
        for k, g in self.gems.items():
            unico.setdefault(g["nome"], []).append(k)
        self.ids = [k for k, g in self.gems.items() if len(unico[g["nome"]]) == 1]  # no repeated names: the rule has to know which one it is


def build_inventada(r, m):
    """A .build file in one of these shapes: by phases, one lifetime per skill, without levels, with gaps."""
    forma = r.choice(["fases", "por skill", "sem niveis", "buracos"])
    ativos = [k for k in m.ids if m.gems[k]["tipo"] != "support" and (m.gems[k]["nivel"] or r.random() < .08)]
    sups = [k for k in m.ids if m.gems[k]["tipo"] == "support"]
    prefixo = "Metadata/Items/Gems/"

    def skill(k, de, ate):
        s = {"id": prefixo + k, "support_skills": [r.choice([{"id": prefixo + x}, prefixo + x]) for x in r.sample(sups, r.randint(0, 5))]}
        if forma != "sem niveis":
            s["level_interval"] = [de, ate]
        return s
    skills = []
    if forma == "sem niveis":
        skills = [skill(k, 1, 100) for k in r.sample(ativos, r.randint(3, 9))]
    elif forma == "por skill":
        for k in r.sample(ativos, r.randint(5, 14)):
            de = r.choice([1, 1, r.randint(1, 70)])
            skills.append(skill(k, de, r.choice([100, r.randint(de, 100)])))
    else:
        cortes = sorted(r.sample(range(4, 90), r.randint(1, 5)))
        tem = r.sample(ativos, r.randint(3, 8))
        for i, (de, ate) in enumerate(zip([1] + cortes, [c - 1 for c in cortes] + [100])):
            if forma == "buracos" and r.random() < .5:
                ate = max(de, ate - r.randint(1, 5))
            skills += [skill(k, de, ate) for k in tem]
            tem = [k for k in tem if r.random() > .3] + r.sample(ativos, r.randint(1, 3))
            tem = list(dict.fromkeys(tem))
    # a connected tree from a class's start, sometimes unordered and sometimes with a part only for levelling
    classe = r.choice(m.classes)
    raiz = m.inicio_de[classe]
    def passeio(quantos, dentro):
        dentro, novos = set(dentro), []
        while len(novos) < quantos:
            perto = sorted({v for x in dentro for v in m.viz.get(x, ()) if v not in dentro and v not in m.inicios and not v.startswith("Ascendancy")})
            if not perto:
                break
            novos.append(r.choice(perto))
            dentro.add(novos[-1])
        return novos
    fica = passeio(r.randint(20, 90), [raiz])
    passivas = [{"id": x} for x in fica]
    if r.random() < .4:
        ate = r.randint(15, 60)
        passivas += [{"id": x, "level_interval": [1, ate]} for x in passeio(r.randint(3, 12), [raiz, *fica])]
    baralhada = r.random() < .5
    if baralhada:
        r.shuffle(passivas)
    return {"name": f"Inventada {forma}", **({"ascendancy": classe} if r.random() < .5 else {}), "classe do jogo": m.nos["asc:" + classe], "passives": passivas, "skills": skills, "inventory_slots": []}, raiz


def vida(b, chave, nivel_max=100):
    """From the raw file: skill (or skill and support) -> levels the build asks for it. A gap in the guide keeps what came before."""
    usa = {}
    todos = [(s.get("level_interval", [1, 100]), s) for s in b["skills"]]
    cobertos = {x for (de, ate), _ in todos for x in range(de, ate + 1)}
    for (de, ate), s in todos:
        for x in range(de, ate + 1):
            for k in chave(s):
                usa.setdefault(k, set()).add(x)
    fonte = {}
    for x in range(1, nivel_max + 1):
        antes = [c for c in cobertos if c <= x]
        fonte[x] = max(antes) if antes else min(cobertos)
    return {k: {x for x in fonte if fonte[x] in v} for k, v in usa.items()}


def material(classe, nome, quantos=1):
    return "\n".join([f"Item Class: {classe}", "Rarity: Currency", nome, "--------", f"Stack Size: {quantos}/20"])


class Erro(AssertionError):
    pass


def jogar(a, m, b, raiz, r):
    """Follows the advice to the letter and blows up at the first one that makes no sense."""
    nome = lambda x: m.gems[(x["id"] if isinstance(x, dict) else x).rsplit("/", 1)[-1]]["nome"]
    de_nome = {m.gems[k]["nome"]: m.gems[k] for k in m.ids}
    skills = vida(b, lambda s: [nome(s)])
    pares = vida(b, lambda s: [(nome(s), nome(x)) for x in s["support_skills"]])
    fica = lambda niveis, nv: any(x >= min(nv + MARGEM, 100) for x in niveis)
    nivel_de = a.dados["gem_nivel"]
    pede = lambda s: nivel_de[max(de_nome[s]["nivel"], 1) - 1]
    passivas = {p["id"]: p.get("level_interval", [1, 100]) for p in b["passives"]}
    a.sk = {"barra": {}, "tenho": {}, "gem": {}, "atr": {k: r.choice([15, 60, 400]) for k in n.ATR} if r.random() < .5 else {}, "atr_nos": 0}
    a.cfg["personagens"] = {}
    a.log.passivas, a.log.pontos_ato, a.log.classe = {}, {}, b["classe do jogo"]  # with no ascendancy in the file, play as this one
    primeira = next(iter(skills), None)
    if primeira:
        a.sk["tenho"][primeira] = True  # with nothing ticked, the app only asks to tick
    orbs = {}
    for nv in sorted({1, 100, *r.sample(range(2, 100), 14)}):
        a.log.nivel = nv
        maximo = sum(x <= nv for x in nivel_de)
        gem = lambda: r.randint(max(1, maximo - 4), min(20, maximo + 1))
        saco = Counter([f"Uncut Skill Gem (Level {gem()})" for _ in range(r.randint(0, 4))] + [f"Uncut Spirit Gem (Level {gem()})" for _ in range(r.randint(0, 2))]
                       + [f"Uncut Support Gem (Level {r.randint(1, 5)})" for _ in range(r.randint(0, 4))] + ["Lesser Jeweller's Orb"] * (r.random() < .3))
        a.listas["materiais"] = [material("Stackable Currency", x, q) for x, q in saco.items()]
        def falha(x):
            raise Erro(f"level {nv}: {x}\n  materials {dict(saco)}\n  has {a.sk}\n  advice " + "\n            ".join(fazer))
        ecra = json.loads(json.dumps(a.ver()))  # what the window receives
        fazer = ecra["tarefas_skills"]
        agora = [s for s, x in skills.items() if nv in x]
        fase = [f for f in ecra["fases"] if f["atual"]]
        if len(fase) != 1:
            falha(f"{len(fase)} fases ao mesmo tempo")
        mostradas = [s["nome"] for s in fase[0]["skills"] if not s.get("nota")]
        if sorted(mostradas) != sorted(agora):
            falha(f"a janela mostra {sorted(mostradas)} e a build pede {sorted(agora)}")
        if any(x in ecra["gems"]["prioridade"] for x in skills if not fica(skills[x], nv)):
            falha("a lista de prioridades tem uma skill que vai sair")

        def conferir(x, saco, subiu):
            """One piece of advice: what it spends must be in the bag and what it says to do must be in the build. Returns whether it's a level-up."""
            def gasta(nome, minimo=1):
                if not saco[nome]:
                    falha(f"manda usar {nome}, que ele não tem: {x}")
                if int((re.findall(r"Level (\d+)", nome) or [99])[0]) < minimo:
                    falha(f"{nome} não chega: {x}")
                saco[nome] -= 1
            if c := re.match(r"Cria (.+?) com a tua Uncut (Skill|Spirit) Gem de nível (\d+)\.", x):
                k = c[1]
                if subiu:
                    falha(f"manda subir uma skill antes de criar {k}")
                if nv not in skills[k] or not fica(skills[k], nv) or a.sk["tenho"].get(k):
                    falha(f"cria {k}, que a build não quer")
                if pede(k) > nv or not de_nome[k]["nivel"] or de_nome[k]["tipo"] != c[2].lower():
                    falha(f"cria {k}, que não se pode criar assim")
                gasta(f"Uncut {c[2]} Gem (Level {c[3]})", de_nome[k]["nivel"])
            elif c := re.match(r"Guarda a Uncut Spirit Gem de nível (\d+) para (.+?): ainda não te vejo Spirit", x):
                if any(b["feito"] and "Spirit" in b["da"] for b in ecra["bonus"]):
                    falha(f"diz que não há Spirit, e há: {x}")
                gasta(f"Uncut Spirit Gem (Level {c[1]})", de_nome[c[2]]["nivel"])
            elif c := re.match(r"Guarda a Uncut (Skill|Spirit) Gem de nível (\d+) para (.+?), que entra no nível (\d+)", x):
                gasta(f"Uncut {c[1]} Gem (Level {c[2]})", de_nome[c[3]]["nivel"])
                if int(c[4]) not in skills[c[3]] or not nv < int(c[4]) <= nv + MARGEM:
                    falha(f"{c[3]} não entra no nível {c[4]}")
            elif c := re.match(r"Sobe (.+?) de (\d+) para (\d+) com a tua Uncut (Skill|Spirit) Gem", x):
                k = c[1]
                if nv not in skills[k] or not fica(skills[k], nv) or a.sk["gem"].get(k) != int(c[2]):
                    falha(f"gasta uma gem em {k}, que vai sair")
                gasta(f"Uncut {c[4]} Gem (Level {c[3]})", int(c[2]) + 1)
                return True
            elif c := re.match(r"(?:Põe (.+?) no (.+?)(?: com a tua Uncut Support Gem de nível (\d+))?|Muda (.+?) de (.+?) para (.+?))\.(?: |$)", x):
                sup, k = c[1] or c[4], c[2] or c[6]
                if (k, sup) not in pares or nv not in pares[k, sup] or not fica(pares[k, sup], nv):
                    falha(f"põe {sup} no {k}, que a build não quer")
                if not a.sk["tenho"].get(k):
                    falha(f"põe um support em {k}, que ele não tem")
                if c[5]:
                    if not a.sk["tenho"].get(f"{c[5]}|{sup}") or nv in pares.get((c[5], sup), ()):
                        falha(f"tira {sup} de {c[5]}, que precisa dele")
                else:
                    gasta(f"Uncut Support Gem (Level {c[3]})" if c[3] else sup, de_nome[sup]["nivel"])
                if o := re.search(r"Abre primeiro o lugar com a tua (.+?)\.", x):
                    gasta(o[1])
                if (y := re.search(r"Tira (.+?) para lhe dar lugar", x)) and nv in pares.get((k, y[1]), ()):
                    falha(f"tira {y[1]}, que a build quer")
            elif saco or "Conta os teus materiais" not in x:
                falha(f"conselho que o simulador não conhece: {x}")
            return subiu
        subiu, resto = False, Counter(saco)
        for x in fazer:  # the whole list must fit in what the player has
            subiu = conferir(x, resto, subiu)
        for _ in range(80):  # and now do it all, one at a time, with the window's button
            if not ecra["com_botao"]:
                break
            x = ecra["com_botao"][0]
            conferir(x, saco, False)
            if not a.acao({"a": "fiz", "t": x}):
                falha(f"o botão não fez nada: {x}")
            for k in skills:
                postos = [y for y, v in a.sk["tenho"].items() if v and y.startswith(k + "|")]
                orbs[k] = orbs.get(k, 2) + ((f" no {k} " in x or f" para {k}." in x) and "Abre primeiro" in x)
                if len(postos) > orbs[k]:
                    falha(f"{k} ficou com {len(postos)} supports em {orbs[k]} lugares: {x}")
            ecra = json.loads(json.dumps(a.ver()))
            fazer = ecra["tarefas_skills"]
            if +saco != Counter({y["nome"]: y["total"] for y in ecra["materiais"]}):
                falha(f"o botão gastou outra coisa: {x}")
        else:
            falha("a lista nunca acaba")
        # nothing that could be done was left unsaid
        for y in ecra["espera"]:  # gems saved until the attribute is there don't count
            if c := re.search(r"^(.+?): .*Guarda a Uncut de nível (\d+) para ela", y["t"]):
                saco[f"Uncut {de_nome[c[1]]['tipo'].title()} Gem (Level {c[2]})"] -= 1
        espera, dito = " ".join(y["t"] for y in ecra["espera"]), " ".join(fazer)
        sobra = lambda tipo, minimo: any(q > 0 and (y := re.match(rf"Uncut {tipo} Gem \(Level (\d+)\)", g)) and minimo <= int(y[1]) and (tipo == "Support" or int(y[1]) <= maximo) for g, q in saco.items())
        for k in agora:
            g = de_nome[k]
            if not fica(skills[k], nv) or "Guarda a" in dito or k in espera:
                continue
            if not a.sk["tenho"].get(k) and g["nivel"] and pede(k) <= nv and sobra(g["tipo"].title(), g["nivel"]):
                falha(f"não diz que já pode criar {k}")
            if a.sk["tenho"].get(k) and a.sk["gem"].get(k) and (k in ecra["gems"]["prioridade"] or g["tipo"] == "spirit") and sobra(g["tipo"].title(), a.sk["gem"][k] + 1):
                falha(f"não diz que já pode subir {k}")
            postos = [y for y, v in a.sk["tenho"].items() if v and y.startswith(k + "|")]
            for (k2, sup), niveis in pares.items():
                if k2 == k and a.sk["tenho"].get(k) and pede(k) <= nv and nv in niveis and fica(niveis, nv) and len(postos) < 2 and not a.sk["tenho"].get(f"{k}|{sup}") \
                        and de_nome[sup]["nivel"] and sobra("Support", de_nome[sup]["nivel"]) and sup not in espera:
                    falha(f"não diz que já pode pôr {sup} no {k}")
        for g in ecra["materiais"]:
            if g["nome"].startswith("Uncut Skill"):
                for s in skills:
                    if re.search(rf"(?:Cria |depois |: |, ){re.escape(s)}(?=[.,])", g["uso"]) and not fica(skills[s], nv):
                        falha(f"{g['nome']} serve para {s}, que vai sair")
        for e in ecra["espera"]:
            s = e["t"].split(":")[0].split(" no ")[-1]
            if s in skills and not fica(skills[s], nv):
                falha(f"pede atributos para {s}, que vai sair")
        # the tree: each node must be clickable now and stay in the build
        for _ in range(max(0, nv - 1 - len(a.log.passivas))):
            p = a.arvore()["proximos"]
            if not p:
                break
            i = p[0]["id"]
            if not m.viz.get(i, set()) & ({raiz} | set(a.log.passivas)):
                falha(f"o nó {i} não está ligado ao que ele tem")
            if not passivas[i][0] <= nv or passivas[i][1] < min(nv + MARGEM, 100):
                falha(f"o nó {i} não é para este nível")
            a.log.passivas[i] = m.nos[i]
        acabou = [i for i in a.log.passivas if passivas[i][1] < nv]
        if len(a.arvore()["fora"]) != len(acabou):
            falha("não diz que nós já se podem tirar")
        for i in acabou:
            a.log.passivas.pop(i)
    faltou = [i for i, (de, ate) in passivas.items() if ate == 100 and i not in a.log.passivas]
    if faltou and len(a.log.passivas) < 99:
        raise Erro(f"followed everything and still lacks {len(faltou)} nodes")


def correr(a, quantas, semente=1):
    m = Mundo()
    for i in range(quantas):
        r = random.Random(f"{semente}/{i}")
        b, raiz = build_inventada(r, m)
        f = A.BUILDS / "simulada.build"
        f.write_text(json.dumps(b), encoding="utf-8")
        try:
            a.usar_build(n.ler_build(f, a.gems, a.nos, a.bases))
            jogar(a, m, b, raiz, r)
        except Exception as e:
            raise Erro(f"build {semente}/{i} ({b['name']}): {type(e).__name__}: {e}") from e
        finally:
            f.unlink()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    A.achar_log = lambda: Path(os.environ["GREMLIN_DATA"]) / "Client.txt"
    A.k32.GetUserDefaultUILanguage = lambda: 0x816
    quantas, semente = (int(x) for x in (sys.argv[1:] + ["200", "1"][len(sys.argv) - 1:])[:2])
    app = A.App()
    erros = []
    for i in range(quantas):
        try:
            correr(app, 1, f"{semente}-{i}")
        except Erro as e:
            erros.append(str(e))
    for e in erros[:4]:
        print(e, "\n")
    print(f"{quantas} builds, {len(erros)} with wrong advice")
    sys.exit(bool(erros))
