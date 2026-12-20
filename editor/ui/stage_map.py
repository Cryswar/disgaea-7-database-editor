# SPDX-License-Identifier: GPL-3.0-or-later
"""Map view for the stage editor: the .ced terrain grid with the stage's units on it.

Top-down mode: one square per cell (x right, z down), shaded by height; units can
be dragged to another cell. Isometric mode: cells drawn as blocks at their height
(read-only, rotatable) to get a feel for the terrain.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView

from ..stages import is_geo_symbol, is_object
from .theme import qcolor

CELL = 44.0
ISO_W, ISO_H, ISO_Z = 52.0, 26.0, 1.3  # tile width/height, pixels per height unit

SIDE_COLORS = {0: "#4ade80", 1: "#ef6b73", 2: "#a3a9bd", 3: "#fbbf24", 4: "#60a5fa"}
# geo panel colours (geopanel mask values, order of the game's ICON_ID_GEO_COLOR_* icons)
PANEL_COLORS = {1: "#ef4444", 2: "#22c55e", 3: "#3b82f6", 4: "#eab308", 5: "#d946ef", 6: "#22d3ee"}
# geo symbol colours (placement_character.geoColor, assumed = panel colour - 1; -1 = clear)
GEO_COLORS = {-1: "#e5e7eb", **{k - 1: v for k, v in PANEL_COLORS.items()}}


def height_color(t: float, blocked: bool) -> QColor:
    """t in 0..1 (low..high). Walkable: blue-grey → sand; blocked: dark slate."""
    if blocked:
        base = QColor(40, 42, 52)
        return base.lighter(100 + int(70 * t))
    low, high = QColor(54, 83, 102), QColor(214, 196, 150)
    return QColor(
        int(low.red() + (high.red() - low.red()) * t),
        int(low.green() + (high.green() - low.green()) * t),
        int(low.blue() + (high.blue() - low.blue()) * t),
    )


class MarkerItem(QGraphicsItem):
    """A unit, base panel, player base or giant spot."""

    def __init__(self, view: "MapView", key, kind: str, radius: float):
        super().__init__()
        self.view, self.key, self.kind, self.radius = view, key, kind, radius
        self.fill = QColor("#ef6b73")
        self.ring: QColor | None = None
        self.pixmap: QPixmap | None = None
        self.text = ""
        self.badge = ""
        self.facing: float | None = None
        self.bad = False
        self.selected_mark = False
        self.dimmed = False
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.PointingHandCursor)
        self._press_pos: QPointF | None = None

    def boundingRect(self) -> QRectF:
        r = self.radius + 6
        return QRectF(-r, -r, 2 * r, 2 * r + 12)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addEllipse(QPointF(0, 0), self.radius, self.radius)
        return path

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.Antialiasing)
        r = self.radius
        if self.dimmed:
            painter.setOpacity(0.45)
        outline = QPen(QColor(0, 0, 0, 160), 1.5)
        if self.kind in ("panel", "base", "giant", "gcell"):
            rect = QRectF(-r, -r, 2 * r, 2 * r)
            painter.setPen(outline)
            painter.setBrush(self.fill)
            if self.kind == "gcell":
                # a giant's own cell on the arena (placement posX/posZ)
                painter.setBrush(QColor(self.fill.red(), self.fill.green(), self.fill.blue(), 60))
                painter.setPen(QPen(self.fill, 2, Qt.DashLine))
                painter.drawRoundedRect(rect, 4, 4)
            elif self.kind == "giant":
                painter.setBrush(QColor(self.fill.red(), self.fill.green(), self.fill.blue(), 70))
                painter.setPen(QPen(self.fill, 2, Qt.DashLine))
                painter.drawEllipse(rect)
            else:
                painter.drawRoundedRect(rect, 5, 5)
        elif self.kind == "geo":
            poly = QPolygonF([QPointF(0, -r), QPointF(r, 0), QPointF(0, r), QPointF(-r, 0)])
            painter.setPen(outline)
            painter.setBrush(self.fill)
            painter.drawPolygon(poly)
        else:
            painter.setPen(outline)
            painter.setBrush(self.fill)
            painter.drawEllipse(QPointF(0, 0), r, r)
            if self.pixmap is not None and not self.pixmap.isNull():
                clip = QPainterPath()
                clip.addEllipse(QPointF(0, 0), r - 3, r - 3)
                painter.save()
                painter.setClipPath(clip)
                side = 2 * (r - 3)
                painter.drawPixmap(QRectF(-(r - 3), -(r - 3), side, side), self.pixmap, QRectF(self.pixmap.rect()))
                painter.restore()
        if self.ring is not None:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(self.ring, 3))
            painter.drawEllipse(QPointF(0, 0), r + 1.5, r + 1.5)
        if self.facing is not None:
            # 0° faces +z (down the screen in top-down view), 90° faces +x (?).
            angle = math.radians(self.facing)
            dx, dz = math.sin(angle), math.cos(angle)
            tip = QPointF(dx * (r + 6), dz * (r + 6))
            left = QPointF(dx * r - dz * 5, dz * r + dx * 5)
            right = QPointF(dx * r + dz * 5, dz * r - dx * 5)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, 230))
            painter.drawPolygon(QPolygonF([tip, left, right]))
        if self.text:
            painter.setPen(QColor("white"))
            font = QFont(painter.font())
            font.setPointSizeF(8 if len(self.text) > 2 else 9)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(QRectF(-r, -r, 2 * r, 2 * r), Qt.AlignCenter, self.text)
        if self.badge:
            font = QFont(painter.font())
            font.setPointSizeF(7)
            font.setBold(True)
            painter.setFont(font)
            metrics_w = max(18.0, 6.0 * len(self.badge))
            rect = QRectF(-metrics_w / 2, r - 4, metrics_w, 12)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(15, 16, 22, 210))
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor("white"))
            painter.drawText(rect, Qt.AlignCenter, self.badge)
        if self.bad:
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor("#ff3b3b"), 2.5, Qt.DashLine))
            painter.drawEllipse(QPointF(0, 0), r + 4, r + 4)
        if self.selected_mark:
            painter.setOpacity(1)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(qcolor("accent"), 3))
            painter.drawRoundedRect(QRectF(-r - 5, -r - 5, 2 * r + 10, 2 * r + 10), 8, 8)

    # dragging (top-down only)
    def mousePressEvent(self, event) -> None:
        self.view.marker_pressed(self, event)
        if event.button() == Qt.LeftButton and self.view.can_drag(self):
            self._press_pos = self.pos()
            self.setZValue(50)
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._press_pos is not None:
            self.setPos(event.scenePos())

    def mouseReleaseEvent(self, event) -> None:
        if self._press_pos is not None:
            start, self._press_pos = self._press_pos, None
            self.setZValue(10)
            self.view.marker_dropped(self, start, event.scenePos())
        event.accept()

    def hoverEnterEvent(self, event) -> None:
        self.view.hovered(self.key)


class MapView(QGraphicsView):
    selected = Signal(object)  # slot key, ("start",) = your base, ("giant", i) or None
    moved = Signal(object, int, int)  # key, x, z
    contextRequested = Signal(object, int, int, object)  # key or None, x, z, global pos
    cellHovered = Signal(int, int)
    zoomChanged = Signal(float)
    geoPainted = Signal(object)  # {(x, z): colour} painted in one stroke
    colorPicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHint(QPainter.Antialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setMouseTracking(True)
        self.mode = "top"
        self.rotation = 3  # isometric quarter turns; 3 matches the angle of the game's stage stills
        self.show_heights = False
        self.grid = None
        self.markers: dict[object, MarkerItem] = {}
        self.selected_key = None
        self._fit_pending = True
        self._suppress_press = False
        self.geo: dict[tuple[int, int], int] = {}
        self.show_geo = True
        self.paint_color: int | None = None  # not None = paint mode
        self._stroke: dict[tuple[int, int], int] | None = None
        self._geo_items: dict[tuple[int, int], object] = {}

    # -- geometry -------------------------------------------------------------------
    def _rot(self, x: float, z: float) -> tuple[float, float]:
        w = (self.grid.width if self.grid else 32) - 1
        d = (self.grid.depth if self.grid else 32) - 1
        for _ in range(self.rotation % 4):
            x, z = d - z, x
            w, d = d, w
        return x, z

    def cell_center(self, x: float, z: float, height: float = 0.0) -> QPointF:
        if self.mode == "top":
            return QPointF((x + 0.5) * CELL, (z + 0.5) * CELL)
        rx, rz = self._rot(x, z)
        return QPointF((rx - rz) * ISO_W / 2, (rx + rz + 1) * ISO_H / 2 - height * ISO_Z)

    def cell_at(self, point: QPointF) -> tuple[int, int]:
        return math.floor(point.x() / CELL), math.floor(point.y() / CELL)

    # -- building ---------------------------------------------------------------------
    def set_grid(self, grid, base_height: int = 0) -> None:
        self.grid = grid
        self.base_height = base_height
        self._fit_pending = True

    def rebuild(self, markers: list[dict]) -> None:
        """markers: dicts with key, kind, x, z, radius?, fill, ring, pixmap, text, badge, facing, bad, dimmed, tip."""
        scene = self.scene()
        scene.clear()
        self.markers.clear()
        self._geo_items = {}
        if self.mode == "top":
            self._draw_top()
        else:
            self._draw_iso()
        if self.show_geo or self.paint_color is not None:
            for (x, z), value in self.geo.items():
                self._geo_cell(x, z, value)
        for spec in markers:
            radius = spec.get("radius", CELL * 0.46 if self.mode == "top" else ISO_W * 0.36)
            item = MarkerItem(self, spec["key"], spec["kind"], radius)
            item.fill = QColor(spec.get("fill", "#ef6b73"))
            item.ring = QColor(spec["ring"]) if spec.get("ring") else None
            item.pixmap = spec.get("pixmap")
            item.text = spec.get("text", "")
            item.badge = spec.get("badge", "")
            item.facing = spec.get("facing")
            item.bad = spec.get("bad", False)
            item.dimmed = spec.get("dimmed", False)
            item.selected_mark = spec["key"] == self.selected_key
            item.setToolTip(spec.get("tip", ""))
            h = spec.get("height", 0)
            item.setPos(self.cell_center(spec["x"], spec["z"], h))
            item.setZValue(10 + (spec["x"] + spec["z"]) * 0.01 if self.mode == "iso" else (5 if spec["kind"] in ("base", "giant") else 10))
            if self.paint_color is not None:
                item.setAcceptedMouseButtons(Qt.NoButton)
                item.setOpacity(0.55)
            scene.addItem(item)
            self.markers[spec["key"]] = item
        rect = scene.itemsBoundingRect().adjusted(-4 * CELL, -4 * CELL, 4 * CELL, 4 * CELL)  # room for off-arena giant spots
        scene.setSceneRect(rect)
        if self._fit_pending:
            self._fit_pending = False
            self.fit()

    def _geo_polygon(self, x: int, z: int) -> QPolygonF:
        if self.mode == "top":
            r = QRectF(x * CELL + 3, z * CELL + 3, CELL - 6, CELL - 6)
            return QPolygonF([r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()])
        cell = self.grid.cell(x, z) if self.grid else None
        c = self.cell_center(x, z, cell.height if cell else self.base_height)
        return QPolygonF([QPointF(c.x(), c.y() - ISO_H / 2 + 2), QPointF(c.x() + ISO_W / 2 - 3, c.y()),
                          QPointF(c.x(), c.y() + ISO_H / 2 - 2), QPointF(c.x() - ISO_W / 2 + 3, c.y())])

    def _geo_cell(self, x: int, z: int, value: int) -> None:
        old = self._geo_items.pop((x, z), None)
        if old is not None:
            self.scene().removeItem(old)
        if not value:
            return
        col = QColor(PANEL_COLORS.get(value, "#ffffff"))
        fill = QColor(col)
        fill.setAlpha(140)
        item = self.scene().addPolygon(self._geo_polygon(x, z), QPen(col.lighter(130), 1.5), QBrush(fill))
        item.setZValue(2 if self.mode == "top" else 0.6 + (sum(self._rot(x, z))) * 0.0001)
        self._geo_items[(x, z)] = item

    def set_paint(self, color: int | None) -> None:
        self.paint_color = color
        self.setDragMode(QGraphicsView.NoDrag if color is not None else QGraphicsView.ScrollHandDrag)
        self.setCursor(Qt.CrossCursor if color is not None else Qt.ArrowCursor)

    def _paint_at(self, event) -> None:
        x, z = self._scene_cell(event)
        if self.grid is None or self.grid.cell(x, z) is None or self._stroke is None:
            return
        if self._stroke.get((x, z)) == self.paint_color:
            return
        self._stroke[(x, z)] = self.paint_color
        self.geo[(x, z)] = self.paint_color
        if not self.paint_color:
            self.geo.pop((x, z), None)
        self._geo_cell(x, z, self.paint_color)

    def _draw_top(self) -> None:
        scene = self.scene()
        grid = self.grid
        if grid is None:
            return
        lo, hi = grid.height_range
        span = max(1, hi - lo)
        pen = QPen(QColor(0, 0, 0, 70), 1)
        hatch = QBrush(QColor(255, 255, 255, 28), Qt.BDiagPattern)
        font = QFont()
        font.setPointSizeF(7)
        for (x, z), cell in grid.cells.items():
            t = min(1.0, max(0.0, (cell.height - lo) / span))
            rect = QRectF(x * CELL, z * CELL, CELL, CELL)
            item = scene.addRect(rect, pen, QBrush(height_color(t, cell.blocked)))
            item.setZValue(0)
            if cell.blocked:
                scene.addRect(rect, Qt.NoPen, hatch).setZValue(0.5)
            if self.show_heights and not cell.blocked:
                label = scene.addSimpleText(str(cell.height), font)
                label.setBrush(QColor(0, 0, 0, 150))
                label.setPos(x * CELL + 3, z * CELL + 2)
                label.setZValue(1)
        # axis ticks
        tick_font = QFont()
        tick_font.setPointSizeF(7.5)
        for x in range(0, grid.width, 4):
            t = scene.addSimpleText(str(x), tick_font)
            t.setBrush(qcolor("faint"))
            t.setPos(x * CELL + CELL / 2 - 4, -16)
        for z in range(0, grid.depth, 4):
            t = scene.addSimpleText(str(z), tick_font)
            t.setBrush(qcolor("faint"))
            t.setPos(-20, z * CELL + CELL / 2 - 7)

    def _draw_iso(self) -> None:
        scene = self.scene()
        grid = self.grid
        if grid is None:
            return
        lo, hi = grid.height_range
        floor = min(lo, self.base_height)
        span = max(1, hi - lo)
        cells = sorted(grid.cells.values(), key=lambda c: sum(self._rot(c.x, c.z)))
        edge = QPen(QColor(0, 0, 0, 90), 0.8)
        for cell in cells:
            if cell.blocked and cell.height <= self.base_height:
                continue  # empty void around the playable area
            h = cell.height
            t = min(1.0, max(0.0, (h - lo) / span))
            top_color = height_color(t, cell.blocked)
            c = self.cell_center(cell.x, cell.z, h)
            top = QPolygonF([
                QPointF(c.x(), c.y() - ISO_H / 2), QPointF(c.x() + ISO_W / 2, c.y()),
                QPointF(c.x(), c.y() + ISO_H / 2), QPointF(c.x() - ISO_W / 2, c.y()),
            ])
            drop = (h - floor) * ISO_Z
            if drop > 0:
                left = QPolygonF([
                    QPointF(c.x() - ISO_W / 2, c.y()), QPointF(c.x(), c.y() + ISO_H / 2),
                    QPointF(c.x(), c.y() + ISO_H / 2 + drop), QPointF(c.x() - ISO_W / 2, c.y() + drop),
                ])
                right = QPolygonF([
                    QPointF(c.x() + ISO_W / 2, c.y()), QPointF(c.x(), c.y() + ISO_H / 2),
                    QPointF(c.x(), c.y() + ISO_H / 2 + drop), QPointF(c.x() + ISO_W / 2, c.y() + drop),
                ])
                scene.addPolygon(left, edge, QBrush(top_color.darker(150))).setZValue(0)
                scene.addPolygon(right, edge, QBrush(top_color.darker(125))).setZValue(0)
            scene.addPolygon(top, edge, QBrush(top_color)).setZValue(0)

    # -- view ---------------------------------------------------------------------------
    def fit(self) -> None:
        rect = self.scene().sceneRect()
        if rect.isValid():
            self.fitInView(rect, Qt.KeepAspectRatio)
            self.zoomChanged.emit(self.transform().m11())

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        scale = self.transform().m11() * factor
        if 0.15 <= scale <= 6:
            self.scale(factor, factor)
            self.zoomChanged.emit(scale)

    def set_selected(self, key) -> None:
        self.selected_key = key
        for k, item in self.markers.items():
            item.selected_mark = k == key
            item.update()

    def can_drag(self, item: MarkerItem) -> bool:
        return self.mode == "top" and item.kind in ("unit", "geo", "panel", "base", "giant", "gcell")

    def marker_pressed(self, item: MarkerItem, event) -> None:
        self.set_selected(item.key)
        self.selected.emit(item.key)
        if event.button() == Qt.RightButton:
            x, z = self._cell_for(item)
            self.contextRequested.emit(item.key, x, z, event.screenPos())

    def _cell_for(self, item: MarkerItem) -> tuple[int, int]:
        if self.mode == "top":
            return self.cell_at(item.pos())
        return -1, -1

    def marker_dropped(self, item: MarkerItem, start: QPointF, end: QPointF) -> None:
        x0, z0 = self.cell_at(start)
        x, z = self.cell_at(end)
        item.setPos(start)
        if (x, z) != (x0, z0):
            self.moved.emit(item.key, x, z)

    def hovered(self, _key) -> None:
        pass

    def mousePressEvent(self, event) -> None:
        if self.paint_color is not None and self.mode == "top":
            if event.button() == Qt.LeftButton:
                self._stroke = {}
                self._paint_at(event)
            elif event.button() == Qt.RightButton:
                # right-click picks the colour under the cursor
                x, z = self._scene_cell(event)
                self.colorPicked.emit(self.geo.get((x, z), 0))
            return
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, MarkerItem):
            super().mousePressEvent(event)
            return
        if event.button() == Qt.RightButton:
            x, z = self._scene_cell(event)
            self.contextRequested.emit(None, x, z, event.globalPosition().toPoint())
            return
        if event.button() == Qt.LeftButton:
            self.set_selected(None)
            self.selected.emit(None)
        super().mousePressEvent(event)

    def _scene_cell(self, event) -> tuple[int, int]:
        if self.mode != "top":
            return -1, -1
        return self.cell_at(self.mapToScene(event.position().toPoint()))

    def mouseMoveEvent(self, event) -> None:
        if self.mode == "top":
            x, z = self._scene_cell(event)
            self.cellHovered.emit(x, z)
            if self._stroke is not None:
                self._paint_at(event)
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._stroke is not None:
            stroke, self._stroke = self._stroke, None
            if stroke:
                self.geoPainted.emit(stroke)
            return
        super().mouseReleaseEvent(event)

    def drawBackground(self, painter: QPainter, rect) -> None:
        painter.fillRect(rect, qcolor("input"))
