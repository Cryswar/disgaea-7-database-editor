# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs: new record, go-to-anything, unsaved-changes prompt."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QRadioButton,
    QVBoxLayout,
)

from ..session import EVILITY_ID_LIMIT
from .widgets import NumberEdit


class NewRecordDialog(QDialog):
    def __init__(self, session, table: str, template_rid: int | None, parent=None):
        super().__init__(parent)
        self.session, self.table = session, table
        self.setWindowTitle(f"New {session.knowledge.title(table)} record")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.id_edit = NumberEdit("int", "i32", width=140)
        suggestion = session.suggest_id(table)
        self.id_edit.set_value(suggestion)
        self.id_edit.textEdited.connect(lambda _t: QTimer.singleShot(0, self._check))
        self.id_edit.committed.connect(lambda _v: self._check())
        id_row = QHBoxLayout()
        id_row.addWidget(self.id_edit)
        self.id_state = QLabel("")
        self.id_state.setObjectName("Hint")
        id_row.addWidget(self.id_state, 1)
        form.addRow("ID", id_row)
        self.enum_field = session.schema.enum_field(table)
        self.enum_edit = QLineEdit()
        if self.enum_field:
            base = session.enum_name(table, template_rid) if template_rid is not None else ""
            self.enum_edit.setText(f"{base}_COPY" if base else f"{table.upper()}_NEW_{suggestion}")
            form.addRow("Enum name", self.enum_edit)
        layout.addLayout(form)
        self.group = QButtonGroup(self)
        self.copy_radio = QRadioButton(
            f"Copy of {session.ref_text(table, template_rid)}" if template_rid is not None else "Copy of selected record"
        )
        self.blank_radio = QRadioButton("Blank record (all zero / empty)")
        self.group.addButton(self.copy_radio)
        self.group.addButton(self.blank_radio)
        self.copy_radio.setEnabled(template_rid is not None)
        (self.copy_radio if template_rid is not None else self.blank_radio).setChecked(True)
        layout.addWidget(self.copy_radio)
        layout.addWidget(self.blank_radio)
        note = QLabel("New records are saved as full .json files in the mod. "
                      "IDs used by vanilla or this mod are not allowed; IDs used by other installed mods give a warning.")
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Create")
        self.buttons.button(QDialogButtonBox.Ok).setProperty("kind", "primary")
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.template_rid = template_rid
        self._check()

    def _rid(self):
        return self.id_edit._parse(self.id_edit.text())

    def _check(self) -> bool:
        rid = self._rid()
        ok_button = self.buttons.button(QDialogButtonBox.Ok)
        if rid is None:
            self.id_state.setText("Enter a whole number")
            ok_button.setEnabled(False)
            return False
        conflict = self.session.id_conflict(self.table, rid)
        if conflict and not conflict.startswith("used by mod"):
            self.id_state.setText(f"✕ {conflict}")
            ok_button.setEnabled(False)
            return False
        note = f"⚠ {conflict}" if conflict else "✓ free"
        if self.table == "evility" and rid >= EVILITY_ID_LIMIT:
            note += " — ⚠ too high: can't be used as a learnable or unique evility"
        self.id_state.setText(note)
        ok_button.setEnabled(True)
        return True

    def _accept(self) -> None:
        if self._check():
            self.accept()

    def result_values(self):
        template = None
        if self.copy_radio.isChecked() and self.template_rid is not None:
            template = self.session.get(self.table, self.template_rid)
        enum = self.enum_edit.text().strip() if self.enum_field else None
        return self._rid(), enum, template


class GoToDialog(QDialog):
    """Search every table by ID, name or enum name."""

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.setWindowTitle("Go to record")
        self.setMinimumSize(720, 480)
        layout = QVBoxLayout(self)
        self.edit = QLineEdit()
        self.edit.setObjectName("SearchBox")
        self.edit.setPlaceholderText("Search all tables — e.g. 'hard effort', 'EVILITY_ID_', 'character 1012'")
        layout.addWidget(self.edit)
        self.results = QListWidget()
        layout.addWidget(self.results, 1)
        self.hint = QLabel("")
        self.hint.setObjectName("Faint")
        layout.addWidget(self.hint)
        self._index: list[tuple[str, int, str]] | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self._search)
        self.edit.textChanged.connect(self._timer.start)
        self.edit.returnPressed.connect(self._pick_first)
        self.results.itemActivated.connect(self._pick)
        self.choice = None

    def _build(self) -> None:
        index = []
        session = self.session
        for table in session.schema.tables:
            title = session.knowledge.title(table).lower()
            for rid in session.ids(table):
                text = f"{table} {title} {rid} {session.label(table, rid)} {session.enum_name(table, rid)}".lower()
                index.append((table, rid, text))
        self._index = index

    def _search(self) -> None:
        if self._index is None:
            self._build()
        terms = self.edit.text().lower().split()
        self.results.clear()
        if not terms:
            return
        hits = [(t, r) for t, r, text in self._index if all(term in text for term in terms)]
        for table, rid in hits[:300]:
            item = QListWidgetItem(f"{self.session.knowledge.title(table)}   ›   {self.session.ref_text(table, rid)}")
            item.setData(Qt.UserRole, (table, rid))
            self.results.addItem(item)
        self.hint.setText(f"{len(hits)} match(es)" + (" — showing 300" if len(hits) > 300 else ""))
        if self.results.count():
            self.results.setCurrentRow(0)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Down, Qt.Key_Up) and self.edit.hasFocus():
            row = self.results.currentRow() + (1 if event.key() == Qt.Key_Down else -1)
            if 0 <= row < self.results.count():
                self.results.setCurrentRow(row)
            return
        super().keyPressEvent(event)

    def _pick_first(self) -> None:
        item = self.results.currentItem()
        if item:
            self._pick(item)

    def _pick(self, item) -> None:
        self.choice = item.data(Qt.UserRole)
        self.accept()


# check_mod messages Session.repair() can fix
REPAIRABLE = ("missing field", "invalid length", "needs exactly", "invalid type: floating point")


class CheckModDialog(QDialog):
    """Results of Session.check_mod(); double-click a row to open the record."""

    def __init__(self, session, problems, parent=None):
        from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

        super().__init__(parent)
        self.setWindowTitle(f"Check {session.mod.name}")
        self.resize(980, 560)
        layout = QVBoxLayout(self)
        errors = sum(1 for p in problems if p[0] == "error")
        notes = sum(1 for p in problems if p[0] == "info")
        if problems:
            text = (f"{errors} error(s), {len(problems) - errors - notes} warning(s), {notes} note(s). Errors are files or "
                    "records the modloader refuses to load (it skips them and logs an error); notes are just information.")
        else:
            text = "No problems found: every override parses with the modloader's structs."
        head = QLabel(text)
        head.setWordWrap(True)
        layout.addWidget(head)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["", "Table", "Record", "Problem"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 80)
        self.tree.setColumnWidth(1, 120)
        self.tree.setColumnWidth(2, 260)
        for severity, table, rid, message in problems:
            if rid is not None and session.state(table, rid) is not None:
                label = session.ref_text(table, rid)
            else:
                label = "" if rid is None else str(rid)
            item = QTreeWidgetItem([{"error": "error", "info": "note"}.get(severity, "warning"), table, label, message])
            item.setToolTip(3, message)
            item.setData(0, Qt.UserRole, (table, rid))
            self.tree.addTopLevelItem(item)
        self.tree.itemDoubleClicked.connect(self._open)
        layout.addWidget(self.tree, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        self.session = session
        self.repairable = sorted({(t, r) for sev, t, r, m in problems
                                  if sev == "error" and r is not None and any(k in m for k in REPAIRABLE)})
        if self.repairable:
            fix = buttons.addButton(f"Repair {len(self.repairable)} record(s)", QDialogButtonBox.ActionRole)
            fix.setToolTip("Add missing fields, pad or upgrade fixed lists (e.g. voice tables and icon draw info "
                           "made longer by the Complete update), turn 0.0 into 0 in whole-number fields. "
                           "Undoable; nothing is written until Save all.")
            fix.clicked.connect(self._repair_all)
        layout.addWidget(buttons)
        self.choice = None

    def _repair_all(self) -> None:
        done = sum(1 for table, rid in self.repairable if self.session.repair(table, rid))
        QMessageBox.information(self, "Repair", f"Repaired {done} of {len(self.repairable)} record(s). "
                                "Review them if you like, then Save all (Ctrl+S) to write them. Run the check again afterwards.")
        self.reject()

    def _open(self, item, _col) -> None:
        table, rid = item.data(0, Qt.UserRole)
        if rid is not None:
            self.choice = (table, rid)
            self.accept()
