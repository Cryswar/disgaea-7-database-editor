# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs: new record, go-to-anything, unsaved-changes prompt."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QRadioButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from .. import reid
from ..schema import path_text
from ..scripts import SCRIPT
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
        suggestion = session.suggest_id(table, template_rid)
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
            if not base:
                name = f"{table.upper()}_NEW_{suggestion}"
            else:
                name = session.suggest_enum_name(table, base)
            self.enum_edit.setText(name)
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


class ChangeIdDialog(QDialog):
    """Pick a new ID for a mod-only record (or its numbered group) and see everything that will change."""

    def __init__(self, session, table: str, rid: int, parent=None):
        super().__init__(parent)
        self.session, self.table, self.rid = session, table, rid
        self.plan: reid.ReidPlan | None = None
        self.setWindowTitle(f"Change ID of {session.ref_text(table, rid)}")
        self.setMinimumSize(620, 440)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        row = QHBoxLayout()
        row.addWidget(QLabel(f"{rid}  →  "))
        self.id_edit = NumberEdit("int", "i32", width=140)
        self.id_edit.set_value(rid)
        self.id_edit.textEdited.connect(lambda _t: self._timer.start())
        self.id_edit.committed.connect(lambda _v: self._update())
        row.addWidget(self.id_edit)
        self.id_state = QLabel("")
        self.id_state.setObjectName("Hint")
        self.id_state.setWordWrap(True)
        row.addWidget(self.id_state, 1)
        layout.addLayout(row)
        self.group_ids = reid.numbered_group(session, table, rid)
        self.group_check = QCheckBox("")
        self.group_check.setVisible(len(self.group_ids) > 1)
        self.group_check.toggled.connect(lambda _on: self._update())
        layout.addWidget(self.group_check)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        text = "Saved right away; the old files are copied to the editor's backups folder. This can't be undone with Ctrl+Z, but you can change the ID back."
        if table == "evility":
            text += " Existing game saves keep the old number: characters that already learned or equipped this evility will need it again."
        else:
            text += " Existing game saves keep the old number, and files named after the ID (models, voices, scripts) are not renamed."
        note = QLabel(text)
        note.setObjectName("Hint")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_button = self.buttons.button(QDialogButtonBox.Ok)
        self.ok_button.setText("Change ID")
        self.ok_button.setProperty("kind", "primary")
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._update)
        self._update()
        self.id_edit.selectAll()

    def moves(self) -> dict[int, int] | None:
        new = self.id_edit._parse(self.id_edit.text())
        if new is None:
            return None
        ids = self.group_ids if self.group_check.isChecked() else [self.rid]
        return {old: old + new - self.rid for old in ids}

    def _update(self) -> None:
        self._timer.stop()
        moves = self.moves()
        first, last = self.group_ids[0], self.group_ids[-1]
        shift = (self.id_edit._parse(self.id_edit.text()) or self.rid) - self.rid
        self.group_check.setText(f"Move the whole numbered group: {first}–{last}  →  {first + shift}–{last + shift}")
        self.plan = None
        self.ok_button.setEnabled(False)
        self.details.clear()
        if moves is None:
            self.id_state.setText("Enter a whole number")
            return
        if all(old == new for old, new in moves.items()):
            self.id_state.setText("Enter the new ID")
            return
        plan = reid.plan(self.session, self.table, moves)
        if not plan.ok:
            self.id_state.setText("✕ can't use this ID")
            self.details.setPlainText("\n".join(plan.errors))
            return
        self.plan = plan
        self.ok_button.setEnabled(True)
        state = "⚠ " + "; ".join(plan.warnings) if plan.warnings else "✓ free"
        if self.table == "evility" and max(moves.values()) >= EVILITY_ID_LIMIT:
            state += " — ⚠ too high: can't be used as a learnable or unique evility"
        self.id_state.setText(state)
        self.details.setPlainText(self._describe(plan))

    def _describe(self, plan) -> str:
        session = self.session
        lines = ["New IDs:"]
        lines += [f"  {old}  →  {new}   {session.label(self.table, old)}" for old, new in plan.moves.items()]
        lines += ["", f"References in this mod that will be updated: {len(plan.refs)}"]
        lines += [f"  {session.ref_text(t, r) or r}  ({t}), {path_text(p)}: {int(a)}  →  {int(b)}" for t, r, p, a, b in plan.refs]
        if plan.same_number:
            lines += ["", "Same number in fields the editor doesn't know to be a reference (not changed, check if one matters):"]
            lines += [f"  {t} #{r}, {path_text(p)}: {n}" for t, r, p, n in plan.same_number[:100]]
        if plan.mentions:
            lines += ["", "Other files that contain the number (not changed):"]
            lines += [f"  {name}: {n}" for name, n in plan.mentions]
        return "\n".join(lines)

    def _accept(self) -> None:
        self._update()
        if self.plan is None:
            return
        try:
            reid.apply(self.session, self.plan)
        except OSError as error:
            QMessageBox.warning(self, "ID not changed", f"A file could not be written, so everything was put back:\n\n{error}")
            return
        self.accept()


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
            if table == SCRIPT:
                label = str(rid)
            elif rid is not None and session.state(table, rid) is not None:
                label = session.ref_text(table, rid)
            else:
                label = "" if rid is None else str(rid)
            item = QTreeWidgetItem([{"error": "error", "info": "note"}.get(severity, "warning"), table.lstrip("#"), label, message])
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


class PickRecordDialog(QDialog):
    """A filterable table of examples; one row can be picked."""

    def __init__(self, title: str, headers: list[str], rows: list[tuple], accept_text: str, parent=None, extra=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(980, 520)
        layout = QVBoxLayout(self)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(headers)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        for index, texts in enumerate(rows):
            item = QTreeWidgetItem(list(texts))
            item.setData(0, Qt.UserRole, index)
            for column, text in enumerate(texts):
                item.setToolTip(column, text)
            self.tree.addTopLevelItem(item)
        self.tree.setColumnWidth(0, 290)
        self.tree.setColumnWidth(1, 380)
        self.tree.itemDoubleClicked.connect(lambda *_: self.accept())
        self.tree.currentItemChanged.connect(self._current_changed)
        layout.addWidget(self.tree, 1)
        if extra is not None:
            layout.addWidget(extra)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.use = buttons.addButton(accept_text, QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self._current_changed()

    def _current_changed(self, *_args) -> None:
        item = self.tree.currentItem()
        self.use.setEnabled(item is not None and not item.isHidden())

    def _filter(self, text: str) -> None:
        words = text.lower().split()
        first = None
        for row in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(row)
            content = " ".join(item.text(c) for c in range(self.tree.columnCount())).lower()
            item.setHidden(not all(w in content for w in words))
            if first is None and not item.isHidden():
                first = item
        if self.tree.currentItem() is None or self.tree.currentItem().isHidden():
            self.tree.setCurrentItem(first)
        self._current_changed()

    def picked_row(self) -> int | None:
        """Index into the given rows."""
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None
