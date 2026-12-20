# SPDX-License-Identifier: GPL-3.0-or-later
"""Record layouts generated from Makai Modloader's databases-d7 structs.

data/schema.json is produced by tools_src/gen_schema.py. A *path* is a tuple of
dict keys and list indices into a record, e.g. ("effect", 0, "value", "arg", 1).
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .env import DATA_DIR

INT_RANGES = {
    "i8": (-(2**7), 2**7 - 1),
    "u8": (0, 2**8 - 1),
    "i16": (-(2**15), 2**15 - 1),
    "u16": (0, 2**16 - 1),
    "i32": (-(2**31), 2**31 - 1),
    "u32": (0, 2**32 - 1),
    "i64": (-(2**63), 2**63 - 1),
    "u64": (0, 2**64 - 1),
}

CML = "lib::CmlString"


@dataclass(frozen=True)
class FieldType:
    kind: str  # int | float | string | struct | vec | array
    rust: str = ""
    ref: str = ""  # struct key for kind == struct
    item: "FieldType | None" = None
    length: int = 0

    @staticmethod
    def parse(raw: dict) -> "FieldType":
        item = FieldType.parse(raw["item"]) if "item" in raw else None
        return FieldType(raw["kind"], raw.get("rust", ""), raw.get("ref", ""), item, raw.get("len", 0))

    @property
    def is_scalar(self) -> bool:
        return self.kind in ("int", "float", "string")

    @property
    def is_cml(self) -> bool:
        return self.kind == "struct" and self.ref == CML

    @property
    def is_list(self) -> bool:
        return self.kind in ("vec", "array")

    def describe(self) -> str:
        if self.kind in ("int", "float"):
            return self.rust
        if self.kind == "string":
            return "text"
        if self.kind == "struct":
            return "localized text" if self.is_cml else self.ref.split("::")[-1]
        if self.kind == "vec":
            return f"list of {self.item.describe()}"
        return f"{self.length} × {self.item.describe()}"


@dataclass(frozen=True)
class Field:
    name: str
    rust: str
    type: FieldType
    optional: bool = False  # #[serde(default)]: added by a game update, mod JSON may omit it


class Schema:
    def __init__(self, raw: dict):
        self.structs: dict[str, list[Field]] = {
            key: [Field(f["name"], f["rust"], FieldType.parse(f["type"]), f.get("optional", False))
                  for f in value["fields"]]
            for key, value in raw["structs"].items()
        }
        self.table_structs: dict[str, str] = {name: info["struct"] for name, info in raw["tables"].items()}

    @classmethod
    def load(cls) -> "Schema":
        return cls(json.loads((DATA_DIR / "schema.json").read_text(encoding="utf-8")))

    @property
    def tables(self) -> list[str]:
        return sorted(self.table_structs)

    def fields(self, table: str) -> list[Field]:
        return self.structs[self.table_structs[table]]

    def root_type(self, table: str) -> FieldType:
        return FieldType("struct", ref=self.table_structs[table])

    def _rust_field(self, table: str, rust: str) -> str | None:
        for f in self.fields(table):
            if f.rust == rust:
                return f.name
        return None

    def id_field(self, table: str) -> str | None:
        return self._rust_field(table, "id")

    def enum_field(self, table: str) -> str | None:
        return self._rust_field(table, "enum_name")

    def field(self, struct_key: str, name: str) -> Field | None:
        for f in self.structs[struct_key]:
            if f.name == name:
                return f
        return None

    def type_at(self, table: str, path: tuple) -> FieldType | None:
        current = self.root_type(table)
        for step in path:
            if current is None:
                return None
            if isinstance(step, int):
                if not current.is_list:
                    return None
                current = current.item
            else:
                if current.kind != "struct":
                    return None
                f = self.field(current.ref, step)
                current = f.type if f else None
        return current

    # -- defaults ----------------------------------------------------------
    def default(self, t: FieldType):
        if t.kind == "int":
            return 0
        if t.kind == "float":
            return 0.0
        if t.kind == "string":
            return ""
        if t.kind == "vec":
            return []
        if t.kind == "array":
            return [self.default(t.item) for _ in range(t.length)]
        return {f.name: self.default(f.type) for f in self.structs[t.ref]}

    def default_record(self, table: str) -> dict:
        return self.default(self.root_type(table))

    def fill_optional(self, table: str, record) -> None:
        """Add optional fields a record leaves out (mod JSON written before a game update
        added them) with their defaults, in place, so forms always find every field.
        Missing Spanish text (`es`) takes the English text, as an untranslated string."""
        self._fill(self.root_type(table), record)

    def _fill(self, t: FieldType, value) -> None:
        if t.kind in ("vec", "array") and isinstance(value, list):
            if t.item and t.item.kind == "struct":
                for item in value:
                    self._fill(t.item, item)
        elif t.kind == "struct" and isinstance(value, dict):
            for f in self.structs[t.ref]:
                if f.name in value:
                    self._fill(f.type, value[f.name])
                elif f.optional:
                    value[f.name] = value.get("en", "") if (t.ref == CML and f.name == "es") else self.default(f.type)

    # -- validation --------------------------------------------------------
    def validate(self, table: str, record) -> list[tuple[tuple, str]]:
        problems: list[tuple[tuple, str]] = []
        self._check(self.root_type(table), record, (), problems)
        return problems

    def _check(self, t: FieldType, value, path: tuple, out: list) -> None:
        if t.kind == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                out.append((path, f"expected a whole number ({t.rust})"))
                return
            lo, hi = INT_RANGES.get(t.rust, (-(2**63), 2**64))
            if not lo <= value <= hi:
                out.append((path, f"{value} is outside the {t.rust} range {lo}..{hi}"))
        elif t.kind == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                out.append((path, f"expected a number ({t.rust})"))
            elif isinstance(value, float) and not math.isfinite(value):
                out.append((path, "number must be finite"))
        elif t.kind == "string":
            if not isinstance(value, str):
                out.append((path, "expected text"))
        elif t.kind in ("vec", "array"):
            if not isinstance(value, list):
                out.append((path, "expected a list"))
                return
            if t.kind == "array" and len(value) != t.length:
                out.append((path, f"needs exactly {t.length} entries (has {len(value)})"))
            for index, item in enumerate(value):
                self._check(t.item, item, path + (index,), out)
        else:
            if not isinstance(value, dict):
                out.append((path, "expected an object"))
                return
            names = set()
            for f in self.structs[t.ref]:
                names.add(f.name)
                if f.name not in value:
                    if not f.optional:
                        out.append((path + (f.name,), "missing field"))
                else:
                    self._check(f.type, value[f.name], path + (f.name,), out)
            for extra in value:
                if extra not in names:
                    out.append((path + (extra,), "unknown field (ignored by the game)"))


def path_text(path: tuple) -> str:
    out = ""
    for step in path:
        out += f"[{step}]" if isinstance(step, int) else (f".{step}" if out else str(step))
    return out or "(record)"


def get_path(record, path: tuple):
    for step in path:
        record = record[step]
    return record


def set_path(record, path: tuple, value) -> None:
    target = get_path(record, path[:-1])
    target[path[-1]] = value

