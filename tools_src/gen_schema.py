# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate data/schema.json from Makai Modloader's databases-d7 record structs.

The editor builds every form, default record and type check from this file, so
it matches the serde structs the modloader deserializes mod JSON with.

    py tools_src/gen_schema.py [path/to/databases-d7]
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
# databases-d7-complete = the record layouts of Disgaea 7 Complete (Dec 2026 update); the
# pre-update layouts stay in databases-d7 for reference.
DEFAULT_CRATE = APP_DIR / "tools_src" / "makaikit" / "databases-d7-complete"
TOOL_MAIN = APP_DIR / "tools_src" / "d7db-tool" / "src" / "main.rs"
OUT = APP_DIR / "data" / "schema.json"

INT_TYPES = {"i8", "i16", "i32", "i64", "u8", "u16", "u32", "u64"}
FLOAT_TYPES = {"f32", "f64"}

STRUCT_RE = re.compile(r"((?:#\[[^\]]*\]\s*)*)pub struct (\w+)\s*\{(.*?)\n\}", re.S)
FIELD_RE = re.compile(r"((?:#\[[^\]]*\]\s*)*)(?:pub\s+)?(r#)?(\w+)\s*:\s*([^,\n]+?)\s*,?\s*\n")
COMMENT_RE = re.compile(r"//[^\n]*")


def camel(name: str) -> str:
    parts = name.split("_")
    return parts[0] + "".join(p[:1].upper() + p[1:] for p in parts[1:])


def parse_type(text: str, module: str, structs: dict) -> dict:
    text = text.strip()
    if text in INT_TYPES:
        return {"kind": "int", "rust": text}
    if text in FLOAT_TYPES:
        return {"kind": "float", "rust": text}
    if text == "String":
        return {"kind": "string"}
    m = re.fullmatch(r"Vec<(.+)>", text)
    if m:
        return {"kind": "vec", "item": parse_type(m.group(1), module, structs)}
    m = re.fullmatch(r"\[(.+);\s*(\d+)\]", text)
    if m:
        return {"kind": "array", "len": int(m.group(2)), "item": parse_type(m.group(1), module, structs)}
    for key in (f"{module}::{text}", f"lib::{text}"):
        if key in structs:
            return {"kind": "struct", "ref": key}
    raise ValueError(f"{module}: unknown type {text!r}")


def main() -> None:
    crate = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CRATE
    raw: dict[str, tuple[str, str]] = {}
    for path in sorted((crate / "src").glob("*.rs")):
        module = "lib" if path.stem == "lib" else path.stem
        text = path.read_text(encoding="utf-8")
        for attrs, name, body in STRUCT_RE.findall(text):
            raw[f"{module}::{name}"] = (attrs, body)

    structs: dict[str, dict] = {}
    for key in raw:
        structs[key] = {}
    for key, (attrs, body) in raw.items():
        module = key.split("::")[0]
        camel_case = 'rename_all = "camelCase"' in attrs
        fields = []
        for f_attrs, _raw, rust_name, type_text in FIELD_RE.findall(COMMENT_RE.sub("", body) + "\n"):
            rename = re.search(r'rename\s*=\s*"([^"]+)"', f_attrs)
            json_name = rename.group(1) if rename else (camel(rust_name) if camel_case else rust_name)
            field = {"name": json_name, "rust": rust_name, "type": parse_type(type_text, module, structs)}
            if re.search(r"serde\([^)]*\bdefault\b", f_attrs):
                field["optional"] = True  # #[serde(default)]: mod JSON may leave it out
            fields.append(field)
        structs[key] = {"fields": fields}

    tables = {}
    for name, type_name in re.findall(r'"(\w+)"\s*=>\s*(\w+)', TOOL_MAIN.read_text(encoding="utf-8")):
        matches = [k for k in structs if k.split("::")[1] == type_name and k.split("::")[0] != "lib"]
        if len(matches) != 1:
            raise SystemExit(f"table {name}: cannot resolve {type_name} ({matches})")
        tables[name] = {"struct": matches[0]}

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"tables": tables, "structs": structs}, indent=1) + "\n", encoding="utf-8")
    print(f"{len(tables)} tables, {len(structs)} structs -> {OUT}")


if __name__ == "__main__":
    main()
