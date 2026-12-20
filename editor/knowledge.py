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
  widget       special editor: multiline, f32bits, effects, actmap, readonly, hidden
  unit         suffix shown after numbers ("%")
  confidence   verified | data | guess  (how sure the label/meaning is)
  min / max    soft range hints
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .env import KNOWLEDGE_DIR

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
        return (self.effects.get("effects", {}) or {}).get(effect_id, {}) or {}

    def condition_note(self, cond_id: int) -> dict:
        return (self.effects.get("conditions", {}) or {}).get(cond_id, {}) or {}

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
