# SPDX-License-Identifier: GPL-3.0-or-later
"""Paths, game-install discovery and persistent editor settings."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = APP_DIR / "editor_config.json"
CACHE_DIR = APP_DIR / "cache"
TOOLS_DIR = APP_DIR / "tools"
DATA_DIR = APP_DIR / "data"
KNOWLEDGE_DIR = APP_DIR / "knowledge"
BACKUP_DIR = APP_DIR / "backups"

D7_FOLDER = "Disgaea 7 Vows of the Virtueless"
# "es" (Spanish) was added by the Disgaea 7 Complete update (Dec 2026).
LANGUAGES = ("en", "jp", "fr", "zhCn", "zhCht", "kr", "es")
LANGUAGE_NAMES = {
    "en": "English",
    "jp": "Japanese",
    "fr": "French",
    "zhCn": "Chinese (Simplified)",
    "zhCht": "Chinese (Traditional)",
    "kr": "Korean",
    "es": "Spanish",
}


@dataclass
class Settings:
    mod_dir: str = ""
    language: str = "en"
    recent_mods: list = field(default_factory=list)
    theme: str = "dark"
    geometry: str = ""
    splitter: str = ""
    last_table: str = "evility"
    extra: dict = field(default_factory=dict)

    def save(self) -> None:
        try:
            CONFIG_PATH.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    @classmethod
    def load(cls) -> "Settings":
        if CONFIG_PATH.is_file():
            try:
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
            except Exception:
                pass
        return cls()

    def remember_mod(self, path: str) -> None:
        self.mod_dir = path
        recent = [p for p in self.recent_mods if p != path]
        self.recent_mods = [path, *recent][:10]


def is_d7_install(path: Path) -> bool:
    return bool(str(path)) and (path / "data.dat").is_file() and (path / "Disgaea7.exe").is_file()


def game_dir_for_mod(mod_dir: Path) -> Path | None:
    """A mod lives at <game>/mods/<mod>; walk up until a D7 install is found."""
    for parent in [mod_dir, *mod_dir.parents]:
        if is_d7_install(parent):
            return parent
    return None


def _steam_libraries() -> list[Path]:
    roots: list[Path] = []
    try:
        import winreg

        for hive, key in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    for name in ("SteamPath", "InstallPath"):
                        try:
                            roots.append(Path(winreg.QueryValueEx(handle, name)[0]))
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    if os.name == "nt":
        roots.append(Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Steam")
    else:
        # Linux Steam (native, Debian/Ubuntu layout, Flatpak); the game itself runs through Proton.
        home = Path.home()
        roots += [home / "Library" / "Application Support" / "Steam",
                  home / ".steam" / "steam", home / ".local" / "share" / "Steam",
                  home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"]
    libraries: list[Path] = []
    for root in roots:
        libraries.append(root)
        vdf = root / "steamapps" / "libraryfolders.vdf"
        if vdf.is_file():
            text = vdf.read_text(encoding="utf-8", errors="ignore")
            for match in re.finditer(r'"path"\s+"([^"]+)"', text):
                libraries.append(Path(match.group(1).replace("\\\\", "\\")))
    unique: list[Path] = []
    for library in libraries:
        if library not in unique:
            unique.append(library)
    return unique


def find_d7_install() -> Path | None:
    for library in _steam_libraries():
        candidate = library / "steamapps" / "common" / D7_FOLDER
        if is_d7_install(candidate):
            return candidate
    return None
