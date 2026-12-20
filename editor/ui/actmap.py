# SPDX-License-Identifier: GPL-3.0-or-later
"""Paintable grid for actmap.line (skill area maps).

Each line is {check, column[21]}. In vanilla data -1 marks the user's tile and
positive numbers mark affected tiles, usually numbered 1..N in the order they
are hit (vanilla goes up to 221 on the 21x21 diamond map 16; no limit is
enforced here). Lines run top (far, in front of the user) to bottom.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .form import MISSING, SPECIAL_BUILDERS, Binding
from .theme import qcolor

CELL = 26
AUTO = "auto"  # brush: next free number


class GridCanvas(QWidget):
    painted = Signal(list)  # new lines (list of column lists)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines: list[list[int]] = []
        self.vanilla: list[list[int]] | None = None
        self.brush = AUTO
        self._drag: list[list[int]] | None = None
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._hover = None

    def set_lines(self, lines: list[list[int]], vanilla) -> None:
        self.lines = [list(l) for l in lines]
        self.vanilla = vanilla
        self.updateGeometry()
        self.update()

    def sizeHint(self) -> QSize:
        cols = max((len(l) for l in self.lines), default=21)
        return QSize(cols * CELL + 1, max(1, len(self.lines)) * CELL + 1)

    def _cell(self, pos):
        col, row = int(pos.x() // CELL), int(pos.y() // CELL)
        if 0 <= row < len(self.lines) and 0 <= col < len(self.lines[row]):
            return row, col
        return None

    def mousePressEvent(self, event) -> None:
        cell = self._cell(event.position())
        if cell is None:
            return
        self._drag = [list(l) for l in self.lines]
        brush = 0 if event.button() == Qt.RightButton else self.brush
        self._paint(cell, brush)

    def mouseMoveEvent(self, event) -> None:
        cell = self._cell(event.position())
        if cell != self._hover:
            self._hover = cell
            if cell:
                value = self.lines[cell[0]][cell[1]]
                self.setToolTip(f"line {cell[0]}, column {cell[1]}: {value}")
            self.update()
        if self._drag is not None and cell is not None:
            brush = 0 if event.buttons() & Qt.RightButton else self.brush
            self._paint(cell, brush)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            changed = self._drag != self.lines
            self._drag = None
            if changed:
                self.painted.emit([list(l) for l in self.lines])

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def highest(self) -> int:
        return max((v for line in self.lines for v in line), default=0)

    def _paint(self, cell, value) -> None:
        row, col = cell
        if value == AUTO:
            if self.lines[row][col] > 0 or self.lines[row][col] == -1:
                return  # auto only numbers empty tiles
            value = max(self.highest(), 0) + 1
        if value == -1:
            # only one user tile: painting it elsewhere moves it
            for r, line in enumerate(self.lines):
                for c, v in enumerate(line):
                    if v == -1 and (r, c) != (row, col):
                        line[c] = 0
        if self.lines[row][col] != value:
            self.lines[row][col] = value
            self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        border = qcolor("border")
        base = qcolor("input")
        accent = qcolor("accent")
        text = qcolor("text")
        font = QFont(self.font())
        font.setBold(True)
        top = max(self.highest(), 1)
        for r, line in enumerate(self.lines):
            for c, value in enumerate(line):
                rect = QRectF(c * CELL + 1, r * CELL + 1, CELL - 2, CELL - 2)
                if value == -1:
                    fill = QColor(accent)
                elif value > 0:
                    fill = QColor("#f59e0b")
                    fill.setAlphaF(0.35 + 0.65 * min(1.0, value / top))
                elif value < -1:
                    fill = QColor("#ef4444")
                else:
                    fill = base
                painter.setPen(QPen(border, 1))
                painter.setBrush(fill)
                painter.drawRoundedRect(rect, 4, 4)
                van = self.vanilla[r][c] if self.vanilla and r < len(self.vanilla) and c < len(self.vanilla[r]) else None
                if van is not None and van != value:
                    painter.setPen(QPen(qcolor("info"), 2))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 3, 3)
                if value:
                    font.setPointSizeF(8.5 if abs(value) < 100 else 6.8)
                    painter.setFont(font)
                    painter.setPen(text if value != -1 else QColor("#ffffff"))
                    painter.drawText(rect, Qt.AlignCenter, "U" if value == -1 else str(value))
        if self._hover:
            r, c = self._hover
            painter.setPen(QPen(text, 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(c * CELL + 1, r * CELL + 1, CELL - 2, CELL - 2), 4, 4)
        painter.end()


class ActMapBinding(Binding):
    big = True
    stacked = True

    def __init__(self, ctx, path, struct_key, label):
        super().__init__(ctx, path, label)
        self.widget = QWidget()
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        tools = QHBoxLayout()
        tools.setSpacing(4)
        tools.addWidget(QLabel("Brush"))
        self.group = QButtonGroup(self.widget)
        for bid, text, tip in (
            (1, "Auto (next #)", "Paint empty tiles; each gets the next free number (highest + 1)"),
            (2, "Number", "Paint the number in the box (any tile)"),
            (3, "User", "Move the skill user's tile (-1) here; the old one is cleared"),
            (4, "Erase", "Clear tiles (right-click always erases)"),
        ):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setProperty("kind", "flat")
            button.setToolTip(tip)
            self.group.addButton(button, bid)
            tools.addWidget(button)
            if bid == 2:
                self.number = QSpinBox()
                self.number.setRange(1, 2_000_000_000)
                self.number.setValue(1)
                self.number.setFixedWidth(84)
                self.number.setToolTip("Value painted by the Number brush")
                self.number.valueChanged.connect(lambda _v: (self.group.button(2).setChecked(True), self._brush(2)))
                tools.addWidget(self.number)
        self.group.button(1).setChecked(True)
        self.group.idClicked.connect(self._brush)
        tools.addSpacing(12)
        renumber = QPushButton("Renumber 1…N")
        renumber.setProperty("kind", "flat")
        renumber.setToolTip("Close gaps: keep the current order but number the tiles 1, 2, 3 …")
        renumber.clicked.connect(self._renumber)
        tools.addWidget(renumber)
        self.next_label = QLabel("")
        self.next_label.setObjectName("Faint")
        tools.addWidget(self.next_label)
        tools.addStretch(1)
        layout.addLayout(tools)
        rows = QHBoxLayout()
        rows.setSpacing(4)
        for text, fn in (("+ Row above", lambda: self._rows(0, 1)), ("− Row above", lambda: self._rows(0, -1)),
                         ("+ Row below", lambda: self._rows(1, 1)), ("− Row below", lambda: self._rows(1, -1))):
            button = QPushButton(text)
            button.setProperty("kind", "flat")
            button.clicked.connect(fn)
            rows.addWidget(button)
        rows.addStretch(1)
        layout.addLayout(rows)
        self.canvas = GridCanvas()
        self.canvas.painted.connect(self._painted)
        layout.addWidget(self.canvas, 0, Qt.AlignLeft)
        hint = QLabel("Left-click/drag paints, right-click erases. U = skill user (-1). Numbers mark affected tiles "
                      "(vanilla numbers them 1…N in hit order; the exact rule is unconfirmed). Blue outline = differs from vanilla.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._value: list = []

    def _brush(self, bid: int) -> None:
        # QButtonGroup treats id -1 as "auto-assign", so buttons use 1-4 and map here.
        self.canvas.brush = {1: AUTO, 2: self.number.value(), 3: -1, 4: 0}[bid]

    def _renumber(self) -> None:
        cells = [(v, r, c) for r, line in enumerate(self.canvas.lines) for c, v in enumerate(line) if v > 0]
        cells.sort()
        lines = [list(l) for l in self.canvas.lines]
        for new, (_v, r, c) in enumerate(cells, start=1):
            lines[r][c] = new
        if lines != self.canvas.lines:
            self._painted(lines)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self._value = copy.deepcopy(value)
        lines = [line.get("column", []) for line in value]
        van = [line.get("column", []) for line in vanilla] if vanilla is not MISSING and vanilla is not None else None
        self.canvas.set_lines(lines, van)
        self.canvas.adjustSize()
        top = self.canvas.highest()
        self.next_label.setText(f"{sum(1 for l in lines for v in l if v > 0)} tiles · highest {max(top, 0)} · next {max(top, 0) + 1}")
        self.mark(value, vanilla)

    def _painted(self, lines: list) -> None:
        new = copy.deepcopy(self._value)
        for entry, columns in zip(new, lines):
            entry["column"] = columns
        self.ctx.commit(self.path, new, "Paint area map")

    def _rows(self, where: int, delta: int) -> None:
        new = copy.deepcopy(self._value)
        width = len(new[0]["column"]) if new else 21
        if delta > 0:
            line = {"check": 1, "column": [0] * width}
            new.insert(0 if where == 0 else len(new), line)
        elif new:
            new.pop(0 if where == 0 else -1)
        self.ctx.commit(self.path, new, "Change area map rows")


SPECIAL_BUILDERS["actmap"] = ActMapBinding
