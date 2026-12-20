# SPDX-License-Identifier: GPL-3.0-or-later
"""Top-down terrain canvas for the Maps workspace.

One square per cell (x right, z down), shaded by height or by top texture.
Left-drag paints with the current tool (one undo step per stroke), Shift+drag
paints a rectangle, right-click picks the cell under the cursor, middle-drag
(or Space+drag) pans, the wheel zooms at the cursor.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from ..mapdoc import HOLE, MapDocument
from .stage_map import height_color
from .theme import qcolor

MIN_CELL, MAX_CELL = 6.0, 96.0


class MapCanvas(QWidget):
    strokeStarted = Signal(int, int)
    strokeCells = Signal(object)  # list[(x, z)] newly touched in the current stroke
    strokeFinished = Signal()
    rectPainted = Signal(int, int, int, int)  # x0, z0, x1, z1 (inclusive)
    picked = Signal(int, int)
    hovered = Signal(int, int)  # -1, -1 when outside

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 240)
        self.doc: MapDocument | None = None
        self.cell = 28.0
        self.offset = QPointF(40, 40)
        self.brush = 1
        self.color_mode = "height"  # height | texture
        self.show_heights = True
        self.show_units = True
        self.swatches: dict[int, QColor] = {}
        self.markers: list[dict] = []
        self._hover: tuple[int, int] | None = None
        self._stroke: set | None = None
        self._rect_start: tuple[int, int] | None = None
        self._pan_from: QPointF | None = None
        self._space = False
        self._fit_pending = True

    # -- data ----------------------------------------------------------------------------
    def set_document(self, doc: MapDocument | None, fit: bool = True) -> None:
        self.doc = doc
        if fit:
            self._fit_pending = True
        self.update()

    def set_markers(self, markers: list[dict]) -> None:
        self.markers = markers
        self.update()

    def fit(self) -> None:
        if self.doc is None:
            return
        margin = 36
        w, h = max(1, self.width() - 2 * margin), max(1, self.height() - 2 * margin)
        self.cell = max(MIN_CELL, min(MAX_CELL, min(w / self.doc.width, h / self.doc.depth)))
        self.offset = QPointF((self.width() - self.cell * self.doc.width) / 2,
                              (self.height() - self.cell * self.doc.depth) / 2)
        self.update()

    # -- geometry ------------------------------------------------------------------------
    def cell_at(self, pos: QPointF) -> tuple[int, int]:
        return (math.floor((pos.x() - self.offset.x()) / self.cell),
                math.floor((pos.y() - self.offset.y()) / self.cell))

    def cell_rect(self, x: int, z: int) -> QRectF:
        return QRectF(self.offset.x() + x * self.cell, self.offset.y() + z * self.cell, self.cell, self.cell)

    def brush_cells(self, x: int, z: int) -> list[tuple[int, int]]:
        r0 = -(self.brush - 1) // 2
        cells = [(x + dx, z + dz) for dx in range(r0, r0 + self.brush) for dz in range(r0, r0 + self.brush)]
        return [c for c in cells if self.doc is not None and self.doc.inside(*c)]

    # -- painting ----------------------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), qcolor("input"))
        doc = self.doc
        if doc is None:
            p.setPen(qcolor("faint"))
            p.drawText(self.rect(), Qt.AlignCenter, "Create or pick a map")
            return
        if self._fit_pending:
            self._fit_pending = False
            self.fit()
        lo, hi = doc.height_range()
        span = max(1, hi - lo)
        grid_pen = QPen(QColor(0, 0, 0, 70), 1) if self.cell >= 10 else Qt.NoPen
        hole = QColor(10, 11, 15)
        hatch = QBrush(QColor(255, 255, 255, 40), Qt.BDiagPattern)
        font = QFont()
        font.setPointSizeF(max(6.0, min(10.0, self.cell / 4.2)))
        p.setFont(font)
        visible = self.rect()
        for (x, z), raw in doc.cells.items():
            rect = self.cell_rect(x, z)
            if not rect.intersects(QRectF(visible)):
                continue
            spec = doc.spec_of(raw)
            p.setPen(grid_pen)
            if spec is HOLE:
                p.setBrush(hole)
                p.drawRect(rect)
                continue
            height, top, _side, blocked = spec
            t = min(1.0, max(0.0, (height - lo) / span))
            if self.color_mode == "texture" and top in self.swatches:
                fill = QColor(self.swatches[top])
                fill = fill.lighter(80 + int(50 * t))
            else:
                fill = height_color(t, False)
            if blocked:
                fill = fill.darker(185)
            p.setBrush(fill)
            p.drawRect(rect)
            if blocked:
                p.setBrush(hatch)
                p.setPen(Qt.NoPen)
                p.drawRect(rect)
            if self.show_heights and self.cell >= 22:
                p.setPen(QColor(0, 0, 0, 170) if t > 0.45 and not blocked else QColor(255, 255, 255, 190))
                p.drawText(rect.adjusted(2, 1, -2, -1), Qt.AlignLeft | Qt.AlignTop, str(height))
        self._paint_ticks(p, doc)
        if self.show_units:
            self._paint_markers(p)
        self._paint_cursor(p)

    def _paint_ticks(self, p: QPainter, doc: MapDocument) -> None:
        font = QFont()
        font.setPointSizeF(7.5)
        p.setFont(font)
        p.setPen(qcolor("faint"))
        step = 1 if self.cell >= 26 else (2 if self.cell >= 14 else 5)
        for x in range(0, doc.width, step):
            r = self.cell_rect(x, 0)
            p.drawText(QRectF(r.x(), r.y() - 16, r.width(), 14), Qt.AlignCenter, str(x))
        for z in range(0, doc.depth, step):
            r = self.cell_rect(0, z)
            p.drawText(QRectF(r.x() - 30, r.y(), 26, r.height()), Qt.AlignRight | Qt.AlignVCenter, str(z))

    def _paint_markers(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.Antialiasing)
        for m in self.markers:
            rect = self.cell_rect(m["x"], m["z"])
            c = rect.center()
            r = self.cell * 0.42
            fill = QColor(m.get("fill", "#ef6b73"))
            p.setPen(QPen(QColor("#ff3b3b"), 2.5, Qt.DashLine) if m.get("bad") else QPen(QColor(0, 0, 0, 170), 1.5))
            p.setBrush(fill)
            if m["kind"] == "base":
                p.drawRoundedRect(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), 4, 4)
            else:
                p.drawEllipse(c, r, r)
            pix: QPixmap | None = m.get("pixmap")
            if pix is not None and not pix.isNull() and r > 6:
                clip = QPainterPath()
                clip.addEllipse(c, r - 2, r - 2)
                p.save()
                p.setClipPath(clip)
                p.drawPixmap(QRectF(c.x() - r + 2, c.y() - r + 2, 2 * r - 4, 2 * r - 4), pix, QRectF(pix.rect()))
                p.restore()
            elif m.get("text") and r > 6:
                p.setPen(QColor("white"))
                p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, m["text"])
            facing = m.get("facing")
            if facing is not None and r > 5:
                a = math.radians(facing)
                dx, dz = math.sin(a), math.cos(a)
                tip = QPointF(c.x() + dx * (r + 5), c.y() + dz * (r + 5))
                left = QPointF(c.x() + dx * r - dz * 4, c.y() + dz * r + dx * 4)
                right = QPointF(c.x() + dx * r + dz * 4, c.y() + dz * r - dx * 4)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(255, 255, 255, 230))
                p.drawPolygon(QPolygonF([tip, left, right]))
        p.setRenderHint(QPainter.Antialiasing, False)

    def _paint_cursor(self, p: QPainter) -> None:
        if self._rect_start is not None and self._hover is not None:
            (x0, z0), (x1, z1) = self._rect_start, self._hover
            r = self.cell_rect(min(x0, x1), min(z0, z1)).united(self.cell_rect(max(x0, x1), max(z0, z1)))
            p.setPen(QPen(qcolor("accent"), 2, Qt.DashLine))
            p.setBrush(QColor(143, 124, 255, 50))
            p.drawRect(r)
            return
        if self._hover is None or self.doc is None or not self.doc.inside(*self._hover):
            return
        cells = self.brush_cells(*self._hover)
        if not cells:
            return
        xs, zs = [c[0] for c in cells], [c[1] for c in cells]
        r = self.cell_rect(min(xs), min(zs)).united(self.cell_rect(max(xs), max(zs)))
        p.setPen(QPen(QColor(255, 216, 77), 2))
        p.setBrush(Qt.NoBrush)
        p.drawRect(r)

    # -- mouse -----------------------------------------------------------------------------
    def mousePressEvent(self, event) -> None:
        pos = event.position()
        if event.button() == Qt.MiddleButton or (event.button() == Qt.LeftButton and self._space):
            self._pan_from = pos
            self.setCursor(Qt.ClosedHandCursor)
            return
        if self.doc is None:
            return
        x, z = self.cell_at(pos)
        if event.button() == Qt.RightButton:
            if self.doc.inside(x, z):
                self.picked.emit(x, z)
            return
        if event.button() != Qt.LeftButton or not self.doc.inside(x, z):
            return
        if event.modifiers() & Qt.ShiftModifier:
            self._rect_start = (x, z)
            self.update()
            return
        self._stroke = set()
        self.strokeStarted.emit(x, z)
        self._extend(x, z)

    def _extend(self, x: int, z: int) -> None:
        new = [c for c in self.brush_cells(x, z) if c not in self._stroke]
        if new:
            self._stroke.update(new)
            self.strokeCells.emit(new)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._pan_from is not None:
            self.offset += pos - self._pan_from
            self._pan_from = pos
            self.update()
            return
        cell = self.cell_at(pos)
        if cell != self._hover:
            self._hover = cell
            inside = self.doc is not None and self.doc.inside(*cell)
            self.hovered.emit(*(cell if inside else (-1, -1)))
            if self._stroke is not None and inside:
                self._extend(*cell)
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if self._pan_from is not None:
            self._pan_from = None
            self.setCursor(Qt.ArrowCursor)
            return
        if self._rect_start is not None:
            start, self._rect_start = self._rect_start, None
            end = self._hover if self._hover is not None else start
            ex = max(0, min(self.doc.width - 1, end[0]))
            ez = max(0, min(self.doc.depth - 1, end[1]))
            self.rectPainted.emit(min(start[0], ex), min(start[1], ez), max(start[0], ex), max(start[1], ez))
            self.update()
            return
        if self._stroke is not None:
            self._stroke = None
            self.strokeFinished.emit()

    def leaveEvent(self, _event) -> None:
        self._hover = None
        self.hovered.emit(-1, -1)
        self.update()

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        new = max(MIN_CELL, min(MAX_CELL, self.cell * factor))
        pos = event.position()
        k = new / self.cell
        self.offset = pos - (pos - self.offset) * k
        self.cell = new
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space = True
            self.setCursor(Qt.OpenHandCursor)
        elif event.key() == Qt.Key_Home:
            self.fit()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space = False
            self.setCursor(Qt.ArrowCursor)
        else:
            super().keyReleaseEvent(event)
