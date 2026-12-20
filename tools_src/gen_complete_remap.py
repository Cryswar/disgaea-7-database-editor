# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate data/complete_remap.json: record IDs the Disgaea 7 Complete update (Dec 2026) moved.

Vanilla records are matched by enumName between the pre-update data (one JSON per record, as
extracted before the update, e.g. ../Database/<table>/*.json) and the current cache dump
(cache/vanilla/<table>.json, built from the updated data.dat). Only IDs whose record moved
are listed, plus pre-update IDs whose record is gone, plus "added": IDs that were free before
the update and are vanilla records now (a mod's own new record there now replaces it).
The file holds numeric mappings only.

    py tools_src/gen_complete_remap.py [path/to/pre-update/Database]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
OLD_DEFAULT = APP.parent / "Database"
NEW = APP / "cache" / "vanilla"
OUT = APP / "data" / "complete_remap.json"


def main() -> int:
    old_root = Path(sys.argv[1]) if len(sys.argv) > 1 else OLD_DEFAULT
    out: dict[str, dict] = {}
    for new_file in sorted(NEW.glob("*.json")):
        table = new_file.stem
        old_dir = old_root / table
        rows = json.loads(new_file.read_text(encoding="utf-8"))
        if not old_dir.is_dir() or not rows or not ({"ID", "id"} & rows[0].keys()):
            continue
        key = "ID" if "ID" in rows[0] else "id"
        old_ids: set[int] = set()
        new_by_enum: dict[str, int] = {}
        dupes: set[str] = set()
        for r in rows:
            e = r.get("enumName")
            if e:
                if e in new_by_enum:
                    dupes.add(e)
                new_by_enum.setdefault(e, r[key])
        new_ids = {r[key] for r in rows}
        moved, gone = {}, set()
        for path in old_dir.glob("*.json"):
            o = json.loads(path.read_text(encoding="utf-8"))
            e, oid = o.get("enumName"), o.get(key)
            if isinstance(oid, int):
                old_ids.add(oid)
            if not e or e in dupes or not isinstance(oid, int):
                continue
            if e in new_by_enum:
                if new_by_enum[e] != oid:
                    moved[str(oid)] = new_by_enum[e]
            else:
                gone.add(str(oid))
        added = {str(v) for v in new_ids - old_ids}
        if moved or gone or added:
            out[table] = {
                "moved": dict(sorted(moved.items(), key=lambda kv: int(kv[0]))),
                "gone": sorted(gone, key=int),
                "added": sorted(added, key=int),
            }
            print(f"{table}: {len(moved)} moved, {len(gone)} gone, {len(added)} added")
    # Not a table: effect value.type codes (a switch in GameEffect::calcEntryValue). Complete inserted a
    # new type 15, so every pre-update type 15-70 is one higher now (re/complete/docs/EFFECTS_COMPLETE.md;
    # vanilla records were shifted the same way).
    out["value_types"] = {"moved": {str(v): v + 1 for v in range(15, 71)}, "gone": [], "added": []}
    OUT.write_text(json.dumps({"about": "Pre-update ID -> Disgaea 7 Complete ID, matched by enumName "
                               "(tools_src/gen_complete_remap.py).", "tables": out}, indent=1) + "\n", encoding="utf-8")
    print(f"-> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
