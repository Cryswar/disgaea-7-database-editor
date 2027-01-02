# SPDX-License-Identifier: GPL-3.0-or-later
"""Right-hand pane: header, form, JSON preview, references and notes for one record."""

from __future__ import annotations

import html
import json

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..reid import can_change
from ..schema import path_text
from ..textfmt import render_html
from .form import FormContext, RecordForm
from .widgets import Card, Chip, set_prop

HELP_FIELDS = ("help", "helpText", "description")


class PreviewCard(Card):
    """Live rendering of the record's help text(s) with placeholders filled in."""

    def __init__(self, session, table: str):
        super().__init__("Preview")
        self.session, self.table = session, table
        self.label = QLabel()
        self.label.setObjectName("Preview")
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.RichText)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body_layout.addWidget(self.label)
        self.effects = QLabel()
        self.effects.setObjectName("Hint")
        self.effects.setWordWrap(True)
        self.effects.setTextFormat(Qt.RichText)
        self.body_layout.addWidget(self.effects)

    @staticmethod
    def applies(session, table: str) -> bool:
        names = {f.name for f in session.schema.fields(table)}
        return bool(names & set(HELP_FIELDS)) or "effect" in names

    def load(self, record: dict) -> None:
        session = self.session
        name = session.cml(record.get("name", {})) if isinstance(record.get("name"), dict) else ""
        parts = []
        for key in HELP_FIELDS:
            value = record.get(key)
            if isinstance(value, dict):
                parts.append(render_html(session.cml(value), record))
            elif isinstance(value, list):
                parts.extend(render_html(session.cml(v), record) for v in value if isinstance(v, dict))
        title = f"<b>{name}</b><br>" if name else ""
        self.label.setText(title + ("<br>".join(p for p in parts if p) or "<i>No description</i>"))
        effects = record.get("effect")
        if isinstance(effects, list) and effects and isinstance(effects[0], dict) and "typeArg" in effects[0]:
            from .effects import EffectMeta

            meta = EffectMeta(session)
            lines = [f"{i + 1}. {meta.summary(e)}" for i, e in enumerate(effects)]
            self.effects.setText("<br>".join(lines))
            self.effects.setVisible(True)
        elif self.table == "quest":
            lines = [f"<b>{html.escape(title)}:</b> {html.escape(text)}" for title, text in session.quest_guide.overview(record)]
            self.effects.setText("<br>".join(lines))
            self.effects.setVisible(True)
        else:
            self.effects.setVisible(False)


class EditorPanel(QWidget):
    jumpRequested = Signal(str, object)
    status = Signal(str)

    def __init__(self, session, refs, parent=None):
        super().__init__(parent)
        self.setObjectName("EditorPane")
        self.session, self.refs = session, refs
        self.table: str | None = None
        self.rid: int | None = None
        self.forms: dict[str, tuple[RecordForm, PreviewCard | None, QScrollArea]] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 8)
        layout.setSpacing(8)

        # header
        header = QHBoxLayout()
        self.header_icon = QLabel()
        self.header_icon.setFixedSize(52, 52)
        self.header_icon.setAlignment(Qt.AlignCenter)
        self.header_icon.setVisible(False)
        header.addWidget(self.header_icon, 0, Qt.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel("Pick a record")
        self.title.setObjectName("RecordTitle")
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.sub = QLabel("")
        self.sub.setObjectName("RecordSub")
        self.sub.setTextInteractionFlags(Qt.TextSelectableByMouse)
        chips = QHBoxLayout()
        chips.setSpacing(6)
        self.chip_status = Chip()
        self.chip_dirty = Chip()
        self.chip_files = QLabel("")
        self.chip_files.setObjectName("Faint")
        chips.addWidget(self.chip_status)
        chips.addWidget(self.chip_dirty)
        chips.addWidget(self.chip_files)
        chips.addStretch(1)
        titles.addWidget(self.title)
        titles.addWidget(self.sub)
        titles.addLayout(chips)
        header.addLayout(titles, 1)
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.btn_clone = QPushButton("Clone…")
        self.btn_clone.setToolTip("Create a new record from this one (Ctrl+D)")
        self.btn_change_id = QPushButton("Change ID…")
        self.btn_revert = QPushButton("Revert to vanilla")
        self.btn_revert.setToolTip("Load the vanilla values (save to remove this record from the mod)")
        self.btn_delete = QPushButton("Delete from mod")
        self.btn_delete.setProperty("kind", "danger")
        self.btn_discard = QPushButton("Discard")
        self.btn_discard.setToolTip("Drop unsaved changes to this record")
        self.btn_save = QPushButton("Save")
        self.btn_save.setProperty("kind", "primary")
        self.btn_save.setToolTip("Save this record to the mod (Ctrl+S)")
        for button in (self.btn_clone, self.btn_change_id, self.btn_revert, self.btn_delete, self.btn_discard, self.btn_save):
            buttons.addWidget(button)
        header.addLayout(buttons)
        layout.addLayout(header)

        self.banner_box = QFrame()
        self.banner_box.setObjectName("Banner")
        bl = QHBoxLayout(self.banner_box)
        bl.setContentsMargins(10, 6, 10, 6)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(self.banner, 1)
        self.btn_repair = QPushButton("Repair record")
        self.btn_repair.setToolTip("Add missing fields (default values), turn 0.0-style floats in whole-number fields into ints, pad short fixed lists")
        self.btn_repair.clicked.connect(lambda: self.rid is not None and self.session.repair(self.table, self.rid))
        bl.addWidget(self.btn_repair, 0, Qt.AlignTop)
        self.banner_box.setVisible(False)
        layout.addWidget(self.banner_box)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        layout.addWidget(self.tabs, 1)
        self.form_stack = QStackedWidget()
        self.empty = QLabel("Select a table on the left, then a record.")
        self.empty.setObjectName("Muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.form_stack.addWidget(self.empty)
        self.tabs.addTab(self.form_stack, "Editor")

        # JSON
        json_page = QWidget()
        jl = QVBoxLayout(json_page)
        jl.setContentsMargins(0, 8, 0, 0)
        jbar = QHBoxLayout()
        self.json_mode = QComboBox()
        self.json_mode.addItems(["Current record", "Vanilla record", "What saving writes"])
        self.json_mode.currentIndexChanged.connect(self._refresh_json)
        jbar.addWidget(self.json_mode)
        self.json_path = QLabel("")
        self.json_path.setObjectName("Faint")
        self.json_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        jbar.addWidget(self.json_path, 1)
        self.btn_json_revert = QPushButton("Revert text")
        self.btn_json_revert.setToolTip("Throw away your text edits and show the record again")
        self.btn_json_revert.clicked.connect(self._json_revert)
        self.btn_json_apply = QPushButton("Apply JSON")
        self.btn_json_apply.setProperty("kind", "primary")
        self.btn_json_apply.setToolTip("Replace the record with this JSON (undoable; nothing is written until you Save)")
        self.btn_json_apply.clicked.connect(self._json_apply)
        jbar.addWidget(self.btn_json_revert)
        jbar.addWidget(self.btn_json_apply)
        jl.addLayout(jbar)
        self.json_view = QPlainTextEdit()
        self.json_view.textChanged.connect(self._json_text_changed)
        self._json_edited = False
        self._json_loading = False
        mono = QFont("Cascadia Mono")
        if not mono.exactMatch():
            mono = QFont("Consolas")
        mono.setPointSizeF(9.5)
        self.json_view.setFont(mono)
        self.json_view.setLineWrapMode(QPlainTextEdit.NoWrap)
        jl.addWidget(self.json_view, 1)
        self.tabs.addTab(json_page, "JSON")

        # used by
        used = QWidget()
        ul = QVBoxLayout(used)
        ul.setContentsMargins(0, 8, 0, 0)
        self.used_hint = QLabel("")
        self.used_hint.setObjectName("Hint")
        ul.addWidget(self.used_hint)
        self.used_tree = QTreeWidget()
        self.used_tree.setHeaderLabels(["Table", "Record", "Field"])
        self.used_tree.setRootIsDecorated(False)
        self.used_tree.setAlternatingRowColors(True)
        self.used_tree.itemDoubleClicked.connect(self._used_jump)
        self.used_tree.setColumnWidth(0, 140)
        self.used_tree.setColumnWidth(1, 360)
        ul.addWidget(self.used_tree, 1)
        self.tabs.addTab(used, "Used by")

        # notes
        notes = QWidget()
        nl = QVBoxLayout(notes)
        nl.setContentsMargins(0, 8, 0, 0)
        hint = QLabel("Personal notes for this record (stored in knowledge/notes.yaml, never written to the mod).")
        hint.setObjectName("Hint")
        nl.addWidget(hint)
        self.notes = QPlainTextEdit()
        nl.addWidget(self.notes, 1)
        self._notes_timer = QTimer(self)
        self._notes_timer.setSingleShot(True)
        self._notes_timer.setInterval(600)
        self._notes_timer.timeout.connect(self._save_notes)
        self.notes.textChanged.connect(self._notes_timer.start)
        self.tabs.addTab(notes, "Notes")
        self.tabs.currentChanged.connect(lambda _i: self._refresh_tabs())

        self.btn_save.clicked.connect(self.save)
        self.btn_discard.clicked.connect(lambda: self.rid is not None and self.session.discard(self.table, self.rid))
        self.btn_revert.clicked.connect(lambda: self.rid is not None and self.session.revert_to_vanilla(self.table, self.rid))
        self.btn_delete.clicked.connect(self._delete)
        session.recordChanged.connect(self._record_changed)
        if getattr(refs, "icons", None) is not None:
            refs.icons.iconReady.connect(lambda icon_id: self._show_header_icon(icon_id))
        session.loaded.connect(self._reset)
        self._set_enabled(False)

    # -- showing -------------------------------------------------------------------
    def _reset(self) -> None:
        for form, preview, scroll in self.forms.values():
            self.form_stack.removeWidget(scroll)
            scroll.deleteLater()
        self.forms.clear()
        self.table = self.rid = None
        self.form_stack.setCurrentWidget(self.empty)
        self.title.setText("Pick a record")
        self.sub.setText("")
        self.chip_status.set("", "info")
        self.chip_dirty.set("", "info")
        self.chip_files.setText("")
        self.banner_box.setVisible(False)
        self.header_icon.setVisible(False)
        self._set_enabled(False)

    def _form_for(self, table: str):
        if table not in self.forms:
            ctx = FormContext(self.session, self.refs, table, self.jumpRequested.emit, self.languages())
            preview = PreviewCard(self.session, table) if PreviewCard.applies(self.session, table) else None
            form = RecordForm(ctx, [preview] if preview else None)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            inner = QWidget()
            il = QVBoxLayout(inner)
            il.setContentsMargins(0, 10, 12, 20)
            il.addWidget(form)
            scroll.setWidget(inner)
            self.form_stack.addWidget(scroll)
            self.forms[table] = (form, preview, scroll)
        return self.forms[table]

    def languages(self) -> tuple[str, ...]:
        from ..env import LANGUAGES

        first = self.session.language
        return (first, *[l for l in LANGUAGES if l != first])

    def show_record(self, table: str, rid: int) -> None:
        self.commit_pending()
        if self.table == table and self.rid == rid:
            return
        self._save_notes()
        self._json_edited = False
        same_table = self.table == table
        self.table, self.rid = table, rid
        form, preview, scroll = self._form_for(table)
        self.form_stack.setCurrentWidget(scroll)
        if not same_table:
            scroll.verticalScrollBar().setValue(0)
        self._set_enabled(True)
        self._load()
        self.notes.blockSignals(True)
        self.notes.setPlainText(self.session.knowledge.user_note(table, rid))
        self.notes.blockSignals(False)

    def _load(self) -> None:
        if self.table is None or self.rid is None:
            return
        state = self.session.state(self.table, self.rid)
        if state is None:
            self._reset()
            return
        form, preview, _scroll = self.forms[self.table]
        form.load(self.rid)
        if preview:
            preview.load(state.current)
        self._refresh_header()
        self._refresh_tabs()

    def _header_icon_id(self) -> int | None:
        if self.table == "icon":
            return self.rid
        record = self.session.get(self.table, self.rid) or {}
        for key in ("icon", "iconID", "effectIconId"):
            spec = self.session.knowledge.field_spec(self.table, (key,))
            if spec.get("ref") == "icon" and isinstance(record.get(key), int) and record[key] > 0:
                return record[key]
        return None

    def _show_header_icon(self, ready_id: int | None = None) -> None:
        icons = getattr(self.refs, "icons", None)
        icon_id = self._header_icon_id() if self.table else None
        if icons is None or icon_id is None:
            self.header_icon.setVisible(False)
            return
        if ready_id is not None and ready_id != icon_id:
            return
        pix = icons.pixmap(icon_id, 48)
        self.header_icon.setVisible(pix is not None)
        if pix is not None:
            self.header_icon.setPixmap(pix)
            self.header_icon.setToolTip(f"Icon {icon_id}: {icons.describe(icon_id)}")

    def _refresh_header(self) -> None:
        session, table, rid = self.session, self.table, self.rid
        self._show_header_icon()
        state = session.state(table, rid)
        label = session.label(table, rid)
        enum = session.enum_name(table, rid)
        if table == "talk":
            label = session.talk_guide.title(rid, 46)  # starts with dialogue: keep the header short
        self.title.setText(label or enum or f"{table} #{rid}")
        self.sub.setText(f"{session.knowledge.title(table)}  ·  #{rid}" + (f"  ·  {enum}" if enum else ""))
        status_text = {"vanilla": "Vanilla", "modded": f"In {session.mod.name}", "new": "New record"}[state.status]
        if state.status == "new" and state.saved is None:
            status_text = "New (not saved yet)"
        self.chip_status.set(status_text, state.status)
        self.chip_dirty.set("Unsaved changes" if state.dirty else "", "dirty")
        files = session.mod_files(table, rid)
        self.chip_files.setText("  ".join(f.path.name for f in files))
        self.chip_files.setToolTip("\n".join(str(f.path) for f in files))
        self.btn_save.setEnabled(state.dirty)
        self.btn_discard.setEnabled(state.dirty)
        self.btn_revert.setEnabled(state.vanilla is not None and state.status == "modded" or (state.vanilla is not None and state.dirty))
        self.btn_delete.setEnabled(state.saved is not None)
        reason = can_change(session, table, rid)
        self.btn_change_id.setEnabled(reason is None)
        self.btn_change_id.setToolTip(reason or "Give this record another ID and update everything in this mod that uses it")
        self.btn_delete.setText("Delete record" if state.vanilla is None else "Remove from mod")
        problems = [(p, m) for p, m in session.problems(table, rid) if "unknown field" not in m]
        file_errors = [f"{f.path.name}: {f.error}" for f in files if f.error]
        lines = [f"⚠ {path_text(p)}: {m}" for p, m in problems[:8]] + [f"⚠ {e}" for e in file_errors]
        warnings = session.warnings(table, rid)
        self.banner.setText("\n".join(lines + [f"⚠ {w}" for w in warnings]))
        self.banner_box.setVisible(bool(lines or warnings))
        set_prop(self.banner_box, "level", "error" if lines else ("warning" if warnings else ""))
        self.btn_repair.setVisible(any(("missing field" in m or "needs exactly" in m or "whole number" in m) for _p, m in problems))

    def _refresh_tabs(self) -> None:
        index = self.tabs.currentIndex()
        if index == 1:
            self._refresh_json()
        elif index == 2:
            self._refresh_used()

    def _refresh_json(self) -> None:
        if self.table is None:
            return
        state = self.session.state(self.table, self.rid)
        if state is None:
            return
        mode = self.json_mode.currentIndex()
        if mode == 0 and self._json_edited:
            return  # keep the user's unapplied text
        self._set_json_edited(False)
        self.json_view.setReadOnly(mode != 0)
        self.btn_json_apply.setVisible(mode == 0)
        self.btn_json_revert.setVisible(mode == 0)
        self.json_path.setText("Editable — change the text, then Apply JSON." if mode == 0 else "")
        if mode == 0:
            value = state.current
        elif mode == 1:
            value = state.vanilla if state.vanilla is not None else "(not a vanilla record)"
        else:
            plan = self.session.mod.plan_save(self.table, self.rid, state.current)
            removing = [p.name for p in plan["remove"]]
            if not plan["writes"] and not removing and state.saved is not None:
                value = "(nothing to write — the files already say this)"
                self.json_path.setText(", ".join(f.path.name for f in self.session.mod_files(self.table, self.rid)))
            elif not plan["writes"]:
                value = "(nothing to write — identical to vanilla" + (f"; would remove {', '.join(removing)})" if removing else ")")
            else:
                value = plan["writes"][0][1] if len(plan["writes"]) == 1 else {p.name: body for p, body in plan["writes"]}
                note = ", ".join(str(p) for p, _body in plan["writes"])
                if removing:
                    note += f"   (and remove {', '.join(removing)})"
                self.json_path.setText(note)
        text = value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)
        self._json_loading = True
        self.json_view.setPlainText(text)
        self._json_loading = False

    def _json_text_changed(self) -> None:
        if not self._json_loading and self.json_mode.currentIndex() == 0:
            self._set_json_edited(True)

    def _set_json_edited(self, edited: bool) -> None:
        self._json_edited = edited
        self.btn_json_apply.setEnabled(edited)
        self.btn_json_revert.setEnabled(edited)
        if edited:
            self.json_path.setText("Edited — Apply JSON to use this text, or Revert text.")

    def _json_revert(self) -> None:
        self._set_json_edited(False)
        self._refresh_json()

    def _json_apply(self) -> None:
        if self.table is None:
            return
        try:
            value = json.loads(self.json_view.toPlainText())
        except json.JSONDecodeError as error:
            self.json_path.setText(f"Not valid JSON: line {error.lineno}, column {error.colno}: {error.msg}")
            cursor = self.json_view.textCursor()
            cursor.setPosition(min(error.pos, len(self.json_view.toPlainText())))
            self.json_view.setTextCursor(cursor)
            self.json_view.setFocus()
            return
        if not isinstance(value, dict):
            self.json_path.setText("The record must be a JSON object { ... }.")
            return
        id_field = self.session.id_field(self.table)
        if value.get(id_field) != self.rid:
            self.json_path.setText(f"{id_field} must stay {self.rid} (use Change ID… or Clone…).")
            return
        self._set_json_edited(False)
        self.session.replace_record(self.table, self.rid, value, f"Edit JSON of {self.table} #{self.rid}")
        problems = [m for _p, m in self.session.problems(self.table, self.rid) if "unknown field" not in m]
        self._refresh_json()
        if problems:
            self.json_path.setText(f"Applied, but {len(problems)} problem(s) remain — see the banner above. Saving is blocked until fixed.")
        else:
            self.json_path.setText("Applied. Save to write it to the mod.")

    def _refresh_used(self) -> None:
        self.used_tree.clear()
        if self.table is None:
            return
        refs = self.session.referrers(self.table, self.rid)
        self.used_hint.setText(f"{len(refs)} reference(s) to {self.table} #{self.rid}. Double-click to open." if refs else
                               "Nothing references this record (only fields with known references are indexed).")
        for table, rid, field in refs[:2000]:
            item = QTreeWidgetItem([self.session.knowledge.title(table), self.session.ref_text(table, rid), field])
            item.setData(0, Qt.UserRole, (table, rid))
            self.used_tree.addTopLevelItem(item)

    def _used_jump(self, item, _column) -> None:
        table, rid = item.data(0, Qt.UserRole)
        self.jumpRequested.emit(table, rid)

    def _record_changed(self, table: str, rid: int) -> None:
        if table == self.table and rid == self.rid:
            self._load()

    def _set_enabled(self, enabled: bool) -> None:
        for button in (self.btn_clone, self.btn_change_id, self.btn_revert, self.btn_delete, self.btn_discard, self.btn_save):
            button.setEnabled(enabled)
        self.notes.setEnabled(enabled)

    def _save_notes(self) -> None:
        if self.table is None or self.rid is None:
            return
        text = self.notes.toPlainText()
        if text != self.session.knowledge.user_note(self.table, self.rid):
            self.session.knowledge.set_user_note(self.table, self.rid, text)

    # -- actions -------------------------------------------------------------------------
    def commit_pending(self) -> None:
        if self.table in self.forms:
            self.forms[self.table][0].commit_pending()

    def save(self) -> None:
        self.commit_pending()
        if self.table is None:
            return
        report = self.session.save([(self.table, self.rid)])
        self._report(report)

    def _report(self, report) -> None:
        if not report.ok:
            QMessageBox.warning(self, "Not saved", "Nothing was written:\n\n" + "\n".join(report.errors[:30]))
            return
        parts = [f"Saved {p.split(chr(92))[-1]}" for _t, _r, p in report.saved] + [f"Removed {r.split(chr(92))[-1]}" for r in report.removed]
        self.status.emit("; ".join(parts) or "Nothing to save")

    def _delete(self) -> None:
        state = self.session.state(self.table, self.rid)
        if state is None or state.saved is None:
            return
        files = "\n".join(f.path.name for f in self.session.mod_files(self.table, self.rid))
        what = "delete this new record" if state.vanilla is None else "remove this record's overrides (it goes back to vanilla)"
        answer = QMessageBox.question(
            self, "Remove from mod",
            f"This will {what}.\n\nFiles removed from {self.session.mod.name} (a backup copy is kept):\n{files}",
        )
        if answer == QMessageBox.Yes:
            report = self.session.delete_from_mod(self.table, self.rid)
            self._report(report)
