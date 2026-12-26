"""One-off move of the data saved by versions up to 0.9.0, which used Portuguese file names and keys.

Runs at every start and only touches what is still in the old form. Nothing is deleted: the old state files are copied
to backups/before-english first, and a file is never renamed over an existing one. An error stops the start, so the app
can't carry on with half of the data and save over the rest."""
import json
import shutil
from pathlib import Path

import core as n

FILE_NAMES = {"inventario.txt": "equipped.txt", "inventario.anterior.txt": "equipped.previous.txt", "loot.anterior.txt": "loot.previous.txt",
              "stash.anterior.txt": "stash.previous.txt", "materiais.txt": "materials.txt", "materiais.anterior.txt": "materials.previous.txt",
              "loja.txt": "shop.txt", "loja.anterior.txt": "shop.previous.txt", "estado.md": "status.md", "imagens": "pictures",
              "skills.anterior.json": "skills.previous.json", "precos.json": "prices.json"}
CONFIG = {"apanhar": "pickup", "mudar": "switch", "ativo": "active", "modo": "mode", "personagens": "characters", "lingua": "language",
          "atualizar": "update", "procurou": "checked_at", "versao_nova": "new_version", "precos": "prices", "imagens": "pictures",
          "liga": "league", "principal": "main_char", "dono": "owner", "ajuda": "help_level", "explicar": "explain", "so_agora": "only_now",
          "curtos": "short_texts", "duracao": "duration", "perigos": "dangers", "lembrete": "reminder", "lugar": "place",
          "esconder": "hide_key", "avisos": "messages"}
VALUES = {"mode": {"loja": "shop", "equipado": "equipped"}, "help_level": {"novo": "newcomer", "joguei": "played", "experiente": "experienced"},
          "bosses": {"todos": "all", "principais": "main_ones", "nenhum": "none"}, "duration": {"curta": "short", "longa": "long"},
          "reminder": {"sempre": "always", "breve": "brief", "nunca": "never"},
          "place": {"esquerda": "left", "direita": "right", "cima": "top", "baixo": "bottom"}}
MESSAGES = {"ponto": "point", "zona": "zone", "mortes": "deaths", "cidade": "town"}
TICKS = {"passivas": "passives", "conjuntos": "weapon_sets"}  # per character, in config.json
SKILLS = {"barra": "skill_bar", "tenho": "owned", "atr": "attr", "atr_nos": "attr_nodes"}
KEY_NAMES = {"Rato esq.": "Left mouse", "Rato dir.": "Right mouse", "Rato meio": "Middle mouse", "sem tecla": "no key"}
LOG = {"nome": "name", "outras": "other_ones", "zona": "zone", "nivel_zona": "zone_level", "ato": "act", "ingles": "english",
       "classe": "char_class", "nivel": "level", "passivas": "passives", "pontos_ato": "act_points", "premios": "rewards",
       "ato_max": "max_act", "zonas": "zones", "mortes": "deaths", "morreu_em": "died_in", "mapas": "maps", "superou": "moved_past"}
ADVICE = {"armas_mapas": "weapon_maps", "nao_subir": "do_not_level", "asc_nota": "asc_note", "subir": "level_up_order", "barra": "skill_bar",
          "pesquisas": "searches", "ordem_skills": "skill_order", "uso_material": "material_use", "uso_runa": "rune_use",
          "fontes": "sources", "guia": "guide"}
PRICES = {"liga": "league", "ligas": "leagues", "quando": "fetched_at", "unicos": "uniques", "itens": "items"}
GUIDE = {"titulo": "title", "de": "start", "ate": "until", "linhas": "lines"}


def renamed(d, names):
    return {names.get(k, k): v for k, v in d.items()} if isinstance(d, dict) else d


def config(d):
    if "procurou" in d:
        d["procurou"] = 0  # look for new game data again: a copy downloaded by the old version is no longer read
    d = renamed(d, CONFIG)
    for k, values in VALUES.items():
        if isinstance(d.get(k), str):
            d[k] = values.get(d[k], d[k])
    if "messages" in d:
        d["messages"] = renamed(d["messages"], MESSAGES)
    if isinstance(d.get("pob"), dict):
        d["pob"] = renamed(d["pob"], {"visto": "seen"})
    for name, ticked in (d.get("characters") or {}).items():
        ticked = d["characters"][name] = renamed(ticked, TICKS)
        if isinstance(ticked, dict) and "weapon_sets" in ticked:
            ticked["weapon_sets"] = renamed(ticked["weapon_sets"], {"sim": "yes"})
    return d


def skills(d):
    d = renamed(d, SKILLS)
    if isinstance(d.get("skill_bar"), dict):
        d["skill_bar"] = {k: KEY_NAMES.get(v, v) for k, v in d["skill_bar"].items()}
    return d


def log_state(d):
    d = renamed(d, LOG)
    if isinstance(d, dict) and isinstance(d.get("other_ones"), dict):
        d["other_ones"] = {name: renamed(x, LOG) for name, x in d["other_ones"].items()}
    return d


def progress(d):
    return {**d, **{k: log_state(d[k]) for k in ("base", "state") if k in d}}


def advice(d):
    d = renamed(d, ADVICE)
    if isinstance(d.get("guide"), list):
        d["guide"] = [renamed(x, GUIDE) for x in d["guide"]]
    if isinstance(d.get("skill_bar"), list):
        d["skill_bar"] = [[x[0], KEY_NAMES.get(x[1], x[1]), *x[2:]] for x in d["skill_bar"]]
    return d


def rewrite(f, change):
    try:
        old = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return  # missing or broken: the app's own reading deals with it, and says so
    if isinstance(old, dict) and (new := change(old)) != old:
        n.save(f, json.dumps(new, ensure_ascii=False, indent=1))


def migrate(folder):
    folder = Path(folder)
    characters = [p for p in folder.glob("personagem-*") if p.is_dir()]
    old_files = [f for d in (folder, *characters) for name in FILE_NAMES if (f := d / name).exists()]
    try:
        old_config = json.loads((folder / "config.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        old_config = {}
    first = bool(old_files or characters or isinstance(old_config, dict) and CONFIG.keys() & old_config.keys() - {"pictures"})
    keep = folder / "backups" / "before-english"
    if first and not keep.exists():
        tmp = keep.with_name("before-english.tmp")  # a copy cut in half must not pass for the whole one
        shutil.rmtree(tmp, ignore_errors=True)
        for d in (folder, *characters, folder / "advice"):
            where = tmp / d.relative_to(folder)
            where.mkdir(parents=True, exist_ok=True)
            for f in d.glob("*"):
                if f.is_file() and f.suffix in (".txt", ".json", ".md"):
                    shutil.copy2(f, where / f.name)
        tmp.replace(keep)
    rewrite(folder / "config.json", config)
    rewrite(folder / "progress.json", progress)
    for f in (folder / "advice").glob("*.json"):
        rewrite(f, advice)
    for f in old_files:
        if not (new := f.with_name(FILE_NAMES[f.name])).exists():
            f.rename(new)
    rewrite(folder / "prices.json", lambda d: renamed(d, PRICES))
    for d in characters:
        new = d.with_name("character-" + d.name.removeprefix("personagem-"))
        if not new.exists():
            d.rename(new)
    for d in (folder, *folder.glob("character-*")):
        rewrite(d / "skills.json", skills)
