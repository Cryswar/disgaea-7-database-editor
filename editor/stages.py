# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage model for the stage editor: how a stage's rows hang together, who shares
which row, and copy-on-write edits.

Row chain (all verified on the vanilla tables):

  stage.placementBattleID ──► placement_battle GROUP row (groupList = unit row IDs)
  stage.placementEnemyBasePanelID[k] ──► GROUP row: [panel row, spawn row, spawn row, …]
  unit row (placement_battle, groupList == [0]): posX/posZ = map cell, rotY,
      isGiant/giantIndex (giants stand at map.giantInfo[giantIndex]),
      characterId ──► placement_character (level, AI, equipment, evilities, …)
      placement_character.characterId ──► character

Vanilla shares rows heavily (one group serves a stage and its harder copy; one
loadout serves several units), so an edit "for this unit only" first copies every
shared row on the path stage → group → unit → loadout and repoints the copies.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field

STAGE, PB, PC, TOWN = "stage", "placement_battle", "placement_character", "placement_town"
GEO = "geopanel"
GEO_SIZE = 32
WATCHED = {STAGE, PB, PC, TOWN, GEO, "dungeon", "area", "map"}

# Scope of edits made in the stage editor.
SCOPE_FAMILY = "family"  # edit rows shared by this stage's variants; copy rows used elsewhere
SCOPE_SLOT = "slot"  # copy shared rows so only this stage / unit changes
SCOPE_ALL = "all"  # edit the shared rows in place

DIFFICULTY_NAMES = {0: "Normal", 1: "Carnage"}


@dataclass(frozen=True)
class GroupRef:
    """How a stage points at a group: ('main', 0) or ('base', k)."""

    kind: str
    index: int = 0

    def label(self) -> str:
        return "enemy group" if self.kind == "main" else f"enemy base panel {self.index + 1}"


@dataclass
class Slot:
    """One entry of a group's groupList, resolved down to the character."""

    ref: GroupRef
    group_id: int
    index: int
    unit_id: int
    unit: dict | None
    pc_id: int = 0
    pc: dict | None = None
    chara_id: int = 0
    chara: dict | None = None
    role: str = "unit"  # unit | panel | spawn

    @property
    def key(self) -> tuple:
        return (self.ref.kind, self.ref.index, self.index)

    @property
    def pos(self) -> tuple[int, int]:
        unit = self.unit or {}
        return unit.get("posX", 0), unit.get("posZ", 0)


@dataclass
class StageLayout:
    stage_id: int
    stage: dict
    map_row: dict | None
    groups: list[tuple[GroupRef, int]] = field(default_factory=list)
    slots: list[Slot] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    def slot(self, key: tuple) -> Slot | None:
        return next((s for s in self.slots if s.key == key), None)

    @property
    def map_units(self) -> list[Slot]:
        """Slots drawn on the map (units and base panels; spawn queues ride on their panel)."""
        return [s for s in self.slots if s.role != "spawn"]


class StageIndex:
    """Reverse indexes over the current (unsaved-inclusive) records. Rebuilt lazily."""

    def __init__(self, session):
        self.session = session
        self._dirty = True
        session.recordChanged.connect(self._changed)
        session.tableChanged.connect(lambda table: self._changed(table, 0))
        session.loaded.connect(self.invalidate)

    def _changed(self, table: str, _rid: int) -> None:
        if table in WATCHED:
            self._dirty = True

    def invalidate(self) -> None:
        self._dirty = True

    def _build(self) -> None:
        if not self._dirty:
            return
        s = self.session
        self.group_refs: dict[int, list[tuple[int, GroupRef]]] = {}
        for sid in s.ids(STAGE):
            stage = s.get(STAGE, sid)
            gid = stage.get("placementBattleID", 0)
            if gid:
                self.group_refs.setdefault(gid, []).append((sid, GroupRef("main")))
            for k, gid in enumerate(stage.get("placementEnemyBasePanelID") or []):
                if gid:
                    self.group_refs.setdefault(gid, []).append((sid, GroupRef("base", k)))
        self.unit_refs: dict[int, list[tuple[int, int]]] = {}
        self.pc_refs: dict[int, list[tuple[str, int]]] = {}
        for rid in s.ids(PB):
            row = s.get(PB, rid)
            members = row.get("groupList") or []
            if members != [0] and any(members):
                for i, uid in enumerate(members):
                    self.unit_refs.setdefault(uid, []).append((rid, i))
            elif row.get("characterId"):
                self.pc_refs.setdefault(row["characterId"], []).append((PB, rid))
        for rid in s.ids(TOWN):
            row = s.get(TOWN, rid)
            if row.get("characterId"):
                self.pc_refs.setdefault(row["characterId"], []).append((TOWN, rid))
        self.geo_refs: dict[int, list[int]] = {}
        for sid in s.ids(STAGE):
            gid = s.get(STAGE, sid).get("geoPanelID", 0)
            if gid:
                self.geo_refs.setdefault(gid, []).append(sid)
        self.stage_dungeons: dict[int, list[int]] = {}
        for did in s.ids("dungeon"):
            for entry in s.get("dungeon", did).get("stage") or []:
                self.stage_dungeons.setdefault(entry.get("ID", 0), []).append(did)
        self.families, self.family_by_stage = build_families(s, self.stage_dungeons)
        self._dirty = False

    # -- queries -------------------------------------------------------------------
    def stages_of_group(self, gid: int) -> set[int]:
        self._build()
        return {sid for sid, _ref in self.group_refs.get(gid, [])}

    def group_ref_count(self, gid: int) -> int:
        self._build()
        return len(self.group_refs.get(gid, []))

    def groups_of_unit(self, uid: int) -> list[tuple[int, int]]:
        self._build()
        return self.unit_refs.get(uid, [])

    def stages_of_unit(self, uid: int) -> set[int]:
        out: set[int] = set()
        for gid, _i in self.groups_of_unit(uid):
            out |= self.stages_of_group(gid)
        return out

    def users_of_pc(self, pc_id: int) -> list[tuple[str, int]]:
        self._build()
        return self.pc_refs.get(pc_id, [])

    def stages_of_pc(self, pc_id: int) -> set[int]:
        out: set[int] = set()
        for table, rid in self.users_of_pc(pc_id):
            if table == PB:
                out |= self.stages_of_unit(rid)
        return out

    def stages_of_geopanel(self, gid: int) -> list[int]:
        self._build()
        return self.geo_refs.get(gid, [])

    def dungeons_of(self, stage_id: int) -> list[int]:
        self._build()
        return self.stage_dungeons.get(stage_id, [])

    def family(self, stage_id: int) -> "Family | None":
        self._build()
        return self.family_by_stage.get(stage_id)

    def family_stages(self, stage_id: int) -> set[int]:
        fam = self.family(stage_id)
        return set(fam.stage_ids) if fam else {stage_id}

    def all_families(self) -> list["Family"]:
        self._build()
        return self.families


# -- stage variants -------------------------------------------------------------------------
# The game never picks a stage row directly: the stage list shows one entry per DUNGEON,
# and CStageData::getCurrentStage (0x140345d50) plays the first dungeon.stage[] entry
# whose conditions pass:
#   clearCount  : entry applies while the dungeon's clear count <= clearCount (-1 = always)
#   condOnFlag  : all of these game flags on;  condOffFlag: none of them on
#   isFirstTimeConfiguration: only the Cheat Shop's "Back to Square One" reads it (it plays
#                 the first entry with it set; with none set the dungeon disappears)
# Clears are found through stage.areaID -> that area's dungeons (findDungeonIdByStageId),
# so a stage whose areaID differs from its dungeon's never counts a clear.
# Vanilla: dungeon difficulty 0 = Normal, 1 = Carnage, each [{_01, 0, 1}, {_02, -1, 0}];
# the _00 rows are templates no dungeon lists (refID only records what a row was copied
# from; nothing in the exe reads it).


@dataclass
class Variant:
    stage_id: int
    dungeon_id: int = 0  # 0 = not in any dungeon
    entry: int = 0
    difficulty: int = 0
    role: str = ""  # short label: "first clear", "repeat", "every clear", "template", …
    reachable: bool = True

    @property
    def label(self) -> str:
        if not self.dungeon_id:
            return self.role
        return f"{difficulty_name(self.difficulty)} · {self.role}"


@dataclass
class Family:
    """A stage and its variants: stages linked by a dungeon or by refID."""

    stage_ids: list[int]
    dungeon_ids: list[int]
    variants: list[Variant]
    name_stage: int  # stage whose name names the family
    area_id: int

    def variant(self, stage_id: int) -> Variant | None:
        return next((v for v in self.variants if v.stage_id == stage_id), None)


def difficulty_name(value: int) -> str:
    return DIFFICULTY_NAMES.get(value, f"Difficulty {value}")


def entry_roles(entries: list[dict]) -> list[tuple[str, bool]]:
    """(role label, reachable) for each dungeon.stage entry."""
    out = []
    shadowed = False  # an earlier unconditional "always" entry hides the rest
    n = len(entries)
    for i, e in enumerate(entries):
        cap = e.get("clearCount", -1)
        flags = bool(e.get("condOnFlag") or e.get("condOffFlag"))
        if cap is None or cap < 0:
            if n == 1:
                role = "every clear"
            elif i == 0:
                role = "always"
            else:
                role = "repeat" if i == n - 1 and entries[i - 1].get("clearCount", -1) == 0 else "after that"
        elif cap == 0:
            role = "first clear"
        else:
            role = f"until cleared {cap + 1}×"
        if flags:
            role += " (flag-gated)"
        out.append((role, not shadowed))
        if (cap is None or cap < 0) and not flags:
            shadowed = True
    return out


def build_families(session, stage_dungeons: dict[int, list[int]]) -> tuple[list[Family], dict[int, Family]]:
    parent: dict[int, int] = {}

    def find(x: int) -> int:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    stage_ids = set(session.ids(STAGE))
    for sid in stage_ids:
        ref = session.get(STAGE, sid).get("refID", -1)
        if ref in stage_ids and ref != sid:
            union(sid, ref)
    dungeons = {did: session.get("dungeon", did) for did in session.ids("dungeon")}
    for did, d in dungeons.items():
        sids = [e.get("ID", 0) for e in d.get("stage") or [] if e.get("ID", 0) in stage_ids]
        for other in sids[1:]:
            union(sids[0], other)
    members: dict[int, list[int]] = {}
    for sid in session.ids(STAGE):
        members.setdefault(find(sid), []).append(sid)
    families: list[Family] = []
    by_stage: dict[int, Family] = {}
    for root, sids in members.items():
        fam_set = set(sids)
        dids = sorted({d for s in sids for d in stage_dungeons.get(s, [])},
                      key=lambda d: (dungeons[d].get("difficulty", 0), d))
        if not dids and len(sids) < 2:
            continue  # a lone stage outside any dungeon (towns, Item World, …)
        variants: list[Variant] = []
        seen: set[int] = set()
        for did in dids:
            entries = dungeons[did].get("stage") or []
            for i, (e, (role, reach)) in enumerate(zip(entries, entry_roles(entries))):
                sid = e.get("ID", 0)
                if sid not in fam_set:
                    continue
                variants.append(Variant(sid, did, i, dungeons[did].get("difficulty", 0), role, reach))
                seen.add(sid)
        for sid in sids:
            if sid not in seen:
                refd = any(session.get(STAGE, o).get("refID") == sid for o in sids if o != sid)
                variants.append(Variant(sid, role="template · never played" if refd else "not in any dungeon · never played",
                                        reachable=False))
        played = [v.stage_id for v in variants if v.dungeon_id]
        name_stage = played[0] if played else sids[0]
        area = dungeons[dids[0]].get("areaID", 0) if dids else session.get(STAGE, name_stage).get("areaID", 0)
        fam = Family(sorted(sids), dids, variants, name_stage, area)
        families.append(fam)
        for sid in sids:
            by_stage[sid] = fam
    return families, by_stage


def dungeon_problems(session, did: int) -> list[str]:
    """Why a dungeon's stage list would misbehave in game (empty = fine)."""
    d = session.get("dungeon", did)
    if d is None:
        return []
    entries = d.get("stage") or []
    out = []
    if not entries:
        return ["has no stage entries, so it never appears in the stage list"]
    for i, e in enumerate(entries):
        sid = e.get("ID", 0)
        stage = session.get(STAGE, sid)
        if stage is None:
            out.append(f"entry {i + 1} points at stage {sid}, which does not exist")
        elif stage.get("areaID") != d.get("areaID"):
            out.append(f"stage {sid} has areaID {stage.get('areaID')} but its dungeon is in area {d.get('areaID')}: "
                       "the game finds a stage's dungeon through its area, so clears never count and the "
                       "first-clear version repeats forever")
    if not any((e.get("clearCount", -1) is None or e.get("clearCount", -1) < 0) for e in entries):
        top = max(e.get("clearCount", 0) for e in entries)
        out.append(f"no entry has clearCount -1: after {top + 1} clear(s) no entry matches and the stage disappears "
                   "from the list (give the last entry clearCount -1)")
    if not any(e.get("isFirstTimeConfiguration") for e in entries):
        out.append("no entry has isFirstTimeConfiguration 1: with the Cheat Shop's \"Back to Square One\" on, "
                   "the stage disappears from the list")
    for i, (_role, reach) in enumerate(entry_roles(entries)):
        if not reach:
            out.append(f"entry {i + 1} (stage {entries[i].get('ID', 0)}) never plays: an earlier entry with "
                       "clearCount -1 and no flags always matches first")
    return out


def family_problems(session, fam: Family) -> list[tuple[str, int, str]]:
    """(table, id, message) for every problem in a stage family."""
    out = [("dungeon", did, msg) for did in fam.dungeon_ids for msg in dungeon_problems(session, did)]
    return out


def family_notes(session, fam: Family) -> list[str]:
    """Informational differences between played variants (not errors)."""
    played = [v for v in fam.variants if v.dungeon_id and v.reachable]
    groups: dict[int, list[Variant]] = {}
    for v in played:
        groups.setdefault(session.get(STAGE, v.stage_id).get("placementBattleID", 0), []).append(v)
    if len(groups) > 1:
        parts = [f"{gid}: " + ", ".join(v.label for v in vs) for gid, vs in groups.items()]
        return ["variants use different enemy groups (" + "; ".join(parts) + ")"]
    return []


# -- layout -----------------------------------------------------------------------------
def group_members(session, gid: int) -> list[int]:
    row = session.get(PB, gid) if gid else None
    members = (row or {}).get("groupList") or []
    return [] if members == [0] else list(members)


def layout(session, stage_id: int) -> StageLayout | None:
    stage = session.get(STAGE, stage_id)
    if stage is None:
        return None
    map_row = session.get("map", stage.get("mapID", 0))
    out = StageLayout(stage_id, stage, map_row)
    refs = [(GroupRef("main"), stage.get("placementBattleID", 0))]
    refs += [(GroupRef("base", k), gid) for k, gid in enumerate(stage.get("placementEnemyBasePanelID") or [])]
    for ref, gid in refs:
        if not gid:
            continue
        out.groups.append((ref, gid))
        if session.get(PB, gid) is None:
            out.problems.append(f"{ref.label()} {gid} does not exist in placement_battle")
            continue
        for index, uid in enumerate(group_members(session, gid)):
            unit = session.get(PB, uid)
            role = "unit" if ref.kind == "main" else ("panel" if index == 0 else "spawn")
            slot = Slot(ref, gid, index, uid, unit, role=role)
            if unit is None:
                out.problems.append(f"{ref.label()}: unit row {uid} does not exist")
            else:
                slot.pc_id = unit.get("characterId", 0)
                slot.pc = session.get(PC, slot.pc_id)
                if slot.pc is None:
                    out.problems.append(f"unit {uid}: loadout {slot.pc_id} does not exist")
                else:
                    slot.chara_id = slot.pc.get("characterId", 0)
                    slot.chara = session.get("character", slot.chara_id)
            out.slots.append(slot)
    return out


def spawns_of(lay: StageLayout, panel: Slot) -> list[Slot]:
    return [s for s in lay.slots if s.role == "spawn" and s.ref == panel.ref]


# -- geo panels ---------------------------------------------------------------------------
def geo_cells(session, gid: int) -> dict[tuple[int, int], int]:
    """{(x, z): colour} of a geopanel layout (mask[z].data[x]); colour 0 cells are left out."""
    row = session.get(GEO, gid) if gid else None
    out: dict[tuple[int, int], int] = {}
    for z, mask_row in enumerate((row or {}).get("mask") or []):
        for x, value in enumerate(mask_row.get("data") or []):
            if value:
                out[(x, z)] = value
    return out


def empty_mask() -> list[dict]:
    return [{"data": [0] * GEO_SIZE} for _ in range(GEO_SIZE)]


# -- summaries ---------------------------------------------------------------------------
def unit_title(session, slot: Slot) -> str:
    """'Orc · Rank 1 · Lv 10' style one-liner."""
    if slot.pc is None:
        return f"unit {slot.unit_id} (no loadout)"
    pc = slot.pc
    name = session.cml(pc.get("name") or {}) if isinstance(pc.get("name"), dict) else ""
    chara = slot.chara or {}
    base = session.label("character", slot.chara_id) if slot.chara else f"character {slot.chara_id}"
    parts = [name or base]
    if name and base and name != base:
        parts.append(base)
    rank = chara.get("charaRank", 0)
    if rank and rank > 1:
        parts.append(f"Rank {rank}")
    parts.append(f"Lv {pc.get('level', 0)}")
    return " · ".join(parts)


def is_geo_symbol(slot: Slot) -> bool:
    return bool(slot.chara) and slot.chara.get("enumName", "") == "CHARA_GEO_SYMBOL"


def is_object(slot: Slot) -> bool:
    enum = (slot.chara or {}).get("enumName", "")
    return enum.startswith("CHARA_OBJECT_") or is_geo_symbol(slot)


# -- copy-on-write -------------------------------------------------------------------------
class StageEditor:
    """Edits a stage's rows, copying shared rows first when the scope is SCOPE_SLOT.

    Every public method is one undo step (QUndoStack macro)."""

    def __init__(self, session, index: StageIndex):
        self.session, self.index = session, index
        self.scope = SCOPE_FAMILY

    # helpers
    def _macro(self, text: str):
        session = self.session

        class _Macro:
            def __enter__(self_inner):
                session.undo.beginMacro(text)

            def __exit__(self_inner, *exc):
                session.undo.endMacro()
                return False

        return _Macro()

    def unique_enum(self, table: str, enum: str) -> str:
        base = re.sub(r"(_MOD\d+)+$", "", enum or table.upper())
        taken = {self.session.enum_name(table, rid) for rid in self.session.ids(table)}
        n = 1
        while f"{base}_MOD{n}" in taken:
            n += 1
        return f"{base}_MOD{n}"

    def clone(self, table: str, rid: int, near: int | None = None) -> int:
        session = self.session
        record = copy.deepcopy(session.get(table, rid))
        new_id = session.suggest_id(table, near if near is not None else rid)
        enum_field = session.schema.enum_field(table)
        enum = self.unique_enum(table, record.get(enum_field, "")) if enum_field else None
        session.create_record(table, new_id, record, enum)
        return new_id

    def _outside(self, stage_id: int, stages: set[int]) -> bool:
        """True when `stages` includes one the current scope must not change."""
        if self.scope == SCOPE_ALL:
            return False
        mine = self.index.family_stages(stage_id) if self.scope == SCOPE_FAMILY else {stage_id}
        return bool(set(stages) - mine)

    def _set_stage_ref(self, stage_id: int, ref: GroupRef, gid: int) -> None:
        if ref.kind == "main":
            self.session.set_value(STAGE, stage_id, ("placementBattleID",), gid)
        else:
            self.session.set_value(STAGE, stage_id, ("placementEnemyBasePanelID", ref.index), gid)

    def _group_id(self, stage_id: int, ref: GroupRef) -> int:
        stage = self.session.get(STAGE, stage_id)
        if ref.kind == "main":
            return stage.get("placementBattleID", 0)
        ids = stage.get("placementEnemyBasePanelID") or []
        return ids[ref.index] if ref.index < len(ids) else 0

    # isolation steps (call inside a macro)
    def own_group(self, stage_id: int, ref: GroupRef) -> int:
        """The group this stage reference uses, copied first if anything else uses it."""
        gid = self._group_id(stage_id, ref)
        if self.scope == SCOPE_ALL or not gid:
            return gid
        if self.scope == SCOPE_FAMILY:
            if self._outside(stage_id, self.index.stages_of_group(gid)):
                gid = self.clone(PB, gid)
                self._set_stage_ref(stage_id, ref, gid)
            return gid
        if self.index.group_ref_count(gid) > 1:
            gid = self.clone(PB, gid)
            self._set_stage_ref(stage_id, ref, gid)
        return gid

    def own_unit(self, stage_id: int, ref: GroupRef, index: int, whole_stage: bool = False) -> int:
        """The unit row at groupList[index], copied first if anything else uses it.

        whole_stage: only copy when another *stage* uses the row, and then repoint every
        occurrence in this group (keeps a base panel's repeated spawn rows together)."""
        gid = self.own_group(stage_id, ref)
        members = group_members(self.session, gid)
        uid = members[index]
        if self.scope == SCOPE_ALL:
            return uid
        if self.scope == SCOPE_FAMILY:
            if self._outside(stage_id, self.index.stages_of_unit(uid)):
                old, uid = uid, self.clone(PB, uid)
                if whole_stage:
                    self.session.set_value(PB, gid, ("groupList",), [uid if m == old else m for m in members])
                else:
                    self.session.set_value(PB, gid, ("groupList", index), uid)
            return uid
        if whole_stage:
            if self.index.stages_of_unit(uid) - {stage_id}:
                old, uid = uid, self.clone(PB, uid)
                self.session.set_value(PB, gid, ("groupList",), [uid if m == old else m for m in members])
            return uid
        if len(self.index.groups_of_unit(uid)) > 1:
            uid = self.clone(PB, uid)
            self.session.set_value(PB, gid, ("groupList", index), uid)
        return uid

    def own_loadout(self, stage_id: int, ref: GroupRef, index: int) -> int:
        uid = self.own_unit(stage_id, ref, index)
        pc_id = self.session.get(PB, uid).get("characterId", 0)
        if self.scope == SCOPE_ALL or not pc_id:
            return pc_id
        if self.scope == SCOPE_FAMILY:
            users = self.index.users_of_pc(pc_id)
            if any(t != PB for t, _r in users) or self._outside(stage_id, self.index.stages_of_pc(pc_id)):
                pc_id = self.clone(PC, pc_id)
                self.session.set_value(PB, uid, ("characterId",), pc_id)
            return pc_id
        if len(self.index.users_of_pc(pc_id)) > 1:
            pc_id = self.clone(PC, pc_id)
            self.session.set_value(PB, uid, ("characterId",), pc_id)
        return pc_id

    # public edits
    def edit_unit(self, stage_id: int, slot: Slot, path: tuple, value, text: str = "") -> int:
        with self._macro(text or f"Edit unit {path[-1] if path else ''}"):
            uid = self.own_unit(stage_id, slot.ref, slot.index)
            self.session.set_value(PB, uid, path, value)
        return uid

    def edit_loadout(self, stage_id: int, slot: Slot, path: tuple, value, text: str = "") -> int:
        with self._macro(text or f"Edit loadout {path[-1] if path else ''}"):
            pc_id = self.own_loadout(stage_id, slot.ref, slot.index)
            self.session.set_value(PC, pc_id, path, value)
        return pc_id

    def move_unit(self, stage_id: int, slot: Slot, x: int, z: int) -> None:
        with self._macro(f"Move unit to ({x}, {z})"):
            uid = self.own_unit(stage_id, slot.ref, slot.index)
            self.session.set_value(PB, uid, ("posX",), x)
            self.session.set_value(PB, uid, ("posZ",), z)
            if slot.role == "panel":
                # Spawned units start on their panel.
                gid = self._group_id(stage_id, slot.ref)
                for i in range(1, len(group_members(self.session, gid))):
                    sid = self.own_unit(stage_id, slot.ref, i, whole_stage=True)
                    self.session.set_value(PB, sid, ("posX",), x)
                    self.session.set_value(PB, sid, ("posZ",), z)

    def add_unit(self, stage_id: int, x: int, z: int, template: Slot | None = None, chara_id: int | None = None) -> tuple[GroupRef, int]:
        """New unit + loadout rows (copied from `template` if given) appended to the main group."""
        session = self.session
        ref = GroupRef("main")
        with self._macro("Add unit"):
            gid = self._group_id(stage_id, ref)
            if not gid:
                gid = self.new_group(stage_id)
            else:
                gid = self.own_group(stage_id, ref)
            if template is not None and template.pc is not None:
                pc = copy.deepcopy(template.pc)
            else:
                pc = session.schema.default_record(PC)
                pc.update({"level": 1, "npcType": 1, "aiType": 401, "magicAttribute": -1, "geoColor": 0,
                           "actList": [0], "evilityList": [0], "feature": [145]})
            if chara_id is not None:
                pc["characterId"] = chara_id
            near_pc = template.pc_id if template is not None and template.pc_id else None
            pc_id = session.suggest_id(PC, near_pc)
            stage_enum = session.enum_name(STAGE, stage_id).replace("STAGE_ID_", "")
            session.create_record(PC, pc_id, pc, self.unique_enum(PC, f"PLACEMENT_CHARACTER_{stage_enum}"))
            if template is not None and template.unit is not None:
                unit = copy.deepcopy(template.unit)
            else:
                unit = session.schema.default_record(PB)
                unit.update({"groupList": [0], "hitRadius": 0.45, "sensorRadius": 0.8, "activateRadius": 0.45})
            unit.update({"posX": x, "posZ": z, "characterId": pc_id, "isGiant": 0, "giantIndex": 0})
            uid = session.suggest_id(PB, template.unit_id if template is not None else None)
            session.create_record(PB, uid, unit, self.unique_enum(PB, f"PLACEMENT_BATTLE_{stage_enum}"))
            members = group_members(session, gid) + [uid]
            session.set_value(PB, gid, ("groupList",), members)
        return ref, len(members) - 1

    def new_group(self, stage_id: int) -> int:
        session = self.session
        group = session.schema.default_record(PB)
        group["groupList"] = [0]
        gid = session.suggest_id(PB, 500000000 + stage_id * 10)
        stage_enum = session.enum_name(STAGE, stage_id).replace("STAGE_ID_", "")
        session.create_record(PB, gid, group, self.unique_enum(PB, f"PLACEMENT_GROUP_{stage_enum}"))
        session.set_value(STAGE, stage_id, ("placementBattleID",), gid)
        return gid

    def remove_slot(self, stage_id: int, slot: Slot) -> list[tuple[str, int]]:
        """Take the unit out of the stage's group. Rows that this leaves unused and that
        only exist in the mod are cleaned up too: unsaved ones are dropped (undoable),
        saved ones are returned so the caller can offer to delete their files."""
        session = self.session
        if slot.role == "panel":
            gid0 = self._group_id(stage_id, slot.ref)
            removed_units = group_members(session, gid0)
        else:
            removed_units = [slot.unit_id]
        with self._macro("Remove unit from stage"):
            gid = self.own_group(stage_id, slot.ref)
            members = group_members(session, gid)
            if slot.role == "panel":
                members = []  # the whole base panel (its spawn queue goes with it)
            elif 0 <= slot.index < len(members):
                members.pop(slot.index)
            session.set_value(PB, gid, ("groupList",), members or [0])
            self.index.invalidate()
            saved_orphans: list[tuple[str, int]] = []
            for uid in dict.fromkeys(removed_units):
                unit = session.get(PB, uid)
                if unit is None or self.index.groups_of_unit(uid):
                    continue
                pc_id = unit.get("characterId", 0)
                self._drop_if_mod_only(PB, uid, saved_orphans)
                self.index.invalidate()
                gone = {rid for table, rid in saved_orphans if table == PB}
                users = [u for u in self.index.users_of_pc(pc_id) if not (u[0] == PB and u[1] in gone)] if pc_id else []
                if pc_id and not users:
                    self._drop_if_mod_only(PC, pc_id, saved_orphans)
        return saved_orphans

    def _drop_if_mod_only(self, table: str, rid: int, saved: list) -> None:
        state = self.session.state(table, rid)
        if state is None or state.vanilla is not None:
            return  # vanilla rows stay (unreferenced vanilla rows are harmless)
        if state.saved is None:
            self.session.discard(table, rid)  # unsaved new record: undoable removal
        else:
            saved.append((table, rid))

    # giants (Jumbified units stand on one of the map's 4 giant spots, map.giantInfo)
    def stages_of_map(self, map_id: int) -> list[int]:
        s = self.session
        return [sid for sid in s.ids(STAGE) if s.get(STAGE, sid).get("mapID") == map_id]

    def own_map(self, stage_id: int) -> int:
        """The stage's map row, copied first (same .ced file) if other stages use it."""
        session = self.session
        mid = session.get(STAGE, stage_id).get("mapID", 0)
        if not mid or session.get("map", mid) is None:
            return 0
        if self._outside(stage_id, set(self.stages_of_map(mid))):
            mid = self.clone("map", mid)
            session.set_value(STAGE, stage_id, ("mapID",), mid)
        return mid

    def set_giant_spot(self, stage_id: int, index: int, x: int, z: int, rot: int | None = None) -> int:
        with self._macro(f"Move giant spot {index + 1} to ({x}, {z})"):
            mid = self.own_map(stage_id)
            if not mid:
                return 0
            info = copy.deepcopy(self.session.get("map", mid).get("giantInfo") or [])
            while len(info) < 4:
                info.append({"deployPosX": 0, "deployPosZ": 0, "deployRot": 0})
            info[index]["deployPosX"], info[index]["deployPosZ"] = x, z
            if rot is not None:
                info[index]["deployRot"] = rot
            self.session.set_value("map", mid, ("giantInfo",), info)
        return mid

    @staticmethod
    def giant_spot_set(map_row: dict | None, index: int) -> bool:
        info = (map_row or {}).get("giantInfo") or []
        if index >= len(info):
            return False
        g = info[index]
        return bool(g.get("deployPosX") or g.get("deployPosZ") or g.get("deployRot"))

    def free_giant_index(self, lay: StageLayout, slot: Slot | None = None) -> int:
        """A giant spot no other Jumbified unit of this stage uses (set spots first)."""
        used = {(s.unit or {}).get("giantIndex", 0) for s in lay.slots
                if s is not slot and s.role != "spawn" and (s.unit or {}).get("isGiant")}
        order = sorted(range(4), key=lambda i: (i in used, not self.giant_spot_set(lay.map_row, i), i))
        return order[0]

    def set_giant(self, stage_id: int, slot: Slot, index: int | None) -> None:
        """Jumbify the unit on giant spot `index` (None = make it normal size again).
        An unset spot is placed at the unit's current cell."""
        with self._macro("Jumbify unit" if index is not None else "Un-Jumbify unit"):
            uid = self.own_unit(stage_id, slot.ref, slot.index)
            if index is None:
                self.session.set_value(PB, uid, ("isGiant",), 0)
                return
            self.session.set_value(PB, uid, ("isGiant",), 1)
            self.session.set_value(PB, uid, ("giantIndex",), index)
            stage = self.session.get(STAGE, stage_id)
            if not self.giant_spot_set(self.session.get("map", stage.get("mapID", 0)), index):
                x, z = slot.pos
                self.set_giant_spot(stage_id, index, x, z, (slot.unit or {}).get("rotY", 0))

    def duplicate_slot(self, stage_id: int, slot: Slot, x: int, z: int) -> tuple[GroupRef, int]:
        return self.add_unit(stage_id, x, z, template=slot)

    # geo panels
    def own_geopanel(self, stage_id: int) -> int:
        """The stage's geo panel layout, created or copied first as the scope requires."""
        session = self.session
        stage = session.get(STAGE, stage_id)
        gid = stage.get("geoPanelID", 0)
        if not gid or session.get(GEO, gid) is None:
            record = session.schema.default_record(GEO)
            record["mask"] = empty_mask()
            gid = session.suggest_id(GEO, 9000)
            enum = session.enum_name(STAGE, stage_id).replace("STAGE_ID_", "")
            session.create_record(GEO, gid, record, self.unique_enum(GEO, f"GEO_PANEL_{enum}"))
            session.set_value(STAGE, stage_id, ("geoPanelID",), gid)
        elif self._outside(stage_id, set(self.index.stages_of_geopanel(gid))):
            gid = self.clone(GEO, gid)
            session.set_value(STAGE, stage_id, ("geoPanelID",), gid)
        return gid

    def paint_geo(self, stage_id: int, cells: dict[tuple[int, int], int]) -> int:
        """Set panel colours ({(x, z): colour}, 0 = none) in one undo step."""
        session = self.session
        with self._macro(f"Paint {len(cells)} geo panel(s)"):
            gid = self.own_geopanel(stage_id)
            mask = copy.deepcopy(session.get(GEO, gid).get("mask") or [])
            while len(mask) < GEO_SIZE:
                mask.append({"data": [0] * GEO_SIZE})
            for (x, z), value in cells.items():
                if 0 <= x < GEO_SIZE and 0 <= z < GEO_SIZE:
                    row = mask[z]["data"]
                    row.extend([0] * (GEO_SIZE - len(row)))
                    row[x] = value
            session.set_value(GEO, gid, ("mask",), mask)
        return gid

    def sharing(self, stage_id: int, slot: Slot) -> dict:
        """Who else the slot's rows affect: counts outside this stage."""
        idx = self.index
        others = lambda stages: sorted(s for s in stages if s != stage_id)  # noqa: E731
        return {
            "group_stages": others(idx.stages_of_group(slot.group_id)),
            "unit_stages": others(idx.stages_of_unit(slot.unit_id)),
            "unit_refs": len(idx.groups_of_unit(slot.unit_id)),
            "pc_stages": others(idx.stages_of_pc(slot.pc_id)) if slot.pc_id else [],
            "pc_refs": len(idx.users_of_pc(slot.pc_id)) if slot.pc_id else 0,
        }
