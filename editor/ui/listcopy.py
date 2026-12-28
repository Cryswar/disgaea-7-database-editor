# SPDX-License-Identifier: GPL-3.0-or-later
"""Copying a list of entries (learned skills, evilities, effects…) between records.

`ListCopier` adds Copy / Paste / Copy to… to a list in a form. The clipboard holds
plain JSON, so a list also survives switching tables, mods or editor windows.
"""

from __future__ import annotations

import copy
import json
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..modstore import records_equal
from ..schema import get_path

CLIP_KEY = "d7_database_editor_list"
FAMILY, OTHER = 0, 1


class ListKind:
    """What a list holds: its entry layout plus what each number in it points at."""

    def __init__(self, session, table: str, path: tuple, item):
        self.session, self.item = session, item
        self.refs = {}
        for f in session.schema.structs[item.ref]:
            ref = session.knowledge.field_spec(table, (*path, 0, f.name), item.ref).get("ref")
            if ref and f.type.kind == "int":
                self.refs[f.name] = ref
        fields = [[f.name, f.type.describe(), self.refs.get(f.name)] for f in session.schema.structs[item.ref]]
        self.signature = json.dumps(fields)
        self.blank = session.schema.default(item)

    def is_blank(self, entry) -> bool:
        return records_equal(entry, self.blank)

    def same(self, a, b) -> bool:
        """Entries that point at one record (a skill) are the same whatever their level."""
        if len(self.refs) == 1 and all(t.type.is_scalar for t in self.session.schema.structs[self.item.ref]):
            name = next(iter(self.refs))
            return a[name] == b[name]
        return records_equal(a, b)

    def merged(self, own: list, new: list) -> list:
        """`own` plus the entries of `new` it lacks; empty placeholder entries are dropped."""
        out = [e for e in own if not self.is_blank(e)]
        for entry in new:
            if not self.is_blank(entry) and not any(self.same(entry, e) for e in out):
                out.append(entry)
        return copy.deepcopy(out or own)

    def text(self, entry) -> str:
        parts = []
        for f in self.session.schema.structs[self.item.ref]:
            value = entry.get(f.name)
            if f.name in self.refs:
                parts.append(self.session.ref_text(self.refs[f.name], value) or str(value) if value else "none")
            elif f.type.is_scalar:
                parts.append(f"Lv {value}" if f.name == "learnLv" else f"{f.name} {value}")
        return ", ".join(parts)


def to_clipboard(kind: ListKind, entries: list) -> None:
    QGuiApplication.clipboard().setText(json.dumps({CLIP_KEY: kind.signature, "entries": entries}, ensure_ascii=False))


def from_clipboard(kind: ListKind) -> list | None:
    """The copied entries, or None when the clipboard holds something else."""
    text = QGuiApplication.clipboard().text()
    if CLIP_KEY not in text:
        return None
    try:
        data = json.loads(text)
        entries = data["entries"]
        if data[CLIP_KEY] != kind.signature or not isinstance(entries, list):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    names = {f.name for f in kind.session.schema.structs[kind.item.ref]}
    return entries if all(isinstance(e, dict) and set(e) == names for e in entries) else None


def _stem(session, table: str, rid: int) -> str:
    found = re.fullmatch(r"(.*\D)\d+", session.enum_name(table, rid) or "")
    return found.group(1) if found else ""


def family(session, table: str, rid: int) -> tuple[list[int], list[int]]:
    """(numbered variants of this record, other records of the same class)."""
    field = session.knowledge.table(table).get("family")
    group = (session.get(table, rid) or {}).get(field) if field else None
    stem = _stem(session, table, rid)
    variants, related = [], []
    for other in session.ids(table):
        if other == rid:
            continue
        same_group = bool(group) and session.get(table, other).get(field) == group
        if stem and _stem(session, table, other) == stem and (same_group or not field):
            variants.append(other)
        elif same_group:
            related.append(other)
    return variants, related


class CopyToDialog(QDialog):
    def __init__(self, session, table: str, rid: int, path: tuple, label: str, kind: ListKind, parent=None):
        super().__init__(parent)
        self.session, self.table, self.path, self.kind = session, table, path, kind
        self.entries = copy.deepcopy(list(get_path(session.get(table, rid), path)))
        self.setWindowTitle(f"Copy {label} of {session.ref_text(table, rid)}")
        self.setMinimumSize(900, 560)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.replace = QRadioButton("Replace the whole list")
        self.replace.setChecked(True)
        self.add = QRadioButton("Only add what is missing (entries they already have stay as they are)")
        self.modes = QButtonGroup(self)
        row = QHBoxLayout()
        for button in (self.replace, self.add):
            self.modes.addButton(button)
            row.addWidget(button)
        row.addStretch(1)
        layout.addLayout(row)
        split = QSplitter(Qt.Horizontal)
        layout.addWidget(split, 1)
        self.list = QListWidget()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Find other records by name or ID…")
        self.search.setClearButtonEnabled(True)
        left = QWidget()
        box = QVBoxLayout(left)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(self.search)
        box.addWidget(self.list, 1)
        split.addWidget(left)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        split.addWidget(self.preview)
        split.setSizes([400, 500])
        variants, related = family(session, table, rid)
        listed = {rid, *variants, *related}
        for ids, group, checked in (
            # Only a class says the variants belong together; numbered evilities are different evilities.
            (variants, FAMILY, bool(session.knowledge.table(table).get("family"))),
            (related, FAMILY, False),
            ([i for i in session.ids(table) if i not in listed], OTHER, False),
        ):
            for other in ids:
                item = QListWidgetItem(self._name(other))
                item.setData(Qt.UserRole, other)
                item.setData(Qt.UserRole + 1, group)
                item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
                self.list.addItem(item)
        note = QLabel("One undo step. Nothing is written until Save all.")
        note.setObjectName("Hint")
        layout.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok_button = buttons.button(QDialogButtonBox.Ok)
        self.ok_button.setProperty("kind", "primary")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.search.textChanged.connect(self._filter)
        self.list.itemChanged.connect(lambda _i: self._update())
        self.replace.toggled.connect(lambda _on: self._update())
        self._filter()
        self._update()

    def _name(self, rid: int) -> str:
        enum = self.session.enum_name(self.table, rid)
        return self.session.ref_text(self.table, rid) + (f"  ({enum})" if enum else "")

    def _filter(self) -> None:
        """Without a search only related records show (all of them if there are none); ticked ones always do."""
        words = self.search.text().lower().split()
        items = [self.list.item(i) for i in range(self.list.count())]
        any_family = any(i.data(Qt.UserRole + 1) == FAMILY for i in items)
        for item in items:
            if words:
                show = all(w in item.text().lower() for w in words)
            else:
                show = not any_family or item.data(Qt.UserRole + 1) == FAMILY
            item.setHidden(not show and item.checkState() != Qt.Checked)

    def changes(self) -> list[tuple[int, list, list]]:
        """(record, its list now, its list afterwards) for every ticked record."""
        out = []
        for index in range(self.list.count()):
            item = self.list.item(index)
            if item.checkState() == Qt.Checked:
                rid = item.data(Qt.UserRole)
                own = list(get_path(self.session.get(self.table, rid), self.path))
                new = self.entries if self.replace.isChecked() else self.kind.merged(own, self.entries)
                out.append((rid, own, copy.deepcopy(new)))
        return out

    def _update(self) -> None:
        lines, count = [], 0
        for rid, own, new in self.changes():
            lines.append(self._name(rid))
            if records_equal(own, new):
                lines += ["    already the same", ""]
                continue
            count += 1
            rest = list(own)
            added = []
            for entry in new:
                match = next((e for e in rest if records_equal(e, entry)), None)
                if match is None:
                    added.append(entry)
                else:
                    rest.remove(match)
            lines += [f"    −  {self.kind.text(e)}" for e in rest if not self.kind.is_blank(e)]
            lines += [f"    +  {self.kind.text(e)}" for e in added if not self.kind.is_blank(e)]
            if not (rest or added):
                lines.append("    same entries, new order")
            lines.append("")
        self.preview.setPlainText("\n".join(lines) or "Tick the records to copy to.")
        self.ok_button.setText(f"Copy to {count} record{'' if count == 1 else 's'}")
        self.ok_button.setEnabled(count > 0)

    def apply(self, label: str) -> int:
        changes = [(rid, new) for rid, own, new in self.changes() if not records_equal(own, new)]
        self.session.undo.beginMacro(f"Copy {label} to {len(changes)} {self.table} records")
        try:
            for rid, new in changes:
                self.session.set_value(self.table, rid, self.path, new)
        finally:
            self.session.undo.endMacro()
        return len(changes)


class ListCopier:
    """The buttons, for one StructListBinding."""

    def __init__(self, binding, layout):
        self.binding = binding
        ctx = binding.ctx
        self.kind = ListKind(ctx.session, ctx.table, binding.path, binding.t.item)
        self.copy_button = self._button("Copy", "Copy this list, to paste it into another record", self.copy)
        self.paste_button = self._button("Paste", "Paste a copied list here", None)
        menu = QMenu(self.paste_button)
        self.paste_replace = menu.addAction("Replace this list", lambda: self.paste(False))
        self.paste_add = menu.addAction("Add what is missing", lambda: self.paste(True))
        menu.aboutToShow.connect(self._check)
        self.paste_button.setMenu(menu)
        layout.addWidget(self.copy_button)
        layout.addWidget(self.paste_button)
        self.copy_to_button = None
        if len(binding.path) == 1:  # lists inside another list have no fixed place in other records
            self.copy_to_button = self._button("Copy to…", "Copy this list to other records at once, such as every variant of a class", self.copy_to)
            layout.addWidget(self.copy_to_button)

    def _button(self, text, tip, slot) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("kind", "flat")
        button.setToolTip(tip)
        if slot:
            button.clicked.connect(lambda _=False: slot())
        return button

    def copy(self) -> None:
        self.binding.commit_pending()
        to_clipboard(self.kind, self.binding._list())

    def _check(self) -> None:
        entries = from_clipboard(self.kind)
        for action, text in ((self.paste_replace, "Replace this list"), (self.paste_add, "Add what is missing")):
            action.setEnabled(entries is not None)
            action.setText(f"{text} ({len(entries)} copied)" if entries is not None else f"{text} (no matching list copied)")

    def paste(self, add: bool) -> None:
        self.binding.commit_pending()
        entries = from_clipboard(self.kind)
        if entries is None:
            return
        new = self.kind.merged(self.binding._list(), entries) if add else entries
        self.binding.ctx.commit(self.binding.path, new, f"Paste {self.binding.label}")

    def copy_to(self) -> None:
        self.binding.commit_pending()
        ctx = self.binding.ctx
        if ctx.rid is None:
            return
        dialog = CopyToDialog(ctx.session, ctx.table, ctx.rid, self.binding.path, self.binding.label, self.kind, self.binding.widget.window())
        if dialog.exec():
            dialog.apply(self.binding.label)
        dialog.deleteLater()
