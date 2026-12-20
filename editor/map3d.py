# SPDX-License-Identifier: GPL-3.0-or-later
"""Software 3D preview of a battle map (the stage editor's "3D preview" tab).

Builds the scene from the game's own files and paints it with a painter's-algorithm
renderer (one colour per triangle, sampled from its texture), about a second per map:

- placed models: .ced chunk MODEL3D, 0x70-byte records: +0x04 instance name
  (STRBUFFS offset), +0x0c position (cell units, y = cell height / 10), +0x18
  rotation (degrees X/Y/Z), +0x28 scale, +0x50 second scale. The model is
  data/model/map/<map>/<obj>/<obj>.nmbm in model_1_00.dat, named like the instance
  without its "_N" suffix. OBJANM_*_BG (animated backdrops) are skipped: they need the
  NODE hierarchy and an animation.
- .nmbm: YKCMP-wrapped NMB chunks; MESH v1 streams (position, colour?, normal?,
  tangent?, uv half2) per submesh, 16/32-bit triangle lists, CLUS clusters choose a
  MATE material whose AlbedoSampler names the diffuse texture (relative path).
- floor: generated from the DIS6GND grid — walkable cells as blocks, top colour =
  material[+0x0f], sides = material[+0x0e] of the .ced MATERIAL list.

See research/map3d/FINDINGS.md.
"""

from __future__ import annotations

import math
import posixpath
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .mapfile import FullFS, parse_ced
from .textures import _lz4, _ykcmp4, decode_nltx

YKCMP = b"YKCMP_V1"
STREAMS_BEFORE_UV = ((0x08, 4), (0x02, 12), (0x04, 12))  # colour, normal, tangent
GREY = np.array([165.0, 165.0, 165.0], dtype=np.float32)
PITCH = 33.0
# Yaw that matches the game's TEX_STAGE_SAMPLE stills; the tab offers the other three quarter turns.
GAME_YAW = 45.0


def ykcmp_decode(data: bytes) -> bytes:
    at = data[:512].find(YKCMP)
    if at < 0:
        raise ValueError("YKCMP_V1 marker not found")
    value, archive_size, decoded_size = struct.unpack_from("<III", data, at + 8)
    payload = data[at + 0x14: at + archive_size]
    if value == 4:
        return _ykcmp4(payload, decoded_size)
    if value in (8, 9):
        return _lz4(payload, decoded_size)
    raise ValueError(f"unsupported YKCMP value {value}")


def nmb_chunks(decoded: bytes) -> dict[bytes, bytes]:
    out, cursor = {}, 0x20
    while cursor < len(decoded):
        tag = decoded[cursor:cursor + 4]
        size, data_offset, data_size = struct.unpack_from("<QII", decoded, cursor + 8)
        out.setdefault(tag, decoded[cursor + data_offset:cursor + data_offset + data_size])
        if tag == b"EOFC" or size == 0:
            break
        cursor += size
    return out


def _cstr(data: bytes, offset: int) -> str:
    return data[offset:data.index(b"\0", offset)].decode("utf-8", "replace")


def albedo_textures(mate: bytes) -> list[str]:
    """Per material: the AlbedoSampler texture path (relative to the model folder), or ''."""
    head = struct.unpack_from("<9I", mate, 0)
    stride, count, records = head[4], head[5], head[7]
    out = []
    for index in range(count):
        at = records + index * stride
        poff = struct.unpack_from("<I", mate, at + (24 if stride == 0x30 else 28))[0]
        _zero, _idx, _technique, n = struct.unpack_from("<4I", mate, poff)
        cursor, found = poff + 16, ""
        for _ in range(n):
            kind, name = struct.unpack_from("<2I", mate, cursor)
            if kind & 0xFFFF in (0x09, 0x0A):
                texture = struct.unpack_from("<I", mate, cursor + 8)[0]
                if _cstr(mate, name) == "AlbedoSampler":
                    found = _cstr(mate, texture)
                cursor += 12
            elif kind in (5, 6, 7, 8):
                cursor += 8 + 4 * (kind - 4)
            else:
                break
        out.append(found)
    return out


@dataclass
class Scene:
    triangles: np.ndarray  # (n, 3, 3) world positions (x, y up, z), cell units
    colours: np.ndarray  # (n, 3) 0..255
    instances: int = 0
    models: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    ground: int = 0


@dataclass
class Projection:
    yaw: float
    scale: float
    lo: tuple[float, float]
    width: int
    height: int
    margin: int

    def project(self, x: float, y: float, z: float) -> tuple[float, float]:
        cy, sy = math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw))
        cp, sp = math.cos(math.radians(PITCH)), math.sin(math.radians(PITCH))
        xr = x * cy - z * sy
        zr = x * sy + z * cy
        u, v = xr, y * cp - zr * sp
        return self.margin + (u - self.lo[0]) * self.scale, self.height - self.margin - (v - self.lo[1]) * self.scale

    def to_dict(self) -> dict:
        return {"yaw": self.yaw, "scale": self.scale, "lo": list(self.lo), "width": self.width,
                "height": self.height, "margin": self.margin}

    @classmethod
    def from_dict(cls, raw: dict) -> "Projection":
        return cls(raw["yaw"], raw["scale"], tuple(raw["lo"]), raw["width"], raw["height"], raw["margin"])


class SceneBuilder:
    """Loads models and textures (cached across maps) from the game's model archive,
    preferring loose files in the mod's files/ folder."""

    def __init__(self, game_dir: Path, mod_dir: Path | None):
        self.game_dir, self.mod_dir = game_dir, mod_dir
        self._models: FullFS | None = None
        self._index: dict[str, str] | None = None
        self._meshes: dict[str, list] = {}
        self._textures: dict[str, np.ndarray | None] = {}

    @property
    def models(self) -> FullFS:
        if self._models is None:
            self._models = FullFS(self.game_dir / "data" / "model_1_00.dat")
        return self._models

    def _read(self, path: str) -> bytes | None:
        if self.mod_dir is not None:
            loose = self.mod_dir / "files" / path
            if loose.is_file():
                return loose.read_bytes()
        return self.models.read(path) if path in self.models else None

    def resolve(self, instance: str) -> str | None:
        if self._index is None:
            self._index = {}
            for key in self.models.names():
                if key.startswith("data/model/map/") and key.endswith(".nmbm"):
                    self._index.setdefault(key.rsplit("/", 1)[1][:-5], key)
        name = instance.lower()
        while True:
            if name in self._index:
                return self._index[name]
            match = re.match(r"^(.*)_\d+$", name)
            if not match:
                return None
            name = match.group(1)

    def texture(self, path: str) -> np.ndarray | None:
        if path not in self._textures:
            image = None
            try:
                blob = self._read(path)
                if blob is not None:
                    image = np.asarray(decode_nltx(blob).convert("RGB"), dtype=np.float32)
                    if max(image.shape[:2]) > 256:  # colour sampling needs no detail
                        step = max(image.shape[:2]) // 256
                        image = np.ascontiguousarray(image[::step, ::step])
            except Exception:  # noqa: BLE001 - a missing texture just means grey
                image = None
            self._textures[path] = image
        return self._textures[path]

    def mesh(self, path: str) -> list:
        """[(positions (n,3), triangles (m,3), colours (m,3))] per submesh."""
        if path in self._meshes:
            return self._meshes[path]
        parts = []
        blob = self._read(path)
        if blob is not None:
            chunks = nmb_chunks(ykcmp_decode(blob))
            folder = path.rsplit("/", 1)[0]
            diffuse = []
            for rel in albedo_textures(chunks[b"MATE"]) if b"MATE" in chunks else []:
                full = posixpath.normpath(folder + "/" + rel.replace("\\", "/")).lower() if rel else ""
                diffuse.append(self.texture(full) if full else None)
            clusters = []
            if b"CLUS" in chunks:
                clus = chunks[b"CLUS"]
                count, records, stride = (struct.unpack_from("<I", clus, 0x1C)[0], struct.unpack_from("<I", clus, 0x10)[0],
                                          struct.unpack_from("<I", clus, 0x14)[0])
                clusters = [struct.unpack_from("<5I", clus, records + i * stride) for i in range(count)]
            parts = self._submeshes(chunks[b"MESH"], clusters, diffuse)
        self._meshes[path] = parts
        return parts

    @staticmethod
    def _submeshes(mesh: bytes, clusters: list, diffuse: list) -> list:
        head = struct.unpack_from("<16I", mesh, 0)
        if head[2] != 1:
            return []
        tables_end = 0x40 + head[5] * 0x50 + head[8] * 12 + head[9] * 12
        table_b = tables_end - head[9] * 12
        morphs = sum(struct.unpack_from("<3I", mesh, table_b + 12 * i)[2] for i in range(head[9]))
        vstart = tables_end + morphs * 0x28
        istart = vstart + head[11]
        parts = []
        for i in range(head[5]):
            sub = struct.unpack_from("<20I", mesh, 0x40 + 0x50 * i)
            nv, voff, ioff, ni, iw, needs = sub[5], sub[4], sub[6], sub[7], sub[8], sub[19]
            base = vstart + voff
            pos = np.frombuffer(mesh, "<f4", nv * 3, base).reshape(nv, 3)
            cursor = base + 12 * nv
            for flag, size in STREAMS_BEFORE_UV:
                if needs & flag:
                    cursor += size * nv
            uv = (np.frombuffer(mesh, "<f2", nv * 2, cursor).reshape(nv, 2).astype(np.float32)
                  if needs & 0x10 else np.zeros((nv, 2), np.float32))
            idx = np.frombuffer(mesh, "<u2" if iw == 2 else "<u4", ni, istart + ioff).astype(np.int64)
            tris = idx[: len(idx) // 3 * 3].reshape(-1, 3)
            colours = np.tile(GREY, (len(tris), 1))
            for cluster in clusters[sub[2]: sub[2] + sub[3]]:
                material, count, start = cluster[2], cluster[3], cluster[4]
                rows = np.arange(start // 3, (start + count) // 3)
                rows = rows[rows < len(tris)]
                image = diffuse[material] if material < len(diffuse) else None
                if image is None or not len(rows):
                    continue
                centre = uv[tris[rows]].mean(1)
                h, w = image.shape[:2]
                x = (np.mod(centre[:, 0], 1.0) * (w - 1)).astype(int)
                y = (np.mod(centre[:, 1], 1.0) * (h - 1)).astype(int)
                colours[rows] = image[y, x]
            parts.append((pos, tris, colours))
        return parts

    def build(self, ced: bytes) -> Scene:
        def chunk(tag: bytes) -> tuple[int, int]:
            at = ced.find(tag.ljust(8, b"\0"), 16)
            return (at, struct.unpack_from("<I", ced, at + 8)[0]) if at >= 0 else (-1, 0)

        at, size = chunk(b"STRBUFFS")
        strings = ced[at + 12: at + 12 + size] if at >= 0 else b""
        tris, cols, skipped, used = [], [], {}, set()
        mo, mn = chunk(b"MODEL3D")
        for i in range(max(0, mn)):
            rec = ced[mo + 12 + i * 0x70: mo + 12 + (i + 1) * 0x70]
            f = struct.unpack("<28f", rec)
            name = _cstr(strings, struct.unpack_from("<I", rec, 4)[0]) if strings else ""
            path = None if _is_backdrop(name) else self.resolve(name)
            if path is None:
                skipped[name] = skipped.get(name, 0) + 1
                continue
            used.add(path)
            pos = np.array(f[3:6], dtype=np.float64)
            rot = _rotation(*f[6:9])
            scale = np.array(f[10:13]) * np.array(f[20:23])
            for positions, triangles, colours in self.mesh(path):
                world = (positions * scale) @ rot.T + pos
                tris.append(world[triangles])
                cols.append(colours)
        ground_t, ground_c = self._ground(ced, chunk, strings)
        triangles = np.concatenate(tris + [ground_t]) if tris else ground_t
        colours = np.concatenate(cols + [ground_c]) if cols else ground_c
        return Scene(triangles.astype(np.float32), colours.astype(np.float32), mn, len(used), skipped, len(ground_t))

    def _ground(self, ced: bytes, chunk, strings: bytes) -> tuple[np.ndarray, np.ndarray]:
        mat_at, mat_n = chunk(b"MATERIAL")
        materials = []
        for i in range(max(0, mat_n)):
            rec = struct.unpack_from("<23I", ced, mat_at + 12 + i * 0x5C)
            colour = GREY
            try:
                art = _cstr(strings, rec[2]).replace("\\", "/").lower()
                path = "data/model/" + art.split("artwork/model/", 1)[-1].rsplit(".", 1)[0] + ".nltx"
                image = self.texture(path)
                if image is not None:
                    colour = image.reshape(-1, 3).mean(0)
            except (ValueError, IndexError):
                pass
            materials.append(colour)
        grid = parse_ced(ced)
        tris, cols = [], []
        if grid is None:
            return np.zeros((0, 3, 3), np.float32), np.zeros((0, 3), np.float32)
        floor = min(c.height for c in grid.cells.values()) / 10.0

        def colour_of(index: int, fallback):
            return materials[index] if index < len(materials) else fallback

        def quad(a, b, c, d, colour):
            tris.extend(([a, b, c], [a, c, d]))
            cols.extend((colour, colour))

        for (x, z), cell in grid.cells.items():
            top, side = cell.raw[0x0F], cell.raw[0x0E]
            if cell.blocked or top == 255:
                continue
            y = cell.height / 10.0
            top_colour = colour_of(top, GREY)
            quad([x, y, z], [x + 1, y, z], [x + 1, y, z + 1], [x, y, z + 1], top_colour)
            side_colour = colour_of(side, top_colour)
            for dx, dz, a, b in ((1, 0, (x + 1, z), (x + 1, z + 1)), (-1, 0, (x, z + 1), (x, z)),
                                 (0, 1, (x + 1, z + 1), (x, z + 1)), (0, -1, (x, z), (x + 1, z))):
                n = grid.cell(x + dx, z + dz)
                ny = n.height / 10.0 if n is not None and not n.blocked else floor
                if ny < y:
                    quad([a[0], y, a[1]], [b[0], y, b[1]], [b[0], ny, b[1]], [a[0], ny, a[1]], side_colour)
        if not tris:
            return np.zeros((0, 3, 3), np.float32), np.zeros((0, 3), np.float32)
        return np.array(tris, np.float32), np.array(cols, np.float32)


def _is_backdrop(name: str) -> bool:
    """Animated backdrops (OBJANM_*_BG) are built from node-animated parts we can't pose yet.
    Other OBJANM_ objects (floor parts, machines, pillars) render fine in their rest pose."""
    upper = name.upper()
    return upper.startswith("OBJANM_") and re.search(r"_BG(_\d+)?$", upper) is not None


def _rotation(rx: float, ry: float, rz: float) -> np.ndarray:
    rx, ry, rz = map(math.radians, (rx, ry, rz))
    x = np.array([[1, 0, 0], [0, math.cos(rx), -math.sin(rx)], [0, math.sin(rx), math.cos(rx)]])
    y = np.array([[math.cos(ry), 0, math.sin(ry)], [0, 1, 0], [-math.sin(ry), 0, math.cos(ry)]])
    z = np.array([[math.cos(rz), -math.sin(rz), 0], [math.sin(rz), math.cos(rz), 0], [0, 0, 1]])
    return y @ x @ z


def render(scene: Scene, yaw: float, width: int = 1600, height: int = 1000, background=(18, 19, 24)):
    """Returns (PIL RGB image, Projection)."""
    from PIL import Image, ImageDraw

    margin = 24
    image = Image.new("RGB", (width, height), background)
    tris = scene.triangles
    if not len(tris):
        return image, Projection(yaw, 1.0, (0.0, 0.0), width, height, margin)
    cy, sy = math.cos(math.radians(yaw)), math.sin(math.radians(yaw))
    cp, sp = math.cos(math.radians(PITCH)), math.sin(math.radians(PITCH))
    x, y, z = tris[..., 0], tris[..., 1], tris[..., 2]
    xr = x * cy - z * sy
    zr = x * sy + z * cy
    u = xr
    v = y * cp - zr * sp
    depth = (y * sp + zr * cp).mean(1)
    lo = (float(u.min()), float(v.min()))
    span_u, span_v = float(u.max()) - lo[0], float(v.max()) - lo[1]
    scale = min((width - 2 * margin) / max(span_u, 1e-6), (height - 2 * margin) / max(span_v, 1e-6))
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    normal /= np.linalg.norm(normal, axis=1, keepdims=True) + 1e-9
    light = np.array([0.35, 0.85, 0.4])
    light /= np.linalg.norm(light)
    shade = (0.45 + 0.55 * np.abs(normal @ light))[:, None]
    rgb = np.clip(scene.colours * shade * 1.1, 0, 255).astype(np.uint8)
    px = margin + (u - lo[0]) * scale
    py = height - margin - (v - lo[1]) * scale
    draw = ImageDraw.Draw(image)
    for k in np.argsort(depth):
        draw.polygon(((px[k, 0], py[k, 0]), (px[k, 1], py[k, 1]), (px[k, 2], py[k, 2])), fill=tuple(rgb[k]))
    return image, Projection(yaw, scale, lo, width, height, margin)
