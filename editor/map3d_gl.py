# SPDX-License-Identifier: GPL-3.0-or-later
"""GPU scene for the stage editor's interactive "3D view": the same map data as
editor/map3d.py, but with full vertices (normals, uvs) and full-size textures,
grouped into one triangle batch per (texture, blend) pair."""

from __future__ import annotations

import posixpath
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .map3d import SceneBuilder, _cstr, _is_backdrop, _rotation, albedo_textures, nmb_chunks, ykcmp_decode
from .mapfile import parse_ced
from .textures import decode_nltx

VERTEX_FLOATS = 12  # position 3, normal 3, uv 2, rgba 4
MAX_TEXTURE = 1024


def material_info(mate: bytes) -> list[tuple[str, str]]:
    """Per material: (AlbedoSampler texture path relative to the model folder or '', technique)."""
    head = struct.unpack_from("<9I", mate, 0)
    stride, count, records = head[4], head[5], head[7]
    textures = albedo_textures(mate)
    out = []
    for index in range(count):
        at = records + index * stride
        poff = struct.unpack_from("<I", mate, at + (24 if stride == 0x30 else 28))[0]
        technique = _cstr(mate, struct.unpack_from("<I", mate, poff + 8)[0])
        out.append((textures[index] if index < len(textures) else "", technique))
    return out


@dataclass
class GLBatch:
    texture: str  # key into GLScene.textures ('' = untextured)
    blend: bool  # TECHNIQUE_BLEND: drawn after opaque geometry, alpha blended
    vertices: np.ndarray  # (n, VERTEX_FLOATS) float32, triangle list


@dataclass
class GLScene:
    batches: list[GLBatch]
    textures: dict[str, np.ndarray]  # RGBA uint8 (h, w, 4), top row first
    grid: object = None
    lo: tuple = (0.0, 0.0, 0.0)
    hi: tuple = (32.0, 8.0, 32.0)
    models: int = 0
    triangles: int = 0
    skipped: dict[str, int] = field(default_factory=dict)


def _pack(pos, normal, uv, rgba) -> np.ndarray:
    out = np.empty((len(pos), VERTEX_FLOATS), np.float32)
    out[:, 0:3] = pos
    out[:, 3:6] = normal
    out[:, 6:8] = uv
    out[:, 8:12] = rgba
    return out


class GLSceneBuilder(SceneBuilder):
    def __init__(self, game_dir: Path, mod_dir: Path | None):
        super().__init__(game_dir, mod_dir)
        self._rgba: dict[str, np.ndarray | None] = {}
        self._gl_meshes: dict[str, list] = {}

    def rgba(self, path: str) -> np.ndarray | None:
        if path not in self._rgba:
            image = None
            try:
                blob = self._read(path)
                if blob is not None:
                    pil = decode_nltx(blob).convert("RGBA")
                    if max(pil.size) > MAX_TEXTURE:
                        factor = max(pil.size) / MAX_TEXTURE
                        pil = pil.resize((max(1, int(pil.width / factor)), max(1, int(pil.height / factor))))
                    image = np.ascontiguousarray(np.asarray(pil, dtype=np.uint8))
            except Exception:  # noqa: BLE001 - drawn untextured instead
                image = None
            self._rgba[path] = image
        return self._rgba[path]

    def gl_mesh(self, path: str) -> list:
        """[(texture path, blend, positions (k,3), normals (k,3), uvs (k,2))] in model space, per cluster."""
        if path in self._gl_meshes:
            return self._gl_meshes[path]
        out = []
        blob = self._read(path)
        if blob is not None:
            chunks = nmb_chunks(ykcmp_decode(blob))
            folder = path.rsplit("/", 1)[0]
            materials = []
            for rel, technique in material_info(chunks[b"MATE"]) if b"MATE" in chunks else []:
                full = posixpath.normpath(folder + "/" + rel.replace("\\", "/")).lower() if rel else ""
                materials.append((full if full and self.rgba(full) is not None else "", "BLEND" in technique))
            clusters = []
            if b"CLUS" in chunks:
                clus = chunks[b"CLUS"]
                count = struct.unpack_from("<I", clus, 0x1C)[0]
                records = struct.unpack_from("<I", clus, 0x10)[0]
                stride = struct.unpack_from("<I", clus, 0x14)[0]
                clusters = [struct.unpack_from("<5I", clus, records + i * stride) for i in range(count)]
            out = self._gl_submeshes(chunks[b"MESH"], clusters, materials)
        self._gl_meshes[path] = out
        return out

    @staticmethod
    def _gl_submeshes(mesh: bytes, clusters: list, materials: list) -> list:
        head = struct.unpack_from("<16I", mesh, 0)
        if head[2] != 1:
            return []
        tables_end = 0x40 + head[5] * 0x50 + head[8] * 12 + head[9] * 12
        table_b = tables_end - head[9] * 12
        morphs = sum(struct.unpack_from("<3I", mesh, table_b + 12 * i)[2] for i in range(head[9]))
        vstart = tables_end + morphs * 0x28
        istart = vstart + head[11]
        out = []
        for i in range(head[5]):
            sub = struct.unpack_from("<20I", mesh, 0x40 + 0x50 * i)
            nv, voff, ioff, ni, iw, needs = sub[5], sub[4], sub[6], sub[7], sub[8], sub[19]
            base = vstart + voff
            pos = np.frombuffer(mesh, "<f4", nv * 3, base).reshape(nv, 3)
            cursor = base + 12 * nv
            if needs & 0x08:
                cursor += 4 * nv
            normals = None
            if needs & 0x02:
                normals = np.frombuffer(mesh, "<f4", nv * 3, cursor).reshape(nv, 3)
                cursor += 12 * nv
            if needs & 0x04:
                cursor += 12 * nv
            if needs & 0x10:
                uv = np.frombuffer(mesh, "<f2", nv * 2, cursor).reshape(nv, 2).astype(np.float32)
            else:
                uv = np.zeros((nv, 2), np.float32)
            idx = np.frombuffer(mesh, "<u2" if iw == 2 else "<u4", ni, istart + ioff).astype(np.int64)
            idx = idx[: len(idx) // 3 * 3]
            spans = [(c[2], c[4], c[3]) for c in clusters[sub[2]: sub[2] + sub[3]]] or [(0, 0, len(idx))]
            for material, start, count in spans:
                corner = idx[start: start + count]
                corner = corner[: len(corner) // 3 * 3]
                if not len(corner):
                    continue
                p = pos[corner]
                if normals is not None:
                    n = normals[corner]
                else:
                    tri = p.reshape(-1, 3, 3)
                    face = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
                    face /= np.linalg.norm(face, axis=1, keepdims=True) + 1e-9
                    n = np.repeat(face, 3, axis=0)
                texture, blend = materials[material] if material < len(materials) else ("", False)
                out.append((texture, blend, p, n, uv[corner]))
        return out

    def build_gl(self, ced: bytes, draw_blocked: bool = False) -> GLScene:
        """draw_blocked: also draw textured non-walkable cells (as the game does; story maps
        cover them with models, so the stage view leaves them out)."""
        def chunk(tag: bytes) -> tuple[int, int]:
            at = ced.find(tag.ljust(8, b"\0"), 16)
            return (at, struct.unpack_from("<I", ced, at + 8)[0]) if at >= 0 else (-1, 0)

        at, size = chunk(b"STRBUFFS")
        strings = ced[at + 12: at + 12 + size] if at >= 0 else b""
        groups: dict[tuple[str, bool], list[np.ndarray]] = {}
        skipped, used, triangles = {}, set(), 0
        white = np.array([1.0, 1.0, 1.0, 1.0], np.float32)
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
            pos = np.array(f[3:6], dtype=np.float32)
            rot = _rotation(*f[6:9]).astype(np.float32)
            scale = (np.array(f[10:13]) * np.array(f[20:23])).astype(np.float32)
            safe = np.where(scale == 0, 1, scale)
            normal_matrix = (rot @ np.diag(1.0 / safe)).astype(np.float32)
            mirrored = np.prod(scale) < 0
            for texture, blend, p, n, uv in self.gl_mesh(path):
                world = (p * scale) @ rot.T + pos
                nrm = n @ normal_matrix.T
                nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-9
                packed = _pack(world, nrm, uv, np.broadcast_to(white, (len(world), 4)))
                if mirrored:
                    packed = packed.reshape(-1, 3, VERTEX_FLOATS)[:, ::-1].reshape(-1, VERTEX_FLOATS)
                groups.setdefault((texture, blend), []).append(packed)
                triangles += len(world) // 3
        grid = parse_ced(ced)
        for key, verts in self._gl_ground(ced, chunk, strings, grid, draw_blocked).items():
            groups.setdefault(key, []).extend(verts)
            triangles += sum(len(v) for v in verts) // 3
        batches = [GLBatch(t, b, np.ascontiguousarray(np.concatenate(v))) for (t, b), v in groups.items() if v]
        textures = {t: self._rgba[t] for t, _b in groups if t and self._rgba.get(t) is not None}
        if grid is not None:
            heights = [c.height / 10.0 for c in grid.cells.values() if not c.blocked] or [0.0]
            lo, hi = (0.0, min(heights), 0.0), (float(grid.width), max(heights), float(grid.depth))
        else:
            lo, hi = (0.0, 0.0, 0.0), (32.0, 4.0, 32.0)
        return GLScene(batches, textures, grid, lo, hi, len(used), triangles, skipped)

    def _gl_ground(self, ced: bytes, chunk, strings: bytes, grid, draw_blocked: bool = False) -> dict:
        mat_at, mat_n = chunk(b"MATERIAL")
        materials = []
        for i in range(max(0, mat_n)):
            rec = struct.unpack_from("<23I", ced, mat_at + 12 + i * 0x5C)
            path = ""
            try:
                art = _cstr(strings, rec[2]).replace("\\", "/").lower()
                candidate = "data/model/" + art.split("artwork/model/", 1)[-1].rsplit(".", 1)[0] + ".nltx"
                if self.rgba(candidate) is not None:
                    path = candidate
            except (ValueError, IndexError):
                pass
            materials.append(path)
        out: dict[tuple[str, bool], list[np.ndarray]] = {}
        if grid is None:
            return out
        floor = min(c.height for c in grid.cells.values()) / 10.0
        white = (1.0, 1.0, 1.0, 1.0)

        def quad(texture: str, corners, normal, uvs) -> None:
            p = np.array([corners[0], corners[1], corners[2], corners[0], corners[2], corners[3]], np.float32)
            uv = np.array([uvs[0], uvs[1], uvs[2], uvs[0], uvs[2], uvs[3]], np.float32)
            out.setdefault((texture, False), []).append(_pack(p, np.tile(normal, (6, 1)), uv, np.tile(white, (6, 1))))

        def drawn(c) -> bool:
            return c.raw[0x0F] != 255 and (draw_blocked or not c.blocked)

        def solid(c) -> bool:  # hides the neighbour's wall face
            return c is not None and (not c.blocked or (draw_blocked and c.raw[0x0F] != 255))

        for (x, z), cell in grid.cells.items():
            top, side = cell.raw[0x0F], cell.raw[0x0E]
            if not drawn(cell):
                continue
            y = cell.height / 10.0
            top_tex = materials[top] if top < len(materials) else ""
            side_tex = materials[side] if side < len(materials) else top_tex
            quad(top_tex, ([x, y, z], [x, y, z + 1], [x + 1, y, z + 1], [x + 1, y, z]), (0, 1, 0),
                 ((x, z), (x, z + 1), (x + 1, z + 1), (x + 1, z)))
            sides = ((1, 0, (x + 1, z + 1), (x + 1, z)), (-1, 0, (x, z), (x, z + 1)),
                     (0, 1, (x, z + 1), (x + 1, z + 1)), (0, -1, (x + 1, z), (x, z)))
            for dx, dz, a, b in sides:
                n = grid.cell(x + dx, z + dz)
                ny = n.height / 10.0 if solid(n) else floor
                if ny < y:
                    u0, u1 = (a[1], b[1]) if dx else (a[0], b[0])
                    quad(side_tex, ([a[0], y, a[1]], [a[0], ny, a[1]], [b[0], ny, b[1]], [b[0], y, b[1]]), (dx, 0, dz),
                         ((u0, y), (u0, ny), (u1, ny), (u1, y)))
        return out
