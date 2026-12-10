import os
from typing import Dict, List, Optional, Tuple

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout, QSplitter,
    QTabWidget, QLabel, QCheckBox, QPushButton, QFileDialog,
    QGroupBox, QSpinBox, QStatusBar, QScrollArea, QMessageBox,
    QProgressBar, QStackedWidget, QSlider,
)
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QShortcut, QKeySequence
from PyQt6.QtCore import Qt, QThread, QObject, pyqtSignal, QTimer

import numpy as np
from PIL import Image

from .layer_config import (
    LayerInfo, LayerType, LAYER_DISPLAY_COLOR, LAYER_ORDER, LAYER_ORDER_FROM_BOTTOM,
    TOP_LAYER_TYPES, BOTTOM_LAYER_TYPES,
)
from .extractor import extract_archive, discover_layers, cleanup_extraction
from .renderer import (
    RenderedLayer, render_layer, composite_layers,
    get_board_size_mm, get_global_bbox, render_layer_to_canvas,
    draw_drill_holes,
)
from .view_2d import Viewer2D
from .view_3d import Viewer3D, _layer_z  # _layer_z used by ThreeDWorker
from .drill_parser import parse_drill_files, parse_drr, DrillHole
from .board_shape import build_board_shape
from .inspector import Inspector
from .view_copper import CopperView
from .net_list import NetListPanel
from . import render_pool
from .connectivity import analyse as analyse_connectivity
from .gerber_objects import parse_board, object_kind, object_rows, COPPER_TYPES
from . import placement as placement_io
from . import theme


# ──────────────────────────────────────────────
# Worker: copper connectivity (background)
# ──────────────────────────────────────────────

class ConnWorker(QObject):
    progress = pyqtSignal(int, int, str)
    ready    = pyqtSignal(object)        # ConnResult | None
    failed   = pyqtSignal(str)

    def __init__(self, layers, holes, rendered, dpi):
        super().__init__()
        self._args = (list(layers), list(holes), list(rendered), dpi)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _emit(self, signal, *args):
        # The window may already be gone (closed mid-analysis): stop quietly.
        try:
            signal.emit(*args)
        except RuntimeError:
            self._cancelled = True

    def run(self):
        layers, holes, rendered, dpi = self._args
        try:
            res = analyse_connectivity(
                layers, holes, rendered, dpi,
                [l.path for l in layers if l.layer_type == LayerType.BOARD_OUTLINE],
                progress=lambda a, b, m: self._emit(self.progress, a, b, m),
                cancelled=lambda: self._cancelled,
            )
        except Exception as e:   # keep the UI alive whatever the artwork does
            if self._cancelled:
                return
            import logging
            logging.exception("Connectivity analysis failed")
            self._emit(self.failed, str(e))
            return
        if not self._cancelled:
            self._emit(self.ready, res)


# ──────────────────────────────────────────────
# Worker: render Gerber layers (background)
# ──────────────────────────────────────────────

class RenderWorker(QObject):
    layer_done = pyqtSignal(object)   # RenderedLayer | None
    finished   = pyqtSignal()
    progress   = pyqtSignal(int, int) # done, total

    def __init__(self, layers: List[LayerInfo], dpi: int):
        super().__init__()
        self._layers = layers
        self._dpi = dpi
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
        for f in getattr(self, "_futures", []):
            f.cancel()

    def _deliver(self, info: LayerInfo, result, done: int, total: int):
        if result is not None:
            result.info = info            # worker processes return a copy
            info.rendered = True
        else:
            info.failed = True
        self.layer_done.emit(result)
        self.progress.emit(done, total)

    def run(self):
        """Render every layer in parallel worker processes, delivering each
        as it completes; serial in-process fallback if no pool."""
        from concurrent.futures import wait, FIRST_COMPLETED
        total = len(self._layers)
        futures = render_pool.submit_render(self._layers, self._dpi)
        self._futures = futures
        if not futures:
            for i, info in enumerate(self._layers):
                if self._cancelled:
                    break
                self._deliver(info, render_layer(info, self._dpi), i + 1, total)
            self.finished.emit()
            return

        info_of = {f: info for f, info in zip(futures, self._layers)}
        pending, done = set(futures), 0
        while pending and not self._cancelled:
            finished, pending = wait(pending, timeout=0.25, return_when=FIRST_COMPLETED)
            for f in finished:
                info = info_of[f]
                try:
                    result = f.result()
                except Exception:
                    # worker crashed on this file → try once in-process
                    result = render_layer(info, self._dpi)
                done += 1
                self._deliver(info, result, done, total)
        self.finished.emit()


# ──────────────────────────────────────────────
# Worker: build per-layer canvases for 3D (background)
# ──────────────────────────────────────────────

class ThreeDWorker(QObject):
    """Composites each visible layer into a global-bbox canvas, returns numpy arrays."""
    ready    = pyqtSignal(object)   # dict {filename: (np.ndarray, LayerInfo, z_slot)}
    progress = pyqtSignal(int, int)

    def __init__(self, rendered: List[RenderedLayer], dpi: int):
        super().__init__()
        self._rendered  = rendered
        self._dpi       = dpi
        self._cancelled = False

    # Longest texture side in pixels. Caps memory/GPU cost on large boards while
    # letting small boards use the full requested DPI.
    _MAX_TEX_PX = 4096

    def _texture_dpi(self, gmin_x, gmax_x, gmin_y, gmax_y) -> float:
        longest_mm = max(gmax_x - gmin_x, gmax_y - gmin_y, 1.0)
        return min(float(self._dpi), self._MAX_TEX_PX * 25.4 / longest_mm)

    def cancel(self):
        self._cancelled = True

    def run(self):
        if not self._rendered:
            self.ready.emit({})
            return

        gmin_x, gmax_x, gmin_y, gmax_y = get_global_bbox(self._rendered)
        total = len(self._rendered)
        tex_dpi = self._texture_dpi(gmin_x, gmax_x, gmin_y, gmax_y)

        # Separate counters: INNER_COPPER (G1,G2…) and INNER_PLANE (GG*) each
        # get their own sequence so z_slots stay within the correct Z range.
        inner_copper_counter = 0
        inner_plane_counter  = 0
        result: Dict[str, tuple] = {}

        for i, rl in enumerate(self._rendered):
            if self._cancelled:
                break
            canvas = render_layer_to_canvas(
                rl, gmin_x, gmax_x, gmin_y, gmax_y, tex_dpi
            )
            if canvas.mode != "RGBA":
                canvas = canvas.convert("RGBA")
            arr = np.array(canvas)  # shape (H, W, 4)

            key = rl.info.filename
            if rl.info.layer_type == LayerType.INNER_COPPER:
                idx = inner_copper_counter
                inner_copper_counter += 1
            elif rl.info.layer_type == LayerType.INNER_PLANE:
                idx = inner_plane_counter
                inner_plane_counter += 1
            else:
                idx = 0
            z_slot = _layer_z(rl.info, idx)
            result[key] = (arr, rl.info, z_slot)
            self.progress.emit(i + 1, total)

        self.ready.emit(result)


# ──────────────────────────────────────────────
# Layer panel row widget
# ──────────────────────────────────────────────

class LayerRow(QWidget):
    toggled         = pyqtSignal(str, bool)
    color_changed   = pyqtSignal(str, int, int, int)   # filename, r, g, b
    opacity_changed = pyqtSignal(str, float)          # filename, 0…1

    def __init__(self, info: LayerInfo, parent=None):
        super().__init__(parent)
        self._info = info
        self._color_hex = LAYER_DISPLAY_COLOR.get(info.layer_type, "#888888")

        self.setObjectName("layerRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setToolTip(info.filename)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 3, 8, 4)
        outer.setSpacing(0)
        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        outer.addLayout(layout)

        # Clickable color swatch — opens QColorDialog
        self._swatch = QPushButton()
        self._swatch.setFixedSize(14, 14)
        self._swatch.setCursor(Qt.CursorShape.PointingHandCursor)
        self._swatch.setToolTip("Click to change layer colour")
        self._swatch.clicked.connect(self._pick_color)
        self._apply_swatch()

        self._check = QCheckBox(info.layer_type.value)
        self._check.setObjectName("layerName")
        self._check.setChecked(True)

        ext_lbl = QLabel(info.extension.lstrip(".").lower())
        ext_lbl.setObjectName("layerExt")

        layout.addWidget(self._swatch)
        layout.addWidget(self._check)
        layout.addStretch()
        layout.addWidget(ext_lbl)

        # opacity: slim slider under the name
        op = QHBoxLayout()
        op.setContentsMargins(22, 0, 0, 0)
        op.setSpacing(6)
        self._opacity = QSlider(Qt.Orientation.Horizontal)
        self._opacity.setObjectName("opacity")
        self._opacity.setRange(0, 100)
        self._opacity.setValue(100)
        self._opacity.setPageStep(10)
        self._opacity.setFixedHeight(14)
        self._opacity.setToolTip("Layer opacity (2D view and 3D Exploded view). "
                                 "Double-click to reset to 100 %.")
        self._opacity_lbl = QLabel("100%")
        self._opacity_lbl.setObjectName("layerExt")
        self._opacity_lbl.setFixedWidth(30)
        self._opacity_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        op.addWidget(self._opacity, 1)
        op.addWidget(self._opacity_lbl)
        outer.addLayout(op)
        self._opacity.valueChanged.connect(self._on_opacity)
        self._opacity.installEventFilter(self)

        self._check.toggled.connect(lambda v: self.toggled.emit(info.filename, v))

    def _on_opacity(self, v: int):
        self._opacity_lbl.setText(f"{v}%")
        self.opacity_changed.emit(self._info.filename, v / 100.0)

    def eventFilter(self, obj, ev):
        from PyQt6.QtCore import QEvent
        if obj is self._opacity and ev.type() == QEvent.Type.MouseButtonDblClick:
            self._opacity.setValue(100)
            return True
        return super().eventFilter(obj, ev)

    def _apply_swatch(self):
        self._swatch.setStyleSheet(
            f"QPushButton {{ background:{self._color_hex}; border:1px solid rgba(255,255,255,40);"
            f" border-radius:3px; padding:0; min-width:0; }}"
            f"QPushButton:hover {{ border-color:#ffffff; }}"
        )

    def _pick_color(self):
        from PyQt6.QtWidgets import QColorDialog
        from PyQt6.QtGui import QColor
        initial = QColor(self._color_hex)
        color = QColorDialog.getColor(
            initial, self,
            f"Layer colour — {self._info.layer_type.value} ({self._info.filename})",
        )
        if color.isValid():
            self._color_hex = color.name()
            self._apply_swatch()
            self.color_changed.emit(
                self._info.filename, color.red(), color.green(), color.blue()
            )

    def filename(self) -> str:
        return self._info.filename


# ──────────────────────────────────────────────
# Main window
# ──────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gerber PCB Viewer")
        self.setAcceptDrops(True)

        self._layers:     List[LayerInfo]     = []
        self._rendered:   List[RenderedLayer]  = []
        self._visible:    Dict[str, bool]      = {}
        self._layer_colors: Dict[str, Tuple[int,int,int]] = {}  # filename → (r,g,b)
        self._dpi: int = 600   # default render resolution
        self._layer_rows: List[LayerRow]       = []
        self._board_size_mm: Optional[Tuple[float, float]] = None
        self._bbox_origin: Tuple[float, float] = (0.0, 0.0)
        self._drill_holes: List[DrillHole] = []
        self._extract_dir: Optional[str] = None   # temp folder of the open archive
        self._project_path: Optional[str] = None
        self._shape = None                          # BoardShape | None
        self._opacity: Dict[str, float] = {}        # filename → 0…1
        self._xray = False
        # Gerber objects with X2 attributes, parsed in the background
        from concurrent.futures import ThreadPoolExecutor
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gerber-objects")
        self._obj_future = None
        self._placement_paths: List[str] = []
        self._placement = None                      # placement.Placement | None
        self._selection: Optional[dict] = None      # current 2D click selection
        self._opacity_dirty: set = set()
        self._opacity_timer = QTimer(self)
        self._opacity_timer.setSingleShot(True)
        self._opacity_timer.setInterval(120)
        self._opacity_timer.timeout.connect(self._apply_opacity)

        # Render thread state
        self._r_thread: Optional[QThread] = None
        self._r_worker: Optional[RenderWorker] = None

        # 3D thread state
        self._3d_thread: Optional[QThread] = None
        self._3d_worker: Optional[ThreeDWorker] = None
        self._3d_dirty: bool = False

        # Copper connectivity thread state
        self._cu_thread: Optional[QThread] = None
        self._cu_worker: Optional[ConnWorker] = None
        self._cu_dirty: bool = False
        self._orphans: list = []    # cancelled copper workers still finishing

        self._build_ui()
        self._apply_dark_theme()

    # ── UI ────────────────────────────────────

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        root.addWidget(splitter)

        # ── centre: renders ──
        self._tabs = QTabWidget()
        self._tabs.setDocumentMode(True)
        self._viewer_2d = Viewer2D()
        self._viewer_3d = Viewer3D()
        self._viewer_cu = CopperView()
        self._viewer_2d.side_changed.connect(lambda _s: self._refresh_2d())
        self._viewer_2d.cursor_moved.connect(self._on_cursor)
        self._viewer_2d.clicked.connect(self._on_2d_click)
        self._tabs.addTab(self._viewer_2d, "2D Board")
        self._tabs.addTab(self._viewer_3d, "3D View")
        self._tabs.addTab(self._viewer_cu, "Copper Nets")
        self._tabs.setTabToolTip(2, "All copper layers side by side; click copper to "
                                    "trace its net and check for shorts / opens")
        self._tabs.currentChanged.connect(self._on_tab_changed)

        # ── right: inspector ──
        self._inspector = Inspector(self._viewer_2d, self._viewer_3d, self._viewer_cu,
                                    self._dpi)
        self._inspector.open_requested.connect(self._open_dialog)
        self._inspector.close_requested.connect(self._close_project)
        self._inspector.rerender_requested.connect(self._rerender)
        self._inspector.xray_changed.connect(self._set_xray)
        self._inspector.parts_import_requested.connect(self._import_parts_dialog)
        self._inspector.parts_clear_requested.connect(self._clear_parts)
        self._inspector.parts_options_changed.connect(self._on_parts_options)
        self._inspector.part_find_requested.connect(self._select_part)
        self._inspector.selection_zoom_requested.connect(self._zoom_selection)
        self._inspector.selection_clear_requested.connect(self._clear_selection)
        self._inspector.set_parts_enabled(False)

        # ── left: layers (2D / 3D) or nets (Copper Nets) ──
        self._net_list = NetListPanel()
        self._net_list.net_clicked.connect(self._viewer_cu.select_net)
        self._net_list.net_activated.connect(self._zoom_to_net)
        self._viewer_cu.selection_changed.connect(self._net_list.show_selection)
        self._left = QStackedWidget()
        self._left.addWidget(self._build_left_panel())
        self._left.addWidget(self._net_list)
        splitter.addWidget(self._left)
        splitter.addWidget(self._tabs)
        splitter.addWidget(self._inspector)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([250, 1000, 310])

        # Status bar with embedded progress bar
        self._status = QStatusBar()
        self._status.setSizeGripEnabled(False)
        self.setStatusBar(self._status)

        self._progress = QProgressBar()
        self._progress.setRange(0, 100)
        self._progress.setFixedWidth(200)
        self._progress.setFixedHeight(14)
        self._progress.setTextVisible(True)
        self._progress.setFormat("%v / %m layers")
        self._progress.hide()
        self._status.addPermanentWidget(self._progress)

        self._status.showMessage("Drop a ZIP / RAR / 7z of Gerber files to open a board.")

        # Shortcuts
        for keys, slot in (
            ("Ctrl+O", self._open_dialog),
            ("Ctrl+W", self._close_project),
            ("F",      self._fit_current),
            ("Esc",    self._on_escape),
            ("X",      lambda: self._set_xray(not self._xray)),
            ("P",      self._inspector.toggle_parts),
            ("Ctrl+3", lambda: self._tabs.setCurrentIndex(2)),
            ("R",      self._viewer_3d.reset_view),
            ("Ctrl+1", lambda: self._tabs.setCurrentIndex(0)),
            ("Ctrl+2", lambda: self._tabs.setCurrentIndex(1)),
        ):
            QShortcut(QKeySequence(keys), self, activated=slot)

    def _build_left_panel(self) -> QWidget:
        panel = QWidget()
        panel.setObjectName("sidePanel")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setMinimumWidth(220)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header: title, count, All / None
        header = QWidget()
        header.setObjectName("panelHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 10, 8)
        hl.setSpacing(4)
        title = QLabel("LAYERS")
        title.setObjectName("panelTitle")
        self._layer_count = QLabel("")
        self._layer_count.setObjectName("panelCount")
        btn_all = QPushButton("All")
        btn_none = QPushButton("None")
        for b, tip, slot in ((btn_all, "Show every layer", self._show_all),
                             (btn_none, "Hide every layer", self._show_none)):
            b.setObjectName("small")
            b.setToolTip(tip)
            b.clicked.connect(slot)
        hl.addWidget(title)
        hl.addWidget(self._layer_count)
        hl.addStretch()
        hl.addWidget(btn_all)
        hl.addWidget(btn_none)
        layout.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)

        self._layer_container = QWidget()
        self._layer_layout = QVBoxLayout(self._layer_container)
        self._layer_layout.setContentsMargins(6, 6, 6, 6)
        self._layer_layout.setSpacing(1)
        self._layer_layout.addStretch()

        scroll.setWidget(self._layer_container)
        layout.addWidget(scroll, 1)
        return panel

    def _apply_dark_theme(self):
        from PyQt6.QtWidgets import QApplication
        theme.apply(QApplication.instance())

    # ── Drag-drop / file open ──────────────────

    def _open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open PCB Archive", os.path.expanduser("~"),
            "Archives (*.rar *.zip *.7z);;All files (*.*)",
        )
        if path:
            self._load_archive(path)

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if not os.path.isfile(path):
                continue
            ext = os.path.splitext(path)[1].lower()
            if self._rendered and ext in placement_io.PLACEMENT_EXTS:
                self._import_parts(path)
            else:
                self._load_archive(path)
            break

    # ── Load pipeline ──────────────────────────

    def _load_archive(self, path: str):
        self._cancel_all()
        self._clear_state()
        self.setWindowTitle(f"Gerber PCB Viewer — {os.path.basename(path)}")
        self._status.showMessage("Extracting archive…")
        cleanup_extraction(self._extract_dir)
        self._extract_dir = None

        try:
            extract_dir = extract_archive(path)
        except Exception as e:
            QMessageBox.critical(self, "Extraction Failed", str(e))
            self._status.showMessage("Could not open the archive.")
            return
        self._extract_dir = extract_dir

        layers = discover_layers(extract_dir)
        if not layers:
            QMessageBox.warning(self, "No Layers Found",
                "No Gerber files were found in the archive.")
            return

        self._layers = layers
        self._visible = {l.filename: True for l in layers}
        self._obj_future = self._pool.submit(parse_board, list(layers))
        self._placement_paths = placement_io.find_placement_files(extract_dir)
        self._build_layer_panel()
        self._project_path = path
        self._inspector.set_project(path)

        # Find DRR report (gives per-file layer-pair info for blind/buried vias)
        drr_paths = [
            os.path.join(root, f)
            for root, _, files in os.walk(extract_dir)
            for f in files if f.upper().endswith(".DRR")
        ]
        layer_pairs = parse_drr(drr_paths[0]) if drr_paths else {}

        # Parse all Excellon drill files — any file classified as DRILL
        drill_paths = [
            l.path for l in layers
            if l.layer_type == LayerType.DRILL
        ]
        self._drill_holes = parse_drill_files(drill_paths, layer_pairs)

        self._dpi = self._inspector.dpi()
        self._status.showMessage(
            f"Found {len(layers)} layers, {len(self._drill_holes)} drill holes"
            f" — rendering at {self._dpi} DPI…"
        )
        self._start_2d_render(layers)

    def _build_layer_panel(self):
        for row in self._layer_rows:
            self._layer_layout.removeWidget(row)
            row.deleteLater()
        self._layer_rows.clear()

        # Remove trailing stretch
        item = self._layer_layout.takeAt(self._layer_layout.count() - 1)

        for info in self._layers:
            row = LayerRow(info)
            row.toggled.connect(self._on_layer_toggled)
            row.color_changed.connect(self._on_layer_color_changed)
            row.opacity_changed.connect(self._on_layer_opacity)
            self._layer_layout.addWidget(row)
            self._layer_rows.append(row)

        self._layer_layout.addStretch()
        self._layer_count.setText(str(len(self._layers)))

    # ── 2D render thread ───────────────────────

    def _start_2d_render(self, layers: List[LayerInfo]):
        worker = RenderWorker(layers, self._dpi)
        thread = QThread()
        worker.moveToThread(thread)
        worker.layer_done.connect(self._on_layer_done)
        worker.progress.connect(self._on_2d_progress)
        worker.finished.connect(self._on_2d_finished)
        thread.started.connect(worker.run)
        self._r_worker = worker
        self._r_thread = thread

        self._progress.setRange(0, len(layers))
        self._progress.setValue(0)
        self._progress.show()

        thread.start()

    def _stale(self, current_worker) -> bool:
        """True when a signal comes from a worker that was cancelled or replaced,
        e.g. a new file was opened while the previous one was still rendering."""
        sender = self.sender()
        return sender is not None and sender is not current_worker

    def _on_layer_done(self, result):
        if self._stale(self._r_worker):
            return
        if result is not None:
            self._rendered.append(result)
        n = len(self._rendered)
        if n % 3 == 0 or n == 1:
            self._refresh_2d()

    def _on_2d_progress(self, done: int, total: int):
        if self._stale(self._r_worker):
            return
        self._progress.setRange(0, total)
        self._progress.setValue(done)
        self._status.showMessage(f"Rendering layers… {done} / {total}")

    def _on_2d_finished(self):
        if self._stale(self._r_worker):
            return
        if self._r_thread:
            self._r_thread.quit()
            self._r_thread.wait()
        self._r_thread = None
        self._r_worker = None
        # Parallel rendering finishes layers in any order; restore stack order
        # (the 3D builder numbers inner layers by their position).
        order = {l.filename: i for i, l in enumerate(self._layers)}
        self._rendered.sort(key=lambda r: order.get(r.info.filename, 1 << 30))
        self._refresh_2d()
        self._3d_dirty = True
        self._progress.hide()

        n = len(self._rendered)
        w, h = get_board_size_mm(self._rendered)
        self._board_size_mm = (w, h)
        self._shape = self._build_shape()
        self._inspector.set_board_info(self._board_info())
        self._inspector.set_parts_enabled(True)
        if self._placement is None:
            self._load_parts(self._placement_paths, quiet=True)
        else:
            self._refresh_overlay()
        failed = sum(1 for l in self._layers if l.failed and l.layer_type != LayerType.DRILL)
        self._status.showMessage(
            f"Rendered {n} layers at {self._dpi} dpi"
            + (f"  ·  {failed} could not be read" if failed else "")
        )

        self._cu_dirty = True
        # If the user is already on the 3D / Copper tab, start that work now
        if self._tabs.currentIndex() == 1:
            self._start_3d_render()
        elif self._tabs.currentIndex() == 2:
            self._start_conn_analysis()

    # ── 3D render thread ───────────────────────

    def _zoom_to_net(self, net: str):
        res = self._viewer_cu.result()
        if res is None or net not in res.net_components:
            return
        self._viewer_cu.select_net(net)
        self._viewer_cu.zoom_to_component(res.net_components[net][0])

    def _on_tab_changed(self, index: int):
        self._inspector.set_view_tab(index)
        self._left.setCurrentIndex(1 if index == 2 else 0)
        if index == 1 and self._3d_dirty and self._rendered:
            self._start_3d_render()
        elif index == 2 and self._cu_dirty and self._rendered:
            self._start_conn_analysis()

    def _fit_current(self):
        {0: self._viewer_2d.fit, 1: lambda: None, 2: self._viewer_cu.fit}.get(
            self._tabs.currentIndex(), lambda: None)()

    # ── Copper connectivity thread ─────────────

    def _start_conn_analysis(self):
        if self._cu_thread and self._cu_thread.isRunning():
            return
        if not self._rendered:
            return
        self._cu_dirty = False
        worker = ConnWorker(self._layers, self._drill_holes, self._rendered, self._dpi)
        thread = QThread()
        worker.moveToThread(thread)
        worker.progress.connect(self._on_conn_progress)
        worker.ready.connect(self._on_conn_ready)
        worker.failed.connect(self._on_conn_failed)
        thread.started.connect(worker.run)
        self._cu_worker, self._cu_thread = worker, thread
        self._viewer_cu.show_progress(0, 1, "Preparing…")
        self._status.showMessage("Tracing copper connectivity…")
        thread.start()

    def _finish_conn_thread(self):
        if self._cu_thread:
            self._cu_thread.quit()
            self._cu_thread.wait()
        self._cu_thread = self._cu_worker = None
        self._progress.hide()

    def _on_conn_progress(self, done: int, total: int, msg: str):
        if self._stale(self._cu_worker):
            return
        self._viewer_cu.show_progress(done, total, msg)
        self._progress.setFormat("%v / %m")
        self._progress.setRange(0, total)
        self._progress.setValue(done)
        self._progress.show()

    def _on_conn_ready(self, res):
        if self._stale(self._cu_worker):
            return
        self._finish_conn_thread()
        self._progress.setFormat("%v / %m layers")
        if res is None:
            self._viewer_cu.show_message("No copper layers",
                                         "This archive has no copper Gerbers to trace.")
            self._inspector.set_conn_result(None)
            self._net_list.set_result(None)
            return
        self._viewer_cu.set_result(res)
        self._inspector.set_conn_result(res)
        self._net_list.set_result(res)
        ns, no = len(res.shorts), len(res.opens)
        verdict = "no shorts or opens" if not (ns or no) else f"{ns} short(s), {no} open(s)"
        self._status.showMessage(
            f"Connectivity: {len(res.components)} connected pieces, "
            f"{len(res.net_components)} named nets — {verdict}")

    def _on_conn_failed(self, msg: str):
        if self._stale(self._cu_worker):
            return
        self._finish_conn_thread()
        self._progress.setFormat("%v / %m layers")
        self._viewer_cu.show_message("Connectivity analysis failed", msg)
        self._status.showMessage("Connectivity analysis failed")

    def _start_3d_render(self):
        if self._3d_thread and self._3d_thread.isRunning():
            return  # already running
        if not self._rendered:
            return

        self._viewer_3d.set_loading(True)
        self._status.showMessage("Building 3D view…")

        n = len(self._rendered)
        self._progress.setRange(0, n)
        self._progress.setValue(0)
        self._progress.show()

        worker = ThreeDWorker(list(self._rendered), self._dpi)
        thread = QThread()
        worker.moveToThread(thread)
        worker.progress.connect(self._on_3d_progress)
        worker.ready.connect(self._on_3d_ready)
        thread.started.connect(worker.run)
        self._3d_worker = worker
        self._3d_thread = thread
        thread.start()

    def _on_3d_progress(self, done: int, total: int):
        if self._stale(self._3d_worker):
            return
        self._progress.setRange(0, total)
        self._progress.setValue(done)
        self._viewer_3d.show_progress(done, total)
        self._status.showMessage(f"Building 3D view… {done} / {total} layers")

    def _on_3d_ready(self, layer_images: dict):
        if self._stale(self._3d_worker):
            return
        if self._3d_thread:
            self._3d_thread.quit()
            self._3d_thread.wait()
        self._3d_thread = None
        self._3d_worker = None
        self._progress.hide()
        self._viewer_3d.hide_progress()

        bsz = self._board_size_mm or get_board_size_mm(self._rendered)
        gmin_x, _, gmin_y, _ = get_global_bbox(self._rendered)
        self._bbox_origin = (gmin_x, gmin_y)

        # Real board outline (built when the 2D render finished); None →
        # bounding-box rectangle.
        if self._shape is None:
            self._shape = self._build_shape()
        self._viewer_3d.set_board_shape(self._shape)
        # Holes before images, so the first render already has them
        self._viewer_3d.set_vias(self._drill_holes or [], gmin_x, gmin_y)
        self._viewer_3d.set_parts(self._placement.parts if self._placement else [],
                                  gmin_x, gmin_y,
                                  visible=self._inspector.parts_options()["show"],
                                  render=False)
        self._viewer_3d.update_layer_images(layer_images, bsz, dict(self._visible))

        self._3d_dirty = False
        self._status.showMessage(f"3D view ready  ·  {len(self._rendered)} layers")

    # ── Board shape / info ─────────────────────

    def _build_shape(self):
        """Board outline + holes relative to the global bbox, or None."""
        if not self._rendered:
            return None
        gmin_x, gmax_x, gmin_y, gmax_y = get_global_bbox(self._rendered)
        outline_paths = [l.path for l in self._layers
                         if l.layer_type == LayerType.BOARD_OUTLINE]
        return build_board_shape(outline_paths, self._drill_holes, gmin_x, gmin_y,
                                 gmax_x - gmin_x, gmax_y - gmin_y)

    def _board_info(self) -> Dict[str, str]:
        info: Dict[str, str] = {}
        shape = self._shape
        if shape is not None:
            pts = np.array([p for loop in shape.loops for p in loop])
            w = pts[:, 0].max() - pts[:, 0].min()
            h = pts[:, 1].max() - pts[:, 1].min()
            # Area from a fine raster of the outline (handles cut-outs and holes)
            ppm = min(20.0, 2000.0 / max(shape.width, shape.height, 1.0))
            H = int(np.ceil(shape.height * ppm)) + 1
            W = int(np.ceil(shape.width * ppm)) + 1
            area = shape.board_mask((H, W), ppm).sum() / ppm ** 2
            info["size"] = f"{w:.2f} × {h:.2f} mm"
            info["area"] = f"{area:.1f} mm²"
            info["outline"] = "Detected (profile layer)"
        else:
            w, h = self._board_size_mm or get_board_size_mm(self._rendered)
            info["size"] = f"{w:.2f} × {h:.2f} mm"
            info["area"] = "—"
            info["outline"] = "Not found · using extents"

        copper = {LayerType.TOP_COPPER, LayerType.BOT_COPPER,
                  LayerType.INNER_COPPER, LayerType.INNER_PLANE}
        n_cu = sum(1 for l in self._layers if l.layer_type in copper)
        info["copper"] = f"{n_cu} layer{'s' if n_cu != 1 else ''}"
        n_gerber = sum(1 for l in self._layers if l.layer_type != LayerType.DRILL)
        n_drill = len(self._layers) - n_gerber
        info["files"] = f"{n_gerber} + {n_drill} drill"

        holes = self._drill_holes
        if holes:
            plated = sum(1 for h in holes if h.plated)
            ds = [h.diameter_mm for h in holes]
            info["holes"] = str(len(holes))
            info["plating"] = f"{plated} PTH · {len(holes) - plated} NPTH"
            info["drill"] = f"{min(ds):.2f} – {max(ds):.2f} mm"
        else:
            info["holes"] = "0"
            info["plating"] = "—"
            info["drill"] = "—"
        return info

    def _on_cursor(self, px: float, py: float):
        """2D image pixel → board coordinates (mm, Gerber origin)."""
        size = self._viewer_2d.image_size()
        if px < 0 or not self._rendered or size is None:
            self._inspector.set_cursor_mm(None)
            return
        if self._viewer_2d.side() == "bottom":
            px = size[0] - px          # image is mirrored
        gmin_x, _, _, gmax_y = get_global_bbox(self._rendered)
        ppm = self._dpi / 25.4
        self._inspector.set_cursor_mm((gmin_x + px / ppm, gmax_y - py / ppm))

    # ── Compositing helpers ────────────────────

    def _refresh_2d(self):
        if not self._rendered:
            return
        # Both sides show every visible layer; Bottom stacks the bottom-side
        # layers uppermost and is mirrored (board seen from below).
        side = self._viewer_2d.side()
        # Same canvas for every side, so the board stays in place when switching
        gmin_x, gmax_x, gmin_y, gmax_y = get_global_bbox(self._rendered)
        img = composite_layers(
            self._rendered, self._visible, self._dpi,
            background=(14, 16, 20) if self._xray else (30, 30, 30),
            color_overrides=self._layer_colors or None,
            bbox=(gmin_x, gmax_x, gmin_y, gmax_y),
            from_bottom=(side == "bottom"),
            opacity=self._opacity or None,
            xray=self._xray,
        )
        if self._drill_holes:
            img = draw_drill_holes(
                img, self._drill_holes,
                gmin_x, gmax_x, gmin_y, gmax_y,
                self._dpi, outline_only=self._xray,
            )
        if side == "bottom":
            # Seen from below: mirror left↔right
            img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        bsz = get_board_size_mm(self._rendered)
        self._viewer_2d.update_image(img, bsz)
        self._refresh_overlay()

    # ── Layer panel events ─────────────────────

    def _on_layer_toggled(self, filename: str, visible: bool):
        self._visible[filename] = visible
        self._refresh_2d()
        self._viewer_3d.toggle_layer(filename, visible)

    def _on_layer_color_changed(self, filename: str, r: int, g: int, b: int):
        self._layer_colors[filename] = (r, g, b)
        self._refresh_2d()
        self._viewer_3d.update_layer_color(filename, r, g, b)

    def _show_all(self):
        self._visible = {k: True for k in self._visible}
        for row in self._layer_rows:
            row._check.blockSignals(True)
            row._check.setChecked(True)
            row._check.blockSignals(False)
        self._refresh_2d()
        self._viewer_3d.set_all_visible(True)

    def _show_none(self):
        self._visible = {k: False for k in self._visible}
        for row in self._layer_rows:
            row._check.blockSignals(True)
            row._check.setChecked(False)
            row._check.blockSignals(False)
        self._refresh_2d()
        self._viewer_3d.set_all_visible(False)

    def _rerender(self, dpi: Optional[int] = None):
        if not self._layers:
            return                      # no project: the choice applies on next open
        dpi = dpi or self._inspector.dpi()
        if dpi == self._dpi and (self._rendered or self._r_thread is not None):
            return                      # already shown / rendering at this resolution
        self._cancel_all()
        self._rendered.clear()
        self._shape = None
        self._3d_dirty = False
        self._cu_dirty = False
        self._viewer_2d.clear()
        self._viewer_3d.clear()
        self._viewer_cu.clear()
        self._inspector.set_conn_result(None)
        self._net_list.set_result(None)
        self._inspector.set_parts_enabled(False)
        for l in self._layers:
            l.rendered = False
            l.failed = False
        self._dpi = dpi or self._inspector.dpi()
        self._status.showMessage(f"Re-rendering at {self._dpi} dpi…")
        self._start_2d_render(self._layers)

    # ── Opacity / X-ray ────────────────────────

    def _on_layer_opacity(self, filename: str, value: float):
        if value >= 0.999:
            self._opacity.pop(filename, None)
        else:
            self._opacity[filename] = value
        self._opacity_dirty.add(filename)
        self._opacity_timer.start()          # redraw once the slider rests

    def _apply_opacity(self):
        self._refresh_2d()
        for fn in self._opacity_dirty:
            self._viewer_3d.set_layer_opacity(fn, self._opacity.get(fn, 1.0))
        self._opacity_dirty.clear()

    def _set_xray(self, on: bool):
        if on == self._xray:
            return
        self._xray = on
        self._inspector.set_xray(on)
        self._refresh_2d()
        self._status.showMessage("X-ray on: every layer shows through" if on else "X-ray off")

    # ── Parts (pick-and-place) ─────────────────

    def _objects(self):
        """Parsed Gerber objects (waits for the background parse), or None."""
        fut = self._obj_future
        if fut is None:
            return None
        try:
            return fut.result()
        except Exception as e:
            import logging
            logging.warning("Gerber object parse failed: %s", e)
            return None

    def _import_parts_dialog(self):
        if not self._rendered:
            return
        start = os.path.dirname(self._project_path) if self._project_path else os.path.expanduser("~")
        path, _ = QFileDialog.getOpenFileName(
            self, "Import pick-and-place / centroid file", start,
            "Placement files (*.csv *.txt *.pos *.mnt *.mnb *.xy *.tsv *.cpl *.pnp);;"
            "All files (*.*)")
        if path:
            self._import_parts(path)

    def _import_parts(self, path: str):
        if not self._load_parts([path], quiet=False):
            QMessageBox.warning(
                self, "No parts found",
                f"No part positions could be read from\n{os.path.basename(path)}.\n\n"
                "Expected a pick-and-place / centroid file with a designator column "
                "and X / Y columns (KiCad, Altium, EasyEDA / JLCPCB, Eagle …).")

    def _load_parts(self, paths: List[str], quiet: bool) -> bool:
        """Read placement files (or, with none, the Gerber X2 pads); True if
        any part was found."""
        if not self._rendered:
            return False
        objects = self._objects()
        try:
            pl = placement_io.load(paths, objects, get_global_bbox(self._rendered))
        except Exception as e:
            import logging
            logging.exception("Placement import failed")
            if not quiet:
                QMessageBox.warning(self, "Import failed", str(e))
            return False
        if not pl.parts:
            return False
        if paths and pl.sources == ["Gerber X2 pad attributes"] and not quiet:
            return False                      # the chosen file itself had no parts
        self._placement = pl
        self._inspector.set_parts(pl)
        self._clear_selection()
        self._refresh_overlay()
        gmin_x, _, gmin_y, _ = get_global_bbox(self._rendered)
        self._viewer_3d.set_parts(pl.parts, gmin_x, gmin_y)
        self._status.showMessage(
            f"Parts: {len(pl.parts)} from {', '.join(pl.sources)}"
            + (f"  ·  {pl.alignment}" if pl.alignment else ""))
        return True

    def _clear_parts(self):
        self._placement_paths = []
        self._placement = None
        # fall back to the Gerber pads, if they name their parts
        if not self._load_parts([], quiet=True):
            self._inspector.set_parts(None)
            self._clear_selection()
            self._refresh_overlay()
            self._viewer_3d.set_parts([], 0.0, 0.0)

    def _on_parts_options(self):
        self._refresh_overlay()
        self._viewer_3d.set_parts_visible(self._inspector.parts_options()["show"])

    def _refresh_overlay(self):
        size = self._viewer_2d.image_size()
        if not self._rendered or size is None:
            return
        gmin_x, _, _, gmax_y = get_global_bbox(self._rendered)
        side = self._viewer_2d.side()
        self._viewer_2d.set_mapping(gmin_x, gmax_y, self._dpi / 25.4, size[0], side == "bottom")
        opts = self._inspector.parts_options()
        sel = self._selection or {}
        parts = self._placement.parts if (self._placement and opts["show"]) else []
        self._viewer_2d.set_parts(parts, side=side, labels=opts["labels"],
                                  other_side=opts["other"], selected=sel.get("part", ""))
        self._viewer_2d.set_highlight(sel.get("shapes", []))

    # ── Click to inspect ───────────────────────

    def _px_to_mm(self, px: float, py: float) -> Tuple[float, float]:
        size = self._viewer_2d.image_size()
        if self._viewer_2d.side() == "bottom":
            px = size[0] - px
        gmin_x, _, _, gmax_y = get_global_bbox(self._rendered)
        ppm = self._dpi / 25.4
        return gmin_x + px / ppm, gmax_y - py / ppm

    @staticmethod
    def _layer_label(info: LayerInfo) -> str:
        if info.layer_type in (LayerType.INNER_COPPER, LayerType.INNER_PLANE):
            return f"{info.layer_type.value} ({info.extension.lstrip('.').lower()})"
        return info.layer_type.value

    @staticmethod
    def _obj_shapes(obj) -> list:
        if obj.kind in ("track", "arc"):
            return [("stroke", obj.pts, max(obj.width, 0.05))]
        polys = obj.polygons()
        return [("polys", polys)] if polys else []

    def _on_2d_click(self, px: float, py: float):
        if not self._rendered or self._viewer_2d.image_size() is None:
            return
        x, y = self._px_to_mm(px, py)
        ppm = self._dpi / 25.4
        tol = max(0.01, 3.0 / (max(self._viewer_2d.zoom_level(), 1e-6) * ppm))
        side = self._viewer_2d.side()
        objects = self._objects()

        # objects on every visible layer, nearest the viewer first
        order = LAYER_ORDER_FROM_BOTTOM if side == "bottom" else LAYER_ORDER
        hits = []
        if objects is not None:
            infos = sorted((l for l in self._layers
                            if l.layer_type != LayerType.DRILL
                            and self._visible.get(l.filename, True)
                            and self._opacity.get(l.filename, 1.0) > 0.0),
                           key=lambda l: -order.get(l.layer_type, 0))
            for info in infos:
                lo = objects.layers.get(info.filename)
                o = lo.hit(x, y, tol) if lo is not None else None
                if o is not None:
                    hits.append((info, o))

        hole = None
        for h in self._drill_holes:
            d = ((h.x_mm - x) ** 2 + (h.y_mm - y) ** 2) ** 0.5
            if d <= h.diameter_mm / 2 + tol and (hole is None or d < hole[1]):
                hole = (h, d)
        hole = hole[0] if hole else None

        part = None
        opts = self._inspector.parts_options()
        if self._placement and opts["show"]:
            cands = [p for p in self._placement.parts if p.contains(x, y)
                     and (p.side == side or opts["other"])]
            if cands:
                part = min(cands, key=lambda p: (p.side != side, p.w * p.h))

        primary = next(((i, o) for i, o in hits if i.layer_type in COPPER_TYPES), None)
        # a part body wins over the copper pour under it
        if primary and part and primary[1].kind == "region" and not primary[1].ref:
            primary = None
        if primary is None and not part:
            primary = hits[0] if hits else None
        if primary and primary[1].ref and self._placement:
            part = self._placement.by_ref().get(primary[1].ref, part)

        if primary is None and hole is None and part is None:
            self._clear_selection()
            return
        self._selection = self._describe(primary, hits, hole, part, objects)
        self._inspector.set_selection(self._selection)
        self._refresh_overlay()

    def _describe(self, primary, hits, hole, part, objects) -> dict:
        sections, shapes = [], []
        title, subtitle = "", ""
        if primary is not None:
            info, obj = primary
            kind = object_kind(obj, info.layer_type)
            title = kind + (f"  {obj.ref}·{obj.pin}" if obj.ref and obj.pin else
                            (f"  {obj.ref}" if obj.ref else ""))
            subtitle = f"{self._layer_label(info)}  ·  {info.filename}"
            sections.append(("", object_rows(obj)))
            shapes += self._obj_shapes(obj)
        others = [(self._layer_label(i), self._short(i, o)) for i, o in hits
                  if primary is None or o is not primary[1]]
        if others:
            sections.append(("Also here", others))
        if hole is not None:
            kind = "Plated hole" if hole.plated else "Non-plated hole"
            rows = [("Drill", f"Ø{hole.diameter_mm:.3f} mm  ({kind.lower()})"),
                    ("Centre", f"X {hole.x_mm:.3f}  Y {hole.y_mm:.3f}")]
            if hole.layer_from and hole.layer_to:
                rows.append(("Span", f"{hole.layer_from} → {hole.layer_to}"))
            sections.append(("Hole", rows))
            if primary is None:
                title, subtitle = f"{kind} Ø{hole.diameter_mm:.2f}", "Drill"
            import math
            r = hole.diameter_mm / 2
            shapes.append(("polys", [[(hole.x_mm + r * math.cos(a * math.pi / 16),
                                       hole.y_mm + r * math.sin(a * math.pi / 16))
                                      for a in range(32)]]))
        part_ref = ""
        if part is not None:
            part_ref = part.ref
            sections.append(("Part " + part.ref, self._part_rows(part, objects)))
            if primary is None and hole is None:
                title = part.ref + (f"  {part.value}" if part.value else "")
                subtitle = f"Part on the {part.side} side"
        x0 = y0 = float("inf")
        x1 = y1 = float("-inf")
        for sh in shapes:
            pts = [q for poly in sh[1] for q in poly] if sh[0] == "polys" else sh[1]
            for px, py in pts:
                x0, y0, x1, y1 = min(x0, px), min(y0, py), max(x1, px), max(y1, py)
        if part is not None and not shapes:
            for px, py in part.polygon():
                x0, y0, x1, y1 = min(x0, px), min(y0, py), max(x1, px), max(y1, py)
        return {"title": title, "subtitle": subtitle, "sections": sections,
                "shapes": shapes, "part": part_ref,
                "bbox": (x0, y0, x1, y1) if x0 < x1 or y0 < y1 else None}

    @staticmethod
    def _short(info: LayerInfo, obj) -> str:
        kind = object_kind(obj, info.layer_type)
        if obj.kind == "flash" and obj.ap is not None:
            extra = f"{obj.ap.w:.2f}×{obj.ap.h:.2f}" if obj.ap.kind != "C" else f"Ø{obj.ap.w:.2f}"
        elif obj.kind in ("track", "arc"):
            extra = f"w {obj.width:.2f}"
        else:
            extra = ""
        return "  ".join(t for t in (kind, extra, obj.net) if t)

    @staticmethod
    def _part_rows(part, objects) -> list:
        rows = []
        if part.value:
            rows.append(("Value", part.value))
        if part.package:
            rows.append(("Package", part.package))
        rows.append(("Side", part.side.capitalize()))
        rows.append(("Rotation", f"{part.rot:g}°"))
        rows.append(("Position", f"X {part.x:.3f}  Y {part.y:.3f}"))
        pins = (objects.pins.get(part.ref) if objects is not None else None) or {}
        if pins:
            def key(p):
                import re
                m = re.match(r"([A-Za-z]*)(\d*)", p)
                return (m.group(1), int(m.group(2)) if m.group(2) else 0, p)
            names = sorted(pins, key=key)
            lines = [f"{p:>3}  {pins[p][0] or '—'}" for p in names[:24]]
            if len(names) > 24:
                lines.append(f"… and {len(names) - 24} more")
            rows.append((f"Pins ({len(names)})", "\n".join(lines)))
        return rows

    def _select_part(self, ref: str):
        if not self._placement:
            return
        part = self._placement.by_ref().get(ref)
        if part is None:
            low = ref.lower()
            part = next((p for p in self._placement.parts if p.ref.lower() == low), None)
        if part is None:
            self._status.showMessage(f"No part called {ref}")
            return
        self._tabs.setCurrentIndex(0)
        if self._viewer_2d.side() != part.side:
            self._viewer_2d.set_side(part.side)
        objects = self._objects()
        shapes = []
        own_side = LayerType.BOT_COPPER if part.side == "bottom" else LayerType.TOP_COPPER
        for info, o in (objects.pads.get(part.ref, []) if objects is not None else []):
            if info.layer_type == own_side:
                shapes += self._obj_shapes(o)
        sel = self._describe(None, [], None, part, objects)
        sel["shapes"] = shapes
        x0 = min(px for px, _ in part.polygon())
        x1 = max(px for px, _ in part.polygon())
        y0 = min(py for _, py in part.polygon())
        y1 = max(py for _, py in part.polygon())
        sel["bbox"] = (x0, y0, x1, y1)
        self._selection = sel
        self._inspector.set_selection(sel)
        self._refresh_overlay()
        self._zoom_selection()

    def _zoom_selection(self):
        sel = self._selection
        if sel and sel.get("bbox"):
            self._viewer_2d.zoom_to_mm(*sel["bbox"])

    def _clear_selection(self):
        had = self._selection is not None
        self._selection = None
        self._inspector.set_selection(None)
        if had:
            self._refresh_overlay()

    def _on_escape(self):
        if self._tabs.currentIndex() == 2:
            self._viewer_cu.clear_selection()
        else:
            self._clear_selection()

    # ── Cleanup ────────────────────────────────

    def _cancel_all(self):
        for worker, thread in [
            (self._r_worker, self._r_thread),
            (self._3d_worker, self._3d_thread),
        ]:
            if worker:
                worker.cancel()
            if thread and thread.isRunning():
                thread.quit()
                thread.wait()
        # The copper analysis can sit in one long rasterisation call; don't
        # block the UI on it — let it finish in the background and drop the
        # result (its signals are ignored as stale).
        if self._cu_worker:
            self._cu_worker.cancel()
        if self._cu_thread and self._cu_thread.isRunning():
            pair = (self._cu_worker, self._cu_thread)
            self._orphans.append(pair)
            self._cu_thread.quit()
            self._cu_thread.finished.connect(
                lambda p=pair: self._orphans.remove(p) if p in self._orphans else None)
        self._r_worker = self._r_thread = None
        self._3d_worker = self._3d_thread = None
        self._cu_worker = self._cu_thread = None

    def _close_project(self):
        self._cancel_all()
        self._clear_state()
        cleanup_extraction(self._extract_dir)
        self._extract_dir = None
        self.setWindowTitle("Gerber PCB Viewer")
        self._status.showMessage("Drop a ZIP / RAR / 7z of Gerber files to open a board.")

    def _clear_state(self):
        self._layers.clear()
        self._rendered.clear()
        self._visible.clear()
        self._layer_colors.clear()
        self._drill_holes.clear()
        self._board_size_mm = None
        self._bbox_origin = (0.0, 0.0)
        self._3d_dirty = False
        self._shape = None
        self._project_path = None
        self._opacity.clear()
        self._opacity_dirty.clear()
        if self._obj_future is not None:
            self._obj_future.cancel()
        self._obj_future = None
        self._placement_paths = []
        self._placement = None
        self._selection = None
        self._inspector.set_parts(None)
        self._inspector.set_parts_enabled(False)
        self._inspector.set_selection(None)
        self._inspector.set_project(None)
        self._inspector.set_board_info(None)
        self._inspector.set_cursor_mm(None)
        self._inspector.set_conn_result(None)
        self._net_list.set_result(None)
        self._cu_dirty = False
        self._layer_count.setText("")
        for row in self._layer_rows:
            self._layer_layout.removeWidget(row)
            row.deleteLater()
        self._layer_rows.clear()
        while self._layer_layout.count():
            self._layer_layout.takeAt(0)
        self._layer_layout.addStretch()
        self._viewer_2d.clear()
        self._viewer_3d.clear()
        self._viewer_cu.clear()
        self._progress.hide()

    def closeEvent(self, event):
        self._cancel_all()
        for _, thread in list(self._orphans):
            thread.wait(15000)   # don't destroy a running QThread on exit
        cleanup_extraction(self._extract_dir)
        self._extract_dir = None
        self._pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)
