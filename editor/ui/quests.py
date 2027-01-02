# SPDX-License-Identifier: GPL-3.0-or-later
"""Quest objectives and rewards in plain words.

questType / rewardType decide what the five numbers of each questCondition /
rewardCondition entry mean (knowledge/quests.yaml, editor/quest_guide.py). The form shows
only the numbers a type uses, with a matching control for each; "Show all numbers" and
unexpected values bring back the rest.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..quest_guide import (ANY, NUMBERS, OBJECTIVE, PARTY_MODE, REWARD, TOWN_QUESTS,
                           custom_party_objective, party_modes, party_wide)
from .dialogs import PickRecordDialog
from .form import MISSING, NEW_ENTRIES, SPECIAL_BUILDERS, Binding, discard, sub
from .widgets import EnumCombo, NumberEdit, RefPicker, set_prop


def label(text: str, name: str = "Hint") -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(True)
    return widget


class NumberRow:
    """One number of an entry: its label and the control that fits its meaning."""

    def __init__(self, entry: QuestEntryBinding, index: int, spec: dict):
        ctx = entry.ctx
        self.spec = spec
        self.path = entry.path + (NUMBERS, index)
        self.name = spec.get("name") or f"Number {index + 1} (ignored by the game)"
        self.label = QLabel(self.name)
        self.label.setObjectName("FieldLabel")
        self.label.setToolTip(f"{spec.get('help', '')}\nStored as {NUMBERS}[{index}]".strip())
        options = ctx.session.quest_guide.options(spec)
        if options:
            # -1 needs no checkbox here: it is one of the choices
            self.control = EnumCombo({ANY: spec["any"], **options} if spec.get("any") else options)
            self.control.setMinimumWidth(240)
        elif spec.get("ref"):
            self.control = RefPicker(ctx.refs, spec["ref"])
            self.control.jump.connect(ctx.on_jump)
            self.control.setMinimumWidth(320)
        else:
            self.control = NumberEdit("int", "i64", width=140)
        self.control.committed.connect(lambda value: ctx.commit(self.path, value, self.name))
        self.any = None
        self.widget = QWidget()
        layout = QHBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        if spec.get("any") and not options:
            self.any = QCheckBox(spec["any"])
            self.any.clicked.connect(self._any_clicked)
            layout.addWidget(self.any)
        layout.addWidget(self.control, 1 if spec.get("ref") else 0)
        if spec.get("help"):
            layout.addWidget(label(spec["help"], "Faint"), 1)
        elif not spec.get("ref"):
            layout.addStretch(1)
        self.ctx = ctx

    def _any_clicked(self, checked: bool) -> None:
        if checked:
            self.ctx.commit(self.path, ANY, self.name)
            return
        if self.spec.get("ref"):  # nothing changes until a record is picked
            self.control.setVisible(True)
            self.control.setFocus()
        else:
            self.ctx.commit(self.path, 1, self.name)

    def load(self, value: int, vanilla) -> None:
        if self.any is not None:
            self.any.blockSignals(True)
            self.any.setChecked(value == ANY)
            self.any.blockSignals(False)
            self.control.setVisible(value != ANY)
        self.control.set_value(value)
        set_prop(self.label, "changed", vanilla is not MISSING and vanilla != value)

    def commit_pending(self) -> None:
        if hasattr(self.control, "commit") and (self.any is None or not self.any.isChecked()):
            self.control.commit()


class QuestEntryBinding(Binding):
    """One questCondition / rewardCondition entry."""

    big = True
    side = OBJECTIVE

    def __init__(self, ctx, path: tuple, struct_key: str, text: str):
        super().__init__(ctx, path, text)
        self.guide = ctx.session.quest_guide
        self.header_widget = QLabel("")
        self.header_widget.setObjectName("Summary")
        self.header_widget.setWordWrap(True)
        self.card = None
        self.widget = QWidget()
        self.layout = QVBoxLayout(self.widget)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(4)
        self.host = None
        self.rows: dict[int, NumberRow] = {}
        self.show_all = QCheckBox("Show all numbers")
        self.show_all.setToolTip("Show every number stored in the file, also those the game ignores for this type")
        self.show_all.toggled.connect(lambda _on: self.load(*self._last))
        self.layout.addWidget(self.show_all)
        self._built = None
        self._last = (MISSING, MISSING)

    def _rebuild(self, kind: int, indexes: list[int]) -> None:
        if self.host is not None:
            discard(self.host)
        self.host = QWidget()
        grid = QGridLayout(self.host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)
        specs = self.guide.args(self.side, kind)
        self.rows = {}
        for line, index in enumerate(indexes):
            row = NumberRow(self, index, specs[index] if index < len(specs) else {})
            grid.addWidget(row.label, line, 0, Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(row.widget, line, 1)
            self.rows[index] = row
        self.host.setVisible(bool(indexes))
        self.layout.insertWidget(0, self.host)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self._last = (value, vanilla)
        kind = self.ctx.current((self.side.type_field,))
        numbers = value.get(NUMBERS, [])
        indexes = self.guide.shown(self.side, kind, numbers, self.show_all.isChecked())
        if (kind, indexes) != self._built:
            self._rebuild(kind, indexes)
            self._built = (kind, indexes)
        for index, row in self.rows.items():
            row.load(numbers[index], sub(sub(vanilla, NUMBERS), index))
        self.header_widget.setText(self.guide.summary(self.side, kind, numbers))
        self.mark(value, vanilla)

    def commit_pending(self) -> None:
        for row in list(self.rows.values()):
            row.commit_pending()


class QuestRewardBinding(QuestEntryBinding):
    side = REWARD


class QuestTypeBinding(Binding):
    """questType / rewardType: what the type means, its problems, and example quests."""

    big = True
    side = OBJECTIVE

    def __init__(self, ctx, path: tuple, struct_key: str, text: str):
        super().__init__(ctx, path, text)
        self.guide = ctx.session.quest_guide
        spec = ctx.spec(path, struct_key)
        self.combo = EnumCombo(ctx.knowledge.enum(spec["enum"]))
        self.combo.setMinimumWidth(CONTROL_WIDTH)
        self.combo.committed.connect(self._pick)
        self.widget = QWidget()
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(3)
        top = QHBoxLayout()
        top.addWidget(self.combo)
        self.examples_button = QPushButton("Examples…")
        self.examples_button.setProperty("kind", "flat")
        self.examples_button.setToolTip("Quests of this type; copy the numbers of any of them")
        self.examples_button.clicked.connect(self._show_examples)
        top.addWidget(self.examples_button)
        top.addStretch(1)
        layout.addLayout(top)
        self.party = QCheckBox("Allow different party members to meet different requirements")
        self.party.setToolTip("Overlord Edition V63+. Each threshold must be reached by one character. "
                              "Stats and mastery levels are never added together.")
        self.party.clicked.connect(self._set_party)
        self.party.hide()
        layout.addWidget(self.party)
        self.help = label("")
        self.problem = label("")
        self.problem.setStyleSheet("color: #f59e0b;")
        self.used_by = label("")
        for widget in (self.help, self.problem, self.used_by):
            layout.addWidget(widget)

    def _set_party(self, checked: bool) -> None:
        record = self.ctx.current(())
        if self.side is not OBJECTIVE or not custom_party_objective(record):
            return
        rows = copy.deepcopy(record.get("questCondition") or [])
        if len(rows) < 2 or not party_modes(record) <= {0, 1}:
            return
        for row in rows:
            row[NUMBERS][PARTY_MODE] = int(checked)
        self.ctx.commit(("questCondition",), rows, "Change quest party requirement")

    def _pick(self, kind: int) -> None:
        record = self.guide.with_type(self.side, self.ctx.current(()), kind)
        self.ctx.commit((), record, f"{self.label}: {self.ctx.knowledge.enum(self.ctx.spec(self.path, None)['enum']).get(kind, kind)}")

    def _show_examples(self) -> None:
        guide, session = self.guide, self.ctx.session
        kind = self.ctx.current(self.path)
        records = guide.examples(self.side, kind)
        rows = []
        for rid, record, from_mod in records:
            name = f"{rid} · {session.label('quest', rid) or '(no name)'}{'  (this mod)' if from_mod else ''}"
            rows.append((name, guide.objective_text(record), guide.quest_text(record, self.side)))
        title = f"Quests with the {self.side.noun} \"{guide.info(self.side, kind).get('name', kind)}\""
        dialog = PickRecordDialog(title, ["Quest", "Objective text", "Settings"], rows, "Use these settings", self.widget.window())
        if dialog.exec() == QDialog.Accepted and dialog.picked_row() is not None:
            source = records[dialog.picked_row()][1]
            self.ctx.commit((self.side.list_field,), copy.deepcopy(source[self.side.list_field]), f"{self.label} from example")

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self.combo.set_value(value)
        record = self.ctx.current(())
        info = self.guide.info(self.side, value)
        parts = [info.get("help", "")]
        enabled = (self.side is OBJECTIVE and custom_party_objective(record)
                   and len(record.get("questCondition") or []) > 1)
        self.party.setVisible(enabled)
        if enabled:
            self.party.setChecked(party_wide(record))
            self.party.setEnabled(party_modes(record) <= {0, 1})
            parts.append("Each requirement can be met by any active party member." if party_wide(record)
                         else "One active party member must meet every requirement.")
        if self.side is OBJECTIVE and self.ctx.rid in TOWN_QUESTS:
            parts.append("IDs 10101-10116 never appear at the Quest Shop; people in town hand these quests out.")
        self._show(self.help, " ".join(p for p in parts if p))
        problems = self.guide.problems(self.side, record)
        if self.side is OBJECTIVE and self.ctx.rid:
            problems += [f"This quest {p}." for p in self.guide.flag_problems(self.ctx.rid, record)]
        self._show(self.problem, "\n".join(problems))
        names = [self.ctx.session.label("quest", rid) for rid, _record, _mod in self.guide.examples(self.side, value) if rid not in (0, self.ctx.rid)]
        more = f" and {len(names) - 4} more" if len(names) > 4 else ""
        self._show(self.used_by, f"Also used by {', '.join(names[:4])}{more}" if names else "")
        self.examples_button.setVisible(bool(names))
        self.mark(value, vanilla)

    @staticmethod
    def _show(widget: QLabel, text: str) -> None:
        widget.setText(text)
        widget.setVisible(bool(text))


class RewardTypeBinding(QuestTypeBinding):
    side = REWARD


CONTROL_WIDTH = 340

SPECIAL_BUILDERS["quest_type"] = QuestTypeBinding
SPECIAL_BUILDERS["quest_reward_type"] = RewardTypeBinding
SPECIAL_BUILDERS["quest_condition"] = QuestEntryBinding
SPECIAL_BUILDERS["quest_reward"] = QuestRewardBinding
NEW_ENTRIES["quest_condition"] = lambda ctx: ctx.session.quest_guide.new_condition(ctx.current(()))
NEW_ENTRIES["quest_reward"] = lambda ctx: ctx.session.quest_guide.new_entry(REWARD, ctx.current((REWARD.type_field,)))
