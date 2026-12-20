# SPDX-License-Identifier: GPL-3.0-or-later
"""Read and write one mod's database overrides.

Mirrors modloader-d7 (`repack_database` in win.rs): for each table it reads
`<mod>/databases/<table>/` in directory order and applies

* `*.patch.json` — RFC 6902 JSON Patch on the record named by the file stem
* `*.merge.json` — RFC 7386 merge patch on the record named by the file stem
* `*.json`       — full record replacement / new record (ID read from the body)

A stem names a record by leading integer (`103_ANYTHING`) or by enum name.

Saving keeps one file per record: edited vanilla records become a minimal
`.merge.json` (unless the mod already ships a full `.json` for it, which is then
rewritten in place), new records become a full `.json`. Every file the editor
overwrites or removes is first copied to backups/<mod>/<timestamp>/.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .env import BACKUP_DIR

FULL, MERGE, PATCH = "json", "merge", "patch"


# -- RFC 7386 / 6902 ---------------------------------------------------------
def merge_apply(target, patch):
    if not isinstance(patch, dict):
        return copy.deepcopy(patch)
    if not isinstance(target, dict):
        target = {}
    for key, value in patch.items():
        if value is None:
            target.pop(key, None)
        else:
            target[key] = merge_apply(target.get(key), value)
    return target


def merge_diff(base, new) -> dict:
    """Smallest merge patch turning `base` into `new` (records never hold null)."""
    out = {}
    for key, value in new.items():
        if key not in base:
            out[key] = copy.deepcopy(value)
        elif isinstance(value, dict) and isinstance(base[key], dict):
            sub = merge_diff(base[key], value)
            if sub:
                out[key] = sub
        elif not _same(base[key], value):
            out[key] = copy.deepcopy(value)
    for key in base:
        if key not in new:
            out[key] = None
    return out


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return a == b


def records_equal(a, b) -> bool:
    return _same(a, b)


def strictly_equal(a, b) -> bool:
    """Like records_equal but 0 and 0.0 differ (they serialize differently and serde cares)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(strictly_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(strictly_equal(a[k], b[k]) for k in a)
    return a == b


def _pointer(doc, pointer: str):
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise ValueError(f"bad JSON pointer {pointer!r}")
    return [p.replace("~1", "/").replace("~0", "~") for p in pointer[1:].split("/")]


def _walk(doc, parts):
    for part in parts:
        doc = doc[int(part)] if isinstance(doc, list) else doc[part]
    return doc


def json_patch_apply(doc, ops: list):
    doc = copy.deepcopy(doc)
    for op in ops:
        kind = op["op"]
        parts = _pointer(doc, op["path"])

        def add(parts, value):
            nonlocal doc
            if not parts:
                doc = value
                return
            parent = _walk(doc, parts[:-1])
            last = parts[-1]
            if isinstance(parent, list):
                parent.insert(len(parent) if last == "-" else int(last), value)
            else:
                parent[last] = value

        def remove(parts):
            parent = _walk(doc, parts[:-1])
            last = parts[-1]
            return parent.pop(int(last)) if isinstance(parent, list) else parent.pop(last)

        if kind == "add":
            add(parts, copy.deepcopy(op["value"]))
        elif kind == "remove":
            remove(parts)
        elif kind == "replace":
            remove(parts)
            add(parts, copy.deepcopy(op["value"]))
        elif kind == "move":
            value = remove(_pointer(doc, op["from"]))
            add(parts, value)
        elif kind == "copy":
            add(parts, copy.deepcopy(_walk(doc, _pointer(doc, op["from"]))))
        elif kind == "test":
            if not _same(_walk(doc, parts), op["value"]):
                raise ValueError(f"test failed at {op['path']}")
        else:
            raise ValueError(f"unknown op {kind!r}")
    return doc


# -- files -------------------------------------------------------------------
def parse_stem(stem: str):
    """Same rule as modloader-d7 parse_file_stem: leading int before '_' is an ID."""
    if not stem:
        return None
    head, sep, _ = stem.partition("_")
    if sep and re.fullmatch(r"[+-]?\d+", head):
        try:
            value = int(head)
            if -(2**31) <= value < 2**31:
                return value
        except ValueError:
            pass
    return stem


def file_kind(name: str) -> str | None:
    lower = name.lower()
    if not name.endswith(".json"):
        return None
    if name.endswith(".patch.json"):
        return PATCH
    if name.endswith(".merge.json"):
        return MERGE
    return FULL if lower.endswith(".json") else None


def safe_name(text: str) -> str:
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    return text[:120] or "record"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class ModFile:
    path: Path
    kind: str
    record_id: int | None = None  # resolved target record
    error: str = ""


@dataclass
class ModTable:
    name: str
    files: list[ModFile] = field(default_factory=list)
    effective: dict[int, dict] = field(default_factory=dict)  # only records this mod touches
    sources: dict[int, list[ModFile]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


class ModStore:
    def __init__(self, mod_dir: Path, vanilla, schema):
        self.mod_dir = mod_dir
        self.vanilla = vanilla
        self.schema = schema
        self._tables: dict[str, ModTable] = {}
        self._session_stamp = time.strftime("%Y%m%d-%H%M%S")

    @property
    def name(self) -> str:
        return self.mod_dir.name

    def table_dir(self, table: str) -> Path:
        return self.mod_dir / "databases" / table

    def invalidate(self, table: str | None = None) -> None:
        if table is None:
            self._tables.clear()
        else:
            self._tables.pop(table, None)

    def table(self, table: str) -> ModTable:
        if table not in self._tables:
            self._tables[table] = self._scan(table)
        return self._tables[table]

    def tables_with_files(self) -> list[str]:
        root = self.mod_dir / "databases"
        if not root.is_dir():
            return []
        return sorted(p.name for p in root.iterdir() if p.is_dir() and p.name in self.schema.table_structs)

    def _scan(self, table: str) -> ModTable:
        result = ModTable(table)
        folder = self.table_dir(table)
        if not folder.is_dir():
            return result
        id_field = self.schema.id_field(table)
        enum_field = self.schema.enum_field(table)
        vanilla = self.vanilla.by_id(table, id_field)
        # Working map, exactly like the modloader's db_map (vanilla + this mod so far).
        current: dict[int, dict] = {}

        def lookup(ident):
            if isinstance(ident, int):
                if ident in current:
                    return ident, current[ident]
                if ident in vanilla:
                    return ident, vanilla[ident]
                return None, None
            if not enum_field:
                return None, None
            for rid, row in current.items():
                if row.get(enum_field) == ident:
                    return rid, row
            for rid, row in vanilla.items():
                if rid not in current and row.get(enum_field) == ident:
                    return rid, row
            return None, None

        # os.listdir uses FindFirstFile order, same as Rust's read_dir on Windows.
        for name in os.listdir(folder):
            path = folder / name
            kind = file_kind(name)
            if kind is None or not path.is_file():
                continue
            mod_file = ModFile(path, kind)
            result.files.append(mod_file)
            try:
                body = read_json(path)
                if kind == FULL:
                    if not isinstance(body, dict) or id_field not in body:
                        raise ValueError(f"no {id_field} field")
                    rid, record = body[id_field], body
                    # Fields a later game update added (e.g. Spanish text) get defaults.
                    self.schema.fill_optional(table, record)
                else:
                    suffix = ".patch.json" if kind == PATCH else ".merge.json"
                    ident = parse_stem(name[: -len(suffix)])
                    rid, base = lookup(ident)
                    if base is None:
                        raise ValueError(f"no source record for {ident!r}")
                    if kind == MERGE:
                        record = merge_apply(copy.deepcopy(base), body)
                    else:
                        record = json_patch_apply(base, body)
                    rid = record.get(id_field, rid)
                mod_file.record_id = rid
                current[rid] = record
                result.sources.setdefault(rid, []).append(mod_file)
            except Exception as error:  # noqa: BLE001 - report every broken file
                mod_file.error = str(error)
                result.errors.append(f"{name}: {error}")
        result.effective = current
        return result

    # -- writing -----------------------------------------------------------
    def _backup(self, path: Path) -> Path | None:
        if not path.is_file():
            return None
        rel = path.relative_to(self.mod_dir)
        dest = BACKUP_DIR / safe_name(self.name) / self._session_stamp / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():  # keep the oldest copy from this session
            return dest
        shutil.copy2(path, dest)
        return dest

    def default_filename(self, table: str, record: dict, kind: str) -> str:
        id_field = self.schema.id_field(table)
        enum_field = self.schema.enum_field(table)
        label = record.get(enum_field) if enum_field else ""
        stem = f"{record[id_field]}_{safe_name(label or table)}"
        return stem + (".merge.json" if kind == MERGE else ".json")

    def plan_save(self, table: str, record_id: int, record: dict | None) -> dict:
        """Work out what saving `record` would do. record=None means revert/delete."""
        id_field = self.schema.id_field(table)
        vanilla = self.vanilla.by_id(table, id_field).get(record_id)
        existing = list(self.table(table).sources.get(record_id, []))
        plan = {"write": None, "kind": None, "content": None, "remove": [], "vanilla": vanilla is not None}
        if record is None:
            plan["remove"] = [f.path for f in existing]
            return plan
        if vanilla is None:
            kind, content = FULL, record
        else:
            diff = merge_diff(vanilla, record)
            if not diff:
                plan["remove"] = [f.path for f in existing]
                return plan
            full_files = [f for f in existing if f.kind == FULL]
            if len(existing) == 1 and full_files:
                kind, content = FULL, record  # respect a mod that ships the full record
            else:
                kind, content = MERGE, diff
        same_kind = [f for f in existing if f.kind == kind]
        target = same_kind[-1].path if same_kind else self.table_dir(table) / self.default_filename(table, record, kind)
        plan.update(write=target, kind=kind, content=content)
        plan["remove"] = [f.path for f in existing if f.path != target]
        return plan

    def apply_plan(self, table: str, plan: dict) -> None:
        for path in plan["remove"]:
            self._backup(path)
            path.unlink(missing_ok=True)
        if plan["write"] is not None:
            self._backup(plan["write"])
            write_json(plan["write"], plan["content"])
        self.invalidate(table)

    @property
    def backup_root(self) -> Path:
        return BACKUP_DIR / safe_name(self.name) / self._session_stamp


def other_mods_ids(mods_dir: Path, exclude: Path, table: str, id_field: str) -> dict[int, str]:
    """IDs that other installed mods define or patch in `table`: id -> mod name."""
    found: dict[int, str] = {}
    if not mods_dir.is_dir():
        return found
    for mod in sorted(mods_dir.iterdir()):
        if not mod.is_dir() or mod.resolve() == exclude.resolve() or mod.name.startswith("_"):
            continue
        folder = mod / "databases" / table
        if not folder.is_dir():
            continue
        for name in os.listdir(folder):
            kind = file_kind(name)
            if kind is None:
                continue
            ident = None
            if kind == FULL:
                try:
                    ident = read_json(folder / name).get(id_field)
                except Exception:
                    continue
            else:
                stem = parse_stem(name.rsplit(".", 2)[0])
                ident = stem if isinstance(stem, int) else None
            if isinstance(ident, int):
                found.setdefault(ident, mod.name)
    return found
