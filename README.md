# D7 Database Editor

Human-readable editor for Disgaea 7 database records. Point it at one mod folder
(`<game>/mods/<mod>`); it shows vanilla + that mod's overrides and saves your
edits as modloader-compatible JSON into `<mod>/databases/<table>/`. Vanilla game
data is never modified.

Made for **Disgaea 7 Complete** (the December 2026 update; Steam installs it automatically). Needs an
installed copy of Disgaea 7: on first start the editor finds it through
Steam (or from the mod folder you open) and builds `cache/` from the game's own
files, which takes a few seconds. The editor itself ships no game data.

## Download and start

1. Open [the latest release](https://github.com/Cryswar/disgaea-7-database-editor/releases/latest). Under **Assets**, choose the D7-Editor ZIP for your OS and processor. GitHub's automatic source downloads require a Rust build.
2. Extract the whole ZIP to a writable folder outside the game. Keep the files together.
3. Run the database launcher below. For the map editor, replace `Database` with `Map`.

| Computer | ZIP suffix | Start from the extracted folder |
| --- | --- | --- |
| Windows x64 | Windows-x86_64 | Double-click **D7 Database Editor.bat** |
| Linux x64 | Linux-x86_64 | Run `sh "D7 Database Editor.sh"` in a terminal |
| Mac with Apple silicon | macOS-arm64 | Run `sh "D7 Database Editor.sh"` in Terminal |
| Intel Mac | macOS-x86_64 | Run `sh "D7 Database Editor.sh"` in Terminal |

**First launch needs internet.** The included [uv](https://docs.astral.sh/uv/) downloads Python 3.14 if needed and installs the locked packages in a local `.venv`. On Windows the setup window closes automatically after setup succeeds. For troubleshooting, set `$env:D7_DEBUG = "1"` in PowerShell and run `& ".\D7 Database Editor.bat"` in that session to keep console output visible. No separate Python, pip or Rust installation is needed for a release. uv may also store downloads in your user profile.

**Choose a mod.** Select the folder that contains `databases`, usually `<game>/mods/<your mod>`. To start fresh, cancel the picker and use **Mod → Create new mod…**. If Steam detection fails, use **Mod → Choose game folder…** and select the directory containing both `Disgaea7.exe` and `data.dat`. Then open or create a mod. The loader needed to play mods is separate.

**Platform limits.** Linux and macOS builds are experimental. The editor reads an accessible Windows game installation, including one in a compatibility prefix. Running the game and its modloader is a separate compatibility question. The locked Qt packages target macOS 14+ and Linux x64 with glibc 2.34+. On Ubuntu, install missing Qt runtime libraries with `sudo apt install libegl1 libgl1 libxkbcommon0 libxcb-cursor0`. The interactive map view needs OpenGL 3.3. Unsigned downloads may trigger OS warnings. Verify the source before running.

**Updating.** Extract to a new folder. Keep your old backups and copy `knowledge/notes.yaml` and `editor_config.json` if you want to retain notes and settings. Let the new version rebuild its cache. Never upload your working folder or its cache.

## What it does

- **Every table** (the 78 the D7 modloader repacks, plus `geopanel`) gets a form generated from
  Makai Modloader's own record structs, so field names, types and fixed list
  lengths always match what the modloader deserializes.
- **Readable values**: references show names (`uniqueEvilityID: 95` → *95 · Wild Cry*)
  with a searchable picker and a → button to jump there; stat/element/weapon
  arrays are labelled; 0/1 flags are checkboxes; localized text shows all seven
  languages (with "populate all languages from EN").
- **Icon previews** next to every icon picker and in the record header
  (atlases are pulled from the game's texture archive once and cached).
- **Effect editor** for evility / gameeffect / itemeffect: effect type picker,
  `typeArg` editor that changes with the effect (stat, element, ailment,
  item type, weapon…), named value types with labelled arguments, target types,
  conditions with explained arguments, and a one-line summary such as
  *"Fists Res. X% — X = 3 per ally within 1"*.
  The form only shows what the picked effect needs: a dropdown (*Change Movement Type
  becomes Flying / Warp*), a record picker, a number with its unit, or just "Active" for
  on/off effects. Picking an effect in a blank entry fills in the settings the game
  normally uses. **Examples…** lists every record that uses the effect and copies the
  settings of any of them. The picker also searches descriptions, so typing "warp" finds
  the right effect. "Show all fields" shows the raw fields; settings that do not fit the
  simple form always show them.
- **Talk editor** (Talks & Cutscenes): a cutscene or conversation reads like a script, one
  line per command: who says what, which portrait enters from where, which music starts. The
  top says what the talk is, what starts it and where it goes next. Click a command to edit it;
  only the fields it really uses are shown, with names and lists (**Show all stored fields**
  has the rest). Filter to the dialogue, search in the text, insert, copy, paste and move
  commands (Ctrl+C / Ctrl+V / Delete / Alt+Up / Alt+Down). The record list's filter also finds
  talks by their dialogue.
- **Quest editor**: pick what the player must do and what they get from a list; the form
  then shows only the numbers that type uses, by name (who, how many, minimum rarity...),
  with sensible starting values. The preview sums up the quest, including what makes it
  appear. **Examples…** copies the settings of another quest. The objective text the
  player reads is separate: change it to match.
- **Live preview** of help text with `<effect E A>`, `<cond E C A>`,
  `<maxValue E>` and colour tags filled in from the current values.
- **Actmap grid**: paint skill areas (U = user tile, numbers = affected tiles).
- **Used by** tab (reverse references), **JSON** tab (edit the record as text
  and Apply — undoable; or view vanilla / exactly what saving will write),
  personal **Notes** per record.
- The mouse wheel never changes a value: over dropdowns and number fields it
  just scrolls the page (use the arrow keys to step numbers).
- Undo/redo for every edit, back/forward navigation, go-to-anything (Ctrl+P),
  "changed from vanilla" highlighting (right-click a label to reset it).
- **Mod ▾ → Check mod for problems…** lists every override file/record the
  modloader would reject; a **Repair record** button fixes missing fields and
  `0.0`-in-an-int-field mistakes.

## Stage editor (Stages tab, Ctrl+2)

A second workspace for stages and their enemies. Everything goes through the same
undo stack, validation and **Save all** as the table editor.

- **Stage browser**: episodes → dungeons → stages, then other battles, duels,
  tournament, rank battles, puzzle battles, towns and Item World. Modded stages are
  orange, new ones green.
- **Map**: the stage's terrain grid read from its `.ced` map file (game archive
  `data/map_1_00.dat`, or a loose copy in the mod's `files/`): cells shaded by
  height, non-walkable cells hatched. Units are drawn with their portrait, level,
  facing and boss ring; geo symbols as diamonds, enemy base panels (with their
  spawn queue) as orange squares, your base panel (`startPos`) as **B**, giant
  deploy spots as G1–G4 (giants stand there). Drag to move, right-click to add,
  copy, rotate or remove. Problems (unit on a wall, off the map, two units on one
  cell) are listed above the map. **Isometric** view draws the cells as blocks at
  their height, at the same angle as the game's preview stills.
- **Inspector**: a readable loadout (equipment with ranks, evilities, skills, AI,
  stat bonuses), quick character / facing controls, and every field of the
  loadout (placement_character) and placement (placement_battle) rows.
- **Shared rows**: vanilla reuses enemy groups, unit rows and loadouts between
  stages (story stage + its harder copy, etc.). With *Edits apply to: this stage /
  unit only* (default) the editor copies whatever is shared before changing it, so
  other stages keep their values; *every stage sharing the rows* edits in place.
  The inspector says who else uses the rows.
- **Preview still**: the stage's 1920×1080 still (`texID`) and a gallery of every
  `TEX_STAGE_SAMPLE_*` still to pick from.
- **3D view** (OpenGL 3.3): the map with its real textures, generated floor, geo
  panel overlay and optional cell grid. Orbit (left-drag), pan (right-drag), zoom
  (wheel), flat/ortho camera, *Game angle* = the angle of the game's stills. Units
  stand on their cells as a coloured disc with a **white arrow for their facing**
  and a portrait card (faint when hidden behind scenery); click to inspect, drag
  onto another cell to move (same copy-on-write rules), right-click for the map
  menu. Scene build: `editor/map3d_gl.py`, widget: `editor/ui/stage_gl.py`.
- **3D snapshot**: the map rebuilt from the game's own map models and textures
  (software render, about a second, cached under `cache/vanilla/map3d/`), turnable
  in quarter steps, with the stage's units drawn on top (click one to inspect it).
  Approximate: one colour per triangle, no game lighting or effects, animated
  backdrops (`OBJANM_*_BG`) left out.
- **Geo panels**: overlay of the stage's `geopanel` layout and a paint mode
  (colour palette, eraser, right-click picks a colour). Shared layouts are copied
  first, a stage without one gets a new layout. ⚠ The v0.3 loader does not repack
  `geopanel.dat`; overrides only show in game with the geopanel dev loader
  (not included). The editor checks the installed loader and warns.
- **+ New stage…**: copy a stage with a new ID and name; enemies shared (copied on
  first edit), copied now, or none; optionally on another map; added to the
  template's dungeon, to a new dungeon in an area, or nowhere; story cutscenes and
  clear flags dropped unless you keep them.

Data chain and `.ced` details: `editor/stages.py`, `editor/mapfile.py`.

## Map editor (Maps tab, Ctrl+3) — experimental

A third workspace for making battle maps. `D7 Map Editor.bat` opens the editor
straight into it (`py -m editor --maps`).

- **+ New map…**: pick a vanilla map as the *style template*: it supplies the
  lighting, post effects and texture set. Then choose a size and floor height. The new
  map is a `map` row plus `mods/<mod>/files/data/map/extra_map/custom_<name>.ced`.
  Tick "copy terrain and props" to start from an exact copy of the template map
  (terrain, placed models and all) instead of a blank floor.
- **Terrain tab**: one square per cell, shaded by height (or by top texture).
  Tools: Set height (H), Raise (R), Lower (L), Flatten (F), Walkable (W),
  Unwalkable (B), Hole (X), Top texture (T), Side texture (S). Brush size
  `[` / `]`. Left-drag paints (one undo step per stroke), Shift+drag paints a
  rectangle, right-click picks a cell's height and textures. Middle-drag or
  Space+drag pans, the wheel zooms, Home fits. Heights are in 1/10 units
  (10 = one step).
- **3D tab**: the map rendered with its real textures, rebuilt as you paint.
- **Resize**: cells are added or removed on the right / bottom edge; new cells
  copy the edge.
- **Use on a stage…**: sets a stage's `mapID` to the map (and `mapType` 0).
  **Restore stage** puts its own map back. The stage's units and base panel are drawn
  on the map; ones on a hole, an unwalkable cell or off the map are listed.
  **Edit units in Stages tab** opens the stage there (save first so it reads
  the new map file).
- **Save all** writes the `.ced` files together with the rows. Replaced map
  files are backed up like any other mod file.

Verified in game: custom terrain on a story stage (stage 1-1). Item World floors
on a custom map crash after loading. That cause is still unknown, so don't put
custom maps on Item World stages yet. Not editable yet: placed models (props),
free-form box / plane shapes, atlas tiles of multi-cell textures (the editor
keeps the template's tiling), new textures.

## Script editor (Scripts tab, Ctrl+4)

The game runs its skills, stages, cutscenes and AI with Lua scripts, stored compiled (`.lub`) in
`data.dat`. This tab shows all of them as readable Lua, without extracting anything by hand. The first
visit takes a few seconds; after that they open at once until the game is updated.

- **Find a script** by its name or by the skill, stage or cutscene that uses it. Tick **+ text inside**
  to search the code of every script, e.g. for `ScreenFade`.
- **Edit in this mod** copies the script into `<mod>/files/data/script/<name>.lua`, where the modloader
  uses it in place of the game's. Nothing has to be compiled. **Copy as new…** starts a script under
  another name; enter that name in the script field of a skill or stage to use it.
- While you type, syntax errors are marked, and functions that neither the game nor the mod knows are
  pointed out as possible typos. This cannot tell whether a script does what you want: test it in the game.
- **Open in text editor** opens the saved file in another program; changes made there show up here.
- **Compare with game** lists what you changed. If a game update changes the original of a script you
  edited, the tab and **Check mod** say so.
- **Export all…** writes every game script to a folder, for searching or reading elsewhere.
- The → button next to a script field in the Tables tab opens that script.

The converted scripts keep the developers' names but not their comments. They are made on your computer
from your own copy of the game; please do not share the game's scripts as a whole.

The conversion needs Java, which the launcher installs into the editor's own folder (about 30 MB, no
system-wide install). On Windows on ARM, install Java yourself.

## Mods made before the Complete update

The December 2026 update ("Complete") changed the database:

- every localized text gained **Spanish** (`es`); voice `table` (42 slots), icon `drawInfo` and anime
  `bank` (7 per-language entries) got longer, and a few tables gained fields (itemtype `iconID`,
  area `sortID`, geoeffect `isDuplication/isNum/sortNo`, gameeffect_effect `isLimit/valMin/valMax`,
  randomname `isAdd130`);
- some vanilla records were **renumbered**: most effect types (gameeffect_effect), effect value
  types 15-70 (+1, a new type 15 was inserted), charafeatures
  147+, actmaps, icons, textures, strings, item strengthen and stage mission lists. A mod written
  before the update still uses the old numbers, so e.g. its evilities point at the wrong effects;
- new vanilla records took IDs that mods used for their own records (evility 883-1001,
  gameeffect_effect 333-355, ...).

To bring a mod over:

1. **Mod ▾ → Check mod for problems…** lists all of it. **Repair N record(s)** fixes the records
   the modloader would reject (short voice / icon lists are upgraded the way vanilla was).
2. **Mod ▾ → Update IDs for Disgaea 7 Complete…** renumbers every reference to a renumbered record
   (effect types, value types, and IDs inside effect arguments such as charafeatures), matched by
   enum name.
   One undo step; after **Save all** the mod gets a `d7editor.json` marker so it is not shifted twice.
3. Records listed as sitting on an ID the update gave to vanilla, or as changing a vanilla record
   by its old ID, need a new ID: **Change ID…** for new records, by hand for changed vanilla ones.

Spanish text missing from a mod record is shown as the English text until you change it.
The ID map is `data/complete_remap.json` (`tools_src/gen_complete_remap.py`, from the pre-update
`../Database` extraction and the current cache).

## How saving works

Mirrors `repack_database` in modloader-d7:

| situation | file written |
| --- | --- |
| edited vanilla record | `<ID>_<ENUM>.merge.json` with only the changed fields (lists are replaced whole) |
| the mod already ships a full `.json` for that record | that same file, rewritten in place |
| new record (Clone… / + New) | `<ID>_<ENUM>.json`, full record |
| record edited back to vanilla, or "Remove from mod" | its file(s) are removed |

A mod can split a record over several files, for example gameplay changes in one `.merge.json` and a
translation in another. Saving keeps that layout: each changed value goes into the last file that already
sets it, and files that need no change are not touched. A value no file sets yet goes into a gameplay file
if it is a gameplay value; translation-only files only receive text in their own language. A `.merge.json`
is removed only when nothing is left in it. `.patch.json` files stay patches.

If two full `.json` files use the same ID, the game only sees the last one in folder order. Saving changes
that one and leaves the other alone; **Check mod** lists such pairs.

Every file the editor overwrites or removes is first copied to
`backups/<mod>/<session timestamp>/`. Before anything is written, each record is
validated twice: against the generated schema and by `d7db-tool check`, which
deserializes it with the modloader's actual Rust structs. If anything fails,
nothing is written.

New IDs are checked against vanilla, this mod and every other installed mod.

### Copying a list to other records

Lists such as a character's Skills, Extra Skills and Learned Evilities, or an evility's effects, have three
buttons below them:

- **Copy** and **Paste**: paste into the same kind of list in any other record, either replacing it or adding
  only what is missing.
- **Copy to…**: copy the list to many records at once. For a character the other variants of its class are
  ticked already; search to pick any other record. The preview shows what each record loses (−) and gains (+).

"Add what is missing" goes by the skill or evility itself, so one the target already has keeps its own learn
level. Copy to… is a single undo step, and nothing is written until Save all.

### Changing a record's ID

**Change ID…** (next to Clone…) gives a record that only exists in your mod another ID. It renames the
file, moves your personal note, and updates every reference to the record in this mod: ordinary fields,
effect arguments and quest objectives/rewards. For a numbered set such as `MERSAGE_GENERIC_1` to `_5`
on consecutive IDs, one checkbox moves the whole set.

The window lists everything it will change first. It also lists fields and files (such as the plugins'
`.ini` settings) that contain the same number but are not known to be references; those are left alone.
The change is saved at once, with a backup of the old files, and clears the undo history. Save or
discard unsaved edits to the affected records first.

Existing game saves keep the old number, so a character that already learned or equipped a renumbered
evility needs it again. Files named after an ID (models, voices, scripts) are not renamed, and other
mods that use the old ID are not updated.

## Files

```
editor/            Python app (PySide6)
knowledge/         human knowledge, editable YAML — no code changes needed
  tables.yaml        sidebar groups, sections, labels, references per field
  enums.yaml         value lists (stats, elements, weapons, categories, ...)
  effects.yaml       effect semantics decoded from Disgaea7.exe
  talk.yaml          what every talk command and its numbers mean
  talk_names.json    names of speakers, portraits, sounds and backgrounds; what starts each talk
  quests.yaml        what the numbers of every quest objective / reward type mean
  notes.yaml         your per-record notes (created on first note)
data/lua/          unluac, which turns compiled scripts back into Lua
data/schema.json   generated from tools_src/makaikit/databases-d7-complete
tools/d7db-tool.exe  dumps data.dat tables / validates rows (Rust, makaikit)
cache/vanilla/     table dump, refreshed automatically when data.dat changes
cache/scripts/     the game's scripts as Lua, refreshed the same way
backups/           copies of every mod file the editor replaced or removed
```

`d7db-tool dump` decodes all tables from `data.dat` in ~0.25 s; the editor loads
tables lazily, so the 44k extracted JSONs under `../Database` are not needed.

### Describing a mod's own effects

A mod that adds effects (new `gameeffect_effect` records backed by a plugin) can ship
`d7editor_effects.yaml` in its root folder, next to `databases/`. The game ignores the
file; the editor uses it to show those effects like the built-in ones. The keys are
explained above the `effects:` section of `knowledge/effects.yaml`. Example:

```yaml
effects:
  902:
    help: "Attacks use the target's lowest resistance."
    arg: {name: Lowest of, choices: {0: Both, 1: Weapon only, 2: Element only}}
    value: {switch: true}
    default: {typeArg: 0, value: {type: 1, arg: [1]}, target: {type: 0}}
```

**Check mod** reports mistakes in the file. Press F5 after editing it.

### Confidence of meanings

Entries in `knowledge/*.yaml` carry a `confidence`:
`exe` = read from the decompiled game code, `data` = inferred from vanilla
records and their help text, `name` = only the internal enum name suggests it.
The UI marks anything below `data` with "(?)". Labels ending in "(?)" in
`enums.yaml` are unconfirmed guesses — edit them freely when you verify them.

Decoded from the exe: effect `calcType`
(how stacked effects combine), `value.max` (float cap), all 71 value types,
17 target types, 127 conditions and the AND / OR / AND NOT / OR NOT `logic`
chain, plus the `typeArg` label lists (stats, elements, weapon resistance and
mastery, ailments, item types).

## Building from source

Install Rust with Cargo, Python 3.14 and the uv Python package. From the repository root run these commands (use `python3` or `py -3` in place of `python` as needed, in a build virtual environment).

```
python -m pip install uv==0.12.16
python tools_src/make_dist.py
uv run --frozen --python 3.14 python tools_src/smoke.py
```

This builds the native helper, stages it and uv in `tools/`, and writes a platform ZIP to `dist/`. You can now use the launcher. Run `python tools_src/gen_schema.py` after changing the Complete structs. The ID migration map contains numeric IDs only. Regenerating it requires private old and new extracts.

## Publishing

Run **Actions → Build editor ZIPs → Run workflow**, or push a version tag such as `v0.2.0`. Each runner builds and smoke-tests its own ZIP without a game. Check all four jobs, test the downloads on their target machines, then attach the ZIPs to a GitHub Release. The workflow has read-only repository permissions and publishes nothing automatically.

Review additions to `publish.txt` before packaging. This list controls release contents. For Git, inspect the staged files separately. Keep game files, user records, settings, notes, and generated caches out of the repository.

## License

Copyright © 2026 Cryswar and contributors.

D7 Database Editor and its d7db-tool helper are free software. You may redistribute and modify them under the GNU General Public License as published by the Free Software Foundation, either version 3 or (at your option) any later version (**GPL-3.0-or-later**).

This software comes without any warranty, including the implied warranties of merchantability or fitness for a particular purpose. See the [full license](LICENSE). Third-party components retain their own licenses.

## Third-party components

The Rust helper uses Makai Kit. The included Makai Kit crates declare GPL-3.0-or-later. The Complete layouts and serialization changes are included with the helper source under `tools_src/`. See [the GPL text](tools_src/COPYING). Release ZIPs include uv from Astral and its license files in `tools/`. `data/lua/` contains [unluac](https://sourceforge.net/projects/unluac/) 1.2.3.569 (MIT, see `data/lua/unluac-LICENSE.txt`) and a small batch driver for it (`tools_src/unluac/`). The launcher installs Python dependencies separately, among them Lupa (Lua 5.3) and jdk4py (a Java runtime). This is an unofficial fan tool.

## Not done yet / ideas

- `weaponHandType`, `moveType`, `looks` and a few other small enums are still
  guesses; value types 29, 40, 44 and conditions 31/38/48/86 are only partly decoded.
- Icons are not shown inside the dropdown lists themselves (only for the
  selected value); portraits/cut-ins are not previewed.
- Talks: portraits and backgrounds are named, not previewed; names of speakers and voice
  recordings live in game tables the editor cannot change (democharacter, msg).
- Stage editor: town placements (placement_town) are not drawn; the meaning of
  several DIS6GND cell bytes, `sortieDirection` and some rotation directions are
  guesses; geo colour names come from icon order and are unconfirmed in game.
