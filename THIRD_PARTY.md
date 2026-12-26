# Third-party data

The MIT licence in [LICENSE](LICENSE) covers this project's own code and text. It does not cover the third-party data below
or Grinding Gear Games' material.

| What | Where it comes from |
|---|---|
| Gems, passive tree, item bases (`app/game/`) | Path of Building Community (PoE2) |
| Trade mod numbers (`app/game/trade.json`) | Exiled Exchange 2 |
| Picture names (`app/game/images.json`); pictures downloaded while you use the app | RePoE; the pictures are Grinding Gear Games' |
| Prices, downloaded while you use the app | poe2scout |
| Gem levels and runes, checked against | poe2db |
| Campaign bonuses, bosses and tips (`app/data.json`) | short summaries of Maxroll and poe2db pages, linked in the app's Guide tab |
| Attribute formula in `app/core.py` | Path of Building Community (PoE2) |
| Pictures and icon in `app/art/` | made with Google Gemini |

The files in `app/game/` are generated from the data files of
[Path of Building Community (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2) (the version is in
`app/game/version.json`), except the two files described further down, under this licence:

```
Copyright (c) 2016 David Gowor

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

`app/game/trade.json` (the trade site's number for each mod) comes from
[Exiled Exchange 2](https://github.com/Kvan7/Exiled-Exchange-2), under the MIT licence: Copyright (c) 2020 Alexander Drozdov.
The text of the licence is the one above.

`app/game/images.json` lists where each picture is on the [RePoE](https://github.com/repoe-fork/repoe) site. The pictures
themselves belong to Grinding Gear Games and are not included here. Prices come from [poe2scout](https://poe2scout.com).

Path of Exile 2 names and game data belong to Grinding Gear Games.
This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
