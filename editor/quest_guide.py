# SPDX-License-Identifier: GPL-3.0-or-later
"""What a quest's objective and reward numbers mean, their usual values and summaries.

A quest stores five plain numbers per questCondition / rewardCondition entry; questType and
rewardType decide what they are. knowledge/quests.yaml describes every type (format
explained there); this module turns that into controls, defaults, one-line summaries and
warnings for the quest form (editor/ui/quests.py) and Check mod.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass

NUMBERS = "unknown"  # the entries' field name in the game files
ANY = -1
TOWN_FLAGS = range(51000, 52000)  # their "Available" flags
# The exe turns these flags on when the first enemy of a class falls (classID -> flag, hard-wired),
# which is how the "Defeat 20 ..." quests appear.
FIRST_DEFEAT_FLAGS = range(50113, 50149)
TOWN_QUESTS = range(10101, 10117)  # hard-coded in Quest::updateAvailableQuests
HAND_IN = range(5, 12)  # questTypes where the player hands items over
_DEMO = re.compile(r"^FLAG_DEMO_(\d+)_(\d+)_(\d+|CLEAR)$")


@dataclass(frozen=True)
class Side:
    """One half of a quest: the objective or the reward."""

    key: str  # section of quests.yaml
    type_field: str
    list_field: str
    noun: str


OBJECTIVE = Side("conditions", "questType", "questCondition", "objective")
REWARD = Side("rewards", "rewardType", "rewardCondition", "reward")
SIDES = (OBJECTIVE, REWARD)


# The fourth number on every condition opts a custom quest into V63 party mode.
# Keep the stock IDs in sync with Overlord Edition questconditions::custom_id.
PARTY_MODE = 3


def custom_party_objective(record: dict) -> bool:
    rid = record.get("ID", 0)
    return (record.get("questType") in (14, 16) and rid > 0
            and not (100 <= rid <= 111 or 200 <= rid <= 210 or 1000 <= rid <= 1057
                     or 2000 <= rid <= 2098 or rid in TOWN_QUESTS))


def party_modes(record: dict) -> set:
    return {numbers[PARTY_MODE] if len(numbers := row.get(NUMBERS, [])) > PARTY_MODE else None
            for row in record.get("questCondition") or []}


def party_wide(record: dict) -> bool:
    return custom_party_objective(record) and party_modes(record) == {1}


class QuestGuide:
    def __init__(self, session):
        self.session = session
        self._flags: dict[int, str] | None = None
        self._features: dict[int, str] | None = None
        session.recordChanged.connect(lambda table, _rid: self._changed(table))
        session.tableChanged.connect(self._changed)

    def _changed(self, table: str) -> None:
        if table in ("job", "quest"):
            self._flags = None

    def clear(self) -> None:
        self._flags = self._features = None

    # -- meanings ------------------------------------------------------------------
    def info(self, side: Side, kind: int) -> dict:
        return self.session.knowledge.quest_section(side.key).get(kind) or {}

    def args(self, side: Side, kind: int) -> list[dict]:
        return self.info(side, kind).get("args") or []

    def options(self, spec: dict) -> dict[int, str] | None:
        if spec.get("choices"):
            return spec["choices"]
        if spec.get("enum") is not None:
            return self.session.knowledge.enum(spec["enum"])
        return None

    def shown(self, side: Side, kind: int, numbers: list, everything: bool = False) -> list[int]:
        """Which of the numbers to show: the ones the type uses, plus any the game
        ignores that hold something unexpected (vanilla leaves 0, 1 or -1 there)."""
        specs = self.args(side, kind)
        out = []
        for index, value in enumerate(numbers):
            spec = specs[index] if index < len(specs) else {"unused": True}
            if everything or not spec.get("unused") or value not in (0, 1, ANY):
                out.append(index)
        return out

    # -- values ----------------------------------------------------------------------
    def new_entry(self, side: Side, kind: int, size: int = 5) -> dict:
        numbers = [spec.get("default", 0) for spec in self.args(side, kind)][:size]
        return {NUMBERS: numbers + [0] * (size - len(numbers))}

    def new_condition(self, record: dict) -> dict:
        entry = self.new_entry(OBJECTIVE, record["questType"])
        if party_wide(record):
            entry[NUMBERS][PARTY_MODE] = 1
        return entry

    def with_type(self, side: Side, record: dict, kind: int) -> dict:
        """The quest after picking another type. The old numbers mean something else under
        the new type, so the entries start over with the new type's usual numbers."""
        new = copy.deepcopy(record)
        new[side.type_field] = kind
        new[side.list_field] = [self.new_entry(side, kind)]
        return new

    # -- text ----------------------------------------------------------------------------
    def value_text(self, spec: dict, value: int) -> str:
        if value == ANY and spec.get("any"):
            return "" if "show" in spec else spec["any"][:1].lower() + spec["any"][1:]
        if value <= 0 and "show" in spec and not spec.get("choices"):
            return ""  # "level 0 or higher"
        options = self.options(spec)
        if options is not None:
            text = str(options.get(value, f"unknown ({value})"))
        elif spec.get("ref"):
            session, table = self.session, spec["ref"]
            if session.state(table, value) is None:
                text = f"(missing {table} {value})" if value > 0 else "(nothing chosen)"
            elif table == "gameflag":
                text = self.flag_hint(value) or session.label(table, value) or str(value)
            elif table == "charafeature" and self.feature_hint(value):
                text = self.feature_hint(value)
            elif table == "itemcustom":
                item = session.get(table, value).get("itemID", 0)
                text = f"{session.label('item', item) or session.label(table, value)} (preset)"
            else:
                text = session.label(table, value) or session.enum_name(table, value) or str(value)
                if table == "stage" and (area := session.label("area", session.get(table, value).get("areaID", 0))):
                    text += f" ({area})"
        else:
            text = f"{value:,}"
        return spec["show"].format(text) if "show" in spec else text

    def summary(self, side: Side, kind: int, numbers: list) -> str:
        info = self.info(side, kind)
        if not info:
            return f"Unknown {side.noun} type {kind}: {', '.join(map(str, numbers))}"
        specs = self.args(side, kind)
        template = info.get("summary")
        if not template:
            return info.get("name", "")
        texts = [self.value_text(spec, value) if not spec.get("unused") else "" for spec, value in zip(specs, numbers)]
        texts += [""] * (len(specs) - len(texts))
        flag = ""
        if "{flag}" in template and len(numbers) > 1:
            hint = self.flag_hint(numbers[0])
            name = texts[0]
            if hint and hint.startswith("unlocks "):
                name = hint[len("unlocks "):]
                flag = f"Unlocks {name}" if numbers[1] > 0 else f"Locks {name}"
            elif numbers[0] <= 0:
                flag = "Sets a game flag (nothing chosen)"
            else:
                flag = f"Turns flag {numbers[0]} ({name}) {'on' if numbers[1] > 0 else 'off'}"
        text = template.format(*texts, flag=flag)
        return text[:1].upper() + text[1:]

    def quest_text(self, record: dict, side: Side) -> str:
        """The whole objective or reward of a quest on one line."""
        kind = record.get(side.type_field, 0)
        entries = record.get(side.list_field) or []
        text = "; ".join(self.summary(side, kind, e.get(NUMBERS, [])) for e in entries)
        if side is OBJECTIVE and len(entries) > 1 and custom_party_objective(record):
            scope = "Across the party" if party_wide(record) else "On one character"
            return f"{scope} — {text}"
        return text

    def objective_text(self, record: dict) -> str:
        """What the player is told to do."""
        return " ".join(" ".join(self.session.cml(v) for v in record.get("questContentString") or []).split())

    def overview(self, record: dict) -> list[tuple[str, str]]:
        """The quest in a few lines: (heading, text)."""
        session = self.session

        def need(flag: int, on: bool) -> str:
            text = self.flag_hint(flag) or f"flag {flag} {session.label('gameflag', flag)}".strip() + " is on"
            if on and flag == record.get("openFlag"):
                if source := self.flag_source(flag):
                    return source
                if flag in TOWN_FLAGS:
                    return "someone in town offers it"
                return "something else in the game turns on its 'Available' flag"
            if text.startswith("unlocks "):
                return f"{text[8:]} {'is' if on else 'is not yet'} unlocked"
            return text if on else f"not: {text}"

        needs = [need(flag, True) for flag in record.get("condOnFlag") or [] if flag]
        needs += [need(flag, False) for flag in record.get("condOffFlag") or [] if flag]
        often = "one-time" if record.get("isFix") else f"repeatable, {record.get('popRate', 0)}% chance to return after each cleared stage"
        return [
            ("Told to the player", self.objective_text(record) or "(no objective text)"),
            ("Player must", self.quest_text(record, OBJECTIVE) or "(nothing)"),
            ("Player gets", self.quest_text(record, REWARD) or "(nothing)"),
            ("Appears when", ", ".join(needs) or "at once"),
            ("How often", often),
        ]

    # -- flags ------------------------------------------------------------------------------
    def flag_hint(self, flag: int) -> str:
        """Plain words for a game flag, where another table or its name tells what it is."""
        if self._flags is None:
            session, out = self.session, {}
            for rid in session.ids("quest"):
                quest = session.get("quest", rid)
                if quest.get("openFlag"):
                    out[quest["openFlag"]] = f"quest \"{session.label('quest', rid) or rid}\" has appeared"
            for rid in session.ids("job"):
                job = session.get("job", rid)
                name = session.label("job", rid)
                for index, rank in enumerate(job.get("rankInfo") or []):
                    if rank.get("openFlag"):
                        out[rank["openFlag"]] = f"unlocks {name} ★{index + 1}"
                if job.get("openFlag"):
                    out[job["openFlag"]] = f"unlocks {name}"
            for rid in session.ids("quest"):
                quest, name = session.get("quest", rid), session.label("quest", rid) or rid
                if quest.get("permanentlyClearCheckFlag2"):
                    out.setdefault(quest["permanentlyClearCheckFlag2"], f"quest \"{name}\" completed twice")
                for number in quest.get("clearOnFlag") or []:
                    if number:
                        out.setdefault(number, f"quest \"{name}\" completed")
            self._flags = out
        hint = self._flags.get(flag)
        if hint is None:
            match = _DEMO.match(self.session.enum_name("gameflag", flag) or "")
            if match and match[1] == "1":
                hint = f"Episode {match[2]} cleared" if match[3] == "CLEAR" else f"Episode {match[2]}, scene {match[3]} seen"
        return hint or ""

    def flag_source(self, flag: int) -> str:
        """What turns a quest's 'Available' flag on, when that is another quest or the game itself."""
        session = self.session
        quests = [(rid, session.get("quest", rid)) for rid in session.ids("quest")]
        for rid, quest in quests:
            if flag in (quest.get("clearOnFlag") or []):
                return f"quest \"{session.label('quest', rid) or rid}\" is completed"
        if flag in FIRST_DEFEAT_FLAGS:
            for rid, _quest in quests:
                vanilla = session.state("quest", rid).vanilla
                if vanilla and vanilla["openFlag"] == flag:
                    who = self.feature_hint(vanilla["questCondition"][0][NUMBERS][0])
                    return f"the first {who or 'enemy of the kind it asks for'} is defeated (built into the game)"
        return ""

    def feature_hint(self, feature: int) -> str:
        """The class(es) a "Tribal ..." character feature stands for, e.g. "Warrior / Valkyrie"."""
        if self._features is None:
            session, names = self.session, {}
            for rid in session.ids("job"):
                for rank in (session.get("job", rid).get("rankInfo") or [])[:1]:
                    character = session.get("character", rank.get("characterID", 0)) or {}
                    for number in character.get("feature") or []:
                        if "_TRIBAL_" in session.enum_name("charafeature", number):
                            names.setdefault(number, []).append(session.label("job", rid))
            self._features = {number: " / ".join(dict.fromkeys(n)) for number, n in names.items() if len(set(n)) <= 2}
        return self._features.get(feature, "")

    # -- examples ------------------------------------------------------------------------------
    def examples(self, side: Side, kind: int) -> list[tuple[int, dict, bool]]:
        """(quest ID, record, from this mod) of the quests that use a type."""
        out = []
        for rid in self.session.ids("quest"):
            state = self.session.state("quest", rid)
            if state.current.get(side.type_field) == kind:
                out.append((rid, state.current, state.saved is not None or state.working is not None))
        return out

    # -- problems --------------------------------------------------------------------------------
    def problems(self, side: Side, record: dict) -> list[str]:
        kind = record.get(side.type_field, 0)
        entries = record.get(side.list_field) or []
        info = self.info(side, kind)
        out = []
        if not info:
            out.append(f"The game has no {side.noun} type {kind}.")
        elif info.get("warn"):
            out.append(info["warn"])
        for index, entry in enumerate(entries):
            for spec, value in zip(self.args(side, kind), entry.get(NUMBERS, [])):
                if spec.get("ref") and not (value == ANY and spec.get("any")) and self.session.state(spec["ref"], value) is None:
                    what = "nothing is chosen" if value <= 0 else f"{value} does not exist"
                    out.append(f"{side.noun.capitalize()} #{index + 1}, {spec['name']}: {what}.")
        if side is OBJECTIVE:
            if kind in (14, 16) and len(entries) > 1:
                if not custom_party_objective(record):
                    out.append("Vanilla quest IDs only check the first requirement.")
                elif party_modes(record) not in ({0}, {1}):
                    out.append("Inconsistent or unsupported fourth values. V63 requires one character unless all rows use 1.")
            if info.get("single") and len(entries) > 1:
                out.append("The game only checks the first entry of this type.")
        elif kind == 17 and record.get("questType") not in HAND_IN:
            out.append("This reward pays for the items turned in, but the objective does not turn in any items.")
        return out

    def flag_problems(self, rid: int, record: dict) -> list[str]:
        """Mix-ups with the flag that marks the quest as available."""
        flag = record.get("openFlag", 0)
        if not flag:
            return ["has no 'Available' flag; every quest needs a game flag of its own there"]
        if self.session.state("gameflag", flag) is None:
            return [f"'Available' flag {flag} does not exist in the gameflag table"]
        others = [o for o in self.session.ids("quest") if o != rid and self.session.get("quest", o).get("openFlag") == flag]
        if others:
            return [f"shares its 'Available' flag {flag} with quest {others[0]} ({self.session.label('quest', others[0])}); "
                    "every quest needs a game flag of its own there"]
        return []
