# SPDX-License-Identifier: GPL-3.0-or-later
"""Maps workspace (Ctrl+3): create battle maps and edit their terrain.

A map is a `map` row plus a .ced file saved as a loose file in the mod
(mods/<mod>/files/<mapFileName>). Terrain edits go on the shared undo stack;
**Save all** writes the .ced files and the database rows together.

Units are not edited here: point a stage at the map ("Use on a stage…"), and its
units are drawn read-only on the map; "Edit units" opens that stage in the Stages tab.
"""

from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..map3d_gl import GLSceneBuilder
from ..mapdoc import HOLE, CellEditCommand, MapDocument, ResizeCommand
from ..mapfile import MapFiles
from ..stages import is_geo_symbol, is_object, layout as stage_layout
from .map_canvas import MapCanvas
from .map_dialogs import NewMapDialog, StagePickerDialog
from .stage_gl import MapGLView
from .stage_map import SIDE_COLORS
from .widgets import Card

FACE_BASE = 30000
TOOLS = [  # id, label, shortcut, tooltip
    ("height", "Set height", "H", "Set cells to the height value (also turns holes into floor)"),
    ("raise", "Raise", "R", "Raise cells by the step (once per stroke)"),
    ("lower", "Lower", "L", "Lower cells by the step (once per stroke)"),
    ("flatten", "Flatten", "F", "Set cells to the height of the cell where the stroke started"),
    ("walk", "Walkable", "W", "Units can stand here"),
    ("block", "Unwalkable", "B", "Units cannot stand here (walls, pillars); still drawn"),
    ("hole", "Hole", "X", "Remove the cell: no floor, not walkable"),
    ("top", "Top texture", "T", "Paint the top texture"),
    ("side", "Side texture", "S", "Paint the side (wall) texture"),
]


class _SceneJob(QRunnable):
    def __init__(self, owner: "MapWorkspace", key: tuple, data: bytes):
        super().__init__()
        self.owner, self.key, self.data = owner, key, data

    def run(self) -> None:
        scene, error = None, ""
        try:
            scene = self.owner.builder.build_gl(self.data, draw_blocked=True)
        except Exception as exc:  # noqa: BLE001 - shown in the status bar
            error = f"{exc}\n{traceback.format_exc(limit=2)}"
        self.owner._signals.sceneDone.emit(self.key, scene, error)


class _Signals(QObject):
    sceneDone = Signal(object, object, str)


class MapWorkspace(QWidget):
    status = Signal(str)
    jumpRequested = Signal(str, int)
    openStage = Signal(int)
    dirtyChanged = Signal()

    def __init__(self, session, refs, icons, parent=None):
        super().__init__(parent)
        self.session, self.refs, self.icons = session, refs, icons
        self.maps: MapFiles | None = None
        self.builder: GLSceneBuilder | None = None
        self.swatch_builder: GLSceneBuilder | None = None
        self.docs: dict[int, MapDocument] = {}
        self.current: int | None = None
        self.preview_stage: int | None = None
        self.tool = "height"
        self._before: dict | None = None
        self._flat = 0
        self._scene_key = None
        self._list_dirty = True
        self._signals = _Signals()
        self._signals.sceneDone.connect(self._scene_done)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self._scene_timer = QTimer(self, singleShot=True, interval=350, timeout=self._build_scene)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._left())
        splitter.addWidget(self._center())
        splitter.addWidget(self._right())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([280, 900, 320])
        root.addWidget(splitter)
        self._shortcuts()

        session.loaded.connect(self._loaded)
        session.recordChanged.connect(self._record_changed)
        icons.iconReady.connect(lambda icon_id: self._refresh_units() if icon_id >= FACE_BASE else None)

    # -- layout -----------------------------------------------------------------------------
    def _left(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("Sidebar")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(8, 10, 6, 8)
        head = QLabel("MAPS IN THIS MOD")
        head.setObjectName("SectionLabel")
        layout.addWidget(head)
        self.map_list = QListWidget()
        self.map_list.currentItemChanged.connect(self._map_selected)
        layout.addWidget(self.map_list, 1)
        self.btn_new = QPushButton("+ New map…")
        self.btn_new.setProperty("kind", "primary")
        self.btn_new.clicked.connect(self.new_map)
        layout.addWidget(self.btn_new)
        self.info = QLabel("")
        self.info.setObjectName("Muted")
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.info)
        size = QHBoxLayout()
        self.size_w, self.size_d = QSpinBox(), QSpinBox()
        for spin in (self.size_w, self.size_d):
            spin.setRange(2, 200)
            size.addWidget(spin)
        size.insertWidget(1, QLabel("×"))
        self.btn_resize = QPushButton("Resize")
        self.btn_resize.setToolTip("Change the map size (cells are added or removed on the right / bottom edge; new cells copy the edge)")
        self.btn_resize.clicked.connect(self._resize)
        size.addWidget(self.btn_resize)
        layout.addLayout(size)
        self.btn_row = QPushButton("Open map row in Tables")
        self.btn_row.clicked.connect(lambda: self.current and self.jumpRequested.emit("map", self.current))
        layout.addWidget(self.btn_row)
        pane.setMinimumWidth(240)
        return pane

    def _center(self) -> QWidget:
        pane = QWidget()
        pane.setObjectName("EditorPane")
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(10, 8, 10, 6)
        self.title = QLabel("Maps")
        self.title.setObjectName("RecordTitle")
        layout.addWidget(self.title)
        self.problem = QLabel("")
        self.problem.setObjectName("Banner")
        self.problem.setProperty("level", "warning")
        self.problem.setWordWrap(True)
        self.problem.setVisible(False)
        layout.addWidget(self.problem)
        self.tabs = QTabWidget()
        self.canvas = MapCanvas()
        self.canvas.strokeStarted.connect(self._stroke_start)
        self.canvas.strokeCells.connect(self._stroke_cells)
        self.canvas.strokeFinished.connect(self._stroke_end)
        self.canvas.rectPainted.connect(self._rect)
        self.canvas.picked.connect(self._pick)
        self.canvas.hovered.connect(self._hover)
        self.tabs.addTab(self.canvas, "Terrain")
        self.gl = MapGLView()
        self.gl.cellHovered.connect(self._hover)
        self.gl.glFailed.connect(lambda m: self.status.emit(m))
        self.tabs.addTab(self.gl, "3D")
        self.tabs.currentChanged.connect(lambda _i: self._schedule_scene())
        layout.addWidget(self.tabs, 1)
        self.hover_label = QLabel("Left-drag paint · Shift+drag rectangle · right-click pick · middle-drag / Space+drag pan · wheel zoom · Home fit")
        self.hover_label.setObjectName("Faint")
        layout.addWidget(self.hover_label)
        return pane

    def _right(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(300)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(8, 8, 8, 8)

        tools = Card("Tools")
        grid = QGridLayout()
        self.tool_group = QButtonGroup(self)
        self.tool_buttons: dict[str, QToolButton] = {}
        for i, (tid, label, key, tip) in enumerate(TOOLS):
            button = QToolButton()
            button.setText(f"{label}  ({key})")
            button.setToolTip(tip)
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.clicked.connect(lambda _c=False, t=tid: self.set_tool(t))
            self.tool_group.addButton(button)
            self.tool_buttons[tid] = button
            grid.addWidget(button, i // 2, i % 2)
        self.tool_buttons["height"].setChecked(True)
        tools.body_layout.addLayout(grid)
        form = QGridLayout()
        self.brush = QSpinBox()
        self.brush.setRange(1, 15)
        self.brush.setToolTip("Brush size in cells ([ and ] change it)")
        self.brush.valueChanged.connect(lambda v: setattr(self.canvas, "brush", v))
        self.height = QSpinBox()
        self.height.setRange(-2000, 5000)
        self.height.setSingleStep(10)
        self.height.setValue(10)
        self.height.setToolTip("Height in 1/10 units: 10 = one step. Vanilla floors are usually 0-100.")
        self.step = QSpinBox()
        self.step.setRange(1, 500)
        self.step.setValue(10)
        self.top_mat, self.side_mat = QComboBox(), QComboBox()
        for row, (text, widget) in enumerate((("Brush size", self.brush), ("Height", self.height), ("Raise/lower step", self.step),
                                              ("Top texture", self.top_mat), ("Side texture", self.side_mat))):
            form.addWidget(QLabel(text), row, 0)
            form.addWidget(widget, row, 1)
        tools.body_layout.addLayout(form)
        layout.addWidget(tools)

        view = Card("View")
        self.chk_heights = QCheckBox("Show heights")
        self.chk_heights.setChecked(True)
        self.chk_heights.toggled.connect(lambda on: (setattr(self.canvas, "show_heights", on), self.canvas.update()))
        self.chk_texture = QCheckBox("Colour by top texture")
        self.chk_texture.toggled.connect(lambda on: (setattr(self.canvas, "color_mode", "texture" if on else "height"), self.canvas.update()))
        self.chk_units = QCheckBox("Show the stage's units")
        self.chk_units.setChecked(True)
        self.chk_units.toggled.connect(lambda _on: self._refresh_units())
        for w in (self.chk_heights, self.chk_texture, self.chk_units):
            view.body_layout.addWidget(w)
        layout.addWidget(view)

        stages = Card("Stages and units")
        note = QLabel("Point a stage at this map to play it. Its units are shown on the map; edit them in the Stages tab.")
        note.setObjectName("Muted")
        note.setWordWrap(True)
        stages.body_layout.addWidget(note)
        self.stage_list = QListWidget()
        self.stage_list.setMaximumHeight(96)
        self.stage_list.currentItemChanged.connect(self._stage_selected)
        stages.body_layout.addWidget(self.stage_list)
        row = QHBoxLayout()
        self.btn_use = QPushButton("Use on a stage…")
        self.btn_use.setToolTip("Set a stage's mapID to this map (and mapType 0 = hand-made map). Undoable; saved with Save all.")
        self.btn_use.clicked.connect(self._use_on_stage)
        self.btn_restore = QPushButton("Restore stage")
        self.btn_restore.setToolTip("Put the selected stage's original map back")
        self.btn_restore.clicked.connect(self._restore_stage)
        row.addWidget(self.btn_use)
        row.addWidget(self.btn_restore)
        stages.body_layout.addLayout(row)
        self.btn_units = QPushButton("Edit units in Stages tab")
        self.btn_units.clicked.connect(self._edit_units)
        stages.body_layout.addWidget(self.btn_units)
        self.unit_note = QLabel("")
        self.unit_note.setWordWrap(True)
        stages.body_layout.addWidget(self.unit_note)
        layout.addWidget(stages)
        layout.addStretch(1)
        scroll.setWidget(body)
        return scroll

    def _shortcuts(self) -> None:
        def sc(key, fn):
            QShortcut(QKeySequence(key), self, activated=fn, context=Qt.WidgetWithChildrenShortcut)

        for tid, _label, key, _tip in TOOLS:
            sc(key, lambda t=tid: self.set_tool(t))
        sc("[", lambda: self.brush.setValue(self.brush.value() - 1))
        sc("]", lambda: self.brush.setValue(self.brush.value() + 1))

    # -- session ------------------------------------------------------------------------------
    def _loaded(self) -> None:
        self.maps = MapFiles(self.session.game_dir, self.session.mod.mod_dir)
        mod_dir = self.session.mod.mod_dir
        self.builder = GLSceneBuilder(self.session.game_dir, mod_dir)
        self.swatch_builder = GLSceneBuilder(self.session.game_dir, mod_dir)
        self.docs.clear()
        self.current = None
        self.preview_stage = None
        self._list_dirty = True
        if self.isVisible():
            self.activate()

    def activate(self) -> None:
        if not self.session.ready:
            return
        if self._list_dirty:
            self._fill_list()
        if self.current is None:
            last = self.session.settings.extra.get("last_map")
            if isinstance(last, int) and self._row(last) is not None:
                self.open_map(last)
        self._schedule_scene()

    def commit_pending(self) -> None:
        pass

    def _record_changed(self, table: str, rid: int) -> None:
        if table == "map":
            self._list_dirty = True
            if self.isVisible():
                self._fill_list()
            if rid == self.current:
                self._update_info()
        elif table in ("stage", "placement_battle", "placement_character") and self.current is not None:
            if self.isVisible():
                self._fill_stages()

    def _row(self, rid: int) -> dict | None:
        return self.session.get("map", rid) if self.session.ready else None

    def _mod_map_ids(self) -> list[int]:
        out = []
        for rid in self.session.ids("map"):
            state = self.session.state("map", rid)
            row = self.session.get("map", rid) or {}
            path = row.get("mapFileName", "")
            if rid in self.docs or (state is not None and state.vanilla is None) or (path and self.maps.loose_path(path)):
                out.append(rid)
        return out

    def _fill_list(self) -> None:
        self._list_dirty = False
        self.map_list.blockSignals(True)
        self.map_list.clear()
        for rid in self._mod_map_ids():
            row = self._row(rid) or {}
            doc = self.docs.get(rid)
            mark = " •" if doc is not None and doc.dirty else ""
            item = QListWidgetItem(f"{rid} · {row.get('enumName', '')}{mark}")
            item.setToolTip(row.get("mapFileName", ""))
            item.setData(Qt.UserRole, rid)
            self.map_list.addItem(item)
            if rid == self.current:
                self.map_list.setCurrentItem(item)
        self.map_list.blockSignals(False)
        if not self.map_list.count():
            self.info.setText("No maps in this mod yet. Click “+ New map…”.")

    def _map_selected(self, item, _previous) -> None:
        if item is not None:
            self.open_map(item.data(Qt.UserRole))

    # -- maps -----------------------------------------------------------------------------------
    def open_map(self, rid: int) -> None:
        row = self._row(rid)
        if row is None:
            return
        doc = self.docs.get(rid)
        if doc is None:
            path = row.get("mapFileName", "")
            try:
                data, _source = self.maps.read(path)
                doc = MapDocument(data, path, rid)
            except (KeyError, OSError, ValueError) as error:
                self.status.emit(f"Could not open {path}: {error}")
                self.problem.setText(f"Could not open the map file {path}: {error}")
                self.problem.setVisible(True)
                return
            self.docs[rid] = doc
        self.current = rid
        self.session.settings.extra["last_map"] = rid
        self._fill_materials(doc)
        self.canvas.set_document(doc)
        self._update_info()
        self.preview_stage = None
        self._fill_stages()
        self._scene_key = None
        self._schedule_scene()
        for i in range(self.map_list.count()):
            if self.map_list.item(i).data(Qt.UserRole) == rid:
                self.map_list.blockSignals(True)
                self.map_list.setCurrentRow(i)
                self.map_list.blockSignals(False)

    @property
    def doc(self) -> MapDocument | None:
        return self.docs.get(self.current) if self.current is not None else None

    def _update_info(self) -> None:
        doc, row = self.doc, self._row(self.current) if self.current is not None else None
        if doc is None or row is None:
            return
        doc.path = row.get("mapFileName", doc.path)
        lo, hi = doc.height_range()
        walk = sum(1 for (x, z) in doc.cells if doc.walkable(x, z))
        self.title.setText(f"{row.get('enumName', '')}  <span style='font-weight:400'>· map {self.current}</span>")
        overrides = self.maps.archive is not None and doc.path in self.maps.archive
        text = (f"File: {doc.path}\nSize {doc.width} × {doc.depth} · {walk} walkable cells · heights {lo}..{hi}\n"
                f"{len(doc.materials)} textures from the template · {'unsaved changes' if doc.dirty else 'saved'}")
        if overrides:
            text += "\n⚠ This path is one of the game's own map files: saving replaces it for every stage that uses it."
        self.info.setText(text)
        self.size_w.setValue(doc.width)
        self.size_d.setValue(doc.depth)

    def _fill_materials(self, doc: MapDocument) -> None:
        swatches = {}
        for combo in (self.top_mat, self.side_mat):
            combo.clear()
        for mat in doc.materials:
            icon, colour = QIcon(), None
            rgba = self.swatch_builder.rgba(mat.albedo) if mat.albedo and self.swatch_builder else None
            if rgba is not None:
                h, w = rgba.shape[:2]
                image = QImage(rgba.data, w, h, w * 4, QImage.Format_RGBA8888).copy()
                icon = QIcon(QPixmap.fromImage(image.scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)))
                mean = rgba.reshape(-1, 4)[:, :3].mean(0)
                colour = QColor(int(mean[0]), int(mean[1]), int(mean[2]))
            if colour is not None:
                swatches[mat.index] = colour
            for combo in (self.top_mat, self.side_mat):
                combo.addItem(icon, mat.label, mat.index)
                combo.setIconSize(QSize(24, 24))
        self.canvas.swatches = swatches
        # sensible defaults: the most common top / side textures on the map
        tops, sides = {}, {}
        for raw in doc.cells.values():
            spec = doc.spec_of(raw)
            if spec is not HOLE:
                tops[spec[1]] = tops.get(spec[1], 0) + 1
                sides[spec[2]] = sides.get(spec[2], 0) + 1
        for combo, counts in ((self.top_mat, tops), (self.side_mat, sides)):
            best = max((k for k in counts if k >= 0), key=lambda k: counts[k], default=0)
            combo.setCurrentIndex(max(0, combo.findData(best)))

    def new_map(self) -> None:
        if not self.session.ready:
            return
        dialog = NewMapDialog(self.session, self)
        if dialog.exec():
            self.create_map(dialog.values())

    def create_map(self, v: dict) -> None:
        """v: NewMapDialog.values()."""
        template_row = self.session.get("map", v["template"]) or {}
        try:
            data, _source = self.maps.read(template_row.get("mapFileName", ""))
            if v["copy"]:
                doc = MapDocument(data)
            else:
                probe = MapDocument(data)
                top = 1 if len(probe.materials) > 1 else 0
                doc = MapDocument.blank(data, v["width"], v["depth"], v["height"], top, 0)
        except (KeyError, OSError, ValueError) as error:
            QMessageBox.warning(self, "New map", f"Could not read the template map: {error}")
            return
        doc.path, doc.map_id, doc.saved_bytes = v["path"], v["id"], b""
        row = dict(template_row, ID=v["id"], enumName=v["enum"], comment="custom map (D7 Database Editor)",
                   mapFileName=v["path"], refId=-1)
        if not v["copy"]:
            row.update(bgModelId=0, isUseModelActor=0, sizeOffsetX=0, sizeOffsetZ=0, baseHeight=0,
                       giantInfo=[{"deployPosX": 0, "deployPosZ": 0, "deployRot": 0} for _ in row.get("giantInfo") or [0, 0]])
        self.docs[v["id"]] = doc
        self.session.create_record("map", v["id"], row, v["enum"])
        self._fill_list()
        self.open_map(v["id"])
        self.dirtyChanged.emit()
        self.status.emit(f"Created map {v['id']} (not saved yet — Save all writes the .ced and the map row)")

    def _resize(self) -> None:
        doc = self.doc
        if doc is None:
            return
        w, d = self.size_w.value(), self.size_d.value()
        if (w, d) == (doc.width, doc.depth):
            return
        if w < doc.width or d < doc.depth:
            if QMessageBox.question(self, "Resize", "Shrinking removes the cells outside the new size. Continue?") != QMessageBox.Yes:
                return
        self.session.undo.push(ResizeCommand(self, doc, doc.resized(w, d), f"Resize map to {w}×{d}"))

    # -- painting ------------------------------------------------------------------------------
    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.tool_buttons[tool].setChecked(True)
        self.status.emit(f"Tool: {dict((t[0], t[1]) for t in TOOLS)[tool]}")

    def _new_spec(self, x: int, z: int):
        doc = self.doc
        spec = doc.spec(x, z)
        top_sel, side_sel = self.top_mat.currentData(), self.side_mat.currentData()
        top_sel = 0 if top_sel is None else top_sel
        side_sel = 0 if side_sel is None else side_sel
        t = self.tool
        if t == "hole":
            return HOLE
        if t in ("height", "flatten"):
            value = self.height.value() if t == "height" else self._flat
            return (value, top_sel, side_sel, False) if spec is HOLE else (value, spec[1], spec[2], spec[3])
        if spec is HOLE:
            return HOLE
        height, top, side, blocked = spec
        if t == "raise":
            return height + self.step.value(), top, side, blocked
        if t == "lower":
            return height - self.step.value(), top, side, blocked
        if t == "walk":
            return height, top, side, False
        if t == "block":
            return height, top, side, True
        if t == "top":
            return height, top_sel, side, blocked
        if t == "side":
            return height, top, side_sel, blocked
        return spec

    def _stroke_start(self, x: int, z: int) -> None:
        if self.doc is None:
            return
        self._before = {}
        spec = self.doc.spec(x, z)
        self._flat = self.height.value() if spec is HOLE else spec[0]

    def _stroke_cells(self, cells) -> None:
        doc = self.doc
        if doc is None or self._before is None:
            return
        for key in cells:
            if key in self._before:  # each cell changes once per stroke
                continue
            self._before[key] = bytes(doc.cells[key])
            doc.cells[key][:] = doc.with_spec(*key, self._new_spec(*key))
        doc.revision += 1
        self.canvas.update()
        self._schedule_scene()

    def _stroke_end(self) -> None:
        doc, before, self._before = self.doc, self._before, None
        if doc is None or not before:
            return
        after = {k: bytes(doc.cells[k]) for k in before}
        changed = [k for k in before if before[k] != after[k]]
        if not changed:
            return
        label = dict((t[0], t[1]) for t in TOOLS)[self.tool]
        self.session.undo.push(CellEditCommand(self, doc, {k: before[k] for k in changed}, {k: after[k] for k in changed},
                                               f"{label} ({len(changed)} cells)"))

    def _rect(self, x0: int, z0: int, x1: int, z1: int) -> None:
        self._stroke_start(x0, z0)
        self._stroke_cells([(x, z) for x in range(x0, x1 + 1) for z in range(z0, z1 + 1)])
        self._stroke_end()

    def _pick(self, x: int, z: int) -> None:
        spec = self.doc.spec(x, z)
        if spec is HOLE:
            self.status.emit(f"({x}, {z}) is a hole")
            return
        height, top, side, blocked = spec
        self.height.setValue(height)
        for combo, value in ((self.top_mat, top), (self.side_mat, side)):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)
        self.status.emit(f"Picked ({x}, {z}): height {height}, top {top}, side {side}{', unwalkable' if blocked else ''}")

    def _hover(self, x: int, z: int) -> None:
        doc = self.doc
        if doc is None or x < 0 or not doc.inside(x, z):
            return
        spec = doc.spec(x, z)
        if spec is HOLE:
            text = f"({x}, {z})  hole"
        else:
            height, top, side, blocked = spec
            text = f"({x}, {z})  height {height}  ·  top {top}  ·  side {side}{'  ·  unwalkable' if blocked else ''}"
        units = [m for m in self.canvas.markers if (m["x"], m["z"]) == (x, z)]
        if units:
            text += "  ·  " + ", ".join(m.get("name", "") for m in units)
        self.hover_label.setText(text)

    def document_changed(self, doc: MapDocument, structure: bool = False) -> None:
        """Called by the undo commands."""
        if doc is self.doc:
            self.canvas.set_document(doc, fit=structure)
            self._update_info()
            self._refresh_units()
            self._schedule_scene()
        self._mark_list()
        self.dirtyChanged.emit()

    def _mark_list(self) -> None:
        for i in range(self.map_list.count()):
            item = self.map_list.item(i)
            rid = item.data(Qt.UserRole)
            doc = self.docs.get(rid)
            row = self._row(rid) or {}
            item.setText(f"{rid} · {row.get('enumName', '')}{' •' if doc is not None and doc.dirty else ''}")

    # -- 3D -------------------------------------------------------------------------------------
    def _schedule_scene(self) -> None:
        if self.tabs.currentWidget() is self.gl and self.doc is not None:
            self._scene_timer.start()

    def _build_scene(self) -> None:
        doc = self.doc
        if doc is None or self.builder is None:
            return
        key = (self.current, doc.revision)
        if key == self._scene_key:
            return
        self._scene_key = key
        self.pool.start(_SceneJob(self, key, doc.to_bytes()))

    def _scene_done(self, key, scene, error: str) -> None:
        if error:
            self.status.emit(f"3D view: {error.splitlines()[0]}")
            return
        if key[0] != self.current:
            return
        same_map = self.gl.scene is not None and getattr(self.gl, "_map_id", None) == key[0]
        self.gl._map_id = key[0]
        self.gl.set_scene(scene, keep_camera=same_map)
        self._refresh_units()

    # -- stages and units -------------------------------------------------------------------
    def _stages_using(self, rid: int) -> list[int]:
        out = []
        for sid in self.session.ids("stage"):
            row = self.session.get("stage", sid) or {}
            if row.get("mapID") == rid and row.get("mapType", 0) == 0:
                out.append(sid)
        return out

    def _fill_stages(self) -> None:
        self.stage_list.blockSignals(True)
        self.stage_list.clear()
        if self.current is None:
            self.stage_list.blockSignals(False)
            return
        stages = self._stages_using(self.current)
        for sid in stages:
            item = QListWidgetItem(f"{sid} · {self.session.label('stage', sid)}")
            item.setData(Qt.UserRole, sid)
            self.stage_list.addItem(item)
            if sid == self.preview_stage:
                self.stage_list.setCurrentItem(item)
        if self.preview_stage not in stages:
            self.preview_stage = stages[0] if stages else None
            if stages:
                self.stage_list.setCurrentRow(0)
        self.stage_list.blockSignals(False)
        has = self.preview_stage is not None
        self.btn_restore.setEnabled(has)
        self.btn_units.setEnabled(has)
        self._refresh_units()

    def _stage_selected(self, item, _previous) -> None:
        self.preview_stage = item.data(Qt.UserRole) if item is not None else None
        self._refresh_units()

    def _use_on_stage(self) -> None:
        if self.current is None:
            return
        dialog = StagePickerDialog(self.session, "Use this map on a stage", self, current=1010102)
        if dialog.exec() and dialog.stage_id() is not None:
            self.bind_stage(dialog.stage_id())

    def bind_stage(self, sid: int) -> None:
        row = self.session.get("stage", sid) or {}
        self.session.undo.beginMacro(f"Use map {self.current} on stage {sid}")
        self.session.set_value("stage", sid, ("mapID",), self.current, f"Stage {sid} map → {self.current}")
        if row.get("mapType", 0) != 0:
            self.session.set_value("stage", sid, ("mapType",), 0, f"Stage {sid} mapType → 0")
        self.session.undo.endMacro()
        self.preview_stage = sid
        self._fill_stages()
        self.status.emit(f"Stage {sid} now uses map {self.current} (Save all to write it). Restore stage puts its map back.")

    def _restore_stage(self) -> None:
        sid = self.preview_stage
        state = self.session.state("stage", sid) if sid is not None else None
        if state is None:
            return
        original = state.vanilla or state.base or {}
        if not original or original.get("mapID") == self.current:
            QMessageBox.information(self, "Restore stage", "This stage has no other map to go back to (it was created for this map).")
            return
        self.session.undo.beginMacro(f"Restore stage {sid} map")
        self.session.set_value("stage", sid, ("mapID",), original.get("mapID", 0))
        self.session.set_value("stage", sid, ("mapType",), original.get("mapType", 0))
        self.session.undo.endMacro()
        self._fill_stages()
        self.status.emit(f"Stage {sid} uses map {original.get('mapID')} again (Save all to write it)")

    def _edit_units(self) -> None:
        if self.preview_stage is None:
            return
        if self.doc is not None and self.doc.dirty:
            self.status.emit("The Stages tab reads the saved map file — Save all first to see your latest terrain there.")
        self.openStage.emit(self.preview_stage)

    def _refresh_units(self) -> None:
        doc = self.doc
        markers, problems = [], []
        if doc is not None and self.preview_stage is not None and self.chk_units.isChecked():
            lay = stage_layout(self.session, self.preview_stage)
            if lay is not None:
                start = lay.stage.get("startPos") or []
                if len(start) >= 2:
                    markers.append({"key": ("start",), "kind": "base", "x": start[0], "z": start[1], "fill": "#3b82f6",
                                    "text": "B", "name": "your base panel"})
                for slot in lay.slots:
                    if slot.role == "spawn" or slot.unit is None or slot.unit.get("isGiant"):
                        continue
                    x, z = slot.pos
                    pc, chara = slot.pc or {}, slot.chara or {}
                    wf = chara.get("windowFaceID", 0)
                    pix = self.icons.pixmap(FACE_BASE + wf, 64) if wf else None
                    side = 2 if is_object(slot) else pc.get("npcType", 1)
                    name = self.session.label("character", slot.chara_id) or f"unit {slot.unit_id}"
                    kind = "base" if slot.role == "panel" else "unit"
                    markers.append({"key": slot.key, "kind": kind, "x": x, "z": z, "pixmap": pix,
                                    "fill": "#f97316" if slot.role == "panel" else ("#9ca3af" if is_geo_symbol(slot) else SIDE_COLORS.get(side, "#ef6b73")),
                                    "text": "EB" if slot.role == "panel" else name[:2], "facing": slot.unit.get("rotY", 0),
                                    "name": name})
                for m in markers:
                    if not doc.walkable(m["x"], m["z"]):
                        m["bad"] = True
                        where = "off the map" if not doc.inside(m["x"], m["z"]) else "on a hole or unwalkable cell"
                        problems.append(f"{m['name']} at ({m['x']}, {m['z']}) is {where}")
        self.canvas.set_markers(markers)
        gl_units = []
        for m in markers:
            spec = doc.spec(m["x"], m["z"]) if doc is not None and doc.inside(m["x"], m["z"]) else HOLE
            y = (spec[0] / 10.0) if spec is not HOLE else 0.0
            gl_units.append({"key": m["key"], "kind": "base" if m["kind"] == "base" else "unit", "x": m["x"], "z": m["z"],
                             "y": y, "facing": m.get("facing") if m["kind"] == "unit" else None,
                             "fill": m["fill"], "pixmap": m.get("pixmap")})
        self.gl.set_units(gl_units, None)
        if self.preview_stage is None:
            self.unit_note.setText("")
        elif problems:
            self.unit_note.setText("⚠ " + "\n⚠ ".join(problems[:8]))
        else:
            self.unit_note.setText(f"All {len(markers)} units of stage {self.preview_stage} stand on walkable cells.")
        self.problem.setText("Units on bad cells: " + "; ".join(problems[:4]) if problems else "")
        self.problem.setVisible(bool(problems))

    # -- saving ---------------------------------------------------------------------------------
    def dirty_count(self) -> int:
        return sum(1 for rid, doc in self.docs.items() if doc.dirty and self._row(rid) is not None)

    def save_files(self) -> tuple[list[str], list[str]]:
        """Write every changed map file. Returns (written paths, errors)."""
        written, errors = [], []
        if not self.session.ready:
            return written, errors
        mod = self.session.mod
        for rid, doc in self.docs.items():
            row = self._row(rid)
            if row is None or not doc.dirty:
                continue
            path = row.get("mapFileName", "") or doc.path
            if not path.lower().endswith(".ced"):
                errors.append(f"map {rid}: mapFileName '{path}' is not a .ced path")
                continue
            target = mod.mod_dir / "files" / path
            try:
                mod._backup(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(doc.to_bytes())
                doc.path = path
                doc.mark_saved()
                written.append(str(target))
            except OSError as error:
                errors.append(f"map {rid}: {error}")
        if written:
            self.maps = MapFiles(self.session.game_dir, mod.mod_dir)
            self._mark_list()
            self._update_info()
            self.dirtyChanged.emit()
        return written, errors
