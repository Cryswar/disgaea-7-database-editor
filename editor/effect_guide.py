# SPDX-License-Identifier: GPL-3.0-or-later
"""What an effect's numbers mean, its usual settings and the records that use it.

Combines three sources: the game's own records (examples, defaults, which effects are
plain on/off switches), knowledge/effects.yaml (`effects:` section, format explained
there) and, for a mod's own effects, <mod>/d7editor_effects.yaml.
"""

from __future__ import annotations

import copy
import re
import struct
from collections import Counter
from dataclasses import dataclass

from .textfmt import f32_bits, render_plain

EFFECT_TABLES = ("evility", "gameeffect", "itemeffect")
FIXED, STORED = 1, 2  # value.type
CALC_SWITCH = 5  # gameeffect_effect.calcType
_VALUE = re.compile(r"<value 1>\s*([%％]?)")


@dataclass
class Example:
    table: str
    rid: int
    effect: dict
    from_mod: bool = False
    only_effect: bool = False  # the record does nothing else, so its help text is about this effect


def as_int(value) -> int | None:
    """2 or 2.0 -> 2; anything else -> None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if float(value).is_integer() else None


def bits_from_f32(value: float) -> int:
    return struct.unpack("<i", struct.pack("<f", float(value)))[0]


def used_conditions(effect: dict) -> list:
    return [c for c in effect.get("cond") or [] if c.get("type")]


def settings_of(effect: dict) -> tuple:
    """Hashable (typeArg, value, target); the cap is compared as a number because item
    effects store it as a float and the other tables as the float's bits."""
    value, target = effect.get("value", {}), effect.get("target", {})
    return (
        effect.get("typeArg", 0),
        value.get("type", 0),
        tuple(float(a) for a in value.get("arg", [])),
        round(f32_bits(value.get("max", 0)), 4),
        target.get("type", 0),
        target.get("arg", 0),
    )


class EffectGuide:
    def __init__(self, session):
        self.session = session
        self._vanilla: dict[int, list[Example]] | None = None
        self._search: dict[tuple[str, int], str] = {}

    def clear(self) -> None:
        self._vanilla = None
        self._search.clear()

    # -- examples ----------------------------------------------------------------
    def _collect(self, table: str, rid: int, record: dict, from_mod: bool, out: dict) -> None:
        entries = [e for e in record.get("effect") or [] if e.get("type")]
        alone = len({e["type"] for e in entries}) == 1
        for entry in entries:
            out.setdefault(entry["type"], []).append(Example(table, rid, entry, from_mod, alone))

    def vanilla_examples(self, etype: int) -> list[Example]:
        if self._vanilla is None:
            index: dict[int, list[Example]] = {}
            if self.session.vanilla is not None:
                for table in EFFECT_TABLES:
                    id_field = self.session.id_field(table)
                    for row in self.session.vanilla.rows(table):
                        self._collect(table, row[id_field], row, False, index)
            self._vanilla = index
        return self._vanilla.get(etype, [])

    def mod_examples(self, etype: int) -> list[Example]:
        """Entries of records this mod adds or changes (unsaved edits included)."""
        out: dict[int, list[Example]] = {}
        for table in EFFECT_TABLES:
            for rid in self.session.ids(table):
                state = self.session.state(table, rid)
                if state.saved is not None or state.working is not None:
                    self._collect(table, rid, state.current, True, out)
        return out.get(etype, [])

    def example_text(self, example: Example) -> str:
        """The example record's help text, with its numbers filled in."""
        if example.from_mod:
            return self.session.description(example.table, example.rid)
        record = self.session.vanilla.by_id(example.table, self.session.id_field(example.table)).get(example.rid, {})
        value = record.get("help")
        values = value if isinstance(value, list) else [value]
        return " ".join(" ".join(render_plain(self.session.cml(v), record) for v in values if isinstance(v, dict)).split())

    def example_name(self, example: Example) -> str:
        if example.from_mod:
            return self.session.label(example.table, example.rid)
        record = self.session.vanilla.by_id(example.table, self.session.id_field(example.table)).get(example.rid, {})
        return self.session.cml(record.get("name") or {})

    # -- meanings ------------------------------------------------------------------
    def row(self, etype: int) -> dict | None:
        return self.session.get("gameeffect_effect", etype)

    def note(self, etype: int) -> dict:
        return self.session.knowledge.effect_note(etype)

    def _unit(self, row: dict) -> str:
        for key in ("effectText", "effectNameText"):
            match = _VALUE.search((row.get(key) or {}).get("en", "") or "")
            if match:
                return "%" if match.group(1) else ""
        return ""

    def value_spec(self, etype: int) -> dict:
        """{name, unit, switch | choices | ref, help, confidence} for the effect's number."""
        row = self.row(etype) or {}
        spec = {"unit": self._unit(row)}
        described = self.note(etype).get("value")
        if described:
            spec.update(described)
        elif row.get("calcType") == CALC_SWITCH:
            uses = self.vanilla_examples(etype)
            if all(e.effect["value"]["type"] == FIXED and e.effect["value"]["arg"] == [1] for e in uses):
                spec["switch"] = True
        spec.setdefault("name", "Amount")
        return spec

    def arg_spec(self, etype: int) -> dict:
        """What typeArg selects: the effect's own description, else its argType."""
        described = self.note(etype).get("arg")
        if described:
            return described
        row = self.row(etype) or {}
        return self.session.knowledge.effect_section("arg_types").get(row.get("argType", 0), {}) or {}

    def uses_arg(self, etype: int) -> bool:
        return bool(self.note(etype).get("arg")) or bool((self.row(etype) or {}).get("argType"))

    def control(self, effect: dict) -> str:
        """Which control can show the entry's number without hiding anything:
        "switch", "choices", "ref", or "number" (value type + arguments)."""
        spec = self.value_spec(effect.get("type", 0))
        value = effect.get("value", {})
        args = value.get("arg", [])
        if value.get("type") != FIXED or len(args) != 1 or value.get("max", 0):
            return "number"
        number = as_int(args[0])
        if spec.get("switch") and number == 1:
            return "switch"
        if spec.get("choices") and number in spec["choices"]:
            return "choices"
        if spec.get("ref") and number is not None:
            return "ref"
        return "number"

    def is_unusual(self, effect: dict) -> bool:
        """The effect has a simple control, but this entry's settings do not fit it."""
        spec = self.value_spec(effect.get("type", 0))
        return any(spec.get(k) for k in ("switch", "choices")) and self.control(effect) == "number"

    # -- defaults --------------------------------------------------------------------
    def converted(self, table: str, source: dict) -> dict:
        """typeArg / value / target of `source` in the number formats of `table`.
        (Item effects store value.max as a float, the others as float bits; the wrong one
        makes the modloader drop the whole record.)"""
        cap = f32_bits(source["value"].get("max", 0))
        if table != "itemeffect":
            cap = bits_from_f32(cap) if cap else 0
        return {
            "typeArg": source.get("typeArg", 0),
            "value": {"type": source["value"]["type"], "arg": [float(a) for a in source["value"].get("arg", [])], "max": cap},
            "target": {"type": source["target"]["type"], "arg": source["target"].get("arg", 0)},
        }

    def defaults(self, table: str, etype: int) -> dict | None:
        """The usual settings for an effect, or None when nothing is known about it."""
        if not etype or self.row(etype) is None:
            return None
        base = {"typeArg": 0, "value": {"type": FIXED, "arg": [1.0], "max": 0}, "target": {"type": 0, "arg": 0}}
        given = self.note(etype).get("default")
        if given:
            base["typeArg"] = given.get("typeArg", 0)
            base["value"].update(given.get("value") or {})
            base["target"].update(given.get("target") or {})
            return self.converted(table, base)
        uses = self.vanilla_examples(etype)
        same = [e for e in uses if e.table == table]
        # "Stored value" only means something on a status effect.
        pool = same or [e for e in uses if table == "gameeffect" or e.effect["value"]["type"] != STORED]
        plain = [e for e in pool if e.effect["value"]["type"] == FIXED]
        pool = plain if len(plain) * 2 >= len(pool) else pool
        if pool:
            common = Counter(settings_of(e.effect) for e in pool).most_common(1)[0][0]
            return self.converted(table, next(e.effect for e in pool if settings_of(e.effect) == common))
        spec = self.value_spec(etype)
        choices = spec.get("choices")
        if choices:
            base["value"]["arg"] = [float(next(iter(choices)))]
        elif not spec.get("switch"):
            base["value"]["arg"] = [0.0]
        return self.converted(table, base)

    def is_blank(self, table: str, effect: dict) -> bool:
        """Nothing set up yet: a new entry, or one that still has the settings filled in
        for the effect it had before."""
        if used_conditions(effect):
            return False
        value, target = effect.get("value", {}), effect.get("target", {})
        if not effect.get("typeArg") and not value.get("type") and not any(value.get("arg", [])) \
                and not value.get("max") and not target.get("type") and not target.get("arg"):
            return True
        usual = self.defaults(table, effect.get("type", 0))
        return usual is not None and settings_of(usual) == settings_of(effect)

    def with_type(self, table: str, effect: dict, etype: int) -> dict:
        """The entry after picking another effect; blank entries get the usual settings."""
        new = copy.deepcopy(effect)
        new["type"] = etype
        if self.is_blank(table, effect):
            usual = self.defaults(table, etype)
            if usual:
                new.update(usual)
        return new

    # -- search ------------------------------------------------------------------------
    def hint(self, etype: int) -> str:
        """Short text shown after the effect's name in the picker."""
        spec = self.value_spec(etype)
        parts = []
        if spec.get("choices"):
            parts.append(" / ".join(str(v) for v in spec["choices"].values()))
        names = list(dict.fromkeys(n for e in self.vanilla_examples(etype) if (n := self.example_name(e))))
        if names:
            parts.append("e.g. " + ", ".join(names[:3]))
        return "  ·  ".join(parts)

    def search_text(self, etype: int) -> str:
        """Everything typing in the effect picker should match."""
        key = (self.session.language, etype)
        if key not in self._search:
            row = self.row(etype) or {}
            note = self.note(etype)
            parts = [row.get("enumName", "").replace("GAME_EFFECT_", "").replace("_", " "), note.get("help", "")]
            parts += [self.session.cml(row.get(k) or {}) for k in ("effectNameText", "effectText")]
            parts += [str(v) for v in (self.value_spec(etype).get("choices") or {}).values()]
            for example in self.vanilla_examples(etype):
                parts.append(self.example_name(example))
                if example.only_effect:
                    parts.append(self.example_text(example))
            self._search[key] = "\n".join(dict.fromkeys(p for p in parts if p))
        return self._search[key]


# -- a mod's own descriptions ------------------------------------------------------------
_VALUE_KEYS = {"name": str, "unit": str, "help": str, "confidence": str, "ref": str, "switch": bool, "choices": dict}
_ARG_KEYS = {"name": str, "help": str, "confidence": str, "ref": str, "choices": dict, "labels": (str, list), "enum": (str, dict)}


def _clean(spec, keys: dict, where: str, tables, errors: list[str]) -> dict:
    out = {}
    if not isinstance(spec, dict):
        errors.append(f"{where} must be a mapping")
        return out
    for key, value in spec.items():
        if key not in keys:
            errors.append(f"{where}: unknown key {key!r}")
        elif not isinstance(value, keys[key]):
            errors.append(f"{where}.{key} has the wrong kind of value")
        elif key == "choices" and not all(as_int(k) is not None for k in value):
            errors.append(f"{where}.choices: the choices must be whole numbers")
        elif key == "ref" and value not in tables:
            errors.append(f"{where}.ref: there is no table {value!r}")
        else:
            out[key] = {as_int(k): str(v) for k, v in value.items()} if key == "choices" else value
    return out


def _clean_default(value, where: str, errors: list[str]) -> dict:
    def ints(block, keys):
        return isinstance(block, dict) and all(k in keys and as_int(v) is not None for k, v in block.items())

    ok = isinstance(value, dict) and set(value) <= {"typeArg", "value", "target"}
    if ok:
        block = value.get("value") or {}
        args = block.get("arg", []) if isinstance(block, dict) else None
        ok = (
            as_int(value.get("typeArg", 0)) is not None
            and isinstance(block, dict)
            and isinstance(args, list)
            and all(isinstance(a, (int, float)) and not isinstance(a, bool) for a in args)
            and ints({k: v for k, v in block.items() if k != "arg"}, ("type",))
            and ints(value.get("target") or {}, ("type", "arg"))
        )
    if not ok:
        errors.append(f"{where} must look like {{typeArg: 0, value: {{type: 1, arg: [1]}}, target: {{type: 0, arg: 0}}}}")
        return {}
    return value


def clean_descriptions(data, tables) -> tuple[dict[int, dict], list[str]]:
    """Validated `effects:` block of a mod's description file, and what was wrong with it."""
    errors: list[str] = []
    out: dict[int, dict] = {}
    effects = data.get("effects") if isinstance(data, dict) else None
    if not isinstance(effects, dict):
        return out, ["expected 'effects:' followed by effect IDs"]
    for rid, note in effects.items():
        if as_int(rid) is None or not isinstance(note, dict):
            errors.append(f"effect {rid!r}: expected a whole-number ID with settings under it")
            continue
        clean: dict = {}
        for key, value in note.items():
            where = f"effect {rid}: {key}"
            if key == "help":
                clean["help"] = str(value)
            elif key == "value":
                clean["value"] = _clean(value, _VALUE_KEYS, where, tables, errors)
            elif key == "arg":
                clean["arg"] = _clean(value, _ARG_KEYS, where, tables, errors)
            elif key == "default":
                clean["default"] = _clean_default(value, where, errors)
            else:
                errors.append(f"effect {rid}: unknown key {key!r}")
        out[int(rid)] = clean
    return out, errors
