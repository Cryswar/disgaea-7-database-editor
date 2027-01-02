# SPDX-License-Identifier: GPL-3.0-or-later
"""Editing session: vanilla + one mod + unsaved edits, with undo and saving."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from .effect_guide import EffectGuide
from .env import DATA_DIR, LANGUAGES, Settings, find_d7_install, game_dir_for_mod, is_d7_install
from .gamedata import VanillaDB, check_records
from .knowledge import MOD_EFFECTS_FILE, Knowledge, pattern_of
from .mapfile import FullFS
from .modstore import FULL, PATCH, ModStore, other_mods_ids, parse_stem, read_json, records_equal, strictly_equal
from .quest_guide import SIDES, QuestGuide
from .talk_guide import TalkGuide
from .schema import FieldType, Schema, get_path, path_text, set_path
from .scripts import SCRIPT, SCRIPT_FIELDS, SCRIPT_ROOT, ModScripts, check_syntax

VANILLA, MODDED, NEW = "vanilla", "modded", "new"
# CCharaStatus keeps learned evilities in a CBitFlag<1024> indexed by evility ID (+0x10a0 before the
# Complete update, +0x10a8 after; still 1024 bits, re/complete/docs/EFFECTS_COMPLETE.md).
# Overlord Edition V37+ ([EvilityStorage]) raises that to 16384; new evilities start above the game's own range.
EVILITY_GAME_LIMIT = 1024
EVILITY_ID_LIMIT = 16384
# Mod-root file saying the mod uses Disgaea 7 Complete record IDs (see complete_id_report).
ID_MARKER = "d7editor.json"
DEFAULT_LABEL_KEYS = ["name", "infoName", "tribalName", "effectNameText", "comment", "iniName"]
_TAG = re.compile(r"<[^<>]*>")


def clean_label(text: str) -> str:
    if not text:
        return ""
    text = text.replace("<value 1>", "X").replace("<value 2>", "‹arg› ")
    text = _TAG.sub("", text)
    return " ".join(text.split())


def _cjk_only(text: str) -> bool:
    return not re.search(r"[A-Za-z]", text) and bool(re.search(r"[぀-ヿ㐀-鿿가-힯]", text))


@dataclass
class RecordState:
    table: str
    rid: int
    vanilla: dict | None = None
    saved: dict | None = None  # vanilla + this mod's files (None if the mod doesn't touch it)
    working: dict | None = None  # unsaved edits

    @property
    def base(self) -> dict | None:
        return self.saved if self.saved is not None else self.vanilla

    @property
    def current(self) -> dict:
        return self.working if self.working is not None else self.base

    @property
    def status(self) -> str:
        if self.vanilla is None:
            return NEW
        return MODDED if self.saved is not None else VANILLA

    @property
    def dirty(self) -> bool:
        return self.working is not None

    @property
    def on_disk(self) -> bool:
        return self.vanilla is not None or self.saved is not None


@dataclass
class SaveReport:
    saved: list[tuple[str, int, str]] = field(default_factory=list)  # table, rid, file
    removed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class SetRecordCommand(QUndoCommand):
    def __init__(self, session: "Session", table: str, rid: int, path: tuple, old, new, text: str):
        super().__init__(text)
        self.session, self.table, self.rid, self.path = session, table, rid, path
        self.old, self.new = copy.deepcopy(old), copy.deepcopy(new)

    def redo(self) -> None:
        self.session._apply(self.table, self.rid, self.path, self.new)

    def undo(self) -> None:
        self.session._apply(self.table, self.rid, self.path, self.old)

    def id(self) -> int:
        return 0x4437

    def mergeWith(self, other: QUndoCommand) -> bool:
        # Collapse repeated edits of the same scalar (e.g. spin-box wheel turns).
        if not isinstance(other, SetRecordCommand):
            return False
        if (other.table, other.rid, other.path) != (self.table, self.rid, self.path) or not self.path:
            return False
        if isinstance(self.new, (dict, list)):
            return False
        self.new = other.new
        return True


class CreateRecordCommand(QUndoCommand):
    def __init__(self, session: "Session", table: str, rid: int, record: dict):
        super().__init__(f"New {table} #{rid}")
        self.session, self.table, self.rid, self.record = session, table, rid, copy.deepcopy(record)

    def redo(self) -> None:
        state = RecordState(self.table, self.rid, working=copy.deepcopy(self.record))
        self.session._states_for(self.table)[self.rid] = state
        self.session._order_cache.pop(self.table, None)
        self.session._touch(self.table, self.rid, structure=True)

    def undo(self) -> None:
        self.session._states_for(self.table).pop(self.rid, None)
        self.session._order_cache.pop(self.table, None)
        self.session._touch(self.table, self.rid, structure=True)


class Session(QObject):
    recordChanged = Signal(str, int)
    tableChanged = Signal(str)
    dirtyChanged = Signal()
    loaded = Signal()

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.schema = Schema.load()
        self.knowledge = Knowledge()
        self.undo = QUndoStack(self)
        self.vanilla: VanillaDB | None = None
        self.mod: ModStore | None = None
        self.game_dir: Path | None = None
        self._states: dict[str, dict[int, RecordState]] = {}
        self._order_cache: dict[str, list[int]] = {}
        self._label_cache: dict[str, dict[int, str]] = {}
        self._desc_cache: dict[str, dict[int, tuple[str, str]]] = {}
        self._xref: dict | None = None
        self._ref_sites: dict[str, list] = {}
        self._other_mod_ids: dict[str, dict[int, str]] = {}
        self._enum_prefixes: dict[str, str] = {}
        self._remap: dict | None = None
        self._pending_migration: set | None = None
        self.effect_guide = EffectGuide(self)
        self.quest_guide = QuestGuide(self)
        self.talk_guide = TalkGuide(self)

    # -- loading -------------------------------------------------------------
    @property
    def language(self) -> str:
        return self.settings.language

    def open_mod(self, mod_dir: Path) -> None:
        game_dir = game_dir_for_mod(mod_dir)
        if game_dir is None:
            # A mod developed outside the game folder: use the configured or Steam install.
            configured = self.settings.extra.get("game_dir")
            if configured and is_d7_install(Path(configured)):
                game_dir = Path(configured)
            else:
                game_dir = find_d7_install()
        if game_dir is None:
            raise ValueError(
                f"Could not find Disgaea 7 for {mod_dir}.\n"
                "Use Mod → Choose game folder, then reopen this mod."
            )
        vanilla = VanillaDB(game_dir)
        vanilla.ensure()
        self.game_dir, self.vanilla = game_dir, vanilla
        self.mod = ModStore(mod_dir, vanilla, self.schema)
        self._reset()
        self.loaded.emit()

    def _reset(self) -> None:
        self.knowledge.load_mod_effects(self.mod.mod_dir if self.mod else None, self.schema.tables)
        self.effect_guide.clear()
        self.quest_guide.clear()
        self._states.clear()
        self._order_cache.clear()
        self._label_cache.clear()
        self._desc_cache.clear()
        self._other_mod_ids.clear()
        self._xref = None
        self.undo.clear()

    @property
    def ready(self) -> bool:
        return self.mod is not None

    def reload_from_disk(self) -> None:
        """Re-read the mod folder (keeps nothing unsaved)."""
        if self.mod:
            self.mod.invalidate()
            self.knowledge.reload()
            self._reset()
            self.loaded.emit()

    # -- records ---------------------------------------------------------------
    def id_field(self, table: str) -> str | None:
        return self.schema.id_field(table)

    def _states_for(self, table: str) -> dict[int, RecordState]:
        if table not in self._states:
            id_field = self.id_field(table)
            states: dict[int, RecordState] = {}
            for row in self.vanilla.rows(table):
                rid = row[id_field]
                states[rid] = RecordState(table, rid, vanilla=row)
            for rid, record in self.mod.table(table).effective.items():
                state = states.get(rid) or RecordState(table, rid)
                state.saved = record
                states[rid] = state
            self._states[table] = states
        return self._states[table]

    def state(self, table: str, rid: int) -> RecordState | None:
        return self._states_for(table).get(rid)

    def get(self, table: str, rid: int) -> dict | None:
        state = self.state(table, rid)
        return state.current if state else None

    def ids(self, table: str) -> list[int]:
        if table not in self._order_cache:
            states = self._states_for(table)
            vanilla_ids = [rid for rid, s in states.items() if s.vanilla is not None]
            extra = sorted(rid for rid, s in states.items() if s.vanilla is None)
            self._order_cache[table] = vanilla_ids + extra
        return self._order_cache[table]

    def mod_errors(self, table: str) -> list[str]:
        return self.mod.table(table).errors if self.mod else []

    def mod_files(self, table: str, rid: int) -> list:
        return self.mod.table(table).sources.get(rid, []) if self.mod else []

    def table_counts(self, table: str) -> tuple[int, int]:
        """(records, records this mod touches or adds incl. unsaved)."""
        states = self._states_for(table)
        return len(states), sum(1 for s in states.values() if s.saved is not None or s.dirty)

    def dirty_records(self) -> list[tuple[str, int]]:
        out = []
        for table, states in self._states.items():
            out.extend((table, rid) for rid, s in states.items() if s.dirty)
        return out

    # -- labels ------------------------------------------------------------------
    def cml(self, value: dict) -> str:
        if not isinstance(value, dict):
            return str(value)
        for lang in (self.language, "en", "jp"):
            text = value.get(lang)
            if text:
                return text
        return ""

    def label(self, table: str, rid: int) -> str:
        cache = self._label_cache.setdefault(table, {})
        if rid in cache:
            return cache[rid]
        record = self.get(table, rid)
        text = self._compute_label(table, record) if record is not None else ""
        cache[rid] = text
        return text

    def _compute_label(self, table: str, record: dict) -> str:
        """Display name: localized names first; Japanese-only dev names give way to
        the enum name unless a CJK display language is selected."""
        if table == "talk":
            return self.talk_guide.record_title(record)
        spec = self.knowledge.table(table)
        candidates = spec.get("label")
        if isinstance(candidates, str):
            candidates = [candidates]
        if not candidates:
            cml_keys = [f.name for f in self.schema.fields(table) if f.type.is_cml and f.name in DEFAULT_LABEL_KEYS]
            cml_keys.sort(key=DEFAULT_LABEL_KEYS.index)
            candidates = cml_keys + [k for k in DEFAULT_LABEL_KEYS if k not in cml_keys]
        cjk_ok = self.language in ("jp", "zhCn", "zhCht", "kr")
        fallback = ""
        for key in candidates:
            text = ""
            if key.startswith("@"):
                # "@field" follows the field's ref; "@field:table" names the table explicitly
                field_name, _, explicit = key[1:].partition(":")
                target = explicit or self.knowledge.field_spec(table, (field_name,)).get("ref")
                ref_id = record.get(field_name)
                if target and target != table and isinstance(ref_id, int) and self.state(target, ref_id) is not None:
                    text = self.label(target, ref_id)
            else:
                value = record.get(key)
                if isinstance(value, dict):
                    text = self.cml(value)
                elif isinstance(value, list) and value and isinstance(value[0], dict):
                    text = self.cml(value[0])
                elif isinstance(value, str):
                    text = value
            if table == "gameeffect_effect":
                text = self._effect_template(record, text)
            text = clean_label(text)
            if not text:
                continue
            if not cjk_ok and _cjk_only(text):
                fallback = fallback or text
                continue
            if spec.get("label_suffix") == "enum":
                enum = self.enum_name(table, record.get(self.id_field(table)))
                if enum:
                    text = f"{text}  [{self.short_enum(table, enum)}]"
            return text
        if name := self.knowledge.names(table).get(record.get(self.id_field(table))):
            return name
        enum_key = self.schema.enum_field(table)
        enum = record.get(enum_key) if enum_key else ""
        if enum:
            return self.short_enum(table, enum)
        return fallback

    def _effect_template(self, record: dict, text: str) -> str:
        """Effect text with its typeArg slot named: "<value 2><value 1>" -> "[Stat] +<value 1>"."""
        kind = self.knowledge.effect_section("arg_types").get(record.get("argType"), {}).get("name")
        if kind:
            text = text.replace("<value 2>", f"[{kind}] ")
        if self.knowledge.effect_note(record.get("ID")).get("adds"):
            text = text.replace("<value 1>", "+<value 1>")
        return text

    def short_enum(self, table: str, enum: str) -> str:
        """CONDITION_LEVEL_COMP_LOWER -> 'Level Comp Lower' (table-wide prefix dropped)."""
        prefix = self._enum_prefix(table)
        core = enum[len(prefix):] if prefix and enum.startswith(prefix) and len(enum) > len(prefix) else enum
        return " ".join(word.capitalize() if not word.isdigit() else word for word in core.split("_") if word)

    def _enum_prefix(self, table: str) -> str:
        if table not in self._enum_prefixes:
            enum_key = self.schema.enum_field(table)
            names = [row.get(enum_key, "") for row in self.vanilla.rows(table)] if enum_key else []
            prefix = ""
            if names:
                tokens = names[0].split("_")
                for count in range(1, len(tokens)):
                    candidate = "_".join(tokens[:count]) + "_"
                    share = sum(1 for n in names if n.startswith(candidate)) / len(names)
                    if share >= 0.7:
                        prefix = candidate
                    else:
                        break
            self._enum_prefixes[table] = prefix
        return self._enum_prefixes[table]

    def enum_name(self, table: str, rid: int) -> str:
        record = self.get(table, rid)
        key = self.schema.enum_field(table)
        return record.get(key, "") if record and key else ""

    def ref_text(self, table: str, rid: int) -> str:
        if self.state(table, rid) is None:
            return f"{rid} · (missing)"
        name = self.label(table, rid) or self.enum_name(table, rid)
        text = f"{rid} · {name}" if name else str(rid)
        detail = self.ref_detail(table, rid)
        return f"{text}  [{detail}]" if detail else text

    def description(self, table: str, rid: int) -> str:
        """The record's help text(s) in the display language, placeholders filled in (plain text)."""
        cache = self._desc_cache.setdefault(table, {})
        hit = cache.get(rid)
        if hit is not None and hit[0] == self.language:
            return hit[1]
        record = self.get(table, rid)
        text = ""
        if record is not None:
            from .textfmt import render_plain

            parts = []
            for key in ("help", "helpText", "description"):
                value = record.get(key)
                values = [value] if isinstance(value, dict) else value if isinstance(value, list) else []
                for v in values:
                    if isinstance(v, dict):
                        line = render_plain(self.cml(v), record).strip()
                        if line:
                            parts.append(line)
            text = " ".join(" ".join(parts).split())
            if table == "talk":
                text = self.talk_guide.dialogue(record)
        cache[rid] = (self.language, text)
        return text

    def item_type_name(self, type_id: int) -> str:
        if self.language in ("jp", "zhCn", "zhCht", "kr"):
            name = self.label("itemtype", type_id)
            if name:
                return name
        return self.knowledge.enum("item_type_short").get(type_id) or self.label("itemtype", type_id) or f"type {type_id}"

    def ref_detail(self, table: str, rid: int) -> str:
        """Short extra facts shown next to a reference (e.g. an item's type and rank)."""
        if table == "item":
            record = self.get(table, rid)
            if not record:
                return ""
            parts = [self.item_type_name(record.get("type", 0))]
            if record.get("rank"):
                parts.append(f"Rank {record['rank']}")
            if str(record.get("enumName", "")).startswith("ITEM_SHURA_"):
                parts.append("Carnage")
            return " · ".join(parts)
        if table == "itemcustom":
            record = self.get(table, rid)
            item_id = (record or {}).get("itemID", 0)
            if not item_id or self.get("item", item_id) is None:
                return ""
            return f"{self.label('item', item_id) or item_id} · {self.ref_detail('item', item_id)}"
        if table == "charafeature":
            return self.knowledge.enum("charafeature_notes").get(rid, "") or self.quest_guide.feature_hint(rid)
        if table == "gameflag":
            return self.quest_guide.flag_hint(rid)
        return ""

    # -- editing -------------------------------------------------------------------
    def set_value(self, table: str, rid: int, path: tuple, value, text: str | None = None) -> None:
        state = self.state(table, rid)
        if state is None:
            return
        old = get_path(state.current, path) if path else state.current
        if strictly_equal(old, value):
            return
        label = text or f"Edit {path_text(path)}"
        self.undo.push(SetRecordCommand(self, table, rid, path, old, value, label))

    def replace_record(self, table: str, rid: int, record: dict, text: str) -> None:
        self.set_value(table, rid, (), record, text)

    def _apply(self, table: str, rid: int, path: tuple, value) -> None:
        state = self.state(table, rid)
        if state is None:
            return
        was_dirty = state.dirty
        if not path:
            state.working = copy.deepcopy(value)
        else:
            if state.working is None:
                state.working = copy.deepcopy(state.base)
            set_path(state.working, path, copy.deepcopy(value))
        if state.base is not None and strictly_equal(state.working, state.base):
            state.working = None
        self._touch(table, rid, structure=False)
        if was_dirty != state.dirty:
            self.dirtyChanged.emit()

    def _touch(self, table: str, rid: int, structure: bool) -> None:
        self._label_cache.get(table, {}).pop(rid, None)
        self._desc_cache.get(table, {}).pop(rid, None)
        self._xref = None
        if structure:
            self.tableChanged.emit(table)
            self.dirtyChanged.emit()
        self.recordChanged.emit(table, rid)

    def create_record(self, table: str, rid: int, template: dict | None = None, enum_name: str | None = None) -> None:
        record = copy.deepcopy(template) if template is not None else self.schema.default_record(table)
        record[self.id_field(table)] = rid
        enum_field = self.schema.enum_field(table)
        if enum_field and enum_name is not None:
            record[enum_field] = enum_name
        self.undo.push(CreateRecordCommand(self, table, rid, record))

    def discard(self, table: str, rid: int) -> None:
        state = self.state(table, rid)
        if state is None or not state.dirty:
            return
        if state.base is None:  # unsaved new record: discarding removes it
            self.undo.push(_RemoveUnsavedCommand(self, table, rid, state.working))
        else:
            self.replace_record(table, rid, state.base, f"Discard changes to {table} #{rid}")

    def repair(self, table: str, rid: int) -> bool:
        """Fix what makes the modloader reject a record: missing fields get defaults,
        whole-number floats in int fields become ints, short fixed arrays are padded (lists the
        Complete update lengthened are upgraded the way the game data was, see ARRAY_UPGRADES)."""
        state = self.state(table, rid)
        if state is None:
            return False
        record = copy.deepcopy(state.current)
        upgraded = _upgrade_arrays(table, record)
        fixed, changed = self._repair(self.schema.root_type(table), record)
        changed |= upgraded
        if changed:
            self.replace_record(table, rid, fixed, f"Repair {table} #{rid}")
        return changed

    def _repair(self, t: FieldType, value):
        if t.kind == "int" and isinstance(value, float) and value.is_integer():
            return int(value), True
        if t.kind == "struct" and not t.is_cml and isinstance(value, dict) or t.is_cml and isinstance(value, dict):
            changed = False
            for f in self.schema.structs[t.ref]:
                if f.name not in value:
                    value[f.name] = self.schema.default(f.type)
                    changed = True
                else:
                    value[f.name], sub_changed = self._repair(f.type, value[f.name])
                    changed |= sub_changed
            return value, changed
        if t.is_list and isinstance(value, list):
            changed = False
            if t.kind == "array" and len(value) < t.length:
                value.extend(self.schema.default(t.item) for _ in range(t.length - len(value)))
                changed = True
            for index, item in enumerate(value):
                value[index], sub_changed = self._repair(t.item, item)
                changed |= sub_changed
            return value, changed
        return value, False

    def revert_to_vanilla(self, table: str, rid: int) -> None:
        state = self.state(table, rid)
        if state is not None and state.vanilla is not None:
            self.replace_record(table, rid, state.vanilla, f"Revert {table} #{rid} to vanilla")

    # -- IDs -------------------------------------------------------------------------
    def other_mod_ids(self, table: str) -> dict[int, str]:
        if table not in self._other_mod_ids:
            mods_dir = self.mod.mod_dir.parent
            self._other_mod_ids[table] = other_mods_ids(mods_dir, self.mod.mod_dir, table, self.id_field(table))
        return self._other_mod_ids[table]

    def id_conflict(self, table: str, rid: int) -> str | None:
        state = self.state(table, rid)
        if state is not None:
            return "used by vanilla" if state.vanilla is not None else f"already in {self.mod.name}"
        other = self.other_mod_ids(table).get(rid)
        return f"used by mod '{other}'" if other else None

    def suggest_id(self, table: str, near: int | None = None) -> int:
        taken = set(self._states_for(table)) | set(self.other_mod_ids(table))
        if table == "evility" and (near is None or near < EVILITY_ID_LIMIT):
            # IDs below 1024 may be taken by a game update, as Complete did
            for rid in range(max(EVILITY_GAME_LIMIT, (near or 0) + 1), EVILITY_ID_LIMIT):
                if rid not in taken:
                    return rid
            for rid in range(EVILITY_GAME_LIMIT, EVILITY_ID_LIMIT):
                if rid not in taken:
                    return rid
        start = (near + 1) if near is not None else (max(taken) + 1 if taken else 1)
        rid = start
        while rid in taken:
            rid += 1
        return rid

    def suggest_enum_name(self, table: str, base: str) -> str:
        """Name for a copy: a number at the end goes up to the next free one, else _COPY is added."""
        match = re.search(r"[0-9]+$", base)
        if not match:
            return f"{base}_COPY"
        taken = {self.enum_name(table, rid) for rid in self.ids(table)}
        number = int(match[0])
        while True:
            number += 1
            name = f"{base[:match.start()]}{number:0{len(match[0])}d}"
            if name not in taken:
                return name

    # -- warnings (non-blocking) ---------------------------------------------------------
    def evility_refs(self, table: str, record: dict) -> list[tuple[str, int]]:
        """(where, evility id) for every learnable / unique evility a record grants."""
        out = []
        if table in ("character", "characlass"):
            for i, e in enumerate(record.get("evility") or []):
                if e.get("ID"):
                    out.append((f"evility[{i}]", e["ID"]))
        if table == "character" and record.get("uniqueEvilityID"):
            out.append(("uniqueEvilityID", record["uniqueEvilityID"]))
        if table == "job":
            for i, ri in enumerate(record.get("rankInfo") or []):
                if ri.get("learnEvilityID"):
                    out.append((f"rankInfo[{i}].learnEvilityID", ri["learnEvilityID"]))
        return out

    def warnings(self, table: str, rid: int) -> list[str]:
        record = self.get(table, rid)
        if record is None:
            return []
        out = []
        if table == "evility" and rid >= EVILITY_ID_LIMIT:
            users = [f"{t} #{r}" for t, r, p in self.referrers("evility", rid) if t in ("character", "characlass", "job")]
            text = (f"Evility ID {rid} is {EVILITY_ID_LIMIT} or higher. Learned evilities are only tracked below that (and that needs Overlord Edition V37+), "
                    "so as a learnable or unique evility it misbehaves (random shop/equip visibility, overwrites saved Evility Sets).")
            text += f" Used as learnable/unique by: {', '.join(users[:6])}." if users else " Fine only while nothing learns it."
            out.append(text)
        if table == "dungeon":
            from .stages import dungeon_problems

            out += [f"Stage list: {msg}." for msg in dungeon_problems(self, rid)]
        if table == "talk":
            out += self.talk_guide.problems(record)
        high = [(where, eid) for where, eid in self.evility_refs(table, record) if eid >= EVILITY_ID_LIMIT]
        if high:
            items = ", ".join(f"{where} = {eid}" for where, eid in high[:6])
            out.append(f"Grants evility IDs of {EVILITY_ID_LIMIT} or higher ({items}). Learnable and unique evilities must use IDs below that "
                       "or they misbehave in game; give the evility a lower ID.")
        return out

    # -- validation & saving -------------------------------------------------------------
    def problems(self, table: str, rid: int) -> list[tuple[tuple, str]]:
        record = self.get(table, rid)
        return self.schema.validate(table, record) if record is not None else []

    def save(self, items: list[tuple[str, int]]) -> SaveReport:
        report = SaveReport()
        by_table: dict[str, list[int]] = {}
        for table, rid in items:
            state = self.state(table, rid)
            if state is not None and state.dirty:
                by_table.setdefault(table, []).append(rid)
        # 1. validate everything first; nothing is written if anything fails.
        for table, rids in by_table.items():
            records = [self.get(table, rid) for rid in rids]
            for rid, record in zip(rids, records):
                for path, message in self.schema.validate(table, record):
                    if "unknown field" not in message:
                        report.errors.append(f"{table} #{rid} {path_text(path)}: {message}")
            try:
                verdicts = check_records(table, records)
            except Exception as error:  # noqa: BLE001
                report.errors.append(f"{table}: record checker failed: {error}")
                continue
            for rid, verdict in zip(rids, verdicts):
                if verdict:
                    report.errors.append(f"{table} #{rid}: rejected by the modloader structs: {verdict}")
        if report.errors:
            return report
        # 2. write.
        for table, rids in by_table.items():
            for rid in rids:
                state = self.state(table, rid)
                plan = self.mod.plan_save(table, rid, state.working)
                self.mod.apply_plan(table, plan)
                report.removed.extend(str(p) for p in plan["remove"])
                report.saved.extend((table, rid, str(path)) for path, _content in plan["writes"])
            self._refresh_table(table, rids)
        if self._pending_migration is not None and not any(
                (s := self.state(t, r)) is not None and s.dirty for t, r in self._pending_migration):
            self.mark_ids_migrated()
            self._pending_migration = None
        self.dirtyChanged.emit()
        return report

    def delete_from_mod(self, table: str, rid: int) -> SaveReport:
        """Remove every file this mod has for the record (reverts to vanilla / deletes a new record)."""
        report = SaveReport()
        plan = self.mod.plan_save(table, rid, None)
        self.mod.apply_plan(table, plan)
        report.removed.extend(str(p) for p in plan["remove"])
        self._refresh_table(table, [rid], drop_working=True)
        self.dirtyChanged.emit()
        return report

    def ids_changed(self, result) -> None:
        """Catch up after reid.apply moved records on disk. Unsaved edits to other records stay;
        the undo history goes, because it may name the old IDs."""
        self.undo.clear()
        for table, rids in result.touched.items():
            self.mod.invalidate(table)
            moves = result.moves if table == result.table else {}
            states = self._states_for(table)
            for new in moves.values():
                states.setdefault(new, RecordState(table, new))
            self._refresh_table(table, sorted(rids | set(moves.values())))
        notes = {new: self.knowledge.user_note(result.table, old) for old, new in result.moves.items()}
        if any(notes.values()):
            for old in result.moves:
                self.knowledge.set_user_note(result.table, old, "")
            for new, text in notes.items():
                self.knowledge.set_user_note(result.table, new, text)
        self.dirtyChanged.emit()

    def _refresh_table(self, table: str, rids: list[int], drop_working: bool = True) -> None:
        effective = self.mod.table(table).effective
        states = self._states_for(table)
        for rid in rids:
            state = states.get(rid)
            if state is None:
                continue
            state.saved = effective.get(rid)
            if drop_working:
                state.working = None
            if state.vanilla is None and state.saved is None and state.working is None:
                states.pop(rid)
        self._order_cache.pop(table, None)
        self._label_cache.pop(table, None)
        self._desc_cache.pop(table, None)
        self._xref = None
        self.tableChanged.emit(table)
        for rid in rids:
            self.recordChanged.emit(table, rid)

    def check_mod(self, progress=None) -> list[tuple[str, str, int | None, str]]:
        """Problems the modloader would hit: (severity, table, record id, message)."""
        out: list[tuple[str, str, int | None, str]] = []
        tables = self.mod.tables_with_files()
        for index, table in enumerate(tables):
            if progress:
                progress(index, len(tables), table)
            mod_table = self.mod.table(table)
            for f in mod_table.files:
                if f.error:
                    out.append(("error", table, f.record_id, f"{f.path.name}: {f.error} — the modloader skips this file"))
                elif f.kind == "json" and (f.path.name.endswith("_merge.json") or f.path.name.endswith("_patch.json")):
                    out.append(("warning", table, f.record_id, f"{f.path.name}: named like a patch but read as a FULL record (use '.merge.json')"))
            if table in ("character", "characlass", "job"):
                for rid, record in mod_table.effective.items():
                    high = [eid for _w, eid in self.evility_refs(table, record) if eid >= EVILITY_ID_LIMIT]
                    if high:
                        out.append(("warning", table, rid, f"learnable/unique evility ID(s) {high[:6]} are too high — they must be below {EVILITY_ID_LIMIT}"))
            for rid, files in mod_table.sources.items():
                if len(files) > 1:
                    names = ", ".join(f.path.name for f in files)
                    full = [f.path.name for f in files if f.kind == FULL]
                    if len(full) > 1:
                        out.append(("warning", table, rid, f"{len(full)} files use this ID ({', '.join(full)}); the game only sees {full[-1]}. "
                                                           "If they are different records, give one another ID in its file"))
                        continue
                    out.append(("warning", table, rid, f"{len(files)} files change this record ({names}); they apply in folder order"))
            rids = list(mod_table.effective)
            records = [mod_table.effective[r] for r in rids]
            try:
                verdicts = check_records(table, records)
            except Exception as error:  # noqa: BLE001
                out.append(("error", table, None, f"record checker failed: {error}"))
                continue
            for rid, verdict in zip(rids, verdicts):
                if verdict:
                    out.append(("error", table, rid, f"rejected by the modloader structs: {verdict}"))
        out += [("warning", "gameeffect_effect", None, f"{MOD_EFFECTS_FILE}: {e}") for e in self.knowledge.mod_effect_errors]
        if "quest" in tables:
            for rid, record in self.mod.table("quest").effective.items():
                messages = self.quest_guide.flag_problems(rid, record) if rid else []
                for side in SIDES:
                    messages += self.quest_guide.problems(side, record)
                out += [("warning", "quest", rid, message) for message in messages]
        if "talk" in tables:
            for rid, record in self.mod.table("talk").effective.items():
                out += [("warning", "talk", rid, message) for message in self.talk_guide.problems(record)]
        out += self._check_stage_variants(set(tables))
        out += self._check_complete_ids()
        out += self._check_scripts(set(tables))
        return out

    def _check_complete_ids(self) -> list[tuple[str, str, int | None, str]]:
        out: list[tuple[str, str, int | None, str]] = []
        report = self.complete_id_report()
        if not self.ids_migrated():
            counts: dict[tuple[str, int], int] = {}
            for table, rid, *_rest in report["refs"]:
                counts[(table, rid)] = counts.get((table, rid), 0) + 1
            for (table, rid), n in sorted(counts.items()):
                out.append(("warning", table, rid, f"{n} reference(s) use pre-update IDs that the Disgaea 7 Complete update "
                            "renumbered (e.g. effect types): Mod ▾ Update IDs for Disgaea 7 Complete…"))
        for table, rid, enum, new_id, name in report["moved"]:
            out.append(("warning", table, rid, f"{name}: changes {enum} by its pre-update ID; since the Complete update "
                        f"that record is ID {new_id}, so this file now changes a different record"))
        for table, rid, mine, theirs in report["collisions"]:
            out.append(("warning", table, rid, f"ID {rid} was free before the Complete update and is now the vanilla record "
                        f"{theirs or '#' + str(rid)}; this mod's {mine or 'record'} replaces it. Give it a free ID."))
        return out

    def _check_stage_variants(self, tables: set[str]) -> list[tuple[str, str, int | None, str]]:
        """How the mod's stages are reached through dungeons (see editor/stages.py)."""
        if not tables & {"stage", "dungeon"}:
            return []
        from .stages import build_families, dungeon_problems

        stage_dungeons: dict[int, list[int]] = {}
        for did in self.ids("dungeon"):
            for entry in self.get("dungeon", did).get("stage") or []:
                stage_dungeons.setdefault(entry.get("ID", 0), []).append(did)
        mod_stages = set(self.mod.table("stage").effective) if "stage" in tables else set()
        mod_dungeons = set(self.mod.table("dungeon").effective) if "dungeon" in tables else set()
        families, by_stage = build_families(self, stage_dungeons)
        out: list[tuple[str, str, int | None, str]] = []
        dids = set(mod_dungeons)
        for sid in mod_stages:
            fam = by_stage.get(sid)
            dids |= set(fam.dungeon_ids) if fam else set(stage_dungeons.get(sid, []))
        for did in sorted(dids):
            for msg in dungeon_problems(self, did):
                out.append(("warning", "dungeon", did, msg))
        for sid in sorted(mod_stages):
            if not stage_dungeons.get(sid):
                fam = by_stage.get(sid)
                what = "template row" if fam and fam.dungeon_ids else "stage"
                out.append(("info", "stage", sid, f"not in any dungeon: the game never plays this {what} "
                            "(fine for a base/template row; edits to it have no effect)"))
        return out

    # -- references ------------------------------------------------------------------
    def ref_sites(self, table: str) -> list[tuple[tuple, str]]:
        """[(steps, target table)]; steps are keys with '*' for list elements."""
        if table not in self._ref_sites:
            sites: list[tuple[tuple, str]] = []

            def walk(t: FieldType, steps: tuple, path: tuple, struct_key: str | None, spec: dict) -> None:
                if t.kind == "int" and spec.get("ref"):
                    sites.append((steps, spec["ref"]))
                elif t.is_list:
                    item_spec = dict(spec.get("item", {}))
                    if t.item.kind == "struct":
                        item_spec = spec  # specs for struct lists address their fields
                    walk(t.item, steps + ("*",), path + (0,), struct_key, item_spec if t.item.kind != "struct" else {})
                elif t.kind == "struct" and not t.is_cml:
                    for f in self.schema.structs[t.ref]:
                        fpath = path + (f.name,)
                        walk(f.type, steps + (f.name,), fpath, t.ref, self.knowledge.field_spec(table, fpath, t.ref))

            walk(self.schema.root_type(table), (), (), None, {})
            self._ref_sites[table] = sites
        return self._ref_sites[table]

    def referrers(self, table: str, rid: int) -> list[tuple[str, int, str]]:
        if self._xref is None:
            self._xref = self._build_xref()
        return self._xref.get(table, {}).get(rid, [])

    def _build_xref(self) -> dict:
        index: dict[str, dict[int, list]] = {}
        effect_meta = {r["ID"]: r for r in self.vanilla.rows("gameeffect_effect")}
        for table in self.schema.tables:
            sites = self.ref_sites(table)
            if not sites and table not in ("talk", "demo"):
                continue
            for rid in self.ids(table):
                record = self.get(table, rid)
                if table == "talk":
                    for path, value, target in self.talk_guide.refs(record):
                        if value > 0:
                            index.setdefault(target, {}).setdefault(value, []).append((table, rid, path_text(path)))
                elif table == "demo":
                    for value in self.talk_guide.demo_talks(record):
                        index.setdefault("talk", {}).setdefault(value, []).append((table, rid, "fileName (script)"))
                for steps, target in sites:
                    for path, value in _expand(record, steps, ()):
                        if isinstance(value, int) and value not in (0, -1):
                            index.setdefault(target, {}).setdefault(value, []).append((table, rid, path_text(path)))
                            # typeArg of an effect whose argType is 3 points at a gameeffect.
                            if target == "gameeffect_effect" and path and path[-1] == "type":
                                meta = effect_meta.get(value)
                                if meta and meta.get("argType") == 3:
                                    parent = get_path(record, path[:-1])
                                    arg = parent.get("typeArg")
                                    if isinstance(arg, int) and arg:
                                        index.setdefault("gameeffect", {}).setdefault(arg, []).append(
                                            (table, rid, path_text(path[:-1] + ("typeArg",)))
                                        )
        return index


    # -- Disgaea 7 Complete (Dec 2026) ID changes ------------------------------------------
    def update_remap(self) -> dict:
        """data/complete_remap.json "tables": {table: {moved: {old: new}, added: [id]}}."""
        if self._remap is None:
            try:
                self._remap = json.loads((DATA_DIR / "complete_remap.json").read_text(encoding="utf-8"))["tables"]
            except (OSError, ValueError, KeyError):
                self._remap = {}
        return self._remap

    def _marker_path(self) -> Path:
        return self.mod.mod_dir / ID_MARKER

    def ids_migrated(self) -> bool:
        """True once this mod was updated to the Complete numbering (or written for it)."""
        try:
            return json.loads(self._marker_path().read_text(encoding="utf-8")).get("idLayout") == "complete"
        except (OSError, ValueError, AttributeError):
            return False

    def mark_ids_migrated(self) -> None:
        self._write_marker({"idLayout": "complete", "note": (
            "Written by the D7 Database Editor: this mod uses Disgaea 7 Complete (Dec 2026) record IDs. "
            "Delete this file to make the editor offer the ID update again.")})

    def _marker(self) -> dict:
        try:
            marker = json.loads(self._marker_path().read_text(encoding="utf-8"))
            return marker if isinstance(marker, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_marker(self, values: dict) -> None:
        self._marker_path().write_text(json.dumps({**self._marker(), **values}, indent=1) + "\n", encoding="utf-8")

    def script_origins(self) -> dict[str, str]:
        """Scripts of the mod that started as a copy of a game script: name -> sha1 of that version."""
        origins = self._marker().get("scripts")
        return origins if isinstance(origins, dict) else {}

    def set_script_origin(self, name: str, sha1: str | None) -> None:
        origins = self.script_origins()
        if origins.get(name) == sha1:
            return
        origins.pop(name, None)
        if sha1:
            origins[name] = sha1
        self._write_marker({"scripts": dict(sorted(origins.items()))})

    def _check_scripts(self, tables: set[str]) -> list[tuple[str, str, int | str | None, str]]:
        out: list[tuple[str, str, int | str | None, str]] = []
        scripts = ModScripts(self.mod.mod_dir)
        try:
            archive = FullFS(self.game_dir / "data.dat")
        except (OSError, ValueError):
            return out
        origins = self.script_origins()
        for name, script in sorted(scripts.files.items()):
            if script.error:
                out.append(("warning", SCRIPT, name, f"{script.path.name}: {script.error}"))
            elif not script.compiled and (problem := check_syntax(script.text)):
                out.append(("error", SCRIPT, name, f"{script.path.name}, line {problem[0]}: {problem[1]}. The game cannot load it"))
            if script.hides:
                out.append(("warning", SCRIPT, name, f"{len(script.hides) + 1} files have this name; the game only sees "
                                                     f"{script.path.relative_to(self.mod.mod_dir)}"))
            path = f"{SCRIPT_ROOT}{name}.lub"
            if name in origins and path in archive and hashlib.sha1(archive.read(path)).hexdigest() != origins[name]:
                out.append(("warning", SCRIPT, name, "the game's own version changed since you copied it; compare them in the Scripts tab"))
        for table in sorted(tables & set(SCRIPT_FIELDS)):
            for rid, record in self.mod.table(table).effective.items():
                base = self.vanilla.by_id(table, self.id_field(table)).get(rid) or {}
                for field_name in SCRIPT_FIELDS[table]:
                    name = record.get(field_name)
                    if name and name != base.get(field_name) and name.casefold() not in scripts.files and f"{SCRIPT_ROOT}{name}.lub" not in archive:
                        out.append(("warning", table, rid, f"{field_name}: neither the game nor this mod has a script named {name}"))
        return out

    def complete_id_report(self) -> dict:
        """What in the mod files still uses pre-update numbering.

        refs:       [(table, rid, path, old, new, file name)]  references to records the update renumbered
        moved:      [(table, rid, enum, new id, file name)]    files that change a vanilla record by its old ID
        collisions: [(table, rid, mod enum, vanilla enum)]     new records on IDs the update gave to vanilla
        patches:    [(table, file name)]                       .patch.json files (not checked)
        """
        remap = self.update_remap()
        out = {"refs": [], "moved": [], "collisions": [], "patches": []}
        for table in self.mod.tables_with_files():
            info = remap.get(table, {})
            id_field, enum_field = self.schema.id_field(table), self.schema.enum_field(table)
            vanilla = self.vanilla.by_id(table, id_field)
            sites = [(steps, target) for steps, target in self.ref_sites(table) if remap.get(target, {}).get("moved")]
            for f in self.mod.table(table).files:
                if f.error or f.record_id is None:
                    continue
                if f.kind == PATCH:
                    out["patches"].append((table, f.path.name))
                    continue
                try:
                    body = read_json(f.path)
                except (OSError, ValueError):
                    continue
                rid = f.record_id
                stem = parse_stem(f.path.name.split(".")[0])
                old_id = body.get(id_field) if f.kind == FULL else stem
                if isinstance(old_id, int) and str(old_id) in info.get("moved", {}):
                    new_id = info["moved"][str(old_id)]
                    old_enum = (vanilla.get(new_id) or {}).get(enum_field, "") if enum_field else ""
                    named = body.get(enum_field) if f.kind == FULL else f.path.name
                    if old_enum and isinstance(named, str) and old_enum in named:
                        out["moved"].append((table, rid, old_enum, new_id, f.path.name))
                if f.kind == FULL and str(rid) in info.get("added", {}):
                    row = vanilla.get(rid) or {}
                    if not enum_field or body.get(enum_field) != row.get(enum_field):
                        out["collisions"].append((table, rid, body.get(enum_field, "") if enum_field else "",
                                                  row.get(enum_field, "") if enum_field else ""))
                for steps, target in sites:
                    moved = remap[target]["moved"]
                    for path, value in _expand(body, steps, ()):
                        if isinstance(value, int) and not isinstance(value, bool) and str(value) in moved:
                            out["refs"].append((table, rid, path, value, moved[str(value)], f.path.name))
                value_types = remap.get("value_types", {}).get("moved", {})
                effects = body.get("effect") if isinstance(body, dict) else None
                for i, entry in enumerate(effects if isinstance(effects, list) else []):
                    value = entry.get("value") if isinstance(entry, dict) else None
                    vt = value.get("type") if isinstance(value, dict) else None
                    if isinstance(vt, int) and str(vt) in value_types:
                        out["refs"].append((table, rid, ("effect", i, "value", "type"), vt, value_types[str(vt)], f.path.name))
                for path, value, target in self._effect_arg_refs(body, value_types):
                    moved = remap.get(target, {}).get("moved", {})
                    key = str(int(value)) if isinstance(value, (int, float)) and float(value).is_integer() else None
                    if key in moved:
                        new_id = moved[key]
                        out["refs"].append((table, rid, path, value, float(new_id) if isinstance(value, float) else new_id,
                                            f.path.name))
        return out

    def _effect_arg_refs(self, body: dict, value_types: dict | None = None):
        """(path, value, table) for value.arg / cond.arg entries that effects.yaml says hold record IDs
        (e.g. charafeature IDs of value types 9-16 and conditions 5-7). `value_types` maps the
        body's (pre-update) value.type codes to the current ones that effects.yaml describes."""
        effects = body.get("effect") if isinstance(body, dict) else None
        if not isinstance(effects, list):
            return
        sections = {"value": self.knowledge.effect_section("value_types"), "cond": self.knowledge.effect_section("conditions")}

        def specs(info: dict, count: int):
            args = [a if isinstance(a, dict) else {} for a in (info.get("args") or [])]
            rest = info.get("rest") if isinstance(info.get("rest"), dict) else {}
            return [(args[i] if i < len(args) else rest) for i in range(count)]

        for i, entry in enumerate(effects):
            if not isinstance(entry, dict):
                continue
            blocks = [(("effect", i, "value"), entry.get("value"), "value")]
            blocks += [(("effect", i, "cond", j), c, "cond") for j, c in enumerate(entry.get("cond") or [])]
            for base, block, kind in blocks:
                if not isinstance(block, dict) or not isinstance(block.get("arg"), list):
                    continue
                code = block.get("type")
                if kind == "value" and value_types and str(code) in value_types:
                    code = value_types[str(code)]
                info = sections[kind].get(code, {}) or {}
                for j, spec in enumerate(specs(info, len(block["arg"]))):
                    value = block["arg"][j]
                    if spec.get("ref") and isinstance(value, (int, float)) and not isinstance(value, bool):
                        yield base + ("arg", j), value, spec["ref"]

    def apply_complete_refs(self, refs: list) -> int:
        """Renumber the given references (from complete_id_report) as one undo step.
        The mod is marked as migrated when these records are saved."""
        count = 0
        self.undo.beginMacro("Update IDs for Disgaea 7 Complete")
        try:
            for table, rid, path, old, new, _name in refs:
                record = self.get(table, rid)
                if record is not None and get_path(record, path) == old:
                    self.set_value(table, rid, path, new, f"{table} #{rid} {path_text(path)}: {old} -> {new}")
                    count += 1
        finally:
            self.undo.endMacro()
        self._pending_migration = {(t, r) for t, r, *_rest in refs}
        return count


# Fixed lists the Disgaea 7 Complete update (Dec 2026) made longer: (old length, how to
# upgrade a record written for the old layout). Checked against vanilla old vs new data.
def _voice_table(old: list) -> list:
    # New voice situation slot at index 40 (vanilla *_0053 lines); old [40] moved to [41].
    return old[:40] + [0] + old[40:]


def _copy_en(old: list) -> list:
    # Per-language lists gained a 7th entry for Spanish; vanilla mostly repeats English (1).
    return old + [copy.deepcopy(old[1])]


ARRAY_UPGRADES = {
    ("voice", "table"): (41, _voice_table),
    ("icon", "drawInfo"): (6, _copy_en),
    ("anime", "bank"): (6, _copy_en),
}


def _upgrade_arrays(table: str, record: dict) -> bool:
    changed = False
    for (tbl, field_name), (old_len, upgrade) in ARRAY_UPGRADES.items():
        value = record.get(field_name) if tbl == table and isinstance(record, dict) else None
        if isinstance(value, list) and len(value) == old_len:
            record[field_name] = upgrade(value)
            changed = True
    return changed


def _expand(value, steps: tuple, path: tuple):
    if not steps:
        yield path, value
        return
    head, rest = steps[0], steps[1:]
    if head == "*":
        if isinstance(value, list):
            for index, item in enumerate(value):
                yield from _expand(item, rest, path + (index,))
    elif isinstance(value, dict) and head in value:
        yield from _expand(value[head], rest, path + (head,))


class _RemoveUnsavedCommand(QUndoCommand):
    def __init__(self, session: Session, table: str, rid: int, record: dict):
        super().__init__(f"Discard new {table} #{rid}")
        self.inner = CreateRecordCommand(session, table, rid, record)

    def redo(self) -> None:
        self.inner.undo()

    def undo(self) -> None:
        self.inner.redo()


__all__ = ["Session", "RecordState", "SaveReport", "VANILLA", "MODDED", "NEW", "LANGUAGES", "pattern_of"]
