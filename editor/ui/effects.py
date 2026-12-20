# SPDX-License-Identifier: GPL-3.0-or-later
"""Effect editor shared by evility, gameeffect and itemeffect records.

Meanings come from knowledge/effects.yaml (decoded from Disgaea7.exe) and the
game's own gameeffect_effect / gameeffect_condition tables.
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..textfmt import f32_bits, fnum, render_plain
from .form import MISSING, SPECIAL_BUILDERS, Binding, ListBinding, build, discard, sub
from .widgets import EnumCombo, NumberEdit, RefPicker, set_prop

UNSURE = ("guess", "name")


def unsure(info: dict) -> str:
    return " (?)" if info.get("confidence") in UNSURE else ""


def enum_from(section: dict) -> dict[int, str]:
    return {int(k): f"{v.get('name', k)}{unsure(v)}" for k, v in section.items()}


def arg_specs(info: dict) -> tuple[list[dict], dict | None]:
    args = [a if isinstance(a, dict) else {"name": str(a)} for a in info.get("args", []) or []]
    rest = info.get("rest")
    if isinstance(rest, str):
        rest = {"name": rest}
    return args, rest


def arg_names(info: dict, count: int) -> list[str]:
    args, rest = arg_specs(info)
    names = [a["name"] for a in args[:count]]
    while len(names) < count:
        names.append(rest["name"] if rest else f"[{len(names)}]")
    return names


def describe_value(session, spec: dict, value) -> str:
    """'2' -> 'ATK' for label lists, '142' -> '142 Act Higan 2' for refs."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fnum(value)
    if spec.get("labels"):
        labels = session.knowledge.labels(spec["labels"])
        if 0 <= number < len(labels):
            return labels[number]
    if spec.get("enum") is not None:
        name = session.knowledge.enum(spec["enum"]).get(number)
        return f"{number} {name}" if name else f"{number} (unknown)"
    if spec.get("ref"):
        name = session.label(spec["ref"], number) or session.enum_name(spec["ref"], number)
        return f"{number} {name}" if name else f"{number} (missing)"
    return fnum(value)


def describe_args(session, info: dict, values: list) -> str:
    args, rest = arg_specs(info)
    parts = []
    for index, value in enumerate(values):
        spec = args[index] if index < len(args) else (rest or {"name": f"[{index}]"})
        parts.append(f"{spec['name']} = {describe_value(session, spec, value)}")
    return " · ".join(parts)


class EffectMeta:
    """What the game data + knowledge say about an effect entry."""

    def __init__(self, session):
        self.session = session
        self.k = session.knowledge

    def row(self, effect_type: int) -> dict | None:
        return self.session.get("gameeffect_effect", effect_type)

    def arg_type(self, effect_type: int) -> int:
        row = self.row(effect_type)
        return row.get("argType", 0) if row else 0

    def arg_info(self, effect_type: int) -> dict:
        return self.k.effect_section("arg_types").get(self.arg_type(effect_type), {}) or {}

    def type_arg_text(self, effect_type: int, value: int) -> str:
        info = self.arg_info(effect_type)
        if info.get("ref"):
            return self.session.label(info["ref"], value) or str(value)
        return describe_value(self.session, info, value)

    def value_info(self, value_type: int) -> dict:
        return self.k.effect_section("value_types").get(value_type, {}) or {}

    def value_text(self, value: dict) -> tuple[str, str]:
        """(text for <value 1>, extra explanation)."""
        vtype = value.get("type", 0)
        args = value.get("arg", [])
        info = self.value_info(vtype)
        if vtype == 1 and args:
            return fnum(args[0]), ""
        if vtype == 68 and len(args) > 1:
            return fnum(args[1]), ""
        if info.get("summary"):
            try:
                return "X", "X = " + info["summary"].format(*[fnum(a) for a in args])
            except (IndexError, KeyError):
                pass
        name = info.get("name", f"value type {vtype}")
        return "X", f"X = {name}" + (f" ({', '.join(fnum(a) for a in args)})" if args else "")

    def summary(self, effect: dict) -> str:
        session = self.session
        etype = effect.get("type", 0)
        row = self.row(etype)
        value = effect.get("value", {})
        main, extra = self.value_text(value)
        if row:
            template = session.cml(row.get("effectText", {})) or session.cml(row.get("effectNameText", {}))
            template = template.replace("<value 2><value 1>", "<value 2> <value 1>")
            text = render_plain(template, values={"1": main, "2": self.type_arg_text(etype, effect.get("typeArg", 0))})
        else:
            text = f"Unknown effect {etype}"
        if extra:
            text += f"  —  {extra}"
        cap = f32_bits(value.get("max", 0))
        if cap:
            text += f"  (cap {fnum(round(cap, 4))})"
        target = self.k.effect_section("target_types").get(effect.get("target", {}).get("type"), {})
        if target and effect.get("target", {}).get("type"):
            arg = effect["target"].get("arg", 0)
            text += f"  →  {target.get('name')}" + (f" {arg}" if target.get("arg") else "")
        conds = [c for c in effect.get("cond", []) if c.get("type")]
        if conds:
            names = []
            for i, c in enumerate(conds):
                label = session.label("gameeffect_condition", c["type"]) or str(c["type"])
                cargs = ", ".join(fnum(a) for a in c.get("arg", []))
                prefix = "" if i == 0 else {0: "and ", 1: "or ", 2: "and not ", 3: "or not "}.get(c.get("logic", 0), "")
                if i == 0 and c.get("logic") in (2, 3):
                    prefix = "not "
                names.append(prefix + (f"{label}({cargs})" if cargs else label))
            text += "  —  when " + " ".join(names)
        return text


class EffectBinding(Binding):
    big = True

    def __init__(self, ctx, path: tuple, struct_key: str, label: str):
        super().__init__(ctx, path, label)
        self.struct_key = struct_key
        self.meta = EffectMeta(ctx.session)
        schema = ctx.schema
        knowledge = ctx.knowledge
        self.header_widget = QLabel("")
        self.header_widget.setObjectName("Summary")
        self.header_widget.setWordWrap(True)
        self.card = None

        self.widget = QWidget()
        grid = QGridLayout(self.widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        def label(text, tip=""):
            w = QLabel(text)
            w.setObjectName("FieldLabel")
            w.setToolTip(tip)
            return w

        def hint():
            w = QLabel("")
            w.setObjectName("Hint")
            w.setWordWrap(True)
            return w

        # effect type -------------------------------------------------------------
        self.type_picker = RefPicker(ctx.refs, "gameeffect_effect")
        self.type_picker.jump.connect(ctx.on_jump)
        self.type_picker.committed.connect(lambda v: ctx.commit(self.path + ("type",), v, "Effect type"))
        grid.addWidget(label("Effect", "effect.type → gameeffect_effect row (what the effect does)"), 0, 0, Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(self.type_picker, 0, 1, 1, 3)
        self.info = hint()
        self.info.setTextFormat(Qt.RichText)
        grid.addWidget(self.info, 1, 1, 1, 3)

        # typeArg -------------------------------------------------------------------
        self.arg_label = label("Type arg", "effect.typeArg — what it selects depends on the effect's argType")
        grid.addWidget(self.arg_label, 2, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.arg_stack = QStackedWidget()
        self.arg_widgets: dict[str, QWidget] = {}
        holder = QWidget()
        hl = QHBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.arg_stack)
        self.arg_hint = QLabel("")
        self.arg_hint.setObjectName("Faint")
        self.arg_hint.setWordWrap(True)
        hl.addWidget(self.arg_hint, 1)
        grid.addWidget(holder, 2, 1, 1, 3)

        vstruct = schema.field(struct_key, "value").type.ref
        tstruct = schema.field(struct_key, "target").type.ref
        self.cond_struct = schema.field(struct_key, "cond").type.item.ref

        # value -----------------------------------------------------------------------
        vt_spec = {"enum": enum_from(knowledge.effect_section("value_types"))}
        self.vtype = build(ctx, schema.field(vstruct, "type").type, path + ("value", "type"), vt_spec, vstruct, "Value type", "type")
        self.vtype.widget.setMinimumWidth(300)
        grid.addWidget(label("Value", "value.type — how value.arg becomes the effect's number"), 3, 0, Qt.AlignRight | Qt.AlignVCenter)
        vrow = QWidget()
        vl = QHBoxLayout(vrow)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)
        vl.addWidget(self.vtype.widget)
        max_spec = knowledge.field_spec(ctx.table, path + ("value", "max"), vstruct)
        self.vmax = build(ctx, schema.field(vstruct, "max").type, path + ("value", "max"), max_spec, vstruct, "Max", "max")
        max_label = QLabel("Cap")
        max_label.setObjectName("Faint")
        max_label.setToolTip("value.max — clamps the summed value: > 0 = maximum, < 0 = minimum, 0 = no cap.\n" + max_spec.get("help", ""))
        vl.addStretch(1)
        vl.addWidget(max_label)
        vl.addWidget(self.vmax.widget)
        grid.addWidget(vrow, 3, 1, 1, 3)
        self.vtype_hint = hint()
        grid.addWidget(self.vtype_hint, 4, 1, 1, 3)
        self.vargs = ListBinding(ctx, path + ("value", "arg"), "Values", schema.field(vstruct, "arg").type, {}, vstruct)
        self.vargs.count.hide()
        grid.addWidget(label("Values", "value.arg — the numbers (<effect E A> in help text = arg A of effect E)"), 5, 0, Qt.AlignRight | Qt.AlignTop)
        grid.addWidget(self.vargs.widget, 5, 1, 1, 3)
        self.vargs_hint = hint()
        grid.addWidget(self.vargs_hint, 6, 1, 1, 3)

        # target ---------------------------------------------------------------------------
        tt_spec = {"enum": enum_from(knowledge.effect_section("target_types"))}
        self.ttype = build(ctx, schema.field(tstruct, "type").type, path + ("target", "type"), tt_spec, tstruct, "Target", "type")
        self.ttype.widget.setMinimumWidth(240)
        self.targ = build(ctx, schema.field(tstruct, "arg").type, path + ("target", "arg"), {}, tstruct, "Target range", "arg")
        grid.addWidget(label("Target", "target.type / target.arg — who receives the effect"), 7, 0, Qt.AlignRight | Qt.AlignVCenter)
        trow = QWidget()
        tl = QHBoxLayout(trow)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        tl.addWidget(self.ttype.widget)
        self.targ_label = QLabel("range")
        self.targ_label.setObjectName("Faint")
        tl.addWidget(self.targ_label)
        tl.addWidget(self.targ.widget)
        self.target_hint = QLabel("")
        self.target_hint.setObjectName("Faint")
        self.target_hint.setWordWrap(True)
        tl.addWidget(self.target_hint, 1)
        grid.addWidget(trow, 7, 1, 1, 3)

        # conditions ---------------------------------------------------------------------------
        grid.addWidget(label("Conditions", "cond — evaluated left to right from 'true'; logic joins each one to the result so far"), 8, 0, Qt.AlignRight | Qt.AlignTop)
        self.cond_box = QVBoxLayout()
        self.cond_box.setSpacing(6)
        cond_host = QWidget()
        cv = QVBoxLayout(cond_host)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.addLayout(self.cond_box)
        add = QPushButton("+ Add condition")
        add.setProperty("kind", "flat")
        add.clicked.connect(self._add_cond)
        ab = QHBoxLayout()
        ab.addWidget(add)
        ab.addStretch(1)
        cv.addLayout(ab)
        grid.addWidget(cond_host, 8, 1, 1, 3)
        self.cond_rows: list[CondRow] = []
        grid.setColumnStretch(2, 1)
        self.parts = [self.vtype, self.vmax, self.vargs, self.ttype, self.targ]

    # -- typeArg widget ------------------------------------------------------------------------
    def _arg_widget(self, effect_type: int) -> QWidget:
        info = self.meta.arg_info(effect_type)
        key = f"labels:{info['labels']}" if info.get("labels") else f"ref:{info['ref']}" if info.get("ref") else "num"
        if key not in self.arg_widgets:
            if info.get("labels"):
                widget = EnumCombo(dict(enumerate(self.ctx.knowledge.labels(info["labels"]))))
            elif info.get("ref"):
                widget = RefPicker(self.ctx.refs, info["ref"])
                widget.jump.connect(self.ctx.on_jump)
            else:
                widget = NumberEdit("int", "i32")
            widget.committed.connect(lambda v: self.ctx.commit(self.path + ("typeArg",), v, "Type arg"))
            self.arg_widgets[key] = widget
            self.arg_stack.addWidget(widget)
        widget = self.arg_widgets[key]
        self.arg_stack.setCurrentWidget(widget)
        self.arg_stack.setFixedWidth(340 if isinstance(widget, RefPicker) else 220 if isinstance(widget, EnumCombo) else 92)
        name = info.get("name", "")
        self.arg_hint.setText(f"{name}{unsure(info)}" + (f" — {info['help']}" if info.get("help") else ""))
        return widget

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        session = self.ctx.session
        knowledge = session.knowledge
        etype = value.get("type", 0)
        self.type_picker.set_value(etype)
        row = self.meta.row(etype)
        if row:
            calc = knowledge.effect_section("calc_types").get(row.get("calcType"), {})
            arg_info = self.meta.arg_info(etype)
            parts = [f"<code>{row.get('enumName', '')}</code>",
                     f"combines as <b>{calc.get('name', row.get('calcType'))}</b>",
                     f"typeArg = {arg_info.get('name', row.get('argType'))}"]
            note = knowledge.effect_note(etype).get("help")
            text = " · ".join(parts) + (f"<br>{note}" if note else "")
            self.info.setText(text)
            self.info.setToolTip(calc.get("help", ""))
        else:
            self.info.setText("<span style='color:#f87171'>Not a known gameeffect_effect ID</span>")
        widget = self._arg_widget(etype)
        widget.set_value(value.get("typeArg", 0))
        uses_arg = self.meta.arg_type(etype) != 0 or value.get("typeArg", 0) != 0
        self.arg_label.setEnabled(uses_arg)
        set_prop(self.arg_label, "changed", vanilla is not MISSING and sub(vanilla, "typeArg") != value.get("typeArg"))

        val = value.get("value", {})
        vinfo = self.meta.value_info(val.get("type", 0))
        self.vargs.set_labels(arg_names(vinfo, len(val.get("arg", []))))
        for part in self.parts:
            rel = part.path[len(self.path):]
            v, van = value, vanilla
            for step in rel:
                v, van = sub(v, step), sub(van, step)
            part.load(v, van)
        self.vtype_hint.setText(vinfo.get("help", "") + unsure(vinfo).replace(" (?)", "  (meaning inferred, not confirmed in the exe)"))
        self.vtype_hint.setVisible(bool(self.vtype_hint.text()))
        self.vargs_hint.setText(describe_args(session, vinfo, val.get("arg", [])) if vinfo else "")
        self.vargs_hint.setVisible(bool(self.vargs_hint.text()))

        tinfo = knowledge.effect_section("target_types").get(value.get("target", {}).get("type"), {})
        self.target_hint.setText(tinfo.get("help", ""))
        has_range = bool(tinfo.get("arg")) or value.get("target", {}).get("arg", 0) != 0
        self.targ.widget.setEnabled(has_range)
        self.targ_label.setEnabled(has_range)

        conds = value.get("cond", [])
        if len(conds) != len(self.cond_rows):
            for row_widget in self.cond_rows:
                discard(row_widget.widget)
            self.cond_rows = []
            for index in range(len(conds)):
                row_widget = CondRow(self, index)
                self.cond_box.addWidget(row_widget.widget)
                self.cond_rows.append(row_widget)
        for index, row_widget in enumerate(self.cond_rows):
            row_widget.load(conds[index], sub(sub(vanilla, "cond"), index))
        self.header_widget.setText(self.meta.summary(value))
        self.mark(value, vanilla)

    def _add_cond(self) -> None:
        conds = copy.deepcopy(self.ctx.current(self.path + ("cond",)))
        conds.append(self.ctx.schema.default(self.ctx.schema.type_at(self.ctx.table, self.path + ("cond", 0))))
        self.ctx.commit(self.path + ("cond",), conds, "Add condition")

    def commit_pending(self) -> None:
        self.type_picker.commit()
        for part in self.parts:
            part.commit_pending()
        for row in self.cond_rows:
            row.commit_pending()


class CondRow:
    def __init__(self, effect: EffectBinding, index: int):
        ctx = effect.ctx
        self.effect, self.index = effect, index
        path = effect.path + ("cond", index)
        self.path = path
        cstruct = effect.cond_struct
        schema = ctx.schema
        self.widget = QWidget()
        outer = QVBoxLayout(self.widget)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        layout = QHBoxLayout()
        layout.setSpacing(6)
        outer.addLayout(layout)
        logic_spec = {"enum": enum_from(ctx.knowledge.effect_section("logic"))}
        self.logic = build(ctx, schema.field(cstruct, "logic").type, path + ("logic",), logic_spec, cstruct, "Logic", "logic")
        self.logic.widget.setFixedWidth(118)
        self.logic.widget.setToolTip("How this condition joins the result of the conditions before it")
        layout.addWidget(self.logic.widget)
        self.picker = RefPicker(ctx.refs, "gameeffect_condition")
        self.picker.jump.connect(ctx.on_jump)
        self.picker.committed.connect(lambda v: ctx.commit(path + ("type",), v, "Condition"))
        self.picker.setMinimumWidth(240)
        layout.addWidget(self.picker, 3)
        self.args = ListBinding(ctx, path + ("arg",), "args", schema.field(cstruct, "arg").type, {}, cstruct)
        self.args.count.hide()
        layout.addWidget(self.args.widget, 4)
        remove = QToolButton()
        remove.setText("✕")
        remove.setProperty("kind", "icon")
        remove.setToolTip("Remove condition")
        remove.clicked.connect(self._remove)
        layout.addWidget(remove, 0, Qt.AlignTop)
        self.hint = QLabel("")
        self.hint.setObjectName("Hint")
        self.hint.setWordWrap(True)
        self.hint.setContentsMargins(124, 0, 0, 0)
        outer.addWidget(self.hint)

    def _remove(self) -> None:
        ctx = self.effect.ctx
        conds = copy.deepcopy(ctx.current(self.effect.path + ("cond",)))
        if 0 <= self.index < len(conds):
            conds.pop(self.index)
            ctx.commit(self.effect.path + ("cond",), conds, "Remove condition")

    def load(self, value, vanilla) -> None:
        session = self.effect.ctx.session
        ctype = value.get("type", 0)
        info = session.knowledge.condition_note(ctype)
        args = value.get("arg", [])
        self.picker.set_value(ctype)
        self.args.set_labels(arg_names(info, len(args)))
        self.args.load(args, sub(vanilla, "arg"))
        self.logic.load(value.get("logic", 0), sub(vanilla, "logic"))
        text = info.get("help", "")
        if info.get("confidence") in UNSURE:
            text += "  (meaning inferred from its name only)"
        described = describe_args(session, info, args)
        if described:
            text += f"  —  {described}"
        self.hint.setText(text)
        self.hint.setVisible(bool(text) and ctype != 0)

    def commit_pending(self) -> None:
        self.picker.commit()
        self.args.commit_pending()
        self.logic.commit_pending()


SPECIAL_BUILDERS["effect"] = EffectBinding
