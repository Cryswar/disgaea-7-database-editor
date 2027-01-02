# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage editor workspace: stage browser, map view, preview still and unit inspector.

Everything is edited through the shared Session (undo, validation and saving are
the table editor's); shared rows are copied first according to the scope selector
(see editor/stages.py).
"""

from __future__ import annotations

import copy
import html

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..gamedata import modloader_repacks
from ..mapfile import MapFiles
from ..stages import (
    GEO,
    PB,
    PC,
    SCOPE_ALL,
    SCOPE_FAMILY,
    SCOPE_SLOT,
    STAGE,
    GroupRef,
    StageEditor,
    StageIndex,
    difficulty_name,
    dungeon_problems,
    family_notes,
    geo_cells,
    is_geo_symbol,
    is_object,
    layout,
    spawns_of,
    unit_title,
)
from .form import FormContext, RecordForm
from ..map3d import GAME_YAW
from .stage_3d import Map3DProvider, Preview3DView
from .stage_gl import GLSceneLoader, MapGLView
from .stage_map import GEO_COLORS, PANEL_COLORS, SIDE_COLORS, MapView
from .theme import color
from .widgets import Card, Chip, RefPicker, hline, set_prop

STAGE_ROLE = Qt.UserRole + 40
SEARCH_ROLE = Qt.UserRole + 42
FACE_BASE = 30000  # icon row = 30000 + character.windowFaceID (list portrait)
CATEGORY_TITLES = {
    "BATTLE": "Other battles",
    "DUEL": "Duels",
    "TOURNAMENT": "Tournament",
    "RANK": "Rank battles",
    "TSUMESHOGI": "Puzzle battles (Tsumeshogi)",
    "TOWN": "Towns",
    "VOTE": "Assembly",
    "TUTORIAL": "Tutorial",
    "ITEM": "Item World (random maps)",
}


def _cml(session, value) -> str:
    return session.cml(value) if isinstance(value, dict) else str(value or "")


class SlotContext(FormContext):
    """FormContext for a placed unit's rows that routes edits through the StageEditor."""

    def __init__(self, workspace: "StageWorkspace", table: str):
        super().__init__(workspace.session, workspace.refs, table, workspace.jumpRequested.emit, workspace.languages())
        self.workspace = workspace
        self.compact = True

    def commit(self, path: tuple, value, label: str = "") -> None:
        ws = self.workspace
        slot = ws.current_slot()
        if slot is None or self.rid is None:
            return
        text = f"{label or path[-1]} ({ws.slot_label(slot)})"
        if self.table == PC:
            ws.editor.edit_loadout(ws.stage_id, slot, path, value, text)
        else:
            ws.editor.edit_unit(ws.stage_id, slot, path, value, text)
        ws.refresh_soon()


class StageWorkspace(QWidget):
    jumpRequested = Signal(str, object)
    status = Signal(str)

    def __init__(self, session, refs, icons, parent=None):
        super().__init__(parent)
        self.session, self.refs, self.icons = session, refs, icons
        self.index = StageIndex(session)
        self.editor = StageEditor(session, self.index)
        self.maps: MapFiles | None = None
        self.stage_id: int | None = None
        self.lay = None
        self.grid = None
        self.selected_key = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(0)
        self._refresh_timer.timeout.connect(self.refresh)
        self._tree_dirty = True
        self.render3d = Map3DProvider(session)
        self.render3d.setParent(self)
        self.render3d.ready.connect(self._render3d_ready)
        self.yaw3d = GAME_YAW
        self.gl_loader = GLSceneLoader(session)
        self.gl_loader.setParent(self)
        self.gl_loader.ready.connect(lambda _path: self._show_gl())

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self._browser())
        self.splitter.addWidget(self._center())
        self.splitter.addWidget(self._inspector())
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([270, 790, 500])
        root.addWidget(self.splitter)

        session.loaded.connect(self._loaded)
        session.recordChanged.connect(self._record_changed)
        session.tableChanged.connect(lambda t: self._record_changed(t, 0))
        icons.iconReady.connect(self._icon_ready)
        icons.textureReady.connect(self._texture_ready)

    def languages(self) -> tuple[str, ...]:
        from ..env import LANGUAGES

        first = self.session.language
        return (first, *[l for l in LANGUAGES if l != first])

    # -- layout -------------------------------------------------------------------------
    def _browser(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("Sidebar")
        layout_ = QVBoxLayout(pane)
        layout_.setContentsMargins(8, 10, 4, 8)
        layout_.setSpacing(6)
        head = QLabel("STAGES")
        head.setObjectName("SectionLabel")
        layout_.addWidget(head)
        self.stage_filter = QLineEdit()
        self.stage_filter.setPlaceholderText("Filter stages (name, ID, enum)…")
        self.stage_filter.setClearButtonEnabled(True)
        self.stage_filter.textChanged.connect(self._filter_tree)
        layout_.addWidget(self.stage_filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.itemSelectionChanged.connect(self._tree_selected)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._tree_menu)
        layout_.addWidget(self.tree, 1)
        buttons = QHBoxLayout()
        self.btn_new_stage = QPushButton("+ New stage…")
        self.btn_new_stage.setToolTip("Copy the selected stage as a new stage")
        self.btn_new_stage.clicked.connect(self.new_stage)
        buttons.addWidget(self.btn_new_stage)
        layout_.addLayout(buttons)
        pane.setMinimumWidth(220)
        return pane

    def _center(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("EditorPane")
        layout_ = QVBoxLayout(pane)
        layout_.setContentsMargins(14, 10, 14, 6)
        layout_.setSpacing(6)
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(1)
        self.title = QLabel("Pick a stage")
        self.title.setObjectName("RecordTitle")
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("Muted")
        self.subtitle.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.subtitle.setWordWrap(True)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        scope_box = QVBoxLayout()
        scope_box.setSpacing(2)
        scope_label = QLabel("EDITS APPLY TO")
        scope_label.setObjectName("SectionLabel")
        self.scope = QComboBox()
        self.scope.addItem("This stage + its variants", SCOPE_FAMILY)
        self.scope.addItem("This stage / unit only (copy shared rows)", SCOPE_SLOT)
        self.scope.addItem("Every stage sharing the rows", SCOPE_ALL)
        self.scope.setToolTip(
            "Stages share enemy groups, unit rows and loadouts (a stage's first-clear, repeat and Carnage\n"
            "versions usually use the same enemy group).\n\n"
            "• This stage + its variants: shared rows are edited for all variants together (Normal/Carnage,\n"
            "  first clear/repeat); rows that stages outside the family also use are copied first.\n"
            "• This stage / unit only: anything shared is copied first, so only this stage changes\n"
            "  (use it to give one variant different enemies).\n"
            "• Every stage sharing the rows: edit shared rows in place, wherever they are used."
        )
        saved_scope = self.session.settings.extra.get("stage_scope", SCOPE_FAMILY)
        self.scope.setCurrentIndex(max(0, self.scope.findData(saved_scope)))
        self.editor.scope = self.scope.currentData()
        self.scope.currentIndexChanged.connect(self._scope_changed)
        scope_box.addWidget(scope_label)
        scope_box.addWidget(self.scope)
        head.addLayout(scope_box)
        layout_.addLayout(head)

        self.variants_box = QFrame()
        self.variants_box.setObjectName("Card")
        vl = QVBoxLayout(self.variants_box)
        vl.setContentsMargins(10, 6, 10, 6)
        vl.setSpacing(2)
        self.variants_label = QLabel("")
        self.variants_label.setWordWrap(True)
        self.variants_label.setTextFormat(Qt.RichText)
        self.variants_label.setTextInteractionFlags(Qt.TextBrowserInteraction)
        self.variants_label.linkActivated.connect(self._variant_link)
        vl.addWidget(self.variants_label)
        self.variants_box.setVisible(False)
        layout_.addWidget(self.variants_box)

        self.problem_box = QFrame()
        self.problem_box.setObjectName("Banner")
        self.problem_box.setProperty("level", "warning")
        pl = QHBoxLayout(self.problem_box)
        pl.setContentsMargins(10, 4, 10, 4)
        self.problem_label = QLabel("")
        self.problem_label.setWordWrap(True)
        pl.addWidget(self.problem_label)
        self.problem_box.setVisible(False)
        layout_.addWidget(self.problem_box)

        self.center_tabs = QTabWidget()
        self.center_tabs.setDocumentMode(True)
        layout_.addWidget(self.center_tabs, 1)

        # map tab
        map_page = QWidget()
        ml = QVBoxLayout(map_page)
        ml.setContentsMargins(0, 6, 0, 0)
        ml.setSpacing(4)
        bar = QHBoxLayout()
        self.view_mode = QComboBox()
        self.view_mode.addItem("Top-down (edit)", "top")
        self.view_mode.addItem("Isometric (view)", "iso")
        self.view_mode.currentIndexChanged.connect(self._mode_changed)
        bar.addWidget(self.view_mode)
        self.btn_rotate_view = QToolButton()
        self.btn_rotate_view.setText("Rotate view")
        self.btn_rotate_view.clicked.connect(self._rotate_view)
        self.btn_rotate_view.setEnabled(False)
        bar.addWidget(self.btn_rotate_view)
        self.chk_heights = QCheckBox("Heights")
        self.chk_heights.setToolTip("Write each walkable cell's height (map units; the map's floor height is its baseHeight)")
        self.chk_heights.toggled.connect(self._heights_toggled)
        bar.addWidget(self.chk_heights)
        self.chk_spawns = QCheckBox("Faces")
        self.chk_spawns.setChecked(True)
        self.chk_spawns.setToolTip("Draw portraits on units")
        self.chk_spawns.toggled.connect(lambda _c: self.refresh())
        bar.addWidget(self.chk_spawns)
        fit = QToolButton()
        fit.setText("Fit")
        fit.clicked.connect(lambda: self.map.fit())
        bar.addWidget(fit)
        bar.addStretch(1)
        self.cell_info = QLabel("")
        self.cell_info.setObjectName("Faint")
        bar.addWidget(self.cell_info)
        ml.addLayout(bar)
        geo_bar = QHBoxLayout()
        self.chk_geo = QCheckBox("Geo panels")
        self.chk_geo.setChecked(True)
        self.chk_geo.toggled.connect(self._geo_toggled)
        geo_bar.addWidget(self.chk_geo)
        self.btn_paint = QToolButton()
        self.btn_paint.setText("🖌 Paint")
        self.btn_paint.setCheckable(True)
        self.btn_paint.setToolTip("Paint geo panels: drag over cells (top-down view). Right-click a cell to pick its colour.")
        self.btn_paint.toggled.connect(self._paint_toggled)
        geo_bar.addWidget(self.btn_paint)
        self.paint_buttons = []
        names = self.session.knowledge.enum("geo_panel_color") if self.session.knowledge else {}
        for value in range(0, 7):
            b = QToolButton()
            b.setCheckable(True)
            b.setFixedSize(26, 22)
            colour = PANEL_COLORS.get(value)
            b.setStyleSheet(f"QToolButton {{ background: {colour}; border-radius: 4px; }} QToolButton:checked {{ border: 2px solid white; }}"
                            if colour else "QToolButton:checked { border: 2px solid white; }")
            b.setText("" if colour else "✕")
            b.setToolTip(names.get(value, str(value)) + (" (eraser)" if not value else ""))
            b.clicked.connect(lambda _c=False, v=value: self._pick_color(v))
            geo_bar.addWidget(b)
            self.paint_buttons.append((value, b))
        self.paint_value = 1
        self.paint_buttons[1][1].setChecked(True)
        self.geo_info = QLabel("")
        self.geo_info.setObjectName("Faint")
        self.geo_info.setWordWrap(True)
        geo_bar.addWidget(self.geo_info, 1)
        ml.addLayout(geo_bar)
        self.map = MapView()
        self.map.geoPainted.connect(self._geo_painted)
        self.map.colorPicked.connect(self._pick_color)
        self.map.selected.connect(self.select_key)
        self.map.moved.connect(self._moved)
        self.map.contextRequested.connect(self._map_menu)
        self.map.cellHovered.connect(self._cell_hovered)
        self.map_stack = QStackedWidget()
        self.map_empty = QLabel("")
        self.map_empty.setAlignment(Qt.AlignCenter)
        self.map_empty.setObjectName("Muted")
        self.map_empty.setWordWrap(True)
        self.map_stack.addWidget(self.map)
        self.map_stack.addWidget(self.map_empty)
        ml.addWidget(self.map_stack, 1)
        legend = QLabel(
            f"<span style='color:{SIDE_COLORS[1]}'>●</span> enemy &nbsp; "
            f"<span style='color:{SIDE_COLORS[0]}'>●</span> ally/guest &nbsp; "
            f"<span style='color:{SIDE_COLORS[2]}'>●</span> object &nbsp; ◆ geo symbol &nbsp; "
            f"<span style='color:#60a5fa'>■</span> your base &nbsp; <span style='color:#f97316'>■</span> enemy base panel &nbsp; "
            "◯ giant spot &nbsp; <span style='color:#fbbf24'>ring</span> = boss &nbsp; "
            "hatched = not walkable · drag to move · right-click for more"
        )
        legend.setObjectName("Faint")
        legend.setWordWrap(True)
        ml.addWidget(legend)
        self.center_tabs.addTab(map_page, "Map")

        # units tab
        units_page = QWidget()
        ul = QVBoxLayout(units_page)
        ul.setContentsMargins(0, 6, 0, 0)
        ubar = QHBoxLayout()
        self.btn_add_unit = QPushButton("+ Add unit…")
        self.btn_add_unit.setProperty("kind", "primary")
        self.btn_add_unit.setToolTip("Pick a character; creates its placement + loadout rows and adds it to this stage's enemy group")
        self.btn_add_unit.clicked.connect(self._add_unit_button)
        self.btn_dup_unit = QPushButton("Duplicate")
        self.btn_dup_unit.setToolTip("Copy the selected unit (new rows) onto a free cell next to it")
        self.btn_dup_unit.clicked.connect(self._duplicate_button)
        self.btn_giant = QPushButton("Jumbify")
        self.btn_giant.setToolTip("Make the selected unit a giant standing on one of the map's 4 giant spots")
        self.btn_giant.clicked.connect(self._toggle_giant_button)
        self.btn_del_unit = QPushButton("Delete unit")
        self.btn_del_unit.setProperty("kind", "danger")
        self.btn_del_unit.setToolTip("Remove the selected unit from this stage (and clean up its rows if nothing else uses them)")
        self.btn_del_unit.clicked.connect(self._delete_button)
        for b in (self.btn_add_unit, self.btn_dup_unit, self.btn_giant, self.btn_del_unit):
            ubar.addWidget(b)
        ubar.addStretch(1)
        self.units_hint = QLabel("")
        self.units_hint.setObjectName("Faint")
        ubar.addWidget(self.units_hint)
        ul.addLayout(ubar)
        self.unit_table = QTreeWidget()
        self.unit_table.setRootIsDecorated(False)
        self.unit_table.setAlternatingRowColors(True)
        self.unit_table.setHeaderLabels(["Unit", "Pos", "Lv", "AI", "Equipment", "Evilities", "Shared with", "Giant"])
        self.unit_table.setIconSize(QSize(24, 24))
        self.unit_table.itemSelectionChanged.connect(self._unit_table_selected)
        self.unit_table.header().setSectionResizeMode(QHeaderView.Interactive)
        for col, width in enumerate((230, 60, 50, 140, 280, 220, 160, 90)):
            self.unit_table.setColumnWidth(col, width)
        ul.addWidget(self.unit_table)
        self.center_tabs.addTab(units_page, "Units")

        # preview still tab
        still_page = QWidget()
        sl = QVBoxLayout(still_page)
        sl.setContentsMargins(0, 6, 0, 0)
        sbar = QHBoxLayout()
        sbar.addWidget(QLabel("Preview still"))
        self.tex_picker = RefPicker(self.refs, "texture")
        self.tex_picker.committed.connect(self._tex_picked)
        self.tex_picker.jump.connect(self.jumpRequested.emit)
        sbar.addWidget(self.tex_picker, 1)
        sl.addLayout(sbar)
        self.still = QLabel("")
        self.still.setAlignment(Qt.AlignCenter)
        self.still.setMinimumHeight(260)
        self.still.setObjectName("Muted")
        sl.addWidget(self.still, 3)
        hint = QLabel("Every stage still the game ships — click one to use it for this stage:")
        hint.setObjectName("Hint")
        sl.addWidget(hint)
        self.gallery = QListWidget()
        self.gallery.setViewMode(QListWidget.IconMode)
        self.gallery.setIconSize(QSize(192, 108))
        self.gallery.setResizeMode(QListWidget.Adjust)
        self.gallery.setMovement(QListWidget.Static)
        self.gallery.setSpacing(6)
        self.gallery.setUniformItemSizes(True)
        self.gallery.itemClicked.connect(self._gallery_clicked)
        sl.addWidget(self.gallery, 2)
        self.center_tabs.addTab(still_page, "Preview still")

        # interactive 3D view tab
        self.page_gl = QWidget()
        lg = QVBoxLayout(self.page_gl)
        lg.setContentsMargins(0, 6, 0, 0)
        lg.setSpacing(4)
        bar_gl = QHBoxLayout()
        for text, tip, yaw, pitch in (("Game angle", "The angle of the game's stage stills", 45.0, 38.0),
                                      ("Top", "Straight down", None, 89.0)):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, y=yaw, pt=pitch: self.glview.reset_camera(y, pt))
            bar_gl.addWidget(b)
        reset = QToolButton()
        reset.setText("Re-centre")
        reset.setToolTip("Centre and zoom on the map (Home)")
        reset.clicked.connect(lambda: self.glview.reset_camera())
        bar_gl.addWidget(reset)
        self.chk_ortho = QCheckBox("Flat (ortho)")
        self.chk_ortho.setToolTip("No perspective, like the game's battle camera")
        self.chk_ortho.toggled.connect(self._gl_options)
        bar_gl.addWidget(self.chk_ortho)
        self.chk_grid_gl = QCheckBox("Grid")
        self.chk_grid_gl.toggled.connect(self._gl_options)
        bar_gl.addWidget(self.chk_grid_gl)
        self.chk_geo_gl = QCheckBox("Geo panels")
        self.chk_geo_gl.setChecked(True)
        self.chk_geo_gl.toggled.connect(self._gl_options)
        bar_gl.addWidget(self.chk_geo_gl)
        self.info_gl = QLabel("")
        self.info_gl.setObjectName("Faint")
        self.info_gl.setWordWrap(True)
        bar_gl.addWidget(self.info_gl, 1)
        lg.addLayout(bar_gl)
        self.glview = MapGLView()
        self.glview.selected.connect(self.select_key)
        self.glview.moved.connect(self._moved)
        self.glview.contextRequested.connect(self._map_menu)
        self.glview.cellHovered.connect(lambda x, z: self.info_gl.setText(self._cell_text(x, z)))
        self.glview.glFailed.connect(self._gl_failed)
        self.stack_gl = QStackedWidget()
        self.empty_gl = QLabel("")
        self.empty_gl.setAlignment(Qt.AlignCenter)
        self.empty_gl.setObjectName("Muted")
        self.empty_gl.setWordWrap(True)
        self.stack_gl.addWidget(self.glview)
        self.stack_gl.addWidget(self.empty_gl)
        lg.addWidget(self.stack_gl, 1)
        hint_gl = QLabel("Left-drag: orbit · right-drag: pan · wheel: zoom · click a unit to inspect it · drag a unit onto "
                         "another cell to move it · right-click for more. White arrow = the way the unit faces.")
        hint_gl.setObjectName("Faint")
        hint_gl.setWordWrap(True)
        lg.addWidget(hint_gl)
        self.center_tabs.addTab(self.page_gl, "3D view")

        # 3D snapshot tab (software render, also the fallback without OpenGL)
        page3d = QWidget()
        self.page3d = page3d
        l3 = QVBoxLayout(page3d)
        l3.setContentsMargins(0, 6, 0, 0)
        l3.setSpacing(4)
        bar3 = QHBoxLayout()
        for text, delta, tip in (("◀ Turn", -90, "Turn the view 90° left"), ("Turn ▶", 90, "Turn the view 90° right")):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, d=delta: self._turn3d(d))
            bar3.addWidget(b)
        game_angle = QToolButton()
        game_angle.setText("Game angle")
        game_angle.setToolTip("The angle of the game's stage stills")
        game_angle.clicked.connect(lambda: self._turn3d(GAME_YAW - self.yaw3d))
        bar3.addWidget(game_angle)
        self.chk_units3d = QCheckBox("Units")
        self.chk_units3d.setChecked(True)
        self.chk_units3d.toggled.connect(lambda _c: self._show_3d())
        bar3.addWidget(self.chk_units3d)
        fit3 = QToolButton()
        fit3.setText("Fit")
        fit3.clicked.connect(lambda: self.view3d.fit())
        bar3.addWidget(fit3)
        self.info3d = QLabel("")
        self.info3d.setObjectName("Faint")
        self.info3d.setWordWrap(True)
        bar3.addWidget(self.info3d, 1)
        l3.addLayout(bar3)
        self.view3d = Preview3DView()
        self.view3d.selected.connect(self.select_key)
        self.stack3d = QStackedWidget()
        self.empty3d = QLabel("")
        self.empty3d.setAlignment(Qt.AlignCenter)
        self.empty3d.setObjectName("Muted")
        self.empty3d.setWordWrap(True)
        self.stack3d.addWidget(self.view3d)
        self.stack3d.addWidget(self.empty3d)
        l3.addWidget(self.stack3d, 1)
        hint3 = QLabel("Approximate render from the game's map models (no game lighting/effects; animated backdrops "
                       "left out). Units are drawn on top — click one to inspect it; edit positions in the Map tab.")
        hint3.setObjectName("Faint")
        hint3.setWordWrap(True)
        l3.addWidget(hint3)
        self.center_tabs.addTab(page3d, "3D snapshot")
        self.center_tabs.currentChanged.connect(self._center_tab_changed)
        self._gallery_queue: list[int] = []
        self._gallery_items: dict[int, QListWidgetItem] = {}
        return pane

    def _inspector(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("EditorPane")
        inner = QWidget()
        inner.setObjectName("EditorPane")
        self.insp = QVBoxLayout(inner)
        self.insp.setContentsMargins(10, 10, 14, 20)
        self.insp.setSpacing(10)

        # unit card
        self.unit_card = Card("Unit")
        head = QHBoxLayout()
        self.face = QLabel()
        self.face.setFixedSize(64, 64)
        self.face.setAlignment(Qt.AlignCenter)
        head.addWidget(self.face, 0, Qt.AlignTop)
        tl = QVBoxLayout()
        tl.setSpacing(2)
        self.unit_title = QLabel("")
        self.unit_title.setObjectName("CardTitle")
        self.unit_title.setWordWrap(True)
        self.unit_sub = QLabel("")
        self.unit_sub.setObjectName("Hint")
        self.unit_sub.setWordWrap(True)
        self.unit_sub.setTextInteractionFlags(Qt.TextSelectableByMouse)
        tl.addWidget(self.unit_title)
        tl.addWidget(self.unit_sub)
        chips = QHBoxLayout()
        self.chip_unit = Chip()
        self.chip_pc = Chip()
        chips.addWidget(self.chip_unit)
        chips.addWidget(self.chip_pc)
        chips.addStretch(1)
        tl.addLayout(chips)
        head.addLayout(tl, 1)
        self.unit_card.body_layout.addLayout(head)
        self.share_label = QLabel("")
        self.share_label.setWordWrap(True)
        self.share_label.setObjectName("Hint")
        self.share_label.setTextFormat(Qt.RichText)
        self.unit_card.body_layout.addWidget(self.share_label)
        self.loadout = QLabel("")
        self.loadout.setWordWrap(True)
        self.loadout.setTextFormat(Qt.RichText)
        self.loadout.setObjectName("Preview")
        self.loadout.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.unit_card.body_layout.addWidget(self.loadout)
        quick = QGridLayout()
        quick.setHorizontalSpacing(8)
        quick.addWidget(QLabel("Character"), 0, 0)
        self.chara_picker = RefPicker(self.refs, "character")
        self.chara_picker.committed.connect(lambda v: self._quick_loadout(("characterId",), v, "Character"))
        self.chara_picker.jump.connect(self.jumpRequested.emit)
        quick.addWidget(self.chara_picker, 0, 1)
        quick.addWidget(QLabel("Facing"), 1, 0)
        face_row = QHBoxLayout()
        self.facing_buttons = []
        for deg, text in ((0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")):
            b = QToolButton()
            b.setText(text)
            b.setCheckable(True)
            b.clicked.connect(lambda _c=False, d=deg: self._quick_unit(("rotY",), d, "Facing"))
            face_row.addWidget(b)
            self.facing_buttons.append((deg, b))
        face_row.addStretch(1)
        quick.addLayout(face_row, 1, 1)
        quick.addWidget(QLabel("Jumbified"), 2, 0)
        giant_row = QHBoxLayout()
        self.chk_giant = QCheckBox()
        self.chk_giant.setToolTip("Giant (Jumbified) unit: stands on a giant spot of the map instead of its own cell")
        self.chk_giant.clicked.connect(lambda on: self._set_giant(self._giant_choice() if on else None))
        giant_row.addWidget(self.chk_giant)
        self.giant_spot = QComboBox()
        for i in range(4):
            self.giant_spot.addItem(f"Giant spot G{i + 1}", i)
        self.giant_spot.activated.connect(lambda _i: self.chk_giant.isChecked() and self._set_giant(self.giant_spot.currentData()))
        giant_row.addWidget(self.giant_spot)
        self.giant_hint = QLabel("")
        self.giant_hint.setObjectName("Faint")
        self.giant_hint.setWordWrap(True)
        giant_row.addWidget(self.giant_hint, 1)
        quick.addLayout(giant_row, 2, 1)
        self.unit_card.body_layout.addLayout(quick)
        actions = QHBoxLayout()
        self.btn_open_pc = QPushButton("Loadout →")
        self.btn_open_pc.setToolTip("Open this unit's placement_character row in the table editor")
        self.btn_open_pc.clicked.connect(lambda: self._jump_slot(PC))
        self.btn_open_unit = QPushButton("Placement →")
        self.btn_open_unit.setToolTip("Open this unit's placement_battle row in the table editor")
        self.btn_open_unit.clicked.connect(lambda: self._jump_slot(PB))
        self.btn_unique = QPushButton("Make unique")
        self.btn_unique.setToolTip("Copy this unit's shared rows now so only this stage uses them")
        self.btn_unique.clicked.connect(self._make_unique)
        for b in (self.btn_open_pc, self.btn_open_unit, self.btn_unique):
            actions.addWidget(b)
        actions.addStretch(1)
        self.unit_card.body_layout.addLayout(actions)
        self.insp.addWidget(self.unit_card)

        self.pc_form = RecordForm(SlotContext(self, PC), columns=1)
        self.pc_card = Card("Loadout — all fields", collapsed=False)
        self.pc_card.body_layout.addWidget(self.pc_form)
        self.insp.addWidget(self.pc_card)
        self.pb_form = RecordForm(SlotContext(self, PB), columns=1)
        self.pb_card = Card("Placement — all fields", collapsed=True)
        self.pb_card.body_layout.addWidget(self.pb_form)
        self.insp.addWidget(self.pb_card)

        # stage card
        self.stage_card = Card("Stage")
        self.stage_info = QLabel("")
        self.stage_info.setWordWrap(True)
        self.stage_info.setTextFormat(Qt.RichText)
        self.stage_info.setObjectName("Preview")
        self.stage_info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.stage_card.body_layout.addWidget(self.stage_info)
        sb = QHBoxLayout()
        b = QPushButton("Stage row →")
        b.clicked.connect(lambda: self.stage_id and self.jumpRequested.emit(STAGE, self.stage_id))
        sb.addWidget(b)
        b2 = QPushButton("Map row →")
        b2.clicked.connect(lambda: self.lay and self.lay.map_row and self.jumpRequested.emit("map", self.lay.map_row["ID"]))
        sb.addWidget(b2)
        sb.addStretch(1)
        self.stage_card.body_layout.addLayout(sb)
        self.insp.addWidget(self.stage_card)
        stage_ctx = FormContext(self.session, self.refs, STAGE, self.jumpRequested.emit, self.languages())
        stage_ctx.compact = True
        self.stage_form = RecordForm(stage_ctx, columns=1)
        self.stage_form_card = Card("Stage — all fields", collapsed=True)
        self.stage_form_card.body_layout.addWidget(self.stage_form)
        self.insp.addWidget(self.stage_form_card)
        self.insp.addStretch(1)
        scroll.setWidget(inner)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(400)
        self._show_unit(None)
        return scroll

    # -- loading ------------------------------------------------------------------------
    def _loaded(self) -> None:
        self.maps = MapFiles(self.session.game_dir, self.session.mod.mod_dir)
        self.stage_id = None
        self.lay = None
        self._tree_dirty = True
        self._gallery_items.clear()
        self.gallery.clear()
        if self.isVisible():
            self.activate()

    def map_files_changed(self) -> None:
        """A .ced in the mod was written (Maps workspace): drop cached grids and 3D scenes."""
        if not self.session.ready:
            return
        self.maps = MapFiles(self.session.game_dir, self.session.mod.mod_dir)
        self.gl_loader.reset()
        self.render3d.reset()
        if self.stage_id is not None and self.isVisible():
            self.refresh()

    def activate(self) -> None:
        """Called when the workspace is shown."""
        if not self.session.ready:
            return
        if self._tree_dirty:
            self._fill_tree()
        if self.stage_id is None:
            last = self.session.settings.extra.get("last_stage")
            if isinstance(last, int) and self.session.get(STAGE, last) is not None:
                self.open_stage(last)

    def _record_changed(self, table: str, _rid: int) -> None:
        if table in (STAGE, "dungeon", "area"):
            self._tree_dirty = True
        if self.stage_id is not None and table in (STAGE, PB, PC, GEO, "map", "character", "item", "evility", "texture"):
            self.refresh_soon()
        if self._tree_dirty and self.isVisible():
            QTimer.singleShot(0, self._fill_tree_if_dirty)

    def _fill_tree_if_dirty(self) -> None:
        if self._tree_dirty:
            self._fill_tree()

    def refresh_soon(self) -> None:
        self._refresh_timer.start()

    # -- stage tree -----------------------------------------------------------------------
    def _fill_tree(self) -> None:
        self._tree_dirty = False
        session = self.session
        current = self.stage_id
        self.tree.blockSignals(True)
        self.tree.clear()
        placed: set[int] = set()
        bold = None

        def stage_item(parent, sid: int, variant=None) -> QTreeWidgetItem:
            stage = session.get(STAGE, sid)
            name = _cml(session, stage.get("name")) or session.enum_name(STAGE, sid)
            state = session.state(STAGE, sid)
            mark = " •" if state and (state.dirty or state.status != "vanilla") else ""
            item = QTreeWidgetItem([f"{variant.label if variant else name}{mark}"])
            item.setData(0, STAGE_ROLE, sid)
            item.setData(0, SEARCH_ROLE, f"{name} {variant.label if variant else ''} {sid} {session.enum_name(STAGE, sid)}".lower())
            tip = f"{name}\n{sid} · {session.enum_name(STAGE, sid)}"
            if variant is not None:
                tip += "\n" + self._variant_tip(variant)
            item.setToolTip(0, tip)
            if state and state.status == "new":
                item.setForeground(0, QColor(color("success")))
            elif state and (state.dirty or state.status == "modded"):
                item.setForeground(0, QColor(color("warning")))
            elif variant is not None and not variant.reachable:
                item.setForeground(0, QColor(color("faint")))
            if variant is not None and not variant.reachable:
                font = item.font(0)
                font.setItalic(True)
                item.setFont(0, font)
            parent.addChild(item)
            placed.add(sid)
            return item

        def group(title: str, expanded=False) -> QTreeWidgetItem:
            nonlocal bold
            item = QTreeWidgetItem([title])
            item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
            font = item.font(0)
            font.setBold(True)
            item.setFont(0, font)
            self.tree.addTopLevelItem(item)
            item.setExpanded(expanded)
            return item

        dungeon_order = {did: i for i, did in enumerate(session.ids("dungeon"))}
        families_by_area: dict[int, list] = {}
        for fam in self.index.all_families():
            if fam.dungeon_ids:
                families_by_area.setdefault(fam.area_id, []).append(fam)
        for fams in families_by_area.values():
            fams.sort(key=lambda f: min(dungeon_order.get(d, 1 << 30) for d in f.dungeon_ids))
        for aid in session.ids("area"):
            area = session.get("area", aid)
            fams = families_by_area.pop(aid, [])
            if not fams:
                continue
            area_item = group(_cml(session, area.get("name")) or session.enum_name("area", aid))
            area_item.setData(0, Qt.UserRole + 41, aid)
            for fam in fams:
                self._family_item(area_item, fam, stage_item)
        for aid, fams in families_by_area.items():
            area_item = group(f"Area {aid} (no area row)")
            for fam in fams:
                self._family_item(area_item, fam, stage_item)
        rest: dict[str, list[int]] = {}
        for sid in session.ids(STAGE):
            if sid in placed:
                continue
            parts = session.enum_name(STAGE, sid).split("_")
            key = parts[2] if len(parts) > 2 else "OTHER"
            state = session.state(STAGE, sid)
            if state and state.status == "new":
                key = "NEW"
            rest.setdefault(key, []).append(sid)
        if "NEW" in rest:
            g = group("New stages (this mod)", True)
            for sid in rest.pop("NEW"):
                stage_item(g, sid)
        for key in list(CATEGORY_TITLES) + sorted(k for k in rest if k not in CATEGORY_TITLES):
            if key not in rest:
                continue
            g = group(CATEGORY_TITLES.get(key, key.title()))
            for sid in rest[key]:
                stage_item(g, sid)
        self.tree.blockSignals(False)
        if self.stage_filter.text():
            self._filter_tree(self.stage_filter.text())
        if current is not None:
            self._select_tree(current)

    def _family_item(self, parent, fam, stage_item) -> None:
        """A stage and its variants: one node, children labelled by role."""
        session = self.session
        if len(fam.variants) == 1:
            stage_item(parent, fam.variants[0].stage_id)
            return
        first = session.get(STAGE, fam.name_stage)
        name = _cml(session, first.get("name")) if first else ""
        item = QTreeWidgetItem([name or session.enum_name(STAGE, fam.name_stage)])
        item.setToolTip(0, "Variants of one stage. The game plays one of them depending on the difficulty\n"
                           "(Normal/Carnage dungeon) and how often the stage was cleared.\n"
                           "Dungeons: " + ", ".join(str(d) for d in fam.dungeon_ids))
        item.setFlags(item.flags() & ~Qt.ItemIsSelectable)
        parent.addChild(item)
        played = [v for v in fam.variants if v.dungeon_id]
        for v in played + [v for v in fam.variants if not v.dungeon_id]:
            if session.get(STAGE, v.stage_id) is not None:
                stage_item(item, v.stage_id, v)

    def _variant_tip(self, v) -> str:
        if not v.dungeon_id:
            return "No dungeon lists this row, so the game never plays it (a template the variants were copied from)."
        d = self.session.get("dungeon", v.dungeon_id) or {}
        e = (d.get("stage") or [{}])[v.entry] if v.entry < len(d.get("stage") or []) else {}
        cap = e.get("clearCount", -1)
        when = "always (once reached)" if cap < 0 else ("until the stage is cleared once" if cap == 0 else f"while cleared at most {cap}×")
        text = f"{difficulty_name(v.difficulty)} dungeon {v.dungeon_id}, entry {v.entry + 1}: plays {when}"
        if e.get("condOnFlag") or e.get("condOffFlag"):
            text += " and its flag conditions pass"
        if not v.reachable:
            text += "\nNever plays: an earlier entry always matches first."
        return text

    def _filter_tree(self, text: str) -> None:
        text = text.lower().strip()

        def visit(item: QTreeWidgetItem) -> bool:
            sid = item.data(0, STAGE_ROLE)
            if sid is not None:
                hay = item.data(0, SEARCH_ROLE) or f"{item.text(0)} {sid} {self.session.enum_name(STAGE, sid)}".lower()
                visible = not text or text in hay
            else:
                visible = False
                for i in range(item.childCount()):
                    visible |= visit(item.child(i))
                if text and visible:
                    item.setExpanded(True)
            item.setHidden(not visible)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))

    def _select_tree(self, sid: int) -> None:
        def find(item):
            if item.data(0, STAGE_ROLE) == sid:
                return item
            for i in range(item.childCount()):
                hit = find(item.child(i))
                if hit is not None:
                    return hit
            return None

        for i in range(self.tree.topLevelItemCount()):
            hit = find(self.tree.topLevelItem(i))
            if hit is not None:
                self.tree.blockSignals(True)
                self.tree.setCurrentItem(hit)
                self.tree.scrollToItem(hit)
                self.tree.blockSignals(False)
                return

    def _tree_selected(self) -> None:
        items = self.tree.selectedItems()
        if items and items[0].data(0, STAGE_ROLE) is not None:
            self.open_stage(items[0].data(0, STAGE_ROLE))

    def _tree_menu(self, pos) -> None:
        item = self.tree.itemAt(pos)
        sid = item.data(0, STAGE_ROLE) if item else None
        if sid is None:
            return
        menu = QMenu(self)
        menu.addAction("Copy as new stage…", lambda: self.new_stage(sid))
        menu.addAction("Open stage row in table editor", lambda: self.jumpRequested.emit(STAGE, sid))
        menu.addAction("Copy stage ID", lambda: QGuiApplication.clipboard().setText(str(sid)))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    # -- stage --------------------------------------------------------------------------
    def open_stage(self, sid: int) -> None:
        if self.session.get(STAGE, sid) is None:
            return
        self.commit_pending()
        if sid != self.stage_id:
            self.selected_key = None
            self.map.selected_key = None
            self.map._fit_pending = True
        self.stage_id = sid
        self.session.settings.extra["last_stage"] = sid
        self._select_tree(sid)
        self.refresh()

    def refresh(self) -> None:
        if self.stage_id is None or not self.session.ready:
            return
        session = self.session
        self.lay = lay = layout(session, self.stage_id)
        if lay is None:
            self.stage_id = None
            return
        stage = lay.stage
        map_row = lay.map_row
        grid = None
        map_problem = ""
        if stage.get("mapType") == 1:
            map_problem = "Random map (Item World style): the layout is generated, there is no fixed map to show."
        elif map_row is None:
            map_problem = f"Map row {stage.get('mapID')} does not exist."
        else:
            grid = self.maps.grid(map_row.get("mapFileName", ""))
            if grid is None:
                map_problem = self.maps.error(map_row.get("mapFileName", "")) or "Map file could not be read."
        if grid is not self.grid:
            self.map.set_grid(grid, (map_row or {}).get("baseHeight", 0))
            self.grid = grid
        self._header()
        self._show_variants()
        problems = list(lay.problems)
        problems += self._placement_problems()
        problems += self._variant_problems()
        self.problem_label.setText("\n".join(problems[:6]) + (f"\n… {len(problems) - 6} more" if len(problems) > 6 else ""))
        self.problem_box.setVisible(bool(problems))
        if grid is None:
            self.map.geo = {}
            self.map_empty.setText(map_problem)
            self.map_stack.setCurrentWidget(self.map_empty)
        else:
            self.map_stack.setCurrentWidget(self.map)
            self.map.geo = geo_cells(session, stage.get("geoPanelID", 0))
            self.map.rebuild(self._markers())
        self._geo_status()
        self._fill_unit_table()
        self._show_gl()
        self._show_3d()
        self._stage_info()
        self.stage_form.load(self.stage_id)
        self._show_still()
        if self.selected_key is not None and self._key_valid(self.selected_key) is False:
            self.selected_key = None
        self._show_unit(self.selected_key)

    def _header(self) -> None:
        session, lay = self.session, self.lay
        stage = lay.stage
        name = _cml(session, stage.get("name")) or session.enum_name(STAGE, self.stage_id)
        self.title.setText(name)
        bits = [f"{self.stage_id} · {session.enum_name(STAGE, self.stage_id)}"]
        area = session.get("area", stage.get("areaID", 0))
        if area:
            bits.append(_cml(session, area.get("name")))
        fam = self.index.family(self.stage_id)
        variant = fam.variant(self.stage_id) if fam else None
        if variant is not None and len(fam.variants) > 1:
            bits.append(variant.label)
        if self.grid is not None:
            bits.append(f"{self.grid.width}×{self.grid.depth} map, {self.grid.model_count} scene models")
        self.subtitle.setText("   ·   ".join(bits))

    # -- variants -------------------------------------------------------------------------
    def _scope_changed(self, _index: int) -> None:
        self.editor.scope = self.scope.currentData()
        self.session.settings.extra["stage_scope"] = self.editor.scope
        if self.stage_id is not None:
            self.refresh_soon()

    def _variant_problems(self) -> list[str]:
        fam = self.index.family(self.stage_id)
        dids = fam.dungeon_ids if fam else self.index.dungeons_of(self.stage_id)
        out = []
        for did in dids:
            d = self.session.get("dungeon", did) or {}
            for msg in dungeon_problems(self.session, did):
                out.append(f"{difficulty_name(d.get('difficulty', 0))} dungeon {did}: {msg}")
        return out

    def _show_variants(self) -> None:
        session, sid = self.session, self.stage_id
        fam = self.index.family(sid)
        if fam is None or not fam.dungeon_ids:
            # only battle stages are expected to sit in a dungeon (towns, Item World, … are not)
            state = session.state(STAGE, sid)
            is_new = state is not None and state.vanilla is None
            if fam is None and not is_new and not session.enum_name(STAGE, sid).startswith("STAGE_ID_BATTLE"):
                self.variants_box.setVisible(False)
                return
        accent, faint, warn = color("accent"), color("faint"), color("warning")

        def link(stage_id: int) -> str:
            text = str(stage_id) if session.get(STAGE, stage_id) is not None else f"{stage_id} (missing)"
            if stage_id == sid:
                return f"<b>▶ {text}</b>"
            return f"<a href='stage:{stage_id}' style='color:{accent}'>{text}</a>"

        lines = []
        if fam is None or not fam.dungeon_ids:
            lines.append(f"<span style='color:{warn}'>No dungeon lists this stage, so the stage list never offers it "
                         "(only an event script could start it).</span>")
        else:
            current = fam.variant(sid)
            if current is not None and not current.dungeon_id:
                lines.append(f"<span style='color:{warn}'><b>Template row:</b> no dungeon lists it, so the game never plays "
                             "it and edits here change nothing in game. Edit the played variants below.</span>")
            for did in fam.dungeon_ids:
                d = session.get("dungeon", did) or {}
                entries = d.get("stage") or []
                parts = []
                for v in [v for v in fam.variants if v.dungeon_id == did]:
                    style = "" if v.reachable else f" style='color:{faint}'"
                    parts.append(f"<span{style}>{v.role}: {link(v.stage_id)}</span>")
                for i, e in enumerate(entries):
                    if session.get(STAGE, e.get("ID", 0)) is None:
                        parts.append(f"<span style='color:{warn}'>entry {i + 1}: stage {e.get('ID', 0)} missing</span>")
                actions = []
                if len(entries) > 1:
                    actions.append(f"<a href='same:{did}' style='color:{accent}'>use one stage for every clear</a>")
                elif len(entries) == 1:
                    actions.append(f"<a href='split:{did}' style='color:{accent}'>split into first clear / repeat</a>")
                actions.append(f"<a href='dungeon:{did}' style='color:{accent}'>dungeon row</a>")
                lines.append(f"<b>{difficulty_name(d.get('difficulty', 0))}</b> "
                             f"<span style='color:{faint}'>(dungeon {did})</span> &nbsp; "
                             + " &nbsp;→&nbsp; ".join(parts)
                             + f" &nbsp; <span style='color:{faint}'>[</span>" + " · ".join(actions)
                             + f"<span style='color:{faint}'>]</span>")
            templates = [v for v in fam.variants if not v.dungeon_id]
            if templates:
                lines.append(f"<span style='color:{faint}'>Never played (no dungeon lists it): </span>"
                             + ", ".join(link(v.stage_id) for v in templates))
            for note in family_notes(session, fam):
                lines.append(f"<span style='color:{faint}'>Note: {note}.</span>")
            played = [v for v in fam.variants if v.dungeon_id]
            if len(played) > 1 and self.editor.scope == SCOPE_FAMILY:
                gid = session.get(STAGE, sid).get("placementBattleID", 0)
                sharing = [v for v in played if session.get(STAGE, v.stage_id).get("placementBattleID", 0) == gid]
                if gid and len(sharing) > 1:
                    lines.append(f"<span style='color:{faint}'>Unit edits apply to the {len(sharing)} variants that share "
                                 "this enemy group. To give one variant different enemies, set <i>Edits apply to</i> "
                                 "to <i>This stage / unit only</i>.</span>")
        self.variants_label.setText("<br>".join(lines))
        self.variants_label.setToolTip(
            "Each difficulty has its own dungeon row with an ordered list of stages. The game plays the first\n"
            "entry whose conditions pass: 'first clear' (clearCount 0) until the stage is cleared once, then the\n"
            "next entry ('repeat', clearCount -1 = always). Rows no dungeon lists are never played.")
        self.variants_box.setVisible(True)

    def _variant_link(self, href: str) -> None:
        kind, _, value = href.partition(":")
        target = int(value) if value.lstrip("-").isdigit() else 0
        if kind == "stage":
            self.open_stage(target)
        elif kind == "dungeon":
            self.jumpRequested.emit("dungeon", target)
        elif kind == "same":
            self._same_every_clear(target)
        elif kind == "split":
            self._split_variants(target)

    def _same_every_clear(self, did: int) -> None:
        session = self.session
        d = session.get("dungeon", did)
        entries = list((d or {}).get("stage") or [])
        if len(entries) < 2:
            return
        ids = [e.get("ID", 0) for e in entries]
        keep = self.stage_id if self.stage_id in ids else ids[0]
        entry = dict(next(e for e in entries if e.get("ID") == keep))
        dropped = [i for i in ids if i != keep]

        def name(x: int) -> str:
            return f"{x} · {session.enum_name(STAGE, x)}"

        message = (f"Make the {difficulty_name(d.get('difficulty', 0))} dungeon play\n\n    {name(keep)}\n\non every clear?\n\n"
                   "Its list becomes one entry (clearCount -1, 'Back to Square One' flag on). These rows stop being "
                   "played and stay in the mod as unused rows (delete them in the table editor if you like):\n\n    "
                   + "\n    ".join(name(x) for x in dropped))
        if QMessageBox.question(self, "One stage for every clear", message) != QMessageBox.Yes:
            return
        entry.update({"clearCount": -1, "isFirstTimeConfiguration": 1})
        session.set_value("dungeon", did, ("stage",), [entry], "Use one stage for every clear")
        self._tree_dirty = True
        self.open_stage(keep)
        self.status.emit(f"Dungeon {did} now plays stage {keep} on every clear (not saved yet — Save all)")

    def _split_variants(self, did: int) -> None:
        session = self.session
        d = session.get("dungeon", did)
        entries = list((d or {}).get("stage") or [])
        if len(entries) != 1 or session.get(STAGE, entries[0].get("ID", 0)) is None:
            return
        first = dict(entries[0])
        sid = first["ID"]
        enum = session.enum_name(STAGE, sid)
        base = enum[: -len("_FIRST")] if enum.endswith("_FIRST") else enum
        taken = {session.enum_name(STAGE, r) for r in session.ids(STAGE)}
        new_enum = f"{base}_REPEAT" if f"{base}_REPEAT" not in taken else self.editor.unique_enum(STAGE, f"{base}_REPEAT")
        with self.editor._macro("Split first clear / repeat"):
            record = copy.deepcopy(session.get(STAGE, sid))
            record["refID"] = sid
            new_id = session.suggest_id(STAGE, sid)
            session.create_record(STAGE, new_id, record, new_enum)
            first.update({"clearCount": 0, "isFirstTimeConfiguration": 1})
            repeat = {"ID": new_id, "clearCount": -1, "isFirstTimeConfiguration": 0,
                      "condOnFlag": list(first.get("condOnFlag") or []), "condOffFlag": list(first.get("condOffFlag") or [])}
            session.set_value("dungeon", did, ("stage",), [first, repeat])
        self._tree_dirty = True
        self.open_stage(new_id)
        self.status.emit(f"Created repeat stage {new_id} ({new_enum}); it shares the first clear's enemies until you "
                         "edit one with 'This stage / unit only' (not saved yet — Save all)")

    def _placement_problems(self) -> list[str]:
        out = []
        grid = self.grid
        if grid is None:
            return out
        for slot in self.lay.slots:
            if slot.unit is None or slot.role == "spawn" or (slot.unit or {}).get("isGiant"):
                continue
            x, z = slot.pos
            cell = grid.cell(x, z)
            if cell is None:
                out.append(f"{self.slot_label(slot)} is off the map at ({x}, {z})")
            elif cell.blocked:
                out.append(f"{self.slot_label(slot)} stands on a non-walkable cell ({x}, {z})")
        start = self.lay.stage.get("startPos") or []
        if len(start) >= 2 and not grid.walkable(start[0], start[1]):
            out.append(f"Your base panel ({start[0]}, {start[1]}) is not on a walkable cell")
        seen: dict[tuple, str] = {}
        for slot in self.lay.slots:
            if slot.role != "unit" or slot.unit is None:
                continue
            label = self.slot_label(slot) + ("'s arena cell (giant)" if slot.unit.get("isGiant") else "")
            if slot.pos in seen:
                out.append(f"{label} shares cell {slot.pos} with {seen[slot.pos]} — in game they spawn stacked")
            seen[slot.pos] = label
        return out

    def slot_label(self, slot) -> str:
        return unit_title(self.session, slot)

    # -- markers ----------------------------------------------------------------------------
    def _face(self, slot) -> QPixmap | None:
        if not self.chk_spawns.isChecked() or slot.chara is None:
            return None
        wf = slot.chara.get("windowFaceID", 0)
        return self.icons.pixmap(FACE_BASE + wf, 64) if wf else None

    def _icon_ready(self, icon_id: int) -> None:
        if self.lay is not None and icon_id >= FACE_BASE:
            self.refresh_soon()

    def _markers(self) -> list[dict]:
        session, lay, grid = self.session, self.lay, self.grid
        map_row = lay.map_row or {}
        out = []
        base_h = map_row.get("baseHeight", 0)

        def h(x, z):
            cell = grid.cell(x, z) if grid else None
            return cell.height if cell else base_h

        giants = map_row.get("giantInfo") or []
        for i, g in enumerate(giants):
            gx, gz = g.get("deployPosX", 0), g.get("deployPosZ", 0)
            if (gx, gz) == (0, 0) and not g.get("deployRot"):
                continue
            out.append({"key": ("giant", i), "kind": "giant", "x": gx, "z": gz, "fill": "#c084fc", "text": f"G{i + 1}",
                        "radius": 46.0 if self.map.mode == "top" else 30.0, "height": base_h,
                        "facing": g.get("deployRot"), "tip": f"Giant deploy spot {i + 1} ({gx}, {gz}), facing {g.get('deployRot')}°  (map row)"})
        start = lay.stage.get("startPos") or []
        if len(start) >= 2:
            out.append({"key": ("start",), "kind": "base", "x": start[0], "z": start[1], "fill": "#3b82f6", "text": "B",
                        "height": h(start[0], start[1]), "bad": grid is not None and not grid.walkable(start[0], start[1]),
                        "tip": f"Your base panel ({start[0]}, {start[1]}) — stage.startPos"})
        for slot in lay.slots:
            if slot.role == "spawn" or slot.unit is None:
                continue
            unit = slot.unit
            x, z = slot.pos
            pc = slot.pc or {}
            giant = bool(unit.get("isGiant"))
            if giant:
                gi = unit.get("giantIndex", 0)
                g = giants[gi] if gi < len(giants) else {}
                out.append({"key": ("gcell", slot.key), "kind": "gcell", "x": x, "z": z, "height": h(x, z),
                            "fill": "#c084fc", "text": f"G{gi + 1}", "radius": 17.6 if self.map.mode == "top" else 14.0,
                            "bad": grid is not None and not grid.walkable(x, z),
                            "tip": f"{self.slot_label(slot)}'s cell on the arena ({x}, {z}) — placement posX/posZ.\n"
                                   "The giant itself stands at its giant spot; this cell counts as occupied in game,\n"
                                   "so keep other units off it (vanilla puts it 10–12 cells in front of the spot).\n"
                                   "Drag to move it."})
                x, z = g.get("deployPosX", x), g.get("deployPosZ", z)
            spec = {"key": slot.key, "x": x, "z": z, "height": h(x, z), "facing": unit.get("rotY", 0),
                    "tip": self._slot_tip(slot)}
            if slot.role == "panel":
                spawns = spawns_of(lay, slot)
                spec.update(kind="panel", fill="#f97316", text="EB", badge=f"×{len(spawns)}")
            elif is_geo_symbol(slot):
                spec.update(kind="geo", fill=GEO_COLORS.get(pc.get("geoColor", 0), "#9ca3af"), facing=None)
                effect = pc.get("geoEffect", 0)
                spec["badge"] = str(effect) if effect else ""
            else:
                side = 2 if is_object(slot) else pc.get("npcType", 1)
                spec.update(kind="unit", fill=SIDE_COLORS.get(side, "#ef6b73"), pixmap=self._face(slot),
                            badge=f"{pc.get('level', 0)}", text="" if self._face(slot) else (self.session.label("character", slot.chara_id) or "?")[:2])
                if pc.get("bossFlag"):
                    spec["ring"] = "#fbbf24"
                if giant:
                    spec["radius"] = 40.0 if self.map.mode == "top" else 26.0
            if grid is not None and not giant:
                spec["bad"] = not grid.walkable(x, z)
            out.append(spec)
        return out

    def _item_short(self, item_id: int) -> str:
        """'Sword R12 · Excalibur' style text for tables and tooltips."""
        session = self.session
        name = session.label("item", item_id) or str(item_id)
        record = session.get("item", item_id)
        if not record:
            return name
        kind = session.item_type_name(record.get("type", 0))
        rank = f" R{record['rank']}" if record.get("rank") else ""
        return f"{name} ({kind}{rank})"

    def _slot_tip(self, slot) -> str:
        lines = [self.slot_label(slot), f"({slot.pos[0]}, {slot.pos[1]}) · {slot.ref.label()} #{slot.index + 1}"]
        pc = slot.pc or {}
        equips = [self._item_short(e) for e in pc.get("equipId", []) if e]
        if equips:
            lines.append("Equip: " + ", ".join(equips))
        evs = [e for e in pc.get("evilityList", []) if e]
        if evs:
            lines.append("Evilities:")
            for e in evs:
                desc = self.session.description("evility", e)
                lines.append(f"  • {self.session.label('evility', e) or e}" + (f": {desc}" if desc else ""))
        return "\n".join(lines)

    # -- selection ----------------------------------------------------------------------------
    def _key_valid(self, key) -> bool:
        if key is None:
            return True
        if key[0] in ("start", "giant"):
            return True
        return self.lay is not None and self.lay.slot(key) is not None

    def current_slot(self):
        if self.lay is None or self.selected_key is None or self.selected_key[0] in ("start", "giant"):
            return None
        return self.lay.slot(self.selected_key)

    def select_key(self, key) -> None:
        if key is not None and key[0] == "gcell":
            key = key[1]
        self.commit_pending()
        self.selected_key = key
        self.map.set_selected(key)
        self.view3d.set_selected(key)
        self.glview.set_selected(key)
        self._show_unit(key)
        self._sync_unit_table()

    def _show_unit(self, key) -> None:
        slot = self.lay.slot(key) if (self.lay is not None and key is not None and key[0] not in ("start", "giant")) else None
        has = slot is not None and slot.unit is not None
        self.unit_card.setVisible(has)
        self.pc_card.setVisible(has and slot.pc is not None)
        self.pb_card.setVisible(has)
        if not has:
            return
        session = self.session
        pc = slot.pc or {}
        unit = slot.unit
        self.unit_card.toggle.setText("▾  " + {"unit": "Unit", "panel": "Enemy base panel", "spawn": "Spawned unit"}[slot.role])
        self.unit_title.setText(self.slot_label(slot))
        chara = slot.chara or {}
        cls = session.label("characlass", chara.get("classID", 0)) if chara.get("classID") else ""
        self.unit_sub.setText(
            f"({slot.pos[0]}, {slot.pos[1]}) · facing {unit.get('rotY', 0)}° · {slot.ref.label()} entry {slot.index + 1}"
            + (f" · class {cls}" if cls else "")
            + f"\nunit row {slot.unit_id} · loadout {slot.pc_id} · character {slot.chara_id}"
        )
        pix = self._face(slot) if slot.chara else None
        if pix is None and slot.chara:
            pix = self.icons.pixmap(FACE_BASE + chara.get("windowFaceID", 0), 64)
        self.face.setPixmap(pix if pix is not None else QPixmap())
        for status_chip, table, rid in ((self.chip_unit, PB, slot.unit_id), (self.chip_pc, PC, slot.pc_id)):
            state = session.state(table, rid)
            if state is None:
                status_chip.set("", "info")
                continue
            text = {"vanilla": "vanilla", "modded": "in mod", "new": "new"}[state.status]
            label = "placement" if table == PB else "loadout"
            status_chip.set(f"{label}: {text}{' • unsaved' if state.dirty else ''}", "dirty" if state.dirty else state.status)
        share = self.editor.sharing(self.stage_id, slot)
        self.share_label.setText(self._share_text(share))
        self.loadout.setText(self._loadout_html(slot))
        self.chara_picker.set_value(pc.get("characterId", 0))
        for deg, button in self.facing_buttons:
            button.setChecked(unit.get("rotY", 0) == deg)
        giant = bool(unit.get("isGiant"))
        self.chk_giant.setChecked(giant)
        self.chk_giant.setEnabled(slot.role == "unit")
        gi = unit.get("giantIndex", 0)
        for i in range(4):
            g = ((self.lay.map_row or {}).get("giantInfo") or [{}] * 4)[i] if i < len((self.lay.map_row or {}).get("giantInfo") or []) else {}
            where = f"({g.get('deployPosX', 0)}, {g.get('deployPosZ', 0)})" if self.editor.giant_spot_set(self.lay.map_row, i) else "not set yet"
            self.giant_spot.setItemText(i, f"G{i + 1} — {where}")
        self.giant_spot.setCurrentIndex(gi if 0 <= gi < 4 else 0)
        self.giant_spot.setEnabled(giant)
        self.giant_hint.setText("Drag the G marker on the map to move this spot (it is stored on the map row)." if giant else "")
        self.btn_unique.setEnabled(bool(share["unit_stages"] or share["pc_stages"] or share["group_stages"] or share["unit_refs"] > 1 or share["pc_refs"] > 1))
        self.pc_form.ctx.rid = slot.pc_id
        if slot.pc is not None:
            self.pc_form.load(slot.pc_id)
        self.pb_form.load(slot.unit_id)

    # -- unit buttons / giants -------------------------------------------------------------
    def _giant_choice(self) -> int:
        slot = self.current_slot()
        return self.editor.free_giant_index(self.lay, slot)

    def _set_giant(self, index) -> None:
        slot = self.current_slot()
        if slot is None or slot.role != "unit":
            return
        mid = (self.lay.map_row or {}).get("ID", 0)
        others = set(self.editor.stages_of_map(mid)) - {self.stage_id} if mid else set()
        self.editor.set_giant(self.stage_id, slot, index)
        if index is None:
            self.status.emit("Unit is normal size again (it returns to its own cell)")
        else:
            note = ""
            new_mid = self.session.get(STAGE, self.stage_id).get("mapID", 0)
            if new_mid != mid:
                note = " — the map row was copied for this stage"
            elif others and not self.editor.giant_spot_set(self.session.get("map", mid), index):
                note = f" — shared map row, also used by {len(others)} other stage(s)"
            self.status.emit(f"Jumbified on giant spot G{index + 1}{note}. Drag the G marker to reposition it.")
        self.refresh_soon()

    def _toggle_giant_button(self) -> None:
        slot = self.current_slot()
        if slot is None:
            return
        self._set_giant(None if (slot.unit or {}).get("isGiant") else self._giant_choice())

    def _spawn_cell(self):
        """A free walkable cell for a new unit: next to the selection, else near the map centre."""
        slot = self.current_slot()
        if slot is not None and slot.role != "spawn":
            return self._free_cell_near(*slot.pos)
        if self.grid is not None:
            cells = [(x, z) for x in range(self.grid.width) for z in range(self.grid.depth) if self.grid.walkable(x, z)] \
                if hasattr(self.grid, "width") and hasattr(self.grid, "depth") else []
            if cells:
                cx = sum(c[0] for c in cells) // len(cells)
                cz = sum(c[1] for c in cells) // len(cells)
                return self._free_cell_near(cx, cz) or cells[0]
        start = self.lay.stage.get("startPos") or [0, 0]
        return self._free_cell_near(start[0], start[1]) or (start[0], start[1])

    def _add_unit_button(self) -> None:
        if self.lay is None:
            return
        cell = self._spawn_cell()
        if cell is None:
            self.status.emit("No free walkable cell found — right-click a cell on the map to add there")
            return
        self._add(cell[0], cell[1], None)

    def _duplicate_button(self) -> None:
        slot = self.current_slot()
        if slot is None:
            return
        free = self._free_cell_near(*slot.pos)
        if free is None:
            self.status.emit("No free cell next to this unit")
            return
        self._add(free[0], free[1], slot)

    def _delete_button(self) -> None:
        slot = self.current_slot()
        if slot is not None:
            self._remove(slot)

    def _share_text(self, share: dict) -> str:
        family = self.index.family_stages(self.stage_id) if self.stage_id is not None else set()

        def names(ids):
            fam = self.index.family(self.stage_id)
            labels = []
            for s in ids[:4]:
                v = fam.variant(s) if fam and s in family else None
                labels.append(f"{v.label} ({s})" if v else self.session.enum_name(STAGE, s).replace("STAGE_ID_", ""))
            return ", ".join(labels) + (f" +{len(ids) - 4}" if len(ids) > 4 else "")

        parts = []
        if share["group_stages"]:
            parts.append(f"enemy group also used by <b>{names(share['group_stages'])}</b>")
        if share["unit_stages"]:
            parts.append(f"unit row also in <b>{names(share['unit_stages'])}</b>")
        if share["pc_stages"]:
            parts.append(f"loadout also in <b>{names(share['pc_stages'])}</b>")
        elif share["pc_refs"] > 1:
            parts.append(f"loadout used by {share['pc_refs']} units")
        if not parts:
            return f"<span style='color:{color('success')}'>Only this stage uses these rows.</span>"
        scope = self.editor.scope
        all_stages = set(share["group_stages"]) | set(share["unit_stages"]) | set(share["pc_stages"])
        if scope == SCOPE_SLOT:
            tail = "Edits copy them first (scope: this stage / unit)."
        elif scope == SCOPE_ALL:
            tail = "<b>Edits change all of them</b> (scope: every stage)."
        elif all_stages <= family:
            tail = "<b>Edits change this stage's variants too</b> (scope: this stage + its variants)."
        else:
            tail = ("Edits change this stage's variants; rows other stages also use are copied first "
                    "(scope: this stage + its variants).")
        return f"<span style='color:{color('warning')}'>Shared: " + "; ".join(parts) + f".</span> {tail}"

    def _loadout_html(self, slot) -> str:
        session = self.session
        pc = slot.pc or {}
        rows = []

        def row(title, value):
            if value:
                rows.append(f"<tr><td style='color:{color('muted')};padding-right:10px'>{title}</td><td>{value}</td></tr>")

        side = session.knowledge.enum("npc_type").get(pc.get("npcType", 0), str(pc.get("npcType")))
        boss = session.knowledge.enum("boss_flag").get(pc.get("bossFlag", 0), "")
        row("Level", f"{pc.get('level', 0)}" + (" (scales)" if pc.get("isLevelChange") else ""))
        row("Side", side + (f" · <b>{boss}</b>" if pc.get("bossFlag") else ""))
        row("AI", session.ref_text("ai", pc.get("aiType", 0)) if pc.get("aiType") else "0 · default")
        slots = ["Weapon", "Armor 1", "Armor 2", "Armor 3"]
        equips = []
        for i, item_id in enumerate(pc.get("equipId") or []):
            if item_id:
                detail = session.ref_detail("item", item_id)
                equips.append(f"{slots[i] if i < 4 else i}: <b>{session.label('item', item_id) or item_id}</b>"
                              + (f" <span style='color:{color('faint')}'>({detail})</span>" if detail else ""))
        for i, cid in enumerate(pc.get("equipCustomId") or []):
            if cid:
                equips.append(f"{slots[i] if i < 4 else i} preset: {session.ref_text('itemcustom', cid)}")
        row("Equipment", "<br>".join(equips) or f"<span style='color:{color('faint')}'>none</span>")
        evs = []
        for e in pc.get("evilityList") or []:
            if e:
                desc = html.escape(session.description("evility", e))
                evs.append(f"<b>{html.escape(session.label('evility', e) or str(e))}</b>"
                           + (f"<br><span style='color:{color('faint')}'>{desc}</span>" if desc else ""))
        row("Evilities", "<br>".join(evs))
        acts = [session.label("act", a) or str(a) for a in pc.get("actList") or [] if a]
        row("Extra skills", ", ".join(acts))
        corr = []
        if pc.get("hpCorrection"):
            corr.append(f"HP {pc['hpCorrection']:+}%")
        if pc.get("spCorrection"):
            corr.append(f"SP {pc['spCorrection']:+}%")
        for name, value in zip(("ATK", "DEF", "INT", "RES", "HIT", "SPD"), pc.get("paramCorrection") or []):
            if value:
                corr.append(f"{name} {value:+}%")
        row("Stat bonus", ", ".join(corr))
        feats = [session.label("charafeature", f) or str(f) for f in pc.get("feature") or [] if f]
        row("Features", ", ".join(feats))
        if is_geo_symbol(slot):
            row("Geo colour", session.knowledge.enum("geo_color").get(pc.get("geoColor", 0), str(pc.get("geoColor"))))
            row("Geo effect", session.ref_text("geoeffect", pc.get("geoEffect", 0)))
        if slot.role == "panel":
            spawns = spawns_of(self.lay, slot)
            row("Spawns", "<br>".join(f"{i + 1}. {self.slot_label(s)}" for i, s in enumerate(spawns)) or "nothing")
        name = _cml(session, pc.get("name"))
        if name:
            row("Shown name", name)
        return "<table>" + "".join(rows) + "</table>"

    # -- units table ------------------------------------------------------------------------
    def _fill_unit_table(self) -> None:
        session = self.session
        self.unit_table.blockSignals(True)
        self.unit_table.clear()
        for slot in self.lay.slots:
            pc = slot.pc or {}
            equips = ", ".join(self._item_short(e) for e in pc.get("equipId", []) if e)
            evs = ", ".join(session.label("evility", e) or str(e) for e in pc.get("evilityList", []) if e)
            share = self.editor.sharing(self.stage_id, slot)
            shared = sorted(set(share["group_stages"]) | set(share["unit_stages"]) | set(share["pc_stages"]))
            prefix = {"unit": "", "panel": "[base panel] ", "spawn": "    ↳ spawn: "}[slot.role]
            item = QTreeWidgetItem([
                prefix + self.slot_label(slot), f"{slot.pos[0]},{slot.pos[1]}", str(pc.get("level", "")),
                session.label("ai", pc.get("aiType", 0)) if pc.get("aiType") else "", equips, evs,
                f"{len(shared)} stage(s)" if shared else "",
                f"G{(slot.unit or {}).get('giantIndex', 0) + 1}" if (slot.unit or {}).get("isGiant") else "",
            ])
            item.setData(0, Qt.UserRole, slot.key)
            item.setToolTip(6, "\n".join(session.enum_name(STAGE, s) for s in shared[:20]))
            ev_tips = []
            for e in pc.get("evilityList", []):
                if e:
                    desc = session.description("evility", e)
                    ev_tips.append(f"{session.label('evility', e) or e}" + (f": {desc}" if desc else ""))
            if ev_tips:
                item.setToolTip(5, "\n".join(ev_tips))
            if equips:
                item.setToolTip(4, equips.replace("), ", ")\n"))
            pix = self._face(slot)
            if pix is not None:
                item.setIcon(0, QIcon(pix))
            self.unit_table.addTopLevelItem(item)
        self.unit_table.blockSignals(False)
        self._sync_unit_table()

    def _sync_unit_buttons(self) -> None:
        slot = self.current_slot() if self.lay is not None else None
        has_stage = self.lay is not None
        self.btn_add_unit.setEnabled(has_stage)
        unit_ok = slot is not None and slot.unit is not None
        self.btn_dup_unit.setEnabled(unit_ok and slot.role == "unit")
        self.btn_del_unit.setEnabled(unit_ok)
        self.btn_giant.setEnabled(unit_ok and slot.role == "unit")
        self.btn_giant.setText("Un-Jumbify" if unit_ok and (slot.unit or {}).get("isGiant") else "Jumbify")
        if has_stage:
            units = [x for x in self.lay.slots if x.role != "spawn"]
            giants = sum(1 for x in units if (x.unit or {}).get("isGiant"))
            spots = sum(1 for i in range(4) if self.editor.giant_spot_set(self.lay.map_row, i))
            self.units_hint.setText(f"{len(units)} unit(s) · {giants} Jumbified · map has {spots}/4 giant spots set")

    def _sync_unit_table(self) -> None:
        self._sync_unit_buttons()
        self.unit_table.blockSignals(True)
        for i in range(self.unit_table.topLevelItemCount()):
            item = self.unit_table.topLevelItem(i)
            item.setSelected(item.data(0, Qt.UserRole) == self.selected_key)
        self.unit_table.blockSignals(False)

    def _unit_table_selected(self) -> None:
        items = self.unit_table.selectedItems()
        if items:
            self.select_key(items[0].data(0, Qt.UserRole))

    # -- stage info ----------------------------------------------------------------------------
    def _stage_info(self) -> None:
        session, lay = self.session, self.lay
        stage = lay.stage
        k = session.knowledge
        rows = []

        def row(title, value):
            if value not in ("", None):
                rows.append(f"<tr><td style='color:{color('muted')};padding-right:10px'>{title}</td><td>{value}</td></tr>")

        area = session.get("area", stage.get("areaID", 0))
        row("Area", _cml(session, area.get("name")) if area else stage.get("areaID"))
        if area:
            desc = " ".join(_cml(session, d) for d in area.get("description") or []).strip()
            row("", f"<span style='color:{color('faint')}'>{desc}</span>")
        map_row = lay.map_row or {}
        row("Map", f"{stage.get('mapID')} · {map_row.get('mapFileName', '(missing)')}")
        wins = []
        for v in stage.get("victoryList") or []:
            key, value = v["condition"]["key"], v["condition"]["value"]
            text = k.enum("stage_victory").get(key, f"condition {key}")
            if key == 2:
                text = f"Defeat {session.ref_text('character', value)}"
            elif value:
                text += f" ({value})"
            wins.append(text)
        row("Victory", "<br>".join(wins))
        loses = []
        for v in stage.get("defeatList") or []:
            key, value = v["condition"]["key"], v["condition"]["value"]
            text = k.enum("stage_defeat").get(key, f"condition {key}")
            if key == 5:
                text = f"{session.ref_text('character', value)} is defeated (?)"
            loses.append(text)
        row("Defeat", "<br>".join(loses))
        units = [s for s in lay.slots if s.role == "unit"]
        enemies = [s for s in units if (s.pc or {}).get("npcType") == 1 and not is_object(s)]
        levels = [s.pc.get("level", 0) for s in enemies if s.pc]
        row("Enemies", f"{len(enemies)}" + (f" · Lv {min(levels)}–{max(levels)}" if levels else "")
            + f" · {sum(1 for s in units if is_geo_symbol(s))} geo symbols · {len([s for s in lay.slots if s.role == 'panel'])} enemy base panels")
        row("Deploy", f"up to {stage.get('sortieStock')} units · base at {tuple(stage.get('startPos') or [])}")
        row("BGM", session.ref_text("bgm", stage.get("bgmNo", 0)) if stage.get("bgmNo") else "")
        row("Bonus rank", stage.get("bonusRank") or "")
        if stage.get("geoPanelID"):
            cells = geo_cells(session, stage.get("geoPanelID"))
            counts = {}
            for value in cells.values():
                counts[value] = counts.get(value, 0) + 1
            names = k.enum("geo_panel_color")
            row("Geo panels", f"layout {stage.get('geoPanelID')}: " + ", ".join(
                f"<span style='color:{PANEL_COLORS.get(v, '#fff')}'>■</span> {names.get(v, v)} ×{n}" for v, n in sorted(counts.items())))
        flags = ", ".join(session.ref_text("gameflag", f) for f in stage.get("condOnFlag") or [])
        row("Unlocks after", flags)
        self.stage_info.setText("<table>" + "".join(rows) + "</table>")

    # -- preview still ----------------------------------------------------------------------------
    def _show_still(self) -> None:
        tex = self.lay.stage.get("texID", 0) if self.lay else 0
        self.tex_picker.set_value(tex)
        if self.center_tabs.currentIndex() != 2:
            return
        if not tex:
            self.still.setText("This stage has no preview still (texID 0).")
            self.still.setPixmap(QPixmap())
            return
        image = self.icons.texture_image(tex)
        if image is None:
            error = self.icons.texture_error(tex)
            self.still.setPixmap(QPixmap())
            self.still.setText(error or "Loading preview…")
            return
        width = max(320, self.still.width() - 8)
        self.still.setPixmap(QPixmap.fromImage(image).scaled(width, int(width * 9 / 16), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _texture_ready(self, tex_id: int) -> None:
        if tex_id in self._gallery_items:
            image = self.icons.texture_image(tex_id)
            item = self._gallery_items[tex_id]
            if image is not None:
                item.setIcon(QIcon(QPixmap.fromImage(image.scaled(192, 108, Qt.KeepAspectRatio, Qt.SmoothTransformation))))
            current = self.lay.stage.get("texID") if self.lay else None
            if tex_id != current:
                self.icons.forget_texture(tex_id)
            QTimer.singleShot(0, self._next_gallery)
        if self.lay is not None and tex_id == self.lay.stage.get("texID"):
            self._show_still()

    # -- 3D preview ----------------------------------------------------------------------------
    def _turn3d(self, delta: float) -> None:
        self.yaw3d = (self.yaw3d + delta) % 360
        self._show_3d()

    def _render3d_ready(self, _key: str) -> None:
        if self.center_tabs.currentWidget() is self.page3d:
            self._show_3d()

    def _show_3d(self) -> None:
        if self.lay is None or self.center_tabs.currentWidget() is not self.page3d:
            return
        map_row = self.lay.map_row or {}
        path = map_row.get("mapFileName", "")
        if self.grid is None or not path:
            self.empty3d.setText(self.map_empty.text() or "No map to show.")
            self.stack3d.setCurrentWidget(self.empty3d)
            self.info3d.setText("")
            return
        self.render3d.setup(self.maps)
        result = self.render3d.get(path, self.yaw3d)
        if result is None:
            self.empty3d.setText("Rendering the map in 3D… (about a second; cached afterwards)")
            self.stack3d.setCurrentWidget(self.empty3d)
            return
        image, projection, info, error = result
        if error or image.isNull():
            first = error.splitlines()[0] if error else "no image"
            self.empty3d.setText(f"Could not render this map: {first}")
            self.stack3d.setCurrentWidget(self.empty3d)
            return
        self.stack3d.setCurrentWidget(self.view3d)
        self.info3d.setText(f"{info} · view {int(self.yaw3d)}°")
        markers = []
        if self.chk_units3d.isChecked():
            for spec in self._markers():
                if spec["kind"] in ("giant", "gcell"):
                    continue
                markers.append({
                    "key": spec["key"], "pos": (spec["x"] + 0.5, spec.get("height", 0) / 10.0, spec["z"] + 0.5),
                    "fill": spec.get("fill", "#ef6b73"), "pixmap": spec.get("pixmap"), "ring": spec.get("ring"),
                    "text": spec.get("text", "") if spec["kind"] != "unit" or not spec.get("pixmap") else "",
                    "square": spec["kind"] in ("base", "panel"), "tip": spec.get("tip", ""),
                    "size": 1.4 if (spec.get("radius") or 0) >= 26 and spec["kind"] == "unit" else 1.0,
                })
        self.view3d.show_render(f"{path}|{self.yaw3d}", image, projection, markers, self.selected_key)

    # -- interactive 3D view ----------------------------------------------------------------------
    def _gl_failed(self, message: str) -> None:
        self.empty_gl.setText(message + "\nUse the 3D snapshot tab instead.")
        self.stack_gl.setCurrentWidget(self.empty_gl)

    def _gl_options(self) -> None:
        self.glview.ortho = self.chk_ortho.isChecked()
        self.glview.show_grid = self.chk_grid_gl.isChecked()
        self.glview.show_geo = self.chk_geo_gl.isChecked()
        self.glview.update()

    def _show_gl(self) -> None:
        if self.lay is None or self.center_tabs.currentWidget() is not self.page_gl:
            return
        if self.stack_gl.currentWidget() is self.empty_gl and self.empty_gl.text().startswith("OpenGL"):
            return
        map_row = self.lay.map_row or {}
        path = map_row.get("mapFileName", "")
        if self.grid is None or not path:
            self.empty_gl.setText(self.map_empty.text() or "No map to show.")
            self.stack_gl.setCurrentWidget(self.empty_gl)
            return
        result = self.gl_loader.get(self.maps, path)
        if result is None:
            self.empty_gl.setText("Loading the map's models and textures…")
            self.stack_gl.setCurrentWidget(self.empty_gl)
            return
        scene, error = result
        if scene is None:
            first = error.splitlines()[0] if error else "unknown error"
            self.empty_gl.setText(f"Could not build the 3D scene: {first}")
            self.stack_gl.setCurrentWidget(self.empty_gl)
            return
        self.stack_gl.setCurrentWidget(self.glview)
        self.glview.set_scene(scene)
        self.glview.geo = dict(self.map.geo)
        base_h = (map_row.get("baseHeight") or 0) / 10.0
        units = []
        for spec in self._markers():
            kind = spec["kind"]
            if kind in ("giant", "gcell"):
                continue
            big = kind == "unit" and (spec.get("radius") or 0) >= 26
            units.append({
                "key": spec["key"], "kind": kind, "x": spec["x"], "z": spec["z"],
                "y": spec.get("height", base_h * 10) / 10.0, "facing": spec.get("facing"),
                "fill": spec.get("fill", "#ef6b73"), "ring": spec.get("ring"),
                "pixmap": spec.get("pixmap") if kind == "unit" else None, "big": big,
            })
        self.glview.set_units(units, self.selected_key)
        skipped = f" · skipped {', '.join(list(scene.skipped)[:2])}" if scene.skipped else ""
        if not self.info_gl.text() or "models" in self.info_gl.text():
            self.info_gl.setText(f"{scene.models} models · {scene.triangles:,} triangles{skipped}")

    def _center_tab_changed(self, index: int) -> None:
        if self.center_tabs.currentWidget() is self.page_gl:
            self._show_gl()
        if self.center_tabs.currentWidget() is self.page3d:
            self._show_3d()
        if index == 2:
            self._show_still()
            if not self._gallery_items:
                self._fill_gallery()

    def _fill_gallery(self) -> None:
        session = self.session
        self.gallery.clear()
        self._gallery_items.clear()
        for tid in session.ids("texture"):
            enum = session.enum_name("texture", tid)
            if not enum.startswith("TEX_STAGE_SAMPLE"):
                continue
            item = QListWidgetItem(enum.replace("TEX_STAGE_SAMPLE_", ""))
            item.setData(Qt.UserRole, tid)
            item.setToolTip(f"{tid} · {enum}")
            item.setSizeHint(QSize(204, 132))
            self.gallery.addItem(item)
            self._gallery_items[tid] = item
        self._gallery_queue = list(self._gallery_items)
        self._next_gallery()

    def _next_gallery(self) -> None:
        while self._gallery_queue:
            tid = self._gallery_queue.pop(0)
            image = self.icons.texture_image(tid)
            if image is None:
                if self.icons.texture_error(tid):
                    continue
                return  # textureReady continues the queue
            self._gallery_items[tid].setIcon(QIcon(QPixmap.fromImage(image.scaled(192, 108, Qt.KeepAspectRatio, Qt.SmoothTransformation))))

    def _gallery_clicked(self, item: QListWidgetItem) -> None:
        self._tex_picked(item.data(Qt.UserRole))

    def _tex_picked(self, tex_id: int) -> None:
        if self.stage_id is not None:
            self.session.set_value(STAGE, self.stage_id, ("texID",), tex_id, "Preview still")

    # -- geo panels ----------------------------------------------------------------------------
    def _geo_status(self) -> None:
        stage = self.lay.stage
        gid = stage.get("geoPanelID", 0)
        bits = []
        if gid:
            row = self.session.get(GEO, gid)
            others = [s for s in self.index.stages_of_geopanel(gid) if s != self.stage_id]
            bits.append(f"layout {gid}" + ("" if row else " (missing!)") + f" · {len(self.map.geo)} panels")
            if others:
                bits.append(f"shared with {len(others)} other stage(s)")
        else:
            bits.append("no geo panel layout (painting creates one)")
        supported = modloader_repacks(self.session.game_dir, GEO)
        if supported is False:
            bits.append("<span style='color:%s'>⚠ the installed modloader ignores geopanel overrides — "
                        "painting saves fine but shows in game only with a geopanel-aware loader</span>" % color("warning"))
        self.geo_info.setText(" · ".join(bits))

    def _geo_toggled(self, on: bool) -> None:
        self.map.show_geo = on
        self.refresh()

    def _paint_toggled(self, on: bool) -> None:
        if on and self.map.mode != "top":
            self.view_mode.setCurrentIndex(0)
        self.map.set_paint(self.paint_value if on else None)
        if on:
            self.chk_geo.setChecked(True)
        self.refresh()

    def _pick_color(self, value: int) -> None:
        self.paint_value = value
        for v, b in self.paint_buttons:
            b.setChecked(v == value)
        if self.map.paint_color is not None:
            self.map.paint_color = value

    def _geo_painted(self, cells: dict) -> None:
        if self.stage_id is None:
            return
        gid = self.editor.paint_geo(self.stage_id, cells)
        self.status.emit(f"Painted {len(cells)} geo panel(s) in layout {gid} (not saved yet — Save all)")
        self.refresh_soon()

    # -- map interaction ----------------------------------------------------------------------
    def _mode_changed(self) -> None:
        self.map.mode = self.view_mode.currentData()
        if self.map.mode != "top" and self.btn_paint.isChecked():
            self.btn_paint.setChecked(False)
        self.btn_rotate_view.setEnabled(self.map.mode == "iso")
        self.map._fit_pending = True
        self.refresh()

    def _rotate_view(self) -> None:
        self.map.rotation = (self.map.rotation + 1) % 4
        self.map._fit_pending = True
        self.refresh()

    def _heights_toggled(self, on: bool) -> None:
        self.map.show_heights = on
        self.refresh()

    def _cell_text(self, x: int, z: int) -> str:
        cell = self.grid.cell(x, z) if self.grid is not None else None
        if cell is None or self.lay is None:
            return ""
        units = [self.slot_label(s) for s in self.lay.slots if s.role != "spawn" and s.pos == (x, z)]
        return (f"({x}, {z})  height {cell.height}  {'not walkable' if cell.blocked else 'walkable'}"
                + (f"  ·  {', '.join(units)}" if units else ""))

    def _cell_hovered(self, x: int, z: int) -> None:
        self.cell_info.setText(self._cell_text(x, z))

    def _moved(self, key, x: int, z: int) -> None:
        # Giant spots may sit outside the arena (vanilla giants stand beside it).
        if key and key[0] == "giant":
            self._move_giant_spot(key[1], x, z)
            return
        if key and key[0] == "gcell":
            slot = self.lay.slot(key[1])
            if slot is None:
                return
            if self.grid is not None and self.grid.cell(x, z) is None:
                self.status.emit(f"({x}, {z}) is outside the map")
                self.refresh()
                return
            self.editor.move_unit(self.stage_id, slot, x, z)
            self.status.emit(f"Moved {self.slot_label(slot)}'s arena cell to ({x}, {z})")
            self.refresh_soon()
            return
        moving = self.lay.slot(key) if key and key[0] not in ("start",) else None
        if moving is not None and (moving.unit or {}).get("isGiant"):
            self._move_giant_spot((moving.unit or {}).get("giantIndex", 0), x, z)
            return
        if self.grid is not None and self.grid.cell(x, z) is None:
            self.status.emit(f"({x}, {z}) is outside the map")
            self.refresh()
            return
        if key == ("start",):
            start = list(self.lay.stage.get("startPos") or [0, 0])
            start[:2] = [x, z]
            self.session.set_value(STAGE, self.stage_id, ("startPos",), start, "Move base panel")
            return
        slot = self.lay.slot(key)
        if slot is None:
            return
        self.editor.move_unit(self.stage_id, slot, x, z)
        if self.grid is not None and not self.grid.walkable(x, z):
            self.status.emit(f"Moved onto a non-walkable cell ({x}, {z}) — the game may not place the unit there")
        self.refresh_soon()

    def _move_giant_spot(self, index: int, x: int, z: int) -> None:
        mid = (self.lay.map_row or {}).get("ID", 0)
        others = set(self.editor.stages_of_map(mid)) - {self.stage_id} if mid else set()
        self.editor.set_giant_spot(self.stage_id, index, x, z)
        if mid and self.session.get(STAGE, self.stage_id).get("mapID", 0) != mid:
            self.status.emit(f"Moved giant spot G{index + 1} (map row copied for this stage)")
        elif others:
            self.status.emit(f"Moved giant spot G{index + 1} — the map row is shared with {len(others)} other stage(s)")
        else:
            self.status.emit(f"Moved giant spot G{index + 1} to ({x}, {z})")
        self.refresh_soon()

    def _quick_unit(self, path: tuple, value, label: str) -> None:
        slot = self.current_slot()
        if slot is not None:
            self.editor.edit_unit(self.stage_id, slot, path, value, label)
            self.refresh_soon()

    def _quick_loadout(self, path: tuple, value, label: str) -> None:
        slot = self.current_slot()
        if slot is not None and slot.pc is not None:
            self.editor.edit_loadout(self.stage_id, slot, path, value, label)
            self.refresh_soon()

    def _map_menu(self, key, x: int, z: int, global_pos) -> None:
        menu = QMenu(self)
        slot = self.lay.slot(key) if (key is not None and key[0] not in ("start", "giant")) else None
        if slot is not None:
            menu.addAction("Rotate 90°", lambda: self._quick_unit(("rotY",), ((slot.unit or {}).get("rotY", 0) + 90) % 360, "Rotate"))
            free = self._free_cell_near(*slot.pos)
            if free and slot.role == "unit":
                menu.addAction(f"Duplicate to {free}", lambda: self._add(free[0], free[1], slot))
            if slot.role == "unit":
                if (slot.unit or {}).get("isGiant"):
                    menu.addAction("Un-Jumbify (normal size)", lambda: (self.select_key(slot.key), self._set_giant(None)))
                else:
                    menu.addAction("Jumbify (giant)", lambda: (self.select_key(slot.key), self._set_giant(self._giant_choice())))
            menu.addAction("Make unique (copy shared rows)", self._make_unique)
            menu.addSeparator()
            menu.addAction("Open loadout in table editor", lambda: self.jumpRequested.emit(PC, slot.pc_id))
            menu.addAction("Open placement in table editor", lambda: self.jumpRequested.emit(PB, slot.unit_id))
            if slot.chara_id:
                menu.addAction("Open character in table editor", lambda: self.jumpRequested.emit("character", slot.chara_id))
            menu.addSeparator()
            menu.addAction("Remove base panel from stage" if slot.role == "panel" else "Remove from stage", lambda: self._remove(slot))
        elif key is None and x >= 0 and self.grid is not None and self.grid.cell(x, z) is not None:
            cell = self.grid.cell(x, z)
            menu.addSection(f"Cell ({x}, {z}) · height {cell.height}{' · not walkable' if cell.blocked else ''}")
            template = self.current_slot()
            if template is not None and template.role == "unit":
                menu.addAction(f"Add copy of {self.slot_label(template)} here", lambda: self._add(x, z, template))
            menu.addAction("Add new enemy here…", lambda: self._add(x, z, None))
            menu.addAction("Put your base panel here", lambda: self._moved(("start",), x, z))
            giant_menu = menu.addMenu("Put giant spot here")
            for i in range(4):
                state = "set" if self.editor.giant_spot_set(self.lay.map_row, i) else "unset"
                giant_menu.addAction(f"G{i + 1} ({state})", lambda i=i: self._move_giant_spot(i, x, z))
            menu.addAction("Copy coordinates", lambda: QGuiApplication.clipboard().setText(f"{x}, {z}"))
        if not menu.isEmpty():
            menu.exec(global_pos)

    def _free_cell_near(self, x: int, z: int):
        taken = {s.pos for s in self.lay.slots if s.role != "spawn"}
        for radius in range(1, 6):
            for dz in range(-radius, radius + 1):
                for dx in range(-radius, radius + 1):
                    if max(abs(dx), abs(dz)) != radius:
                        continue
                    cx, cz = x + dx, z + dz
                    if (cx, cz) not in taken and (self.grid is None or self.grid.walkable(cx, cz)):
                        return cx, cz
        return None

    def _add(self, x: int, z: int, template) -> None:
        chara_id = None
        if template is None:
            from .stage_dialogs import CharacterPickDialog

            dialog = CharacterPickDialog(self.session, self.refs, self)
            if not dialog.exec():
                return
            chara_id = dialog.value()
            # Copy the loadout of a vanilla enemy of the same character when one exists.
            template = self._template_for(chara_id)
        ref, index = self.editor.add_unit(self.stage_id, x, z, template=template, chara_id=chara_id)
        self.selected_key = (ref.kind, ref.index, index)
        self.refresh()
        self.status.emit("Added a unit (not saved yet — Save all)")

    def _template_for(self, chara_id: int):
        session = self.session
        best = None
        for rid in session.ids(PC):
            pc = session.get(PC, rid)
            if pc.get("characterId") == chara_id and pc.get("npcType") == 1:
                best = rid
                break
        if best is None:
            return None
        from ..stages import Slot

        units = self.index.users_of_pc(best)
        unit_id = next((rid for table, rid in units if table == PB), 0)
        unit = session.get(PB, unit_id) if unit_id else None
        return Slot(GroupRef("main"), 0, 0, unit_id, unit, best, session.get(PC, best), chara_id, session.get("character", chara_id))

    def _remove(self, slot) -> None:
        what = "this enemy base panel and its spawn queue" if slot.role == "panel" else self.slot_label(slot)
        if QMessageBox.question(self, "Delete unit", f"Remove {what} from this stage?\n\n"
                                "Undo (Ctrl+Z) brings it back until you save.") != QMessageBox.Yes:
            return
        saved_orphans = self.editor.remove_slot(self.stage_id, slot)
        self.selected_key = None
        self.refresh_soon()
        message = "Removed from the stage (not saved yet — Save all)"
        if saved_orphans:
            names = "\n".join(f"{t} #{r} · {self.session.label(t, r) or self.session.enum_name(t, r)}" for t, r in saved_orphans)
            if QMessageBox.question(self, "Delete unused rows", "These rows were created by your mod and nothing uses them now:\n\n"
                                    f"{names}\n\nDelete their files from the mod too? (a backup copy is kept; this can't be undone)") == QMessageBox.Yes:
                for table, rid in saved_orphans:
                    self.session.delete_from_mod(table, rid)
                message += f"; deleted {len(saved_orphans)} unused row file(s)"
        self.status.emit(message)

    def _make_unique(self) -> None:
        slot = self.current_slot()
        if slot is None:
            return
        old_scope = self.editor.scope
        self.editor.scope = SCOPE_SLOT
        try:
            with self.editor._macro("Make unit unique"):
                self.editor.own_loadout(self.stage_id, slot.ref, slot.index)
        finally:
            self.editor.scope = old_scope
        self.refresh_soon()
        self.status.emit("Copied the shared rows — this unit is now only used by this stage")

    def _jump_slot(self, table: str) -> None:
        slot = self.current_slot()
        if slot is not None:
            self.jumpRequested.emit(table, slot.pc_id if table == PC else slot.unit_id)

    # -- new stage --------------------------------------------------------------------------------
    def new_stage(self, template_id: int | None = None) -> None:
        if not self.session.ready:
            return
        template_id = template_id or self.stage_id
        if template_id is None:
            QMessageBox.information(self, "New stage", "Select a stage to copy first.")
            return
        from .stage_dialogs import NewStageDialog

        self.commit_pending()
        dialog = NewStageDialog(self.session, self.refs, self.index, template_id, self)
        if dialog.exec():
            sid = dialog.create(self.editor)
            self._tree_dirty = True
            self._fill_tree()
            self.open_stage(sid)
            self.status.emit(f"Created stage {sid} (not saved yet — Save all)")

    # -- misc --------------------------------------------------------------------------------------
    def commit_pending(self) -> None:
        for form in (self.pc_form, self.pb_form, self.stage_form):
            form.commit_pending()
