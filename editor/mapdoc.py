# SPDX-License-Identifier: GPL-3.0-or-later
"""Editable battle map (.ced) for the Maps workspace.

A map is edited on top of a template .ced: lights, post effects, materials and
(optionally) props are kept byte for byte, and only the DIS6GND terrain grid is
rewritten. See Map Creator Research/FINDINGS.md for the format.

DIS6GND cell, 0x28 bytes, stored x-major (index = x * depth + z) and always a full
rectangle - the game's ground mesh builder finds neighbours by array offset:
  +0x00 u32  small per-cell value (random in vanilla; kept)
  +0x04 i16  height in 1/10 units (10 = one block step)
  +0x06 i16  height offset (visible top = +4 plus +6; kept)
  +0x0c u8   x        +0x0d u8 z
  +0x0e i8   side texture (index into MATERIAL, -1 = none)
  +0x0f i8   top texture  (-1 = none)
  +0x10 i8   bottom texture
  +0x11..19  side / top / bottom atlas (columns, rows, tile; tile 255 = random)
  +0x1a u8   1 = not walkable
A hole is a cell with no textures, height 0, not walkable (the vanilla pattern).
"""

from __future__ import annotations

import random
import struct
from dataclasses import dataclass

from PySide6.QtGui import QUndoCommand

MAGIC = b"DISGAEA6MAPVER"
CELL_SIZE = 0x28
MATERIAL_SIZE = 0x5C
# chunks emptied when a template is used for its style only (record sizes from CMapDataBase)
PROP_CHUNKS = {b"MODEL3D\0": 0x70, b"PRIMPLAN": 0x58, b"PRIMBOX\0": 0x58, b"PRIMCYL\0": 0x64, b"FFEECT\0\0": 0x6C}
MAX_SIDE = 200
HOLE = None  # terrain spec for a hole


@dataclass(frozen=True)
class Material:
    index: int
    name: str
    albedo: str  # data/model/.../*.nltx path, '' if unknown

    @property
    def label(self) -> str:
        return f"{self.index} · {self.name or 'material'}"


def _chunk(data: bytes, tag: bytes) -> tuple[int, int]:
    at = data.find(tag.ljust(8, b"\0"), 16)
    return (at, struct.unpack_from("<I", data, at + 8)[0]) if at >= 0 else (-1, 0)


def _strings(data: bytes) -> bytes:
    at, size = _chunk(data, b"STRBUFFS")
    return data[at + 12: at + 12 + size] if at >= 0 else b""


def _cstr(blob: bytes, offset: int) -> str:
    if offset >= len(blob):
        return ""
    end = blob.find(b"\0", offset)
    return blob[offset: end if end >= 0 else len(blob)].decode("utf-8", "replace")


def albedo_path(art: str) -> str:
    """artwork\\model\\map\\X\\T_..._D.tga -> data/model/map/x/t_..._d.nltx (lower case, as stored)."""
    art = art.replace("\\", "/").lower()
    if "artwork/model/" not in art:
        return ""
    return "data/model/" + art.split("artwork/model/", 1)[1].rsplit(".", 1)[0] + ".nltx"


def read_materials(data: bytes) -> list[Material]:
    at, count = _chunk(data, b"MATERIAL")
    strings = _strings(data)
    out = []
    for i in range(max(0, count)):
        rec = struct.unpack_from("<4I", data, at + 12 + i * MATERIAL_SIZE)
        out.append(Material(i, _cstr(strings, rec[1]), albedo_path(_cstr(strings, rec[2]))))
    return out


def strip_props(data: bytes) -> bytes:
    """Template bytes with models, primitive shapes and effects removed (count 0)."""
    for tag, size in PROP_CHUNKS.items():
        at, count = _chunk(data, tag)
        if at < 0 or count == 0:
            continue
        data = data[:at + 8] + struct.pack("<I", 0) + data[at + 12 + count * size:]
    return data


class MapDocument:
    """Terrain grid of one .ced plus everything else as an opaque template."""

    def __init__(self, data: bytes, path: str = "", map_id: int = 0):
        if data[:14] != MAGIC:
            raise ValueError("not a Disgaea 7 map file (.ced)")
        at, count = _chunk(data, b"DIS6GND")
        if at < 0:
            raise ValueError("the map file has no terrain grid (DIS6GND)")
        self.path, self.map_id = path, map_id
        self.head = data[:at]
        self.tail = data[at + 12 + count * CELL_SIZE:]
        self.cells: dict[tuple[int, int], bytearray] = {}
        for i in range(count):
            raw = bytearray(data[at + 12 + i * CELL_SIZE: at + 12 + (i + 1) * CELL_SIZE])
            self.cells[(raw[0x0C], raw[0x0D])] = raw
        if not self.cells:
            raise ValueError("the map has no cells")
        self.width = max(x for x, _ in self.cells) + 1
        self.depth = max(z for _, z in self.cells) + 1
        if len(self.cells) != self.width * self.depth:
            raise ValueError("the terrain grid is not a full rectangle")
        self.materials = read_materials(data)
        self.revision = 0
        self.saved_bytes = data

    # -- construction -------------------------------------------------------------------
    @classmethod
    def blank(cls, template: bytes, width: int, depth: int, height: int, top: int, side: int,
              keep_props: bool = False) -> "MapDocument":
        base = template if keep_props else strip_props(template)
        doc = cls(base)
        sample = next((c for c in doc.cells.values() if c[0x0F] != 0xFF), next(iter(doc.cells.values())))
        rng = random.Random(width * 1000 + depth)
        cells = {}
        for x in range(width):
            for z in range(depth):
                raw = bytearray(sample)
                raw[0:4] = rng.getrandbits(16).to_bytes(4, "little")
                raw[0x0C], raw[0x0D] = x, z
                cells[(x, z)] = raw
        doc._replace_grid(cells, width, depth)
        for key in cells:
            doc._write_spec(cells[key], (height, top, side, False))
        doc.saved_bytes = b""
        return doc

    # -- serialisation ------------------------------------------------------------------
    def to_bytes(self) -> bytes:
        body = b"".join(bytes(self.cells[(x, z)]) for x in range(self.width) for z in range(self.depth))
        return self.head + b"DIS6GND\0" + struct.pack("<I", self.width * self.depth) + body + self.tail

    @property
    def dirty(self) -> bool:
        return self.to_bytes() != self.saved_bytes

    def mark_saved(self) -> None:
        self.saved_bytes = self.to_bytes()

    # -- cell access ----------------------------------------------------------------------
    def inside(self, x: int, z: int) -> bool:
        return 0 <= x < self.width and 0 <= z < self.depth

    @staticmethod
    def spec_of(raw: bytes):
        """(height, top, side, blocked) or HOLE."""
        side, top = struct.unpack_from("<bb", raw, 0x0E)
        blocked = raw[0x1A] != 0
        if top < 0 and side < 0 and blocked:
            return HOLE
        return struct.unpack_from("<h", raw, 4)[0], top, side, blocked

    def spec(self, x: int, z: int):
        return self.spec_of(self.cells[(x, z)])

    @staticmethod
    def _write_spec(raw: bytearray, spec) -> None:
        if spec is HOLE:
            struct.pack_into("<h", raw, 4, 0)
            struct.pack_into("<bbb", raw, 0x0E, -1, -1, -1)
            raw[0x1A] = 1
            return
        height, top, side, blocked = spec
        struct.pack_into("<h", raw, 4, max(-32768, min(32767, int(height))))
        struct.pack_into("<bb", raw, 0x0E, int(side), int(top))
        raw[0x1A] = 1 if blocked else 0

    def with_spec(self, x: int, z: int, spec) -> bytes:
        raw = bytearray(self.cells[(x, z)])
        self._write_spec(raw, spec)
        return bytes(raw)

    def _replace_grid(self, cells: dict, width: int, depth: int) -> None:
        self.cells, self.width, self.depth = cells, width, depth
        self.revision += 1

    def set_raw(self, changes: dict[tuple[int, int], bytes]) -> None:
        for key, raw in changes.items():
            self.cells[key] = bytearray(raw)
        self.revision += 1

    def resized(self, width: int, depth: int) -> tuple[dict, int, int]:
        """New cell dict for a resize: existing cells kept, new cells copy the nearest edge cell."""
        rng = random.Random(width * 7 + depth)
        out = {}
        for x in range(width):
            for z in range(depth):
                if (x, z) in self.cells:
                    out[(x, z)] = bytearray(self.cells[(x, z)])
                else:
                    raw = bytearray(self.cells[(min(x, self.width - 1), min(z, self.depth - 1))])
                    raw[0:4] = rng.getrandbits(16).to_bytes(4, "little")
                    raw[0x0C], raw[0x0D] = x, z
                    out[(x, z)] = raw
        return out, width, depth

    # -- stats -----------------------------------------------------------------------
    def height_range(self) -> tuple[int, int]:
        heights = [self.spec(x, z)[0] for (x, z) in self.cells if self.spec(x, z) is not HOLE] or [0]
        return min(heights), max(heights)

    def walkable(self, x: int, z: int) -> bool:
        if not self.inside(x, z):
            return False
        spec = self.spec(x, z)
        return spec is not HOLE and not spec[3]


# -- undo commands (pushed on the session's shared undo stack) --------------------------------
class CellEditCommand(QUndoCommand):
    def __init__(self, workspace, doc: MapDocument, before: dict, after: dict, text: str):
        super().__init__(text)
        self.workspace, self.doc, self.before, self.after = workspace, doc, before, after

    def redo(self) -> None:
        self.doc.set_raw(self.after)
        self.workspace.document_changed(self.doc)

    def undo(self) -> None:
        self.doc.set_raw(self.before)
        self.workspace.document_changed(self.doc)


class ResizeCommand(QUndoCommand):
    def __init__(self, workspace, doc: MapDocument, after: tuple, text: str):
        super().__init__(text)
        self.workspace, self.doc = workspace, doc
        self.before = ({k: bytearray(v) for k, v in doc.cells.items()}, doc.width, doc.depth)
        self.after = after

    def redo(self) -> None:
        cells, w, d = self.after
        self.doc._replace_grid({k: bytearray(v) for k, v in cells.items()}, w, d)
        self.workspace.document_changed(self.doc, structure=True)

    def undo(self) -> None:
        cells, w, d = self.before
        self.doc._replace_grid({k: bytearray(v) for k, v in cells.items()}, w, d)
        self.workspace.document_changed(self.doc, structure=True)
