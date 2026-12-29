# SPDX-License-Identifier: GPL-3.0-or-later
"""Filterable list of a table's records."""

from __future__ import annotations

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPixmap

from ..knowledge import humanize
from ..schema import get_path
from .theme import STATUS_COLORS, qcolor

SORT_ROLE = Qt.UserRole + 10
STATUS_ROLE = Qt.UserRole + 11
ID_ROLE = Qt.UserRole + 1

_ICON_CACHE: dict[str, QIcon] = {}


def status_icon(status: str) -> QIcon:
    key = status + qcolor(STATUS_COLORS.get(status, "faint")).name()
    if key not in _ICON_CACHE:
        pix = QPixmap(10, 10)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        color = qcolor(STATUS_COLORS.get(status, "faint"))
        if status == "vanilla":
            color.setAlphaF(0.0)
        painter.setBrush(color)
        painter.drawEllipse(1, 1, 8, 8)
        painter.end()
        _ICON_CACHE[key] = QIcon(pix)
    return _ICON_CACHE[key]


STATUS_TEXT = {"vanilla": "", "modded": "Modded", "new": "New"}


class RecordListModel(QAbstractTableModel):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.table: str | None = None
        self.ids: list[int] = []
        self.rows: dict[int, int] = {}
        self.columns: list[tuple[str, str]] = []  # (key, header)
        self.has_desc = False  # the table has help / description text
        session.tableChanged.connect(self._table_changed)
        session.recordChanged.connect(self._record_changed)
        session.loaded.connect(lambda: self.set_table(self.table))

    def set_table(self, table: str | None) -> None:
        self.beginResetModel()
        self.table = table
        if table and self.session.ready:
            self.ids = list(self.session.ids(table))
            spec = self.session.knowledge.table(table)
            extra = [(name, spec.get("fields", {}).get(name, {}).get("label") or humanize(name)) for name in spec.get("columns", [])]
            self.columns = [("#id", "ID"), ("#name", "Name"), ("#enum", "Enum")] + extra + [("#state", "State")]
            if not self.session.schema.enum_field(table):
                self.columns = [c for c in self.columns if c[0] != "#enum"]
            names = {f.name for f in self.session.schema.fields(table)}
            self.has_desc = table == "talk" or bool(names & {"help", "helpText", "description"})
        else:
            self.ids, self.columns = [], []
            self.has_desc = False
        self.rows = {rid: row for row, rid in enumerate(self.ids)}
        self.endResetModel()

    def _table_changed(self, table: str) -> None:
        if table == self.table:
            self.set_table(table)

    def _record_changed(self, table: str, rid: int) -> None:
        if table == self.table and rid in self.rows:
            row = self.rows[rid]
            self.dataChanged.emit(self.index(row, 0), self.index(row, len(self.columns) - 1))

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole and section < len(self.columns):
            return self.columns[section][1]
        return None

    def _cell(self, rid: int, key: str) -> str:
        session = self.session
        if key == "#id":
            return str(rid)
        if key == "#name":
            return session.label(self.table, rid)
        if key == "#enum":
            return session.enum_name(self.table, rid)
        if key == "#state":
            state = session.state(self.table, rid)
            text = STATUS_TEXT.get(state.status, "")
            if state.dirty:
                text = (text + " • unsaved").strip(" •")
            return text
        record = session.get(self.table, rid)
        try:
            value = get_path(record, (key,))
        except (KeyError, TypeError):
            return ""
        spec = session.knowledge.field_spec(self.table, (key,))
        if spec.get("ref") and isinstance(value, int):
            return session.ref_text(spec["ref"], value) if value else "—"
        if spec.get("enum") is not None and isinstance(value, int):
            return session.knowledge.enum(spec["enum"]).get(value, str(value))
        if spec.get("flag") or key.startswith("is"):
            return "✓" if value == 1 else ""
        if isinstance(value, list):
            return ", ".join(str(v) for v in value[:6])
        return str(value)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        rid = self.ids[index.row()]
        key = self.columns[index.column()][0]
        if role == Qt.DisplayRole:
            return self._cell(rid, key)
        if role == SORT_ROLE:
            if key == "#id":
                return rid
            text = self._cell(rid, key)
            try:
                return float(text)
            except ValueError:
                return text.lower()
        if role == ID_ROLE:
            return rid
        state = self.session.state(self.table, rid)
        if state is None:
            return None
        if role == STATUS_ROLE:
            return "dirty" if state.dirty else state.status
        if role == Qt.DecorationRole and key == "#id":
            return status_icon("dirty" if state.dirty else state.status)
        if role == Qt.ForegroundRole:
            if key == "#state":
                return QBrush(qcolor(STATUS_COLORS["dirty" if state.dirty else state.status]))
            if key in ("#id", "#enum"):
                return QBrush(qcolor("muted"))
        if role == Qt.FontRole and state.dirty and key == "#name":
            font = QFont()
            font.setItalic(True)
            return font
        if role == Qt.ToolTipRole and key == "#name":
            tip = f"{self._cell(rid, '#name')}\n{self._cell(rid, '#enum')}"
            if self.has_desc:
                desc = self.session.description(self.table, rid)
                if desc:
                    tip += "\n\n" + (desc if len(desc) <= 700 else desc[:700] + "…")
            return tip
        return None


class RecordFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.terms: list[str] = []
        self.status = "all"
        self.search_desc = True
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(False)

    def set_text(self, text: str) -> None:
        self.terms = [t for t in text.lower().split() if t]
        self.invalidateFilter()

    def set_search_desc(self, on: bool) -> None:
        self.search_desc = on
        if self.terms:
            self.invalidateFilter()

    def set_status(self, status: str) -> None:
        self.status = status
        self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent) -> bool:
        model: RecordListModel = self.sourceModel()
        rid = model.ids[row]
        if self.status != "all":
            state = model.session.state(model.table, rid)
            if state is None:
                return False
            if self.status == "mod" and not (state.status != "vanilla" or state.dirty):
                return False
            if self.status == "unsaved" and not state.dirty:
                return False
            if self.status == "new" and state.status != "new":
                return False
        if not self.terms:
            return True
        hay = " ".join(model._cell(rid, key) for key, _ in model.columns if key != "#state").lower()
        if self.search_desc and model.has_desc:
            hay += " " + model.session.description(model.table, rid).lower()
        return all(term in hay for term in self.terms)
