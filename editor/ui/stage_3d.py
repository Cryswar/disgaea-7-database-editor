# SPDX-License-Identifier: GPL-3.0-or-later
"""'3D preview' tab of the stage editor: a cached software render of the map
(editor/map3d.py) with the stage's units drawn on top."""

from __future__ import annotations

import hashlib
import json
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QBrush, QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsItem, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView

from ..map3d import GAME_YAW, Projection, SceneBuilder, render
from .theme import qcolor

RENDER_VERSION = 1  # bump when the renderer's output changes (invalidates the cache)
WIDTH, HEIGHT = 1600, 1000


class _Job(QRunnable):
    def __init__(self, provider: "Map3DProvider", key: str, map_path: str, yaw: float):
        super().__init__()
        self.provider, self.key, self.map_path, self.yaw = provider, key, map_path, yaw

    def run(self) -> None:
        provider = self.provider
        image, projection, info, error = QImage(), None, "", ""
        try:
            png, meta = provider.cache_paths(self.key)
            if png.is_file() and meta.is_file():
                image = QImage(str(png))
                raw = json.loads(meta.read_text(encoding="utf-8"))
                projection, info = Projection.from_dict(raw["projection"]), raw.get("info", "")
            else:
                data, _source = provider.maps.read(self.map_path)
                scene = provider.builder.build(data)
                pil, projection = render(scene, self.yaw, WIDTH, HEIGHT)
                skipped = [n for n in scene.skipped]
                info = (f"{scene.models} models · {len(scene.triangles):,} triangles"
                        + (f" · skipped {len(skipped)}: {', '.join(skipped[:3])}" if skipped else ""))
                png.parent.mkdir(parents=True, exist_ok=True)
                pil.save(png)
                meta.write_text(json.dumps({"projection": projection.to_dict(), "info": info}), encoding="utf-8")
                image = QImage(str(png))
        except Exception as exc:  # noqa: BLE001 - shown in the tab
            error = f"{exc}\n{traceback.format_exc(limit=2)}"
        provider._done.emit(self.key, image, projection.to_dict() if projection else {}, info, error)


class Map3DProvider(QObject):
    """Renders map previews in a background thread; results are cached as PNGs under
    cache/vanilla/map3d (cleared with the vanilla dump when the game updates)."""

    ready = Signal(str)  # key
    _done = Signal(str, QImage, dict, str, str)

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.builder: SceneBuilder | None = None
        self.maps = None
        self.results: dict[str, tuple[QImage, Projection | None, str, str]] = {}
        self.pending: set[str] = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)  # SceneBuilder caches are not thread-safe
        self._done.connect(self._finished)
        session.loaded.connect(self.reset)

    def reset(self) -> None:
        self.results.clear()
        self.builder = None

    def setup(self, maps) -> None:
        self.maps = maps
        if self.builder is None and self.session.game_dir is not None:
            mod_dir = self.session.mod.mod_dir if self.session.mod else None
            self.builder = SceneBuilder(self.session.game_dir, mod_dir)

    def key(self, map_path: str, yaw: float) -> str:
        source = map_path.lower()
        loose = self.maps.loose_path(map_path) if self.maps else None
        if loose is not None:
            stat = loose.stat()
            source += f"|{loose}|{stat.st_size}|{stat.st_mtime_ns}"
        digest = hashlib.sha1(f"{RENDER_VERSION}|{source}".encode()).hexdigest()[:16]
        return f"{digest}_{int(yaw) % 360}"

    def cache_paths(self, key: str) -> tuple[Path, Path]:
        root = self.session.vanilla.root / "map3d"
        return root / f"{key}.png", root / f"{key}.json"

    def get(self, map_path: str, yaw: float):
        """(QImage, Projection, info, error) or None while rendering (ready(key) fires later)."""
        key = self.key(map_path, yaw)
        if key in self.results:
            return self.results[key]
        if key not in self.pending:
            self.pending.add(key)
            self.pool.start(_Job(self, key, map_path, yaw))
        return None

    def _finished(self, key: str, image: QImage, projection: dict, info: str, error: str) -> None:
        self.pending.discard(key)
        self.results[key] = (image, Projection.from_dict(projection) if projection else None, info, error)
        self.ready.emit(key)


class _Marker(QGraphicsItem):
    def __init__(self, view: "Preview3DView", key, radius: float, fill: QColor, pixmap: QPixmap | None,
                 ring: QColor | None, text: str, square: bool):
        super().__init__()
        self.view, self.key, self.radius = view, key, radius
        self.fill, self.pixmap, self.ring, self.text, self.square = fill, pixmap, ring, text, square
        self.selected = False
        self.setCursor(Qt.PointingHandCursor)

    def boundingRect(self) -> QRectF:
        r = self.radius + 5
        return QRectF(-r, -r, 2 * r, 2 * r)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.Antialiasing)
        r = self.radius
        painter.setPen(QPen(QColor(0, 0, 0, 180), 1.5))
        painter.setBrush(self.fill)
        if self.square:
            painter.drawRoundedRect(QRectF(-r, -r, 2 * r, 2 * r), 4, 4)
        else:
            painter.drawEllipse(QPointF(0, 0), r, r)
            if self.pixmap is not None and not self.pixmap.isNull():
                clip = QPainterPath()
                clip.addEllipse(QPointF(0, 0), r - 2, r - 2)
                painter.save()
                painter.setClipPath(clip)
                painter.drawPixmap(QRectF(-(r - 2), -(r - 2), 2 * (r - 2), 2 * (r - 2)), self.pixmap, QRectF(self.pixmap.rect()))
                painter.restore()
        if self.text:
            painter.setPen(QColor("white"))
            painter.drawText(QRectF(-r, -r, 2 * r, 2 * r), Qt.AlignCenter, self.text)
        if self.ring is not None:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(self.ring, 3))
            painter.drawEllipse(QPointF(0, 0), r + 1.5, r + 1.5)
        if self.selected:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(qcolor("accent"), 3))
            painter.drawRoundedRect(QRectF(-r - 4, -r - 4, 2 * r + 8, 2 * r + 8), 6, 6)

    def mousePressEvent(self, event) -> None:
        self.view.selected.emit(self.key)
        event.accept()


class Preview3DView(QGraphicsView):
    selected = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.markers: dict = {}
        self._fit_pending = True
        self._image_key = ""

    def show_render(self, image_key: str, image: QImage, projection: Projection | None, markers: list[dict], selected) -> None:
        scene = self.scene()
        scene.clear()
        self.markers.clear()
        scene.addItem(QGraphicsPixmapItem(QPixmap.fromImage(image)))
        if projection is not None:
            radius = max(7.0, min(22.0, projection.scale * 0.42))
            for spec in markers:
                px, py = projection.project(*spec["pos"])
                item = _Marker(self, spec["key"], radius * spec.get("size", 1.0), QColor(spec["fill"]), spec.get("pixmap"),
                               QColor(spec["ring"]) if spec.get("ring") else None, spec.get("text", ""), spec.get("square", False))
                item.setPos(px, py - radius * 0.6)
                item.setZValue(10 + py * 0.001)
                item.selected = spec["key"] == selected
                item.setToolTip(spec.get("tip", ""))
                scene.addItem(item)
                self.markers[spec["key"]] = item
        scene.setSceneRect(QRectF(0, 0, image.width(), image.height()))
        if self._fit_pending or image_key != self._image_key:
            self._fit_pending = False
            self.fit()
        self._image_key = image_key

    def set_selected(self, key) -> None:
        for k, item in self.markers.items():
            item.selected = k == key
            item.update()

    def fit(self) -> None:
        self.fitInView(self.scene().sceneRect(), Qt.KeepAspectRatio)

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        scale = self.transform().m11() * factor
        if 0.1 <= scale <= 8:
            self.scale(factor, factor)

    def drawBackground(self, painter: QPainter, rect) -> None:
        painter.fillRect(rect, QColor(18, 19, 24))
