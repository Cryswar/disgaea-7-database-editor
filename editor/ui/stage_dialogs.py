# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialogs for the stage editor: pick a character, copy a stage as a new one."""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QRadioButton,
    QVBoxLayout,
)

from ..env import LANGUAGES
from ..stages import PB, PC, STAGE, group_members
from .widgets import NumberEdit, RefPicker


class CharacterPickDialog(QDialog):
    def __init__(self, session, refs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add enemy")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        hint = QLabel("Pick the character / class. The new unit copies the loadout of a vanilla enemy of the same "
                      "character when there is one (level, AI, equipment), otherwise starts at level 1.")
        hint.setWordWrap(True)
        hint.setObjectName("Hint")
        layout.addWidget(hint)
        self.picker = RefPicker(refs, "character")
        self.picker.set_value(0)
        layout.addWidget(self.picker)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.session = session

    def value(self) -> int:
        return self.picker._value

    def _ok(self) -> None:
        self.picker.commit()
        if self.session.get("character", self.value()) is not None:
            self.accept()


class NewStageDialog(QDialog):
    def __init__(self, session, refs, index, template_id: int, parent=None):
        super().__init__(parent)
        self.session, self.index, self.template_id = session, index, template_id
        template = session.get(STAGE, template_id)
        self.template = template
        self.setWindowTitle("New stage")
        self.setMinimumWidth(620)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        source = QLabel(f"Copy of <b>{session.ref_text(STAGE, template_id)}</b>")
        layout.addWidget(source)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        self.id_edit = NumberEdit("int", "i32", width=140)
        self.id_edit.set_value(session.suggest_id(STAGE, 9000000))
        self.id_edit.textEdited.connect(lambda _t: QTimer.singleShot(0, self._check))
        self.id_state = QLabel("")
        self.id_state.setObjectName("Hint")
        id_row = QHBoxLayout()
        id_row.addWidget(self.id_edit)
        id_row.addWidget(self.id_state, 1)
        form.addRow("Stage ID", id_row)
        self.enum_edit = QLineEdit(f"STAGE_ID_MOD_{self.id_edit.value()}")
        form.addRow("Enum name", self.enum_edit)
        name = session.cml(template.get("name") or {})
        self.name_edit = QLineEdit(f"{name} (copy)" if name else "New stage")
        form.addRow("Name (all languages)", self.name_edit)
        self.map_picker = RefPicker(refs, "map")
        self.map_picker.set_value(template.get("mapID", 0))
        form.addRow("Map", self.map_picker)
        layout.addLayout(form)

        layout.addWidget(QLabel("<b>Enemies</b>"))
        self.enemy_group = QButtonGroup(self)
        self.share = QRadioButton("Share the template's enemy rows (copied automatically the first time you edit one)")
        self.deep = QRadioButton("Copy every enemy row now (fully independent stage)")
        self.empty = QRadioButton("Start with no enemies")
        for i, button in enumerate((self.share, self.deep, self.empty)):
            self.enemy_group.addButton(button, i)
            layout.addWidget(button)
        self.share.setChecked(True)

        layout.addWidget(QLabel("<b>Where it appears</b>"))
        self.where = QComboBox()
        dungeons = index.dungeons_of(template_id)
        self.where.addItem("Nowhere yet (reach it through your own scripts / mods)", ("none", 0))
        for did in dungeons:
            self.where.addItem(f"Add to the template's dungeon {did} (as an extra stage)", ("dungeon", did))
        self.where.addItem("New dungeon entry in this area →", ("new_dungeon", 0))
        layout.addWidget(self.where)
        area_row = QHBoxLayout()
        area_row.addWidget(QLabel("Area"))
        self.area_picker = RefPicker(refs, "area")
        self.area_picker.set_value(template.get("areaID", 0))
        area_row.addWidget(self.area_picker, 1)
        layout.addLayout(area_row)
        self.where.currentIndexChanged.connect(lambda _i: self.area_picker.setEnabled(self.where.currentData()[0] == "new_dungeon"))
        self.area_picker.setEnabled(False)
        if dungeons:
            self.where.setCurrentIndex(1)

        layout.addWidget(QLabel("<b>Story hooks</b> (off = the copy can't advance or replay the story)"))
        self.keep_events = QCheckBox("Keep the opening / clear / lose cutscenes")
        self.keep_clear_flags = QCheckBox("Keep the flags set on clear (story progress)")
        self.keep_unlock = QCheckBox("Keep the unlock requirement flags")
        self.keep_unlock.setChecked(True)
        for box in (self.keep_events, self.keep_clear_flags, self.keep_unlock):
            layout.addWidget(box)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Create")
        buttons.accepted.connect(self._ok)
        buttons.rejected.connect(self.reject)
        self.ok_button = buttons.button(QDialogButtonBox.Ok)
        layout.addWidget(buttons)
        self._check()

    def _check(self) -> bool:
        rid = self.id_edit.value()
        conflict = self.session.id_conflict(STAGE, rid) if isinstance(rid, int) else "not a number"
        self.id_state.setText(f"⚠ {conflict}" if conflict else "free")
        self.ok_button.setEnabled(not conflict)
        if self.enum_edit.text().startswith("STAGE_ID_MOD_"):
            self.enum_edit.setText(f"STAGE_ID_MOD_{rid}")
        return not conflict

    def _ok(self) -> None:
        self.id_edit.commit()
        self.map_picker.commit()
        self.area_picker.commit()
        if self._check():
            self.accept()

    # -- creating ----------------------------------------------------------------------------
    def create(self, editor) -> int:
        session = self.session
        sid = self.id_edit.value()
        record = copy.deepcopy(self.template)
        record["name"] = {lang: self.name_edit.text() for lang in LANGUAGES}
        record["mapID"] = self.map_picker._value
        record["refID"] = -1
        if not self.keep_events.isChecked():
            record["startDemoNo"] = record["endEventNo"] = record["loseEventNo"] = 0
        if not self.keep_clear_flags.isChecked():
            record["clearOnFlag"], record["clearOffFlag"] = [], []
        if not self.keep_unlock.isChecked():
            record["condOnFlag"], record["condOffFlag"] = [], []
        mode = self.enemy_group.checkedId()
        if mode == 2:
            record["placementBattleID"] = 0
            record["placementEnemyBasePanelID"] = [0]
        where, target = self.where.currentData()
        with editor._macro(f"New stage {sid}"):
            session.create_record(STAGE, sid, record, self.enum_edit.text().strip() or f"STAGE_ID_MOD_{sid}")
            if mode == 1:
                self._deep_copy(editor, sid)
            if where == "dungeon":
                self._append_to_dungeon(target, sid)
            elif where == "new_dungeon":
                self._new_dungeon(editor, sid)
        return sid

    def _deep_copy(self, editor, sid: int) -> None:
        session = self.session
        stage = session.get(STAGE, sid)
        unit_map: dict[int, int] = {}
        pc_map: dict[int, int] = {}

        def copy_group(gid: int) -> int:
            if not gid or session.get(PB, gid) is None:
                return gid
            new_gid = editor.clone(PB, gid)
            members = []
            for uid in group_members(session, new_gid):
                if uid not in unit_map and session.get(PB, uid) is not None:
                    new_uid = editor.clone(PB, uid)
                    pc_id = session.get(PB, new_uid).get("characterId", 0)
                    if pc_id and session.get(PC, pc_id) is not None:
                        if pc_id not in pc_map:
                            pc_map[pc_id] = editor.clone(PC, pc_id)
                        session.set_value(PB, new_uid, ("characterId",), pc_map[pc_id])
                    unit_map[uid] = new_uid
                members.append(unit_map.get(uid, uid))
            session.set_value(PB, new_gid, ("groupList",), members or [0])
            return new_gid

        session.set_value(STAGE, sid, ("placementBattleID",), copy_group(stage.get("placementBattleID", 0)))
        bases = [copy_group(g) for g in stage.get("placementEnemyBasePanelID") or []]
        session.set_value(STAGE, sid, ("placementEnemyBasePanelID",), bases or [0])

    def _append_to_dungeon(self, did: int, sid: int) -> None:
        session = self.session
        dungeon = session.get("dungeon", did)
        entries = copy.deepcopy(dungeon.get("stage") or [])
        template = next((e for e in entries if e.get("ID") == self.template_id), entries[-1] if entries else None)
        entry = copy.deepcopy(template) if template else {"ID": sid, "clearCount": -1, "isFirstTimeConfiguration": 0, "condOnFlag": [], "condOffFlag": []}
        entry["ID"] = sid
        entries.append(entry)
        session.set_value("dungeon", did, ("stage",), entries, "Add stage to dungeon")

    def _new_dungeon(self, editor, sid: int) -> None:
        session = self.session
        dids = self.index.dungeons_of(self.template_id)
        if dids:
            record = copy.deepcopy(session.get("dungeon", dids[0]))
        else:
            record = session.schema.default_record("dungeon")
        record["areaID"] = self.area_picker._value
        record["name"] = self.name_edit.text()
        record["stage"] = [{"ID": sid, "clearCount": 0, "isFirstTimeConfiguration": 1, "condOnFlag": [], "condOffFlag": []}]
        did = session.suggest_id("dungeon", 9000000)
        session.create_record("dungeon", did, record, f"DUNGEON_ID_MOD_{did}")
