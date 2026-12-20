# SPDX-License-Identifier: GPL-3.0-or-later
"""Battle-map files (.ced): the terrain grid the stage editor draws.

A .ced is `DISGAEA6MAPVER10` followed by tagged chunks: an 8-byte ASCII tag,
a u32 record count, then the records. Most chunks describe the 3D scene
(MATERIAL, MODEL3D, lights, post effects, STRBUFFS); the gameplay grid is
`DIS6GND`: one 0x28-byte record per cell.

DIS6GND cell (verified against every vanilla battle placement):
  +0x04  i16  height (the map row's `baseHeight` is the floor; game divides by 10)
  +0x0c  u8   x      (= placement posX)
  +0x0d  u8   z      (= placement posZ)
  +0x1a  u8   1 = not walkable (walls, void, scenery)
  other bytes are kept but not interpreted yet (+0x0e/+0x0f/+0x20/+0x24 look like
  surface / area classes).

Files come from the game's data/map_1_00.dat (FAFULLFS, stored uncompressed)
unless the mod ships a loose copy under files/<path>.
"""

from __future__ import annotations

import struct
import threading
from dataclasses import dataclass, field
from pathlib import Path

FS_MAGIC = b"FAFULLFS"
CED_MAGIC = b"DISGAEA6MAPVER"
CELL_SIZE = 0x28


def _norm(path: str) -> str:
    return path.replace("\\", "/").lstrip("/")


class FullFS:
    """Read-only, case-insensitive FAFULLFS archive."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self.entries: dict[str, tuple[int, int]] = {}  # casefolded path -> (offset, size)
        with path.open("rb") as handle:
            header = handle.read(40)
            if header[:8] != FS_MAGIC:
                raise ValueError(f"{path} is not a FAFULLFS archive")
            count = struct.unpack_from("<I", header, 8)[0]
            paths_offset, paths_size, info_offset = struct.unpack_from("<QQQ", header, 16)
            handle.seek(paths_offset)
            paths = handle.read(paths_size)
            handle.seek(info_offset)
            info = handle.read(count * 48)
        for index in range(count):
            _key, name_off, _decoded, size, offset, _ts = struct.unpack_from("<6Q", info, index * 48)
            end = paths.index(b"\0", name_off)
            name = _norm(paths[name_off:end].decode("utf-8"))
            self.entries[name.casefold()] = (offset, size)

    def __contains__(self, path: str) -> bool:
        return _norm(path).casefold() in self.entries

    def read(self, path: str) -> bytes:
        offset, size = self.entries[_norm(path).casefold()]
        with self._lock, self.path.open("rb") as handle:
            handle.seek(offset)
            return handle.read(size)

    def names(self) -> list[str]:
        return list(self.entries)


@dataclass
class Cell:
    x: int
    z: int
    height: int
    blocked: bool
    raw: bytes = b""


@dataclass
class MapGrid:
    width: int
    depth: int
    cells: dict[tuple[int, int], Cell] = field(default_factory=dict)
    model_count: int = 0
    source: str = ""

    def cell(self, x: int, z: int) -> Cell | None:
        return self.cells.get((x, z))

    def walkable(self, x: int, z: int) -> bool:
        cell = self.cells.get((x, z))
        return cell is not None and not cell.blocked

    @property
    def height_range(self) -> tuple[int, int]:
        heights = [c.height for c in self.cells.values() if not c.blocked] or [0]
        return min(heights), max(heights)


def iter_chunks(data: bytes):
    """Yield (tag, offset) for every chunk tag found by walking the known strides.

    Chunk record sizes vary by tag, so this simply scans for the tags we need."""
    for tag in (b"DIS6GND\0", b"MODEL3D\0"):
        index = data.find(tag, 16)
        if index >= 0:
            yield tag.rstrip(b"\0").decode(), index


def parse_ced(data: bytes, source: str = "") -> MapGrid | None:
    """Terrain grid of a .ced, or None if the file has no DIS6GND chunk."""
    if data[:14] != CED_MAGIC:
        raise ValueError("not a Disgaea map file")
    chunks = dict(iter_chunks(data))
    if "DIS6GND" not in chunks:
        return None
    offset = chunks["DIS6GND"]
    count = struct.unpack_from("<I", data, offset + 8)[0]
    base = offset + 12
    if base + count * CELL_SIZE > len(data):
        raise ValueError("DIS6GND runs past the end of the file")
    cells: dict[tuple[int, int], Cell] = {}
    width = depth = 0
    for index in range(count):
        rec = data[base + index * CELL_SIZE: base + (index + 1) * CELL_SIZE]
        x, z = rec[0x0C], rec[0x0D]
        height = struct.unpack_from("<h", rec, 4)[0]
        cells[(x, z)] = Cell(x, z, height, rec[0x1A] != 0, rec)
        width, depth = max(width, x + 1), max(depth, z + 1)
    models = 0
    if "MODEL3D" in chunks:
        models = struct.unpack_from("<I", data, chunks["MODEL3D"] + 8)[0]
    return MapGrid(width, depth, cells, models, source)


class MapFiles:
    """Finds and parses .ced files for a session (mod loose file first, then the game)."""

    def __init__(self, game_dir: Path, mod_dir: Path | None):
        self.game_dir, self.mod_dir = game_dir, mod_dir
        self._archive: FullFS | None = None
        self._archive_error = ""
        self._grids: dict[str, MapGrid | None] = {}
        self.errors: dict[str, str] = {}

    @property
    def archive(self) -> FullFS | None:
        if self._archive is None and not self._archive_error:
            path = self.game_dir / "data" / "map_1_00.dat"
            try:
                self._archive = FullFS(path)
            except (OSError, ValueError) as error:
                self._archive_error = str(error)
        return self._archive

    def loose_path(self, path: str) -> Path | None:
        if self.mod_dir is None:
            return None
        candidate = self.mod_dir / "files" / _norm(path)
        if candidate.is_file():
            return candidate
        # Case-insensitive fallback (vanilla paths mix story_MAP / story_map).
        folder = self.mod_dir / "files"
        for part in _norm(path).split("/"):
            if not folder.is_dir():
                return None
            match = next((p for p in folder.iterdir() if p.name.casefold() == part.casefold()), None)
            if match is None:
                return None
            folder = match
        return folder if folder.is_file() else None

    def exists(self, path: str) -> bool:
        if not path:
            return False
        if self.loose_path(path) is not None:
            return True
        archive = self.archive
        return archive is not None and path in archive

    def read(self, path: str) -> tuple[bytes, str]:
        loose = self.loose_path(path)
        if loose is not None:
            return loose.read_bytes(), str(loose)
        archive = self.archive
        if archive is None:
            raise FileNotFoundError(self._archive_error or "map archive missing")
        return archive.read(path), f"map_1_00.dat:{_norm(path)}"

    def grid(self, path: str) -> MapGrid | None:
        """Parsed grid (cached); None when missing or unreadable (see .errors)."""
        key = _norm(path).casefold()
        if key not in self._grids:
            grid = None
            try:
                if not path:
                    raise FileNotFoundError("no map file")
                data, source = self.read(path)
                grid = parse_ced(data, source)
                if grid is None:
                    self.errors[key] = "the map file has no terrain grid (DIS6GND)"
            except KeyError:
                self.errors[key] = f"{path} is not in the game's map archive"
            except (OSError, ValueError) as error:
                self.errors[key] = str(error)
            self._grids[key] = grid
        return self._grids[key]

    def error(self, path: str) -> str:
        return self.errors.get(_norm(path).casefold(), "")
