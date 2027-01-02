# SPDX-License-Identifier: GPL-3.0-or-later
"""Scripts workspace (Ctrl+4): read the game's Lua scripts and replace them in the mod."""

from __future__ import annotations

import difflib
import html
import os
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QObject, QRunnable, QSortFilterProxyModel, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QBrush, QFont, QGuiApplication, QKeySequence, QShortcut, QTextDocument
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableView,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..scripts import CATEGORIES, NAME, SCRIPT, ModScript, ModScripts, ScriptLibrary, category, check_syntax, script_usage
from .code_edit import CodeEdit, DiffHighlighter, code_document, document_text
from .record_list import status_icon
from .theme import qcolor
from .widgets import Chip, set_prop

USAGE_WORDS = {"act": "Skill", "stage": "Stage", "demo": "Cutscene trigger", "character": "Character", "ai": "AI", "talk": "Talk"}
STATUS_WORDS = {"vanilla": "Game", "modded": "Replaced", "new": "New"}
LINKS = 12


@dataclass
class ScriptDoc:
    """A script open for editing."""

    name: str
    document: QTextDocument
    base: ModScript | None  # the file it was read from; None = not saved yet
    conflict: bool = False  # another program changed the file meanwhile

    @property
    def dirty(self) -> bool:
        return self.base is None or self.base.compiled or self.document.isModified()

    @property
    def text(self) -> str:
        return document_text(self.document)


class _Signals(QObject):
    done = Signal(object, str)


class _LoadJob(QRunnable):
    def __init__(self, library: ScriptLibrary, signals: _Signals):
        super().__init__()
        self.library, self.signals = library, signals

    def run(self) -> None:
        error = ""
        try:
            self.library.load()
        except Exception as exc:  # noqa: BLE001 - shown in the workspace
            error = str(exc) or traceback.format_exc(limit=2)
        try:
            self.signals.done.emit(self.library, error)
        except RuntimeError:
            pass  # the window was closed meanwhile


class ScriptModel(QAbstractTableModel):
    HEADERS = ("Script", "Used by")

    def __init__(self, workspace: "ScriptsWorkspace"):
        super().__init__(workspace)
        self.workspace = workspace
        self.names: list[str] = []
        self.rows: dict[str, int] = {}

    def refresh(self) -> None:
        names = sorted(self.workspace.all_names())
        if names == self.names:
            if names:
                self.dataChanged.emit(self.index(0, 0), self.index(len(names) - 1, 1))
            return
        self.beginResetModel()
        self.names = names
        self.rows = {name: row for row, name in enumerate(names)}
        self.endResetModel()

    def touch(self, name: str) -> None:
        row = self.rows.get(name)
        if row is not None:
            self.dataChanged.emit(self.index(row, 0), self.index(row, 1))

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.names)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else 2

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEADERS[section]
        if orientation == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return Qt.AlignLeft | Qt.AlignVCenter
        return None

    def data(self, index, role=Qt.DisplayRole):
        name = self.names[index.row()]
        if role == Qt.DisplayRole:
            return name if index.column() == 0 else self.workspace.usage_text(name)
        if role == Qt.ToolTipRole:
            return f"{name}\n{self.workspace.usage_text(name)}".strip()
        if index.column() == 0 and role == Qt.DecorationRole:
            return status_icon("dirty" if self.workspace.is_dirty(name) else self.workspace.status_of(name))
        if index.column() == 0 and role == Qt.FontRole and self.workspace.is_dirty(name):
            font = QFont()
            font.setItalic(True)
            return font
        if index.column() == 1 and role == Qt.ForegroundRole:
            return QBrush(qcolor("muted"))
        return None


class ScriptFilter(QSortFilterProxyModel):
    def __init__(self, workspace: "ScriptsWorkspace"):
        super().__init__(workspace)
        self.workspace = workspace
        self.words: list[str] = []
        self.inside: set[str] = set()  # scripts whose text contains what was typed
        self.category = self.state = "all"

    def apply(self, text: str, inside: set[str], category_id: str, state: str) -> None:
        self.words, self.inside, self.category, self.state = text.casefold().split(), inside, category_id, state
        self.invalidate()

    def filterAcceptsRow(self, row: int, _parent) -> bool:
        workspace, name = self.workspace, self.sourceModel().names[row]
        if self.category != "all" and category(name) != self.category:
            return False
        if self.state == "mod" and workspace.status_of(name) == "vanilla":
            return False
        if self.state == "unsaved" and not workspace.is_dirty(name):
            return False
        if not self.words or name in self.inside:
            return True
        text = f"{name} {workspace.usage_text(name)}".casefold()
        return all(word in text for word in self.words)


class CompareDialog(QDialog):
    def __init__(self, name: str, original: str, mine: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{name}: this mod compared with the game")
        self.resize(1000, 700)
        layout = QVBoxLayout(self)
        lines = list(difflib.unified_diff(original.splitlines(), mine.splitlines(), "game", "this mod", lineterm="", n=4))[2:]
        label = QLabel("Red lines (-) are only in the game's version, green lines (+) only in this mod's."
                       if lines else "Both versions are the same.")
        layout.addWidget(label)
        self.view = CodeEdit()
        document = code_document("\n".join(lines), self)
        document.highlighter.setDocument(None)
        document.highlighter = DiffHighlighter(document)
        self.view.show_document(document, True)
        layout.addWidget(self.view, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class ScriptsWorkspace(QWidget):
    status = Signal(str)
    jumpRequested = Signal(str, object)
    dirtyChanged = Signal()
    scriptShown = Signal(str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.library: ScriptLibrary | None = None
        self.mod: ModScripts | None = None
        self.docs: dict[str, ScriptDoc] = {}
        self.current: str | None = None
        self.usage: dict[str, list[tuple[str, int, str]]] = {}
        self._usage_stale = True
        self._usage_text: dict[str, str] = {}
        self._lower: dict[str, str] = {}
        self._loading = False
        self._pending: str | None = None  # script to open once everything is loaded
        self._dirty_names: set[str] = set()
        self._signals = _Signals(self)
        self._signals.done.connect(self._load_done)
        self._view_doc: QTextDocument | None = None  # the read-only text shown
        self._filter_timer = QTimer(self, singleShot=True, interval=180, timeout=self._apply_filter)
        self._check_timer = QTimer(self, singleShot=True, interval=350, timeout=self._check)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._list_pane())
        splitter.addWidget(self._editor_pane())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([470, 1090])
        root.addWidget(splitter)
        self._shortcuts()
        session.loaded.connect(self._session_loaded)
        session.recordChanged.connect(self._records_changed)
        session.tableChanged.connect(self._records_changed)
        app = QGuiApplication.instance()
        app.applicationStateChanged.connect(self._app_state)
        self._show_nothing("")

    # -- layout --------------------------------------------------------------------------
    def _list_pane(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("ListPane")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Scripts")
        title.setObjectName("CardTitle")
        head.addWidget(title, 1)
        self.btn_export = QPushButton("Export all…")
        self.btn_export.setToolTip("Write every script of the game to a folder, as readable .lua files")
        self.btn_export.clicked.connect(self.export_all)
        head.addWidget(self.btn_export)
        self.btn_new = QPushButton("+ New")
        self.btn_new.setToolTip("Create an empty script in this mod (Ctrl+N)")
        self.btn_new.clicked.connect(self.new_script)
        head.addWidget(self.btn_new)
        layout.addLayout(head)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by script, skill, stage…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._filter_timer.start)
        layout.addWidget(self.filter)
        row = QHBoxLayout()
        self.inside = QCheckBox("+ text inside")
        self.inside.setToolTip("Also find scripts whose code contains what you typed,\ne.g. every script that calls ScreenFade")
        self.inside.toggled.connect(self._filter_timer.start)
        row.addWidget(self.inside)
        row.addStretch(1)
        self.category = QComboBox()
        self.category.addItem("All kinds", "all")
        for key, label, _prefixes in CATEGORIES:
            self.category.addItem(label, key)
        self.category.currentIndexChanged.connect(self._apply_filter)
        row.addWidget(self.category)
        self.state = QComboBox()
        for text, key in (("All", "all"), ("In this mod", "mod"), ("Unsaved", "unsaved")):
            self.state.addItem(text, key)
        self.state.currentIndexChanged.connect(self._apply_filter)
        row.addWidget(self.state)
        layout.addLayout(row)
        self.model = ScriptModel(self)
        self.proxy = ScriptFilter(self)
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(26)
        self.view.horizontalHeader().setHighlightSections(False)
        self.view.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.view.setColumnWidth(0, 220)
        self.view.setShowGrid(False)
        self.view.setAlternatingRowColors(True)
        self.view.setWordWrap(False)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.selectionModel().currentRowChanged.connect(self._row_selected)
        layout.addWidget(self.view, 1)
        self.count = QLabel("")
        self.count.setObjectName("Faint")
        layout.addWidget(self.count)
        pane.setMinimumWidth(330)
        return pane

    def _editor_pane(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("EditorPane")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(18, 14, 18, 10)
        layout.setSpacing(8)
        head = QHBoxLayout()
        self.title = QLabel("")
        self.title.setObjectName("RecordTitle")
        head.addWidget(self.title)
        self.chip = Chip()
        head.addWidget(self.chip)
        self.chip_dirty = Chip()
        head.addWidget(self.chip_dirty)
        head.addStretch(1)

        def button(text, tip, slot, kind=None):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _checked=False: slot())
            if kind:
                b.setProperty("kind", kind)
            head.addWidget(b)
            return b

        self.btn_edit = button("Edit in this mod", "Copy this script into the mod, where it replaces the game's version", self.edit_current, "primary")
        self.btn_copy = button("Copy as new…", "Start a new script with this text, under another name (Ctrl+D)", self.copy_current)
        self.btn_compare = button("Compare with game", "Show what this mod changed in the script", self.compare)
        self.btn_external = QToolButton()
        self.btn_external.setText("Open in text editor ▾")
        self.btn_external.setToolTip("Open the saved file in another program. Changes made there show up here.")
        self.btn_external.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.btn_external)
        menu.addAction("Open", self.open_external)
        menu.addAction("Show in folder", self.show_folder)
        menu.addAction("Choose the text editor…", self.choose_external)
        self.btn_external.setMenu(menu)
        head.addWidget(self.btn_external)
        self.btn_remove = button("Remove from mod", "Delete this mod's file (a copy goes to the backups folder)", self.remove_current, "danger")
        self.btn_discard = button("Discard", "Throw away unsaved changes to this script", self.discard_current)
        self.btn_save = button("Save", "Save this script (Ctrl+S)", self.save_current, "primary")
        layout.addLayout(head)
        self.path_label = QLabel("")
        self.path_label.setObjectName("RecordSub")
        self.path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.path_label)
        self.used_label = QLabel("")
        self.used_label.setWordWrap(True)
        self.used_label.setTextFormat(Qt.RichText)
        self.used_label.linkActivated.connect(self._link)
        layout.addWidget(self.used_label)

        self.banner = QFrame()
        self.banner.setObjectName("Banner")
        banner = QHBoxLayout(self.banner)
        banner.setContentsMargins(8, 4, 8, 4)
        self.banner_text = QLabel("")
        self.banner_text.setWordWrap(True)
        banner.addWidget(self.banner_text, 1)
        self.banner_button = QPushButton("")
        self.banner_button.clicked.connect(lambda: self._banner_action and self._banner_action())
        self._banner_action = None
        banner.addWidget(self.banner_button)
        layout.addWidget(self.banner)

        bar = QHBoxLayout()
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in this script…  (Ctrl+F)")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(300)
        self.find.textChanged.connect(self._find_changed)
        self.find.returnPressed.connect(lambda: self.find_step(1))
        bar.addWidget(self.find)
        for text, tip, step in (("↑", "Previous (Shift+F3)", -1), ("↓", "Next (F3 or Enter)", 1)):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, d=step: self.find_step(d))
            bar.addWidget(b)
        self.find_count = QLabel("")
        self.find_count.setObjectName("Faint")
        bar.addWidget(self.find_count)
        bar.addStretch(1)
        self.cursor_label = QLabel("")
        self.cursor_label.setObjectName("Faint")
        bar.addWidget(self.cursor_label)
        layout.addLayout(bar)

        self.code = CodeEdit()
        self.code.cursorPositionChanged.connect(self._cursor_moved)
        self.code.readOnlyTyped.connect(lambda: self.status.emit("This script is read-only. Click “Edit in this mod” to change it."))
        layout.addWidget(self.code, 1)
        self.verdict = QLabel("")
        self.verdict.setObjectName("Hint")
        self.verdict.setWordWrap(True)
        self.verdict.setTextFormat(Qt.RichText)
        self.verdict.linkActivated.connect(lambda line: self.code.go_to_line(int(line)))
        layout.addWidget(self.verdict)
        return pane

    def _shortcuts(self) -> None:
        for keys, slot in (("F3", lambda: self.find_step(1)), ("Shift+F3", lambda: self.find_step(-1)), ("Ctrl+G", self.ask_line)):
            QShortcut(QKeySequence(keys), self, activated=slot, context=Qt.WidgetWithChildrenShortcut)

    # -- loading -------------------------------------------------------------------------
    def _session_loaded(self) -> None:
        """Another mod was opened, or this one was re-read: forget everything unsaved."""
        self.docs.clear()
        self._dirty_names.clear()
        self.mod = None
        self._usage_stale = True
        keep = self.current
        self._show_nothing("")
        self._pending = keep
        if self.library is not None and self.library.game_dir != self.session.game_dir:
            self.library = None
            self._lower = {}
        self.dirtyChanged.emit()
        if self.isVisible():
            self.activate()

    def _records_changed(self, *_args) -> None:
        self._usage_stale = True

    def _app_state(self, state) -> None:
        if state == Qt.ApplicationActive and self.isVisible() and self.mod is not None and not self._loading:
            self.sync_with_disk()

    def activate(self) -> None:
        """Called whenever the tab is shown."""
        if not self.session.ready or self._loading:
            return
        if self.library is None or not self.library.ready:
            self.library = ScriptLibrary(self.session.game_dir)
            self._loading = True
            self._show_nothing("Reading the game's scripts… (a few seconds the first time)")
            QThreadPool.globalInstance().start(_LoadJob(self.library, self._signals))
            return
        self._fill()

    def _load_done(self, library: ScriptLibrary, error: str) -> None:
        if library is not self.library:  # the game folder changed meanwhile
            self._loading = False
            if self.isVisible():
                self.activate()
            return
        self._loading = False
        if error:
            self.library = None
            self._show_nothing("The game's scripts could not be read.")
            self._set_banner(error, "error", "Try again", self.activate)
            return
        self._lower = {name: text.lower() for name, text in library.sources.items()}
        self._fill()

    def _fill(self) -> None:
        if self.mod is None:
            self.mod = ModScripts(self.session.mod.mod_dir)
        else:
            self.sync_with_disk()
        if self._usage_stale:
            self.usage = script_usage(self.session)
            self._usage_text.clear()
            self._usage_stale = False
        self.model.refresh()
        self._apply_filter()
        wanted, self._pending = self._pending or self.current, None
        if wanted and wanted in self.model.rows:
            self.open_script(wanted)
        elif self.proxy.rowCount():
            self.view.selectRow(0)

    def sync_with_disk(self) -> None:
        """Pick up files that another program changed."""
        before = self.mod.files
        self.mod.scan()
        reload = False
        for name, doc in list(self.docs.items()):
            now = self.mod.files.get(name)
            if now is doc.base:
                continue
            if doc.dirty:
                if now is None:  # deleted elsewhere: keep the text, saving writes it again
                    doc.base = None
                else:
                    doc.conflict = True
            else:
                del self.docs[name]
            reload = reload or name == self.current
        if self.current in before or self.current in self.mod.files:
            reload = reload or before.get(self.current) is not self.mod.files.get(self.current)
        if before.keys() != self.mod.files.keys():
            self.model.refresh()
        if self.current and self.current not in self.model.rows:
            self._leave()
        elif reload and self.current:
            line = self.code.textCursor().blockNumber() + 1
            self._show(self.current)
            self.code.go_to_line(line)
        self._notify()

    # -- what there is ---------------------------------------------------------------------
    def all_names(self) -> set[str]:
        if self.library is None or not self.library.ready or self.mod is None:
            return set()
        return {*self.library.sources, *self.library.errors, *self.mod.files, *self.docs}

    def status_of(self, name: str) -> str:
        if name not in self.docs and name not in self.mod.files:
            return "vanilla"
        return "modded" if name in self.library.hashes else "new"

    def is_dirty(self, name: str) -> bool:
        return name in self.docs and self.docs[name].dirty

    def dirty_names(self) -> list[str]:
        return [name for name in self.docs if self.is_dirty(name)]

    def dirty_count(self) -> int:
        return len(self.dirty_names())

    def text_of(self, name: str) -> str:
        """What the game would run, unsaved edits included."""
        if name in self.docs:
            return self.docs[name].text
        if name in self.mod.files:
            return self.mod.files[name].text
        return self.library.sources.get(name, "")

    def usage_text(self, name: str) -> str:
        if name not in self._usage_text:
            entries = self.usage.get(name, [])
            labels = []
            for table, rid, how in entries[:3]:
                label = self.session.label(table, rid) or f"{USAGE_WORDS[table]} {rid}"
                labels.append(label + (f" ({how})" if how else ""))
            labels = list(dict.fromkeys(labels))
            if len(entries) > 3:
                labels.append(f"+{len(entries) - 3} more")
            self._usage_text[name] = ", ".join(labels)
        return self._usage_text[name]

    def _apply_filter(self, *_args) -> None:
        self._filter_timer.stop()
        if self.mod is None:
            return
        text, inside = self.filter.text().strip(), set()
        if text and self.inside.isChecked():
            wanted = text.lower()
            inside = {name for name, body in self._lower.items() if wanted in body and name not in self.docs and name not in self.mod.files}
            inside |= {name for name in {*self.docs, *self.mod.files} if wanted in self.text_of(name).lower()}
        self.proxy.apply(text, inside, self.category.currentData(), self.state.currentData())
        mine = sum(1 for name in {*self.docs, *self.mod.files})
        found = f" · {len(inside)} contain the text" if text and self.inside.isChecked() else ""
        self.count.setText(f"{self.proxy.rowCount()} shown · {len(self.model.names)} scripts · {mine} in {self.session.mod.name}{found}")
        if text and self.inside.isChecked():
            self.find.setText(text)
        self._select_row(self.current)

    # -- showing ---------------------------------------------------------------------------
    def _select_row(self, name: str | None) -> bool:
        row = self.model.rows.get(name) if name else None
        index = self.proxy.mapFromSource(self.model.index(row, 0)) if row is not None else QModelIndex()
        selection = self.view.selectionModel()
        selection.blockSignals(True)
        if index.isValid():
            self.view.selectRow(index.row())
            self.view.scrollTo(index)
        else:
            self.view.clearSelection()
            self.view.setCurrentIndex(QModelIndex())
        selection.blockSignals(False)
        self.view.viewport().update()
        return index.isValid()

    def _row_selected(self, index: QModelIndex, _previous) -> None:
        if index.isValid():
            self._show(self.model.names[self.proxy.mapToSource(index).row()])
            if self.find.text():
                self.find_step(1)

    def open_script(self, name: str) -> None:
        name = name.casefold()
        if self._loading or self.mod is None:
            self._pending = name
            self.activate()
            return
        if name not in self.model.rows:
            self.status.emit(f"There is no script named {name}")
            return
        if not self._select_row(name):
            for widget, reset in ((self.filter, self.filter.clear), (self.category, lambda: self.category.setCurrentIndex(0)),
                                  (self.state, lambda: self.state.setCurrentIndex(0))):
                widget.blockSignals(True)
                reset()
                widget.blockSignals(False)
            self._apply_filter()
            self._select_row(name)
        if name != self.current:
            self._show(name)

    def _show_nothing(self, text: str) -> None:
        self.current = None
        self.title.setText("Scripts")
        self.path_label.setText(text)
        self.used_label.hide()
        self.chip.set("", "info")
        self.chip_dirty.set("", "info")
        self._view_doc = code_document("", self)
        self.code.show_document(self._view_doc, True)
        self._set_banner("")
        self.verdict.clear()
        for b in (self.btn_edit, self.btn_copy, self.btn_compare, self.btn_external, self.btn_remove, self.btn_discard, self.btn_save):
            b.hide()
        for b in (self.btn_new, self.btn_export):
            b.setEnabled(False)

    def _show(self, name: str) -> None:
        self.current = name
        file = self.mod.files.get(name)
        if name not in self.docs and file is not None and not file.error and not file.compiled:
            self._open_doc(name, file.text, file)
        old = self._view_doc
        if name in self.docs:
            self._view_doc = None
            self.code.show_document(self.docs[name].document, False)
            self.code.setTextInteractionFlags(Qt.TextEditorInteraction)
        else:
            self._view_doc = code_document(self.text_of(name), self)
            self.code.show_document(self._view_doc, True)
        if old is not None:
            old.deleteLater()
        self.code.set_error(None)
        self._update_head()
        self._find_changed(self.find.text())
        self._check()
        self._cursor_moved()
        self.scriptShown.emit(name)

    def _open_doc(self, name: str, text: str, base: ModScript | None) -> ScriptDoc:
        doc = ScriptDoc(name, code_document(text, self), base)
        doc.document.contentsChanged.connect(lambda: self._edited(name))
        doc.document.modificationChanged.connect(lambda _on: self._edited(name))
        self.docs[name] = doc
        return doc

    def _edited(self, name: str) -> None:
        if name == self.current:
            self._check_timer.start()
        self._notify()

    def _notify(self) -> None:
        """Refresh whatever depends on which scripts are unsaved."""
        names = set(self.dirty_names())
        changed, self._dirty_names = names ^ self._dirty_names, names
        for name in changed:
            self.model.touch(name)
        if changed:
            if self.current in changed:
                self._update_head()
            self.dirtyChanged.emit()

    def _update_head(self) -> None:
        name = self.current
        if name is None:
            return
        doc, file, status = self.docs.get(name), self.mod.files.get(name), self.status_of(name)
        in_game = name in self.library.hashes
        dirty = self.is_dirty(name)
        self.title.setText(name)
        self.chip.set({"vanilla": "Game script", "modded": "Replaced by this mod", "new": "New in this mod"}[status], status)
        self.chip_dirty.set("Unsaved changes" if dirty else "", "dirty")
        if file is not None:
            self.path_label.setText(file.path.relative_to(self.session.mod.mod_dir).as_posix())
        elif doc is not None:
            self.path_label.setText(f"Will be saved as {self.mod.target(name).relative_to(self.session.mod.mod_dir).as_posix()}")
        else:
            self.path_label.setText(f"data.dat: data/script/{name}.lub")
        links = []
        for table, rid, how in self.usage.get(name, [])[:LINKS]:
            label = self.session.label(table, rid) or str(rid)
            links.append(f"{USAGE_WORDS[table]} <a href='{table}:{rid}' style='color:{qcolor('accent').name()}'>{html.escape(label)}</a>"
                         + (f" ({how})" if how else ""))
        more = len(self.usage.get(name, [])) - LINKS
        self.used_label.setText(f"<b>Used by:</b> {' · '.join(links)}{f' · and {more} more' if more > 0 else ''}" if links
                                else "<b>Used by:</b> no record; another script or the game itself may run it.")
        self.used_label.show()
        editing = doc is not None
        self.btn_edit.setVisible(not editing and bool(self.text_of(name)))
        self.btn_copy.setVisible(bool(self.text_of(name)) or editing)
        self.btn_compare.setVisible(editing and name in self.library.sources)
        self.btn_external.setVisible(file is not None and not file.compiled)
        self.btn_remove.setVisible(file is not None)
        self.btn_discard.setVisible(dirty)
        self.btn_save.setVisible(editing)
        self.btn_save.setEnabled(dirty)
        for b in (self.btn_new, self.btn_export):
            b.setEnabled(True)

        origin = self.session.script_origins().get(name)
        if file is not None and file.error:
            self._set_banner(f"{file.path.name} could not be read: {file.error}", "error")
        elif doc is not None and doc.conflict:
            self._set_banner("Another program changed this file while you have unsaved changes here. Saving overwrites that version.",
                             "warning", "Load the file instead", self._take_disk)
        elif file is not None and file.hides:
            self._set_banner(f"The mod has {len(file.hides) + 1} files with this name; the game uses the one shown here. Ignored: "
                             + ", ".join(p.relative_to(self.session.mod.mod_dir).as_posix() for p in file.hides), "warning")
        elif file is not None and file.compiled:
            self._set_banner("This mod ships the script in compiled form (.lub), shown here converted. If you edit and save it, a readable "
                             ".lua takes its place and the compiled file goes to the backups.", "info")
        elif origin and in_game and origin != self.library.hashes[name]:
            self._set_banner("A game update changed the original of this script after you copied it. Compare the two and carry over what you "
                             "need.", "warning", "Done, stop reminding me", self._accept_origin)
        elif name in self.library.errors and not editing:
            self._set_banner(f"This script could not be converted: {self.library.errors[name]}", "error")
        else:
            self._set_banner("")

    def _set_banner(self, text: str, level: str = "info", button: str = "", action=None) -> None:
        self.banner.setVisible(bool(text))
        self.banner_text.setText(text)
        set_prop(self.banner, "level", level)
        set_prop(self.banner_text, "level", level)
        self.banner_button.setText(button)
        self.banner_button.setVisible(bool(button))
        self._banner_action = action

    def _link(self, target: str) -> None:
        table, rid = target.split(":")
        self.jumpRequested.emit(table, int(rid))

    def _cursor_moved(self) -> None:
        cursor = self.code.textCursor()
        self.cursor_label.setText(f"Line {cursor.blockNumber() + 1} of {self.code.blockCount()}, column {cursor.positionInBlock() + 1}"
                                  if self.current else "")

    def _check(self) -> None:
        """Syntax and unknown-function check of the script being edited."""
        self._check_timer.stop()
        doc = self.docs.get(self.current)
        if doc is None:
            self.verdict.setText("Converted from a compiled script, which does not store comments." if self.current else "")
            self.code.set_error(None)
            return
        text = doc.text
        problem = check_syntax(text)
        self.code.set_error(problem[0] if problem else None)
        danger, warning = qcolor("danger").name(), qcolor("warning").name()
        if problem:
            self.verdict.setText(f"<a href='{problem[0]}' style='color:{danger}'>Line {problem[0]}</a>: {html.escape(problem[1])}. "
                                 "The game cannot load the script like this.")
            return
        unknown = self.library.unknown_calls(text, [f.text for n, f in self.mod.files.items() if n != self.current])
        if unknown:
            names = ", ".join(f"{html.escape(n)} (<a href='{line}' style='color:{warning}'>line {line}</a>)" for line, n in unknown[:6])
            self.verdict.setText(f"No syntax errors, but neither the game nor this mod has a function called {names}. Is that a typo?")
        else:
            self.verdict.setText("No syntax errors.")

    # -- find --------------------------------------------------------------------------------
    def _find_changed(self, text: str) -> None:
        self.code.set_find(text)
        total = len(self.code.matches())
        self.find_count.setText("" if not text else f"{total} found" if total else "Not found")

    def find_step(self, direction: int) -> None:
        number, total = self.code.find_step(direction)
        if self.find.text():
            self.find_count.setText(f"{number} of {total}" if total else "Not found")

    def focus_find(self) -> None:
        cursor = self.code.textCursor()
        if cursor.hasSelection() and "\u2029" not in cursor.selectedText():
            self.find.setText(cursor.selectedText())
        self.find.setFocus()
        self.find.selectAll()

    def ask_line(self) -> None:
        line, ok = QInputDialog.getInt(self, "Go to line", "Line:", self.code.textCursor().blockNumber() + 1, 1, self.code.blockCount())
        if ok:
            self.code.go_to_line(line)

    # -- editing -------------------------------------------------------------------------------
    def undo(self) -> None:
        if self.current in self.docs:
            self.code.undo()

    def redo(self) -> None:
        if self.current in self.docs:
            self.code.redo()

    def edit_current(self) -> None:
        name = self.current
        if name is None or name in self.docs or not self.text_of(name):
            return
        line = self.code.textCursor().blockNumber() + 1
        self._open_doc(name, self.text_of(name), self.mod.files.get(name))
        self._show(name)
        self._notify()
        self.model.touch(name)
        self.code.go_to_line(line)

    def _ask_name(self, title: str, suggestion: str) -> str | None:
        name = suggestion
        while True:
            name, ok = QInputDialog.getText(self, title, "Name of the new script (letters, digits and _, without .lua):", text=name)
            if not ok:
                return None
            name = name.strip()
            if name.lower().endswith(".lua"):
                name = name[:-4]
            if not NAME.match(name):
                QMessageBox.warning(self, title, "Use only English letters, digits and underscores.")
            elif name.casefold() in self.model.rows:
                QMessageBox.warning(self, title, f"A script named {name} already exists.")
            else:
                return name.casefold()

    def _create(self, name: str, text: str) -> None:
        self._open_doc(name, text, None)
        self.model.refresh()
        self._notify()
        self.open_script(name)
        self._apply_filter()

    def new_script(self) -> None:
        if self.mod is None:
            return
        name = self._ask_name("New script", "act_my_skill_01")
        if name:
            self._create(name, "")

    def copy_current(self) -> None:
        if self.current is None:
            return
        name = self._ask_name("Copy as new script", f"{self.current}_copy")
        if name:
            self._create(name, self.text_of(self.current))
            self.status.emit(f"Created {name}. To use it, enter that name in the script field of a skill, stage, …")

    def compare(self) -> None:
        name = self.current
        if name in self.docs and name in self.library.sources:
            CompareDialog(name, self.library.sources[name], self.docs[name].text, self).exec()

    def _accept_origin(self) -> None:
        self.session.set_script_origin(self.current, self.library.hashes[self.current])
        self._update_head()

    def _take_disk(self) -> None:
        self._drop(self.current)

    def _leave(self) -> None:
        """The script on screen no longer exists: show another one."""
        self._show_nothing("")
        for b in (self.btn_new, self.btn_export):
            b.setEnabled(True)
        self._apply_filter()
        if self.proxy.rowCount():
            self.view.selectRow(0)

    def _drop(self, name: str) -> None:
        """Forget unsaved changes of a script."""
        doc = self.docs.pop(name, None)
        self.model.refresh()
        self.model.touch(name)
        if name == self.current:
            if name in self.model.rows:
                self._show(name)
            else:
                self._leave()
        if doc is not None:
            doc.document.deleteLater()
        self._notify()

    def discard_current(self) -> None:
        if self.is_dirty(self.current):
            answer = QMessageBox.question(self, "Discard changes", f"Throw away your unsaved changes to {self.current}?",
                                          QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer == QMessageBox.Discard:
                self._drop(self.current)

    def remove_current(self) -> None:
        name = self.current
        file = self.mod.files.get(name)
        if file is None:
            return
        after = "The game's own version is used again." if name in self.library.hashes else "Records that name it will have no script."
        answer = QMessageBox.question(self, "Remove from mod", f"Delete {file.path.name} from this mod? {after}\n\n"
                                      "A copy is kept in the editor's backups folder.", QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if answer != QMessageBox.Yes:
            return
        try:
            self.mod.remove(name, self.session.mod.backup)
            self.session.set_script_origin(name, None)
        except OSError as error:
            QMessageBox.warning(self, "Not removed", str(error))
            self.mod.scan()
            return
        self._drop(name)
        self._apply_filter()
        self.status.emit(f"Removed {name} from the mod; backup in {self.session.mod.backup_root}")

    # -- saving --------------------------------------------------------------------------------
    def confirm_save(self, names: list[str] | None = None) -> bool:
        """Ask about scripts the game could not load, or that changed on disk. False = do not save."""
        names = self.dirty_names() if names is None else names
        broken = [(name, problem) for name in names if (problem := check_syntax(self.docs[name].text))]
        if broken:
            lines = "\n".join(f"{name}, line {line}: {text}" for name, (line, text) in broken[:10])
            box = QMessageBox(QMessageBox.Warning, "Script errors", f"The game cannot load a script with these errors:\n\n{lines}", parent=self)
            anyway = box.addButton("Save anyway", QMessageBox.AcceptRole)
            box.setDefaultButton(box.addButton("Cancel", QMessageBox.RejectRole))
            box.exec()
            if box.clickedButton() is not anyway:
                return False
        moved = [name for name in names if self.docs[name].conflict or self.mod.changed_on_disk(name)]
        if moved:
            answer = QMessageBox.question(self, "Changed by another program", "These files changed on disk since the editor read them:\n\n"
                                          + "\n".join(moved[:10]) + "\n\nOverwrite them? The version on disk goes to the backups folder.",
                                          QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return False
        return True

    def save_files(self, names: list[str] | None = None) -> tuple[list[str], list[str]]:
        """Write unsaved scripts. Returns (names written, errors)."""
        written, errors = [], []
        for name in self.dirty_names() if names is None else names:
            doc = self.docs[name]
            started_from_game = doc.base is None and name in self.library.hashes
            try:
                doc.base = self.mod.write(name, doc.text, self.session.mod.backup)
                doc.conflict = False
                doc.document.setModified(False)
                written.append(name)
                if started_from_game:
                    self.session.set_script_origin(name, self.library.hashes[name])
            except UnicodeEncodeError:
                errors.append(f"{name}: contains characters its file format ({self.mod.files[name].encoding}) cannot store")
            except OSError as error:
                errors.append(f"{name}: {error}")
        if written:
            self.model.refresh()
            self._update_head()
        self._notify()
        return written, errors

    def save_current(self) -> None:
        name = self.current
        if not self.is_dirty(name) or not self.confirm_save([name]):
            return
        _written, errors = self.save_files([name])
        if errors:
            QMessageBox.warning(self, "Not saved", "\n".join(errors))
        else:
            self.status.emit(f"Saved {self.mod.files[name].path}")

    # -- other programs ------------------------------------------------------------------------
    def choose_external(self) -> bool:
        path, _filter = QFileDialog.getOpenFileName(self, "Choose a text editor", os.environ.get("ProgramFiles", "") if os.name == "nt" else "/usr/bin",
                                                    "Programs (*.exe)" if os.name == "nt" else "All files (*)")
        if path:
            self.session.settings.extra["text_editor"] = path
            self.session.settings.save()
        return bool(path)

    def _external_command(self) -> list[str]:
        """The user's choice, else a plain text editor. Never the .lua file association: that may run the script."""
        chosen = self.session.settings.extra.get("text_editor")
        if chosen and Path(chosen).exists():
            return ["open", "-a", chosen] if sys.platform == "darwin" and chosen.endswith(".app") else [chosen]
        if sys.platform == "darwin":
            return ["open", "-t"]
        if os.name == "nt":
            places = [Path(os.environ.get(v, "")) / rest for v, rest in (
                ("LOCALAPPDATA", "Programs/Microsoft VS Code/Code.exe"), ("ProgramFiles", "Microsoft VS Code/Code.exe"),
                ("ProgramFiles", "Notepad++/notepad++.exe"), ("ProgramFiles(x86)", "Notepad++/notepad++.exe")) if os.environ.get(v)]
            return [str(next((p for p in places if p.is_file()), "notepad.exe"))]
        found = next((p for p in map(shutil.which, ("code", "kate", "gnome-text-editor", "gedit", "mousepad")) if p), None)
        return [found or "xdg-open"]

    def open_external(self) -> None:
        file = self.mod.files.get(self.current)
        if file is None:
            return
        if self.is_dirty(self.current):
            self.save_current()
            if self.is_dirty(self.current):
                return
        command = self._external_command()
        try:
            subprocess.Popen([*command, str(file.path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.status.emit(f"Opened in {Path(command[0]).stem}. Changes you save there show up here when you come back.")
        except OSError as error:
            QMessageBox.warning(self, "Open in text editor", f"Could not start {command[0]}: {error}")

    def show_folder(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        file = self.mod.files.get(self.current)
        if file is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(file.path.parent)))

    def export_all(self) -> None:
        if self.library is None or not self.library.ready:
            return
        parent = QFileDialog.getExistingDirectory(self, "Choose where to put the folder “Disgaea 7 scripts”")
        if parent:
            self.export_to(Path(parent) / "Disgaea 7 scripts")

    def export_to(self, folder: Path) -> bool:
        if folder.is_dir() and any(folder.iterdir()):
            answer = QMessageBox.question(self, "Export scripts", f"{folder} already exists. Overwrite the game scripts in it?",
                                          QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
            if answer != QMessageBox.Yes:
                return False
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for name, text in self.library.sources.items():
                (folder / f"{name}.lua").write_text(text, encoding="utf-8", newline="\n")
        except OSError as error:
            QMessageBox.warning(self, "Export scripts", f"Could not write the scripts: {error}")
            return False
        self.status.emit(f"Wrote {len(self.library.sources)} scripts to {folder}")
        return True

    def theme_changed(self) -> None:
        for document in [d.document for d in self.docs.values()] + ([self._view_doc] if self._view_doc is not None else []):
            modified = document.isModified()
            document.highlighter.set_colors()
            document.highlighter.rehighlight()
            document.setModified(modified)
        if self.current:
            self._update_head()
            self._check()
            self.code.refresh_marks()

    def language_changed(self) -> None:
        self._usage_text.clear()
        if self.mod is not None:
            self.model.refresh()
            self._update_head()
