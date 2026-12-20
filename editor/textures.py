# SPDX-License-Identifier: GPL-3.0-or-later
"""Icon previews: icon row -> texture atlas (NLTX) -> cropped pixmap.

Atlases are extracted from the game's texture archive with `d7db-tool extract`,
decoded once (YKCMP + BC/raw, Pillow) in a worker thread and cached as PNG
under cache/vanilla/textures/ (cleared with the table dump on game updates).
A mod's loose `files/data/texture/<name>.nltx` replaces the vanilla atlas.
"""

from __future__ import annotations

import struct
import subprocess
from io import BytesIO
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap

from .gamedata import _NO_WINDOW, tool_command

NLTX_MAGIC = b"NMPLTEX1"
YKCMP_MAGIC = b"YKCMP_V1"
LANG_INDEX = {"jp": 0, "en": 1, "fr": 2, "zhCn": 3, "zhCht": 4, "kr": 5, "es": 6}


# -- decoding ---------------------------------------------------------------------
def _ykcmp4(payload: bytes, size: int) -> bytes:
    src = dst = 0
    out = bytearray(size)
    n = len(payload)
    while src < n and dst < size:
        marker = payload[src]
        if marker == 0:
            src += 1
            continue
        if marker < 0x80:
            src += 1
            out[dst:dst + marker] = payload[src:src + marker]
            src += marker
            dst += marker
            continue
        if marker < 0xC0:
            length = ((marker - 0x80) >> 4) + 1
            distance = ((marker - 0x80) & 0x0F) + 1
            src += 1
        elif marker < 0xE0:
            length = marker - 0xC0 + 2
            distance = payload[src + 1] + 1
            src += 2
        else:
            b1, b2 = payload[src + 1], payload[src + 2]
            length = ((marker - 0xE0) << 4) + (b1 >> 4) + 3
            distance = ((b1 & 0x0F) << 8) + b2 + 1
            src += 3
        for _ in range(min(length, size - dst)):
            out[dst] = out[dst - distance]
            dst += 1
    return bytes(out)


def _lz4(payload: bytes, size: int) -> bytes:
    try:
        import lz4.block

        return lz4.block.decompress(payload, uncompressed_size=size)
    except ImportError:
        pass
    src, out = 0, bytearray()
    n = len(payload)
    while src < n:
        token = payload[src]
        src += 1
        lit = token >> 4
        if lit == 15:
            while True:
                b = payload[src]
                src += 1
                lit += b
                if b != 255:
                    break
        out += payload[src:src + lit]
        src += lit
        if src >= n:
            break
        distance = payload[src] | (payload[src + 1] << 8)
        src += 2
        match = token & 0x0F
        if match == 15:
            while True:
                b = payload[src]
                src += 1
                match += b
                if b != 255:
                    break
        for _ in range(match + 4):
            out.append(out[-distance])
    return bytes(out)


def _dds(width: int, height: int, mips: int, ttype: int, blocks: bytes) -> bytes:
    bw, bh = (width + 3) // 4, (height + 3) // 4
    if ttype == 0x02:
        fourcc, size, dx10 = b"DXT1", bw * bh * 8, b""
    elif ttype == 0x03:
        fourcc, size, dx10 = b"DXT5", bw * bh * 16, b""
    elif ttype == 0x06:
        fourcc, size, dx10 = b"DX10", bw * bh * 16, struct.pack("<5I", 98, 3, 0, 1, 0)
    else:
        raise ValueError(f"unsupported texture type {ttype:#x}")
    flags = 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000
    header = struct.pack("<7I", 124, flags, height, width, size, 0, 1)
    header += struct.pack("<11I", *([0] * 11))
    header += struct.pack("<II4s5I", 32, 0x4, fourcc, 0, 0, 0, 0, 0)
    header += struct.pack("<5I", 0x1000, 0, 0, 0, 0)
    return b"DDS " + header + dx10 + blocks[:size]


def decode_nltx(blob: bytes, loose: bool = False):
    """Return a Pillow RGBA image. `loose` = a mod's standalone texture (raw = RGBA)."""
    from PIL import Image

    if blob[:8] != NLTX_MAGIC or blob[0x80:0x88] != YKCMP_MAGIC:
        raise ValueError("not an NMPLTEX1/YKCMP texture")
    ttype = blob[0x14]
    width, height = struct.unpack_from("<II", blob, 0x18)
    mode, csize, dsize = struct.unpack_from("<III", blob, 0x88)
    remaining = len(blob) - 0x94
    if csize == remaining + 0x14:
        psize = remaining
    elif csize <= remaining:
        psize = csize
    elif csize >= 0x14 and csize - 0x14 <= remaining:
        psize = csize - 0x14
    else:
        raise ValueError("implausible YKCMP size")
    payload = blob[0x94:0x94 + psize]
    data = _ykcmp4(payload, dsize) if mode == 4 else _lz4(payload, dsize)
    if len(data) == width * height * 4 or (ttype == 0x01 and len(data) > width * height * 4):
        # type 0x01 = uncompressed 32-bit; map textures carry a full mip chain after the top level
        return Image.frombytes("RGBA", (width, height), data[:width * height * 4], "raw", "RGBA" if loose else "BGRA")
    with Image.open(BytesIO(_dds(width, height, 1, ttype, data))) as image:
        image.load()
        return image.convert("RGBA")


# -- provider -------------------------------------------------------------------------
class _Job(QRunnable):
    def __init__(self, provider: "IconProvider", key: str, source: Path, loose: bool, cache_png: Path | None, archive_paths):
        super().__init__()
        self.provider, self.key, self.source, self.loose = provider, key, source, loose
        self.cache_png, self.archive_paths = cache_png, archive_paths

    def run(self) -> None:
        image = None
        error = ""
        try:
            if self.cache_png is not None and self.cache_png.is_file():
                image = QImage(str(self.cache_png))
            else:
                source = self.source
                if not source.is_file():
                    source = self.provider._extract(self.archive_paths)
                if source is not None and source.is_file():
                    pil = decode_nltx(source.read_bytes(), self.loose)
                    data = pil.tobytes("raw", "RGBA")
                    image = QImage(data, pil.width, pil.height, pil.width * 4, QImage.Format_RGBA8888).copy()
                    if self.cache_png is not None:
                        self.cache_png.parent.mkdir(parents=True, exist_ok=True)
                        image.save(str(self.cache_png))
                else:
                    error = "texture not found"
        except Exception as exc:  # noqa: BLE001 - previews are best effort
            error = str(exc)
        self.provider._done.emit(self.key, image if image is not None and not image.isNull() else QImage(), error)


class IconProvider(QObject):
    """Async icon pixmaps. `iconReady(icon_id)` fires once an atlas is loaded."""

    iconReady = Signal(int)
    textureReady = Signal(int)  # texture-table row id, see texture_image()
    _done = Signal(str, QImage, str)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.atlases: dict[str, QImage | None] = {}
        self.waiting: dict[str, set[int]] = {}
        self.errors: dict[str, str] = {}
        self.cache: dict[tuple[int, int], QPixmap] = {}
        self.waiting_textures: dict[str, set[int]] = {}
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self._done.connect(self._finished)
        session.loaded.connect(self.clear)
        session.recordChanged.connect(self._record_changed)

    def clear(self) -> None:
        self.atlases.clear()
        self.waiting.clear()
        self.errors.clear()
        self.cache.clear()
        self.waiting_textures.clear()

    def _record_changed(self, table: str, rid: int) -> None:
        if table == "icon":
            self.cache = {k: v for k, v in self.cache.items() if k[0] != rid}

    # where an atlas comes from
    def _texture(self, icon_id: int):
        session = self.session
        icon = session.get("icon", icon_id)
        if not icon:
            return None, None, None
        texture = session.get("texture", icon.get("textureId", -1))
        if not texture:
            return icon, None, None
        names = texture.get("fileName", {})
        name = names.get(session.language) or names.get("en") or names.get("jp") or ""
        return icon, texture, name

    def _extract(self, archive_paths) -> Path | None:
        name, target_dir = archive_paths
        game = self.session.game_dir
        archives = [game / "data" / "texture_1_00.dat"] + sorted((game / "data").glob("*.dat"))
        seen = set()
        for archive in archives:
            if archive in seen or not archive.is_file():
                continue
            seen.add(archive)
            result = subprocess.run(
                [*tool_command(), "extract", str(archive), str(target_dir), name],
                capture_output=True, text=True, creationflags=_NO_WINDOW,
            )
            for line in result.stdout.splitlines():
                if line.startswith("FILE "):
                    return target_dir / line[5:]
        return None

    def pixmap(self, icon_id: int, size: int = 32) -> QPixmap | None:
        """Cropped icon, or None while loading / if unavailable (then iconReady fires later)."""
        key = (icon_id, size)
        if key in self.cache:
            return self.cache[key]
        icon, texture, name = self._texture(icon_id)
        if not icon or not texture or not name:
            return None
        atlas_key = f"{texture['id']}:{name}"
        atlas = self.atlases.get(atlas_key)
        if atlas is None:
            if atlas_key in self.errors:
                return None
            self.waiting.setdefault(atlas_key, set()).add(icon_id)
            if atlas_key not in self.atlases:
                self.atlases[atlas_key] = None
                self._start(atlas_key, name)
            return None
        draws = icon.get("drawInfo") or []
        draw = draws[LANG_INDEX.get(self.session.language, 1)] if len(draws) > 1 else (draws[0] if draws else None)
        if not draw or atlas.isNull():
            return None
        rect = QRect(int(draw["x"]), int(draw["y"]), max(1, int(draw["w"])), max(1, int(draw["h"])))
        crop = atlas.copy(rect)
        pix = QPixmap.fromImage(crop.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.cache[key] = pix
        return pix

    def describe(self, icon_id: int) -> str:
        icon, texture, name = self._texture(icon_id)
        if not icon:
            return "no such icon"
        if not texture:
            return f"texture {icon.get('textureId')} missing"
        error = self.errors.get(f"{texture['id']}:{name}")
        return f"{name} — {error}" if error else name

    def _start(self, atlas_key: str, name: str) -> None:
        mod = self.session.mod
        loose = mod.mod_dir / "files" / f"{name}.nltx" if mod else None
        if loose is not None and loose.is_file():
            job = _Job(self, atlas_key, loose, True, None, None)
        else:
            cache_root = self.session.vanilla.root / "textures"
            png = cache_root / (name.replace("/", "_") + ".png")
            job = _Job(self, atlas_key, cache_root / "raw" / f"{name}.nltx", False, png, (name, cache_root / "raw"))
        self.pool.start(job)

    # -- whole textures (stage preview stills) ---------------------------------------------
    def texture_name(self, tex_id: int) -> str:
        texture = self.session.get("texture", tex_id) if tex_id else None
        if not texture:
            return ""
        names = texture.get("fileName", {})
        return names.get(self.session.language) or names.get("en") or names.get("jp") or ""

    def texture_image(self, tex_id: int) -> QImage | None:
        """Whole texture of a texture-table row; None while loading (textureReady fires later)."""
        name = self.texture_name(tex_id)
        if not name:
            return None
        atlas_key = f"{tex_id}:{name}"
        image = self.atlases.get(atlas_key)
        if image is not None:
            return image
        if atlas_key in self.errors:
            return None
        self.waiting_textures.setdefault(atlas_key, set()).add(tex_id)
        if atlas_key not in self.atlases:
            self.atlases[atlas_key] = None
            self._start(atlas_key, name)
        return None

    def forget_texture(self, tex_id: int) -> None:
        """Drop a loaded whole texture from memory (its PNG cache stays on disk)."""
        name = self.texture_name(tex_id)
        if name and self.atlases.get(f"{tex_id}:{name}") is not None:
            self.atlases.pop(f"{tex_id}:{name}", None)

    def texture_error(self, tex_id: int) -> str:
        name = self.texture_name(tex_id)
        if not name:
            return f"texture {tex_id} not in the texture table"
        return self.errors.get(f"{tex_id}:{name}", "")

    def _finished(self, atlas_key: str, image: QImage, error: str) -> None:
        for tex_id in self.waiting_textures.pop(atlas_key, set()):
            QTimer.singleShot(0, lambda t=tex_id: self.textureReady.emit(t))
        if image.isNull():
            self.errors[atlas_key] = error or "could not decode"
            self.atlases.pop(atlas_key, None)
        else:
            self.atlases[atlas_key] = image
        for icon_id in self.waiting.pop(atlas_key, set()):
            self.iconReady.emit(icon_id)
