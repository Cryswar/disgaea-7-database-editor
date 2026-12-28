# SPDX-License-Identifier: GPL-3.0-or-later
"""Effect editor shared by evility, gameeffect and itemeffect records.

Meanings come from knowledge/effects.yaml (decoded from Disgaea7.exe), the game's own
gameeffect_effect / gameeffect_condition tables and the records that use each effect
(editor/effect_guide.py). The form only shows the fields that matter for the picked effect;
"Show all fields" brings back the raw ones, and unusual settings always show them.
"""

from __future__ import annotations

import copy
import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..effect_guide import as_int, settings_of, used_conditions
from ..textfmt import f32_bits, fnum, render_plain
from .dialogs import PickRecordDialog
from .form import MISSING, SPECIAL_BUILDERS, Binding, ListBinding, build, discard, sub
from .widgets import EnumCombo, NumberEdit, RefPicker, set_prop

UNSURE = ("guess", "name")
# gameeffect_effect.calcType, in words for the effect's info line
STACKING = {
    0: "Several sources add up.",
    1: "Several sources multiply.",
    2: "Several sources stack with diminishing returns.",
    3: "With several sources, only the last one counts.",
    4: "With several sources, only the highest counts.",
}
CONTROL_WIDTH = 340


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


def arg_options(knowledge, info: dict, count: int) -> list[dict[int, str] | None]:
    """Dropdown options of the arguments that pick from a short label list (stats, elements)."""
    args, _rest = arg_specs(info)
    return [spec_options(knowledge, args[i]) if i < len(args) and args[i].get("labels") else None for i in range(count)]


def fitted_args(info: dict, current: list) -> list:
    """`current` with the number of entries a kind of value uses. The last number (the amount)
    is kept; a stat that has to be added starts as ATK."""
    args, rest = arg_specs(info)
    if not args or len(current) == len(args) or (rest and len(current) > len(args)):
        return current
    fresh = [2.0 if spec.get("labels") == "stats8" else 0.0 for spec in args]
    return [*fresh[:-1], current[-1] if current else 0.0]


def spec_options(knowledge, spec: dict) -> dict[int, str] | None:
    """The fixed options of a spec (choices, enum or label list), or None."""
    if spec.get("choices"):
        return spec["choices"]
    if spec.get("enum") is not None:
        return knowledge.enum(spec["enum"])
    if spec.get("labels"):
        return dict(enumerate(knowledge.labels(spec["labels"])))
    return None


def describe_value(session, spec: dict, value) -> str:
    """'2' -> 'ATK' for label lists, '142' -> '142 Act Higan 2' for refs."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fnum(value)
    if number in (spec.get("choices") or {}):
        return spec["choices"][number]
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
        self.guide = session.effect_guide

    def row(self, effect_type: int) -> dict | None:
        return self.session.get("gameeffect_effect", effect_type)

    def arg_info(self, effect_type: int) -> dict:
        return self.guide.arg_spec(effect_type)

    def type_arg_text(self, effect_type: int, value: int) -> str:
        info = self.arg_info(effect_type)
        if info.get("ref"):
            return self.session.label(info["ref"], value) or str(value)
        options = spec_options(self.k, info)
        if options and value in options:
            return options[value]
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
        if vtype == 69 and len(args) > 1:  # chance + strength (status effects)
            return fnum(args[1]), f"{fnum(args[0])}% chance"
        if info.get("summary"):
            try:
                return "X", "X = " + self.value_summary(info, args)
            except (IndexError, KeyError):
                pass
        name = info.get("name", f"value type {vtype}")
        return "X", f"X = {name}" + (f" ({', '.join(fnum(a) for a in args)})" if args else "")

    def value_summary(self, info: dict, args: list) -> str:
        specs, _rest = arg_specs(info)
        texts = [describe_value(self.session, specs[i], a) if i < len(specs) else fnum(a) for i, a in enumerate(args)]
        return info["summary"].format(*texts)

    def stat_share(self, effect: dict) -> tuple[str, str] | None:
        """For an effect that adds a share of one stat to another: ("DEF + 30% of own ATK",
        the same as a sentence), else None."""
        value = effect.get("value", {})
        info, args = self.value_info(value.get("type", 0)), value.get("arg", [])
        specs, _rest = arg_specs(info)
        if not self.guide.note(effect.get("type", 0)).get("adds") or not info.get("source") or len(args) != len(specs):
            return None
        receiver = self.type_arg_text(effect["type"], effect.get("typeArg", 0))
        index = next(i for i, spec in enumerate(specs) if spec.get("labels"))
        source, percent = describe_value(self.session, specs[index], args[index]), args[-1]
        sign = "−" if percent < 0 else "+"
        size = [*args[:-1], abs(percent)]
        change = "goes down by" if percent < 0 else "goes up by"
        sentence = f"{receiver} {change} {fnum(abs(percent))}% of {info['source']} {source}."
        if receiver != source:
            sentence += f" {source} is only read; it does not change."
        return f"{receiver} {sign} {self.value_summary(info, size)}", sentence

    def summary(self, effect: dict) -> str:
        session = self.session
        etype = effect.get("type", 0)
        row = self.row(etype)
        value = effect.get("value", {})
        main, extra = self.value_text(value)
        share = self.stat_share(effect) if row else None
        if share:
            text, extra = share[0], ""
        elif row:
            template = session.cml(row.get("effectText", {})) or session.cml(row.get("effectNameText", {}))
            template = template.replace("<value 2><value 1>", "<value 2> <value 1>")
            control = self.guide.control(effect) if etype else "number"
            if control in ("choices", "ref"):
                spec = self.guide.value_spec(etype)
                number = as_int(value["arg"][0])
                main = spec["choices"][number] if control == "choices" else session.label(spec["ref"], number) or str(number)
            arg_text = self.type_arg_text(etype, effect.get("typeArg", 0))
            arg_info = self.arg_info(etype)
            if arg_info.get("ref") == "gameeffect" and "<value 2>" not in template and "<value 1>" in template:
                main = arg_text  # "Inflict <value 1>": the game puts the status there
            text = render_plain(template, values={"1": main, "2": arg_text})
            if self.guide.uses_arg(etype) and arg_text not in text:
                text += f" [{arg_text}]"
            unseen = control == "number" and etype and "<value 1>" not in template and value.get("type")
            if (control in ("choices", "ref") and main not in text) or unseen:
                unit = self.guide.value_spec(etype).get("unit", "") if unseen else ""
                text += f": {main}{unit}"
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
        self.type_picker.committed.connect(self._pick_effect)
        grid.addWidget(label("Effect", "effect.type → gameeffect_effect row (what the effect does)"), 0, 0, Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(self.type_picker, 0, 1, 1, 3)
        about = QWidget()
        al = QVBoxLayout(about)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(2)
        self.info = hint()
        self.info.setTextFormat(Qt.RichText)
        al.addWidget(self.info)
        self.used_by = hint()
        al.addWidget(self.used_by)
        tools = QHBoxLayout()
        tools.setSpacing(4)

        def tool(text, tip, slot):
            button = QPushButton(text)
            button.setProperty("kind", "flat")
            button.setToolTip(tip)
            button.clicked.connect(slot)
            tools.addWidget(button)
            return button

        self.examples_button = tool("Examples…", "Records that use this effect; copy the settings of any of them", self._show_examples)
        self.usual_button = tool("Use the usual settings", "Replace the settings below with the ones the game normally uses for this effect\n(conditions are kept)", self._apply_usual)
        self.show_all = QCheckBox("Show all fields")
        self.show_all.setToolTip("Show every field stored in the file, also those this effect does not need")
        self.show_all.toggled.connect(self._reload)
        tools.addWidget(self.show_all)
        tools.addStretch(1)
        al.addLayout(tools)
        grid.addWidget(about, 1, 1, 1, 3)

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
        self.arg_holder = holder
        grid.addWidget(holder, 2, 1, 1, 3)

        # the one control most effects need (switch / dropdown / record) ---------------
        self.simple_label = label("Value", "The effect's number (value.arg[0] of a Fixed value)")
        grid.addWidget(self.simple_label, 3, 0, Qt.AlignRight | Qt.AlignVCenter)
        self.simple_stack = QStackedWidget()
        self.simple_stack.setFixedWidth(CONTROL_WIDTH)
        self.simple_widgets: dict[tuple, QWidget] = {}
        self.simple_hint = QLabel("")
        self.simple_hint.setObjectName("Faint")
        self.simple_hint.setWordWrap(True)
        self.simple_host = QWidget()
        sl = QHBoxLayout(self.simple_host)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.simple_stack)
        sl.addWidget(self.simple_hint, 1)
        grid.addWidget(self.simple_host, 3, 1, 1, 3)

        vstruct = schema.field(struct_key, "value").type.ref
        tstruct = schema.field(struct_key, "target").type.ref
        self.cond_struct = schema.field(struct_key, "cond").type.item.ref

        # value -----------------------------------------------------------------------
        vt_spec = {"enum": enum_from(knowledge.effect_section("value_types"))}
        self.vtype = build(ctx, schema.field(vstruct, "type").type, path + ("value", "type"), vt_spec, vstruct, "Value type", "type")
        self.vtype.widget.setMinimumWidth(300)
        self.vtype.widget.committed.disconnect()
        self.vtype.widget.committed.connect(self._pick_value_type)
        self.vtype_label = label("Value", "value.type — how value.arg becomes the effect's number")
        grid.addWidget(self.vtype_label, 4, 0, Qt.AlignRight | Qt.AlignVCenter)
        vrow = QWidget()
        vl = QHBoxLayout(vrow)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(8)
        vl.addWidget(self.vtype.widget)
        max_spec = knowledge.field_spec(ctx.table, path + ("value", "max"), vstruct)
        self.vmax = build(ctx, schema.field(vstruct, "max").type, path + ("value", "max"), max_spec, vstruct, "Max", "max")
        self.max_label = max_label = QLabel("Cap")
        max_label.setObjectName("Faint")
        max_label.setToolTip("value.max — clamps the summed value: > 0 = maximum, < 0 = minimum, 0 = no cap.\n" + max_spec.get("help", ""))
        vl.addStretch(1)
        vl.addWidget(max_label)
        vl.addWidget(self.vmax.widget)
        self.vrow = vrow
        grid.addWidget(vrow, 4, 1, 1, 3)
        self.vtype_hint = hint()
        grid.addWidget(self.vtype_hint, 5, 1, 1, 3)
        self.vargs = ListBinding(ctx, path + ("value", "arg"), "Values", schema.field(vstruct, "arg").type, {}, vstruct)
        self.vargs.count.hide()
        self.vargs_label = label("Values", "value.arg — the numbers (<effect E A> in help text = arg A of effect E)")
        grid.addWidget(self.vargs_label, 6, 0, Qt.AlignRight | Qt.AlignTop)
        grid.addWidget(self.vargs.widget, 6, 1, 1, 3)
        self.vargs_hint = hint()
        grid.addWidget(self.vargs_hint, 7, 1, 1, 3)

        # target ---------------------------------------------------------------------------
        tt_spec = {"enum": enum_from(knowledge.effect_section("target_types"))}
        self.ttype = build(ctx, schema.field(tstruct, "type").type, path + ("target", "type"), tt_spec, tstruct, "Target", "type")
        self.ttype.widget.setMinimumWidth(240)
        self.targ = build(ctx, schema.field(tstruct, "arg").type, path + ("target", "arg"), {}, tstruct, "Target range", "arg")
        grid.addWidget(label("Target", "target.type / target.arg — who receives the effect"), 8, 0, Qt.AlignRight | Qt.AlignVCenter)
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
        grid.addWidget(trow, 8, 1, 1, 3)

        # conditions ---------------------------------------------------------------------------
        grid.addWidget(label("Conditions", "cond — evaluated left to right from 'true'; logic joins each one to the result so far"), 9, 0, Qt.AlignRight | Qt.AlignTop)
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
        grid.addWidget(cond_host, 9, 1, 1, 3)
        self.cond_rows: list[CondRow] = []
        grid.setColumnStretch(2, 1)
        self._last = (MISSING, MISSING)
        self.parts = [self.vtype, self.vmax, self.vargs, self.ttype, self.targ]

    # -- typeArg widget ------------------------------------------------------------------------
    def _arg_widget(self, effect_type: int) -> QWidget:
        info = self.meta.arg_info(effect_type)
        options = spec_options(self.ctx.knowledge, info)
        key = str(sorted(options.items())) if options else f"ref:{info['ref']}" if info.get("ref") else "num"
        if key not in self.arg_widgets:
            if options:
                widget = EnumCombo(options)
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
        simple = self.guide.uses_arg(effect_type) and not self.show_all.isChecked()
        name = f"{info.get('name', '')}{unsure(info)}"
        self.arg_label.setText(name if simple else "Type arg")
        help_text = info.get("help", "")
        if simple:
            self.arg_hint.setText("" if options else help_text)
        else:
            self.arg_hint.setText(name + (f" — {help_text}" if help_text else ""))
        return widget

    # -- the simple value control ----------------------------------------------------------------
    def _simple_widget(self, control: str, spec: dict) -> QWidget:
        key = (control, {"choices": str(spec.get("choices")), "ref": spec.get("ref")}.get(control))
        if key not in self.simple_widgets:
            if control == "switch":
                widget = QLabel("Active  (on/off effect, no number needed)")
            elif control == "choices":
                widget = EnumCombo(spec["choices"])
            elif control == "amount":
                widget = NumberEdit("float", "f64")
            else:
                widget = RefPicker(self.ctx.refs, spec["ref"])
                widget.jump.connect(self.ctx.on_jump)
            if control != "switch":
                widget.committed.connect(lambda v: self.ctx.commit(self.path + ("value", "arg"), [float(v)], "Value"))
            self.simple_widgets[key] = widget
            self.simple_stack.addWidget(widget)
        widget = self.simple_widgets[key]
        self.simple_stack.setCurrentWidget(widget)
        self.simple_stack.setFixedWidth(110 if control == "amount" else CONTROL_WIDTH)
        return widget

    # -- picking an effect ---------------------------------------------------------------------------
    @property
    def guide(self):
        return self.meta.guide

    def _pick_effect(self, etype: int) -> None:
        current = self.ctx.current(self.path)
        self.ctx.commit(self.path, self.guide.with_type(self.ctx.table, current, etype), "Effect type")

    def _pick_value_type(self, vtype: int) -> None:
        """Change the kind of value and give it as many numbers as that kind needs."""
        value = copy.deepcopy(self.ctx.current(self.path + ("value",)))
        value["type"] = vtype
        value["arg"] = fitted_args(self.meta.value_info(vtype), value.get("arg", []))
        self.ctx.commit(self.path + ("value",), value, "Value type")

    def _apply_usual(self) -> None:
        self.commit_pending()
        current = self.ctx.current(self.path)
        usual = self.guide.defaults(self.ctx.table, current.get("type", 0))
        if usual:
            self.ctx.commit(self.path, {**copy.deepcopy(current), **usual}, "Usual effect settings")

    def _show_examples(self) -> None:
        self.commit_pending()
        current = self.ctx.current(self.path)
        dialog = ExamplesDialog(self.meta, current.get("type", 0), self.widget.window())
        if dialog.exec() != QDialog.Accepted:
            return
        source = dialog.picked().effect
        new = {**copy.deepcopy(current), **self.guide.converted(self.ctx.table, source)}
        if dialog.with_conditions.isChecked():
            new["cond"] = [{"type": c["type"], "arg": [float(a) for a in c.get("arg", [])], "logic": c.get("logic", 0)}
                           for c in source.get("cond") or []]
        self.ctx.commit(self.path, new, "Settings from example")

    def _reload(self, *_args) -> None:
        self.load(*self._last)

    def load(self, value, vanilla) -> None:
        if value is MISSING:
            return
        self._last = (value, vanilla)
        knowledge = self.ctx.knowledge
        guide = self.guide
        etype = value.get("type", 0)
        show_all = self.show_all.isChecked()
        val = value.get("value", {})
        spec = guide.value_spec(etype)
        control = guide.control(value) if etype else "number"
        self.type_picker.set_value(etype)
        self._load_about(value, etype, show_all)

        # typeArg: only when the effect uses it, or something is stored there
        widget = self._arg_widget(etype)
        widget.set_value(value.get("typeArg", 0))
        uses_arg = guide.uses_arg(etype) or value.get("typeArg", 0) != 0
        self.arg_label.setEnabled(uses_arg)
        self.arg_label.setVisible(uses_arg or show_all)
        self.arg_holder.setVisible(uses_arg or show_all)
        set_prop(self.arg_label, "changed", vanilla is not MISSING and sub(vanilla, "typeArg") != value.get("typeArg"))

        # one simple control, or value type + arguments
        fixed = val.get("type") == 1
        if control == "number" and etype and fixed and len(val.get("arg", [])) == 1:
            control = "amount"  # a plain number; the kind of value stays selectable below it
        simple = control != "number" and not show_all
        self.simple_label.setVisible(simple)
        self.simple_host.setVisible(simple)
        if simple:
            widget = self._simple_widget(control, spec)
            if control != "switch":
                widget.set_value(val["arg"][0] if control == "amount" else as_int(val["arg"][0]))
            unit = f" ({spec['unit']})" if control == "amount" and spec.get("unit") else ""
            self.simple_label.setText("State" if control == "switch" else spec["name"] + unsure(spec) + unit)
            set_prop(self.simple_label, "changed", vanilla is not MISSING and sub(vanilla, "value") != val)
            self.simple_hint.setText(spec.get("help", ""))
        blank = etype == 0 and not val.get("type") and not val.get("arg")
        raw = show_all or not (simple or blank)
        kind = raw or (simple and control == "amount")  # whether the kind of value can be picked
        self.vtype_label.setText("Value" if show_all else "Amount is")
        vinfo = self.meta.value_info(val.get("type", 0))
        names = arg_names(vinfo, len(val.get("arg", [])))
        if fixed and names and not show_all:
            unit = f" ({spec['unit']})" if spec.get("unit") else ""
            names[0] = f"{spec['name']}{unsure(spec)}{unit}"
        self.vargs.set_labels(names, arg_options(knowledge, vinfo, len(names)))
        for part in self.parts:
            rel = part.path[len(self.path):]
            v, van = value, vanilla
            for step in rel:
                v, van = sub(v, step), sub(van, step)
            part.load(v, van)
        self.vtype_label.setVisible(kind)
        self.vrow.setVisible(kind)
        self.vargs_label.setVisible(raw)
        self.vargs.widget.setVisible(raw)
        # Fixed values have nothing to cap: show the field only when it is set or can matter.
        show_cap = show_all or not fixed or bool(val.get("max", 0))
        self.max_label.setVisible(show_cap)
        self.vmax.widget.setVisible(show_cap)
        explain = raw and (show_all or not fixed)
        self.vtype_hint.setText(vinfo.get("help", "") + unsure(vinfo).replace(" (?)", "  (meaning inferred, not confirmed in the exe)"))
        self.vtype_hint.setVisible(explain and bool(self.vtype_hint.text()))
        if fixed and not show_all:
            self.vargs_hint.setText(spec.get("help", ""))
            self.vargs_hint.setVisible(raw and bool(self.vargs_hint.text()))
        else:
            share = self.meta.stat_share(value)
            self.vargs_hint.setText(share[1] if share else describe_args(self.ctx.session, vinfo, val.get("arg", [])) if vinfo else "")
            self.vargs_hint.setVisible(explain and bool(self.vargs_hint.text()))

        tinfo = knowledge.effect_section("target_types").get(value.get("target", {}).get("type"), {})
        self.target_hint.setText(tinfo.get("help", ""))
        has_range = bool(tinfo.get("arg")) or value.get("target", {}).get("arg", 0) != 0
        for part_widget in (self.targ.widget, self.targ_label):
            part_widget.setEnabled(has_range)
            part_widget.setVisible(has_range or show_all)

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

    def _load_about(self, value: dict, etype: int, show_all: bool) -> None:
        """The lines under the effect picker: what it does, who uses it, buttons."""
        guide = self.guide
        row = self.meta.row(etype)
        examples = guide.vanilla_examples(etype) if etype else []
        if row:
            calc = self.ctx.knowledge.effect_section("calc_types").get(row.get("calcType"), {})
            lines = []
            if show_all:
                lines.append(" · ".join([f"<code>{html.escape(row.get('enumName', ''))}</code>",
                                         f"combines as <b>{calc.get('name', row.get('calcType'))}</b>",
                                         f"typeArg = {html.escape(str(self.meta.arg_info(etype).get('name', row.get('argType'))))}"]))
            if guide.is_unusual(value):
                lines.append("These settings are not the usual kind for this effect, so the stored fields are shown.")
            spec = guide.value_spec(etype)
            on_off = spec.get("switch") or (spec.get("choices") and row.get("calcType") == 0)
            stacking = STACKING.get(row.get("calcType"), "") if etype and not on_off else ""
            text = " ".join(t for t in (guide.note(etype).get("help", ""), stacking) if t)
            if text:
                lines.append(html.escape(text))
            self.info.setText("<br>".join(lines))
            self.info.setToolTip(f"{row.get('enumName', '')}\n{calc.get('help', '')}".strip())
        else:
            self.info.setText("<span style='color:#f87171'>Not a known gameeffect_effect ID</span>")
            self.info.setToolTip("")
        self.info.setVisible(bool(self.info.text()))
        names = list(dict.fromkeys(n for e in examples if (n := guide.example_name(e))))
        if names:
            more = f" and {len(names) - 4} more" if len(names) > 4 else ""
            self.used_by.setText("Used by " + ", ".join(names[:4]) + more)
        else:
            self.used_by.setText("No record in the unmodded game uses this effect." if row and etype else "")
        self.used_by.setVisible(bool(self.used_by.text()))
        self.examples_button.setVisible(bool(row and etype))
        usual = guide.defaults(self.ctx.table, etype)
        self.usual_button.setVisible(usual is not None and settings_of(usual) != settings_of(value))

    def _add_cond(self) -> None:
        conds = copy.deepcopy(self.ctx.current(self.path + ("cond",)))
        conds.append(self.ctx.schema.default(self.ctx.schema.type_at(self.ctx.table, self.path + ("cond", 0))))
        self.ctx.commit(self.path + ("cond",), conds, "Add condition")

    def commit_pending(self) -> None:
        self.type_picker.commit()
        for widget in (self.arg_stack.currentWidget(), self.simple_stack.currentWidget() if self.simple_host.isVisibleTo(self.widget) else None):
            if hasattr(widget, "commit"):
                widget.commit()
        for part in self.parts:
            part.commit_pending()
        for row in self.cond_rows:
            row.commit_pending()


class ExamplesDialog(PickRecordDialog):
    """Every record that uses an effect, with its help text; one can be copied."""

    def __init__(self, meta: EffectMeta, etype: int, parent=None):
        guide = meta.guide
        self.examples = guide.mod_examples(etype)
        changed = {(e.table, e.rid) for e in self.examples}
        self.examples += [e for e in guide.vanilla_examples(etype) if (e.table, e.rid) not in changed]
        kinds = {"evility": "Evility", "gameeffect": "Status", "itemeffect": "Item effect"}
        rows = []
        for example in self.examples:
            name = f"{guide.example_name(example) or '(no name)'}  ({kinds[example.table]} {example.rid}{', this mod' if example.from_mod else ''})"
            rows.append((name, guide.example_text(example), meta.summary(example.effect)))
        self.with_conditions = QCheckBox("Also copy its conditions (replaces the ones you have)")
        title = f"Records using effect {etype} · {meta.session.label('gameeffect_effect', etype)}"
        super().__init__(title, ["Record", "Description", "This effect's settings"], rows, "Use these settings", parent, self.with_conditions)

    def _current_changed(self, *_args) -> None:
        super()._current_changed()
        example = self.picked()
        self.with_conditions.setEnabled(example is not None and bool(used_conditions(example.effect)))

    def picked(self):
        row = self.picked_row()
        return None if row is None else self.examples[row]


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
        self.args.set_labels(arg_names(info, len(args)), arg_options(session.knowledge, info, len(args)))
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
