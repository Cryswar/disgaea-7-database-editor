# SPDX-License-Identifier: GPL-3.0-or-later
"""Script view of a talk (cutscene or conversation).

A long scene has hundreds of commands, so they are rows of one table: a line of plain
text each. Only the selected command gets real controls, and only for the fields it uses
(knowledge/talk.yaml, editor/talk_guide.py).
"""

from __future__ import annotations

import copy
import json
from difflib import SequenceMatcher

from PySide6.QtCore import QAbstractTableModel, QItemSelectionModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QBrush, QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QCompleter,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..modstore import records_equal
from ..talk_guide import CHOICE, DIALOGUE, END, FLAG_OFF, FLAG_ON, GOTO, SCRIPTS, SHOWN_LINES
from .form import MISSING, SPECIAL_BUILDERS, Binding, ListBinding, ScalarBinding, StructBinding, discard, sub
from .theme import qcolor
from .widgets import LANG_TAGS, Card, EnumCombo, MultiTextEdit, NumberEdit, RefPicker, ScriptEdit, TextEdit, set_prop

CLIP_KEY = "d7_talk_commands"
SPEECH = {DIALOGUE, CHOICE}
FILTERS = (
    ("Everything", None),
    ("Dialogue only", SPEECH),
    ("Dialogue and story flow", SPEECH | {GOTO, FLAG_ON, FLAG_OFF, *SCRIPTS}),
)
LIST_SHARE, LIST_MIN = 0.33, 230  # the list may take this much of the window's height, so the controls below stay in view


def hint(text: str, name: str = "Hint") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def button(text: str, tip: str, action, kind: str = "flat") -> QPushButton:
    out = QPushButton(text)
    out.setToolTip(tip)
    out.setProperty("kind", kind)
    out.clicked.connect(lambda _=False: action())
    return out


class PickCombo(EnumCombo):
    """EnumCombo for long lists: type part of a name to find it, or a bare number."""

    def __init__(self, options: dict[int, str], parent=None):
        super().__init__(options, parent)
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setMaxVisibleItems(18)
        completer = QCompleter(self.model(), self)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.setMaxVisibleItems(16)
        self.setCompleter(completer)
        self.lineEdit().editingFinished.connect(self.commit)

    def set_value(self, value) -> None:
        super().set_value(value)
        self.setEditText(self.itemText(self.currentIndex()))
        self.lineEdit().setCursorPosition(0)

    def commit(self) -> None:
        text = self.currentText().strip()
        if self._value is None or text == self.itemText(self.findData(self._value)):
            return
        index = self.findText(text, Qt.MatchFixedString)
        try:
            value = self.itemData(index) if index >= 0 else int(text)
        except ValueError:
            value = self._value
        if not -(2**31) <= value < 2**31:
            value = self._value
        changed = value != self._value
        self.set_value(value)
        if changed:
            self.committed.emit(value)


class ScriptModel(QAbstractTableModel):
    HEADERS = ("#", "Command", "What happens")

    def __init__(self, guide, parent=None):
        super().__init__(parent)
        self.guide = guide
        self.commands: list[dict] = []
        self.rows: list[int] = []  # shown command positions
        self.changed: set[int] = set()
        self.kinds: set[int] | None = None
        self.needle = ""
        self._texts: dict[int, tuple[str, str]] = {}

    def set_commands(self, commands: list[dict], changed: set[int]) -> None:
        """Show these commands; keeps the view's state when only contents changed."""
        old, self.commands, self.changed = self.rows, commands, changed
        self._texts = {}
        rows = self._visible()
        if rows != old:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()
        elif rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 2))

    def set_filter(self, kinds: set[int] | None, needle: str) -> None:
        self.kinds, self.needle = kinds, needle.lower().strip()
        self.beginResetModel()
        self.rows = self._visible()
        self.endResetModel()

    def _visible(self) -> list[int]:
        return [i for i, c in enumerate(self.commands) if (self.kinds is None or c["id"] in self.kinds)
                and (not self.needle or self.needle in " ".join(self.texts(i)).lower())]

    def texts(self, position: int) -> tuple[str, str]:
        if position not in self._texts:
            command = self.commands[position]
            text = self.guide.summary(command)
            conditions = self.guide.conditions(command)
            name = self.guide.name(command["id"])
            info = self.guide.info(command["id"])
            if info and not info.get("args") and not conditions:
                text = ""  # nothing to add to the command's name
            self._texts[position] = (name, f"If {conditions}: {text}" if conditions else text)
        return self._texts[position]

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else 3

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        return self.HEADERS[section] if orientation == Qt.Horizontal and role == Qt.DisplayRole else None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        position, column = self.rows[index.row()], index.column()
        if role == Qt.DisplayRole:
            return str(position + 1) if column == 0 else self.texts(position)[column - 1]
        speech = self.commands[position]["id"] in SPEECH
        if role == Qt.ForegroundRole:
            if position in self.changed and column < 2:
                return QBrush(qcolor("warning"))
            if column == 0:
                return QBrush(qcolor("faint"))
            return None if speech else QBrush(qcolor("muted"))
        if role == Qt.FontRole and speech and column == 1:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ToolTipRole:
            name, text = self.texts(position)
            tip = f"{name}\n{text}\n\n{self.guide.info(self.commands[position]['id']).get('help', '')}".rstrip()
            return tip + ("\n\nDifferent from vanilla." if position in self.changed else "")
        if role == Qt.TextAlignmentRole:
            return int((Qt.AlignRight if column == 0 else Qt.AlignLeft) | Qt.AlignVCenter)
        return None


class ScriptTable(QTableView):
    """The command list. Copy, paste, delete and Alt+Up/Down work on the selected rows."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setShowGrid(False)
        self.setWordWrap(True)
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        self.line = self.fontMetrics().lineSpacing()
        self.verticalHeader().setMinimumSectionSize(self.line + 6)
        self.verticalHeader().setDefaultSectionSize(self.line + 8)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self.fit)

    def prepare(self) -> None:
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.setColumnWidth(0, self.fontMetrics().horizontalAdvance("0000") + 14)
        self.setColumnWidth(1, 200)

    def fit(self) -> None:
        """Two-line rows for text that needs them; as tall as the list, up to a limit."""
        model, header = self.model(), self.verticalHeader()
        room, metrics = max(self.columnWidth(2) - 16, 100), self.fontMetrics()
        total = 0
        for row in range(model.rowCount()):
            width = metrics.horizontalAdvance(model.data(model.index(row, 2)))
            lines = 1 if width <= room else min(3, int(width / (room * 0.93)) + 1)
            height = self.line * lines + 8
            total += height
            if header.sectionSize(row) != height:
                header.resizeSection(row, height)
        self.setFixedHeight(min(total, max(LIST_MIN, int(self.window().height() * LIST_SHARE))) + self.horizontalHeader().sizeHint().height() + 4)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._timer.start()

    def keyPressEvent(self, event) -> None:
        owner = self.owner
        if event.matches(QKeySequence.Copy):
            owner.copy()
        elif event.matches(QKeySequence.Paste):
            owner.paste()
        elif event.key() == Qt.Key_Delete:
            owner.remove()
        elif event.modifiers() & Qt.AltModifier and event.key() in (Qt.Key_Up, Qt.Key_Down):
            owner.move(-1 if event.key() == Qt.Key_Up else 1)
        else:
            super().keyPressEvent(event)


class CommandEditor(Binding):
    """Controls for one command."""

    def __init__(self, script: "TalkScriptBinding", position: int, command: dict, raw: bool, conditions: bool):
        super().__init__(script.ctx, script.path + (position,), f"Command {position + 1}")
        self.script, self.position, self.guide = script, position, script.guide
        self.kind, self.raw = command["id"], raw
        self.children: list[Binding] = []
        self.texts: list[tuple[MultiTextEdit | TextEdit, int]] = []
        info = self.guide.info(self.kind)
        self.shape = self.shape_of(command, raw, conditions)
        self.widget = QWidget()
        outer = QVBoxLayout(self.widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)
        if info.get("help"):
            outer.addWidget(hint(info["help"]))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(6)
        self.grid.setColumnStretch(1, 1)
        self.row = 0
        outer.addLayout(self.grid)
        text = info.get("text")
        if text == "script":
            self._script_rows(command)
        if text == "choices":
            self._choices(command)
        for spec in self.guide.args(command):
            self._number(spec)
        if text == "lines":
            self._dialogue(command)
        self.ignored = hint("", "Faint")
        outer.addWidget(self.ignored)
        if conditions:
            self._conditions()
        if raw:
            card = Card("All stored fields", object_name="SubCard")
            whole = StructBinding(self.ctx, self.path, "Command", self.guide._command_type().ref)
            card.body_layout.addWidget(hint("Every command stores all of these. Whatever is not listed above is ignored by the game for this command.", "Faint"))
            card.body_layout.addWidget(whole.widget)
            outer.addWidget(card)
            self.children.append(whole)

    def shape_of(self, command: dict, raw: bool, conditions: bool) -> tuple:
        """Controls have to be rebuilt when this changes."""
        lines = len(command["textLine"]) if command["id"] == CHOICE else 0
        return command["id"], lines, tuple(spec["name"] for spec in self.guide.args(command)), raw, conditions

    # -- rows ------------------------------------------------------------------------
    def _add_row(self, name: str, widget: QWidget, help_text: str = "", stretch: bool = False, top: bool = False) -> QLabel:
        label = QLabel(name)
        label.setObjectName("FieldLabel")
        label.setProperty("baseTip", help_text)
        label.setToolTip(help_text)
        self.grid.addWidget(label, self.row, 0, Qt.AlignRight | (Qt.AlignTop if top else Qt.AlignVCenter))
        holder = QWidget()
        layout = QHBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(widget, 1 if stretch else 0)
        if help_text:
            layout.addWidget(hint(help_text, "Faint"), 1)
        elif not stretch:
            layout.addStretch(1)
        self.grid.addWidget(holder, self.row, 1)
        self.row += 1
        return label

    def _number(self, spec: dict) -> None:
        options = self.guide.options(spec)
        if options is not None:
            control = PickCombo(options) if len(options) > 12 else EnumCombo(options)
            control.setMinimumWidth(260)
        elif spec.get("ref"):
            control = RefPicker(self.ctx.refs, spec["ref"])
            control.jump.connect(self.ctx.on_jump)
            control.setMinimumWidth(340)
        else:
            control = NumberEdit("int", "i32")
        binding = ScalarBinding(self.ctx, self.path + ("numArg", spec["at"]), spec["name"], control)
        text = spec.get("help", "")
        if spec.get("special"):
            text = f"{text} {', '.join(f'{v} = {t}' for v, t in spec['special'].items())}.".strip()
        unit = spec.get("unit")
        binding.label_widget = self._add_row(spec["name"] + (f" ({unit})" if unit else ""), control, text)
        self.children.append(binding)

    def _script_rows(self, command: dict) -> None:
        known = self.guide.script(command)
        for at, name, text in ((0, "Script file", "Lua file in data/script; empty = the talk's own script."),
                               (1, "Function", known.get("text") or "")):
            control = ScriptEdit(self.ctx.on_jump) if at == 0 else TextEdit()
            control.setMinimumWidth(260)
            binding = ScalarBinding(self.ctx, self.path + ("textArg", at), name, control)
            binding.label_widget = self._add_row(name, control, text)
            self.children.append(binding)

    def _language_row(self) -> None:
        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(0, 0, 0, 0)
        self.language = QComboBox()
        for lang in self.ctx.languages:
            self.language.addItem(LANG_TAGS.get(lang, lang), lang)
        self.language.setCurrentIndex(max(0, self.language.findData(self.script.language)))
        self.language.activated.connect(lambda _i: self.script.set_language(self.language.currentData()))
        layout.addWidget(self.language)
        layout.addWidget(button("Use this text for every language", "Copies this command's text into the other languages (one undo step).",
                                self._copy_languages))
        self._add_row("Language", bar)

    def _dialogue(self, command: dict) -> None:
        self._language_row()
        edit = MultiTextEdit(lines=max(SHOWN_LINES, len(command["textLine"])) + 1)
        edit.committed.connect(self._commit_lines)
        self.texts.append((edit, -1))
        self.text_label = self._add_row("Text", edit, stretch=True, top=True)
        self.text_note = hint("", "Faint")
        self.grid.addWidget(self.text_note, self.row, 1)
        self.row += 1

    def _choices(self, command: dict) -> None:
        self._language_row()
        for j in range(len(command["textLine"])):
            edit = TextEdit()
            edit.committed.connect(lambda text, j=j: self._commit_text(j, text))
            self.texts.append((edit, j))
            label = self._add_row("Question" if j == 0 else f"Answer {j}", edit, stretch=True)
            jump = RefPicker(self.ctx.refs, "talk")
            jump.jump.connect(self.ctx.on_jump)
            jump.setMinimumWidth(300)
            path = self.path + ("textLine", j, "talkNo")
            binding = ScalarBinding(self.ctx, path, "If cancelled" if j == 0 else f"Answer {j} goes to", jump)
            binding.label_widget = self._add_row(
                "If cancelled, go to" if j == 0 else "goes to talk", jump,
                "0 = just continue, -1 = can't be cancelled." if j == 0 else "0 = continue with the next command.")
            self.children.append(binding)
            self.children.append(_Mark(label, self.ctx, self.path + ("textLine", j, "text")))
            if j:
                remove = QToolButton()
                remove.setText("✕")
                remove.setProperty("kind", "icon")
                remove.setToolTip("Remove this answer")
                remove.clicked.connect(lambda _=False, j=j: self._remove_answer(j))
                self.grid.addWidget(remove, self.row - 2, 2)
        self.grid.addWidget(button("+ Add answer", "Adds one more answer to this choice.", self._add_answer), self.row, 1, Qt.AlignLeft)
        self.row += 1

    def _conditions(self) -> None:
        fields = {f.name: f.type for f in self.ctx.schema.structs[self.guide._command_type().ref]}
        for field, name in (("condOnFlag", "Only if on"), ("condOffFlag", "Only if off")):
            binding = ListBinding(self.ctx, self.path + (field,), name, fields[field], {"item": {"ref": "gameflag"}}, None)
            binding.label_widget = self._add_row(name, binding.widget, stretch=True, top=True)
            binding.label_widget.setToolTip("The command is left out unless these flags have this state.")
            self.children.append(binding)

    # -- values ------------------------------------------------------------------------
    def load(self, value, vanilla) -> None:
        for child in self.children:
            current, original = value, vanilla
            for step in child.path[len(self.path):]:
                current, original = sub(current, step), sub(original, step)
            child.load(current, original)
        lines = [line["text"].get(self.script.language, "") for line in value["textLine"]]
        for edit, j in self.texts:
            edit.set_value(self._joined(lines) if j < 0 else lines[j])
        if self.kind == DIALOGUE:
            shown = [t for t in lines if t]
            note = f"One line per row; {SHOWN_LINES} fit in the window. Tags such as <c red>…</c> or <size 1.5>…</size> work."
            if len(shown) > SHOWN_LINES:
                note = f"⚠ The game only shows the first {SHOWN_LINES} lines. Put the rest into another Dialogue command."
            self.text_note.setText(note)
            set_prop(self.text_label, "changed", vanilla is not MISSING and not records_equal(value["textLine"], vanilla["textLine"]))
        ignored = self.guide.ignored(value)
        self.ignored.setText("Also filled in, but ignored by the game: " + ", ".join(f"numArg[{i}] = {v}" for i, v in ignored) + "."
                             if ignored and self.guide.info(self.kind) and not self.raw else "")
        self.ignored.setVisible(bool(self.ignored.text()))

    @staticmethod
    def _joined(lines: list[str]) -> str:
        return "\n".join(lines).rstrip("\n")

    def _current(self) -> dict:
        return self.ctx.current(self.path)

    def _commit_lines(self, text: str) -> None:
        """Rows of the box become text lines. The other languages keep theirs, and a line
        disappears only once it is empty in all of them."""
        lines = copy.deepcopy(self._current()["textLine"])
        rows = text.rstrip("\n").split("\n")
        while len(lines) < len(rows):
            lines.append(self.guide.new_line())
        for j, line in enumerate(lines):
            line["text"][self.script.language] = rows[j] if j < len(rows) else ""
        while len(lines) > max(1, len(rows)) and not any(lines[-1]["text"].values()) and not lines[-1]["talkNo"]:
            lines.pop()
        self.ctx.commit(self.path + ("textLine",), lines, f"{self.label}: text [{self.script.language}]")

    def _commit_text(self, j: int, text: str) -> None:
        self.ctx.commit(self.path + ("textLine", j, "text", self.script.language), text, f"{self.label}: answer [{self.script.language}]")

    def _copy_languages(self) -> None:
        self.commit_pending()
        lines = copy.deepcopy(self._current()["textLine"])
        for line in lines:
            line["text"] = dict.fromkeys(line["text"], line["text"].get(self.script.language, ""))
        if lines != self._current()["textLine"]:
            self.ctx.commit(self.path + ("textLine",), lines, f"{self.label}: same text in every language")

    def _add_answer(self) -> None:
        self.commit_pending()
        self.ctx.commit(self.path + ("textLine",), [*copy.deepcopy(self._current()["textLine"]), self.guide.new_line()], f"{self.label}: add answer")

    def _remove_answer(self, j: int) -> None:
        self.commit_pending()
        lines = copy.deepcopy(self._current()["textLine"])
        lines.pop(j)
        self.ctx.commit(self.path + ("textLine",), lines, f"{self.label}: remove answer {j}")

    def commit_pending(self) -> None:
        for edit, _j in self.texts:
            edit.commit()
        for child in self.children:
            child.commit_pending()


class _Mark(Binding):
    """Only colors a label when the value under `path` differs from vanilla."""

    def __init__(self, label: QLabel, ctx, path: tuple):
        super().__init__(ctx, path, label.text())
        self.label_widget = label

    def load(self, value, vanilla) -> None:
        self.mark(value, vanilla)


class TalkScriptBinding(Binding):
    big = True
    stacked = True

    def __init__(self, ctx, path: tuple, struct_key: str, label: str):
        super().__init__(ctx, path, label)
        self.guide = ctx.session.talk_guide
        self.language = ctx.session.language
        self.editor: CommandEditor | None = None
        self.raw = self.show_conditions = False
        self.rid = None
        self.commands: list[dict] = []
        self.origin: dict[int, int] = {}  # command position -> the vanilla command it came from
        self.vanilla = MISSING
        self._quiet = False

        self.widget = QWidget()
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.overview = hint("")
        self.overview.setTextFormat(Qt.RichText)
        self.overview.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.overview.linkActivated.connect(self._link)
        layout.addWidget(self.overview)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.filter = QComboBox()
        for text, kinds in FILTERS:
            self.filter.addItem(text, kinds)
        self.filter.setToolTip("Which commands to list")
        self.filter.currentIndexChanged.connect(self._filter)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in this talk…")
        self.find.setClearButtonEnabled(True)
        self.find.setMaximumWidth(240)
        self.find.textChanged.connect(self._filter)
        self.count = QLabel("")
        self.count.setObjectName("Faint")
        bar.addWidget(self.filter)
        bar.addWidget(self.find)
        bar.addWidget(self.count)
        bar.addStretch(1)
        self.insert_button = QPushButton("+ Insert")
        self.insert_button.setToolTip("Adds a command below the selected one")
        self.insert_button.setMenu(self._insert_menu())
        bar.addWidget(self.insert_button)
        layout.addLayout(bar)

        self.model = ScriptModel(self.guide)
        self.table = ScriptTable(self)
        self.table.setModel(self.model)
        self.table.prepare()
        self.table.selectionModel().currentRowChanged.connect(lambda *_: self._quiet or self._show_editor())
        self.table.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.table)

        self.card = Card("Command", object_name="SubCard")
        self.kind = PickCombo({k: v["name"] for k, v in self.guide.commands.items()})
        self.kind.setMinimumWidth(260)
        self.kind.setToolTip("What this command does. Changing it starts over with that command's usual values.")
        self.kind.committed.connect(self._change_kind)
        self.card.header.insertWidget(1, self.kind)
        self.actions = [
            button("↑", "Move up (Alt+Up)", lambda: self.move(-1), "icon"),
            button("↓", "Move down (Alt+Down)", lambda: self.move(1), "icon"),
            button("⧉", "Duplicate", self.duplicate, "icon"),
            button("✕", "Remove (Delete)", self.remove, "icon"),
        ]
        for action in self.actions:
            self.card.header.addWidget(action)
        self.host = QVBoxLayout()
        self.card.body_layout.addLayout(self.host)
        options = QHBoxLayout()
        self.add_condition = button("+ Flag condition", "Run this command only while certain flags are on or off", self._add_condition)
        self.raw_box = QCheckBox("Show all stored fields")
        self.raw_box.setToolTip("Every number and text the command stores, including the ones the game ignores")
        self.raw_box.toggled.connect(self._toggle_raw)
        options.addWidget(self.add_condition)
        options.addStretch(1)
        options.addWidget(self.raw_box)
        self.card.body_layout.addLayout(options)
        layout.addWidget(self.card)

    # -- showing -------------------------------------------------------------------------
    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        new_record = self.rid != self.ctx.rid
        self.rid = self.ctx.rid
        self.vanilla = vanilla
        position = self._position()
        self.commands = value
        self.origin, changed = self._compare(value, vanilla)
        lines = self.guide.overview(self.rid)
        self.overview.setText("<br>".join(f"<b>{title}:</b> {text}" for title, text in lines))
        if new_record:
            self.show_conditions = False
            self._quiet = True
            self.find.setText("")
            self._quiet = False
            self.model.needle = ""
        self._quiet = True
        self.model.set_commands(value, changed)
        self._quiet = False
        self.table.fit()
        if new_record:
            first = next((i for i in self.model.rows if value[i]["id"] in SPEECH), self.model.rows[0] if self.model.rows else -1)
            self._select(first)
            QTimer.singleShot(0, lambda: self.table.scrollTo(self.table.currentIndex()))  # once it has its new height
        else:
            self._select(min(position, len(value) - 1))
        self._show_count()
        self._show_editor()
        self.mark(value, vanilla)

    @staticmethod
    def _compare(value: list, vanilla) -> tuple[dict[int, int], set[int]]:
        """Lines commands up with vanilla's, so inserting one doesn't mark everything after it."""
        if vanilla is MISSING:
            return {}, set()
        if records_equal(value, vanilla):
            return {i: i for i in range(len(value))}, set()
        keys = [[json.dumps(c, sort_keys=True) for c in side] for side in (vanilla, value)]
        origin, changed = {}, set()
        for tag, a, a_end, b, b_end in SequenceMatcher(None, *keys, autojunk=False).get_opcodes():
            for offset in range(b_end - b):
                same_kind = a + offset < a_end and vanilla[a + offset]["id"] == value[b + offset]["id"]
                if tag == "equal" or same_kind:
                    origin[b + offset] = a + offset
                if tag != "equal":
                    changed.add(b + offset)
        return origin, changed

    def _position(self) -> int:
        """The current command's place in the talk, -1 for none."""
        row = self.table.currentIndex().row()
        return self.model.rows[row] if 0 <= row < len(self.model.rows) else -1

    def _selected(self) -> list[int]:
        rows = sorted(i.row() for i in self.table.selectionModel().selectedRows())
        return [self.model.rows[r] for r in rows if r < len(self.model.rows)]

    def _select(self, first: int, last: int | None = None) -> None:
        """Select commands first..last (those the filter shows)."""
        rows = [r for r, i in enumerate(self.model.rows) if first <= i <= (first if last is None else last)]
        selection = self.table.selectionModel()
        self._quiet = True
        if not rows:
            selection.clear()
        elif self._selected() != [self.model.rows[r] for r in rows] or self._position() != self.model.rows[rows[0]]:
            selection.setCurrentIndex(self.model.index(rows[0], 0), QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
            for row in rows[1:]:
                selection.select(self.model.index(row, 0), QItemSelectionModel.Select | QItemSelectionModel.Rows)
            self.table.scrollTo(self.model.index(rows[-1], 0))
        self._quiet = False

    def _show_editor(self) -> None:
        position = self._position()
        self.card.setVisible(position >= 0)
        if position < 0 or position >= len(self.commands):
            self._drop_editor()
            return
        old = self.editor
        if old is not None and old.position != position:
            old.commit_pending()  # may reload the talk
            if self.editor is not old:
                return
            self.show_conditions = False
        command = self.commands[position]
        conditions = bool(self.show_conditions or command["condOnFlag"] or command["condOffFlag"] or command["id"] == GOTO)
        if self.editor is None or self.editor.position != position or self.editor.shape != self.editor.shape_of(command, self.raw, conditions):
            self._drop_editor()
            self.editor = CommandEditor(self, position, command, self.raw, conditions)
            self.host.addWidget(self.editor.widget)
        self.kind.set_value(command["id"])
        self.card.set_title(f"Command {position + 1}")
        self.add_condition.setVisible(not conditions)
        origin = self.origin.get(position)
        self.editor.load(command, MISSING if origin is None or self.vanilla is MISSING else self.vanilla[origin])

    def _drop_editor(self) -> None:
        if self.editor is not None:
            old, self.editor = self.editor, None
            discard(old.widget)

    def _filter(self, *_args) -> None:
        if self._quiet:
            return
        position = self._position()
        self._quiet = True
        self.model.set_filter(self.filter.currentData(), self.find.text())
        self._quiet = False
        self.table.fit()
        self._select(position if position in self.model.rows else (self.model.rows[0] if self.model.rows else -1))
        self._show_count()
        self._show_editor()

    def _show_count(self) -> None:
        shown, total = len(self.model.rows), len(self.commands)
        self.count.setText(f"{total} commands" if shown == total else f"{shown} of {total} commands")

    def set_language(self, language: str) -> None:
        if self.editor is not None:
            self.editor.commit_pending()
        self.language = language
        self._show_editor()

    def _link(self, link: str) -> None:
        table, _, rid = link.partition(":")
        self.ctx.on_jump(table, int(rid))

    def _toggle_raw(self, on: bool) -> None:
        if self.editor is not None:
            self.editor.commit_pending()
        self.raw = on
        self._show_editor()

    def _add_condition(self) -> None:
        self.show_conditions = True
        self._show_editor()

    # -- changing the script -----------------------------------------------------------------
    def _commit(self, commands: list, text: str, first: int, last: int | None = None) -> None:
        self.ctx.commit(self.path, commands, text)
        self._select(first, last)
        self._show_editor()

    def _list(self) -> list:
        self.commit_pending()
        return copy.deepcopy(list(self.ctx.current(self.path)))

    def _insert_menu(self) -> QMenu:
        menu = QMenu(self.insert_button)
        groups = {name: menu.addMenu(name) for name in self.ctx.knowledge.talk.get("groups") or []}
        for kind, info in self.guide.commands.items():
            target = groups.get(info.get("group")) or menu
            action = target.addAction(info["name"], lambda kind=kind: self.insert([self.guide.new_command(kind)], self.guide.name(kind)))
            action.setToolTip(info.get("help", ""))
        for sub_menu in groups.values():
            sub_menu.setToolTipsVisible(True)
        return menu

    def insert(self, new: list[dict], name: str) -> None:
        commands = self._list()
        chosen = self._selected()
        at = chosen[-1] + 1 if chosen else len(commands)
        if at == len(commands) and commands and commands[-1]["id"] == END:
            at -= 1  # nothing runs after End
        commands[at:at] = new
        if any(self.model.kinds is not None and c["id"] not in self.model.kinds for c in new):
            self.filter.setCurrentIndex(0)
        if self.find.text():
            self.find.clear()
        self._commit(commands, f"Insert {name}", at, at + len(new) - 1)

    def duplicate(self) -> None:
        chosen = self._selected()
        if chosen:
            commands = self._list()
            commands[chosen[-1] + 1 : chosen[-1] + 1] = [copy.deepcopy(commands[i]) for i in chosen]
            self._commit(commands, "Duplicate commands", chosen[-1] + 1, chosen[-1] + len(chosen))

    def remove(self) -> None:
        chosen = self._selected()
        if chosen:
            commands = [c for i, c in enumerate(self._list()) if i not in set(chosen)]
            self._commit(commands, "Remove commands", min(chosen[0], len(commands) - 1))

    def move(self, delta: int) -> None:
        """Move the selected block one step. With a filter on, one step past the next shown command."""
        chosen = self._selected()
        if not chosen:
            return
        shown = [i for i in self.model.rows if i not in set(chosen)]
        beyond = [i for i in shown if (i < chosen[0] if delta < 0 else i > chosen[-1])]
        if not beyond:
            return
        anchor = beyond[-1] if delta < 0 else beyond[0]
        commands = self._list()
        block = [commands[i] for i in chosen]
        rest = [c for i, c in enumerate(commands) if i not in set(chosen)]
        at = anchor if delta < 0 else anchor - len(chosen) + 1
        self._commit(rest[:at] + block + rest[at:], "Move commands", at, at + len(block) - 1)

    def copy(self) -> None:
        chosen = self._selected()
        if chosen:
            commands = self._list()
            QGuiApplication.clipboard().setText(json.dumps({CLIP_KEY: [commands[i] for i in chosen]}, ensure_ascii=False))

    def _clipboard(self) -> list[dict] | None:
        text = QGuiApplication.clipboard().text()
        if CLIP_KEY not in text:
            return None
        try:
            commands = json.loads(text)[CLIP_KEY]
            keys = set(self.guide.new_command(DIALOGUE))
            fits = all(set(c) == keys and len(c["numArg"]) == 10 and len(c["textArg"]) == 2 for c in commands)
        except (ValueError, KeyError, TypeError):
            return None
        return commands if commands and fits else None

    def paste(self) -> None:
        commands = self._clipboard()
        if commands:
            self.insert(commands, f"{len(commands)} pasted command{'s' if len(commands) != 1 else ''}")

    def _change_kind(self, kind: int) -> None:
        position = self._position()
        old = self.commands[position]
        new = self.guide.new_command(kind)
        family = {self.guide.info(k).get("text") for k in (old["id"], kind)}
        if len(family) == 1 and [s["name"] for s in self.guide.args(old)] == [s["name"] for s in self.guide.args({**new, "textArg": old["textArg"], "numArg": old["numArg"]})]:
            new = {**copy.deepcopy(old), "id": kind}  # same fields: "Show portrait" <-> "Show portrait (don't wait)"
        else:
            new["condOnFlag"], new["condOffFlag"] = list(old["condOnFlag"]), list(old["condOffFlag"])
        self.ctx.commit(self.path + (position,), new, f"Command {position + 1}: {self.guide.name(kind)}")

    def _context_menu(self, pos) -> None:
        menu = QMenu(self.table)
        some = bool(self._selected())
        for text, action, on in (("Copy", self.copy, some), ("Paste below", self.paste, self._clipboard() is not None),
                                 ("Duplicate", self.duplicate, some), ("Remove", self.remove, some)):
            menu.addAction(text, action).setEnabled(on)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def commit_pending(self) -> None:
        if self.editor is not None:
            self.editor.commit_pending()


SPECIAL_BUILDERS["talk_script"] = TalkScriptBinding
