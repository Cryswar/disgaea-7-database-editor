# SPDX-License-Identifier: GPL-3.0-or-later
"""Field editor widgets. Every editor emits `committed(value)` when the user
finishes an edit and accepts `set_value(value)` silently."""

from __future__ import annotations

import re
import struct

from PySide6.QtCore import QEvent, QModelIndex, QObject, QSize, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSlider,
    QAbstractSpinBox,
    QApplication,
    QScrollBar,
    QTabBar,
    QCheckBox,
    QComboBox,
    QCompleter,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..schema import INT_RANGES
from ..scripts import SCRIPT
from .theme import color, repolish

ID_ROLE = Qt.UserRole + 1


def set_prop(widget: QWidget, name: str, value) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def fmt_number(value) -> str:
    if isinstance(value, float):
        if value.is_integer() and abs(value) < 1e15:
            return f"{value:.1f}"
        return repr(value)
    return str(value)


def f32_from_bits(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<i", bits))[0]


def bits_from_f32(value: float) -> int:
    return struct.unpack("<i", struct.pack("<f", value))[0]


def tidy_f32(value: float) -> float:
    """Shortest decimal that round-trips through f32 (0.1 instead of 0.10000000149)."""
    for digits in range(1, 10):
        candidate = float(f"{value:.{digits}g}")
        if struct.pack("<f", candidate) == struct.pack("<f", value):
            return candidate
    return value


class NumberEdit(QLineEdit):
    committed = Signal(object)

    def __init__(self, kind: str = "int", rust: str = "i32", parent=None, width: int = 92):
        super().__init__(parent)
        self.kind, self.rust = kind, rust
        self._value = 0
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.setFixedWidth(width)
        self.editingFinished.connect(self._finish)
        self.textEdited.connect(lambda _t: set_prop(self, "invalid", self._parse(self.text()) is None))

    def _parse(self, text: str):
        text = text.strip().replace(",", "")
        if not text:
            return None
        try:
            if self.kind == "int":
                value = int(float(text)) if re.fullmatch(r"[+-]?\d+(\.0*)?", text) else int(text, 0)
                lo, hi = INT_RANGES.get(self.rust, (-(2**63), 2**64))
                return value if lo <= value <= hi else None
            value = float(text)
            return value if value == value and value not in (float("inf"), float("-inf")) else None
        except ValueError:
            return None

    def set_value(self, value) -> None:
        self._value = value
        if not self.hasFocus() or self._parse(self.text()) != value:
            self.setText(fmt_number(value))
        set_prop(self, "invalid", False)

    def value(self):
        return self._value

    def _finish(self) -> None:
        parsed = self._parse(self.text())
        if parsed is None:
            self.setText(fmt_number(self._value))
            set_prop(self, "invalid", False)
            return
        if self.kind == "float":
            parsed = float(parsed)
        if parsed != self._value or type(parsed) is not type(self._value):
            self._value = parsed
            self.setText(fmt_number(parsed))
            self.committed.emit(parsed)
        else:
            self.setText(fmt_number(parsed))

    def commit(self) -> None:
        self._finish()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Up, Qt.Key_Down):
            self._step(1 if event.key() == Qt.Key_Up else -1, event.modifiers())
            return
        if event.key() == Qt.Key_Escape:
            self.setText(fmt_number(self._value))
            set_prop(self, "invalid", False)
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        event.ignore()  # never change values by scrolling; Up/Down keys step instead

    def _step(self, direction: int, modifiers) -> None:
        current = self._parse(self.text())
        if current is None:
            current = self._value
        step = 10 if modifiers & Qt.ShiftModifier else 1
        if self.kind == "float" and modifiers & Qt.ControlModifier:
            step = 0.1
        value = current + direction * step
        if self.kind == "int":
            lo, hi = INT_RANGES.get(self.rust, (-(2**63), 2**64))
            value = max(lo, min(hi, int(value)))
        else:
            value = round(float(value), 6)
        self.setText(fmt_number(value))
        self._finish()


class F32BitsEdit(NumberEdit):
    """Edits an i32 that actually stores the bits of an f32."""

    def __init__(self, parent=None):
        super().__init__("float", "f32", parent)
        self._bits = 0

    def set_value(self, value) -> None:
        self._bits = value
        super().set_value(tidy_f32(f32_from_bits(value)))
        self.setToolTip(f"Stored value: {value}")

    def _finish(self) -> None:
        parsed = self._parse(self.text())
        if parsed is None:
            self.setText(fmt_number(self._value))
            return
        bits = bits_from_f32(float(parsed))
        self.setText(fmt_number(tidy_f32(f32_from_bits(bits))))
        if bits != self._bits:
            self._bits = bits
            self._value = tidy_f32(f32_from_bits(bits))
            self.setToolTip(f"Stored value: {bits}")
            self.committed.emit(bits)


class TextEdit(QLineEdit):
    committed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = ""
        self.editingFinished.connect(self._finish)

    def set_value(self, value) -> None:
        self._value = value
        if self.text() != value:
            self.setText(value)
            self.setCursorPosition(0)

    def _finish(self) -> None:
        if self.text() != self._value:
            self._value = self.text()
            self.committed.emit(self._value)

    def commit(self) -> None:
        self._finish()


class ScriptEdit(QWidget):
    """Name of a Lua script, with a button that opens it in the Scripts tab."""

    committed = Signal(object)

    def __init__(self, on_jump, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.edit = TextEdit()
        self.edit.setMinimumWidth(180)
        self.edit.committed.connect(self._commit)
        self.edit.textChanged.connect(lambda text: self.go.setEnabled(bool(text)))
        self.go = QToolButton(self)
        self.go.setText("→")
        self.go.setProperty("kind", "icon")
        self.go.setToolTip("Open this script in the Scripts tab")
        self.go.setEnabled(False)
        self.go.clicked.connect(lambda: on_jump(SCRIPT, self.edit.text().strip()))
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.go)

    def _commit(self, value) -> None:
        self.committed.emit(value)

    def set_value(self, value) -> None:
        self.edit.set_value(value)

    def commit(self) -> None:
        self.edit.commit()


class MultiTextEdit(QPlainTextEdit):
    committed = Signal(object)

    def __init__(self, parent=None, lines: int = 3):
        super().__init__(parent)
        self._value = ""
        self.setTabChangesFocus(True)
        metrics = self.fontMetrics()
        self.setFixedHeight(metrics.lineSpacing() * lines + 16)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_value(self, value) -> None:
        self._value = value
        if self.toPlainText() != value:
            self.setPlainText(value)

    def focusOutEvent(self, event) -> None:
        self.commit()
        super().focusOutEvent(event)

    def commit(self) -> None:
        if self.toPlainText() != self._value:
            self._value = self.toPlainText()
            self.committed.emit(self._value)


class FlagCheck(QCheckBox):
    committed = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._value = 0
        self.clicked.connect(self._clicked)

    def set_value(self, value) -> None:
        self._value = value
        self.blockSignals(True)
        if value in (0, 1):
            self.setTristate(False)
            self.setChecked(bool(value))
            self.setToolTip("")
        else:
            self.setTristate(True)
            self.setCheckState(Qt.PartiallyChecked)
            self.setToolTip(f"Unusual value {value}; clicking sets 0/1")
        self.blockSignals(False)

    def _clicked(self) -> None:
        value = 0 if self._value == 1 else 1
        self.setTristate(False)
        self.setChecked(bool(value))
        self._value = value
        self.committed.emit(value)


class _FieldCombo(QComboBox):
    """Size to the requested character count without Qt's per-combo resize timer."""

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        # Reserve the same space as AdjustToMinimumContentsLengthWithIcon.
        return hint + QSize(self.iconSize().width() + 4, 0)

    def sizeHint(self) -> QSize:
        return self.minimumSizeHint()


class EnumCombo(_FieldCombo):
    """Choice list for an int with known meanings; unknown values still display."""

    committed = Signal(object)

    def __init__(self, options: dict[int, str], parent=None):
        super().__init__(parent)
        self._options = options
        self._value = None
        self.setMinimumContentsLength(14)
        self._fill()
        self.activated.connect(self._activated)

    def _fill(self, extra: int | None = None) -> None:
        self.blockSignals(True)
        self.clear()
        values = sorted(self._options)
        if extra is not None and extra not in self._options:
            values = sorted(values + [extra])
        for value in values:
            label = self._options.get(value, "unknown")
            self.addItem(f"{value} · {label}", value)
        self.blockSignals(False)

    def set_options(self, options: dict[int, str]) -> None:
        self._options = options
        self._fill(self._value)
        self.set_value(self._value if self._value is not None else 0)

    def set_value(self, value) -> None:
        self._value = value
        index = self.findData(value)
        if index < 0:
            self._fill(value)
            index = self.findData(value)
        self.blockSignals(True)
        self.setCurrentIndex(index)
        self.blockSignals(False)
        set_prop(self, "invalid", value not in self._options)

    def _activated(self, index: int) -> None:
        value = self.itemData(index)
        if value != self._value:
            self._value = value
            set_prop(self, "invalid", value not in self._options)
            self.committed.emit(value)


# Reference pickers for these tables show the record's description under the field.
DESCRIBED_TABLES = {"evility"}
# Pickers for these tables also show a hint after each name in the list (and search more than the name).
HINTED_TABLES = DESCRIBED_TABLES | {"gameeffect_effect"}
DESC_ROLE = Qt.UserRole + 2
SEARCH_ROLE = Qt.UserRole + 3  # what typing in a picker matches: the row text plus its description


class RefModels:
    """Shared item models (one per target table) for reference pickers."""

    def __init__(self, session):
        self.session = session
        self._models: dict[str, QStandardItemModel] = {}
        self._rows: dict[str, dict[int, int]] = {}
        self._dirty: set[str] = set()
        session.tableChanged.connect(self._dirty.add)
        session.recordChanged.connect(lambda table, _rid: self._dirty.add(table))
        session.loaded.connect(self.clear)

    def clear(self) -> None:
        for model in self._models.values():
            model.clear()
        self._models.clear()
        self._rows.clear()

    def model(self, table: str) -> QStandardItemModel:
        if table not in self._models:
            self._models[table] = QStandardItemModel()
            self._dirty.add(table)
        if table in self._dirty:
            self._rebuild(table)
        return self._models[table]

    def row_of(self, table: str, rid: int) -> int:
        self.model(table)
        return self._rows[table].get(rid, -1)

    def _rebuild(self, table: str) -> None:
        self._dirty.discard(table)
        model = self._models[table]
        session = self.session
        ids = session.ids(table)
        rows = {}
        model.setRowCount(len(ids))
        model.setColumnCount(1)
        for row, rid in enumerate(ids):
            name = session.label(table, rid)
            enum = session.enum_name(table, rid)
            text = f"{rid} · {name}" if name else f"{rid} · {enum}" if enum else str(rid)
            detail = session.ref_detail(table, rid)
            if detail:
                text += f"  [{detail}]"
            item = model.item(row)
            if item is None:
                item = QStandardItem()
                model.setItem(row, item)
            item.setText(text)
            item.setData(rid, ID_ROLE)
            item.setToolTip(f"{text}\n{enum}" if enum and name else text)
            desc = session.description(table, rid) if table in DESCRIBED_TABLES and rid > 0 else ""
            if table in DESCRIBED_TABLES:
                item.setData(desc, DESC_ROLE)
            search = desc
            if table == "gameeffect_effect":
                item.setData(session.effect_guide.hint(rid), DESC_ROLE)
                search = session.effect_guide.search_text(rid)
            item.setData(f"{text}\n{search}" if search else text, SEARCH_ROLE)
            rows[rid] = row
        self._rows[table] = rows


class IconItemDelegate(QStyledItemDelegate):
    """Draws each icon-table row with its picture; atlases load on demand as rows scroll into view."""

    SIZE = 28

    def __init__(self, icons, view_owner):
        super().__init__(view_owner)
        self.icons = icons
        icons.iconReady.connect(self._ready)

    def _ready(self, _icon_id: int) -> None:
        owner = self.parent()
        view = owner.view() if isinstance(owner, QComboBox) else owner
        if view is not None and view.isVisible():
            view.viewport().update()

    def initStyleOption(self, option, index) -> None:
        super().initStyleOption(option, index)
        rid = index.data(ID_ROLE)
        if isinstance(rid, int) and rid > 0:
            pix = self.icons.pixmap(rid, self.SIZE)
            if pix is not None:
                option.icon = QIcon(pix)
                option.features |= QStyleOptionViewItem.HasDecoration
            option.decorationSize = QSize(self.SIZE, self.SIZE)

    def sizeHint(self, option, index) -> QSize:
        hint = super().sizeHint(option, index)
        return QSize(hint.width() + self.SIZE + 6, max(hint.height(), self.SIZE + 4))


class DescItemDelegate(QStyledItemDelegate):
    """Draws each row's description faintly after its name ("Zeni Geba  -  Increase HL ..."), elided to fit."""

    GAP = 18

    def paint(self, painter, option, index) -> None:
        super().paint(painter, option, index)
        desc = index.data(DESC_ROLE)
        if not desc:
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        rect = style.subElementRect(QStyle.SE_ItemViewItemText, opt, widget)
        fm = opt.fontMetrics
        left = rect.left() + fm.horizontalAdvance(opt.text) + self.GAP
        room = rect.right() - left - 4
        if room < 40:
            return
        selected = bool(option.state & QStyle.State_Selected)
        painter.save()
        painter.setPen(QColor(color("muted" if selected else "faint")))
        painter.drawText(left, rect.top(), room, rect.height(), Qt.AlignVCenter | Qt.AlignLeft,
                         fm.elidedText(desc, Qt.ElideRight, room))
        painter.restore()


class _SearchCompleter(QCompleter):
    """Matches typed text against SEARCH_ROLE (name + description) but fills the field with the row's name."""

    def pathFromIndex(self, index) -> str:
        return index.data(Qt.DisplayRole) or ""


class RefPicker(QWidget):
    """Searchable picker for an int that references another table's record ID."""

    committed = Signal(object)
    jump = Signal(str, int)

    def __init__(self, models: RefModels, table: str, parent=None, allow_zero_label: str = "none"):
        super().__init__(parent)
        self.models, self.table = models, table
        self._value = 0
        self.zero_label = allow_zero_label
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        outer.addLayout(layout)
        self.desc = None
        if table in DESCRIBED_TABLES:
            self.desc = QLabel(self)
            self.desc.setObjectName("Faint")
            self.desc.setWordWrap(True)
            self.desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.desc.setVisible(False)
            outer.addWidget(self.desc)
        self.combo = _FieldCombo(self)
        self.combo.setEditable(True)
        self.combo.setInsertPolicy(QComboBox.NoInsert)
        self.combo.setMinimumContentsLength(22)
        self.combo.setMaxVisibleItems(18)
        self.combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._model_ready = False
        completer = _SearchCompleter(self.combo)
        completer.setCompletionRole(SEARCH_ROLE)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setMaxVisibleItems(16)
        self.completer = completer
        self.combo.setCompleter(completer)
        self.combo.lineEdit().editingFinished.connect(self._finish)
        self.combo.activated.connect(self._activated)
        completer.activated[QModelIndex].connect(self._completed)
        self.combo.installEventFilter(self)
        self.combo.lineEdit().installEventFilter(self)
        self.preview = None
        icons = getattr(models, "icons", None)
        if table == "icon" and icons is not None:
            self.preview = QLabel(self)
            self.preview.setFixedSize(30, 30)
            self.preview.setAlignment(Qt.AlignCenter)
            layout.addWidget(self.preview)
            icons.iconReady.connect(self._icon_ready)
        layout.addWidget(self.combo, 1)
        self.go = QToolButton(self)
        self.go.setText("→")
        self.go.setProperty("kind", "icon")
        self.go.setToolTip(f"Open this {table} record")
        self.go.clicked.connect(lambda: self._value and self.jump.emit(self.table, self._value))
        layout.addWidget(self.go)

    def _show_icon(self) -> None:
        if self.preview is None:
            return
        icons = self.models.icons
        pix = icons.pixmap(self._value, 28) if self._value > 0 else None
        if pix is not None:
            self.preview.setPixmap(pix)
            self.preview.setToolTip(icons.describe(self._value))
        else:
            self.preview.clear()
            self.preview.setToolTip(icons.describe(self._value) if self._value > 0 else "")

    def _icon_ready(self, icon_id: int) -> None:
        if icon_id == self._value:
            self._show_icon()

    def eventFilter(self, obj, event) -> bool:
        if event.type() in (QEvent.FocusIn, QEvent.MouseButtonPress) and not self._model_ready:
            self._attach_model()
        return False

    def _attach_model(self) -> None:
        model = self.models.model(self.table)
        self.combo.blockSignals(True)
        text = self.combo.lineEdit().text()
        self.combo.setModel(model)
        self.combo.view().setUniformItemSizes(True)
        self.completer.setModel(model)
        if self.preview is not None:
            delegate = IconItemDelegate(self.models.icons, self.combo)
            self.combo.view().setItemDelegate(delegate)
            popup = self.completer.popup()
            popup.setItemDelegate(IconItemDelegate(self.models.icons, popup))
        elif self.table in HINTED_TABLES:
            self.combo.view().setItemDelegate(DescItemDelegate(self.combo))
            popup = self.completer.popup()
            popup.setItemDelegate(DescItemDelegate(popup))
        self._model_ready = True
        row = self.models.row_of(self.table, self._value)
        self.combo.setCurrentIndex(row)
        if row < 0:
            self.combo.setEditText(text)
        self.combo.blockSignals(False)

    def set_value(self, value) -> None:
        self._value = value
        session = self.models.session
        if value in (0, -1) and session.state(self.table, value) is None:
            text, missing = f"{value} · {self.zero_label}", False
        else:
            text = session.ref_text(self.table, value)
            missing = session.state(self.table, value) is None and value not in (0, -1)
        if self._model_ready:
            self.combo.blockSignals(True)
            row = self.models.row_of(self.table, value)
            self.combo.setCurrentIndex(row)
            self.combo.blockSignals(False)
        self.combo.lineEdit().setText(text)
        self.combo.lineEdit().setCursorPosition(0)
        self.combo.setToolTip(text)
        if self.desc is not None:
            desc = session.description(self.table, value) if value > 0 and session.state(self.table, value) is not None else ""
            self.desc.setText(desc)
            self.desc.setVisible(bool(desc))
            if desc:
                self.combo.setToolTip(f"{text}\n\n{desc}")
        set_prop(self.combo, "invalid", missing)
        self.go.setEnabled(session.state(self.table, value) is not None)
        self._show_icon()

    def _activated(self, index: int) -> None:
        rid = self.combo.itemData(index, ID_ROLE)
        if rid is not None:
            self._emit(rid)

    def _completed(self, index) -> None:
        rid = index.data(ID_ROLE)
        if rid is not None:
            self._emit(rid)

    def _finish(self) -> None:
        text = self.combo.lineEdit().text().strip()
        match = re.match(r"^[+-]?\d+", text)
        if match:
            self._emit(int(match.group(0)))
        else:
            # A search term that matches exactly one entry picks it.
            model = self.models.model(self.table)
            hits = [model.item(r).data(ID_ROLE) for r in range(model.rowCount())
                    if text.lower() in (model.item(r).data(SEARCH_ROLE) or model.item(r).text()).lower()]
            if text and len(hits) == 1:
                self._emit(hits[0])
            else:
                self.set_value(self._value)

    def _emit(self, rid: int) -> None:
        lo, hi = INT_RANGES["i32"]
        if not lo <= rid <= hi:
            self.set_value(self._value)
            return
        if rid != self._value:
            self._value = rid
            self.set_value(rid)
            self.committed.emit(rid)
        else:
            self.set_value(rid)

    def commit(self) -> None:
        self._finish()


LANG_TAGS = {"en": "EN", "jp": "JP", "fr": "FR", "zhCn": "ZH-S", "zhCht": "ZH-T", "kr": "KR", "es": "ES"}


class CmlEdit(QWidget):
    """All languages of a localized string."""

    committed = Signal(object)  # emits (lang, text)

    def __init__(self, languages: tuple[str, ...], multiline: bool = False, parent=None):
        super().__init__(parent)
        self.languages = languages
        self._value: dict = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        self.edits: dict[str, QWidget] = {}
        for lang in languages:
            row = QHBoxLayout()
            row.setSpacing(6)
            tag = QLabel(LANG_TAGS.get(lang, lang))
            tag.setObjectName("LangTag")
            tag.setAlignment(Qt.AlignRight | Qt.AlignTop if multiline else Qt.AlignRight | Qt.AlignVCenter)
            tag.setFixedWidth(38)
            edit = MultiTextEdit(lines=2) if multiline else TextEdit()
            edit.committed.connect(lambda text, lang=lang: self.committed.emit((lang, text)))
            row.addWidget(tag)
            row.addWidget(edit, 1)
            layout.addLayout(row)
            self.edits[lang] = edit
        tools = QHBoxLayout()
        tools.addStretch(1)
        fill = QPushButton("Populate all languages from EN")
        fill.setProperty("kind", "flat")
        fill.setToolTip("Copy the English text into every other language (one undo step)")
        fill.clicked.connect(self._populate)
        tools.addWidget(fill)
        layout.addLayout(tools)

    def set_value(self, value) -> None:
        self._value = value if isinstance(value, dict) else {}
        for lang, edit in self.edits.items():
            edit.set_value(self._value.get(lang, ""))

    def _populate(self) -> None:
        self.commit()
        source = self._value.get("en", "")
        new = {lang: source for lang in self._value} if self._value else {lang: source for lang in self.languages}
        if new != self._value:
            self.committed.emit(("*", new))

    def commit(self) -> None:
        for edit in self.edits.values():
            edit.commit()


class Chip(QLabel):
    def __init__(self, text: str = "", status: str = "info", parent=None):
        super().__init__(text, parent)
        self.setObjectName("Chip")
        self.setProperty("status", status)

    def set(self, text: str, status: str) -> None:
        self.setText(text)
        set_prop(self, "status", status)
        self.setVisible(bool(text))


class Card(QFrame):
    """Titled, collapsible section."""

    def __init__(self, title: str, collapsed: bool = False, parent=None, object_name: str = "Card"):
        super().__init__(parent)
        self.setObjectName(object_name)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 10, 14, 12)
        outer.setSpacing(8)
        header = QHBoxLayout()
        self._shown_title = title.replace("&", "&&")
        self.toggle = QPushButton(("▸  " if collapsed else "▾  ") + self._shown_title)
        self.toggle.setObjectName("CardHeader")
        self.toggle.setCursor(Qt.PointingHandCursor)
        self.toggle.clicked.connect(self._toggle)
        self.title = title
        header.addWidget(self.toggle)
        header.addStretch(1)
        self.header = header
        outer.addLayout(header)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(6)
        outer.addWidget(self.body)
        self.body.setVisible(not collapsed)

    def set_title(self, title: str) -> None:
        self.toggle.setText(self.toggle.text()[:3] + title.replace("&", "&&"))
        self.title, self._shown_title = title, title.replace("&", "&&")

    def _toggle(self) -> None:
        visible = not self.body.isVisible()
        self.body.setVisible(visible)
        self.toggle.setText(("▾  " if visible else "▸  ") + self._shown_title)


def hline() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setStyleSheet("color: rgba(127,127,127,0.25);")
    return line


class WheelGuard(QObject):
    """App-wide filter: the mouse wheel over a dropdown, spin box or slider scrolls
    the page instead of changing the value (open dropdown lists still scroll)."""

    GUARDED = (QComboBox, QAbstractSpinBox, QAbstractSlider, QTabBar)

    def eventFilter(self, obj, event) -> bool:
        if event.type() != QEvent.Wheel or not isinstance(obj, QWidget):
            return False
        widget = obj
        guarded = False
        while widget is not None and not widget.isWindow():
            if isinstance(widget, self.GUARDED) and not isinstance(widget, QScrollBar):
                guarded = True
                break
            widget = widget.parentWidget()
        if not guarded:
            return False
        area = widget.parentWidget()
        while area is not None and not isinstance(area, QAbstractScrollArea):
            area = area.parentWidget()
        if area is not None:
            bar = area.verticalScrollBar() if event.angleDelta().y() else area.horizontalScrollBar()
            QApplication.sendEvent(bar, event)
        return True
