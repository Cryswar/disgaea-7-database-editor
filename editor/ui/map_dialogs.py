# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs for the Maps workspace: new map, pick a stage."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QSpinBox,
    QVBoxLayout,
)

from ..mapdoc import MAX_SIDE

DEFAULT_TEMPLATE = 4010301  # MAP_ITEM_WORLD_BOSS_1: item_boss.ced, two materials, no props
NEW_MAP_FOLDER = "data/map/extra_map"  # an existing game folder; loose files there are proven to load


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").upper() or "MAP"


class NewMapDialog(QDialog):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.setWindowTitle("New map")
        self.setMinimumWidth(560)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit("my_map")
        self.name.textChanged.connect(self._update)
        form.addRow("Name", self.name)
        self.template = QComboBox()
        self.template.setEditable(True)
        self.template.setInsertPolicy(QComboBox.NoInsert)
        seen = set()
        for rid in session.ids("map"):
            state = session.state("map", rid)
            row = session.get("map", rid) or {}
            path = row.get("mapFileName", "")
            if state is None or state.vanilla is None or not path.lower().endswith(".ced") or path.lower() in seen:
                continue
            seen.add(path.lower())
            self.template.addItem(f"{rid} · {row.get('enumName', '')} · {path}", rid)
        self.template.setCurrentIndex(max(0, self.template.findData(DEFAULT_TEMPLATE)))
        self.template.setToolTip("The new map keeps this map's lighting, post effects and texture set.")
        form.addRow("Style template", self.template)
        self.copy_all = QCheckBox("Copy the template's terrain and props too (edit a copy of the map)")
        self.copy_all.toggled.connect(self._update)
        form.addRow("", self.copy_all)
        size = QHBoxLayout()
        self.width_ = QSpinBox()
        self.depth_ = QSpinBox()
        for spin, value in ((self.width_, 20), (self.depth_, 20)):
            spin.setRange(2, MAX_SIDE)
            spin.setValue(value)
            size.addWidget(spin)
        size.insertWidget(1, QLabel("×"))
        size.addStretch(1)
        form.addRow("Size (cells)", size)
        self.height_ = QSpinBox()
        self.height_.setRange(-500, 2000)
        self.height_.setSingleStep(10)
        self.height_.setValue(10)
        self.height_.setSuffix("  (1/10 units; 10 = one step)")
        form.addRow("Floor height", self.height_)
        self.map_id = QSpinBox()
        self.map_id.setRange(1, 2_000_000_000)
        self.map_id.setValue(session.suggest_id("map", near=9_099_999))
        form.addRow("Map ID", self.map_id)
        layout.addLayout(form)
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update()

    @property
    def enum_name(self) -> str:
        return f"MAP_CUSTOM_{slug(self.name.text())}"

    @property
    def file_path(self) -> str:
        return f"{NEW_MAP_FOLDER}/custom_{slug(self.name.text()).lower()}.ced"

    def _update(self) -> None:
        copy = self.copy_all.isChecked()
        for w in (self.width_, self.depth_, self.height_):
            w.setEnabled(not copy)
        conflict = self.session.id_conflict("map", self.map_id.value())
        text = f"Map row {self.map_id.value()} {self.enum_name}, file mods/<mod>/files/{self.file_path}."
        if conflict:
            text += f"  ⚠ ID {conflict}."
        self.info.setText(text)

    def _accept(self) -> None:
        if self.session.id_conflict("map", self.map_id.value()):
            self.info.setText(f"Map ID {self.map_id.value()} is taken: {self.session.id_conflict('map', self.map_id.value())}")
            return
        self.accept()

    def values(self) -> dict:
        return {
            "id": self.map_id.value(), "enum": self.enum_name, "path": self.file_path,
            "template": self.template.currentData(), "copy": self.copy_all.isChecked(),
            "width": self.width_.value(), "depth": self.depth_.value(), "height": self.height_.value(),
        }


class StagePickerDialog(QDialog):
    """Filterable list of stages."""

    def __init__(self, session, title: str, parent=None, current: int | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 620)
        layout = QVBoxLayout(self)
        hint = QLabel("Type part of a stage name, enum or ID. Story stage 1-1 (1010101 / 1010102) is quick to reach.")
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        self.filter.textChanged.connect(self._filter)
        layout.addWidget(self.filter)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        layout.addWidget(self.list, 1)
        for sid in session.ids("stage"):
            row = session.get("stage", sid) or {}
            label = session.label("stage", sid)
            item = QListWidgetItem(f"{sid} · {label} · {row.get('enumName', '')}")
            item.setData(Qt.UserRole, sid)
            self.list.addItem(item)
            if sid == current:
                self.list.setCurrentItem(item)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.filter.setFocus()

    def _filter(self, text: str) -> None:
        text = text.lower()
        first = None
        for i in range(self.list.count()):
            item = self.list.item(i)
            hidden = bool(text) and text not in item.text().lower()
            item.setHidden(hidden)
            if not hidden and first is None:
                first = item
        if first is not None and (self.list.currentItem() is None or self.list.currentItem().isHidden()):
            self.list.setCurrentItem(first)

    def stage_id(self) -> int | None:
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item is not None and not item.isHidden() else None
