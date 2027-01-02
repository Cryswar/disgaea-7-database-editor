# SPDX-License-Identifier: GPL-3.0-or-later
"""The game's Lua scripts (data/script/*.lub) and a mod's replacements.

The .lub files are compiled Lua 5.3. They are read straight from data.dat and turned
back into source by unluac (data/lua/unluac.jar, needs Java: the jdk4py package, or any
installed Java). All of them convert in a second or two; the result is kept in
cache/scripts/ until data.dat changes.

A mod replaces or adds a script with a plain text file: <mod>/files/data/script/<name>.lua.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from .env import CACHE_DIR, DATA_DIR
from .mapfile import FullFS

LUA_DIR = DATA_DIR / "lua"
SCRIPT_ROOT = "data/script/"
CACHE = CACHE_DIR / "scripts"
LUB_MAGIC = b"\x1bLua"
SCRIPT = "#script"  # stands in for a table name where the editor links to a script

# Record fields that hold a script name: table -> {field: what it is}
SCRIPT_FIELDS = {
    "act": {"scriptFileName": "", "scriptFileName_omit": "short version", "scriptFileName_veryomit": "shortest version"},
    "stage": {"metaScript": ""},
    "demo": {"fileName": ""},
    "character": {"deadEffectScriptModule": "defeat effect"},
    "ai": {"scriptName": ""},
}
CATEGORIES = [  # id, label, name prefixes
    ("act", "Skills & specials", ("act",)),
    ("map", "Stages & maps", ("map",)),
    ("talk", "Talks & cutscenes", ("talk",)),
    ("ai", "AI", ("ai_",)),
    ("other", "Other", ()),
]
NAME = re.compile(r"[A-Za-z0-9_]+\Z")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ScriptError(RuntimeError):
    pass


def category(name: str) -> str:
    return next((c for c, _label, prefixes in CATEGORIES if name.lower().startswith(prefixes or ("\0",))), "other")


# -- Java / unluac -------------------------------------------------------------------
def java() -> str:
    """Path of a Java to run unluac with."""
    try:
        from jdk4py import JAVA

        path = Path(JAVA)
        if path.is_file() or path.with_suffix(".exe").is_file():
            return str(path)
    except ImportError:
        pass
    home = os.environ.get("JAVA_HOME")
    found = shutil.which("java", path=str(Path(home) / "bin")) if home else None
    found = found or shutil.which("java")
    if not found:
        raise ScriptError("Converting the game's scripts needs Java, which the editor's launcher installs. "
                          "Start the editor with its launcher while online, or install Java yourself.")
    return found


def decompile(chunks: dict[str, bytes]) -> tuple[dict[str, str], dict[str, str]]:
    """Compiled Lua -> source. Returns ({name: source}, {name: error})."""
    if not chunks:
        return {}, {}
    command = java()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lua_", dir=CACHE_DIR) as tmp:
        work = Path(tmp)
        # Everything is copied in and named relative to the working folder: Java on Windows
        # cannot be relied on for arguments with characters outside the system's code page.
        for name in ("unluac.jar", "ScriptBatch.class"):
            shutil.copyfile(LUA_DIR / name, work / name)
        (work / "in").mkdir()
        (work / "out").mkdir()
        names = list(chunks)
        for index, name in enumerate(names):
            (work / "in" / str(index)).write_bytes(chunks[name])
        try:
            result = subprocess.run(
                [command, "-Xss16m", "-cp", "unluac.jar" + os.pathsep + ".", "ScriptBatch", "in", "out"],
                cwd=work, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300, creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ScriptError(f"Could not run Java ({command}): {error}") from error
        if result.returncode:
            raise ScriptError(f"The Lua converter failed: {(result.stderr or result.stdout).strip()[-800:]}")
        errors = {}
        for line in result.stdout.splitlines():
            if line.startswith("ERROR "):
                _tag, index, text = line.split(" ", 2)
                errors[names[int(index)]] = text
        sources = {}
        for index, name in enumerate(names):
            path = work / "out" / str(index)
            if name not in errors:
                if path.is_file():
                    sources[name] = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
                else:
                    errors[name] = "no output"
    return sources, errors


# -- syntax --------------------------------------------------------------------------
_lua = None


def check_syntax(text: str) -> tuple[int, str] | None:
    """(line, message) of the first syntax error, None if it compiles. Nothing is run."""
    global _lua
    if _lua is None:
        from lupa import lua53

        runtime = lua53.LuaRuntime(encoding=None, register_eval=False, register_builtins=False)
        _lua = runtime.eval(b'function(s) local f, e = load(s, "=script", "t") return e or "" end')
    error = bytes(_lua(text.encode("utf-8"))).decode("utf-8", "replace")
    if not error:
        return None
    match = re.match(r"script:(\d+): (.*)", error, re.S)
    return (int(match[1]), match[2]) if match else (1, error)


TOKEN = re.compile(r"""
    (?P<comment>--\[(?P<c>=*)\[.*?(?:\](?P=c)\]|\Z)|--[^\n]*)
  | (?P<string>\[(?P<s>=*)\[.*?(?:\](?P=s)\]|\Z)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?)
  | (?P<name>[A-Za-z_]\w*)
  | (?P<number>\d[\w.]*)
  | (?P<other>\.\.\.|\.\.|[^\s\w])
""", re.X | re.S)
KEYWORDS = frozenset("and break do else elseif end false for function goto if in local nil not or repeat return then true "
                     "until while".split())


def identifiers(text: str) -> set[str]:
    return {m.group() for m in TOKEN.finditer(text) if m.lastgroup == "name"} - KEYWORDS


def called_functions(text: str) -> list[tuple[int, str]]:
    """(offset, name) of every plain call Name(...); methods and table functions are left out."""
    tokens = [m for m in TOKEN.finditer(text) if m.lastgroup != "comment"]
    out = []
    for index, token in enumerate(tokens[:-1]):
        if token.lastgroup == "name" and token.group() not in KEYWORDS and tokens[index + 1].group() == "(":
            if index == 0 or tokens[index - 1].group() not in (".", ":", "function"):
                out.append((token.start(), token.group()))
    return out


def defined_names(text: str) -> set[str]:
    """Names the script itself gives a meaning: functions, parameters, locals, assigned globals."""
    code = TOKEN.sub(lambda m: " " if m.lastgroup == "comment" else '""' if m.lastgroup == "string" else m.group(), text)
    names: set[str] = set()
    for match in re.finditer(r"\bfunction\b\s*([\w.:]*)\s*\(([^)]*)\)", code):
        names.update(re.findall(r"\w+", match[1]))
        names.update(re.findall(r"\w+", match[2]))
    for match in re.finditer(r"\b(?:local|for)\s+(?:function\s+)?(\w+(?:\s*,\s*\w+)*)", code):
        names.update(re.findall(r"\w+", match[1]))
    for match in re.finditer(r"(?<![.:\w])(\w+(?:\s*,\s*\w+)*)\s*=(?!=)", code):
        names.update(re.findall(r"\w+", match[1]))
    return names


# -- files ---------------------------------------------------------------------------
@dataclass
class ModScript:
    """A script file of the mod."""

    name: str
    path: Path
    data: bytes
    text: str
    encoding: str = "utf-8"
    newline: str = "\n"
    compiled: bool = False  # a .lub: `text` is the converted source
    error: str = ""
    hides: list | tuple = ()  # further files with the same name, which the game never sees


def decode(data: bytes) -> tuple[str, str]:
    for encoding in ("utf-8", "cp932"):
        try:
            text = data.decode(encoding)
            if text.encode(encoding) == data:
                return text, encoding
        except UnicodeError:
            pass
    return data.decode("latin-1"), "latin-1"


def load_script(name: str, path: Path) -> ModScript:
    data = path.read_bytes()
    if data.startswith(LUB_MAGIC):
        sources, errors = {}, {}
        try:
            sources, errors = decompile({name: data})
        except ScriptError as error:
            errors = {name: str(error)}
        return ModScript(name, path, data, sources.get(name, ""), compiled=True, error=errors.get(name, ""))
    text, encoding = decode(data)
    newline = "\r\n" if text.count("\r\n") * 2 > text.count("\n") else "\n"
    return ModScript(name, path, data, text.replace("\r\n", "\n"), encoding, newline)


class ScriptLibrary:
    """Every script of the game plus those of the open mod."""

    def __init__(self, game_dir: Path):
        self.game_dir = game_dir
        self.sources: dict[str, str] = {}  # game scripts as Lua source, by lower-case name
        self.hashes: dict[str, str] = {}  # sha1 of the compiled originals
        self.errors: dict[str, str] = {}
        self.ready = False
        self._known: set[str] | None = None
        self._exe: bytes | None = None
        self._lock = threading.Lock()

    def _stamp(self) -> str:
        stat = (self.game_dir / "data.dat").stat()
        return f"1:{stat.st_size}:{stat.st_mtime_ns}"

    def load(self) -> None:
        """Read the cache, or extract and convert everything. Safe to call from a worker thread."""
        with self._lock:
            if self.ready:
                return
            index_file = CACHE / "scripts.json"
            stamp = self._stamp()
            try:
                raw = json.loads(index_file.read_text(encoding="utf-8"))
                if raw["stamp"] == stamp:
                    self.sources, self.hashes, self.errors = raw["sources"], raw["hashes"], raw["errors"]
                    self.ready = True
                    return
            except (OSError, ValueError, KeyError, TypeError):
                pass
            archive = FullFS(self.game_dir / "data.dat")
            chunks = {name[len(SCRIPT_ROOT):-4]: archive.read(name) for name in archive.names()
                      if name.startswith(SCRIPT_ROOT) and name.endswith(".lub")}
            if not chunks:
                raise ScriptError("The game's data.dat holds no scripts.")
            sources, errors = decompile(chunks)
            if not sources:
                raise ScriptError(f"No script could be converted: {next(iter(errors.values()), '')}")
            self.hashes = {name: hashlib.sha1(data).hexdigest() for name, data in chunks.items()}
            self.sources, self.errors = sources, errors
            self.ready = True
            CACHE.mkdir(parents=True, exist_ok=True)
            temp = CACHE / f"scripts.{os.getpid()}.tmp"
            temp.write_text(json.dumps({"stamp": stamp, "sources": sources, "hashes": self.hashes, "errors": errors},
                                       ensure_ascii=False), encoding="utf-8")
            os.replace(temp, index_file)

    def known_names(self) -> set[str]:
        """Every identifier the game's own scripts use."""
        if self._known is None:
            self._known = set()
            for text in self.sources.values():
                self._known |= identifiers(text)
        return self._known

    def _in_exe(self, name: str) -> bool:
        """Is it a function built into the game? Their names are plain strings in the exe."""
        if self._exe is None:
            try:
                self._exe = (self.game_dir / "Disgaea7.exe").read_bytes()
            except OSError:
                self._exe = b""
        return not self._exe or b"\0" + name.encode() + b"\0" in self._exe

    def unknown_calls(self, text: str, mod_texts=()) -> list[tuple[int, str]]:
        """(line, function) of calls that nothing in the game's or the mod's scripts mentions."""
        calls = called_functions(text)
        suspects = {name for _pos, name in calls} - self.known_names() - LUA_FUNCTIONS - defined_names(text)
        for other in mod_texts if suspects else ():
            suspects -= defined_names(other)
        suspects = {name for name in suspects if not self._in_exe(name)}
        seen, out = set(), []
        for pos, name in calls:
            if name in suspects and name not in seen:
                seen.add(name)
                out.append((text.count("\n", 0, pos) + 1, name))
        return out


LUA_FUNCTIONS = frozenset("assert collectgarbage dofile error getmetatable ipairs load loadfile next pairs pcall print rawequal "
                          "rawget rawlen rawset require select setmetatable tonumber tostring type xpcall".split())


class ModScripts:
    """The script files of one mod folder."""

    def __init__(self, mod_dir: Path):
        self.mod_dir = mod_dir
        self.folder = mod_dir / "files" / "data" / "script"
        self.files: dict[str, ModScript] = {}
        self.scan()

    def _roots(self) -> list[Path]:
        return [self.folder, self.mod_dir / "scripts"]

    def scan(self) -> None:
        """Re-read the folder. Files that did not change keep their ModScript object."""
        known = {f.path: f for f in self.files.values()}
        found: dict[str, list[Path]] = {}
        for root in self._roots():  # the modloader's order: .lub before .lua, files/ before scripts/
            if root.is_dir():
                paths = [p for p in root.rglob("*") if p.suffix.lower() in (".lub", ".lua") and p.is_file()]
                for path in sorted(paths, key=lambda p: (p.suffix.lower() != ".lub", str(p).lower())):
                    found.setdefault(path.relative_to(root).with_suffix("").as_posix().casefold(), []).append(path)
        files = {}
        for name, (path, *hidden) in found.items():
            old = known.get(path)
            try:
                same = old is not None and path.read_bytes() == old.data
                files[name] = old if same else load_script(name, path)
            except OSError as error:
                files[name] = ModScript(name, path, b"", "", error=str(error))
            files[name].hides = hidden
        self.files = files

    def target(self, name: str) -> Path:
        """Where saving `name` as Lua source writes."""
        old = self.files.get(name.casefold())
        if old is None:
            return self.folder / f"{name}.lua"
        return old.path.with_suffix(".lua") if old.compiled else old.path

    def encoded(self, name: str, text: str) -> bytes:
        old = self.files.get(name.casefold())
        newline, encoding = (old.newline, old.encoding) if old and not old.compiled else ("\n", "utf-8")
        return text.replace("\n", newline).encode(encoding)

    def changed_on_disk(self, name: str) -> bool:
        """Did another program change the file since it was read?"""
        old = self.files.get(name.casefold())
        try:
            if old is None:
                return self.target(name).exists()
            return old.path.read_bytes() != old.data
        except OSError:
            return True

    def write(self, name: str, text: str, backup) -> ModScript:
        """Save as Lua source; `backup(path)` is called for every file about to change."""
        key, old = name.casefold(), self.files.get(name.casefold())
        path, data = self.target(name), self.encoded(name, text)
        path.parent.mkdir(parents=True, exist_ok=True)
        backup(path)
        temp = path.with_name(path.name + ".tmp")
        temp.write_bytes(data)
        os.replace(temp, path)
        if old is not None and old.path != path:  # the .lub would win over the new .lua
            backup(old.path)
            old.path.unlink(missing_ok=True)
        self.files[key] = load_script(key, path)
        return self.files[key]

    def remove(self, name: str, backup) -> None:
        old = self.files.pop(name.casefold())
        for path in (old.path, *old.hides):
            backup(path)
            path.unlink(missing_ok=True)


def script_usage(session) -> dict[str, list[tuple[str, int, str]]]:
    """Which records run a script: lower-case name -> [(table, record id, how)]."""
    from .talk_guide import SCRIPTS

    usage: dict[str, list[tuple[str, int, str]]] = {}
    for table, fields in SCRIPT_FIELDS.items():
        if table not in session.schema.table_structs:
            continue
        for rid in session.ids(table):
            record = session.get(table, rid)
            for field_name, how in fields.items():
                name = record.get(field_name)
                if name:
                    usage.setdefault(name.casefold(), []).append((table, rid, how))
    for rid in session.ids("talk"):
        names = {c["textArg"][0].casefold() for c in session.get("talk", rid)["commands"]
                 if c["id"] in SCRIPTS and c["textArg"] and c["textArg"][0]}
        for name in names:
            usage.setdefault(name, []).append(("talk", rid, ""))
    return usage
