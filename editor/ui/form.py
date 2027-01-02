# SPDX-License-Identifier: GPL-3.0-or-later
"""Schema-driven record forms.

A form is built once per table and reloaded for each record. Every editable
value is a *binding* (path + widget); containers rebuild their children when
a list changes length.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..knowledge import FLAG_NAME, META_FIELDS, humanize, pattern_of
from ..modstore import records_equal
from ..schema import FieldType, get_path, path_text
from ..scripts import SCRIPT_FIELDS
from .listcopy import ListCopier
from .widgets import (
    Card,
    CmlEdit,
    EnumCombo,
    F32BitsEdit,
    FlagCheck,
    MultiTextEdit,
    NumberEdit,
    RefPicker,
    ScriptEdit,
    TextEdit,
    fmt_number,
    set_prop,
)

MISSING = object()


def discard(widget) -> None:
    """Remove a widget now (deleteLater alone leaves it visible until the event loop runs)."""
    widget.hide()
    widget.setParent(None)
    widget.deleteLater()


def sub(value, step):
    if value is MISSING or value is None:
        return MISSING
    try:
        return value[step]
    except (KeyError, IndexError, TypeError):
        return MISSING


class FormContext:
    def __init__(self, session, refs, table: str, on_jump, languages):
        self.session, self.refs, self.table = session, refs, table
        self.on_jump = on_jump
        self.languages = languages
        self.rid: int | None = None
        self.compact = False  # narrow panel: fewer list entries per row
        self._value_sets: dict[str, set] = {}

    @property
    def knowledge(self):
        return self.session.knowledge

    @property
    def schema(self):
        return self.session.schema

    def commit(self, path: tuple, value, label: str = "") -> None:
        if self.rid is None:
            return
        text = f"{label or path_text(path)} ({self.table} #{self.rid})"
        self.session.set_value(self.table, self.rid, path, value, text)

    def current(self, path: tuple):
        record = self.session.get(self.table, self.rid)
        return get_path(record, path) if path else record

    def vanilla_values(self, path: tuple) -> set:
        """Distinct vanilla values of a scalar field (for auto-detecting flags)."""
        pattern = pattern_of(path)
        if pattern not in self._value_sets:
            values: set = set()
            steps = [s if isinstance(s, str) else "*" for s in path]
            for row in self.session.vanilla.rows(self.table):
                _collect(row, steps, values)
                if len(values) > 2:
                    break
            self._value_sets[pattern] = values
        return self._value_sets[pattern]

    def spec(self, path: tuple, struct_key: str | None) -> dict:
        return self.knowledge.field_spec(self.table, path, struct_key)


def _collect(value, steps, out: set) -> None:
    if not steps:
        out.add(value)
        return
    head, rest = steps[0], steps[1:]
    if head == "*":
        if isinstance(value, list):
            for item in value:
                _collect(item, rest, out)
    elif isinstance(value, dict) and head in value:
        _collect(value[head], rest, out)


# -- bindings -------------------------------------------------------------------
class Binding:
    big = False  # spans the full row

    def __init__(self, ctx: FormContext, path: tuple, label: str):
        self.ctx, self.path, self.label = ctx, path, label
        self.widget: QWidget | None = None
        self.label_widget: QLabel | None = None
        self.changed = False

    def load(self, value, vanilla) -> None:
        raise NotImplementedError

    def mark(self, value, vanilla) -> None:
        changed = vanilla is not MISSING and not records_equal(value, vanilla)
        self.changed = changed
        if self.label_widget is not None:
            set_prop(self.label_widget, "changed", changed)
            tip = self.label_widget.property("baseTip") or ""
            if vanilla is MISSING:
                tip += "\n\nNot in vanilla (new record or new entry)."
            elif changed:
                tip += f"\n\nVanilla: {_short(vanilla)}"
            self.label_widget.setToolTip(tip.strip())

    def commit_pending(self) -> None:
        widget = self.widget
        if hasattr(widget, "commit"):
            widget.commit()


def _short(value) -> str:
    if isinstance(value, dict):
        if "en" in value:
            return repr(value.get("en"))
        return "{…}"
    if isinstance(value, list):
        text = ", ".join(_short(v) for v in value[:12])
        return f"[{text}{', …' if len(value) > 12 else ''}]"
    return fmt_number(value) if isinstance(value, (int, float)) else repr(value)


class ScalarBinding(Binding):
    def __init__(self, ctx, path, label, widget):
        super().__init__(ctx, path, label)
        self.widget = widget
        widget.committed.connect(self._commit)

    def _commit(self, value) -> None:
        self.ctx.commit(self.path, value, self.label)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self.widget.set_value(value)
        self.mark(value, vanilla)


class ChoiceBinding(ScalarBinding):
    """A number stored as a float that picks one of a few named options."""

    def __init__(self, ctx, path, label, options: dict[int, str]):
        super().__init__(ctx, path, label, EnumCombo(options))

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self.widget.set_value(int(value) if float(value).is_integer() else value)
        self.mark(value, vanilla)

    def _commit(self, value) -> None:
        self.ctx.commit(self.path, float(value), self.label)


class CmlBinding(Binding):
    big = True

    def __init__(self, ctx, path, label, multiline):
        super().__init__(ctx, path, label)
        self.widget = CmlEdit(ctx.languages, multiline)
        self.widget.committed.connect(self._commit)

    def _commit(self, pair) -> None:
        lang, text = pair
        if lang == "*":
            self.ctx.commit(self.path, text, f"{self.label}: copy EN to all languages")
        else:
            self.ctx.commit(self.path + (lang,), text, f"{self.label} [{lang}]")

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self.widget.set_value(value)
        self.mark(value, vanilla)


class StructBinding(Binding):
    """Grid of label / editor rows; small fields pair up two per row."""

    big = True

    def __init__(self, ctx, path, label, struct_key: str, fields=None, columns: int = 2, hide_lone_label: bool = False):
        super().__init__(ctx, path, label)
        self.struct_key = struct_key
        self.children: list[Binding] = []
        self.widget = QWidget()
        grid = QGridLayout(self.widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        all_fields = ctx.schema.structs[struct_key]
        chosen = [f for f in all_fields if fields is None or f.name in fields]
        if fields is not None:
            order = {name: i for i, name in enumerate(fields)}
            chosen.sort(key=lambda f: order[f.name])
        row, col = 0, 0
        for f in chosen:
            fpath = path + (f.name,)
            spec = ctx.spec(fpath, struct_key)
            if spec.get("widget") == "hidden":
                continue
            child = build(ctx, f.type, fpath, spec, struct_key, spec.get("label") or humanize(f.name), f.name)
            self.children.append(child)
            if child.big and spec.get("unit"):
                child.label_suffix = f" ({spec['unit']})"
            label = field_label(ctx, child, f.name, f.type, spec)
            if child.big or columns == 1:
                if col:
                    row, col = row + 1, 0
                if hide_lone_label and len(chosen) == 1:
                    label.hide()
                    grid.addWidget(child.widget, row, 0, 1, 4)
                    row += 1
                elif isinstance(child, (ListBinding, StructListBinding, StructBinding, CmlListBinding)) or getattr(child, "stacked", False):
                    grid.addWidget(label, row, 0, 1, 4)
                    grid.addWidget(child.widget, row + 1, 0, 1, 4)
                    row += 2
                else:
                    grid.addWidget(label, row, 0, Qt.AlignRight | Qt.AlignTop)
                    grid.addWidget(child.widget, row, 1, 1, 3)
                    row += 1
            else:
                grid.addWidget(label, row, col * 2, Qt.AlignRight | Qt.AlignVCenter)
                holder = _with_unit(child.widget, spec.get("unit"))
                grid.addWidget(holder, row, col * 2 + 1)
                col += 1
                if col >= columns:
                    row, col = row + 1, 0
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        grid.setColumnMinimumWidth(0, 60)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        for child in self.children:
            child.load(sub(value, child.path[-1]), sub(vanilla, child.path[-1]))
        self.mark(value, vanilla)

    def commit_pending(self) -> None:
        for child in self.children:
            child.commit_pending()


def _with_unit(widget: QWidget, unit: str | None) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    expands = isinstance(widget, (TextEdit, RefPicker))
    layout.addWidget(widget, 1 if expands else 0)
    if unit:
        tag = QLabel(unit)
        tag.setObjectName("Faint")
        layout.addWidget(tag)
    if not expands:
        layout.addStretch(1)
    return holder


def field_label(ctx, binding: Binding, name: str, t: FieldType, spec: dict) -> QLabel:
    label = QLabel(binding.label + getattr(binding, "label_suffix", ""))
    label.setObjectName("FieldLabel")
    tip = f"<b>{binding.label}</b><br><code>{name}</code> · {t.describe()}"
    if spec.get("help"):
        tip += f"<br><br>{spec['help']}"
    if spec.get("confidence") and spec["confidence"] != "exe":
        tip += f"<br><i>confidence: {spec['confidence']}</i>"
    label.setProperty("baseTip", tip.replace("<br>", "\n").replace("<b>", "").replace("</b>", "").replace("<code>", "").replace("</code>", "").replace("<i>", "").replace("</i>", ""))
    label.setToolTip(label.property("baseTip"))
    label.setContextMenuPolicy(Qt.CustomContextMenu)
    label.customContextMenuRequested.connect(lambda pos: _label_menu(ctx, binding, label, pos))
    binding.label_widget = label
    return label


def _label_menu(ctx, binding: Binding, label: QLabel, pos) -> None:
    menu = QMenu(label)
    state = ctx.session.state(ctx.table, ctx.rid)
    vanilla = sub(state.vanilla, binding.path[0]) if state and state.vanilla else MISSING
    for step in binding.path[1:]:
        vanilla = sub(vanilla, step)
    reset = QAction("Reset to vanilla value", menu)
    reset.setEnabled(vanilla is not MISSING and binding.changed)
    reset.triggered.connect(lambda: ctx.commit(binding.path, copy.deepcopy(vanilla), f"Reset {binding.label}"))
    menu.addAction(reset)
    copy_path = QAction(f"Copy path  {path_text(binding.path)}", menu)
    copy_path.triggered.connect(lambda: QGuiApplication.clipboard().setText(path_text(binding.path)))
    menu.addAction(copy_path)
    menu.exec(label.mapToGlobal(pos))


class ListBinding(Binding):
    """Lists of scalars: labeled grid for fixed arrays, editable chips for vecs."""

    big = True

    def __init__(self, ctx, path, label, t: FieldType, spec: dict, struct_key):
        super().__init__(ctx, path, label)
        self.t, self.spec, self.struct_key = t, spec, struct_key
        self.item_spec = dict(spec.get("item", {}))
        self.fixed = t.kind == "array"
        self.labels = ctx.knowledge.labels(spec["labels"]) if spec.get("labels") else []
        self.choices: list[dict[int, str] | None] = []  # entries shown as a dropdown
        self.wide = bool(self.item_spec.get("ref"))
        self.widget = QWidget()
        self.layout = QVBoxLayout(self.widget)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(4)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(8)
        self.grid.setVerticalSpacing(3)
        self.layout.addWidget(self.grid_host)
        self.items: list[Binding] = []
        self.add_button = None
        if not self.fixed:
            bar = QHBoxLayout()
            self.add_button = QPushButton("+ Add")
            self.add_button.setProperty("kind", "flat")
            self.add_button.clicked.connect(self._add)
            self.count = QLabel("")
            self.count.setObjectName("Faint")
            bar.addWidget(self.add_button)
            bar.addWidget(self.count)
            bar.addStretch(1)
            self.layout.addLayout(bar)
        self.unit = spec.get("unit")

    def set_labels(self, labels: list[str], choices: list[dict[int, str] | None] = ()) -> None:
        """Change per-entry captions and dropdown options (rebuilds the widgets when they differ)."""
        if labels != self.labels or list(choices) != self.choices:
            self.labels, self.choices = labels, list(choices)
            if self.items:
                self._rebuild(len(self.items))

    @property
    def per_row(self) -> int:
        if self.wide:
            return 1
        if self.ctx.compact:
            return 3
        return 8 if self.fixed else 6

    def _rebuild(self, length: int) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            if item.widget():
                discard(item.widget())
        self.items = []
        per_row = self.per_row
        for index in range(length):
            ipath = self.path + (index,)
            item_label = self.labels[index] if index < len(self.labels) else f"[{index}]"
            options = self.choices[index] if index < len(self.choices) else None
            if options:
                child = ChoiceBinding(self.ctx, ipath, f"{self.label} {item_label}", options)
            else:
                child = build(self.ctx, self.t.item, ipath, self.item_spec, self.struct_key, f"{self.label} {item_label}", None)
            self.items.append(child)
            cell = QWidget()
            cell_layout = QVBoxLayout(cell) if not self.wide else QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            cell_layout.setSpacing(2)
            if self.labels or (self.fixed and not self.wide):
                tag = QLabel(item_label)
                tag.setObjectName("Faint")
                cell_layout.addWidget(tag)
            row_widget = QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(2)
            row_layout.addWidget(child.widget, 1)
            if not self.fixed:
                remove = QToolButton()
                remove.setText("✕")
                remove.setProperty("kind", "icon")
                remove.setToolTip("Remove")
                remove.clicked.connect(lambda _=False, i=index: self._remove(i))
                row_layout.addWidget(remove)
            cell_layout.addWidget(row_widget)
            self.grid.addWidget(cell, index // per_row, index % per_row)
        if not self.wide:
            self.grid.setColumnStretch(per_row, 1)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        if len(value) != len(self.items):
            self._rebuild(len(value))
        for index, child in enumerate(self.items):
            child.load(value[index], sub(vanilla, index))
        if not self.fixed:
            self.count.setText(f"{len(value)} entr{'y' if len(value) == 1 else 'ies'}")
        self.mark(value, vanilla)

    def _add(self) -> None:
        current = list(self.ctx.current(self.path))
        current.append(self.ctx.schema.default(self.t.item))
        self.ctx.commit(self.path, current, f"Add to {self.label}")

    def _remove(self, index: int) -> None:
        current = list(self.ctx.current(self.path))
        if 0 <= index < len(current):
            current.pop(index)
            self.ctx.commit(self.path, current, f"Remove from {self.label}")

    def commit_pending(self) -> None:
        for child in self.items:
            child.commit_pending()


class StructListBinding(Binding):
    """Lists of structs: one sub-card (or compact row) per entry."""

    big = True

    def __init__(self, ctx, path, label, t: FieldType, spec: dict):
        super().__init__(ctx, path, label)
        self.t, self.spec = t, spec
        self.fixed = t.kind == "array"
        self.item_struct = t.item.ref
        struct_spec = ctx.knowledge.struct_spec(self.item_struct)
        self.special = struct_spec.get("widget")
        item_fields = ctx.schema.structs[self.item_struct]
        first = spec.get("entry_fields")
        self.entry_fields = first and [*first, *(f.name for f in item_fields if f.name not in first)]
        self.compact = not self.special and len(item_fields) <= 4 and all(f.type.is_scalar for f in item_fields)
        self.widget = QWidget()
        self.layout = QVBoxLayout(self.widget)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(6)
        self.box = QVBoxLayout()
        self.box.setSpacing(6 if not self.compact else 3)
        self.layout.addLayout(self.box)
        self.items: list[tuple[QWidget, Binding]] = []
        self.count = QLabel("")
        self.count.setObjectName("Faint")
        if not self.fixed:
            bar = QHBoxLayout()
            add = QPushButton("+ Add entry")
            add.setProperty("kind", "flat")
            add.clicked.connect(self._add)
            bar.addWidget(add)
            bar.addWidget(self.count)
            bar.addStretch(1)
            self.copier = ListCopier(self, bar)
            self.layout.addLayout(bar)

    def _rebuild(self, length: int) -> None:
        for holder, _ in self.items:
            discard(holder)
        self.items = []
        for index in range(length):
            ipath = self.path + (index,)
            if self.special:
                child = build_special(self.ctx, self.special, ipath, self.item_struct, f"{self.label} #{index + 1}")
            elif self.compact:
                child = CompactRowBinding(self.ctx, ipath, f"{self.label} #{index + 1}", self.item_struct)
            else:
                child = StructBinding(self.ctx, ipath, f"{self.label} #{index + 1}", self.item_struct, self.entry_fields)
            holder = self._wrap(index, child)
            self.box.addWidget(holder)
            self.items.append((holder, child))

    def _title(self, index: int, value=None) -> str:
        if not self.spec.get("entry"):
            return f"#{index + 1}"
        text = f"{self.spec['entry']} {index + 1}"
        field = self.spec.get("entry_ref")
        rid = value.get(field) if field and isinstance(value, dict) else None
        if rid:
            target = self.ctx.spec(self.path + (index, field), self.item_struct).get("ref")
            record = self.ctx.session.get(target, rid)
            own = (record or {}).get(self.spec.get("entry_text")) or {}
            name = own.get(self.ctx.session.language) or (self.ctx.session.label(target, rid) if record else "")
            text += f" · {name}" if name else ""
        return text

    def _wrap(self, index: int, child: Binding) -> QWidget:
        if self.compact:
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            num = QLabel(f"{index + 1}.")
            num.setObjectName("Faint")
            num.setFixedWidth(24)
            layout.addWidget(num)
            layout.addWidget(child.widget, 1)
            if not self.fixed:
                for button in self._buttons(index):
                    layout.addWidget(button)
            return row
        card = Card(self._title(index), object_name="EffectCard" if hasattr(child, "header_widget") else "SubCard")
        card.layout().setContentsMargins(12, 8, 12, 10)
        if hasattr(child, "header_widget") and child.header_widget is not None:
            card.header.insertWidget(1, child.header_widget, 1)
        if not self.fixed:
            for button in self._buttons(index):
                card.header.addWidget(button)
        card.body_layout.addWidget(child.widget)
        child.card = card
        return card

    def _buttons(self, index: int) -> list[QToolButton]:
        out = []
        for text, tip, fn in (
            ("↑", "Move up", lambda _=False, i=index: self._move(i, -1)),
            ("↓", "Move down", lambda _=False, i=index: self._move(i, 1)),
            ("⧉", "Duplicate", lambda _=False, i=index: self._duplicate(i)),
            ("✕", "Remove", lambda _=False, i=index: self._remove(i)),
        ):
            button = QToolButton()
            button.setText(text)
            button.setToolTip(tip)
            button.setProperty("kind", "icon")
            button.clicked.connect(fn)
            out.append(button)
        return out

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        if len(value) != len(self.items):
            self._rebuild(len(value))
        for index, (holder, child) in enumerate(self.items):
            child.load(value[index], sub(vanilla, index))
            if self.spec.get("entry") and isinstance(holder, Card):
                holder.set_title(self._title(index, value[index]))
        self.count.setText(f"{len(value)} entr{'y' if len(value) == 1 else 'ies'}")
        self.mark(value, vanilla)

    def _list(self) -> list:
        return copy.deepcopy(list(self.ctx.current(self.path)))

    def _add(self) -> None:
        items = self._list()
        fill = NEW_ENTRIES.get(self.special)
        items.append(fill(self.ctx) if fill else self.ctx.schema.default(self.t.item))
        self.ctx.commit(self.path, items, f"Add {self.label} entry")

    def _remove(self, index: int) -> None:
        items = self._list()
        items.pop(index)
        self.ctx.commit(self.path, items, f"Remove {self.label} #{index + 1}")

    def _duplicate(self, index: int) -> None:
        items = self._list()
        items.insert(index + 1, copy.deepcopy(items[index]))
        self.ctx.commit(self.path, items, f"Duplicate {self.label} #{index + 1}")

    def _move(self, index: int, delta: int) -> None:
        items = self._list()
        target = index + delta
        if 0 <= target < len(items):
            items[index], items[target] = items[target], items[index]
            self.ctx.commit(self.path, items, f"Move {self.label} #{index + 1}")

    def commit_pending(self) -> None:
        for _holder, child in self.items:
            child.commit_pending()


class CompactRowBinding(Binding):
    """A small all-scalar struct on one line: [label editor] [label editor] …"""

    def __init__(self, ctx, path, label, struct_key):
        super().__init__(ctx, path, label)
        self.children: list[Binding] = []
        self.widget = QWidget()
        layout = QHBoxLayout(self.widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for f in ctx.schema.structs[struct_key]:
            fpath = path + (f.name,)
            spec = ctx.spec(fpath, struct_key)
            child = build(ctx, f.type, fpath, spec, struct_key, spec.get("label") or humanize(f.name), f.name)
            tag = QLabel(child.label)
            tag.setObjectName("Faint")
            layout.addWidget(tag)
            stretch = 1 if isinstance(child.widget, RefPicker) else 0
            layout.addWidget(child.widget, stretch)
            self.children.append(child)
        if not any(isinstance(c.widget, RefPicker) for c in self.children):
            layout.addStretch(1)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        for child in self.children:
            child.load(sub(value, child.path[-1]), sub(vanilla, child.path[-1]))
        self.changed = vanilla is MISSING or not records_equal(value, vanilla)

    def commit_pending(self) -> None:
        for child in self.children:
            child.commit_pending()


# -- builder ---------------------------------------------------------------------
SPECIAL_BUILDERS: dict = {}
NEW_ENTRIES: dict = {}  # special widget kind -> fn(ctx) making the entry "+ Add entry" adds
SCALAR_BUILDERS = ("actmap", "quest_type", "quest_reward_type", "talk_script")  # special widgets of single fields


def build_special(ctx, kind: str, path: tuple, struct_key: str, label: str) -> Binding:
    if kind not in SPECIAL_BUILDERS:
        from . import actmap, effects, quests, talk  # noqa: F401  (register builders)
    return SPECIAL_BUILDERS[kind](ctx, path, struct_key, label)


def scalar_widget(ctx, t: FieldType, path: tuple, spec: dict, name: str | None):
    widget_kind = spec.get("widget")
    if t.kind == "int":
        if widget_kind == "f32bits":
            return F32BitsEdit()
        if spec.get("ref"):
            picker = RefPicker(ctx.refs, spec["ref"])
            picker.jump.connect(ctx.on_jump)
            return picker
        if spec.get("enum") is not None:
            return EnumCombo(ctx.knowledge.enum(spec["enum"]))
        is_flag = spec.get("flag")
        if is_flag is None and name and FLAG_NAME.match(name):
            values = ctx.vanilla_values(path)
            is_flag = bool(values) and values <= {0, 1}
        if is_flag:
            return FlagCheck()
        return NumberEdit("int", t.rust, width=120 if t.rust in ("i64", "u32", "u64") else 92)
    if t.kind == "float":
        return NumberEdit("float", t.rust)
    if widget_kind == "multiline":
        return MultiTextEdit()
    if len(path) == 1 and name in SCRIPT_FIELDS.get(ctx.table, ()):
        return ScriptEdit(ctx.on_jump)
    edit = TextEdit()
    edit.setMinimumWidth(180)
    return edit


def build(ctx, t: FieldType, path: tuple, spec: dict, struct_key, label: str, name: str | None) -> Binding:
    widget_kind = spec.get("widget")
    if widget_kind in SCALAR_BUILDERS or (widget_kind and widget_kind in SPECIAL_BUILDERS and not t.is_scalar):
        return build_special(ctx, widget_kind, path, struct_key, label)
    if t.is_scalar:
        binding = ScalarBinding(ctx, path, label, scalar_widget(ctx, t, path, spec, name))
        if t.kind == "string" and widget_kind == "multiline":
            binding.big = True
        if isinstance(binding.widget, RefPicker):
            binding.widget.setMinimumWidth(260)
        if widget_kind == "readonly":
            binding.widget.setEnabled(False)
        return binding
    if t.is_cml:
        return CmlBinding(ctx, path, label, widget_kind == "multiline")
    if t.kind == "struct":
        struct_spec = ctx.knowledge.struct_spec(t.ref)
        if struct_spec.get("widget"):
            return build_special(ctx, struct_spec["widget"], path, t.ref, label)
        return StructBinding(ctx, path, label, t.ref)
    if t.item.kind == "struct" and not t.item.is_cml:
        return StructListBinding(ctx, path, label, t, spec)
    if t.item.is_cml:
        return CmlListBinding(ctx, path, label, t, spec)
    return ListBinding(ctx, path, label, t, spec, struct_key)


class CmlListBinding(Binding):
    """List of localized strings (e.g. multi-page help)."""

    big = True

    def __init__(self, ctx, path, label, t, spec):
        super().__init__(ctx, path, label)
        self.t, self.spec = t, spec
        self.item_label = spec.get("item_label", "Page")
        self.widget = QWidget()
        self.layout = QVBoxLayout(self.widget)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.items: list[tuple[QWidget, CmlBinding]] = []
        self.box = QVBoxLayout()
        self.layout.addLayout(self.box)
        if t.kind == "vec":
            add = QPushButton(f"+ Add {self.item_label.lower()}")
            add.setProperty("kind", "flat")
            add.clicked.connect(self._add)
            bar = QHBoxLayout()
            bar.addWidget(add)
            bar.addStretch(1)
            self.layout.addLayout(bar)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        if len(value) != len(self.items):
            for holder, _ in self.items:
                discard(holder)
            self.items = []
            for index in range(len(value)):
                child = CmlBinding(self.ctx, self.path + (index,), f"{self.label} {index + 1}", self.spec.get("widget") == "multiline")
                card = Card(f"{self.item_label} {index + 1}", object_name="SubCard")
                if self.t.kind == "vec":
                    remove = QToolButton()
                    remove.setText("✕")
                    remove.setProperty("kind", "icon")
                    remove.clicked.connect(lambda _=False, i=index: self._remove(i))
                    card.header.addWidget(remove)
                card.body_layout.addWidget(child.widget)
                self.box.addWidget(card)
                self.items.append((card, child))
        for index, (_card, child) in enumerate(self.items):
            child.load(value[index], sub(vanilla, index))
        self.mark(value, vanilla)

    def _add(self) -> None:
        items = copy.deepcopy(list(self.ctx.current(self.path)))
        items.append(self.ctx.schema.default(self.t.item))
        self.ctx.commit(self.path, items, f"Add {self.label} {self.item_label.lower()}")

    def _remove(self, index: int) -> None:
        items = copy.deepcopy(list(self.ctx.current(self.path)))
        items.pop(index)
        self.ctx.commit(self.path, items, f"Remove {self.label} {self.item_label.lower()}")

    def commit_pending(self) -> None:
        for _card, child in self.items:
            child.commit_pending()


# -- record form -----------------------------------------------------------------
class RecordForm(QWidget):
    def __init__(self, ctx: FormContext, extra_top: list[QWidget] | None = None, columns: int = 2):
        super().__init__()
        self.ctx = ctx
        self.columns = columns
        table = ctx.table
        schema, knowledge = ctx.schema, ctx.knowledge
        self.sections: list[tuple[Card, StructBinding]] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        for widget in extra_top or []:
            layout.addWidget(widget)
        struct_key = schema.table_structs[table]
        all_names = [f.name for f in schema.fields(table)]
        id_field = schema.id_field(table)
        used = {id_field}
        configured = knowledge.table(table).get("sections") or []
        for section in configured:
            names = [n for n in section.get("fields", []) if n in all_names and n not in used]
            if not names:
                continue
            used.update(names)
            self._add_section(layout, section.get("title", "Fields"), names, struct_key, section.get("collapsed", False))
        rest = [n for n in all_names if n not in used and n not in META_FIELDS]
        if rest:
            self._add_section(layout, "Other fields" if configured else "Fields", rest, struct_key, False)
        meta = [n for n in all_names if n in META_FIELDS and n not in used]
        if meta:
            self._add_section(layout, "Metadata", meta, struct_key, True)
        layout.addStretch(1)

    def _add_section(self, layout, title, names, struct_key, collapsed) -> None:
        card = Card(title, collapsed)
        binding = StructBinding(self.ctx, (), title, struct_key, fields=names, columns=self.columns, hide_lone_label=True)
        card.body_layout.addWidget(binding.widget)
        layout.addWidget(card)
        self.sections.append((card, binding))

    def load(self, rid: int) -> None:
        self.ctx.rid = rid
        state = self.ctx.session.state(self.ctx.table, rid)
        if state is None:
            return
        record = state.current
        vanilla = state.vanilla if state.vanilla is not None else MISSING
        for _card, binding in self.sections:
            for child in binding.children:
                key = child.path[-1]
                child.load(sub(record, key), sub(vanilla, key))

    def commit_pending(self) -> None:
        for _card, binding in self.sections:
            binding.commit_pending()
