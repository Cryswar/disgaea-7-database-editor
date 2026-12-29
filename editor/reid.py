# SPDX-License-Identifier: GPL-3.0-or-later
"""Change the ID of records that only exist in the mod, together with everything in the mod that points at them.

Works on the saved files: `plan` collects every change without writing anything, `apply` writes them all
(old files are copied to the backup folder first) and puts the files back if any write fails.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

from .effect_guide import FIXED
from .gamedata import check_records
from .modstore import FULL, read_json, write_json
from .quest_guide import NUMBERS, SIDES
from .schema import path_text, set_path

_NUMBERED = re.compile(r"^(.*?)(\d+)$")
MENTION_SUFFIXES = {".json", ".yaml", ".yml", ".ini", ".txt", ".toml"}


@dataclass
class ReidPlan:
    table: str
    moves: dict[int, int]
    refs: list[tuple] = field(default_factory=list)  # (table, rid, path, old, new)
    same_number: list[tuple] = field(default_factory=list)  # (table, rid, path, number): not known to be a reference
    mentions: list[tuple[str, int]] = field(default_factory=list)  # (file, number): files outside databases/
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    writes: dict[Path, dict] = field(default_factory=dict)
    removes: list[Path] = field(default_factory=list)
    touched: dict[str, set[int]] = field(default_factory=dict)  # records whose files change, by current ID

    @property
    def ok(self) -> bool:
        return not self.errors


def can_change(session, table: str, rid: int) -> str | None:
    """Why this record's ID can't be changed, or None."""
    state = session.state(table, rid)
    if state is None:
        return "No such record"
    if state.vanilla is not None:
        return "This is one of the game's own records, so its ID has to stay. Clone… makes a new record with another ID."
    if state.saved is None:
        return "Save this new record first."
    return None


def numbered_group(session, table: str, rid: int) -> list[int]:
    """The run of consecutive mod-only IDs around rid with the same enum name up to the last number,
    e.g. 15531..15535 for MERSAGE_GENERIC_1..5."""

    def stem(ident: int) -> str | None:
        if can_change(session, table, ident):
            return None
        match = _NUMBERED.match(session.enum_name(table, ident) or "")
        return match.group(1) if match else None

    mine = stem(rid)
    if not mine:
        return [rid]
    first = last = rid
    while stem(first - 1) == mine:
        first -= 1
    while stem(last + 1) == mine:
        last += 1
    return list(range(first, last + 1))


def record_refs(session, table: str, body: dict):
    """(path, value, target table) for every number in the record known to be another record's ID."""
    from .session import _expand

    for steps, target in session.ref_sites(table):
        for path, value in _expand(body, steps, ()):
            yield path, value, target
    guide = session.effect_guide
    effects = body.get("effect")
    for i, entry in enumerate(effects if isinstance(effects, list) else []):
        if not isinstance(entry, dict) or not isinstance(entry.get("type"), int):
            continue
        etype = entry["type"]
        target = "gameeffect" if (guide.row(etype) or {}).get("argType") == 3 else guide.arg_spec(etype).get("ref")
        if target:
            yield ("effect", i, "typeArg"), entry.get("typeArg"), target
        target = (guide.note(etype).get("value") or {}).get("ref")
        value = entry.get("value")
        if target and isinstance(value, dict) and value.get("type") == FIXED and value.get("arg"):
            yield ("effect", i, "value", "arg", 0), value["arg"][0], target
    yield from session._effect_arg_refs(body)
    if table == "talk":
        yield from session.talk_guide.refs(body)
    if table == "quest":
        for side in SIDES:
            specs = session.quest_guide.args(side, body.get(side.type_field, 0))
            for i, entry in enumerate(body.get(side.list_field) or []):
                numbers = entry.get(NUMBERS) if isinstance(entry, dict) else None
                for j, spec in enumerate(specs):
                    if spec.get("ref") and j < len(numbers or []):
                        yield (side.list_field, i, NUMBERS, j), numbers[j], spec["ref"]


def _numbers(value, path: tuple = ()):
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _numbers(item, path + (key,))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _numbers(item, path + (index,))
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield path, value


def _mentions(session, numbers) -> list[tuple[str, int]]:
    """Files next to the databases (and plugin settings) that contain one of the numbers."""
    files = [p for p in session.mod.mod_dir.iterdir() if p.is_file() and p.suffix.lower() in MENTION_SUFFIXES]
    if session.game_dir is not None:
        files += sorted((Path(session.game_dir) / "mkplugins").glob("*.ini"))
    out = []
    for path in files:
        try:
            found = {int(m) for m in re.findall(r"(?<![\w.])\d{1,9}(?![\w.])", path.read_text(encoding="utf-8", errors="replace"))}
        except OSError:
            continue
        out += [(path.name, n) for n in sorted(found & set(numbers))]
    return out


def plan(session, table: str, moves: dict[int, int]) -> ReidPlan:
    result = ReidPlan(table, dict(moves))
    moves = {old: new for old, new in moves.items() if old != new}
    if not moves:
        result.errors.append("Enter a different ID.")
        return result
    id_field = session.id_field(table)
    for old, new in moves.items():
        reason = can_change(session, table, old)
        if reason:
            result.errors.append(f"#{old}: {reason}")
        if new < 1 or new > 2**31 - 1:
            result.errors.append(f"#{old}: {new} is not a usable ID")
        elif new not in moves:
            conflict = session.id_conflict(table, new)
            if conflict and conflict.startswith("used by mod"):
                result.warnings.append(f"#{new} is {conflict}")
            elif conflict:
                result.errors.append(f"#{new} is {conflict}: {session.label(table, new)}")
    if len(set(moves.values())) != len(moves):
        result.errors.append("Two records would get the same ID.")
    if result.errors:
        return result

    # Every record of the mod (unsaved edits included, so that nothing is missed).
    changed: dict[tuple[str, int], dict] = {}
    unsaved = {(t, r) for t, r in session.dirty_records()}
    tables = set(session.mod.tables_with_files()) | {t for t, _r in unsaved}
    for other in sorted(tables):
        own_id = session.id_field(other)
        rids = {r for r, sources in session.mod.table(other).sources.items() if sources} | {r for t, r in unsaved if t == other}
        for rid in sorted(rids):
            body = session.get(other, rid)
            if body is None:
                continue
            known = set()
            for path, value, target in record_refs(session, other, body):
                if path in known or isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                known.add(path)
                if target == table and value in moves:
                    new = moves[int(value)]
                    new = float(new) if isinstance(value, float) else new
                    result.refs.append((other, rid, path, value, new))
                    changed.setdefault((other, rid), copy.deepcopy(body))
                    set_path(changed[other, rid], path, new)
            for path, value in _numbers(body):
                if value in moves and path not in known and path != (own_id,):
                    result.same_number.append((other, rid, path, int(value)))
    for old, new in moves.items():
        body = changed.setdefault((table, old), copy.deepcopy(session.get(table, old)))
        set_path(body, (id_field,), new)
    waiting = sorted(set(changed) & unsaved)
    if waiting:
        result.errors.append("Save or discard your changes to these records first: "
                             + ", ".join(f"{t} #{r}" for t, r in waiting[:12]) + ("…" if len(waiting) > 12 else ""))
        return result

    # Files.
    for (other, rid), body in changed.items():
        for path, message in session.schema.validate(other, body):
            if "unknown field" not in message:
                result.errors.append(f"{other} #{rid} {path_text(path)}: {message}")
        verdict = check_records(other, [body])[0]
        if verdict:
            result.errors.append(f"{other} #{rid}: rejected by the modloader structs: {verdict}")
        result.touched.setdefault(other, set()).add(rid)
        if other == table and rid in moves:
            sources = session.mod.table(table).sources.get(rid, [])
            full = [f.path.name for f in sources if f.kind == FULL]
            if len(full) > 1:
                result.errors.append(f"{len(full)} files use ID {rid} ({', '.join(full)}). If they are different records, "
                                     "change the ID inside one of the files first")
                continue
            step = session.mod.plan_save(table, rid, body)
            contents = {f.path: read_json(f.path) for f in sources if f.path not in step["remove"]}
            contents.update(step["writes"])
            result.removes += [f.path for f in sources]
            for path, content in contents.items():
                name = path.name
                if re.match(rf"{rid}(?!\d)", name):  # a name without the ID stays as it is
                    name = str(moves[rid]) + name[len(str(rid)):]
                target = path.with_name(name)
                if target in result.writes:
                    result.errors.append(f"Two records would be written to {name}")
                result.writes[target] = content
        else:
            step = session.mod.plan_save(other, rid, body)
            result.writes.update(step["writes"])
            result.removes += step["remove"]
    result.removes = [p for p in result.removes if p not in result.writes]
    replaced = {f.path for t, rids in result.touched.items() for r in rids for f in session.mod.table(t).sources.get(r, [])}
    result.errors += [f"{path.name} already exists" for path in result.writes if path.exists() and path not in replaced]
    result.mentions = _mentions(session, moves)
    return result


def apply(session, result: ReidPlan) -> None:
    """Write the plan. Raises OSError (with every file put back) when something can't be written."""
    if not result.ok:
        raise ValueError("the plan has errors")
    before: dict[Path, bytes | None] = {}
    for path in [*result.writes, *result.removes]:
        before[path] = path.read_bytes() if path.is_file() else None
    try:
        for path in before:
            session.mod._backup(path)
        for path, body in result.writes.items():
            write_json(path, body)
        for path in result.removes:
            path.unlink(missing_ok=True)
    except OSError:
        for path, data in before.items():
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            except OSError:
                pass  # the backup folder still has it
        for table in result.touched:
            session.mod.invalidate(table)
        raise
    session.ids_changed(result)
