# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window: table sidebar, record list, editor."""

from __future__ import annotations

import traceback
from pathlib import Path

from PySide6.QtCore import QByteArray, QItemSelectionModel, QModelIndex, Qt, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableView,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..env import LANGUAGE_NAMES, LANGUAGES, find_d7_install, is_d7_install
from ..reid import can_change
from ..scripts import SCRIPT
from ..session import Session
from .dialogs import ChangeIdDialog, CheckModDialog, GoToDialog, NewRecordDialog
from .editor_panel import EditorPanel
from .record_list import ID_ROLE, RecordFilter, RecordListModel
from .map_workspace import MapWorkspace
from .scripts_workspace import ScriptsWorkspace
from .stage_workspace import StageWorkspace
from .theme import apply_theme, color
from ..textures import IconProvider
from .widgets import RefModels

TABLE_ROLE = Qt.UserRole + 20


class MainWindow(QMainWindow):
    def __init__(self, settings, start_mode: str | None = None):
        super().__init__()
        if start_mode:
            settings.extra["mode"] = start_mode
        self.settings = settings
        self.session = Session(settings)
        self.session.setParent(self)  # destroyed with the window (its undo stack emits on teardown)
        self.refs = RefModels(self.session)
        self.icons = IconProvider(self.session)
        self.icons.setParent(self)
        self.refs.icons = self.icons
        self.history: list[tuple[str, int]] = []
        self.history_pos = -1
        self._navigating = False
        self.current_table: str | None = None
        self.setWindowTitle(f"D7 Database Editor {__version__}")
        self.resize(1560, 940)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._top_bar())
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._sidebar())
        self.splitter.addWidget(self._list_pane())
        self.editor = EditorPanel(self.session, self.refs)
        self.editor.jumpRequested.connect(self.open_record)
        self.editor.status.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.editor.btn_clone.clicked.connect(self.clone_record)
        self.editor.btn_change_id.clicked.connect(self.change_id)
        self.splitter.addWidget(self.editor)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 1)
        self.splitter.setSizes([230, 400, 930])
        self.stages = StageWorkspace(self.session, self.refs, self.icons)
        self.stages.jumpRequested.connect(self.open_record)
        self.stages.status.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.maps = MapWorkspace(self.session, self.refs, self.icons)
        self.maps.jumpRequested.connect(self.open_record)
        self.maps.openStage.connect(self.open_stage)
        self.maps.status.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.maps.dirtyChanged.connect(self._update_dirty)
        self.scripts = ScriptsWorkspace(self.session)
        self.scripts.jumpRequested.connect(self.open_record)
        self.scripts.status.connect(lambda text: self.statusBar().showMessage(text, 8000))
        self.scripts.dirtyChanged.connect(self._update_dirty)
        self.scripts.scriptShown.connect(lambda name: self._push_history(SCRIPT, name))
        self.workspaces = QStackedWidget()
        self.workspaces.addWidget(self.splitter)
        self.workspaces.addWidget(self.stages)
        self.workspaces.addWidget(self.maps)
        self.workspaces.addWidget(self.scripts)
        root.addWidget(self.workspaces, 1)
        self.setCentralWidget(central)
        self.game_label = QLabel("")
        self.statusBar().addPermanentWidget(self.game_label)

        self.session.dirtyChanged.connect(self._update_dirty)
        self.session.tableChanged.connect(self._table_counts_changed)
        self.session.loaded.connect(self._loaded)
        self.session.undo.canUndoChanged.connect(self.btn_undo.setEnabled)
        self.session.undo.canRedoChanged.connect(self.btn_redo.setEnabled)
        self.session.undo.undoTextChanged.connect(self._undo_text)
        self.session.undo.redoTextChanged.connect(self._redo_text)
        self._shortcuts()
        if settings.geometry:
            self.restoreGeometry(QByteArray.fromBase64(settings.geometry.encode()))
        if settings.splitter:
            self.splitter.restoreState(QByteArray.fromBase64(settings.splitter.encode()))
        QTimer.singleShot(0, self._startup)

    # -- layout --------------------------------------------------------------------
    def _top_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TopBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(14, 8, 14, 8)
        layout.setSpacing(8)
        title = QLabel("D7 <span style='color:%s'>Database</span> Editor" % color("accent"))
        title.setObjectName("AppTitle")
        layout.addWidget(title)
        layout.addSpacing(16)
        self.mod_button = QToolButton()
        self.mod_button.setText("Open a mod…")
        self.mod_button.setPopupMode(QToolButton.InstantPopup)
        self.mod_button.setMinimumWidth(220)
        self.mod_menu = QMenu(self.mod_button)
        self.mod_button.setMenu(self.mod_menu)
        self.mod_menu.aboutToShow.connect(self._fill_mod_menu)
        layout.addWidget(QLabel("Mod"))
        layout.addWidget(self.mod_button)
        layout.addSpacing(10)
        self.mode_tables = QToolButton()
        self.mode_tables.setText("Tables")
        self.mode_stages = QToolButton()
        self.mode_stages.setText("Stages")
        self.mode_stages.setToolTip("Stage editor: map view, enemy placement and loadouts (Ctrl+2)")
        self.mode_tables.setToolTip("Table editor (Ctrl+1)")
        self.mode_maps = QToolButton()
        self.mode_maps.setText("Maps")
        self.mode_maps.setToolTip("Map editor (experimental): create maps and edit their terrain (Ctrl+3)")
        self.mode_scripts = QToolButton()
        self.mode_scripts.setText("Scripts")
        self.mode_scripts.setToolTip("Script editor: read and replace the game's Lua scripts (Ctrl+4)")
        for button, mode in ((self.mode_tables, "tables"), (self.mode_stages, "stages"), (self.mode_maps, "maps"), (self.mode_scripts, "scripts")):
            button.setCheckable(True)
            button.clicked.connect(lambda _c=False, m=mode: self.set_mode(m))
            layout.addWidget(button)
        self.mode_tables.setChecked(True)
        self.search = QLineEdit()
        self.search.setObjectName("SearchBox")
        self.search.setPlaceholderText("Go to any record…  (Ctrl+P)")
        self.search.setMinimumWidth(240)
        self.search.returnPressed.connect(lambda: self.goto(self.search.text()))
        layout.addStretch(1)
        layout.addWidget(self.search)
        layout.addStretch(1)
        self.btn_back = QToolButton()
        self.btn_back.setText("←")
        self.btn_back.setToolTip("Back (Alt+Left)")
        self.btn_back.clicked.connect(lambda: self._history_step(-1))
        self.btn_fwd = QToolButton()
        self.btn_fwd.setText("→")
        self.btn_fwd.setToolTip("Forward (Alt+Right)")
        self.btn_fwd.clicked.connect(lambda: self._history_step(1))
        self.btn_undo = QToolButton()
        self.btn_undo.setText("↶ Undo")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self._undo)
        self.btn_redo = QToolButton()
        self.btn_redo.setText("↷ Redo")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self._redo)
        for w in (self.btn_back, self.btn_fwd, self.btn_undo, self.btn_redo):
            layout.addWidget(w)
        self.lang = QComboBox()
        for code in LANGUAGES:
            self.lang.addItem(LANGUAGE_NAMES[code], code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(self.settings.language)))
        self.lang.currentIndexChanged.connect(self._language_changed)
        self.lang.setToolTip("Display language for names in lists and pickers")
        layout.addWidget(self.lang)
        self.theme_button = QToolButton()
        self.theme_button.setText("◐")
        self.theme_button.setToolTip("Toggle light / dark theme")
        self.theme_button.clicked.connect(self._toggle_theme)
        layout.addWidget(self.theme_button)
        self.save_all = QPushButton("Save all")
        self.save_all.setProperty("kind", "primary")
        self.save_all.setEnabled(False)
        self.save_all.setToolTip("Save every unsaved record (Ctrl+Shift+S)")
        self.save_all.clicked.connect(self.save_everything)
        layout.addWidget(self.save_all)
        return bar

    def _sidebar(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("Sidebar")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(8, 10, 4, 8)
        layout.setSpacing(6)
        head = QLabel("TABLES")
        head.setObjectName("SectionLabel")
        layout.addWidget(head)
        self.table_filter = QLineEdit()
        self.table_filter.setPlaceholderText("Filter tables…")
        self.table_filter.textChanged.connect(self._filter_tables)
        layout.addWidget(self.table_filter)
        self.tables = QTreeWidget()
        self.tables.setHeaderHidden(True)
        self.tables.setColumnCount(2)
        self.tables.header().setStretchLastSection(False)
        self.tables.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tables.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tables.setIndentation(12)
        self.tables.itemSelectionChanged.connect(self._table_selected)
        layout.addWidget(self.tables, 1)
        pane.setMinimumWidth(180)
        return pane

    def _list_pane(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("ListPane")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 10, 10, 8)
        layout.setSpacing(6)
        head = QHBoxLayout()
        self.list_title = QLabel("")
        self.list_title.setObjectName("CardTitle")
        head.addWidget(self.list_title, 1)
        self.btn_new = QPushButton("+ New")
        self.btn_new.setToolTip("Create a new record (Ctrl+N)")
        self.btn_new.clicked.connect(self.new_record)
        head.addWidget(self.btn_new)
        layout.addLayout(head)
        filters = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter by ID, name, enum…  (Ctrl+F)")
        self.filter.setClearButtonEnabled(True)
        filters.addWidget(self.filter, 1)
        self.chk_desc = QCheckBox("+ descriptions")
        self.chk_desc.setToolTip("Also match words in each record's description (the text shown in the Preview),\n"
                                 "e.g. 'attack' finds every evility whose description mentions attacks")
        self.chk_desc.setChecked(bool(self.settings.extra.get("filter_descriptions", True)))
        filters.addWidget(self.chk_desc)
        self.status_filter = QComboBox()
        for text, key in (("All", "all"), ("In this mod", "mod"), ("Unsaved", "unsaved"), ("New", "new")):
            self.status_filter.addItem(text, key)
        filters.addWidget(self.status_filter)
        layout.addLayout(filters)
        self.model = RecordListModel(self.session)
        self.proxy = RecordFilter()
        self.proxy.setSourceModel(self.model)
        self.filter.textChanged.connect(self.proxy.set_text)
        self.proxy.search_desc = self.chk_desc.isChecked()
        self.chk_desc.toggled.connect(self._desc_toggled)
        self.status_filter.currentIndexChanged.connect(lambda _i: self.proxy.set_status(self.status_filter.currentData()))
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(-1, Qt.AscendingOrder)
        self.view.verticalHeader().setVisible(False)
        self.view.verticalHeader().setDefaultSectionSize(26)
        self.view.horizontalHeader().setHighlightSections(False)
        self.view.setShowGrid(False)
        self.view.setAlternatingRowColors(True)
        self.view.setWordWrap(False)
        self.view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.view.selectionModel().currentRowChanged.connect(self._row_selected)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._list_menu)
        layout.addWidget(self.view, 1)
        self.list_count = QLabel("")
        self.list_count.setObjectName("Faint")
        layout.addWidget(self.list_count)
        self.proxy.rowsInserted.connect(self._update_count)
        self.proxy.rowsRemoved.connect(self._update_count)
        self.proxy.modelReset.connect(self._update_count)
        self.proxy.layoutChanged.connect(self._update_count)
        pane.setMinimumWidth(300)
        return pane

    def _shortcuts(self) -> None:
        def sc(keys, fn):
            QShortcut(QKeySequence(keys), self, activated=fn)

        sc("Ctrl+S", self._save_shown)
        sc("Ctrl+1", lambda: self.set_mode("tables"))
        sc("Ctrl+2", lambda: self.set_mode("stages"))
        sc("Ctrl+3", lambda: self.set_mode("maps"))
        sc("Ctrl+4", lambda: self.set_mode("scripts"))
        sc("Ctrl+Shift+S", self.save_everything)
        sc("Ctrl+Z", self._undo)
        sc("Ctrl+Y", self._redo)
        sc("Ctrl+Shift+Z", self._redo)
        sc("Ctrl+F", self._focus_filter)
        sc("Ctrl+P", self.goto_dialog)
        sc("Ctrl+K", self.goto_dialog)
        sc("Ctrl+N", self.new_record)
        sc("Ctrl+D", self.clone_record)
        sc("Alt+Left", lambda: self._history_step(-1))
        sc("Alt+Right", lambda: self._history_step(1))
        sc("F5", self.reload)

    def _save_shown(self) -> None:
        if self.mode == "scripts":
            self.scripts.save_current()
        elif self.mode == "tables":
            self.editor.save()
        else:
            self.save_everything()

    def _focus_filter(self) -> None:
        if self.mode == "scripts":
            self.scripts.focus_find()
        else:
            self.filter.setFocus()
            self.filter.selectAll()

    # -- startup / mod -------------------------------------------------------------------
    def _startup(self) -> None:
        mod = self.settings.mod_dir
        if mod and Path(mod).is_dir():
            self.open_mod(Path(mod))
        else:
            self.statusBar().showMessage("Open a mod folder to begin (Mod ▾ → Open mod folder…)")
            self.choose_mod()

    def _fill_mod_menu(self) -> None:
        self.mod_menu.clear()
        mods_dir = None
        if self.session.mod:
            mods_dir = self.session.mod.mod_dir.parent
        else:
            game = self._game_folder()
            mods_dir = game / "mods" if game else None
        if mods_dir and mods_dir.is_dir():
            section = self.mod_menu.addSection(f"Mods in {mods_dir}")
            for folder in sorted(p for p in mods_dir.iterdir() if p.is_dir() and not p.name.startswith("_")):
                action = self.mod_menu.addAction(folder.name)
                action.setCheckable(True)
                action.setChecked(self.session.mod is not None and folder == self.session.mod.mod_dir)
                action.triggered.connect(lambda _=False, p=folder: self.open_mod(p))
        self.mod_menu.addSeparator()
        self.mod_menu.addAction("Choose game folder…", self.choose_game)
        self.mod_menu.addAction("Create new mod…", self.create_mod)
        self.mod_menu.addAction("Open mod folder…", self.choose_mod)
        if self.session.mod:
            self.mod_menu.addAction("Check mod for problems…", self.check_mod)
            self.mod_menu.addAction("Update IDs for Disgaea 7 Complete…", self.update_complete_ids)
            self.mod_menu.addAction("Show mod folder", self._reveal_mod)
            self.mod_menu.addAction("Reload from disk (F5)", self.reload)

    def _game_folder(self) -> Path | None:
        saved = self.settings.extra.get("game_dir")
        return Path(saved) if saved and is_d7_install(Path(saved)) else find_d7_install()

    def choose_game(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select the game folder containing Disgaea7.exe and data.dat")
        if not folder:
            return
        if not is_d7_install(Path(folder)):
            QMessageBox.warning(self, "Game not found", "Choose the folder containing Disgaea7.exe and data.dat.")
            return
        self.settings.extra["game_dir"] = folder
        self.settings.save()
        self.statusBar().showMessage("Game location saved. Open or create a mod to use it.")

    def choose_mod(self) -> None:
        start = self.settings.mod_dir
        if not start:
            game = self._game_folder()
            start = str(game / "mods") if game else ""
        path = QFileDialog.getExistingDirectory(self, "Choose the mod folder to edit (…/Disgaea 7/mods/<mod>)", start)
        if path:
            self.open_mod(Path(path))

    def create_mod(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        mods_dir = self.session.mod.mod_dir.parent if self.session.mod else None
        if mods_dir is None:
            game = self._game_folder()
            mods_dir = game / "mods" if game else None
        if mods_dir is None:
            QMessageBox.warning(self, "No game found", "Use Mod → Choose game folder first.")
            return
        name, ok = QInputDialog.getText(self, "Create mod", f"New mod folder name (inside {mods_dir}):")
        if ok and name.strip():
            folder = mods_dir / name.strip()
            if folder.exists():
                QMessageBox.warning(self, "Exists", f"{folder} already exists.")
                return
            (folder / "databases").mkdir(parents=True)
            self.open_mod(folder)

    def _reveal_mod(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        folder = self.session.mod.mod_dir
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self, "Open folder", f"Could not open {folder}")

    def open_mod(self, path: Path) -> None:
        if not self._confirm_discard():
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.session.open_mod(path)
        except Exception as error:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.critical(self, "Could not open mod", f"{error}\n\n{traceback.format_exc(limit=3)}")
            return
        QApplication.restoreOverrideCursor()
        self.settings.remember_mod(str(path))
        self.settings.save()

    def check_mod(self) -> None:
        if not self.session.ready:
            return
        self.editor.commit_pending()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            problems = self.session.check_mod(
                lambda i, n, t: self.statusBar().showMessage(f"Checking {t} ({i + 1}/{n})…")
            )
        finally:
            QApplication.restoreOverrideCursor()
        self.statusBar().clearMessage()
        dialog = CheckModDialog(self.session, problems, self)
        if dialog.exec() and dialog.choice:
            self.open_record(*dialog.choice)

    def update_complete_ids(self) -> None:
        """Renumber references a pre-update mod makes to records the Complete update renumbered."""
        if not self.session.ready:
            return
        self.editor.commit_pending()
        report = self.session.complete_id_report()
        refs = report["refs"]
        by_kind: dict[str, int] = {}
        for table, _rid, path, *_rest in refs:
            key = f"{table}.{'.'.join(str(p) for p in path if not isinstance(p, int))}"
            by_kind[key] = by_kind.get(key, 0) + 1
        lines = [f"{n} × {k}" for k, n in sorted(by_kind.items(), key=lambda kv: -kv[1])]
        records = len({(t, r) for t, r, *_x in refs})
        text = ("The Disgaea 7 Complete update (Dec 2026) renumbered most effect types (gameeffect_effect) and "
                "effect value types 15+, and some other vanilla records, so a mod written before it points at the wrong ones.\n\n")
        if refs:
            text += (f"{len(refs)} reference(s) in {records} record(s) of this mod use pre-update IDs:\n  "
                     + "\n  ".join(lines[:12]) + "\n\nUpdate them? Each becomes the ID the same record has now "
                     "(matched by enum name). This is one undo step; nothing is written until Save all, "
                     "after which the mod is marked as updated (d7editor.json in the mod folder).")
        else:
            text += "No references to renumbered records were found."
        extra = []
        if report["moved"]:
            extra.append(f"{len(report['moved'])} file(s) change a vanilla record by its old ID (fix by hand: "
                         + ", ".join(f"{t} {name} -> ID {new}" for t, _r, _e, new, name in report["moved"][:4]) + ")")
        if report["collisions"]:
            extra.append(f"{len(report['collisions'])} new record(s) sit on IDs the update gave to vanilla records "
                         "(listed by Check mod; give them free IDs)")
        if report["patches"]:
            extra.append(f"{len(report['patches'])} .patch.json file(s) were not checked")
        if extra:
            text += "\n\nNot changed automatically:\n• " + "\n• ".join(extra)
        if self.session.ids_migrated():
            text = ("This mod is already marked as using Complete IDs, so updating again would shift already-updated "
                    "values a second time.\n\n") + text
        if not refs:
            QMessageBox.information(self, "Update IDs", text)
            return
        answer = QMessageBox.question(self, "Update IDs for Disgaea 7 Complete", text,
                                      QMessageBox.Yes | QMessageBox.Cancel,
                                      QMessageBox.Cancel if self.session.ids_migrated() else QMessageBox.Yes)
        if answer != QMessageBox.Yes:
            return
        changed = self.session.apply_complete_refs(refs)
        self.statusBar().showMessage(f"Updated {changed} reference(s); Save all to write them.", 10000)

    def reload(self) -> None:
        if self.session.ready and self._confirm_discard():
            table, rid, mode = self.current_table, self.editor.rid, self.mode
            self.session.reload_from_disk()
            if table and rid is not None:
                self.open_record(table, rid)
            self.set_mode(mode)

    def _loaded(self) -> None:
        mod = self.session.mod
        self.mod_button.setText(f"  {mod.name}  ▾")
        self.mod_button.setToolTip(str(mod.mod_dir))
        self.game_label.setText(f"Game: {self.session.game_dir}   ")
        self.history.clear()
        self.history_pos = -1
        self._fill_tables()
        self._update_dirty()
        errors = sum(len(self.session.mod_errors(t)) for t in mod.tables_with_files())
        message = f"Opened {mod.name} — {len(mod.tables_with_files())} tables with overrides"
        if errors:
            message += f", {errors} file(s) the modloader would reject (see 'In this mod')"
        self.statusBar().showMessage(message, 15000)
        table = self.settings.last_table if self.settings.last_table in self.session.schema.table_structs else "evility"
        self.select_table(table)
        if self.settings.extra.get("mode") in ("stages", "maps", "scripts"):
            self.set_mode(self.settings.extra["mode"])

    # -- tables -------------------------------------------------------------------------
    def _fill_tables(self) -> None:
        self.tables.blockSignals(True)
        self.tables.clear()
        knowledge = self.session.knowledge
        placed = set()
        groups = list(knowledge.groups)
        modded = set(self.session.mod.tables_with_files())
        groups.append({"name": "In this mod", "tables": sorted(modded)})
        rest = [t for t in self.session.schema.tables if not any(t in g.get("tables", []) for g in knowledge.groups)]
        if rest:
            groups.append({"name": "Other", "tables": rest})
        for group in groups:
            parent = QTreeWidgetItem([group["name"], ""])
            parent.setFlags(parent.flags() & ~Qt.ItemIsSelectable)
            font = parent.font(0)
            font.setBold(True)
            parent.setFont(0, font)
            self.tables.addTopLevelItem(parent)
            for table in group.get("tables", []):
                if table not in self.session.schema.table_structs:
                    continue
                item = QTreeWidgetItem([knowledge.title(table), ""])
                item.setData(0, TABLE_ROLE, table)
                item.setToolTip(0, f"{table}")
                parent.addChild(item)
                placed.add(table)
            parent.setExpanded(group["name"] in ("Favorites", "In this mod"))
        self.tables.blockSignals(False)
        self._refresh_counts()

    def _refresh_counts(self) -> None:
        if not self.session.ready:
            return
        for i in range(self.tables.topLevelItemCount()):
            parent = self.tables.topLevelItem(i)
            for j in range(parent.childCount()):
                self._set_count(parent.child(j))

    def _set_count(self, item: QTreeWidgetItem) -> None:
        table = item.data(0, TABLE_ROLE)
        loaded = table in self.session._states
        modded_tables = self.session.mod.tables_with_files()
        if loaded:
            total, touched = self.session.table_counts(table)
            item.setText(1, f"{touched}" if touched else "")
        else:
            item.setText(1, "•" if table in modded_tables else "")
        item.setForeground(1, self.palette().placeholderText())
        item.setToolTip(1, "records in this mod" if loaded else "")

    def _table_counts_changed(self, table: str) -> None:
        for i in range(self.tables.topLevelItemCount()):
            parent = self.tables.topLevelItem(i)
            for j in range(parent.childCount()):
                child = parent.child(j)
                if child.data(0, TABLE_ROLE) == table:
                    self._set_count(child)
        if table == self.current_table:
            self._update_count()

    def _filter_tables(self, text: str) -> None:
        text = text.lower()
        for i in range(self.tables.topLevelItemCount()):
            parent = self.tables.topLevelItem(i)
            any_visible = False
            for j in range(parent.childCount()):
                child = parent.child(j)
                visible = not text or text in child.text(0).lower() or text in (child.data(0, TABLE_ROLE) or "")
                child.setHidden(not visible)
                any_visible |= visible
            parent.setHidden(not any_visible)
            if text:
                parent.setExpanded(True)

    def _table_selected(self) -> None:
        items = self.tables.selectedItems()
        if not items:
            return
        table = items[0].data(0, TABLE_ROLE)
        if table and table != self.current_table:
            self._show_table(table)

    def select_table(self, table: str) -> None:
        for i in range(self.tables.topLevelItemCount()):
            parent = self.tables.topLevelItem(i)
            for j in range(parent.childCount()):
                child = parent.child(j)
                if child.data(0, TABLE_ROLE) == table:
                    self.tables.blockSignals(True)
                    self.tables.setCurrentItem(child)
                    self.tables.blockSignals(False)
                    break
            else:
                continue
            break
        if table != self.current_table:
            self._show_table(table)

    def _show_table(self, table: str) -> None:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.current_table = table
            self.settings.last_table = table
            self.model.set_table(table)
            self.chk_desc.setVisible(self.model.has_desc)
            self.proxy.invalidate()
            self.view.sortByColumn(-1, Qt.AscendingOrder)
            header = self.view.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Interactive)
            for col, (key, _title) in enumerate(self.model.columns):
                width = {"#id": 90, "#name": 190, "#enum": 230, "#state": 90}.get(key, 120)
                self.view.setColumnWidth(col, width)
            title = self.session.knowledge.title(table)
            self.list_title.setText(f"{title}  <span style='color:{color('faint')};font-weight:400'>{table}</span>")
            self._update_count()
            errors = self.session.mod_errors(table)
            if errors:
                self.statusBar().showMessage(f"{table}: {len(errors)} mod file(s) the modloader would reject: " + "; ".join(errors[:3]), 20000)
            self._set_count_for(table)
            if self.proxy.rowCount():
                self.view.selectRow(0)
        finally:
            QApplication.restoreOverrideCursor()

    def _set_count_for(self, table: str) -> None:
        self._table_counts_changed(table)

    def _update_count(self, *args) -> None:
        if self.current_table and self.session.ready:
            total, touched = self.session.table_counts(self.current_table)
            shown = self.proxy.rowCount()
            self.list_count.setText(f"{shown} shown · {total} records · {touched} in {self.session.mod.name}")

    # -- records ----------------------------------------------------------------------
    def _row_selected(self, current: QModelIndex, _previous) -> None:
        if not current.isValid():
            return
        rid = self.proxy.data(current, ID_ROLE)
        if rid is None:
            return
        self.editor.show_record(self.current_table, rid)
        self._push_history(self.current_table, rid)

    @property
    def mode(self) -> str:
        current = self.workspaces.currentWidget()
        return {self.stages: "stages", self.maps: "maps", self.scripts: "scripts"}.get(current, "tables")

    def set_mode(self, mode: str) -> None:
        self.mode_tables.setChecked(mode == "tables")
        self.mode_stages.setChecked(mode == "stages")
        self.mode_maps.setChecked(mode == "maps")
        self.mode_scripts.setChecked(mode == "scripts")
        if mode == self.mode:
            return
        self.editor.commit_pending()
        self.stages.commit_pending()
        if mode == "stages":
            self.workspaces.setCurrentWidget(self.stages)
            self.stages.activate()
        elif mode == "maps":
            self.workspaces.setCurrentWidget(self.maps)
            self.maps.activate()
        elif mode == "scripts":
            self.workspaces.setCurrentWidget(self.scripts)
            self.scripts.activate()
        else:
            self.workspaces.setCurrentWidget(self.splitter)
        self.settings.extra["mode"] = mode

    def open_stage(self, stage_id: int) -> None:
        self.set_mode("stages")
        self.stages.open_stage(stage_id)

    def open_script(self, name: str) -> None:
        self.scripts.open_script(name)  # before showing the tab, which would open the last one first
        self.set_mode("scripts")

    def open_record(self, table: str, rid: int | str) -> None:
        if table == SCRIPT:
            self.open_script(rid)
            return
        if self.mode != "tables":
            self.set_mode("tables")
        if self.session.state(table, rid) is None:
            self.statusBar().showMessage(f"{table} #{rid} does not exist", 6000)
            return
        if table != self.current_table:
            self.filter.clear()
            self.status_filter.setCurrentIndex(0)
            self.select_table(table)
        row = self.model.rows.get(rid)
        if row is None:
            return
        index = self.proxy.mapFromSource(self.model.index(row, 0))
        if not index.isValid():
            self.filter.clear()
            self.status_filter.setCurrentIndex(0)
            index = self.proxy.mapFromSource(self.model.index(row, 0))
        self.view.selectionModel().setCurrentIndex(index, QItemSelectionModel.ClearAndSelect | QItemSelectionModel.Rows)
        self.view.scrollTo(index, QAbstractItemView.PositionAtCenter)
        self.editor.show_record(table, rid)

    def _list_menu(self, pos) -> None:
        index = self.view.indexAt(pos)
        if not index.isValid():
            return
        rid = self.proxy.data(index, ID_ROLE)
        menu = QMenu(self)
        menu.addAction("Clone as new record…", self.clone_record)
        if can_change(self.session, self.current_table, rid) is None and self.editor.rid == rid:
            menu.addAction("Change ID…", self.change_id)
        if self.current_table == "stage":
            menu.addAction("Open in stage editor", lambda: self.open_stage(rid))
        menu.addAction("Copy ID", lambda: QGuiApplication.clipboard().setText(str(rid)))
        enum = self.session.enum_name(self.current_table, rid)
        if enum:
            menu.addAction("Copy enum name", lambda: QGuiApplication.clipboard().setText(enum))
        state = self.session.state(self.current_table, rid)
        if state and state.dirty:
            menu.addAction("Save", lambda: self.editor.save())
            menu.addAction("Discard changes", lambda: self.session.discard(self.current_table, rid))
        menu.exec(self.view.viewport().mapToGlobal(pos))

    # -- history ------------------------------------------------------------------------
    def _push_history(self, table: str, rid: int) -> None:
        if self._navigating:
            return
        entry = (table, rid)
        if self.history_pos >= 0 and self.history[self.history_pos] == entry:
            return
        self.history = self.history[: self.history_pos + 1] + [entry]
        self.history = self.history[-200:]
        self.history_pos = len(self.history) - 1

    def _history_step(self, delta: int) -> None:
        target = self.history_pos + delta
        if 0 <= target < len(self.history):
            self.history_pos = target
            self._navigating = True
            try:
                self.open_record(*self.history[target])
            finally:
                self._navigating = False

    # -- actions --------------------------------------------------------------------------
    def _undo_text(self, text: str) -> None:
        self.btn_undo.setToolTip(f"Undo {text} (Ctrl+Z)")

    def _redo_text(self, text: str) -> None:
        self.btn_redo.setToolTip(f"Redo {text} (Ctrl+Y)")

    def _undo(self) -> None:
        if self.mode == "scripts":
            self.scripts.undo()
            return
        self.editor.commit_pending()
        self.stages.commit_pending()
        self.session.undo.undo()

    def _redo(self) -> None:
        if self.mode == "scripts":
            self.scripts.redo()
            return
        self.session.undo.redo()

    def new_record(self) -> None:
        self._new(None)

    def clone_record(self) -> None:
        if self.mode == "scripts":
            self.scripts.copy_current()
            return
        self._new(self.editor.rid if self.editor.table == self.current_table else None)

    def change_id(self) -> None:
        table, rid = self.editor.table, self.editor.rid
        if rid is None:
            return
        self.editor.commit_pending()
        self.editor._save_notes()
        reason = can_change(self.session, table, rid)
        if reason:
            self.statusBar().showMessage(reason, 8000)
            return
        dialog = ChangeIdDialog(self.session, table, rid, self)
        if not dialog.exec():
            return
        moves = dialog.plan.moves
        self.history = [(t, moves.get(r, r) if t == table else r) for t, r in self.history]
        self.open_record(table, moves[rid])
        moved = f"{len(moves)} records" if len(moves) > 1 else f"{table} #{rid}"
        self.statusBar().showMessage(f"Changed the ID of {moved}, updated {len(dialog.plan.refs)} references", 10000)

    def _new(self, template_rid) -> None:
        if self.mode == "stages":
            self.stages.new_stage()
            return
        if self.mode == "scripts":
            self.scripts.new_script()
            return
        if not self.session.ready or not self.current_table:
            return
        self.editor.commit_pending()
        if template_rid is None and self.editor.table == self.current_table:
            template_rid = self.editor.rid
        dialog = NewRecordDialog(self.session, self.current_table, template_rid, self)
        if dialog.exec():
            rid, enum, template = dialog.result_values()
            self.session.create_record(self.current_table, rid, template, enum)
            self.open_record(self.current_table, rid)
            self.statusBar().showMessage(f"Created {self.current_table} #{rid} (not saved yet — Ctrl+S)", 8000)

    def save_everything(self) -> None:
        self.editor.commit_pending()
        self.stages.commit_pending()
        dirty = self.session.dirty_records()
        if not dirty and not self._dirty_files():
            self.statusBar().showMessage("Nothing to save", 4000)
            return
        if not self.scripts.confirm_save():
            return
        report = self.session.save(dirty) if dirty else None
        if report is not None and not report.ok:
            QMessageBox.warning(self, "Not saved", "Nothing was written:\n\n" + "\n".join(report.errors[:30]))
            return
        written, errors = self.maps.save_files()
        if written:
            self.stages.map_files_changed()
        if errors:
            QMessageBox.warning(self, "Map files not saved", "\n".join(errors[:20]))
        scripts, errors = self.scripts.save_files()
        if errors:
            QMessageBox.warning(self, "Scripts not saved", "\n".join(errors[:20]))
        saved = len(report.saved) if report else 0
        removed = len(report.removed) if report else 0
        maps = f", {len(written)} map file(s)" if written else ""
        maps += f", {len(scripts)} script(s)" if scripts else ""
        self.statusBar().showMessage(f"Saved {saved} record file(s){maps}, removed {removed} — backups in {self.session.mod.backup_root}", 10000)
        self._update_dirty()

    def goto(self, text: str) -> None:
        dialog = GoToDialog(self.session, self)
        dialog.edit.setText(text)
        if dialog.exec() and dialog.choice:
            self.open_record(*dialog.choice)
        self.search.clear()

    def goto_dialog(self) -> None:
        if self.session.ready:
            self.goto("")

    def _dirty_files(self) -> int:
        """Unsaved maps and scripts (kept outside the record tables)."""
        return sum(getattr(self, name).dirty_count() for name in ("maps", "scripts") if hasattr(self, name))

    def _update_dirty(self) -> None:
        count = len(self.session.dirty_records()) if self.session.ready else 0
        count += self._dirty_files()
        self.save_all.setEnabled(count > 0)
        self.save_all.setText(f"Save all ({count})" if count else "Save all")
        self.setWindowModified(count > 0)
        name = self.session.mod.name if self.session.mod else ""
        self.setWindowTitle(f"D7 Database Editor {__version__} — {name}{' •' if count else ''}")

    def _desc_toggled(self, on: bool) -> None:
        self.settings.extra["filter_descriptions"] = on
        self.proxy.set_search_desc(on)

    def _language_changed(self) -> None:
        self.settings.language = self.lang.currentData()
        self.settings.save()
        if self.session.ready:
            table, rid, mode = self.current_table, self.editor.rid, self.mode
            self.session._label_cache.clear()
            self.refs.clear()
            self.editor._reset()
            self.model.set_table(table)
            if table and rid is not None:
                self.open_record(table, rid)
            self.scripts.language_changed()
            self.set_mode(mode)

    def _toggle_theme(self) -> None:
        self.settings.theme = "light" if self.settings.theme == "dark" else "dark"
        apply_theme(QApplication.instance(), self.settings.theme)
        self.settings.save()
        if self.session.ready and self.current_table:
            table, rid, mode = self.current_table, self.editor.rid, self.mode
            self.editor._reset()
            if rid is not None:
                self.open_record(table, rid)
            self.scripts.theme_changed()
            self.set_mode(mode)

    def _confirm_discard(self) -> bool:
        if not self.session.ready or not (self.session.dirty_records() or self._dirty_files()):
            return True
        count = len(self.session.dirty_records()) + self._dirty_files()
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved changes")
        box.setText(f"{count} record(s) or file(s) have unsaved changes.")
        save = box.addButton("Save all", QMessageBox.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.DestructiveRole)
        box.addButton("Cancel", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is save:
            self.save_everything()
            return not self.session.dirty_records() and not self._dirty_files()
        return box.clickedButton() is discard

    def closeEvent(self, event) -> None:
        if self.session.ready:
            self.editor.commit_pending()
            self.stages.commit_pending()
            self.editor._save_notes()
            if not self._confirm_discard():
                event.ignore()
                return
        self.settings.geometry = bytes(self.saveGeometry().toBase64()).decode()
        self.settings.splitter = bytes(self.splitter.saveState().toBase64()).decode()
        self.settings.save()
        event.accept()
