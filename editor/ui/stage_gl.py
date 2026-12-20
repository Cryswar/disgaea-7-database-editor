# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive OpenGL map view for the stage editor ("3D view" tab).

The map comes from editor/map3d_gl.py (built in a worker thread, uploaded here).
Units are drawn as a coloured base disc on their cell with a white arrow showing
their facing (rotY 0 = +z, 90 = +x), plus a standing portrait card. Units hidden
behind scenery show through faintly.

Mouse: left-drag empty space = orbit, right-drag = pan, wheel = zoom,
click a unit = select, drag a unit = move it to another cell, right-click = menu.
"""

from __future__ import annotations

import math
import sys
import traceback

import numpy as np
from PySide6.QtCore import QObject, QPoint, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QMatrix4x4, QSurfaceFormat, QVector3D
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
    QOpenGLVertexArrayObject,
)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from ..map3d_gl import VERTEX_FLOATS, GLSceneBuilder
from .stage_map import PANEL_COLORS

GL_FLOAT, GL_TRIANGLES, GL_LINES = 0x1406, 0x0004, 0x0001
GAME_YAW = 45.0  # camera yaw that matches the game's TEX_STAGE_SAMPLE stills
GL_DEPTH_TEST, GL_BLEND, GL_CULL_FACE = 0x0B71, 0x0BE2, 0x0B44
GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA = 0x0302, 0x0303
GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT = 0x4000, 0x0100
GL_LEQUAL, GL_LESS, GL_ALWAYS = 0x0203, 0x0201, 0x0207

VS = """#version 330 core
layout(location = 0) in vec3 a_pos;
layout(location = 1) in vec3 a_normal;
layout(location = 2) in vec2 a_uv;
layout(location = 3) in vec4 a_color;
uniform mat4 u_mvp;
out vec3 v_normal;
out vec2 v_uv;
out vec4 v_color;
void main() {
    gl_Position = u_mvp * vec4(a_pos, 1.0);
    v_normal = a_normal;
    v_uv = a_uv;
    v_color = a_color;
}
"""

FS = """#version 330 core
in vec3 v_normal;
in vec2 v_uv;
in vec4 v_color;
uniform sampler2D u_tex;
uniform bool u_use_tex;
uniform bool u_lit;
uniform float u_alpha_cut;
uniform float u_opacity;
uniform vec3 u_light;
out vec4 frag;
void main() {
    vec4 base = v_color;
    if (u_use_tex) base *= texture(u_tex, v_uv);
    if (base.a < u_alpha_cut) discard;
    if (u_lit) {
        float d = abs(dot(normalize(v_normal), u_light));
        base.rgb *= 0.52 + 0.58 * d;
    }
    frag = vec4(base.rgb, base.a * u_opacity);
}
"""


def _rgba(color: str, alpha: float = 1.0) -> tuple:
    c = QColor(color)
    return (c.redF(), c.greenF(), c.blueF(), alpha)


def _verts(points, color, normal=(0.0, 1.0, 0.0), uvs=None) -> np.ndarray:
    n = len(points)
    out = np.empty((n, VERTEX_FLOATS), np.float32)
    out[:, 0:3] = points
    out[:, 3:6] = normal
    out[:, 6:8] = uvs if uvs is not None else 0.0
    out[:, 8:12] = color
    return out


# -- background scene loading ------------------------------------------------------------
class _BuildJob(QRunnable):
    def __init__(self, loader: "GLSceneLoader", path: str):
        super().__init__()
        self.loader, self.path = loader, path

    def run(self) -> None:
        scene, error = None, ""
        try:
            data, _source = self.loader.maps.read(self.path)
            scene = self.loader.builder.build_gl(data)
        except Exception as exc:  # noqa: BLE001 - shown in the tab
            error = f"{exc}\n{traceback.format_exc(limit=2)}"
        self.loader._done.emit(self.path, scene, error)


class GLSceneLoader(QObject):
    ready = Signal(str)
    _done = Signal(str, object, str)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.maps = None
        self.builder: GLSceneBuilder | None = None
        self.scenes: dict[str, tuple] = {}
        self.pending: set[str] = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._done.connect(self._finished)
        session.loaded.connect(self.reset)

    def reset(self) -> None:
        self.scenes.clear()
        self.builder = None

    def get(self, maps, path: str):
        """(GLScene or None, error) or None while building (ready(path) fires later)."""
        self.maps = maps
        if self.builder is None:
            mod_dir = self.session.mod.mod_dir if self.session.mod else None
            self.builder = GLSceneBuilder(self.session.game_dir, mod_dir)
        if path in self.scenes:
            return self.scenes[path]
        if path not in self.pending:
            self.pending.add(path)
            self.pool.start(_BuildJob(self, path))
        return None

    def _finished(self, path: str, scene, error: str) -> None:
        self.pending.discard(path)
        while len(self.scenes) >= 3:  # keep a few maps in memory
            self.scenes.pop(next(iter(self.scenes)))
        self.scenes[path] = (scene, error)
        self.ready.emit(path)


# -- the widget -------------------------------------------------------------------------------
class MapGLView(QOpenGLWidget):
    selected = Signal(object)
    moved = Signal(object, int, int)
    contextRequested = Signal(object, int, int, object)
    cellHovered = Signal(int, int)
    glFailed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        fmt = QSurfaceFormat()
        version = (4, 1) if sys.platform == "darwin" else (3, 3)
        fmt.setVersion(*version)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)
        self.setFormat(fmt)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.scene = None
        self._scene_dirty = False
        self.gpu: list[tuple] = []  # (vao, vbo, count, texture, blend)
        self.units: list[dict] = []
        self.geo: dict[tuple[int, int], int] = {}
        self.show_geo = True
        self.show_grid = False
        self.selected_key = None
        self.ortho = False
        self.ok = False
        self.target = np.array([16.0, 2.0, 16.0])
        self.distance = 40.0
        self.yaw, self.pitch = GAME_YAW, 38.0
        self._press: QPoint | None = None
        self._press_button = None
        self._press_key = None
        self._dragging = False
        self._last: QPoint | None = None
        self._hover_cell: tuple[int, int] | None = None
        self._portraits: dict[int, QOpenGLTexture] = {}
        self._dynamic = None  # (vao, vbo)
        self._mvp = np.eye(4)

    # -- data in ------------------------------------------------------------------------------
    def set_scene(self, scene, keep_camera: bool = False) -> None:
        if scene is not self.scene:
            self.scene = scene
            self._scene_dirty = True
            if not keep_camera:
                self.reset_camera()
        self.update()

    def set_units(self, units: list[dict], selected) -> None:
        """units: dicts with key, kind (unit/geo/panel/base/giant), x, z, y (top height), facing,
        fill, ring, pixmap, big."""
        self.units = units
        self.selected_key = selected
        self.update()

    def set_selected(self, key) -> None:
        self.selected_key = key
        self.update()

    def reset_camera(self, yaw: float | None = None, pitch: float | None = None) -> None:
        if self.scene is not None:
            lo, hi = np.array(self.scene.lo), np.array(self.scene.hi)
            grid = self.scene.grid
            if grid is not None:
                walk = [(c.x, c.z) for c in grid.cells.values() if not c.blocked]
                if walk:
                    xs, zs = zip(*walk)
                    lo = np.array([min(xs), lo[1], min(zs)])
                    hi = np.array([max(xs) + 1, hi[1], max(zs) + 1])
            self.target = (lo + hi) / 2
            self.distance = max(14.0, float(np.max(hi - lo)) * 2.4)
        if yaw is not None:
            self.yaw = yaw
        if pitch is not None:
            self.pitch = pitch
        self.update()

    # -- GL ------------------------------------------------------------------------------------
    def initializeGL(self) -> None:
        try:
            f = self.context().functions()
            self.prog = QOpenGLShaderProgram(self)
            ok = (self.prog.addShaderFromSourceCode(QOpenGLShader.Vertex, VS)
                  and self.prog.addShaderFromSourceCode(QOpenGLShader.Fragment, FS) and self.prog.link())
            if not ok:
                raise RuntimeError(self.prog.log())
            f.glEnable(GL_DEPTH_TEST)
            f.glDisable(GL_CULL_FACE)
            self.ok = True
            self._scene_dirty = self.scene is not None
        except Exception as exc:  # noqa: BLE001
            self.ok = False
            self.glFailed.emit(f"OpenGL 3.3 is not available: {exc}")

    def _upload(self, vertices: np.ndarray, existing=None):
        if existing is None:
            vao = QOpenGLVertexArrayObject(self)
            vao.create()
            vbo = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
            vbo.create()
            vbo.setUsagePattern(QOpenGLBuffer.DynamicDraw)
        else:
            vao, vbo = existing
        vao.bind()
        vbo.bind()
        data = np.ascontiguousarray(vertices, np.float32)
        vbo.allocate(data.tobytes(), data.nbytes)
        stride = VERTEX_FLOATS * 4
        for location, offset, size in ((0, 0, 3), (1, 12, 3), (2, 24, 2), (3, 32, 4)):
            self.prog.enableAttributeArray(location)
            self.prog.setAttributeBuffer(location, GL_FLOAT, offset, size, stride)
        vao.release()
        return vao, vbo

    def _free_gpu(self) -> None:
        for vao, vbo, _count, texture, _blend in self.gpu:
            vbo.destroy()
            vao.destroy()
        self.gpu = []
        for texture in self._textures.values() if hasattr(self, "_textures") else []:
            texture.destroy()
        self._textures = {}

    def _upload_scene(self) -> None:
        self._free_gpu()
        self._scene_dirty = False
        if self.scene is None:
            return
        self.prog.bind()
        for path, rgba in self.scene.textures.items():
            h, w = rgba.shape[:2]
            image = QImage(rgba.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
            texture = QOpenGLTexture(image, QOpenGLTexture.GenerateMipMaps)
            texture.setMinMagFilters(QOpenGLTexture.LinearMipMapLinear, QOpenGLTexture.Linear)
            texture.setWrapMode(QOpenGLTexture.Repeat)
            self._textures[path] = texture
        for batch in self.scene.batches:
            vao, vbo = self._upload(batch.vertices)
            self.gpu.append((vao, vbo, len(batch.vertices), self._textures.get(batch.texture), batch.blend))

    def _portrait(self, pixmap) -> QOpenGLTexture | None:
        if pixmap is None or pixmap.isNull():
            return None
        key = pixmap.cacheKey()
        if key not in self._portraits:
            texture = QOpenGLTexture(pixmap.toImage().convertToFormat(QImage.Format_RGBA8888))
            texture.setMinMagFilters(QOpenGLTexture.Linear, QOpenGLTexture.Linear)
            texture.setWrapMode(QOpenGLTexture.ClampToEdge)
            self._portraits[key] = texture
        return self._portraits[key]

    def _matrices(self) -> QMatrix4x4:
        w, h = max(1, self.width()), max(1, self.height())
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        direction = np.array([math.sin(yaw) * math.cos(pitch), math.sin(pitch), math.cos(yaw) * math.cos(pitch)])
        eye = self.target + direction * self.distance
        view = QMatrix4x4()
        view.lookAt(QVector3D(*eye), QVector3D(*self.target), QVector3D(0, 1, 0))
        proj = QMatrix4x4()
        if self.ortho:
            half = self.distance * 0.42
            proj.ortho(-half * w / h, half * w / h, -half, half, -500, 500)
        else:
            proj.perspective(35.0, w / h, 0.3, 600.0)
        mvp = proj * view
        self._mvp = np.array(mvp.data(), dtype=np.float64).reshape(4, 4).T
        self._eye = eye
        return mvp

    def paintGL(self) -> None:
        f = self.context().functions()
        f.glClearColor(0.071, 0.075, 0.094, 1.0)
        f.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        if not self.ok:
            return
        if self._scene_dirty:
            self._upload_scene()
        prog = self.prog
        prog.bind()
        mvp = self._matrices()
        prog.setUniformValue("u_mvp", mvp)
        light = np.array([0.35, 0.85, 0.45])
        light /= np.linalg.norm(light)
        prog.setUniformValue("u_light", QVector3D(*light))
        prog.setUniformValue1i("u_tex", 0)
        prog.setUniformValue1f("u_opacity", 1.0)
        prog.setUniformValue1i("u_lit", True)
        f.glEnable(GL_DEPTH_TEST)
        f.glDepthFunc(GL_LEQUAL)
        f.glDepthMask(True)
        f.glDisable(GL_BLEND)
        # opaque (with alpha cut-outs), then blended
        for blend_pass in (False, True):
            if blend_pass:
                f.glEnable(GL_BLEND)
                f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
                f.glDepthMask(False)
            prog.setUniformValue1f("u_alpha_cut", 0.02 if blend_pass else 0.45)
            for vao, _vbo, count, texture, blend in self.gpu:
                if blend != blend_pass:
                    continue
                prog.setUniformValue1i("u_use_tex", texture is not None)
                if texture is not None:
                    texture.bind(0)
                vao.bind()
                f.glDrawArrays(GL_TRIANGLES, 0, count)
                vao.release()
                if texture is not None:
                    texture.release(0)
        f.glDepthMask(True)
        self._draw_overlays(f)

    # -- overlays: geo panels, grid, hover, units ---------------------------------------------------
    def _cell_top(self, x: int, z: int) -> float:
        grid = self.scene.grid if self.scene is not None else None
        cell = grid.cell(x, z) if grid is not None else None
        return cell.height / 10.0 if cell is not None else (self.scene.lo[1] if self.scene else 0.0)

    def _draw_dynamic(self, f, vertices: np.ndarray, mode=GL_TRIANGLES, texture=None) -> None:
        if not len(vertices):
            return
        self._dynamic = self._upload(vertices, self._dynamic)
        vao = self._dynamic[0]
        self.prog.setUniformValue1i("u_use_tex", texture is not None)
        if texture is not None:
            texture.bind(0)
        vao.bind()
        f.glDrawArrays(mode, 0, len(vertices))
        vao.release()
        if texture is not None:
            texture.release(0)

    def _draw_overlays(self, f) -> None:
        prog = self.prog
        prog.setUniformValue1i("u_lit", False)
        prog.setUniformValue1f("u_alpha_cut", 0.0)
        f.glEnable(GL_BLEND)
        f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        grid = self.scene.grid if self.scene is not None else None
        lift = 0.025
        pieces = []
        if grid is not None and self.show_geo:
            for (x, z), value in self.geo.items():
                y = self._cell_top(x, z) + lift
                colour = _rgba(PANEL_COLORS.get(value, "#ffffff"), 0.42)
                pieces.append(_verts([[x + .06, y, z + .06], [x + .06, y, z + .94], [x + .94, y, z + .94],
                                      [x + .06, y, z + .06], [x + .94, y, z + .94], [x + .94, y, z + .06]], colour))
        if pieces:
            self._draw_dynamic(f, np.concatenate(pieces))
        lines = []
        if grid is not None and self.show_grid:
            colour = (1.0, 1.0, 1.0, 0.18)
            for cell in grid.cells.values():
                if cell.blocked:
                    continue
                x, z, y = cell.x, cell.z, cell.height / 10.0 + lift
                lines += [[x, y, z], [x + 1, y, z], [x, y, z], [x, y, z + 1]]
            self._draw_dynamic(f, _verts(lines, colour), GL_LINES)
        if self._hover_cell is not None and grid is not None and grid.cell(*self._hover_cell) is not None:
            x, z = self._hover_cell
            y = self._cell_top(x, z) + lift * 2
            colour = (1.0, 0.85, 0.3, 0.95) if not grid.cell(x, z).blocked else (1.0, 0.3, 0.3, 0.95)
            ring = [[x, y, z], [x + 1, y, z], [x + 1, y, z], [x + 1, y, z + 1], [x + 1, y, z + 1], [x, y, z + 1], [x, y, z + 1], [x, y, z]]
            self._draw_dynamic(f, _verts(ring, colour), GL_LINES)
        self._draw_units(f)
        f.glDisable(GL_BLEND)

    def _unit_base(self, unit: dict) -> list[np.ndarray]:
        cx, cz = unit["x"] + 0.5, unit["z"] + 0.5
        y = unit["y"] + 0.05
        big = unit.get("big", False)
        out = []
        kind = unit["kind"]
        fill = _rgba(unit.get("fill", "#ef6b73"), 0.92)
        if kind in ("panel", "base"):
            r = 0.44
            out.append(_verts([[cx - r, y, cz - r], [cx - r, y, cz + r], [cx + r, y, cz + r],
                               [cx - r, y, cz - r], [cx + r, y, cz + r], [cx + r, y, cz - r]], fill))
        else:
            r = 0.9 if big else 0.4
            segments = 28
            ang = np.linspace(0, 2 * math.pi, segments + 1)
            rim = np.stack([cx + np.sin(ang) * r, np.full_like(ang, y), cz + np.cos(ang) * r], 1)
            tris = []
            for i in range(segments):
                tris += [[cx, y, cz], rim[i], rim[i + 1]]
            out.append(_verts(tris, fill))
            for ring_colour, inner, outer in ((unit.get("ring"), r, r + 0.07),
                                              ("#8f7cff" if unit["key"] == self.selected_key else None, r + 0.08, r + 0.17)):
                if not ring_colour:
                    continue
                c = _rgba(ring_colour, 1.0)
                tris = []
                for i in range(segments):
                    a0, a1 = ang[i], ang[i + 1]
                    p0 = [cx + math.sin(a0) * inner, y + 0.004, cz + math.cos(a0) * inner]
                    p1 = [cx + math.sin(a0) * outer, y + 0.004, cz + math.cos(a0) * outer]
                    p2 = [cx + math.sin(a1) * outer, y + 0.004, cz + math.cos(a1) * outer]
                    p3 = [cx + math.sin(a1) * inner, y + 0.004, cz + math.cos(a1) * inner]
                    tris += [p0, p1, p2, p0, p2, p3]
                out.append(_verts(tris, c))
        if kind in ("panel", "base") and unit["key"] == self.selected_key:
            r = 0.52
            c = _rgba("#8f7cff", 1.0)
            out.append(_verts([[cx - r, y - 0.002, cz - r], [cx - r, y - 0.002, cz + r], [cx + r, y - 0.002, cz + r],
                               [cx - r, y - 0.002, cz - r], [cx + r, y - 0.002, cz + r], [cx + r, y - 0.002, cz - r]], c))
        facing = unit.get("facing")
        if facing is not None:
            a = math.radians(facing)
            d = np.array([math.sin(a), 0.0, math.cos(a)])
            p = np.array([d[2], 0.0, -d[0]])
            c = np.array([cx, y + 0.01, cz])
            scale = 2.2 if big else 1.25
            tip = c + d * 0.72 * scale
            left = c + p * 0.30 * scale - d * 0.12 * scale
            right = c - p * 0.30 * scale - d * 0.12 * scale
            notch = c + d * 0.12 * scale
            white = (1.0, 1.0, 1.0, 0.97)
            out.append(_verts([tip, left, notch, tip, notch, right], white))
            dark = (0.05, 0.05, 0.08, 0.9)
            out.append(_verts([tip, left, left, notch, notch, right, right, tip], dark))  # drawn as lines below
        return out

    def _draw_units(self, f) -> None:
        if not self.units:
            return
        f.glDepthFunc(GL_LEQUAL)
        tris, outline = [], []
        for unit in self.units:
            for piece in self._unit_base(unit):
                (outline if len(piece) == 8 else tris).append(piece)
        if tris:
            self._draw_dynamic(f, np.concatenate(tris))
        if outline:
            self._draw_dynamic(f, np.concatenate(outline), GL_LINES)
        # standing portrait cards, facing the camera
        yaw = math.radians(self.yaw)
        right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
        for opacity, depth in ((0.3, GL_ALWAYS), (1.0, GL_LEQUAL)):
            f.glDepthFunc(depth)
            self.prog.setUniformValue1f("u_opacity", opacity)
            for unit in self.units:
                if unit["kind"] not in ("unit", "geo"):
                    continue
                big = unit.get("big", False)
                width = 1.6 if big else 0.82
                cx, cz = unit["x"] + 0.5, unit["z"] + 0.5
                if unit.get("facing") is not None:
                    a = math.radians(unit["facing"])
                    cx -= math.sin(a) * 0.18
                    cz -= math.cos(a) * 0.18
                bottom = unit["y"] + 0.18
                top = bottom + width
                half = right * width / 2
                base = np.array([cx, 0.0, cz])
                bl = base - half + [0, bottom, 0]
                br = base + half + [0, bottom, 0]
                tr = base + half + [0, top, 0]
                tl = base - half + [0, top, 0]
                texture = self._portrait(unit.get("pixmap"))
                if texture is None:
                    colour = _rgba(unit.get("fill", "#ef6b73"), 0.85)
                    if unit["kind"] == "geo":
                        mid = base + [0, bottom + width / 2, 0]
                        quad = [mid + [0, width / 2, 0], mid + half, mid - [0, width / 2, 0],
                                mid + [0, width / 2, 0], mid - [0, width / 2, 0], mid - half]
                        self._draw_dynamic(f, _verts(quad, colour))
                        continue
                    self._draw_dynamic(f, _verts([bl, br, tr, bl, tr, tl], colour))
                    continue
                uvs = [[0, 1], [1, 1], [1, 0], [0, 1], [1, 0], [0, 0]]
                self._draw_dynamic(f, _verts([bl, br, tr, bl, tr, tl], (1, 1, 1, 1), uvs=uvs), texture=texture)
                stem = [[cx, unit["y"] + 0.06, cz], [cx, bottom, cz]]
                self._draw_dynamic(f, _verts(stem, (1, 1, 1, 0.8)), GL_LINES)
        self.prog.setUniformValue1f("u_opacity", 1.0)
        f.glDepthFunc(GL_LEQUAL)

    # -- picking ------------------------------------------------------------------------------
    def _project(self, points: np.ndarray) -> np.ndarray:
        pts = np.c_[points, np.ones(len(points))] @ self._mvp.T
        w = pts[:, 3:4]
        ndc = pts[:, :3] / np.where(np.abs(w) < 1e-9, 1e-9, w)
        sx = (ndc[:, 0] + 1) / 2 * self.width()
        sy = (1 - ndc[:, 1]) / 2 * self.height()
        return np.stack([sx, sy, ndc[:, 2]], 1)

    def unit_at(self, pos: QPoint):
        if not self.units:
            return None
        best, best_d = None, 30.0
        for unit in self.units:
            if unit["kind"] == "giant":
                continue
            cx, cz = unit["x"] + 0.5, unit["z"] + 0.5
            big = unit.get("big", False)
            card = unit["y"] + (1.0 if big else 0.6)
            for point in ((cx, unit["y"], cz), (cx, card, cz)):
                sx, sy, _ = self._project(np.array([point]))[0]
                d = math.hypot(sx - pos.x(), sy - pos.y())
                if d < best_d:
                    best, best_d = unit["key"], d
        return best

    def cell_at(self, pos: QPoint) -> tuple[int, int] | None:
        grid = self.scene.grid if self.scene is not None else None
        if grid is None:
            return None
        cells = list(grid.cells.values())
        centres = np.array([[c.x + 0.5, c.height / 10.0 if not c.blocked else self._cell_top(c.x, c.z), c.z + 0.5] for c in cells])
        screen = self._project(centres)
        d = np.hypot(screen[:, 0] - pos.x(), screen[:, 1] - pos.y())
        # prefer walkable cells; the nearest projected centre wins
        walk = np.array([not c.blocked for c in cells])
        d = np.where(walk, d, d + 6)
        i = int(np.argmin(d))
        neighbour = self._project(np.array([[cells[i].x + 1.5, centres[i][1], cells[i].z + 0.5]]))[0]
        cell_px = max(6.0, math.hypot(neighbour[0] - screen[i][0], neighbour[1] - screen[i][1]))
        if d[i] > cell_px * 1.2:
            return None
        return cells[i].x, cells[i].z

    # -- mouse --------------------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        self._press = event.position().toPoint()
        self._last = self._press
        self._press_button = event.button()
        self._dragging = False
        self._press_key = self.unit_at(self._press) if event.button() == Qt.LeftButton else None

    def mouseMoveEvent(self, event) -> None:
        pos = event.position().toPoint()
        cell = self.cell_at(pos)
        if cell != self._hover_cell:
            self._hover_cell = cell
            if cell is not None:
                self.cellHovered.emit(*cell)
            self.update()
        if self._press is None:
            return
        if not self._dragging and (pos - self._press).manhattanLength() > 5:
            self._dragging = True
        if not self._dragging:
            return
        dx, dy = pos.x() - self._last.x(), pos.y() - self._last.y()
        self._last = pos
        if self._press_button == Qt.LeftButton and self._press_key is not None:
            self.update()  # unit drag: the hover cell shows the drop target
        elif self._press_button == Qt.LeftButton:
            self.yaw = (self.yaw - dx * 0.4) % 360
            self.pitch = max(8.0, min(89.0, self.pitch + dy * 0.3))
            self.update()
        elif self._press_button in (Qt.RightButton, Qt.MiddleButton):
            yaw = math.radians(self.yaw)
            right = np.array([math.cos(yaw), 0.0, -math.sin(yaw)])
            forward = np.array([-math.sin(yaw), 0.0, -math.cos(yaw)])
            k = self.distance * 0.0016
            self.target = self.target - right * dx * k + forward * dy * k
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._press is None:
            return
        pos = event.position().toPoint()
        key, button, dragging = self._press_key, self._press_button, self._dragging
        self._press = None
        if button == Qt.LeftButton:
            if key is not None and dragging:
                cell = self.cell_at(pos)
                if cell is not None:
                    self.moved.emit(key, *cell)
            elif not dragging:
                self.selected_key = key
                self.selected.emit(key)
                self.update()
        elif button == Qt.RightButton and not dragging:
            key = self.unit_at(pos)
            cell = self.cell_at(pos) or (-1, -1)
            if key is not None:
                self.selected_key = key
                self.selected.emit(key)
            self.contextRequested.emit(key, cell[0], cell[1], event.globalPosition().toPoint())

    def leaveEvent(self, _event) -> None:
        self._hover_cell = None
        self.update()

    def wheelEvent(self, event) -> None:
        factor = 0.88 if event.angleDelta().y() > 0 else 1 / 0.88
        self.distance = max(3.0, min(250.0, self.distance * factor))
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Home:
            self.reset_camera()
        else:
            super().keyPressEvent(event)
