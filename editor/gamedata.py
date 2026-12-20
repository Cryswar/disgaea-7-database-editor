# SPDX-License-Identifier: GPL-3.0-or-later
"""Vanilla tables (dumped from the game's data.dat) and the d7db-tool wrapper.

`d7db-tool dump` decodes every database in data.dat in well under a second,
writing one compact JSON array per table to cache/vanilla/. The dump is
refreshed whenever data.dat changes (game updates).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .env import CACHE_DIR, TOOLS_DIR

# Each release contains one native helper.
TOOL = TOOLS_DIR / ("d7db-tool.exe" if os.name == "nt" else "d7db-tool")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ToolError(RuntimeError):
    pass


def tool_command() -> list[str]:
    """How to start d7db-tool on this OS."""
    if TOOL.is_file():
        if os.name != "nt" and not os.access(TOOL, os.X_OK):
            # Zips made on Windows can drop the executable bit.
            try:
                TOOL.chmod(TOOL.stat().st_mode | 0o111)
            except OSError:
                pass
        return [str(TOOL)]
    exe = TOOLS_DIR / "d7db-tool.exe"
    wine = shutil.which("wine") if os.name != "nt" else None
    if exe.is_file() and wine:
        return [wine, str(exe)]
    raise ToolError(f"Missing helper: {TOOL}\nExtract the release for your OS or see Building from source in README.md")


def _run(*args: str) -> subprocess.CompletedProcess:
    try:
        return _invoke(*args)
    except OSError as exc:
        raise ToolError(f"Could not run {TOOL}. Check your OS, CPU and file permissions.\n{exc}") from exc


def _invoke(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [*tool_command(), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=_NO_WINDOW,
    )


class VanillaDB:
    def __init__(self, game_dir: Path):
        self.game_dir = game_dir
        self.data_dat = game_dir / "data.dat"
        self.root = CACHE_DIR / "vanilla"
        self._rows: dict[str, list[dict]] = {}
        self._by_id: dict[str, dict[int, dict]] = {}

    def _stamp(self) -> str:
        stat = self.data_dat.stat()
        return f"{stat.st_size}:{stat.st_mtime_ns}:{TOOL.stat().st_mtime_ns if TOOL.is_file() else 0}"

    def ensure(self) -> bool:
        """Dump the game tables if the cache is stale. Returns True if it dumped."""
        stamp_file = self.root / ".stamp"
        stamp = self._stamp()
        if stamp_file.is_file() and stamp_file.read_text() == stamp:
            return False
        if self.root.exists():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True)
        result = _run("dump", str(self.data_dat), str(self.root))
        if result.returncode != 0:
            raise ToolError(f"d7db-tool dump failed:\n{result.stdout[-2000:]}\n{result.stderr[-2000:]}")
        stamp_file.write_text(stamp)
        return True

    def rows(self, table: str) -> list[dict]:
        if table not in self._rows:
            path = self.root / f"{table}.json"
            self._rows[table] = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        return self._rows[table]

    def by_id(self, table: str, id_field: str | None) -> dict[int, dict]:
        if table not in self._by_id:
            rows = self.rows(table)
            if id_field:
                self._by_id[table] = {row[id_field]: row for row in rows}
            else:
                self._by_id[table] = {}
        return self._by_id[table]


def check_records(table: str, records: list[dict]) -> list[str | None]:
    """Deserialize records with the modloader's own structs.

    Returns one entry per record: None when it parses, else the serde error.
    """
    if not records:
        return []
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="check_", suffix=".json", dir=CACHE_DIR)
    try:
        with open(handle, "w", encoding="utf-8") as out:
            json.dump(records, out, ensure_ascii=False)
        result = _run("check", table, name)
        if result.returncode not in (0, 1):
            raise ToolError(result.stderr.strip() or result.stdout.strip())
        verdicts = json.loads(result.stdout)
        return [None if v.get("ok") else v.get("error", "invalid") for v in verdicts]
    finally:
        Path(name).unlink(missing_ok=True)


_LOADER_CACHE: dict[str, tuple[int, bytes]] = {}


def modloader_repacks(game_dir: Path, table: str) -> bool | None:
    """Whether the installed D7 modloader applies mods/<mod>/databases/<table>/ overrides.

    Every table the loader repacks appears as a string literal in its DLL, so this
    is a plain byte search. None when the loader DLL is not found."""
    dll = game_dir / "mkplugins" / "makaikit_modloader_d7.dll"
    try:
        stamp = dll.stat().st_mtime_ns
    except OSError:
        return None
    cached = _LOADER_CACHE.get(str(dll))
    if cached is None or cached[0] != stamp:
        cached = (stamp, dll.read_bytes())
        _LOADER_CACHE[str(dll)] = cached
    return f'{table}'.encode() in cached[1]
