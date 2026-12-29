# SPDX-License-Identifier: GPL-3.0-or-later
"""Human-readable knowledge about tables and fields, kept in knowledge/*.yaml.

Nothing here is required for correctness — the schema alone can edit every
table. Knowledge adds labels, cross-table references, enums, layout sections
and effect semantics. Field specs are keyed by *pattern*: the field path with
list indices dropped, e.g. "effect.value.max" or "evility.ID".

Field spec keys:
  label        display name
  help         tooltip / description
  ref          table whose record ID this int points at
  enum         name of an enum in enums.yaml (or an inline {value: label} map)
  flag         true -> 0/1 checkbox
  labels       per-index labels for fixed arrays (list, or the name of a list in enums.yaml)
  item         spec applied to each element of a list
  item_label   what one entry of a text list is called ("Page" by default)
  entry        what one entry of a list of structs is called, e.g. "Rank" -> "Rank 1"
  entry_ref    field of the entry whose record name is added to that title (needs `entry`)
  entry_text   translated field of that record to show instead of its usual name
  entry_fields the entry's fields in display order; fields left out follow at the end
  widget       special editor: talk_script, multiline, f32bits, effects, actmap, readonly, hidden
  unit         suffix shown after numbers ("%")
  confidence   verified | data | guess  (how sure the label/meaning is)
  min / max    soft range hints

Table spec keys used outside the form layout:
  family       field shared by related records (a character's classID); "Copy to…" lists those first
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .env import KNOWLEDGE_DIR

MOD_EFFECTS_FILE = "d7editor_effects.yaml"
META_FIELDS = ("version", "region", "product", "platform")
FLAG_NAME = re.compile(r"^(is|not|can|has|enable|use|no)[A-Z_]")


def humanize(name: str) -> str:
    if not name:
        return name
    text = name.replace("_", " ")
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    text = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    text = re.sub(r"\bI D\b", "ID", text)
    return text[:1].upper() + text[1:]


def pattern_of(path: tuple) -> str:
    return ".".join(step for step in path if isinstance(step, str))


class Knowledge:
    def __init__(self, folder: Path = KNOWLEDGE_DIR):
        self.folder = folder
        # effect ID -> description from the open mod's d7editor_effects.yaml
        self.mod_effects: dict[int, dict] = {}
        self.mod_effect_errors: list[str] = []
        self.reload()

    def _load(self, name: str) -> dict:
        path = self.folder / name
        if not path.is_file():
            return {}
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    def reload(self) -> None:
        tables = self._load("tables.yaml")
        self.groups: list[dict] = tables.get("groups", [])
        self.tables: dict[str, dict] = tables.get("tables", {}) or {}
        self.structs: dict[str, dict] = tables.get("structs", {}) or {}
        self.enums: dict = self._load("enums.yaml")
        self.effects: dict = self._load("effects.yaml")
        self.quests: dict = self._load("quests.yaml")
        for section, enum in (("conditions", "quest_types"), ("rewards", "quest_reward_types")):
            self.enums[enum] = {
                kind: info["name"] + (" (?)" if info.get("confidence") in ("guess", "name") else "")
                for kind, info in self.quest_section(section).items()
            }
        self.talk: dict = self._load("talk.yaml")
        names = self.folder / "talk_names.json"
        self.talk_names: dict = json.loads(names.read_text(encoding="utf-8")) if names.is_file() else {}
        self._names: dict[str, dict[int, str]] = {}
        self.notes_path = self.folder / "notes.yaml"
        self.notes: dict = self._load("notes.yaml")

    # -- tables --------------------------------------------------------------
    def table(self, table: str) -> dict:
        return self.tables.get(table, {})

    def title(self, table: str) -> str:
        return self.table(table).get("title") or humanize(table)

    def field_spec(self, table: str, path: tuple, struct_key: str | None = None) -> dict:
        """Merged spec for a field: struct-level spec, then table-level spec."""
        spec: dict = {}
        if struct_key and path:
            last = path[-1] if isinstance(path[-1], str) else None
            if last:
                spec.update(self.structs.get(struct_key, {}).get("fields", {}).get(last, {}))
        spec.update(self.table(table).get("fields", {}).get(pattern_of(path), {}))
        return spec

    def struct_spec(self, struct_key: str) -> dict:
        return self.structs.get(struct_key, {})

    def enum(self, spec_enum) -> dict[int, str]:
        if isinstance(spec_enum, dict):
            return {int(k): str(v) for k, v in spec_enum.items()}
        raw = self.enums.get(spec_enum, {})
        if isinstance(raw, list):
            return dict(enumerate(raw))
        return {int(k): (v if isinstance(v, str) else v.get("name", str(k))) for k, v in raw.items()}

    def labels(self, spec_labels) -> list[str]:
        if isinstance(spec_labels, list):
            return [str(x) for x in spec_labels]
        raw = self.enums.get(spec_labels, [])
        if isinstance(raw, dict):
            return [str(raw[k]) for k in sorted(raw)]
        return [str(x) for x in raw]

    # -- effects ---------------------------------------------------------------
    def effect_section(self, name: str) -> dict:
        return self.effects.get(name, {}) or {}

    def effect_note(self, effect_id: int) -> dict:
        note = (self.effects.get("effects", {}) or {}).get(effect_id, {}) or {}
        return {**note, **self.mod_effects.get(effect_id, {})}

    def load_mod_effects(self, mod_dir: Path | None, tables) -> None:
        """Descriptions a mod ships for its own effects (same format as effects.yaml)."""
        from .effect_guide import clean_descriptions

        self.mod_effects, self.mod_effect_errors = {}, []
        path = mod_dir / MOD_EFFECTS_FILE if mod_dir else None
        if path is None or not path.is_file():
            return
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
            self.mod_effect_errors = [f"could not be read: {' '.join(str(error).split())}"]
            return
        self.mod_effects, self.mod_effect_errors = clean_descriptions(data, tables)

    def condition_note(self, cond_id: int) -> dict:
        return (self.effects.get("conditions", {}) or {}).get(cond_id, {}) or {}

    # -- quests ----------------------------------------------------------------
    def quest_section(self, name: str) -> dict:
        return self.quests.get(name, {}) or {}

    # -- talks -----------------------------------------------------------------
    def names(self, kind: str) -> dict[int, str]:
        """English names the game does not store: "speakers", "slots", or a table (bu, se, texture)."""
        if kind not in self._names:
            raw = self.talk_names.get(kind) or {}
            self._names[kind] = {int(k): v for k, v in raw.items()}
        return self._names[kind]

    # -- user notes ------------------------------------------------------------
    def user_note(self, table: str, record_id: int) -> str:
        return str((self.notes.get(table, {}) or {}).get(record_id, "") or "")

    def set_user_note(self, table: str, record_id: int, text: str) -> None:
        bucket = self.notes.setdefault(table, {})
        if text.strip():
            bucket[record_id] = text
        else:
            bucket.pop(record_id, None)
        self.notes_path.write_text(
            yaml.safe_dump(self.notes, allow_unicode=True, sort_keys=True), encoding="utf-8"
        )
