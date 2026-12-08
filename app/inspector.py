"""Right-hand inspector: project, board info, view controls, render settings."""

import os
from typing import Dict, Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QSlider, QSpinBox, QCheckBox, QButtonGroup, QStackedWidget, QScrollArea,
    QSizePolicy, QFrame,
)
from PyQt6.QtCore import Qt, pyqtSignal

from .view_2d import Viewer2D
from .view_3d import Viewer3D, SPREAD_MAX_MM


# ── small building blocks ───────────────────────────────────────────────────

class Section(QWidget):
    """Titled block with a hairline under it."""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("section")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(10)
        head = QLabel(title.upper())
        head.setObjectName("sectionTitle")
        outer.addWidget(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        outer.addLayout(self.body)


class Segmented(QFrame):
    """Mutually exclusive button strip (like a macOS/Figma segmented control)."""
    changed = pyqtSignal(str)

    def __init__(self, options, current: str, parent=None):
        super().__init__(parent)
        self.setObjectName("segmented")
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: Dict[str, QPushButton] = {}
        for key, label, tip in options:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _, k=key: self.changed.emit(k))
            self._group.addButton(b)
            row.addWidget(b)
            self._buttons[key] = b
        self.set_current(current)

    def set_current(self, key: str):
        if key in self._buttons:
            self._buttons[key].setChecked(True)


def _label(text: str, name: str = "fieldLabel") -> QLabel:
    l = QLabel(text)
    l.setObjectName(name)
    return l


def _field_row(label: str, widget: QWidget) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(8)
    lbl = _label(label)
    lbl.setFixedWidth(70)
    row.addWidget(lbl)
    row.addWidget(widget, 1)
    return row


# ── inspector ───────────────────────────────────────────────────────────────

class Inspector(QWidget):
    open_requested     = pyqtSignal()
    close_requested    = pyqtSignal()
    rerender_requested = pyqtSignal(int)        # dpi

    def __init__(self, viewer_2d: Viewer2D, viewer_3d: Viewer3D, dpi: int, parent=None):
        super().__init__(parent)
        self._v2d = viewer_2d
        self._v3d = viewer_3d
        self.setObjectName("sidePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QWidget()
        header.setObjectName("panelHeader")
        header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 10, 14, 10)
        t = QLabel("INSPECTOR")
        t.setObjectName("panelTitle")
        hl.addWidget(t)
        hl.addStretch()
        outer.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        self._col = QVBoxLayout(content)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        self._build_project()
        self._build_board()
        self._build_view()
        self._build_render(dpi)
        self._build_help()
        self._col.addStretch()

        # keep controls in sync with the viewers
        viewer_2d.zoom_changed.connect(self._on_zoom)
        viewer_3d.mode_changed.connect(self._on_mode)
        viewer_3d.rotation_reset.connect(self._zero_rotation)

        self.set_project(None)
        self.set_board_info(None)
        self.set_view_tab(0)

    # ── project ─────────────────────────────
    def _build_project(self):
        s = Section("Project")
        self._proj_name = _label("No project open", "projectName")
        self._proj_name.setWordWrap(True)
        self._proj_path = _label("", "projectPath")
        self._proj_path.setWordWrap(True)
        s.body.addWidget(self._proj_name)
        s.body.addWidget(self._proj_path)

        row = QHBoxLayout()
        row.setSpacing(6)
        b_open = QPushButton("Open…")
        b_open.setObjectName("primary")
        b_open.setToolTip("Open a ZIP / RAR / 7z archive of Gerber files (Ctrl+O)")
        b_open.clicked.connect(self.open_requested)
        self._b_close = QPushButton("Close")
        self._b_close.setObjectName("danger")
        self._b_close.setToolTip("Close the current project (Ctrl+W)")
        self._b_close.clicked.connect(self.close_requested)
        row.addWidget(b_open, 1)
        row.addWidget(self._b_close, 1)
        s.body.addLayout(row)
        self._col.addWidget(s)

    def set_project(self, path: Optional[str]):
        if path:
            self._proj_name.setText(os.path.basename(path))
            self._proj_path.setText(os.path.dirname(path))
            self._proj_path.setToolTip(path)
            self._proj_path.show()
        else:
            self._proj_name.setText("No project open")
            self._proj_path.setText("Drop an archive anywhere in the window")
            self._proj_path.setToolTip("")
        self._b_close.setEnabled(bool(path))

    # ── board info ──────────────────────────
    _INFO_ROWS = [
        ("size",    "Size"),
        ("area",    "Area"),
        ("outline", "Outline"),
        ("copper",  "Copper"),
        ("files",   "Gerbers"),
        ("holes",   "Holes"),
        ("plating", "Plated"),
        ("drill",   "Drill range"),
    ]

    def _build_board(self):
        s = Section("Board")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        self._info: Dict[str, QLabel] = {}
        for i, (key, title) in enumerate(self._INFO_ROWS):
            k = _label(title)
            v = _label("—", "monoValue")
            v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(k, i, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v, i, 1)
            self._info[key] = v
        grid.setColumnStretch(1, 1)
        s.body.addLayout(grid)
        self._col.addWidget(s)

    def set_board_info(self, info: Optional[Dict[str, str]]):
        for key, lbl in self._info.items():
            val = (info or {}).get(key, "—")
            lbl.setText(val)
            if key == "outline" and info:
                lbl.setObjectName("badgeOk" if val.startswith("Detected") else "badgeWarn")
                lbl.style().unpolish(lbl)
                lbl.style().polish(lbl)

    # ── view controls (per tab) ─────────────
    def _build_view(self):
        s = Section("View")
        self._view_stack = QStackedWidget()
        self._view_stack.addWidget(self._build_view_2d())
        self._view_stack.addWidget(self._build_view_3d())
        s.body.addWidget(self._view_stack)
        self._col.addWidget(s)

    def _build_view_2d(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)

        side = Segmented([
            ("top", "Top", "Seen from the top: top-side layers uppermost"),
            ("bottom", "Bottom", "Seen from below (mirrored): bottom-side layers uppermost"),
        ], self._v2d.side())
        side.changed.connect(self._v2d.set_side)
        self._v2d.side_changed.connect(side.set_current)
        col.addLayout(_field_row("Side", side))

        zoom = QWidget()
        zr = QHBoxLayout(zoom)
        zr.setContentsMargins(0, 0, 0, 0)
        zr.setSpacing(4)
        b_out = QPushButton("−")
        b_out.setObjectName("icon")
        b_out.setToolTip("Zoom out")
        b_out.clicked.connect(self._v2d.zoom_out)
        self._zoom_lbl = _label("100%", "monoValue")
        self._zoom_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        b_in = QPushButton("+")
        b_in.setObjectName("icon")
        b_in.setToolTip("Zoom in")
        b_in.clicked.connect(self._v2d.zoom_in)
        b_fit = QPushButton("Fit")
        b_fit.setToolTip("Fit the board to the view (F)")
        b_fit.clicked.connect(self._v2d.fit)
        zr.addWidget(b_out)
        zr.addWidget(self._zoom_lbl, 1)
        zr.addWidget(b_in)
        zr.addWidget(b_fit)
        col.addLayout(_field_row("Zoom", zoom))

        self._cursor_lbl = _label("—", "monoValue")
        col.addLayout(_field_row("Cursor", self._cursor_lbl))
        return w

    def _build_view_3d(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)

        self._mode_seg = Segmented([
            ("board", "Board", "Assembled board with realistic finish"),
            ("exploded", "Exploded", "One plane per layer, separated by Spread"),
        ], self._v3d.mode())
        self._mode_seg.changed.connect(self._v3d.set_mode)
        col.addLayout(_field_row("Mode", self._mode_seg))

        # Spread (tenths of a millimetre)
        sp = QWidget()
        sr = QHBoxLayout(sp)
        sr.setContentsMargins(0, 0, 0, 0)
        sr.setSpacing(8)
        self._spread = QSlider(Qt.Orientation.Horizontal)
        self._spread.setRange(1, int(SPREAD_MAX_MM * 10))
        self._spread.setPageStep(5)
        self._spread.setValue(int(round(self._v3d.spread() * 10)))
        self._spread_lbl = _label(f"{self._v3d.spread():.1f} mm", "monoValue")
        self._spread_lbl.setFixedWidth(48)
        self._spread_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._spread.valueChanged.connect(self._on_spread)
        sr.addWidget(self._spread, 1)
        sr.addWidget(self._spread_lbl)
        self._spread_row = _field_row("Spread", sp)
        col.addLayout(self._spread_row)

        # Camera presets
        cams = QWidget()
        cg = QGridLayout(cams)
        cg.setContentsMargins(0, 0, 0, 0)
        cg.setSpacing(4)
        for i, (key, label, tip) in enumerate([
            ("top", "Top", "Look straight down at the top side"),
            ("bottom", "Bottom", "Look straight up at the bottom side"),
            ("iso", "Iso", "Isometric view"),
            ("side", "Side", "Side view"),
        ]):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(lambda _, k=key: self._v3d.set_camera(k))
            cg.addWidget(b, i // 2, i % 2)
        col.addLayout(_field_row("Camera", cams))

        # Rotation
        self._rot: Dict[str, tuple] = {}
        for axis, name, tip in (("x", "Tilt", "Elevation — tilt up / down"),
                                ("y", "Turn", "Azimuth — rotate left / right"),
                                ("z", "Roll", "Roll around the view axis")):
            rw = QWidget()
            rr = QHBoxLayout(rw)
            rr.setContentsMargins(0, 0, 0, 0)
            rr.setSpacing(8)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setObjectName("centered")
            sl.setRange(-180, 180)
            sl.setToolTip(tip)
            val = _label("0°", "monoValue")
            val.setFixedWidth(48)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            sl.valueChanged.connect(lambda v, a=axis, l=val: self._on_rotate(a, v, l))
            rr.addWidget(sl, 1)
            rr.addWidget(val)
            col.addLayout(_field_row(name, rw))
            self._rot[axis] = (sl, val)

        b_reset = QPushButton("Reset view")
        b_reset.setToolTip("Isometric view, rotations back to 0 (R)")
        b_reset.clicked.connect(self._v3d.reset_view)
        col.addLayout(_field_row("", b_reset))

        self._vias = QCheckBox("Show vias and drill barrels")
        self._vias.setChecked(self._v3d.vias_visible())
        self._vias.toggled.connect(self._v3d.set_vias_visible)
        col.addWidget(self._vias)

        self._on_mode(self._v3d.mode())
        return w

    def set_view_tab(self, index: int):
        self._view_stack.setCurrentIndex(index)
        self._help_stack.setCurrentIndex(index)
        # shrink the stack to the visible page
        for i in range(self._view_stack.count()):
            self._view_stack.widget(i).setSizePolicy(
                QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored)
        self._view_stack.adjustSize()

    def set_cursor_mm(self, xy: Optional[tuple]):
        self._cursor_lbl.setText("—" if xy is None else f"X {xy[0]:8.3f}   Y {xy[1]:8.3f} mm")

    # slots
    def _on_zoom(self, z: float):
        self._zoom_lbl.setText(f"{z * 100:.0f}%")

    def _on_mode(self, mode: str):
        self._mode_seg.set_current(mode)
        on = mode == "exploded"
        self._spread.setEnabled(on)
        self._spread_lbl.setEnabled(on)

    def _on_spread(self, v: int):
        self._spread_lbl.setText(f"{v / 10:.1f} mm")
        self._v3d.set_spread(v / 10)

    def _on_rotate(self, axis: str, v: int, lbl: QLabel):
        lbl.setText(f"{v}°")
        self._v3d.set_rotation(axis, v)

    def _zero_rotation(self):
        for sl, val in self._rot.values():
            sl.blockSignals(True)
            sl.setValue(0)
            sl.blockSignals(False)
            val.setText("0°")

    # ── render ──────────────────────────────
    def _build_render(self, dpi: int):
        s = Section("Render")
        self._dpi = QSpinBox()
        self._dpi.setRange(72, 1200)
        self._dpi.setSingleStep(50)
        self._dpi.setValue(dpi)
        self._dpi.setSuffix(" dpi")
        s.body.addLayout(_field_row("Resolution", self._dpi))

        presets = QWidget()
        pr = QHBoxLayout(presets)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.setSpacing(4)
        for v in (300, 600, 1200):
            b = QPushButton(str(v))
            b.setObjectName("small")
            b.setToolTip(f"Set {v} dpi")
            b.clicked.connect(lambda _, x=v: self._dpi.setValue(x))
            pr.addWidget(b)
        s.body.addLayout(_field_row("", presets))

        b = QPushButton("Re-render")
        b.setToolTip("Rasterise every layer again at this resolution")
        b.clicked.connect(lambda: self.rerender_requested.emit(self._dpi.value()))
        s.body.addWidget(b)
        hint = _label("Higher resolution is sharper but slower and uses more memory.", "hint")
        hint.setWordWrap(True)
        s.body.addWidget(hint)
        self._col.addWidget(s)

    def dpi(self) -> int:
        return self._dpi.value()

    # ── navigation help ─────────────────────
    def _build_help(self):
        s = Section("Navigation")
        self._help_stack = QStackedWidget()
        for text in (
            "Drag  —  pan\nScroll  —  zoom at cursor\nF  —  fit to view",
            "Left-drag  —  rotate\nRight-drag / Shift-drag  —  pan\nScroll  —  zoom\nR  —  reset view",
        ):
            l = _label(text, "hint")
            l.setWordWrap(True)
            self._help_stack.addWidget(l)
        s.body.addWidget(self._help_stack)
        self._col.addWidget(s)
