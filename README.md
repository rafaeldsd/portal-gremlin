# Portal Gremlin

[Português](README.pt.md)

A gremlin that lives in your town portal and nags you about your Path of Exile 2 build. Give it a build guide; it watches your progress and tells you the next step: which passive to take, which gem to level, what you left behind, and whether the item you just picked up is worth keeping.

Made for people who are new to the game. You play; it only keeps track.

![The home page](docs/home.jpg)

**Test version (0.9.0).** Only tried by its author so far, in the campaign, with one character. Expect rough edges and [report them](../../issues).

## What it does

**On its own, while you play**

- Follows your level, zone, passive tree and deaths from the game's log file.
- Shows your next passive on a drawing of the real tree, says what it gives, and marks the ones you take.
- Tells you, on top of the game, which permanent bonus and which boss are in the zone you just entered (boss tips cover Acts 1 to 4).
- Warns you once when you move on and leave a permanent bonus behind.
- Ticks off the passive point quests when the log makes it clear which one you did.
- Tells you when you reach the level for a new skill, and re-checks your saved items each time you level up.
- When you reach town, puts everything there is to do in one list: put on, improve, buy, destroy and sell.
- Picks up the `.build` file you downloaded, without you moving it.
- Checks once a day for new game data, so skills and tree follow the patches.

**Your way**

- Say how much you've played (New to the game, I've played before or Experienced) and it adjusts the explanations, the messages and what it shows. The advice is the same for everyone, and you can change each part in Options.
- New players get the game's words explained and a suggested guide for their class.

**With one click from you**

- Mouse 5 over an item: equip, use for now, keep, check the price, sell, salvage or disenchant, and why, side by side with what you're wearing. For uniques, what other players ask for them. For orbs, runes and gems: what to use them for.
- Orbs, runes and gems are counted on their own, with the same click.
- At a vendor, the same click tells you whether to buy. Those items stay in the Shop tab, apart from your loot.
- Search the official trade site for similar items: the app writes the search and opens the page in your browser.
- Waystones: it points out the modifiers that make a map dangerous.
- Mouse 4: switches between judging what you pick up, checking what to buy and recording what you wear.
- F9: hides and shows the reminder, a small card over the game with what to do in the zone, its bonuses and how to fight its boss. In town it lists what to sort out. Choose its place, or turn it off, in Options.

**By hand, for now**

- Ticking the skills and supports you have, once. [Path of Building](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2) can fill this in: import your character there and save.
- Ticking the bonuses that don't give passive points: the game doesn't log them.

## Install

You need Windows, [Python 3.12 or newer](https://www.python.org/downloads/), and the game **in English**. There is nothing else to install.

1. On this page, click **Code**, then **Download ZIP**, and extract it.
2. Open `Portal Gremlin.cmd`. To have it on your desktop with its own icon, open `Create shortcut.cmd` once.
   Windows may warn you, because the file came from the internet. If you trust it, choose **More info** and **Run anyway**. All the code is here for you to read first.
3. On the home page, choose a suggested guide or paste the link of yours, and follow the instructions.

Keep the game in **Windowed Fullscreen**, or the messages won't show on top of it.

Make sure the mouse buttons you give the app don't already do something in the game, or one click will do two things. Don't set them to auto-repeat in your mouse software.

**Updating.** Extract the new ZIP and, if you keep your data in a `personal` folder next to `app`, move that folder across before deleting the old one. Data in `%LOCALAPPDATA%\Portal Gremlin` needs nothing.

### Where builds come from

The app reads the game's own Build Planner format (`.build`), so any guide that exports it works. Paste a link from Maxroll, Mobalytics, poe.ninja, pobb.in, poe2db or the official site: the app opens the page and tells you which button to press, then picks up the file from your Downloads folder. You can also choose or drop a `.build` file.

It doesn't download the build for you, because some of these sites don't allow programs to do that.

## Is it safe?

**For your account.** Nobody can promise that an outside tool will never get you banned, and GGG doesn't approve tools. This is what the app does, so you can judge it against [GGG's policy](https://www.pathofexile.com/developer/docs#policy):

- It sends the game's own copy shortcut **once per mouse click you make**. Nothing else is ever sent to the game, and only one copy of the app can do it at a time.
- It sends nothing while you hold Ctrl, Alt or Shift.
- It reads the game's log (`Client.txt`, which also holds the chat; only level, zone, passives and deaths are used), your `.build` files and your saved Path of Building files.
- It reads the clipboard once, right after an item is copied with the game in front. Anything that isn't an item is ignored and not saved.
- To do that it checks which program is in front and whether its few keys (your chosen buttons, Ctrl, Alt, Shift and C) are pressed.
- It saves the builds you import in the game's own `BuildPlanner` folder, which GGG provides for tools.
- A trade link only opens a search page in your browser when you click it; the app never reads the result.
- It does **not** read the game's memory or screen, change the game's program or data files, click for you or use timers to press keys.

**For your computer.**

- It has no account, no login and no tracking. Your data stays in `%LOCALAPPDATA%\Portal Gremlin`; delete that folder to start over. If you create a folder called `personal` next to `app`, it's kept there instead.
- It keeps one copy a day of your gear, stash, materials, skills and options for 7 days, in `backups` inside that folder. Those protect against mistakes, not against a broken disk.
- On its own it only connects to three places and never sends your items or your character. As with any request on the internet, each site sees your IP address and the app's version. You can turn each one off in Options:
  - GitHub, once a day, for Path of Building's public data files. They are read as text and never run.
  - [poe2scout.com](https://poe2scout.com), every 4 hours, for the price list of your league. It asks for the whole list, not for your items. Prices older than 2 days are not used.
  - The [RePoE](https://github.com/repoe-fork/repoe-fork) site, for the picture of each item or skill, once per picture. That does tell the site which pictures were asked for.
- The window talks to the app only inside your computer. Other websites can't reach it, and neither can another Windows user of the same PC.
- `.build` files and in-game chat are treated as hostile: neither can run code in the window or fake your progress.
- No third-party packages: only Python itself.

## Is it light?

The app checks the log once a second, and does the rest only when something changes. On the test computer, the Python part used under 1% of one core and about 50 MB of memory. The window runs in Microsoft Edge, or in your default browser if you don't have it, and uses more memory than that. With the game open you can close the window: the messages keep showing, and the app closes with the game.

## What's next

| Idea | Status |
|---|---|
| Gear, skills and attributes straight from your account | Waiting: GGG isn't accepting new API applications |
| Inventory and stash without clicking | No official source for PoE2 yet |
| Boss tips for Acts 5 and 6 | Waiting for reliable guides |
| Combat advice for each build | Anyone can write one: see [CONTRIBUTING.md](CONTRIBUTING.md) |
| Comparing caster weapons and dual wielding | Planned |
| Clicking for you, reading memory or the screen | Never: against GGG's rules |

## Known limits

- It only works with the game in English. The app itself is in English and Portuguese, and starts in your Windows language if it's one of those, otherwise in English.
- It can't compare caster weapons (wands, staves, sceptres), and counts only one weapon when dual wielding.
- Each character has its own gear, loot, stash, skills and build; orbs, runes and gems are shared by all of them.
- The game doesn't log which character you entered with, so the app notices a change of character at its next level-up. You can change it by hand at the top of the window; on reopening, it goes back to the last one that levelled up.
- No build has hand-written combat advice yet: what the app tells you comes from your `.build` file.
- Boss tips come from guides written in 2025 and may have changed in 1.0.

## Help out

Report a bug or ask for a feature under [Issues](../../issues). To translate the app, write advice for a build or change the code, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

[MIT](LICENSE), for this project's own code and text. It does not cover third-party data or Grinding Gear Games' material: see [THIRD_PARTY.md](THIRD_PARTY.md). Gem, passive and item data come from Path of Building Community, prices from [poe2scout](https://poe2scout.com) and picture names from [RePoE](https://github.com/repoe-fork/repoe-fork). Campaign tips are short summaries in our own words, with the source linked in the app's Guide tab; authors can ask for removal by opening an Issue. The gremlin, the icon and the landscapes in `app/art/` were made with an AI image generator (Google Gemini); none of it comes from the game. Item and skill pictures belong to Grinding Gear Games: they are not in this repository, and the app downloads them to your computer when it needs them.

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.

This app, made to help you while you play, was built with [Claude Code](https://claude.com/claude-code).
