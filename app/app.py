"""Portal Gremlin: a local window that follows the game.

GGG rules this file must respect (pathofexile.com/developer/docs#policy):
one manual click = one single action in the game (copy the item), always the same, and one clipboard read
per click. No timers that send keys, and no memory reading.
"""
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import deque
from types import SimpleNamespace
from pathlib import Path
from urllib.parse import quote, urlsplit


def startup_failure(kind, error, trace):
    """Anything that fails while loading: pythonw has no console, so without this a double click does nothing."""
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, f"Could not start / Não consegui abrir:\n\n{kind.__name__}: {error}", "Portal Gremlin", 0x10)


if __name__ == "__main__":
    sys.excepthook = startup_failure

import core as n
import network
from migrate import migrate
from config import (HELP_LEVELS, MESSAGE_KINDS, BOSSES, DURATION, REMINDER, PLACES, HERE, BUILDS, CODE_VERSION, COLORS, F, MODES, MODE_NAMES, DATA_DIR, POB, PORT, SITES, KEYS, DOWNLOADS_DIR,
                    VERSION, log_error)
from core import tr
from overlay import messages
from server import KEY, make_server
from update import FILES, version_number
from windows import copying, modifiers_held, find_log, copy_item, game_in_front, k32, read_clipboard, is_pressed, only_me, u32

PRICES_MAX_AGE = 48 * 3600  # older prices could tell the player to throw away something that went up


class App:
    def __init__(self):
        self.lock = threading.RLock()
        self.version, self.new_one = 0, threading.Condition()
        self.messages = queue.Queue()
        self.history_list = deque(maxlen=8)  # to read calmly what went by in the middle of a fight
        self.clients, self.no_clients_since = 0, None
        self.quit_app = False
        self.card, self.card_since, self.card_version = None, 0, -1  # the reminder on top of the game
        self.hidden_card, self.demo_until = False, 0
        self.game_window = None
        self.watching, self.refused, self.seen_builds = None, set(), None  # waiting for the .build file the player went to get
        self.updating = self.update_failed = False
        self.fetching_prices, self.prices_failed_at = False, 0
        self.price_failures = 0
        self.load_game()
        self.cfg_file = DATA_DIR / "config.json"
        self.cfg = {"pickup": "Mouse 5", "switch": "Mouse 4", "active": True, "mode": "loot", "characters": {}, "build": "", "language": "", "pob": {"seen": 0, "msg": ""},
                    "update": True, "checked_at": 0, "new_version": "", "prices": True, "pictures": True, "league": "",
                    "main_char": "", "owner": "", "builds": {},  # who owns the files in the main folder, who played last, and each character's build
                    "help_level": "", "explain": True, "only_now": False, "short_texts": False, "bosses": "all", "duration": "normal", "dangers": n.DANGERS, "reminder": "always", "place": "left", "hide_key": "F7", "messages": dict.fromkeys(MESSAGE_KINDS, True)}
        had_used_it = self.cfg_file.exists()
        self.restore_cfg()
        migrate(DATA_DIR)  # data saved by earlier versions, under Portuguese names
        self.prices = network.read_prices()
        self.back_up_data()
        self.read_json(self.cfg_file, self.cfg)
        for k, new_one in (("pickup", "F6"), ("switch", "F7"), ("hide_key", "F7")):  # saved by earlier versions, see KEYS
            if self.cfg[k] in ("F8", "F9"):
                self.cfg[k] = new_one
        if self.cfg["hide_key"] in (self.cfg["pickup"], self.cfg["switch"]):  # one key, one thing
            self.cfg["hide_key"] = ""
        self.cfg["pob"] = {"seen": 0, "msg": ""} | self.cfg["pob"]  # a hand-edited file can have the right keys with the wrong contents
        self.cfg["characters"] = {k: v for k, v in self.cfg["characters"].items() if isinstance(v, dict)}
        self.cfg["builds"] = {k: v for k, v in self.cfg["builds"].items() if isinstance(v, str)}
        self.cfg["messages"] = {**HELP_LEVELS.get(self.cfg["help_level"], HELP_LEVELS["newcomer"])["messages"], **self.cfg["messages"]}  # the kinds that didn't exist yet when it was saved
        if not self.cfg["language"]:  # earlier users had the app in Portuguese; everyone else gets the Windows language
            self.cfg["language"] = "pt" if had_used_it or k32.GetUserDefaultUILanguage() & 0x3ff == 0x16 else "en"
            if not had_used_it:
                self.cfg["mode"] = "equipped"  # newcomers start by showing what they are wearing
        if self.cfg["mode"] not in MODES or self.cfg["mode"] == "shop":  # someone opening the app is no longer at the shop
            self.cfg["mode"] = "loot"
        self.load_language()
        n.on_save_failure = lambda f: self.notify(tr("Couldn't save {x}", x=f.name), [tr("Close the program that has it open, or free up disk space, then try again.")], "#e0776a", 6)
        self.folder_path, self.opened_lists, self.written = None, set(), ""
        self.bosses_seen, self.warned_classes = set(), set()
        log = find_log()
        if not log.is_file() and (saved := self.cfg.get("log")) and Path(saved).is_file():
            log = Path(saved)
        self.log = n.Log(log)
        self.resume_log()
        self.log.read()
        old_ones = [x for x in self.cfg["characters"] if x]
        if not self.cfg["main_char"] and len(old_ones) == 1:  # the files used to be shared by all characters: they stay with whoever was using them
            self.cfg["main_char"] = self.cfg["owner"] = old_ones[0]
        self.owner = self.cfg["owner"]
        self.sync_character()
        if self.cfg["mode"] == "equipped" and self.lists["equipped"]:  # left on yesterday: the next pickup would replace the gear
            self.cfg["mode"] = "loot"
        if "bonus" in self.cfg:  # there used to be a single character
            self.cfg["characters"].setdefault(self.log.name, {"bonus": self.cfg.pop("bonus"), "passives": self.cfg.pop("passives", {})})
        self.remembered = {b["id"] for b in self.bonus() if b["failed"]}  # the ones already left behind are shown on Home
        self.recheck_stash(False)
        self.summary()

    @staticmethod
    def read_json(f, target):
        if f.exists():
            try:
                target.update({k: v for k, v in dict(json.loads(f.read_text(encoding="utf-8-sig"))).items()
                             if k not in target or isinstance(v, type(target[k]))})
            except (ValueError, TypeError):
                placed = f.with_suffix(".broken.json")  # an earlier spoiled one is kept too
                os.replace(f, f.with_suffix(f".estragado-{int(time.time())}.json") if placed.exists() else placed)

    # -- safety nets
    def restore_cfg(self):
        """A lost or spoiled config.json could give one character's files to another: bring back the last good copy."""
        def good(f):
            try:
                return isinstance(json.loads(f.read_text(encoding="utf-8-sig")), dict)
            except (OSError, ValueError):
                return False
        if good(self.cfg_file):
            return
        for f in sorted(DATA_DIR.glob("backups/*/config.json"), reverse=True):
            if good(f):
                if self.cfg_file.exists():
                    os.replace(self.cfg_file, self.cfg_file.with_suffix(".broken.json"))
                shutil.copy2(f, self.cfg_file)
                return

    def back_up_data(self):
        """Once a day, a copy of what would be hard to redo. The last 7 are kept, in backups/."""
        where_to = DATA_DIR / "backups" / time.strftime("%Y-%m-%d")
        if where_to.exists():
            return
        try:
            for d in (DATA_DIR, *DATA_DIR.glob("character-*")):
                for name in ("equipped.txt", "stash.txt", "materials.txt", "skills.json", "config.json", "progress.json"):
                    try:
                        if (f := d / name).is_file() and f.stat().st_size:
                            (to_list := where_to / d.relative_to(DATA_DIR)).mkdir(parents=True, exist_ok=True)
                            shutil.copy2(f, to_list / name)
                    except OSError:
                        log_error()
            for old_one in sorted((DATA_DIR / "backups").glob("????-??-??"))[:-7]:
                shutil.rmtree(old_one, ignore_errors=True)
        except OSError:
            log_error()

    def log_head(self):
        """The log's first line: it only changes when the file was deleted and started again."""
        try:
            with open(self.log.f, "rb") as h:
                return h.readline(200).decode("utf-8", "replace")
        except OSError:
            return ""

    def resume_log(self):
        """"base" is what came from logs that no longer exist; the current one is read on top of it."""
        self.progress_of = {"head": "", "base": {}, "state": {}}
        self.read_json(DATA_DIR / "progress.json", self.progress_of)
        head = self.log_head()
        if head and head != self.progress_of["head"]:
            self.progress_of.update(head=head, base=self.progress_of["state"])
        try:
            self.log.restore(self.progress_of["base" if head else "state"])  # no log to read: show what was last known
        except (ValueError, TypeError, AttributeError):
            log_error()

    def save_progress(self):
        if (head := self.log_head()) and head != self.progress_of["head"]:
            self.progress_of.update(head=head, base=self.progress_of["state"])
        if self.log.name and (state := self.log.state()) != self.progress_of["state"]:  # never swaps what is known for nothing
            self.progress_of["state"] = state
            n.save(DATA_DIR / "progress.json", json.dumps(self.progress_of, ensure_ascii=False))

    # -- game data
    def load_game(self):
        """The data that ships with the app or, if newer, the data update.py fetched."""
        d = {k: json.loads((HERE / "game" / f"{f}.json").read_text(encoding="utf-8")) for k, f in FILES.items() if k != "pictures"}
        version = json.loads((HERE / "game/version.json").read_text(encoding="utf-8"))["data"]
        self.trade_table = json.loads((HERE / "game/trade.json").read_text(encoding="utf-8"))
        f = DATA_DIR / "game.json"
        if f.exists():
            try:
                x = json.loads(f.read_text(encoding="utf-8"))
                if version_number(x["data"]) > version_number(version):
                    return self.build_game_data({k: x[k] if k != "positions" else x.get(k, d[k]) for k in d}, x["data"])  # it didn't include the positions before
            except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                log_error()
        self.build_game_data(d, version)

    def build_game_data(self, d, version):
        self.gems, self.nodes, self.bases = n.read_gems(d["gems"]), d["nodes"], d["bases"]
        self.asc = {k: v for k, v in self.nodes.items() if k.startswith("asc:")}
        self.area_map = {k: list(v) for k, v in d["links"].items()}
        self.positions = d["positions"]
        near = [k for k in self.positions if not k.startswith("Ascendancy")]  # the ascendancy has its own drawing
        self.drawing = json.dumps({"nodes": {k: [*self.positions[k][:3], self.nodes.get(k, ""), self.positions[k][3]] for k in near},
                                   "links": [[a, b] for a, v in d["links"].items() if not a.startswith("*") for b in v]}, ensure_ascii=False).encode()
        for k, v in d["links"].items():
            if not k.startswith("*"):
                for x in v:
                    self.area_map.setdefault(x, []).append(k)
        self.data_version = version

    def update(self, force=False):
        """Looks for new data in another process, at the lowest priority, so it takes no time from the game."""
        self.changed()
        self.cfg["new_version"] = network.new_version() or self.cfg["new_version"]
        try:
            r = subprocess.run([sys.executable, str(HERE / "update.py"), str(DATA_DIR), self.data_version, *(["--force"] if force else [])], capture_output=True, timeout=600,
                               creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)
            self.update_failed = r.returncode != 0  # no internet, for example: keep the data we have
            if r.returncode not in (0, 2):  # 2: a version that had already failed
                log_error("update.py: " + r.stderr.decode("utf-8", "replace")[-2000:])
            with self.lock:
                if r.stdout.strip():
                    self.load_game()
                    self.load_build()
                    self.notify(tr("Game data updated"), [tr("Version {x}.", x=self.data_version)], COLORS["EQUIP"], 6)
        except subprocess.TimeoutExpired:
            self.update_failed = True
        finally:
            with self.lock:
                self.cfg["checked_at"] = int(time.time())
                self.updating = False  # before saving: a failed save must not leave it stuck
                self.save_cfg()
                self.changed()

    # -- character
    def open_data(self, name):
        """This character's gear, loot, stash and skills. The main one uses the usual folder; the others have one each.

        Nothing is copied or moved when switching: an interruption can't mix or lose data."""
        folder_path = DATA_DIR if name in ("", self.cfg["main_char"]) else DATA_DIR / ("character-" + re.sub(r"[^\w-]", "_", name))
        if folder_path == self.folder_path:
            return
        folder_path.mkdir(exist_ok=True)
        # read into locals first: if a file is busy, nothing changes and the next try starts over
        files = {k: folder_path / F[k].name for k in ("equipped", "loot", "stash", "shop")} | {"materials": DATA_DIR / F["materials"].name}
        sk = {"skill_bar": {}, "owned": {}, "gem": {}, "attr": {}, "attr_nodes": -1, "upgraded": []}  # keys, what they already have, gem levels, attributes, and how many Attribute nodes were already counted
        self.read_json(folder_path / "skills.json", sk)
        for k in ("attr", "gem"):
            sk[k] = {x: v for x, v in sk[k].items() if isinstance(v, int)}
        old_items = self.data["old_names"]  # names corrected from the build's page
        sk["owned"] = {"|".join(old_items.get(x, x) for x in k.split("|")): v for k, v in sk["owned"].items()}
        if folder_path not in self.opened_lists:
            n.previous_copy(files["loot"])  # loot is temporary: it starts empty, and a copy is kept
            n.save_list(files["shop"], [])
            self.opened_lists.add(folder_path)
        lists = {k: n.read_list(f) for k, f in files.items()}
        F.update(files)
        self.folder_path, self.skills_file, self.sk, self.lists = folder_path, folder_path / "skills.json", sk, lists
        self.undo, self.stash_before, self.town_said = None, {}, []
        self.taken_off = ""  # the last piece taken off, until the player deals with it

    def sync_character(self):
        """If the log switched character, move to that character's data and build. Returns whether it switched from one to another."""
        name = self.log.name or self.owner
        if name and not self.cfg["main_char"]:
            self.cfg["main_char"] = name
        before, changed = self.owner, bool(self.owner and name != self.owner)
        if changed and self.build_file:
            self.cfg["builds"][before] = self.build_file
        self.open_data(name)  # first: if it fails, the files are still the previous character's
        self.owner = self.cfg["owner"] = name
        if changed:
            self.cfg["build"] = self.cfg["builds"].get(name) or self.build_for_class()
            self.load_build()
        if name != before:
            self.save_cfg()
        return changed

    def build_for_class(self):
        """The newest build made for the character's class, or "" if none says so."""
        for f in self.list_builds():
            try:
                if n.base_class(n.read_build(f, self.gems, self.nodes, self.bases).get("char_class") or "", self.asc) == n.base_class(self.log.char_class, self.asc):
                    return f.name
            except Exception:  # broken file: load_build() is the one that reports it
                continue
        return ""

    def swapped_char(self):
        self.remembered = {b["id"] for b in self.bonus() if b["failed"]}
        self.bosses_seen = set()
        self.recheck_stash(False)
        self.notify(tr("Playing {x}", x=self.log.name), [tr("Gear, loot, stash, skills and build are this character's own.")], "#7cc7b2", 7)

    def characters(self):
        """The permanent bonuses each character already has, so nothing is left behind on any of them."""
        out = []
        for name, l in [(self.log.name, self.log), *((k, SimpleNamespace(zone="", **v)) for k, v in self.log.other_ones.items())]:
            if name:
                b = n.bonus(self.data, l, self.cfg["characters"].get(name, {}).get("bonus", {}))
                out.append({"name": name, "char_class": l.char_class, "level": l.level, "current": name == self.log.name, "done_ids": sum(x["done"] for x in b), "total": len(b),
                            "asc": n.asc_points(l.passives), "missing_ones": [f"{x["zone"]}: {x["how"]}" for x in b if x["failed"]]})
        return out

    def mine(self, k):
        """What the player ticked by hand ("bonus" or "passives") for the current character."""
        p = self.cfg["characters"]
        if self.log.name and "" in p and self.log.name not in p:
            p[self.log.name] = p.pop("")  # ticked before the game gave the name
        return p.setdefault(self.log.name, {}).setdefault(k, {})

    # -- language
    def languages(self):
        return {"en": "English"} | {f.stem: json.loads(f.read_text(encoding="utf-8")).get("_name", f.stem) for f in sorted((HERE / "languages").glob("*.json"))}

    def load_language(self):
        f = HERE / "languages" / f"{self.cfg["language"]}.json"
        n.use_language(f if f.exists() else None)
        self.load_build()

    # -- build
    def list_builds(self):
        return sorted(BUILDS.glob("*.build"), key=lambda f: -f.stat().st_mtime) if BUILDS.exists() else []

    def load_build(self):
        """The chosen build or, with no choice, the newest one that can be read."""
        ha = self.list_builds()
        chosen = next((x for x in ha if x.name == self.cfg["build"]), None)
        self.build_error, self.build_file, self.build_date = "", "", ""
        for f in [chosen] if chosen else ha:
            try:  # the file comes from the internet: whatever happens, the app has to open
                self.use_build(n.read_build(f, self.gems, self.nodes, self.bases))
                self.build_file, self.build_date = f.name, time.strftime("%Y-%m-%d", time.localtime(f.stat().st_mtime))
                return
            except Exception as e:
                self.build_file = self.build_file or f.name
                self.build_error = self.build_error or tr("I couldn't read {f}: {e}", f=f.name, e=f"{type(e).__name__}: {e}")
        self.use_build({"name": "", "link": "", "steps": [], "phases": [], "slots": {}, "attribute": "Str", "asc": tr("ascendancy"), "vanished": 0})

    def read_advice(self):
        """The hand-written advice files, the player's own ones first. A broken one is left out and named."""
        out, broken = [], []
        for x in (x for d in (DATA_DIR, HERE) for x in sorted((d / "advice").glob("*.json"))):
            try:
                c = json.loads(x.read_text(encoding="utf-8-sig"))
                if not isinstance(c.get("builds"), list):
                    raise ValueError('"builds"')
                out.append(c | {"_file": x.name})
            except (OSError, ValueError, AttributeError) as e:
                broken.append(tr("I couldn't read {f}: {e}", f=x.name, e=f"{type(e).__name__}: {e}"))
        self.advice_error = " ".join(broken)
        return out

    def use_build(self, build):
        advice_list = self.read_advice()
        base = (HERE / "data.json").read_text(encoding="utf-8")
        try:
            data = n.merge_data(base, build, self.gems, advice_list)
        except Exception:  # one of the advice files, not the build: keep the good ones and name the bad one
            good_ones, data = [], n.merge_data(base, build, self.gems, [])
            for c in advice_list:
                try:
                    data, good_ones = n.merge_data(base, build, self.gems, good_ones + [c]), good_ones + [c]
                except Exception as e:
                    self.advice_error += " " + tr("I couldn't read {f}: {e}", f=c["_file"], e=f"{type(e).__name__}: {e}")
        json.dumps({k: v for k, v in build.items() if k not in ("weapons", "accepted", "shields")})  # if something can't be shown, fail here and not in the window
        self.build, self.data, self.seen_at = build, data, None
        self.at_level()

    def at_level(self):
        """Fits the build to the level: weapons, gear, mod values and node order change along the guide."""
        lvl, char_class = (self.log.level, self.log.char_class) if hasattr(self, "log") else (1, "")
        if self.seen_at != (lvl, char_class):
            self.build.update(n.at_level(self.build, lvl, self.gems[1]))
            self.steps = n.steps_at_level(self.build, lvl, self.area_map, char_class)
            n.WEIGHTS.clear()
            n.WEIGHTS.update(self.build["weights"])
            self.seen_at = (lvl, char_class)
        return self.build

    def import_build(self, name, conteudo):
        """Saves a .build file in the game's folder and starts using it. Returns the error, or ""."""
        if len(conteudo) > n.MAX_BUILD:
            return tr("file too large")
        BUILDS.mkdir(parents=True, exist_ok=True)
        tmp = DATA_DIR / "importar.tmp"
        tmp.write_bytes(conteudo)
        try:
            n.read_build(tmp, self.gems, self.nodes, self.bases)
        except Exception as e:
            return str(e) if isinstance(e, n.InvalidBuild) else tr("not a Path of Exile 2 build")
        finally:
            tmp.unlink(missing_ok=True)
        same_one = next((f for f in self.list_builds() if f.stat().st_size == len(conteudo) and f.read_bytes() == conteudo), None)
        if not same_one:
            base = re.sub(r"[^\w ()-]", "_", re.sub(r"\.build$", "", name, flags=re.I)).strip()[:80] or "build"
            if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", base):  # names Windows reserves
                base = "build " + base
            free_points = (BUILDS / f"{base}{x}.build" for x in ("", *(f" ({i})" for i in range(2, 1000))))
            same_one = next(f for f in free_points if not f.exists())  # never overwrites a build that is already there
            same_one.write_bytes(conteudo)
        self.cfg["build"], self.watching = same_one.name, None
        self.seen_builds = self.builds_signature()
        self.load_build()
        self.save_cfg()
        self.notify(tr("Build ready: {x}", x=self.build["name"] or same_one.stem), [], COLORS["EQUIP"], 6)
        self.summary()
        self.changed()
        return ""

    def builds_signature(self):
        return {(f.name, f.stat().st_mtime_ns) for f in self.list_builds()}

    def watch_builds(self):
        """A new build in the game's folder shows up on its own; Downloads is only searched after the player opens a guide here."""
        now = self.builds_signature()
        if self.seen_builds is not None and now != self.seen_builds:
            new_items = {x[0] for x in now - self.seen_builds}
            self.seen_builds = now
            if self.watching and new_items:
                self.cfg["build"], self.watching = max(new_items, key=lambda x: (BUILDS / x).stat().st_mtime), None
                self.save_cfg()
            self.load_build()
            self.changed()
        self.seen_builds = now
        if self.watching:
            if time.time() - self.watching["since"] > 1800:
                self.watching = None
                return self.changed()
            for f in DOWNLOADS_DIR.glob("*.build"):
                st = f.stat()
                if st.st_mtime > self.watching["since"] and (f.name, st.st_mtime_ns) not in self.refused and st.st_size <= n.MAX_BUILD:
                    if not self.import_build(f.name, f.read_bytes()):
                        return
                    self.refused.add((f.name, st.st_mtime_ns))

    def gem(self, name):
        """(minimum Uncut level, character level needed to use it)"""
        g = self.data["gem_min"].get(name) or max(self.gems[1].get(name, {}).get("level", 1), 1)
        return g, self.data["gem_levels"][g - 1]

    def support(self, name):
        """(attribute it asks for, Uncut Support Gem level)"""
        g = self.gems[1].get(name)
        return (max(zip(g["asks"], n.ATTRS))[1] if g and any(g["asks"]) else "", g["level"] if g else 0)

    # -- helpers
    def changed(self):
        with self.new_one:
            self.version += 1
            self.new_one.notify_all()

    def save_cfg(self):
        n.save(self.cfg_file, json.dumps(self.cfg, ensure_ascii=False, indent=1))

    def save_skills(self):
        self.folder_path.mkdir(exist_ok=True)
        n.save(self.skills_file, json.dumps(self.sk, ensure_ascii=False, indent=1))

    def save_list(self, k):
        self.folder_path.mkdir(exist_ok=True)
        n.save_list(F[k], self.lists[k])

    def notify(self, title, lines=(), colour="#e39a5b", seconds_shown=4, kind=None, on_card=False):
        """kind = one of MESSAGE_KINDS, for messages the player can turn off or shorten; the others answer something they did.

        no_lembrete = already on the card that stays in view: only shown here if the player turned that card off."""
        if kind:
            self.history_list.appendleft([time.strftime("%H:%M"), title, " ".join(lines)])
            if not self.cfg["messages"].get(kind, True) or on_card and self.cfg["reminder"] != "never":
                return
            lines = list(lines)[:1] if self.cfg["short_texts"] else lines
            seconds_shown = max(6.1, seconds_shown * DURATION.get(self.cfg["duration"], 1))  # up to 6 s it would jump ahead of the others
        elif seconds_shown <= 6:  # an answer to a click: long enough to read, and still ahead of the others
            seconds_shown = min(6, max(4, seconds_shown * DURATION.get(self.cfg["duration"], 1)))
        # nobody reads more than this mid-fight; the full text is in the window
        self.messages.put((n.shorten(title, 70), [n.shorten(x, 200) for x in lines][:3], colour, seconds_shown))

    def zone_lines(self):
        """What matters in this zone, in short sentences: [mark, text]. Empty mark = continues the line above."""
        wants, short_texts, out, tree = self.cfg["messages"], self.cfg["short_texts"], [], self.passive_tree()
        already_passed = self.log.act < self.log.max_act  # they came back: the path and the main bosses are already done
        if wants["point"] and tree["free_points"] and tree["next_ones"] and not self.wrong_class():
            out.append(["point", tr("Points to spend: {n}. Next: {x}", n=tree["free_points"], x=tree["next_ones"][0]["name"])])
        zones = {n._z(k): v for k, v in self.data["zone_tips"].items()}
        if wants["zone"] and not already_passed and (tip := zones.get(n._z(re.sub(r" \(Past\)$", "", self.log.zone)))):
            out += [["go" if k == 0 else "", x] for k, x in enumerate(tip[:1 if short_texts else 2])]
        elif wants["zone"] and not already_passed and self.without_tips() and not self.log.in_town():
            out.append(["go", tr("I don't have zone or boss tips for this act yet.")])
        bonus = self.bonus()
        bosses = [b for b in self.bosses_here() if wants["boss"]] if not already_passed else []
        for b in bonus:
            if b["here"] and not b["done"] and wants["bonus"]:
                out.append(["bonus", n.shorten(f"{b["gives"]}: {b["how"]}", 200)])
                if b.get("where") and not short_texts:
                    out.append(["", n.shorten(b["where"].split(". ")[0].rstrip("."), 95)])
        res = self.resist()
        low_ones = [f"{tr(k)} {v}%" for k, v in res.items() if v < 75]
        if self.log.maps and low_ones and self.lists["equipped"]:
            out.append(["risk", tr("In maps the goal is 75%: {x}.", x=", ".join(low_ones))])
        for b in bosses:
            if any(x["done"] and (x.get("boss") == b["name"] or b["name"] in x["how"]) for x in bonus):
                continue  # its reward is already ticked: it's dead
            out.append(["boss", b["name"] + (f" ({tr("optional")})" if b.get("optional") else "")])
            out += [["", x] for x in self.data["boss_tips"].get(b["name"], [n.shorten(b["how"], 95)])[:1 if short_texts else 2]]
            weak = [k for k, v in res.items() if tr(k).lower() in b["damage"].lower() and v < (75 if self.log.maps else 30) and (res[k] or self.log.max_act > 1)]
            if weak and self.lists["equipped"]:
                out.append(["risk", tr("Deals {x} damage.", x=", ".join(tr("{e} (you have {n}%)", e=tr(k).lower(), n=res[k]) for k in weak))])
        return out

    def without_tips(self):
        """A campaign act with no boss tips written yet."""
        return not self.log.maps and not any(b["act"] == self.log.act for b in self.data["bosses"])

    def reminder(self):
        """The small card that stays on top of the game: {"title", "town", "lines"}, or None if there is nothing to say."""
        if self.cfg["reminder"] == "never" or not self.log.zone:
            return None
        if not self.log.in_town():
            lines = self.zone_lines()
            return {"title": self.log.zone, "town": False, "lines": lines} if lines else None
        ha = self.view()["in_town"] if self.cfg["messages"]["town"] else []
        fit_count = 2 if self.cfg["short_texts"] else 3
        lines = [["todo", n.shorten(x[3], 110)] for x in ha[:fit_count]]
        if len(ha) > fit_count:
            lines.append(["", tr("{n} more to do: see Home", n=len(ha) - fit_count)])
        return {"title": tr("In town"), "town": True, "lines": lines} if lines else None

    def check_card(self):
        """Rebuilds the reminder when something changed. If its content is the same, it doesn't show up again."""
        if self.card_version != self.version:
            self.card_version, newcomer = self.version, self.reminder()
            if newcomer != self.card:
                if not (newcomer and self.card and newcomer["title"] == self.card["title"]):
                    self.hidden_card = False  # new zone: show it again
                self.card, self.card_since = newcomer, time.time()

    def equipped_items(self):
        return [n.parse_item(t) for t in self.lists["equipped"]]

    def bonus(self):
        return n.bonus(self.data, self.log, self.mine("bonus"))

    def resist(self):
        return n.resistances(self.equipped_items(), self.bonus(), self.log.max_act, self.log.maps)

    def judge(self, t, eq=None, res=None):
        i = self.item(t)
        if i["material"]:
            return i, "KEEP", [self.usage(i["name"]) or tr("Material. Counted.")]
        eq = eq or self.equipped_items()
        return i, *self.where_to(*self.white(i, eq, *self.with_price(i, *n.judge(i, eq, self.log.level, res or self.resist(), self.at_level(), self.current_use()))))

    def judge_shop(self, t, eq=None, res=None):
        i = self.item(t)
        if i["material"]:
            return i, "MAYBE", [x for x in (self.usage(i["name"]), tr("I didn't count it in your materials: it isn't yours yet.")) if x]
        eq = eq or self.equipped_items()
        v, r = n.judge_shop(i, eq, self.log.level, res or self.resist(), self.at_level(), self.current_use())
        return i, *self.white(i, eq, v, r)

    def white(self, i, eq, v, r):
        """A white weapon with a better base isn't junk if there is something to improve it with. Same answer in shop, loot and stash."""
        if v not in (*n.JUNK, "DON'T BUY") or not self.white_fits(i, eq):
            return v, r
        outside = n.discard(i)[1]
        return "MAYBE", [x for x in r if x not in outside] + [tr("Right now it hits less than yours, but its base is better. It's a gamble: only worth it if your Orb of Transmutation gives it damage.")]

    def contest(self, res, *groups):
        """One winner per slot: of the items better than what is worn, only the best one says equip or buy."""
        fits_it, better, used_ones = ("EQUIP", "USE FOR NOW", "BUY"), {}, [n.parse_item(t)["slot"] for t in self.lists["equipped"]]
        value_of = lambda x: (x[2] != "USE FOR NOW", n.points(x[1], res))
        for x in sorted((x for g in groups for x in g if x[2] in fits_it), key=value_of, reverse=True):
            stays = better.setdefault(x[1]["slot"], [])
            if x[0] not in [m[0] for m in stays] and len(stays) < max(1, n.SLOT_COUNTS.get(x[1]["slot"], 1) - used_ones.count(x[1]["slot"])):  # two rings still missing: both are useful
                stays.append(list(x))
        for x in (x for g in groups for x in g if x[2] in fits_it):
            if x[0] not in [m[0] for m in better[x[1]["slot"]]]:
                m = better[x[1]["slot"]][0]
                if x[1]["rarity"] == "Normal" and x[2] != "BUY":  # white and already beaten: not worth a stash slot
                    x[2:] = [*n.discard(x[1])]
                    x[3] = [tr("Better than yours, but {x} is even better.", x=m[1]["name"])] + x[3]
                    continue
                x[2:] = "MAYBE" if x[2] == "BUY" else "KEEP", [tr("You already have a better one waiting, of the type the build wants: {x}.", x=m[1]["name"]) if x[2] == "USE FOR NOW" != m[2] else
                                                                      tr("Better than yours, but {x} is even better.", x=m[1]["name"])] + x[3]

    def judged(self, eq=None, res=None):
        """Loot, stash and shop, newest to oldest: [[text, item, verdict, reasons]]."""
        eq, res = eq or self.equipped_items(), res or self.resist()
        loot = [[t, *self.judge(t, eq, res)] for t in reversed(self.lists["loot"])]
        stash = [list(x) for x in self.view_stash()]
        shop = [[t, *self.judge_shop(t, eq, res)] for t in reversed(self.lists["shop"])]
        self.contest(res, loot, stash)
        # what the player owns counts against the shop, but the shop doesn't affect what they own
        self.contest(res, [list(x) for x in loot + stash], shop)
        return loot, stash, shop

    def other_ring(self):
        """The ring that stayed when one was replaced: if the player took off that one in the game, they can swap them."""
        rings = [t for t in self.lists["equipped"] if n.parse_item(t)["slot"] == "Ring"]
        return rings[0] if self.taken_off and n.parse_item(self.taken_off)["slot"] == "Ring" and len(rings) == 2 else ""

    def white_fits(self, i, eq):
        """A white weapon with a better base than the current one, when there is something to improve it with."""
        def dps(x):  # on a blue item the base is in the middle of the name
            b = self.bases.get(max((b for b in self.bases if b in (x["base"] or x["name"])), key=len, default=""), [])
            return (b[1] + b[2]) * b[3] if len(b) >= 4 else 0
        my = next((e for e in eq if e["slot"] == "Weapon" and e["char_class"] == i["char_class"]), None)
        return bool(my and i["rarity"] == "Normal" and i["level"] <= self.log.level and not i["missing_attribute"] and dps(i) > dps(my) > 0
                    and self.has_transmutation())

    def has_transmutation(self):
        return any(m["name"] == "Orb of Transmutation" for m in n.count_materials(self.lists["materials"]))

    # -- prices
    def price(self, i):
        """What other players ask, in Exalted; None if there is no price. Only uniques and materials have a fixed price."""
        if not self.cfg["prices"] or i["rarity"] != "Unique" and not i["material"] or i["unidentified"]:
            return None
        return self.price_table().get(i["name"])

    def prices_stale(self):
        return bool(self.prices) and time.time() - self.prices.get("fetched_at", 0) > PRICES_MAX_AGE

    def price_table(self):
        return {} if self.prices_stale() else self.prices.get("items", {})

    def coins(self, x):
        if x >= self.prices["divine"]:
            return f"{x / self.prices['divine']:.1f} Divine Orb"
        return f"{max(x, .1):.1f} Exalted Orb" if x < 1 else f"{x:.0f} Exalted Orb"

    def with_price(self, i, v, r):
        """Gives the price of uniques, whatever the verdict, and replaces "check the price" with it."""
        x, sentence = self.price(i), n.unique_item()
        if x is None or i["rarity"] != "Unique":
            return v, r
        if sentence not in r:
            return v, r + ([tr("Other players ask around {x} for the same one.", x=self.coins(x))] if x > 1 else [])
        r = [y for y in r if y != sentence]
        if x <= 1:  # it's the minimum price: many for sale and hardly anyone buys them
            return "MAYBE", r + [tr("A unique worth little: other players ask about {x}. If you need the space, you can get rid of it.", x=self.coins(x))]
        if i["corrupted_item"]:
            r = r + [tr("It's corrupted: its mods change the price a lot.")]
        return v, r + [tr("A unique you can sell to other players: they ask about {x}.", x=self.coins(x))]

    def where_to(self, v, r):
        """For beginners: where to do what the verdict says."""
        wear = tr("To equip it: open your inventory (I key, unless you changed it), click it and then its slot.")
        where = {"SELL": tr("Sell it to any vendor in town."), "DISENCHANT": tr("In town, talk to a vendor and choose Disenchant."),
                "SALVAGE": tr("In town, take it to the Salvage Bench.") + " " + tr("Don't have it yet? Keep the item until you return the tools to Renly."),
                "EQUIP": wear, "USE FOR NOW": wear}
        return v, r + ([where[v]] if self.cfg["explain"] and v in where else [])

    def trade(self, i):
        """The search that shows this item's price: the item itself if unique, or items with similar mods."""
        if i["unidentified"] or i["material"] or i["rarity"] == "Unique" and not i["base"] or i["rarity"] == "Normal" and not n.top_tier(i):
            return ""
        return self.trade_url({"type": i["base"], "name": i["name"]} if i["rarity"] == "Unique" else n.similar(i, n.trade_filters(i, self.trade_table)))

    def trade_url(self, q):
        """Address of the search on the official site. It only opens in the browser, on the player's click: GGG doesn't accept requests from programs."""
        if not q:
            return ""
        q = {"status": {"option": "available"}, **q}  # only what can be bought right now
        league = self.prices.get("league") or "Standard"
        return f"https://www.pathofexile.com/trade2/search/poe2/{quote(league)}?q=" + quote(json.dumps({"query": q, "sort": {"price": "asc"}}))

    def fetch_prices(self):
        def runs():
            try:
                new_items, failed = network.fetch_prices(self.cfg["league"]), 0
                self.price_failures = 0
            except Exception:  # no internet, or the format changed: keep the ones we have
                if not self.price_failures:  # offline must not fill errors.log
                    log_error()
                self.price_failures += 1
                new_items, failed = None, time.time()
            with self.lock:
                self.prices, self.prices_failed_at, self.fetching_prices = new_items or self.prices, failed, False
                self.recheck_stash()
            self.changed()
        self.fetching_prices = True
        threading.Thread(target=runs, daemon=True).start()

    # -- pictures
    def picture(self, i):
        """Name of an item's picture. On a blue item the base is in the middle of the name: "Runner's Padded Leggings of the Flatworm"."""
        return next((x for x in (i["name"], i["base"]) if x in network.PATHS), None) or self.picture_in(i["base"] or i["name"])

    def picture_in(self, sentence):
        """The longest item or skill name found in a sentence, or ""."""
        p = re.findall(r"[\w'’()-]+", sentence)
        for size_of in range(min(6, len(p)), 0, -1):
            for k in range(len(p) - size_of + 1):
                x = " ".join(p[k:k + size_of])
                if (found := next((y for y in ("skill:" + x, x) if y in network.PATHS), None)) and (size_of > 1 or len(x) > 5):
                    return found
        return ""

    def view_stash(self):
        eq, res, usage = self.equipped_items(), self.resist(), self.current_use()
        self.at_level()
        return [(t, i := self.item(t), *self.where_to(*self.white(i, eq, *self.with_price(i, *n.judge_stash(i, eq, self.log.level, res, self.build, usage))))) for t in self.lists["stash"]]

    def recheck_stash(self, notify=True):
        """Says when a stored item becomes useful, or stops making sense."""
        now = {t: (v, i, r) for t, i, v, r in self.view_stash()}
        for t, (v, i, r) in now.items():
            if notify and v not in n.KEEPABLE and self.stash_before.get(t, v) != v:
                self.notify(f"Stash: {tr(v)}  ·  {i["name"]}", r[:1], COLORS[v], 8, "stash")
        self.stash_before = {t: x[0] for t, x in now.items()}

    def skill_bar(self):
        """Skill on each key, for the current level."""
        out = []
        keys_used = {b[0]: b[1] for b in self.data["skill_bar"]}
        for s in next((f["skills"] for f in self.phases() if f["current"]), []):
            if "note_text" not in s:  # the ones on their way out stay where the player has them
                out.append({"skill": s["name"], "key_name": self.sk["skill_bar"].get(s["name"], keys_used.get(s["name"], "no key")), "owned": bool(self.sk["owned"].get(s["name"])), "can": s["can"]})
        return out

    def asks(self, skill, gem):
        """Attributes this skill's gem asks for at this level: {"Str": 41}."""
        return n.gem_needs(self.gems[1].get(skill), self.data["gem_levels"][min(max(gem, 1), 20) - 1])

    def needs(self, skill):
        """Everything still needed to create a skill, with the Spirit and attributes that fall short."""
        g, spirit = self.gem(skill)[0], self.gems[1].get(skill, {}).get("spirit")
        sentences = [tr("{s}: you need a level {n} Uncut {kind} Gem.", s=skill, kind="Spirit" if self.kind(skill) == "spirit" else "Skill", n=g)]
        if attr := tr(" and ").join(f"{v} {a}" for a, v in self.asks(skill, g).items()):
            sentences.append(tr("Needs {attr}.", attr=attr))
        if self.cfg["explain"]:
            sentences.append(tr("Right-click it to create the skill."))
        if spirit:
            sentences.append(tr("Uses {n} Spirit: check you have it free.", n=spirit))
        sentences += [tr("You only have {n} {a}.", n=self.sk["attr"][x["a"]], a=x["a"]) for x in self.missing_attr(skill, g)]
        return " ".join(sentences)

    def missing_attr(self, skill, gem):
        """What is missing to use the gem; empty if it's enough or the player never gave the attribute."""
        attr = self.sk["attr"]
        return [{"a": a, "missing": v - attr[a], "t": tr("{skill}: the level {gem} gem needs {v} {a} and you have {you_have}.", skill=skill, gem=gem, v=v, a=a, you_have=attr[a])}
                for a, v in self.asks(skill, gem).items() if a in attr and attr[a] < v]

    # Skill rules. They all come from the build file: none of them knows a skill by name.
    def on_the_way_out(self):
        """Skills and "skill|support" the build has dropped or drops within a few levels. Nothing is spent on them."""
        limit = min(self.log.level + n.MARGIN, 100)
        return {k for k, until in n.last_ones(self.build["phases"]).items() if until < limit}

    def in_build(self):
        """The current phase's skills that stay, with the supports that stay."""
        leave = self.on_the_way_out()
        return [{**s, "supports": [x for x in s["supports"] if s["name"] + "|" + x not in leave]}
                for f in self.phases() if f["current"] for s in f["skills"] if s["name"] not in leave and "note_text" not in s]

    def kind(self, skill):
        return self.gems[1].get(skill, {}).get("kind", "skill")

    def creatable(self, skill):
        """False for those that come from the ascendancy, an item or the weapon: no gem creates them."""
        return skill not in self.gems[1] or self.gems[1][skill]["level"] > 0

    def to_level(self):
        """Where gems are worth putting, in order: the build advice's order or, without it, the ones that last longest first."""
        phase, until = [s["name"] for s in self.in_build()], n.last_ones(self.build["phases"])
        if self.data["level_up_order"]:
            return [x for x in self.data["level_up_order"] if x in phase]
        fits_it = [x for x in phase if self.kind(x) == "skill" and self.creatable(x) and "warcry" not in self.gems[1].get(x, {}).get("tags", [])]
        return sorted(fits_it, key=lambda x: -until[x])[:5]

    def coming_up(self):
        """Skills that join the build a few levels from now and could already be created: [(skill, level it joins at)]."""
        lvl, has = self.log.level, {s["name"] for f in self.phases() if f["current"] for s in f["skills"] if "note_text" not in s}
        out = {}
        for f in self.phases():
            if lvl < f["start"] <= lvl + n.MARGIN:
                for s in f["skills"]:
                    if s["name"] not in has and s["can"] and self.creatable(s["name"]) \
                            and not self.sk["owned"].get(s["name"]) and s["name"] not in self.on_the_way_out():
                        out.setdefault(s["name"], f["start"])
        return list(out.items())

    def reserve(self):
        """(gem saved for each new skill, gems left over of each kind). New skills choose first, and take the lowest that will do."""
        maximum, level_up_order = sum(x <= self.log.level for x in self.data["gem_levels"]), self.to_level()
        uncut = {"skill": [], "spirit": []}
        for m in n.count_materials(self.lists["materials"]):
            if (x := re.match(r"Uncut (Skill|Spirit) Gem \(Level (\d+)\)", m["name"])) and int(x[2]) <= maximum:
                uncut[x[1].lower()] += [int(x[2])] * m["total"]
        new_ones = [s["name"] for s in self.in_build() if s["can"] and not self.sk["owned"].get(s["name"]) and self.creatable(s["name"])]
        reserved = {}
        for s in sorted(new_ones, key=lambda x: x not in level_up_order) + [x for x, _ in self.coming_up()]:
            if fits_it := sorted(x for x in uncut[self.kind(s)] if x >= self.gem(s)[0]):
                reserved[s] = fits_it[0]
                uncut[self.kind(s)].remove(fits_it[0])
        return reserved, uncut

    def skill_tasks(self):
        """(what the player can do right now with what they have, what is waiting for an attribute).

        Only what the counted materials allow goes in. self.como says what changes once it is done."""
        owned, attr = self.sk["owned"], self.sk["attr"]
        if not self.build["phases"]:  # no build yet: nothing to tick
            self.how = {}
            return [], []
        cost = lambda x: self.gems[1].get(x, {}).get("spirit")
        self.how = {}
        if not any(owned.values()):
            return [tr("In the Skills tab, mark the skills and supports you already have.")], []
        todo, waiting = [], []

        def task(sentences, spends=(), owned=(), gem=()):
            todo.append(" ".join(sentences))
            self.how[todo[-1]] = {"spends": list(spends), "owned": dict(owned), "gem": dict(gem)}
        phase = [s for s in self.in_build() if s["can"]]
        reserved, uncut = self.reserve()
        order_of, kind_name = self.data["skill_order"], {"skill": "Skill", "spirit": "Spirit"}
        sources = [b for b in self.bonus() if "Spirit" in b["gives"]]
        has_spirit = any(b["done"] for b in sources) or any(i["stats"].get("spirit") or i["runes"].get("spirit") or i["char_class"] == "Sceptres" for i in self.equipped_items())
        for s in sorted((s["name"] for s in phase if s["name"] in reserved), key=lambda s: order_of.index(s) if s in order_of else -1):
            x, kind = reserved[s], kind_name[self.kind(s)]
            if missing := self.missing_attr(s, x):
                missing[0]["t"] += " " + tr("Save the level {n} Uncut for it.", n=x)
                waiting += missing
                continue
            if kind == "Spirit" and not has_spirit and sources:
                todo.append(tr("Keep the level {n} Uncut Spirit Gem for {s}: I don't see you having any Spirit yet. The first comes from {z}: {x}. If you've done it, mark it in the Bonuses tab.", n=x, s=s, z=sources[0]["zone"], x=sources[0]["how"]))
                continue
            sentences = [tr("Create {s} with your level {n} Uncut {kind} Gem.", s=s, kind=kind, n=x)]
            if kind == "Spirit":
                sentences.append(tr("Needs {n} free Spirit.", n=cost(s)) if cost(s) else tr("Needs free Spirit."))
            task(sentences, [f"Uncut {kind} Gem (Level {x})"], {s: True}, {s: x})
        spirit = [s["name"] for s in phase if self.kind(s["name"]) == "spirit" and self.creatable(s["name"])]
        for s in [s["name"] for s in phase if owned.get(s["name"])]:
            waiting += self.missing_attr(s, self.sk["gem"].get(s) or self.gem(s)[0])
        for s in self.to_level() + spirit:
            g, kind = self.sk["gem"].get(s, 0), self.kind(s)
            goes_up = sorted(x for x in uncut[kind] if x > g) if owned.get(s) and g and not self.missing_attr(s, g) else []
            if can := [x for x in goes_up if not self.missing_attr(s, x)]:
                uncut[kind].remove(can[-1])  # each gem is good for one skill only
                task([tr("Level {s} from {a} to {b} with your level {b} Uncut {kind} Gem.", s=s, a=g, b=can[-1], kind=kind_name[kind])],
                       [f"Uncut {kind_name[kind]} Gem (Level {can[-1]})"], gem={s: can[-1]})
            elif goes_up:
                waiting += self.missing_attr(s, goes_up[0])
        todo += [tr("Keep the level {n} Uncut {kind} Gem for {s}, which joins the build at level {x}.", kind=kind_name[self.kind(s)], n=reserved[s], s=s, x=x)
                  for s, x in self.coming_up() if s in reserved]
        self.support_tasks(phase, task, waiting)
        if not self.lists["materials"]:
            todo.append(tr("Count your materials: copy each orb, rune and gem in the game and I'll tell you what you can create and level."))
        count_of = [x["a"] for x in waiting]  # first the attribute that blocks the most things: it's the one the tree advice points to
        return todo, sorted(waiting, key=lambda x: -count_of.count(x["a"]))

    ORBS = {3: "Lesser Jeweller's Orb", 4: "Greater Jeweller's Orb", 5: "Perfect Jeweller's Orb"}

    def support_tasks(self, phase, task, waiting):
        owned, attr, uses = self.sk["owned"], self.sk["attr"], self.used_attrs()
        cost = lambda x: self.gems[1].get(x, {}).get("spirit")
        mats = {m["name"]: m["total"] for m in n.count_materials(self.lists["materials"])}
        needs = {s["name"]: s["supports"] for f in self.phases() if f["current"] for s in f["skills"] if "note_text" not in s}
        placed_list = {s["name"]: [k.split("|")[1] for k, v in owned.items() if v and k.startswith(s["name"] + "|")] for s in phase}
        places_free = {s: max(2, len(x)) for s, x in placed_list.items()}  # a new gem has 2; more than that only if already in use
        missing_ones = [(x, s["name"]) for s in phase if owned.get(s["name"]) for x in s["supports"] if not owned.get(s["name"] + "|" + x)]
        changed = set()
        goes_up = self.to_level()  # the main skill first
        order_of = lambda s: goes_up.index(s) if s in goes_up else 99
        # an Uncut Support isn't spent on a lesser skill while the list above says to create a better one
        limit = min((order_of(s) for c in self.how.values() for s in c["owned"]), default=99)
        for x, s in sorted(missing_ones, key=lambda p: (order_of(p[1]), self.support(p[0])[1] or 99)):
            a, level = self.support(x)
            # a skill that no longer asks for this support can give it up
            start = next((k.split("|")[0] for k, v in owned.items() if v and k not in changed and k.endswith("|" + x) and x not in needs.get(k.split("|")[0], [])), None)
            gem = next((g for g in (f"Uncut Support Gem (Level {i})" for i in range(level, 21)) if mats.get(g)), None) if level else x if mats.get(x) else None
            if not start and (not gem or level and order_of(s) > limit):
                continue
            spends, changes, sentences = [] if start else [gem], {f"{s}|{x}": True}, []
            if len(placed_list[s]) >= places_free[s]:
                old_item = next((y for y in placed_list[s] if y not in needs.get(s, [])), None)
                orb = self.ORBS.get(places_free[s] + 1)
                if old_item:
                    sentences, changes[f"{s}|{old_item}"] = [tr("Take out {y} to make room.", y=old_item)], False
                elif mats.get(orb):
                    spends.append(orb)
                    sentences = [tr("Open the socket first with your {y}.", y=orb)]
                else:
                    continue
            frees = self.support(old_item)[0] if len(changes) > 1 else ""
            count_of = uses.get(a, 0) + 5 * (1 - (frees == a) - bool(start))  # moving a support to another skill doesn't change the total
            if a in attr and count_of > attr[a] and not start:
                waiting.append({"a": a, "missing": count_of - attr[a], "t": tr("{x} on {s}: your supports would then need {v} {a} and you have {you_have}.", x=x, s=s, v=count_of, a=a, you_have=attr[a])})
                continue
            if frees:
                uses[frees] -= 5
            if a and not start:
                uses[a] += 5  # requirements add up: the next support already counts this one
            for g in spends:
                mats[g] -= 1
            if len(placed_list[s]) >= places_free[s] and len(changes) == 1:
                places_free[s] += 1
            placed_list[s] = [y for y in placed_list[s] if changes.get(f"{s}|{y}", True)] + [x]
            if start:
                changed.add(f"{start}|{x}")
                changes[f"{start}|{x}"] = False
                sentences.insert(0, tr("Move {x} from {start} to {s}.", x=x, start=start, s=s))
            else:
                sentences.insert(0, tr("Put {x} in {s} with your level {n} Uncut Support Gem.", x=x, s=s, n=re.search(r"\d+", gem)[0]) if level else tr("Put {x} in {s}. You already have it.", x=x, s=s))
            if cost(x):
                sentences.append(tr("Costs {n} more Spirit.", n=cost(x)))
            task(sentences, spends, changes)

    def extra_level(self, skill):
        """+N that gear gives this skill, such as "all Melee Skills"; the game adds it to the gem's level."""
        tags = set(self.gems[1].get(skill, {}).get("tags", []))
        return sum(int(x) for t in self.lists["equipped"] for x, y in re.findall(r"^\+(\d+)(?:\(.*?\))? to Level of all ((?:\w+ )*)Skills", t, re.M)
                   if set(y.lower().split()) <= tags)

    def used_attrs(self):
        """Each support in place asks for +5 of its attribute, and the requirements add up."""
        uses = {"Str": 0, "Dex": 0, "Int": 0}
        for k, v in self.sk["owned"].items():
            if v and "|" in k and (a := self.support(k.split("|")[1])[0]):
                uses[a] += 5
        return uses

    def passive_tree(self, waiting=None):
        """The next Attribute node goes to the attribute that is blocking a skill."""
        self.at_level()
        proof = self.mine("weapon_sets")  # once a character has shown it uses the two weapon sets, it is remembered
        tree = n.passive_tree(self.build, self.log, self.mine("passives"), steps=self.steps, weapon_sets=bool(proof))
        if tree["weapon_sets"] and not proof:
            proof["yes"] = True
            self.save_cfg()
        waiting = self.skill_tasks()[1] if waiting is None else waiting
        if waiting:
            a = n.ATTRS[waiting[0]["a"]]
            p = next((p for p in tree["next_ones"] if p["name"].startswith("Attribute")), None)
            for q in (p, next((q for q in tree["steps"] if p and q["id"] == p["id"]), None)):
                if q:
                    q["name"] = tr("Attribute (choose {x})", x=a)
        return tree

    def attribute_nodes(self):
        """Attribute nodes taken. The log doesn't say which attribute was chosen on each."""
        return sum(x == "Attribute" for x in self.log.passives.values())

    def build_attrs(self):
        """The attributes this build lives on: the ones its skills ask for most. Empty if unknown."""
        count_of = {"Str": 0, "Dex": 0, "Int": 0}
        for s in self.in_build():
            for a, v in self.asks(s["name"], 10).items():
                count_of[a] = count_of.get(a, 0) + v
        return {a for a, v in count_of.items() if v and v >= max(count_of.values()) / 3}

    def current_use(self):
        """What the player's skills use up, so a gear swap doesn't turn them off."""
        my_list = [k for k, v in self.sk["owned"].items() if v and "|" not in k]
        asks = self.used_attrs()
        for s in my_list:
            if s in self.sk["gem"]:
                for a, v in self.asks(s, self.sk["gem"][s]).items():
                    asks[a] = max(asks[a], v)
        return {"attr": self.sk["attr"], "asks": asks, "uses": self.build_attrs(), "maps": self.log.maps, "dangers": self.cfg["dangers"], "keep_classes": self.data.get("weapon_maps", ()) if self.log.maps else (), "spirit": [s for s in my_list if self.gems[1].get(s, {}).get("spirit")]}

    def item(self, t):
        """Reads the item and checks "(unmet)" again with the current attributes."""
        i, attr = n.parse_item(t), self.sk["attr"]
        i["missing_attribute"] = [x for x in i["missing_attribute"] if (p := x.split())[-1] not in attr or attr[p[-1]] < int(p[0])]
        return i

    # -- capture
    def save_undo_state(self, name, restore=None):
        """name = what Undo will say; restore = what else it has to put back besides the lists."""
        self.undo = {k: list(v) for k, v in self.lists.items()}
        self.undo_name, self.undo_extra = name, restore

    def ticks(self, target):
        """For Undo: puts this dictionary of ticks back the way it is now."""
        before = dict(target)

        def restore():
            target.clear()
            target.update(before)
            self.save_cfg()
        return restore

    def receive(self, text):
        text = text.replace("\r\n", "\n").strip()
        with self.lock:
            if not n.is_item(text) and "--------" in text:
                self.notify(tr("You copied an item in another language"), [tr("I can only read items and zones in English. Change it in the game options, under Language.")], "#c96a5a", 6)
                return
            if not n.is_item(text):
                self.notify(tr("Nothing copied"), [tr("Put the mouse over an item.")], "#c96a5a", 2)
                return
            i, mode = n.parse_item(text), self.cfg["mode"]
            if mode == "shop":
                if text not in self.lists["shop"]:
                    self.save_undo_state(i["name"])
                    self.lists["shop"].append(text)
                v, r = next(x[2:] for x in self.judged()[2] if x[0] == text)
                self.notify(f"{tr(v)}  ·  {i["name"]}", r, COLORS[v], 6)
            elif i["material"]:
                mode = "materials"
                self.save_undo_state(i["name"])
                self.lists["materials"].append(text)
                tot = next(r for r in n.count_materials(self.lists["materials"]) if r["name"] == i["name"])
                worth = self.cfg["prices"] and self.log.maps and self.price_table().get(i["name"])
                self.notify(f"{i["name"]}  ×{tot['total']}", [x for x in (worth and tr("Worth about {x}", x=self.coins(worth)), self.usage(i["name"]), tot["clicks"] > 1 and (tr('If you had already copied it, click "Only the last" in Materials.') if tot["clicks"] < tot["total"] else
                                                                                       tr('If you had already copied it, click "Remove one click" in Materials.'))) if x], COLORS["KEEP"], 4)
            elif mode == "equipped":
                if not i["slot"]:
                    self.notify(i["name"], [tr("This can't be equipped. Change mode.")], "#c96a5a")
                    return
                self.save_undo_state(i["name"])
                taken_off = self.put_on(text)
                key_of = lambda t: [n.parse_item(t)[k] for k in ("name", "base", "slot")]
                v = self.tidy_away(taken_off if taken_off and key_of(taken_off) != key_of(text) else "")  # same name means same item, improved
                for k in ("loot", "stash", "shop"):  # no longer waiting: it's being worn
                    if text in self.lists[k]:
                        self.lists[k].remove(text)
                        self.save_list(k)
                self.recheck_stash()
                if i["slot"] == "Shield" and taken_off and n.parse_item(taken_off)["slot"] == "Weapon":
                    self.notify(f"{tr(i['slot'])}: {i["name"]}", [tr("I took off {x}, which needs both hands. If the shield belongs to your other weapon set, click Undo.", x=n.parse_item(taken_off)["name"])], "#e0776a", 6)
                elif v and n.points(n.parse_item(taken_off), self.resist()) > n.points(i, self.resist()) * 1.05 + 2:
                    self.notify(f"{tr(i['slot'])}: {i["name"]}", [tr("I recorded it as worn, but {x} was better. If you didn't put it on, click Undo.", x=n.parse_item(taken_off)["name"])], "#e0776a", 6)
                else:
                    self.notify(f"{tr(i['slot'])}: {i["name"]}", [tr("Replaces {x}", x=n.parse_item(taken_off)["name"]) + (f": {tr(v)}" if v else "")] if taken_off else [tr("Recorded")], COLORS["EQUIP"], 2.5)
            else:
                _, v, r = self.judge(text)
                if text not in self.lists["loot"] + self.lists["equipped"]:
                    self.save_undo_state(i["name"])
                    self.lists["loot"].append(text)
                v, r = next((x[2:] for x in self.judged()[0] if x[0] == text), (v, r))  # an even better one may be waiting
                pricey = self.price(i) and self.price(i) >= self.prices.get("divine", 1e9)
                self.notify(tr("WORTH A LOT: {x}", x=i["name"]) if pricey else f"{tr(v)}  ·  {i["name"]}", r, "#ffd75e" if pricey else COLORS[v], 6)
            self.save_list(mode)
            self.changed()

    def switch_mode(self, mode):
        self.cfg["mode"] = mode
        self.save_cfg()
        self.changed()
        self.notify(tr(MODE_NAMES[mode]), [], "#e6c36a", 2)

    # -- window actions
    def action(self, d):
        a = d.get("a")
        with self.lock:
            if a == "mode" and d.get("v") in MODES:
                self.switch_mode(d["v"])
            elif a == "clear_materials":
                self.save_undo_state(tr("clear materials"))
                n.previous_copy(F["materials"])
                self.lists["materials"] = []
                self.save_list("materials")
            elif a == "prices" and not self.fetching_prices:
                self.fetch_prices()
            elif a == "league" and d.get("v") in self.prices.get("leagues", []) and not self.fetching_prices:
                self.cfg["league"] = d["v"]
                self.save_cfg()
                self.fetch_prices()
            elif a == "cfg":
                if d.get("k") in ("pickup", "switch", "hide_key") and d.get("v") in KEYS and (d["k"], d["v"]) != ("pickup", "Mouse 3"):
                    for other in {"pickup", "switch", "hide_key"} - {d["k"]}:
                        if d["v"] and self.cfg[other] == d["v"]:
                            self.cfg[other] = ""
                    self.cfg[d["k"]] = d["v"]
                elif d.get("k") in ("active", "update", "prices", "pictures", "explain", "only_now", "short_texts"):
                    self.cfg[d["k"]] = bool(d.get("v"))
                elif d.get("k") == "bosses" and d.get("v") in BOSSES or d.get("k") == "duration" and d.get("v") in DURATION \
                        or d.get("k") == "reminder" and d.get("v") in REMINDER or d.get("k") == "place" and d.get("v") in PLACES:
                    self.cfg[d["k"]] = d["v"]
                self.save_cfg()
            elif a == "dangers" and isinstance(d.get("v"), str):
                self.cfg["dangers"] = d["v"][:400]
                self.save_cfg()
            elif a == "show_reminder":
                self.demo_until = time.time() + 12
            elif a == "help_level" and d.get("v") in HELP_LEVELS:
                if d["v"] != self.cfg["help_level"]:  # clicking the level already chosen must not reset the options
                    self.cfg.update({**HELP_LEVELS[d["v"]], "messages": dict(HELP_LEVELS[d["v"]]["messages"]), "help_level": d["v"]})
                self.save_cfg()
            elif a == "message" and d.get("k") in MESSAGE_KINDS:
                self.cfg["messages"][d["k"]] = bool(d.get("v"))
                self.save_cfg()
            elif a == "act_bonus" and d.get("act") in {b["act"] for b in self.data["bonus"]}:
                self.save_undo_state(tr("ticked bonuses"), self.ticks(self.mine("bonus")))
                self.mine("bonus").update({b["id"]: True for b in self.data["bonus"] if b["act"] == d["act"]})
                self.save_cfg()
            elif a == "character" and d.get("v") in self.log.other_ones:
                # shortcut: holds until the app reopens; then it's again whoever levelled up last
                self.log._switch(d["v"])
                self.sync_character()
                self.swapped_char()
            elif a == "language" and d.get("v") in self.languages():
                self.cfg["language"] = d["v"]
                self.load_language()
                self.save_cfg()
            elif a == "build" and d.get("v") in [f.name for f in self.list_builds()]:
                self.cfg["build"] = d["v"]
                self.load_build()
                self.save_cfg()
            elif a == "guide":
                link = str(d.get("v") or "").strip()
                link = n.link_of(link if "://" in link else "https://" + link)
                site = next((v for k, v in SITES.items() if (h := urlsplit(link).hostname or "") == k or h.endswith("." + k)), None)
                if not site:
                    return False
                self.watching = {"since": time.time(), "site": site}
                webbrowser.open(link)
            elif a == "not_searching":
                self.watching = None
            elif a == "update" and not self.updating:
                self.updating = True
                threading.Thread(target=self.update, args=(True,), daemon=True).start()
            elif a == "open_folder":
                os.startfile(DATA_DIR)
            elif a == "bonus" and d.get("id") in {b["id"] for b in self.data["bonus"]}:
                self.save_undo_state(tr("ticked bonuses"), self.ticks(self.mine("bonus")))
                self.mine("bonus")[d["id"]] = bool(d.get("v"))
                self.save_cfg()
            elif a == "passive" and d.get("id") in {p["id"] for p in self.build["steps"]}:
                self.mine("passives")[d["id"]] = bool(d.get("v"))
                self.save_cfg()
            elif a == "passives_up_to" and d.get("id") in (ids := [p["id"] for p in self.passive_tree()["steps"] if not p["asc"]]):
                self.save_undo_state(tr("tree steps"), self.ticks(self.mine("passives")))
                self.mine("passives").update(dict.fromkeys(ids[:ids.index(d["id"]) + 1], True))
                self.save_cfg()
            elif a == "undo" and self.undo:
                self.lists, self.undo = self.undo, None
                if self.undo_extra:
                    self.undo_extra()
                for k in F:
                    self.save_list(k)
            elif a == "remove" and d.get("item_list") in F and d.get("t") in self.lists[d["item_list"]]:
                self.save_undo_state(tr("delete {x}", x=n.parse_item(d["t"])["name"]))
                self.lists[d["item_list"]].remove(d["t"])
                self.save_list(d["item_list"])
            elif a == "handled" and d.get("v") in n.JUNK:  # already broken down or sold in town
                self.save_undo_state(tr("sorted out"))
                loot, stash, _ = self.judged()  # the verdicts the window shows, not a second opinion
                for k, rows in (("loot", loot), ("stash", stash)):
                    outside = {x[0] for x in rows if x[2] == d["v"]}
                    self.lists[k] = [t for t in self.lists[k] if t not in outside]
                    self.save_list(k)
            elif a == "only_last" and (equal_ones := [t for t in self.lists["materials"] if n.parse_item(t)["name"] == d.get("name")]):
                self.save_undo_state(tr("only the last {x}", x=d["name"]))
                self.lists["materials"] = [t for t in self.lists["materials"] if n.parse_item(t)["name"] != d["name"]] + equal_ones[-1:]
                self.save_list("materials")
            elif a == "remove_material":
                target = next((t for t in reversed(self.lists["materials"]) if n.parse_item(t)["name"] == d.get("name")), None)
                if target:
                    self.save_undo_state(tr("remove one click of {x}", x=d["name"]))
                    last = len(self.lists["materials"]) - 1 - self.lists["materials"][::-1].index(target)
                    del self.lists["materials"][last]
                    self.save_list("materials")
            elif a == "use_one" and any(n.parse_item(t)["name"] == d.get("name") for t in self.lists["materials"]):
                self.save_undo_state(tr("use {x}", x=d["name"]))
                self.lists["materials"] = n.spend(self.lists["materials"], d["name"])
                self.save_list("materials")
            elif a == "stash" and d.get("t") in self.lists["loot"]:
                self.save_undo_state(tr("stash {x}", x=n.parse_item(d["t"])["name"]))
                self.to_stash([d["t"]])
            elif a == "stash_all":
                self.save_undo_state(tr("stash items"))
                self.to_stash([t for t in self.lists["loot"] if self.judge(t)[1] in n.KEEPABLE])
            elif a == "skill_bar" and d.get("skill") in {b[0] for b in self.data["skill_bar"]} and d.get("v") in self.data["game_keys"]:
                before = next((b["key_name"] for b in self.skill_bar() if b["skill"] == d["skill"]), None)
                for b in self.skill_bar():  # two skills don't fit on one key: they swap
                    if before and b["key_name"] == d["v"] and d["v"] != "no key":
                        self.sk["skill_bar"][b["skill"]] = before
                self.sk["skill_bar"][d["skill"]] = d["v"]
                self.save_skills()
            elif a == "owned" and isinstance(d.get("k"), str) and len(d["k"]) < 100:
                self.sk["owned"][d["k"]] = bool(d.get("v"))
                self.save_skills()
            elif a == "gem" and d.get("skill") in {b[0] for b in self.data["skill_bar"]} and str(d.get("v")).isdigit():
                self.sk["gem"][d["skill"]] = min(int(d["v"]), 20)
                self.save_skills()
            elif a == "done_it" and (done := (self.skill_tasks(), self.how.get(d.get("t")))[1]):
                before, sk = {k: {x: self.sk[k].get(x) for x in done[k]} for k in ("owned", "gem")}, self.sk

                def restore():  # only what "Done" changed, not what was ticked afterwards
                    for k, old_items in before.items():
                        for x, v in old_items.items():
                            sk[k].pop(x, None) if v is None else sk[k].update({x: v})
                    self.save_skills()
                self.save_undo_state(tr("did it"), restore)
                for x in done["spends"]:
                    self.lists["materials"] = n.spend(self.lists["materials"], x)
                self.sk["owned"].update(done["owned"])
                self.sk["gem"].update(done["gem"])
                self.save_list("materials")
                self.save_skills()
            elif a == "upgraded_it" and isinstance(d.get("t"), str):  # the player used what an upgrade asked for
                upgrade = next((m for m in self.view()["upgrades"] if m["slot"] + "|" + m["name"] == d["t"]), None)  # exactly what the window showed
                if not upgrade:
                    return False
                before, sk = self.sk["upgraded"], self.sk

                def restore():
                    sk["upgraded"] = before
                    self.save_skills()
                self.save_undo_state(tr("did it"), restore)
                for material, _ in upgrade["steps"]:
                    self.lists["materials"] = n.spend(self.lists["materials"], material)
                self.save_list("materials")
                # the recorded text doesn't change until the piece is copied again: without this the same upgrade stays on screen
                self.sk["upgraded"] = [t for t in before if t in self.lists["equipped"]] + \
                    [e["text"] for e in self.equipped_items() if e["slot"] == upgrade["slot"] and e["name"] == upgrade["name"]]
                self.save_skills()
            elif a == "attr" and d.get("k") in ("Str", "Dex", "Int") and str(d.get("v")).isdigit():
                self.sk["attr_nodes"] = self.attribute_nodes()
                if int(d["v"]):
                    self.sk["attr"][d["k"]] = min(int(d["v"]), 999)
                else:
                    self.sk["attr"].pop(d["k"], None)
                self.save_skills()
            elif a == "bought" and d.get("t") in self.lists["shop"]:
                self.save_undo_state(tr("buying {x}", x=n.parse_item(d["t"])["name"]))
                to_list = "materials" if n.parse_item(d["t"])["material"] else "loot"
                self.lists["shop"].remove(d["t"])
                if to_list == "materials" or d["t"] not in self.lists[to_list]:
                    self.lists[to_list].append(d["t"])
                self.save_list(to_list)
                self.save_list("shop")
            elif a == "wear" and d.get("source", "loot") in ("loot", "stash", "shop") and d.get("t") in self.lists[d.get("source", "loot")]:
                self.save_undo_state(tr("equip {x}", x=n.parse_item(d["t"])["name"]))
                for k in ("loot", "stash", "shop"):  # it can be in more than one
                    self.lists[k] = [t for t in self.lists[k] if t != d["t"]]
                self.tidy_away(self.put_on(d["t"]))
                for k in ("loot", "stash", "shop"):
                    self.save_list(k)
            elif a == "other_ring" and (other := self.other_ring()):
                self.save_undo_state(tr("ring swap"))
                back = self.taken_off
                self.lists["equipped"] = [back if t == other else t for t in self.lists["equipped"]]
                self.save_list("equipped")
                for k in ("loot", "stash"):
                    self.lists[k] = [t for t in self.lists[k] if t != back]
                    self.save_list(k)
                self.tidy_away(other)
            elif a == "seen":
                self.taken_off = ""
            elif a in ("clear_loot", "clear_shop"):
                self.save_undo_state(tr("clear loot") if a == "clear_loot" else tr("clear shop"))
                self.lists[a[6:]] = []
                self.save_list(a[6:])
            else:
                return False
            if a != "wear" and d.get("t") == self.taken_off:  # already dealt with
                self.taken_off = ""
            self.recheck_stash(a in ("wear", "attr"))
            self.summary()
            self.changed()
            return True

    def put_on(self, text):
        """Records the item as worn. Returns the piece that came off; a second one (a shield with a two-handed weapon) is sorted here."""
        before = self.lists["equipped"]
        self.lists["equipped"], taken_off = n.equip(before, text, self.resist(), self.build)
        self.save_list("equipped")  # first: an interruption duplicates, never loses
        extra = [t for t in before if t not in self.lists["equipped"] and t != taken_off]
        if not taken_off and extra:
            taken_off = extra.pop(0)
        for t in extra:
            self.tidy_away(t)
        return taken_off

    def tidy_away(self, taken_off):
        """The piece taken off goes to the stash if worth keeping, or to the loot with what to do with it. Returns the verdict."""
        self.taken_off = taken_off or ""
        if not taken_off:
            return ""
        v = self.judge(taken_off)[1]
        k = "loot" if v in n.JUNK else "stash"
        if taken_off not in self.lists[k]:
            self.lists[k].append(taken_off)
            self.save_list(k)
        return v if k == "loot" else next(x[2] for x in self.view_stash() if x[0] == taken_off)  # the same thing the window shows

    def to_stash(self, texts):
        self.lists["loot"] = [t for t in self.lists["loot"] if t not in texts]
        self.lists["stash"] += [t for t in texts if t not in self.lists["stash"]]
        self.save_list("stash")  # stash first: an interruption duplicates, never loses
        self.save_list("loot")

    # -- what the window shows
    def view(self):
        with self.lock:
            todo, waiting = self.skill_tasks()
            with_button = list(self.how)
            log, tree, bonuses, res, eq = self.log, self.passive_tree(waiting), self.bonus(), self.resist(), self.equipped_items()
            loot, stash, shop = [], [], []
            for target, (t, i, v, r) in [(target, x) for target, l in zip((loot, stash, shop), self.judged(eq, res)) for x in l]:
                versus, price = n.compare(i, eq, res, self.build), self.price(i)
                already_said = tr("Compared with {x}: {diff}.").split("{")[0]  # the table shows it better
                rings = [e for e in eq if versus and i["slot"] == "Ring" == e["slot"] and e["text"] != versus[0]["text"]]
                other = n.compare(i, [rings[0], rings[0]], res) if rings else None  # repeated: only compare with filled slots
                target.append({"t": t, "corrupted_item": i["corrupted_item"], "versus2": other and {"name": other[0]["name"], "rarity": other[0]["rarity"], "img": self.picture(other[0]), "lines": other[1],
                                                       "after": n.after(i, other[0], res, self.sk["attr"])}, "name": i["name"], "base": i["base"] or i["char_class"], "rarity": i["rarity"],
                             "slot": i["slot"], "v": v, "r": [x for x in r if not versus or not x.startswith(already_said)], "mods": i["mods"], "dps": i["dps"], "wear": bool(i["slot"]),
                             "img": self.picture(i), "price": price and self.coins(price), "trade": self.trade(i), "filters_of": n.trade_filters(i, self.trade_table), "all": i["all"], "others": i["others"], "ilvl": i["ilvl"], "level": i["level"], "missing": i["missing_attribute"],
                             "versus": versus and {"name": versus[0]["name"], "rarity": versus[0]["rarity"], "img": self.picture(versus[0]), "lines": versus[1],
                                                   "after": n.after(i, versus[0], res, self.sk["attr"])}})
            other = self.other_ring()
            taken_off = next(({**x, "source": k, "other": other and n.parse_item(other)["name"]} for k, l in (("loot", loot), ("stash", stash)) for x in l if x["t"] == self.taken_off), None)
            mats = n.count_materials(self.lists["materials"])
            wear = [(x["slot"], x["name"], k) for k, l in (("loot", loot), ("stash", stash)) for x in l if x["v"] in ("EQUIP", "USE FOR NOW")]
            for m in mats:
                m["usage"], x = self.usage(m["name"]), self.price_table().get(m["name"]) if self.cfg["prices"] else None
                m["price"] = x and self.coins(x * m["total"])
            key_of = {"Weapon": "Weapon", "Helmet": "Helm", "Body Armour": "BodyArmour", "Gloves": "Gloves", "Boots": "Boots",
                     "Belt": "Belt", "Amulet": "Amulet", "Ring": "Ring", "Charm": "Trinket"}
            slots = []
            for s in n.SLOT_ORDER:
                if s == "Shield":
                    continue
                my_pieces = [{"t": t, "name": i["name"], "rarity": i["rarity"], "level": i["level"], "mods": i["mods"], "dps": i["dps"], "img": self.picture(i),
                         "trade": self.trade_url(n.better_than(s, i, self.build, res, log.level)), "recovers": i["recovers"], "armour": i["stats"].get("armour", 0)}
                        for t, i in zip(self.lists["equipped"], eq) if i["slot"] == s]
                q = self.build["slots_now"].get(key_of.get(s, ""), [])
                slots.append({"slot": s, "items": my_pieces, "fits": 1 if s == "Charm" else n.SLOT_COUNTS.get(s, 1), "wants": q[0]["wants"] if q else [],
                              "base": " / ".join(dict.fromkeys(x["base"] for x in q))})
            for p in tree["steps"] + tree["next_ones"]:
                p["effect"] = self.positions.get(p["id"], [0, 0, 0, []])[3]
            tree |= {"has": list(log.passives), "home": next(iter(self.area_map.get("*" + self.build["asc"], [])), "")}
            far = self.distant_skills()
            return {
                "junk": n.JUNK, "keepable_list": n.KEEPABLE,
                "prices": {"league": self.prices.get("league", ""), "leagues": self.prices.get("leagues", []), "searching": self.fetching_prices, "failed": bool(self.prices_failed_at), "old_items": self.prices_stale(), "no_uniques": not self.prices.get("uniques", True),
                           "fetched_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.prices["fetched_at"])) if self.prices else ""},
                "imgs": {x: self.picture_in(x) for x in [*todo, *(y for g in self.data["guide"] for y in g["lines"])]}
                        | {y: x for g in self.data["guide"] for y, x in zip(g["lines"], g.get("imgs", [])) if x},
                "characters": self.characters(), "asc_steps": self.data["asc_steps"],
                "game": {"name": log.name, "level": log.level, "zone": log.zone, "zone_level": log.zone_level,
                         "town": log.in_town(), "act": log.max_act, "maps": log.maps, "deaths": log.deaths,
                         "log": log.f.exists(), "english": log.english, "log_path": str(log.f)},
                "passive_tree": tree, "bonus": bonuses, "resist": res, "loot": loot, "shop": shop, "taken_off": taken_off, "materials": mats, "slots": slots,
                "life": sum(i["stats"].get("life", 0) + i["runes"].get("life", 0) for i in eq),
                "alerts": (alerts := self.alerts(tree, bonuses, res, eq, wear)), "phases": self.phases(),
                "stash": stash, "skill_bar": self.skill_bar(), "game_keys": self.data["game_keys"], "owned": self.sk["owned"],
                "gem_level": self.sk["gem"], "skill_tasks": todo, "with_button": with_button, "waiting": waiting,
                "attr": self.sk["attr"], "used_attrs": self.used_attrs(), "supports": {x: self.support(x) for f in self.build["phases"] for s in f["skills"] for x in s["supports"]}, "codigo": CODE_VERSION,
                "pob": self.cfg["pob"]["msg"],
                "extra": {b[0]: self.extra_level(b[0]) for b in self.data["skill_bar"]},
                "upgrades": (improve := n.upgrades([e for e in eq if e["text"] not in self.sk["upgraded"]], {m["name"]: m["total"] for m in mats}, log.level, res, {x[0] for x in wear})),
                "copy_again": [e["name"] for e in eq if e["text"] in self.sk["upgraded"]], "wrong_class_msg": self.wrong_class() or "",
                "in_town": self.in_town(loot, stash, improve, todo, alerts), "messages": list(self.history_list),
                "home": {"says": self.what_to_say(tree, bonuses, todo, eq, improve, wear), "steps": self.first_steps(eq)},
                "bosses_here": self.bosses_here(),
                "where_weapon": next((self.where_weapon(i) for i in eq if i["slot"] == "Weapon"), ""),
                "bosses": [{**b, "seen": any(n._z(z) in {n._z(x) for x in log.zones} for z in b["zones"])}
                           for b in self.data["bosses"] if b["act"] == log.max_act and self.wants_boss(b)], "searches": self.data["searches"],
                "gem_kind": {x: self.kind(x) for x in {b["skill"] for b in self.skill_bar()} | {s["name"] for f in self.build["phases"] for s in f["skills"]}},
                "cfg": {k: self.cfg[k] for k in ("pickup", "switch", "active", "mode", "update", "prices", "pictures", "help_level", "explain", "only_now", "short_texts", "bosses", "duration", "reminder", "place", "hide_key", "dangers")}
                       | {"messages": {k: self.cfg["messages"].get(k, True) for k in MESSAGE_KINDS}}, "keys_used": list(KEYS),
                "undo": self.undo_name if self.undo else "", "build_error": self.build_error or self.advice_error,
                "build": {"name": self.build["name"], "link": self.build["link"], "file_path": self.build_file, "asc": self.build["asc"], "data": self.build_date, "vanished": self.build["vanished"]},
                "watching": self.watching and self.watching["site"], "version": VERSION, "new_version": self.cfg["new_version"] if version_number(self.cfg["new_version"]) > version_number(VERSION) else "", "without_tips": self.without_tips(), "game_data": {"version": self.data_version, "searching": self.updating, "failed": self.update_failed,
                                                                               "fetched_at": time.strftime("%Y-%m-%d %H:%M", time.localtime(self.cfg["checked_at"])) if self.cfg["checked_at"] else ""},
                "builds": [f.name for f in self.list_builds()],
                "guide": [{**g, "lines": self.only_what_exists(g["lines"], far), "missing": self.missing_in_guide(g)} for g in self.data["guide"] if g["start"] <= log.level <= g["until"] and (self.cfg["explain"] or not g.get("explain_only"))],
                "glossary": self.data["glossary"], "suggestions": [x for x in self.data["suggestions"] if x["char_class"] == n.base_class(log.char_class, self.asc)] or self.data["suggestions"],
                "gems": {"priority": [x if (asks := self.gem(x)[1]) <= log.level else tr("{s} (level {n}+)", s=x, n=asks) for x in self.to_level()], "no": self.data["do_not_level"],
                         "max": sum(x <= log.level for x in self.data["gem_levels"]),
                         "attr": n.ATTRS[self.build["attribute"]], "has": self.sk["attr"].get(self.build["attribute"]), "max_attr": self.max_attr()},
                "asc_note": self.data["asc_note"], "sources": self.data["sources"], "colors_map": COLORS,
                "txt": n.TEXTS, "language": self.cfg["language"], "languages": self.languages()}

    def in_town(self, loot, stash, improve, todo, alerts):
        """Everything to sort out on a town visit, in order: [sentence, tab, verdict it settles, short sentence]."""
        out = []

        worn = [n.parse_item(t)["name"] for t in self.lists["equipped"]]

        def items(sentence, *vs, shows=1):
            kept = {x["name"] for x in loot + stash if x["v"] not in n.JUNK} | set(worn)
            which = list(dict.fromkeys(x["name"] + (" " + tr("(another one has the same name: check which is which)") if x["v"] in n.JUNK and x["name"] in kept else "")
                                       for x in loot + stash if x["v"] in vs))
            if which:
                out.append([sentence.format(x=", ".join(which[:4]) + (f" (+{len(which) - 4})" if len(which) > 4 else "")),
                            "loot" if any(x["v"] in vs for x in loot) else "stash", vs[0] if vs[0] in n.JUNK else "",
                            sentence.format(x=", ".join(which[:shows]) + (f" (+{len(which) - shows})" if len(which) > shows else "")),
                            sum(x["v"] in vs for x in loot + stash)])  # how many "Done" takes off
        by_kind = lambda *ks: [[x[1], tab, "", x[2] if len(x) > 2 else x[1]] for k, tab in ks for x in alerts if x[0] == k]
        items(tr("Equip: {x}."), "EQUIP", "USE FOR NOW", shows=3)
        out += by_kind(("passive_tree", "passive_tree"))
        out += [[x, "skills", "", x.split(". ")[0]] for x in ([] if self.wrong_class() else todo[:3])]
        out += [[sentence := tr("Improve {x}: {y}.", x=m["name"], y=", ".join(p[0] for p in m["steps"])), "equipped", "", sentence] for m in improve[:3]]
        items(tr("Identify at The Hooded One: {x}."), "IDENTIFY")
        out += by_kind(("flask", "equipped"), ("weapon", "equipped"), ("boots", "equipped"))
        items(tr("Check the price before destroying: {x}."), "CHECK PRICE")
        items(tr("Take to the Salvage Bench: {x}."), "SALVAGE")
        items(tr("Disenchant at a vendor: {x}."), "DISENCHANT")
        items(tr("Sell: {x}."), "SELL")
        return out

    def distant_skills(self):
        """Skills more than 5 levels away."""
        return {s for s in self.gems[1] if self.gem(s)[1] > self.log.level + 5}

    def only_what_exists(self, lines, far=None):
        """Removes sentences about skills that are more than 5 levels away."""
        far = self.distant_skills() if far is None else far
        return [l for l in lines if not any(s in l for s in far)] or lines

    def missing_in_guide(self, g):
        """The skills a text mentions that the player could have by now and doesn't. If none are ticked, we can't know."""
        skill_bar, text = self.skill_bar(), " ".join(g["lines"])
        return [b["skill"] for b in skill_bar if b["can"] and not b["owned"] and b["skill"] in text] if any(b["owned"] for b in skill_bar) else []

    def wants_boss(self, b):
        """Without the optional ones, but anyone who died in that zone sees the tip again."""
        return self.cfg["bosses"] == "all" or self.cfg["bosses"] == "main_ones" and (not b.get("optional") or any(z in self.log.deaths for z in b["zones"]))

    def bosses_here(self):
        return [b for b in self.data["bosses"] if n._z(self.log.zone) in [n._z(z) for z in b["zones"]] and self.wants_boss(b)]

    def first_steps(self, eq):
        """What the app still needs before it can help; the window shows these only until all are done."""
        return [["build", bool(self.build["steps"] or self.build["phases"])], ["game", self.log.f.exists() and bool(self.log.name) and self.log.english],
                ["equipped", len({i["slot"] for i in eq}) >= 5], ["skills", any(self.sk["owned"].values())]]

    def what_to_say(self, tree, bonuses, todo, eq, improve, wear):
        """Most important first: [sentence, detail, tab where it's handled]."""
        l, out = self.log, []
        if not (self.build["steps"] or self.build["phases"]):
            return [[tr("Choose a build and I'll tell you the next step."), tr("Any guide's .build file works."), ""]]
        if not l.f.exists():
            out.append([tr("I haven't found the game yet."), tr("Open Path of Exile 2 and leave it in front for a few seconds. I will find where it is."), ""])
        elif not l.english:
            out.append([tr("Set the game to English."), tr("I can only read items and zones in English. Change it in the game options, under Language."), ""])
        if x := self.wrong_class():
            out.append([tr("This build isn't for your character."), x, ""])
        for b in bonuses:
            if b["here"] and not b["done"]:
                out.append([b["how"] + ".", tr("You're in {z} and it gives {x}.", z=l.zone, x=b["gives"]), ""])
        if self.wrong_class():
            todo = []
        elif tree["free_points"] and tree["next_ones"]:
            out.append([tr("Spend a point on {x}.", x=tree["next_ones"][0]["name"]), tr("Points to spend: {n}", n=tree["free_points"]), "passive_tree"])
        if not eq:
            out.append([tr("Show me what you're wearing."), tr('Choose "Record what I wear" at the top and copy each piece in the game.'), "equipped"])
        for b in [b for b in bonuses if b["failed"]][:2]:  # the full list is further down on Home
            out.append([tr("Go back to {z}: {x}.", z=b["zone"], x=b["how"]), tr("Gives {x} and isn't marked as done yet.", x=b["gives"]), "bonus"])
        if wear:
            out.append([tr("Equip {x}.", x=wear[0][1]), tr("It's better than what you're wearing."), wear[0][2]])
        out += [[x, "", "skills"] for x in todo[:2]]
        if improve:
            out.append([tr("Upgrade {x}.", x=improve[0]["name"]), tr("You already have the materials."), "equipped"])
        return out[:4] or [[tr("You're all caught up. Enjoy the maps.") if l.maps else tr("All caught up. Continue the campaign."), "", ""]]

    def max_attr(self):
        """Gem level the main attribute can reach."""
        has = self.sk["attr"].get(self.build["attribute"])
        return None if has is None else sum(n.gem_needs({"asks": [100]}, x)["Str"] <= has for x in self.data["gem_levels"])

    def wrong_class(self):
        x = n.wrong_class(self.build, self.log, self.asc)
        return x and tr('The build is for {a} and you\'re playing {b}. My advice won\'t fit you: pick another under "Change build", on Home.', a=x[0], b=x[1])

    def usage(self, name):
        if self.log.maps and name in self.data["map_use"]:
            return self.data["map_use"][name]
        if name in self.data["material_use"]:
            return self.data["material_use"][name]
        for k, v in self.data["rune_use"].items():
            if k in name:
                return v
        if m := re.match(r"Uncut Skill Gem \(Level (\d+)\)", name):
            lvl = int(m[1])
            asks = self.data["gem_levels"][min(lvl, 20) - 1]
            if asks > self.log.level:
                return tr("Needs level {n}: save it.", n=asks)
            reserved, owned = self.reserve()[0], self.sk["owned"]
            free = lambda s: reserved.get(s, lvl) == lvl  # the others already have a gem saved
            create = sorted((s["name"] for s in self.in_build() if s["can"] and s["gem"] <= lvl and not owned.get(s["name"]) and free(s["name"])
                            and self.kind(s["name"]) == "skill" and self.creatable(s["name"])), key=lambda x: x not in self.to_level())
            goes_up = [s for s in self.to_level() if owned.get(s) and self.sk["gem"].get(s, 0) < lvl]
            can = [s for s in create + goes_up if not self.missing_attr(s, lvl)]
            if new_ones := [s for s in create if s in can]:
                have = sum(m["total"] for m in n.count_materials(self.lists["materials"]) if m["name"] == name) or 1
                return tr("Create {s}.", s=tr(", then ").join(new_ones[:have])) + \
                    (" " + tr("With another gem like it: {x}.", x=", ".join(new_ones[have:])) if new_ones[have:] else "")
            if comes := [(s, x) for s, x in self.coming_up() if self.gem(s)[0] <= lvl and free(s)]:
                return tr("Keep it for {s}, which joins the build at level {n}.", s=comes[0][0], n=comes[0][1])
            if can:
                return tr("Level up a skill that is below {n}: {x}.", n=lvl, x=", ".join(can))
            if create + goes_up:
                f = self.missing_attr((create + goes_up)[0], lvl)[0]
                return tr("Needs {v} {a} and you have {you_have}: save it.", v=f["missing"] + self.sk["attr"][f["a"]], a=f["a"], you_have=self.sk["attr"][f["a"]])
            return tr("You don't need it right now.")
        if name.startswith("Uncut Spirit"):
            lvl = int(m[1]) if (m := re.search(r"Level (\d+)", name)) else 20
            phase = [s for s in self.in_build() if self.kind(s["name"]) == "spirit" and self.creatable(s["name"])]
            if create := [s["name"] for s in phase if s["can"] and s["gem"] <= lvl and not self.sk["owned"].get(s["name"]) and not self.missing_attr(s["name"], lvl)]:
                return tr("Create {s}.", s=tr(", then ").join(create))
            if goes_up := [s["name"] for s in phase if self.sk["owned"].get(s["name"]) and self.sk["gem"].get(s["name"], 0) < lvl]:
                return tr("Level up a skill that is below {n}: {x}.", n=lvl, x=", ".join(goes_up))
            return tr("You don't need it right now.") if any(self.kind(s["name"]) == "spirit" for f in self.build["phases"] for s in f["skills"]) else tr("Your build doesn't use one.")
        if name.startswith("Uncut Support"):
            return tr("See which supports you're missing in the Skills tab.")
        if "Shard" in name:
            return tr("10 make one orb. They combine on their own.")
        return ""

    def phases(self):
        lvl, out = self.log.level, []
        for f in self.build["phases"]:
            sk = []
            for s in f["skills"]:
                g, asks = self.gem(s["name"])
                sk.append({**s, "gem": g, "asks": asks, "can": asks <= lvl, "attr": tr(" and ").join(f"{v} {a}" for a, v in self.asks(s["name"], g).items())})
            current = f["start"] <= lvl <= f["until"]
            if current:
                sk += self.to_keep({s["name"] for s in sk})
            out.append({**f, "skills": sk, "current": current})
        return out

    def to_keep(self, asked):
        """Skills the build has dropped, but still in use because their replacements are missing."""
        lvl, out, phases = self.log.level, [], self.build["phases"]
        for name in [k for k, v in self.sk["owned"].items() if v and "|" not in k and k not in asked and self.kind(k) == "skill" and self.creatable(k)]:
            with_it = [i for i, f in enumerate(phases) if f["until"] < lvl and any(s["name"] == name for s in f["skills"])]
            if not with_it:
                continue
            before = {s["name"] for s in phases[with_it[0]]["skills"]}
            swap_them = [s["name"] for s in phases[with_it[-1] + 1]["skills"] if s["name"] not in before and s["name"] in asked
                      and self.kind(s["name"]) == "skill" and self.creatable(s["name"])]
            can_be = [x for x in swap_them if self.gem(x)[1] <= lvl]
            missing_ones = [x for x in can_be if not self.sk["owned"].get(x)]
            if missing_ones:
                note_text = tr("The build no longer uses it. Keep it until you have {x}.", x=tr(" and ").join(missing_ones))
            elif swap_them and not can_be:
                note_text = tr("The build no longer uses it, but its replacements need level {n}. Keep it until then.", n=min(self.gem(x)[1] for x in swap_them))
            else:
                continue
            had = next(s["supports"] for s in phases[with_it[-1]]["skills"] if s["name"] == name)
            out.append({"name": name, "supports": had, "gem": self.gem(name)[0], "asks": 0, "can": True, "attr": "", "note_text": note_text})
        return out

    def death_help(self):
        """What may be killing the player, from what the app knows: the boss, the lowest resistance and unspent points."""
        out, res, tree = [], self.resist(), self.passive_tree()
        if b := next(iter(b for b in self.data["bosses"] if n._z(self.log.died_in) in map(n._z, b["zones"])), None):
            out.append(f"{b["name"]}: {b["how"]}")
            res = {k: v for k, v in res.items() if tr(k).lower() in b["damage"].lower()} or res  # if the boss only deals physical damage, it may have been another enemy in the zone
        worst = min(res, key=res.get)
        if self.lists["equipped"] and res[worst] < (75 if self.log.maps else 30):  # without the gear, the sum means nothing
            rune = next((m["name"] for m in n.count_materials(self.lists["materials"]) if n.RUNE_RES[worst] in m["name"]), None)
            out.append(tr("An estimate: your lowest resistance is {x}, about {v}%.", x=tr(worst).lower(), v=res[worst]) +
                       (" " + tr("You have a {r}: put it in a free armour socket.", r=rune) if rune else ""))
        if tree["free_points"]:
            out.append(tr("Unspent tree points: {n}.", n=tree["free_points"]))
        if self.cfg["explain"]:
            out.append(tr("To dodge roll out of a hit: space bar, unless you changed it."))
        out.append(tr("Read the map's mods before going in, and run a lower-level one.") if self.log.maps else tr("If that's not enough, gain a level or two in another zone and come back."))
        return out

    def where_weapon(self, weapon):
        """Which weapon to look for and where, with the vendors of the current act."""
        classes, out = self.build["weapons"] or {weapon["char_class"]}, []
        magic = classes <= n.NO_DPS
        base = n.best_base(self.bases, classes, self.log.level, self.sk["attr"])
        if base and base[1] > weapon["level"]:
            out.append(tr("Look for a {x} (level {n}): a white one gives about {d} DPS, more with mods.", x=base[0], n=base[1], d=base[2]))
        if weapon["dps"] and not magic:
            out.append(tr("It's only worth it if it beats your {n} DPS.", n=round(weapon["dps"])))
        v = self.data["vendors"].get("" if self.log.maps else str(self.log.max_act))
        out.append(tr("Check {x} in town first: the stock changes when you level up.", x=v["magic" if magic else "weapons"]) if v else
                   tr("Check the vendors in town: their stock changes when you level up."))
        if v:
            out.append(tr("With spare gold, gamble with {x}: you pick the weapon type and only see what you got after paying.", x=v["gamble"]))
        orbs = sum(m["total"] for m in n.count_materials(self.lists["materials"]) if "Orb of Transmutation" in m["name"])
        if orbs > sum(i["rarity"] == "Normal" and not i["corrupted_item"] for i in self.equipped_items()):
            out.append(tr("A white one works too: use your Orb of Transmutation on it."))
        return " ".join(out)

    def with_everything(self, wear, res):
        """Resistances with every new piece on at once: one by one they may look fine and together not."""
        if len(wear) < 2:
            return ""
        item_list = list(self.lists["equipped"])
        for t in [t for k in ("loot", "stash") for t in self.lists[k] if n.parse_item(t)["name"] in {x[1] for x in wear}]:
            item_list = n.equip(item_list, t, res, self.build)[0]
        stays = n.resistances([n.parse_item(t) for t in item_list], self.bonus(), self.log.max_act, self.log.maps)
        return tr("With all of it on you have {x}.", x=", ".join(f"{tr(k)} {min(v, 75)}%" for k, v in stays.items()))

    def alerts(self, tree, bonuses, res, eq, wear=()):
        out, lvl = [], self.log.level
        if x := self.wrong_class():
            out.append(["build", x])
        if wear:
            names = ", ".join(dict.fromkeys(x[1] for x in wear))
            sentence = tr("You have better in your inventory: {x}.", x=names) if all(x[2] == "loot" for x in wear) else tr("You have something better waiting in Loot or Stash: {x}.", x=names)
            out.append(["wear", sentence + (" " + after if (after := self.with_everything(wear, res)) else "")])
        if self.sk["attr_nodes"] < 0 and self.log.name:  # only known from now on
            self.sk["attr_nodes"] = self.attribute_nodes()
        if self.sk["attr"] and self.sk["attr_nodes"] >= 0 and (spent := self.attribute_nodes() - self.sk["attr_nodes"]) > 0:
            out.append(["attributes", tr("Attribute nodes taken since you told me your attributes: {n}. Update them in the Skills tab: I may be holding back a skill you can already use.", n=spent)])
        if tree["free_points"] and tree["next_ones"] and not self.wrong_class():
            out.append(["passive_tree", tr("Points to spend: {n}. The next one is {x}.", n=tree["free_points"], x=tree["next_ones"][0]["name"]), tr("Spend your points ({n}): {x}", n=tree["free_points"], x=tree["next_ones"][0]["name"])])
        if lvl <= 5 and self.lists["materials"] and self.cfg["main_char"] and self.log.name and self.log.name != self.cfg["main_char"]:
            out.append(["materials", tr("New character. In a new league the stash is another one: clear the materials in the Materials tab.")])
        missing = [b for b in bonuses if not b["done"] and b["act"] < self.log.max_act]
        if missing:
            out.append(["the_bonuses", tr("{n} bonus(es) from earlier acts to confirm. See the Bonuses tab.", n=len(missing))])
        enough = len({i["slot"] for i in eq}) >= 5  # same bar as the first steps
        for e, v in res.items():
            if v < 0 and not self.log.maps and enough:
                out.append(["resistance", tr("{x} at {v}%. Use a rune or a ring to bring it above 0.", x=tr(e), v=v)])
        if self.log.maps and eq and (low_ones := [f"{tr(k)} {v}%" for k, v in res.items() if v < 75]):
            out.append(["resistance", tr("In maps the goal is 75%: {x}.", x=", ".join(low_ones))])
        weapon = next((i for i in eq if i["slot"] == "Weapon"), None)
        # from level 65 on, bases are already endgame ones: age no longer tells whether the weapon is bad
        if weapon and lvl - weapon["level"] >= 10 and weapon["level"] < 65 and "Weapon" not in [x[0] for x in wear] and \
                not ((base := n.best_base(self.bases, self.build["weapons"] or {weapon["char_class"]}, lvl, self.sk["attr"])) and weapon["dps"] > base[2] * 2.5):  # good mods beat age
            out.append(["weapon", tr("{x} is level {a} and you are {b}. Time to look for a new one ({weapons}).", x=weapon["name"], a=weapon["level"] or 1, b=lvl,
                                    weapons=n.weapon_names(self.build["weapons"] or {weapon["char_class"]})) + " " + self.where_weapon(weapon),
                        tr("Look for a new weapon: beat your {n} DPS", n=round(weapon["dps"])) if weapon["dps"] else tr("Look for a new weapon at the vendors")])
        for s, names in (("Life Flask", tr("life")), ("Mana Flask", tr("mana"))):
            flask = next((i for i in eq if i["slot"] == s), None)
            tier = [(4, "Medium"), (10, "Greater"), (16, "Grand"), (23, "Giant"), (30, "Colossal"), (40, "Gargantuan"), (50, "Transcendent"), (60, "Ultimate")]
            good = [t for t in tier if t[0] <= lvl]
            if flask and good and flask["level"] < good[-1][0]:
                out.append(["flask", tr("You can now use a {tier} {x} flask (level {n}). Check the vendors.", x=names, tier=good[-1][1], n=good[-1][0]), tr("Buy a {tier} {x} flask", x=names, tier=good[-1][1])])
        # 16: the first boots with movement speed in the guide's table of buying levels
        if lvl >= 16 and not next((i for i in eq if i["slot"] == "Boots" and i["stats"].get("movement speed")), None) and any(i["slot"] == "Boots" for i in eq):
            out.append(["boots", tr("Your boots have no movement speed. It's the best upgrade for getting out of the way of attacks."), tr("Look for boots with movement speed")])
        where = self.log.died_in if self.log.in_town() else self.log.zone  # town is where missing things get sorted out
        # in town, a death already left behind (a level or a new zone since) is old news
        if (deaths := self.log.deaths.get(where, 0)) >= 3 and not (self.log.in_town() and self.log.moved_past):
            out.append(["deaths", " ".join([tr("You've died {n} times in {z}.", n=deaths, z=where), *(self.death_help() if where == self.log.died_in else [])])])
        return out

    def summary(self):
        """Short file with the current state, to read outside the app."""
        tree, res = self.passive_tree(), self.resist()
        l, p = self.log, tree["next_ones"]
        try:
            self.save_progress()
        except OSError:
            log_error()
        text = "\n".join([
            tr("# Status (written by the app; do not edit)"), "",
            tr("- Updated: {x}", x=time.strftime("%Y-%m-%d %H:%M")), tr("- Character: {x} ({c}); data in {p}", x=self.log.name or "-", c=self.log.char_class or "-", p=self.folder_path.name), tr("- Level {n}, act {a}, zone {z} (level {nz})", n=l.level, a=l.max_act, z=l.zone, nz=l.zone_level),
            tr("- Tree: {a}/{b} build steps, {c} points to spend; ascendancy {d}/{e}", a=tree["done_ids"], b=tree["total"], c=tree["free_points"], d=tree["asc_done"], e=tree["asc_total"]),
            tr("- Next nodes: ") + ", ".join(f"{x["name"]}" + (f" [Weapon Set {x['ws']}]" if x["ws"] else "") for x in p),
            tr("- Nodes outside the build: ") + (", ".join(tree["outside"]) or "-"),
            tr("- Estimated resistances: ") + ", ".join(f"{tr(k)} {min(v, 75)}%" + (f" (+{v - 75})" if v > 75 else "") for k, v in res.items()),
            tr("- Permanent bonuses to confirm: ") + (", ".join(f"{b["gives"]} ({b["zone"]})" for b in self.bonus() if not b["done"] and b["act"] <= l.max_act) or "-"),
            "- Stash: " + ("; ".join(f"{i["name"]} ({tr(v)})" for _, i, v, _ in self.view_stash()) or "-"),
            tr("- Skills to do: ") + (" ".join(self.skill_tasks()[0]) or "-"),
            tr("- Waiting for an attribute: ") + (" ".join(x["t"] for x in self.skill_tasks()[1]) or "-"),
            tr("- Attributes (typed in or from Path of Building): ") + (", ".join(f"{k} {v}" for k, v in self.sk["attr"].items()) or "-"),
            tr("- Deaths: {n}", n=sum(l.deaths.values())), ""])
        body = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d", "", text, count=1)  # without the time it was written
        if body != self.written or not (DATA_DIR / "status.md").exists():
            try:
                n.save(DATA_DIR / "status.md", text)
                self.written = body
            except OSError:
                log_error()

    # -- Path of Building
    def watch_pob(self):
        """Reads the last import the player saved in Path of Building. It only reads files; it never talks to the account or the game."""
        new_items = sorted((f.stat().st_mtime, f) for f in POB.rglob("*.xml")) if POB.exists() else []
        new_items = [x for x in new_items if x[0] > self.cfg["pob"]["seen"]]
        if not new_items:
            return
        read_value = None
        for fetched_at, f in new_items:
            try:
                read_value = n.read_pob(f.read_text(encoding="utf-8"), self.log.name, self.bases) or read_value
            except (n.ET.ParseError, UnicodeDecodeError):
                if time.time() - fetched_at < 10:
                    return  # still being saved: try again next round
            except Exception:  # unknown format: leave everything alone
                log_error()
        self.cfg["pob"]["seen"] = new_items[-1][0]
        if read_value:
            self.apply_pob(read_value)
        self.save_cfg()

    def apply_pob(self, read_value):
        done, missing = [], []
        if read_value["items"]:
            before, free_points = list(self.lists["equipped"]), {k: list(self.lists[k]) for k in ("equipped", "loot", "stash")}
            newcomer = []
            for t in read_value["items"]:  # if already copied from the game and unchanged, the game's text wins
                k, same_one = next(((k, x) for k, l in free_points.items() for x in l if n.same_item(x, t)), (None, t))
                if k:
                    free_points[k].remove(same_one)
                newcomer.append(same_one)
            if sorted(newcomer) != sorted(before):
                self.save_undo_state(tr("Path of Building import"))
                n.save_list(self.folder_path / "inventario.previous.txt", before)
                self.lists.update(equipped=newcomer, loot=free_points["loot"], stash=free_points["stash"])
                for k in ("equipped", "loot", "stash"):
                    self.save_list(k)
                self.recheck_stash()
            done.append(tr("{n} items", n=len(newcomer)))
        else:
            missing.append(tr("items"))
        if read_value["owned"]:
            n.save(self.folder_path / "skills.anterior.json", json.dumps(self.sk, ensure_ascii=False, indent=1))
            self.sk["owned"] = read_value["owned"]
            self.sk["gem"] = {k: min(v, 20) for k, v in read_value["gem"].items()}
            done.append(f"{sum('|' not in k for k in read_value["owned"])} skills")
        else:
            missing.append("skills")
        # without the current tree, Path of Building's sums give too few attributes
        if read_value["attr"] and read_value["items"] and read_value["nodes"] >= len(self.log.passives):
            self.sk["attr"], self.sk["attr_nodes"] = read_value["attr"], self.attribute_nodes()
            done.append(", ".join(f"{k} {v}" for k, v in read_value["attr"].items()))
        else:
            missing.append(tr("attributes (the tree is needed too)"))
        self.save_skills()
        self.cfg["pob"]["msg"] = f"{time.strftime('%Y-%m-%d %H:%M')}: {', '.join(done) or '-'}." + (" " + tr("Missing: {x}.", x=", ".join(missing)) if missing else "")
        self.notify(tr("Updated from Path of Building"), [", ".join(done)] + ([tr("Missing: {x}.", x=", ".join(missing))] if missing else []), "#7fd18b", 7)
        self.summary()
        self.changed()

    # -- background loops
    def pob_loop(self):
        startup = time.time() - 86400 + 30  # the first check waits half a minute, so it doesn't slow down opening
        while True:
            time.sleep(2)
            try:
                with self.lock:
                    self.watch_pob()
                    self.watch_builds()
                if self.cfg["update"] and not self.updating and time.time() - max(self.cfg["checked_at"], startup) > 86400:
                    self.updating = True
                    threading.Thread(target=self.update, daemon=True).start()
                # every 4 hours; on failure, wait half an hour, then twice as long each time, up to a day
                waiting = min(1800 * 2 ** min(self.price_failures - 1, 10), 86400) if self.price_failures else 0
                if self.cfg["prices"] and not self.fetching_prices and time.time() > max(self.prices.get("fetched_at", 0) + 14400, self.prices_failed_at + waiting):
                    self.fetch_prices()
            except Exception:
                log_error()

    def remind(self):
        """When moving on to a new zone, says once what was left undone in the earlier ones."""
        # the zone just left doesn't count yet: they may only have stepped into one of its caves
        near = {n._z(z) for z in self.log.zones[-2:]}
        missing = [b for b in self.bonus() if b["failed"] and "asc" not in b and b["id"] not in self.remembered and n._z(b["zone"]) not in near]
        if missing:
            self.remembered |= {b["id"] for b in missing}
            self.notify(tr("Left behind"), [" · ".join(f"{b["zone"]}: {b["gives"]}" for b in missing[:3])] if self.cfg["short_texts"] else
                        [f"{b["zone"]}: {b["how"]} ({b["gives"]})" for b in missing[:3]] + [tr("If you already did it, mark it in the Bonuses tab.")], "#e39a5b", 12, "bonus")

    def news(self, ev):
        """What to say on top of the game when the log brings something new."""
        tree = self.passive_tree()
        if "logged_in" in ev and self.log.logged_in and self.log.other_ones:
            self.notify(tr("Still playing {x}?", x=self.log.name), [tr("If you logged in with another character, change it at the top of the window.")], "#e6c36a", 9)
        if {"zone", "new zone"} & set(ev) and not self.log.in_town():
            if self.cfg["mode"] == "shop":
                self.switch_mode("loot")  # otherwise the next pickup would land in the shop
            elif self.cfg["mode"] == "equipped":
                self.switch_mode("loot")  # if this mode were forgotten on, the next pickup would replace what is being worn
                self.notify(tr("Back to judging what you pick up"), [tr("To record what you wear, change mode in town.")], COLORS["EQUIP"], 5)
            if self.lists["shop"]:  # the vendor was left behind
                self.lists["shop"] = []
                self.save_list("shop")
                self.notify(tr("You left town: I cleared the shop list."), [], COLORS["EQUIP"], 2)
        if {"zone", "new zone"} & set(ev) and self.log.in_town():
            self.remind()  # town is where there is time to stop and go back
        if {"zone", "new zone"} & set(ev):
            for b in self.bonus():
                if b["here"] and not b["done"]:
                    self.notify(tr("In this zone: {x}", x=b["gives"]), [b["how"] + "."] + ([b["where"]] if b.get("where") else []), "#e6c36a", 14, "bonus", on_card=True)
            for b in self.bosses_here():
                if b["name"] not in self.bosses_seen:
                    self.bosses_seen.add(b["name"])
                    self.notify("Boss: " + b["name"], [b["how"]] + ([b["where"]] if b.get("where") else []), "#e0776a", 9, "boss", on_card=True)
        if {"zone", "new zone"} & set(ev) and self.log.in_town():
            ha = [x[3] for x in self.view()["in_town"]]
            if ha and ha != self.town_said:  # coming and going with no change doesn't repeat the message
                self.notify(tr("In town, to do: {n}", n=len(ha)), ha[:3], "#7cc7b2", 12, "town", on_card=True)
            self.town_said = ha
        if "level" in ev:
            self.recheck_stash()
        times_count = self.log.deaths.get(self.log.died_in, 0) if "death" in ev else 0
        if times_count and times_count % 3 == 0:
            lines = self.death_help()
            # only three lines fit on screen: the rest goes together on the third
            self.notify(tr("You've died {n} times in {z}.", n=times_count, z=self.log.died_in), lines[:2] + [" ".join(lines[2:])] if len(lines) > 3 else lines, "#e0776a", 12, "deaths")
        elif times_count == 1 and self.cfg["explain"] and (b := next((b for b in self.data["bosses"] if n._z(self.log.died_in) in map(n._z, b["zones"])), None)):
            self.notify(b["name"], self.data["boss_tips"].get(b["name"], [b["how"]])[:2] + [tr("To dodge roll out of a hit: space bar, unless you changed it.")], "#e0776a", 9, "deaths")
        wrong_one = self.wrong_class()
        if wrong_one and "level" in ev and self.log.name not in self.warned_classes:
            self.warned_classes.add(self.log.name)
            self.notify(tr("This build isn't for your character."), [wrong_one], "#e0776a", 12)
        if not wrong_one and {"level", "points"} & set(ev) and tree["free_points"] and tree["next_ones"]:
            p = tree["next_ones"][0]
            if self.cfg["explain"]:
                self.notify(tr("Points to spend: {n}", n=tree["free_points"]), [tr("Open the passive tree (P key, unless you changed it) and choose {x}. It's the lit circle in the Tree tab.", x=p["name"])] +
                            ([tr("First, choose Weapon Set {ws} at the top of the tree.", ws=p["ws"])] if p["ws"] else []), "#7fd18b", 9, "point")
            else:
                self.notify(tr("Next node: {x}", x=p["name"]),
                            [(tr("Step {n} of Weapon Set {ws}.", n=p["num"], ws=p["ws"]) if p["ws"] else tr("Step {n}.", n=p["num"])) + " " + tr("Points to spend: {n}", n=tree["free_points"])], "#7fd18b", 7, "point")
        if "level" in ev and not wrong_one:
            new_ones = [s["name"] for s in self.in_build() if s["asks"] == self.log.level and self.creatable(s["name"])]
            if new_ones:
                has = self.reserve()[0]  # the ones a counted gem can already create
                says = lambda s: tr("Create {s} with your level {n} Uncut {kind} Gem.", s=s, kind="Spirit" if self.kind(s) == "spirit" else "Skill", n=has[s]) if s in has else self.needs(s)
                self.notify(tr("You're high enough level for: {x}", x=", ".join(new_ones)), [" ".join(map(says, new_ones))] if self.cfg["short_texts"] else [says(s) for s in new_ones], "#7db4e6", 9, "skill")
        self.summary()
        self.changed()

    def open_log(self, f):
        """A log found after opening: what is already in it is history, not news."""
        self.log = n.Log(f)
        self.cfg["log"] = str(f)
        self.save_cfg()
        self.resume_log()
        self.log.read()
        if self.sync_character():
            self.swapped_char()
        self.summary()
        self.changed()

    def log_round(self):
        if game := game_in_front():
            self.game_window = game[0]
            if not self.log.f.exists() and (f := game[1].parent / "logs/Client.txt").exists():
                with self.lock:  # installed outside the usual places
                    self.open_log(f)
        with self.lock:
            if ev := self.log.read():
                if self.sync_character():
                    self.swapped_char()  # before the news: they belong to the character now playing
                self.news(ev)
            self.check_card()

    def log_loop(self):
        while True:
            time.sleep(1)
            try:
                self.log_round()
            except Exception:
                log_error()

    def game_open(self):
        return bool(self.game_window and u32.IsWindow(self.game_window))

    def key_loop(self):
        before, seq = {}, u32.GetClipboardSequenceNumber()

        def pressed(name, now):
            newcomer = now and not before.get(name)
            before[name] = now
            return newcomer

        while True:
            time.sleep(.01 if self.game_open() else .25)
            try:
                pickup = pressed("pickup", is_pressed(KEYS[self.cfg["pickup"]]))
                switch = pressed("switch", is_pressed(KEYS[self.cfg["switch"]]))
                manual = pressed("manual", is_pressed(0x11) and is_pressed(0x43))
                if pressed("hide_key", is_pressed(KEYS[self.cfg["hide_key"]])) and game_in_front():  # only changes our own window, nothing goes to the game
                    self.hidden_card = not self.hidden_card
                    self.card_since = time.time()
                if not (pickup or switch or manual) or not game_in_front():
                    seq = u32.GetClipboardSequenceNumber()  # only the number, not the content
                    continue
                if manual or (pickup and self.cfg["active"]):
                    # for a manual copy the previous round's number counts: the game may have copied already
                    if not manual:
                        if modifiers_held():
                            self.notify(tr("Let go of Ctrl, Alt and Shift, then click again."), [], "#c96a5a", 2)
                            continue
                        copy_item()
                    # the number changes even if the text is the same: that is how repeated gems count
                    end_time = time.time() + .5
                    while u32.GetClipboardSequenceNumber() == seq and time.time() < end_time:
                        time.sleep(.01)
                    time.sleep(.02)
                    copied = u32.GetClipboardSequenceNumber() != seq and game_in_front()  # not what another window copied
                    try:
                        self.receive(read_clipboard() if copied else "")
                    except Exception:  # silence would look like the button stopped working
                        log_error()
                        self.notify(tr("I couldn't read this item."), [tr("The error is in errors.log, in the data folder.")], "#e0776a", 6)
                    seq = u32.GetClipboardSequenceNumber()
                    before["manual"] = is_pressed(0x11) and is_pressed(0x43)
                elif switch and self.cfg["active"]:
                    with self.lock:
                        self.switch_mode(MODES[(MODES.index(self.cfg["mode"]) + 1) % len(MODES)])
            except Exception:
                log_error()


def open_window():
    url = f"http://127.0.0.1:{PORT}/?k={KEY}"
    for base in (os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        exe = Path(base) / "Microsoft/Edge/Application/msedge.exe"
        if exe.exists():
            subprocess.Popen([str(exe), f"--app={url}", "--window-size=1180,820"])
            return
    webbrowser.open(url)


def fetch(path, waiting=1, **k):
    """Talks to a copy that is already open; None if there is none or it predates this function."""
    k["headers"] = {"X-Key": KEY, **k.get("headers", {})}
    try:  # never through a proxy: it's this computer
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", **k), timeout=waiting) as r:
            return r.read().decode()
    except OSError:
        return None


def open_copy():
    """(its version, how to ask it, how to close it) for a copy already open; up to 0.9.0 the routes were in Portuguese."""
    for version, quit_route in (("/api/version", "/api/quit"), ("/api/versao", "/api/sair")):
        if opened := fetch(version):
            return opened, version, quit_route
    return None, "/api/version", "/api/quit"


def main():
    if others := set(sys.argv[1:]) - {"--no-keys", "--no-window"}:  # a mistyped --no-keys must not start listening to the mouse
        sys.exit(f"Unknown option: {' '.join(sorted(others))}")
    try:
        opened, version_route, quit_route = open_copy()
        if opened and not opened.isdigit():
            raise RuntimeError(f"Port {PORT} is used by another program / A porta {PORT} está ocupada por outro programa")
        if opened == CODE_VERSION:  # already open: show the window and leave
            if fetch("/api/tree", waiting=10) is None:  # refused: it has another key
                raise RuntimeError("Another Windows user has Portal Gremlin open / Outro utilizador do Windows tem o Portal Gremlin aberto")
            open_window()
            return
        if opened:  # older version: close it and carry on with the new one
            fetch(quit_route, data=b"{}", headers={"X-Gremlin": "1"})
            end_time = time.time() + 10
            while fetch(version_route) and time.time() < end_time:
                time.sleep(.2)
            if fetch(version_route):  # it has another key: it was opened from another folder, with other data
                raise RuntimeError("Portal Gremlin is already open from another folder. Close it first (Options, Close everything). / "
                                   "O Portal Gremlin já está aberto a partir de outra pasta. Fecha-o primeiro (Opções, Fechar tudo).")
        try:
            srv = make_server()  # the port first: of two copies opened at once, only one ever touches the files
        except OSError:  # the other copy has the port but is still reading the game's log
            end_time = time.time() + 30
            while not (opened := fetch("/api/version")) and time.time() < end_time:
                time.sleep(.5)
            if opened != CODE_VERSION:
                raise
            open_window()
            return
        app = srv.app = App()
        keys_used = [app.key_loop] if "--no-keys" not in sys.argv and only_me() else []
        if "--no-keys" not in sys.argv and not keys_used:
            app.notify(tr("Another Portal Gremlin is using the mouse buttons"), [tr("Mouse 5 won't respond in this one. Close the other one and open this one again.")], "#e0776a", 8)
        for target in (srv.serve_forever, app.log_loop, app.pob_loop, *keys_used):
            threading.Thread(target=target, daemon=True).start()
        if "--no-window" not in sys.argv:
            open_window()
        elif sys.stdout:  # test copies: the address carries the key
            print(f"http://127.0.0.1:{PORT}/?k={KEY}", flush=True)
        messages(app)
        with copying:  # don't end in the middle of the shortcut
            pass
    except Exception as e:
        log_error()
        u32.MessageBoxW(None, f"Could not start / Não consegui abrir:\n\n{type(e).__name__}: {e}\n\n{DATA_DIR / 'errors.log'}", "Portal Gremlin", 0x10)
        sys.exit(1)


if __name__ == "__main__":
    main()
