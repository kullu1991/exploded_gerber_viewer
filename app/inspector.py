"""Right-hand inspector: project, board info, view controls, render settings."""

import os
from typing import Dict, Optional

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton,
    QSlider, QCheckBox, QButtonGroup, QStackedWidget, QScrollArea,
    QSizePolicy, QFrame, QListWidget, QListWidgetItem, QComboBox, QCompleter,
    QToolButton,
)
from PyQt6.QtCore import Qt, pyqtSignal, QEvent, QTimer, QPointF, QSize
from PyQt6.QtGui import QColor, QIcon, QPixmap

from . import theme

from .view_2d import Viewer2D
from .view_3d import Viewer3D, SPREAD_MAX_MM
from .view_copper import CopperView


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


def _draw_icon(kind: str, color: str, size: int = 18) -> QPixmap:
    """Small line icons drawn in code (crisp at any DPI scale)."""
    from PyQt6.QtGui import QPainter, QPen, QPainterPath
    scale = 3                                   # draw big, let Qt scale down
    pm = QPixmap(size * scale, size * scale)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    pen = QPen(QColor(color), 1.6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    if kind == "open":                          # open folder
        path = QPainterPath()
        path.moveTo(2.5, 14.5)
        path.lineTo(2.5, 4.5)
        path.lineTo(7.0, 4.5)
        path.lineTo(8.5, 6.0)
        path.lineTo(14.0, 6.0)
        path.lineTo(14.0, 8.0)
        p.drawPath(path)
        lid = QPainterPath()
        lid.moveTo(2.5, 14.5)
        lid.lineTo(5.0, 8.5)
        lid.lineTo(16.0, 8.5)
        lid.lineTo(13.5, 14.5)
        lid.closeSubpath()
        p.drawPath(lid)
    elif kind == "close":                       # ×
        p.drawLine(QPointF(5, 5), QPointF(13, 13))
        p.drawLine(QPointF(13, 5), QPointF(5, 13))
    elif kind == "import":                      # arrow into a tray
        p.drawLine(QPointF(9, 2.5), QPointF(9, 11))
        p.drawLine(QPointF(5.5, 7.5), QPointF(9, 11))
        p.drawLine(QPointF(12.5, 7.5), QPointF(9, 11))
        tray = QPainterPath()
        tray.moveTo(2.5, 11.5)
        tray.lineTo(2.5, 15.0)
        tray.lineTo(15.5, 15.0)
        tray.lineTo(15.5, 11.5)
        p.drawPath(tray)
    p.end()
    pm.setDevicePixelRatio(scale)
    return pm


def _icon_button(kind: str, tip: str, hover: Optional[str] = None) -> QToolButton:
    """Flat icon-only button: muted, brightens (or takes *hover* colour) on hover."""
    icon = QIcon()
    icon.addPixmap(_draw_icon(kind, theme.TEXT_MUTED), QIcon.Mode.Normal)
    icon.addPixmap(_draw_icon(kind, hover or theme.TEXT), QIcon.Mode.Active)
    icon.addPixmap(_draw_icon(kind, theme.TEXT_FAINT), QIcon.Mode.Disabled)
    b = QToolButton()
    b.setObjectName("flatIcon")
    b.setIcon(icon)
    b.setIconSize(QSize(18, 18))
    b.setAutoRaise(True)
    b.setToolTip(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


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


class ElidedLabel(QLabel):
    """Single-line label that shortens itself with "…" instead of forcing the
    panel wider (long file names / paths have no spaces to wrap at)."""

    def __init__(self, text: str = "", mode=Qt.TextElideMode.ElideMiddle, parent=None):
        super().__init__(parent)
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(10)
        self.setText(text)

    def setText(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full if self._full else "")
        self._refresh()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refresh()

    def _refresh(self):
        fm = self.fontMetrics()
        super().setText(fm.elidedText(self._full, self._mode, max(10, self.width())))

    def minimumSizeHint(self):
        sh = super().minimumSizeHint()
        sh.setWidth(10)
        return sh


def _elided(text: str, name: str, mode=Qt.TextElideMode.ElideMiddle) -> ElidedLabel:
    l = ElidedLabel(text, mode)
    l.setObjectName(name)
    return l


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
    xray_changed       = pyqtSignal(bool)
    parts_import_requested = pyqtSignal()
    parts_clear_requested  = pyqtSignal()
    parts_options_changed  = pyqtSignal()       # show / labels / other side
    part_find_requested    = pyqtSignal(str)    # reference designator
    selection_zoom_requested  = pyqtSignal()
    selection_clear_requested = pyqtSignal()

    def __init__(self, viewer_2d: Viewer2D, viewer_3d: Viewer3D, copper: CopperView,
                 dpi: int, parent=None):
        super().__init__(parent)
        self._v2d = viewer_2d
        self._v3d = viewer_3d
        self._vcu = copper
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
        self._scroll = scroll
        content = QWidget()
        self._content = content
        # Pin the content to the visible width (incl. when the vertical
        # scrollbar appears) so nothing is ever laid out past the right edge.
        scroll.viewport().installEventFilter(self)
        self._col = QVBoxLayout(content)
        self._col.setContentsMargins(0, 0, 0, 0)
        self._col.setSpacing(0)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)

        self._build_project()
        self._build_board()
        self._build_parts()
        self._build_view()
        self._build_render(dpi)
        self._build_help()
        self._col.addStretch()

        # keep controls in sync with the viewers
        viewer_2d.zoom_changed.connect(self._on_zoom)
        viewer_3d.mode_changed.connect(self._on_mode)
        viewer_3d.rotation_changed.connect(self._follow_rotation)
        copper.selection_changed.connect(self._on_net_selected)
        copper.cursor_moved.connect(self._on_cu_cursor)

        self.set_project(None)
        QTimer.singleShot(0, self._fit_width)
        self.set_board_info(None)
        self.set_conn_result(None)
        self.set_parts(None)
        self.set_selection(None)
        self.set_view_tab(0)

    # ── project ─────────────────────────────
    def _build_project(self):
        s = Section("Project")
        self._proj_name = _elided("No project open", "projectName")
        self._proj_path = _elided("", "projectPath", Qt.TextElideMode.ElideLeft)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self._proj_name)
        text.addWidget(self._proj_path)

        b_open = _icon_button("open", "Open a ZIP / RAR / 7z archive of Gerber files (Ctrl+O)")
        b_open.clicked.connect(self.open_requested)
        self._b_close = _icon_button("close", "Close the current project (Ctrl+W)",
                                     hover=theme.DANGER)
        self._b_close.clicked.connect(self.close_requested)

        row = QHBoxLayout()
        row.setSpacing(2)
        row.addLayout(text, 1)
        row.addWidget(b_open, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._b_close, 0, Qt.AlignmentFlag.AlignVCenter)
        s.body.addLayout(row)
        self._col.addWidget(s)

    def set_project(self, path: Optional[str]):
        if path:
            self._proj_name.setText(os.path.basename(path))
            self._proj_path.setText(os.path.dirname(path))
            self._proj_path.show()
        else:
            self._proj_name.setText("No project open")
            self._proj_path.setText("Drop an archive anywhere in the window")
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

    # ── parts (pick-and-place) ──────────────
    def _build_parts(self):
        s = Section("Parts")
        self._parts_name = _elided("No placement file", "projectName")
        self._parts_counts = _elided("Import a pick-and-place / centroid file", "projectPath",
                                     Qt.TextElideMode.ElideRight)
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self._parts_name)
        text.addWidget(self._parts_counts)
        self._b_parts_import = _icon_button(
            "import", "Import a pick-and-place / centroid / XY file (KiCad, Altium, "
                      "EasyEDA / JLCPCB, Eagle …). You can also drop it on the window.")
        self._b_parts_import.clicked.connect(self.parts_import_requested)
        self._b_parts_clear = _icon_button("close", "Remove the placement file", hover=theme.DANGER)
        self._b_parts_clear.clicked.connect(self.parts_clear_requested)
        row = QHBoxLayout()
        row.setSpacing(2)
        row.addLayout(text, 1)
        row.addWidget(self._b_parts_import, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self._b_parts_clear, 0, Qt.AlignmentFlag.AlignVCenter)
        s.body.addLayout(row)

        self._parts_show = QCheckBox("Show parts  (P)")
        self._parts_show.setChecked(True)
        self._parts_show.setToolTip("Part outlines in 2D, boxes in 3D")
        self._parts_labels = QCheckBox("Reference labels")
        self._parts_labels.setChecked(True)
        self._parts_other = QCheckBox("Other side too (dashed)")
        self._parts_other.setToolTip("Also outline the parts on the far side of the board")
        for cb in (self._parts_show, self._parts_labels, self._parts_other):
            cb.toggled.connect(lambda _v: self.parts_options_changed.emit())
            s.body.addWidget(cb)

        self._part_combo = QComboBox()
        self._part_combo.setEditable(True)
        self._part_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._part_combo.setMinimumContentsLength(6)
        self._part_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._part_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._part_combo.lineEdit().setPlaceholderText("Find part, e.g. R12…")
        self._part_combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._part_combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._part_combo.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._part_combo.textActivated.connect(
            lambda t: self.part_find_requested.emit(t.split("  ")[0].strip()))
        s.body.addLayout(_field_row("Find", self._part_combo))

        self._parts_hint = _label("", "hint")
        self._parts_hint.setWordWrap(True)
        s.body.addWidget(self._parts_hint)
        self._parts_section = s
        self._col.addWidget(s)

    def set_parts_enabled(self, on: bool):
        """Import is possible once a board is open."""
        self._b_parts_import.setEnabled(on)

    def set_parts(self, pl):
        """Show a placement.Placement (or None)."""
        has = pl is not None and bool(pl.parts)
        self._b_parts_clear.setEnabled(has and pl.sources != ["Gerber X2 pad attributes"])
        for w in (self._parts_show, self._parts_labels, self._parts_other, self._part_combo):
            w.setEnabled(has)
        self._part_combo.blockSignals(True)
        self._part_combo.clear()
        if not has:
            self._parts_name.setText("No placement file")
            self._parts_counts.setText("Import a pick-and-place / centroid file")
            self._parts_hint.setText("")
            self._part_combo.blockSignals(False)
            return
        self._parts_name.setText(", ".join(pl.sources))
        self._parts_counts.setText(f"{len(pl.parts)} parts  ·  {pl.count('top')} top  ·  "
                                   f"{pl.count('bottom')} bottom")
        self._part_combo.addItems([f"{p.ref}  {p.value}".rstrip() for p in pl.parts])
        self._part_combo.setCurrentIndex(-1)
        self._part_combo.blockSignals(False)
        hint = []
        if pl.alignment:
            hint.append("Aligned: " + pl.alignment + ".")
        if pl.sources == ["Gerber X2 pad attributes"]:
            hint.append("No placement file found; parts come from the pad attributes in "
                        "the Gerbers. Import one for values, packages and rotation.")
        hint += pl.warnings
        self._parts_hint.setText("  ".join(hint))

    def parts_options(self) -> Dict[str, bool]:
        return {"show": self._parts_show.isChecked(),
                "labels": self._parts_labels.isChecked(),
                "other": self._parts_other.isChecked()}

    def toggle_parts(self):
        if self._parts_show.isEnabled():
            self._parts_show.toggle()

    # ── view controls (per tab) ─────────────
    def _build_view(self):
        s = Section("View")
        self._view_stack = QStackedWidget()
        self._view_stack.addWidget(self._build_view_2d())
        self._view_stack.addWidget(self._build_view_3d())
        self._view_stack.addWidget(self._build_view_copper())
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

        self._cursor_lbl = _elided("—", "monoValue", Qt.TextElideMode.ElideRight)
        col.addLayout(_field_row("Cursor", self._cursor_lbl))

        self._look = Segmented([
            ("normal", "Normal", "Layers stacked as on the board"),
            ("xray", "X-ray", "See through every layer: layers blend, overlaps mix colours, "
                              "holes show as rings (X)"),
        ], "normal")
        self._look.changed.connect(lambda k: self.xray_changed.emit(k == "xray"))
        col.addLayout(_field_row("Look", self._look))

        # selection card (click on the board)
        card = QFrame()
        card.setObjectName("segmented")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 8, 10, 10)
        cl.setSpacing(6)
        self._sel_title = _elided("Nothing selected", "netName", Qt.TextElideMode.ElideRight)
        self._sel_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._sel_sub = _elided("Click a pad, track, part or hole on the board", "hint",
                                Qt.TextElideMode.ElideRight)
        cl.addWidget(self._sel_title)
        cl.addWidget(self._sel_sub)
        self._sel_grid = QGridLayout()
        self._sel_grid.setHorizontalSpacing(10)
        self._sel_grid.setVerticalSpacing(4)
        self._sel_grid.setColumnStretch(1, 1)
        cl.addLayout(self._sel_grid)
        br = QHBoxLayout()
        br.setSpacing(6)
        self._b_sel_zoom = QPushButton("Zoom to")
        self._b_sel_zoom.clicked.connect(self.selection_zoom_requested)
        b_clear = QPushButton("Clear")
        b_clear.setToolTip("Clear the selection (Esc)")
        b_clear.clicked.connect(self.selection_clear_requested)
        br.addWidget(self._b_sel_zoom, 1)
        br.addWidget(b_clear, 1)
        cl.addLayout(br)
        col.addWidget(card)
        col.addStretch(1)
        return w

    def set_xray(self, on: bool):
        self._look.set_current("xray" if on else "normal")

    def set_selection(self, sel: Optional[dict]):
        """sel: {"title", "subtitle", "sections": [(heading, [(label, value)])]}"""
        while self._sel_grid.count():
            it = self._sel_grid.takeAt(0)
            wdg = it.widget()
            if wdg is not None:
                wdg.hide()                     # gone now, not at the next event loop
                wdg.setParent(None)
                wdg.deleteLater()
        self._b_sel_zoom.setEnabled(sel is not None)
        if sel is None:
            self._sel_title.setText("Nothing selected")
            self._sel_sub.setText("Click a pad, track, part or hole on the board")
            return
        self._sel_title.setText(sel.get("title", ""))
        self._sel_sub.setText(sel.get("subtitle", ""))
        r = 0
        for heading, rows in sel.get("sections", []):
            if heading:
                h = _label(heading.upper(), "sectionTitle")
                self._sel_grid.addWidget(h, r, 0, 1, 2)
                r += 1
            for k, v in rows:
                kl = _label(k)
                kl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
                vl = _label(v, "monoValue")
                vl.setWordWrap(True)
                vl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                vl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                self._sel_grid.addWidget(kl, r, 0, Qt.AlignmentFlag.AlignTop)
                self._sel_grid.addWidget(vl, r, 1)
                r += 1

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
            ("top", "Top", "Look straight down at the top side — 0°, 0°, 0°"),
            ("bottom", "Bottom", "Look straight up at the bottom side — tilt 180°, turn 180°"),
            ("iso", "Iso", "Isometric from the south-east, north up — tilt 55°, turn 45°"),
            ("side", "Side", "Edge-on from the south — tilt 90°"),
        ]):
            b = QPushButton(label)
            b.setToolTip(tip)
            b.clicked.connect(lambda _, k=key: self._v3d.set_camera(k))
            cg.addWidget(b, i // 2, i % 2)
        col.addLayout(_field_row("Camera", cams))

        # Rotation
        self._rot: Dict[str, tuple] = {}
        for axis, name, tip in (("x", "Tilt", "Swing down from straight above — 0° top view, 90° edge-on from the south, 180° from below"),
                                ("y", "Turn", "Around the board's normal, counter-clockwise seen from above — 45° = from the south-east"),
                                ("z", "Roll", "Around the line of sight")):
            rw = QWidget()
            rr = QHBoxLayout(rw)
            rr.setContentsMargins(0, 0, 0, 0)
            rr.setSpacing(8)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setObjectName("centered")   # fills from 0° in the middle
            sl.setRange(-179, 179)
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
        b_reset.setToolTip("Isometric view from the south-east: tilt 55°, turn 45°, roll 0° (R)")
        b_reset.clicked.connect(self._v3d.reset_view)
        col.addLayout(_field_row("", b_reset))

        self._vias = QCheckBox("Show vias and drill barrels")
        self._vias.setChecked(self._v3d.vias_visible())
        self._vias.toggled.connect(self._v3d.set_vias_visible)
        col.addWidget(self._vias)

        self._on_mode(self._v3d.mode())
        return w

    # ── copper nets page ────────────────────
    def _build_view_copper(self) -> QWidget:
        w = QWidget()
        col = QVBoxLayout(w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)

        zoom = QWidget()
        zr = QHBoxLayout(zoom)
        zr.setContentsMargins(0, 0, 0, 0)
        zr.setSpacing(4)
        for text, tip, slot, name in (("−", "Zoom out", self._vcu.zoom_out, "icon"),
                                      ("+", "Zoom in", self._vcu.zoom_in, "icon"),
                                      ("Fit", "Fit all panels (F)", self._vcu.fit, "")):
            b = QPushButton(text)
            if name:
                b.setObjectName(name)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            zr.addWidget(b)
        zr.addStretch()
        col.addLayout(_field_row("Zoom", zoom))

        self._mirror = QCheckBox("Mirror bottom layer (seen from below)")
        self._mirror.toggled.connect(self._vcu.set_mirror_bottom)
        col.addWidget(self._mirror)

        self._cu_cursor = _elided("—", "monoValue", Qt.TextElideMode.ElideRight)
        col.addLayout(_field_row("Cursor", self._cu_cursor))

        # find a net
        self._net_combo = QComboBox()
        self._net_combo.setEditable(True)
        # don't grow to the longest net name (would widen the whole panel)
        self._net_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._net_combo.setMinimumContentsLength(6)
        self._net_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._net_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._net_combo.lineEdit().setPlaceholderText("Find net…")
        self._net_combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self._net_combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._net_combo.textActivated.connect(self._on_find_net)
        col.addLayout(_field_row("Net", self._net_combo))

        # selected net card
        card = QFrame()
        card.setObjectName("segmented")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 8, 10, 10)
        cl.setSpacing(6)
        self._net_name = _elided("Nothing selected", "netName", Qt.TextElideMode.ElideRight)
        self._net_name.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._net_status = _label("Click copper in any panel", "hint")
        self._net_status.setWordWrap(True)
        cl.addWidget(self._net_name)
        cl.addWidget(self._net_status)
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(4)
        self._net_fields = {}
        for i, (k, t) in enumerate((("layers", "Layers"), ("holes", "Holes"), ("islands", "Pieces"))):
            g.addWidget(_label(t), i, 0)
            v = _label("—", "monoValue")
            v.setWordWrap(True)
            g.addWidget(v, i, 1)
            self._net_fields[k] = v
        g.setColumnStretch(1, 1)
        cl.addLayout(g)
        br = QHBoxLayout()
        br.setSpacing(6)
        self._b_zoom_net = QPushButton("Zoom to net")
        self._b_zoom_net.clicked.connect(self._zoom_selected)
        b_clear = QPushButton("Clear")
        b_clear.setToolTip("Clear the highlight (Esc)")
        b_clear.clicked.connect(self._vcu.clear_selection)
        br.addWidget(self._b_zoom_net, 1)
        br.addWidget(b_clear, 1)
        cl.addLayout(br)
        col.addWidget(card)

        # connectivity check
        head = _label("CONNECTIVITY CHECK", "sectionTitle")
        col.addSpacing(4)
        col.addWidget(head)
        self._check_summary = _label("—", "statusInfo")
        self._check_summary.setWordWrap(True)
        col.addWidget(self._check_summary)
        self._issues = QListWidget()
        self._issues.setMinimumHeight(140)
        self._issues.itemClicked.connect(self._on_issue)
        col.addWidget(self._issues)
        self._check_hint = _label("", "hint")
        self._check_hint.setWordWrap(True)
        col.addWidget(self._check_hint)
        self._selected_cid = None
        return w

    def set_conn_result(self, res):
        self._conn = res
        self._net_combo.blockSignals(True)
        self._net_combo.clear()
        self._issues.clear()
        if res is None:
            self._check_summary.setText("Open the Copper Nets tab to run the check.")
            self._set_status_style(self._check_summary, "statusInfo")
            self._check_hint.setText("")
            self._net_combo.blockSignals(False)
            self._on_net_selected(None)
            return
        self._net_combo.addItems(sorted(res.net_components))
        self._net_combo.setCurrentIndex(-1)
        self._net_combo.blockSignals(False)

        for cid in res.shorts:
            nets = res.components[cid].nets
            it = QListWidgetItem(f"SHORT   {'  ↔  '.join(nets)}")
            it.setData(Qt.ItemDataRole.UserRole, ("short", cid))
            it.setToolTip("Copper connects these nets together")
            it.setForeground(Qt.GlobalColor.red)
            self._issues.addItem(it)
        for net in res.opens:
            n = len(res.net_components[net])
            it = QListWidgetItem(f"OPEN    {net}   ({n} pieces)")
            it.setData(Qt.ItemDataRole.UserRole, ("open", net))
            it.setToolTip("This net is split into separate, unconnected pieces")
            self._issues.addItem(it)

        ns, no = len(res.shorts), len(res.opens)
        if not res.has_net_names:
            self._check_summary.setText(
                f"{len(res.components)} connected pieces traced · no net names in these "
                "Gerbers, so shorts / opens can't be named")
            self._set_status_style(self._check_summary, "statusInfo")
        elif ns == 0 and no == 0:
            self._check_summary.setText(
                f"✓  No shorts or opens  ·  {len(res.net_components)} nets checked")
            self._set_status_style(self._check_summary, "statusOk")
        else:
            parts = []
            if ns:
                parts.append(f"{ns} short{'s' if ns != 1 else ''}")
            if no:
                parts.append(f"{no} open{'s' if no != 1 else ''}")
            self._check_summary.setText("✗  " + "  ·  ".join(parts))
            self._set_status_style(self._check_summary, "statusShort" if ns else "statusOpen")
        self._issues.setVisible(self._issues.count() > 0)
        self._check_hint.setText(
            f"Traced from the copper artwork on a {res.pixel_mm * 1000:.0f} µm grid; "
            f"gaps under ~{2 * res.pixel_mm:.2f} mm may read as connected.")

    @staticmethod
    def _set_status_style(lbl: QLabel, name: str):
        lbl.setObjectName(name)
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)

    def _on_find_net(self, text: str):
        if self._conn and text in self._conn.net_components:
            self._vcu.select_net(text)
            self._zoom_selected()

    def _on_issue(self, item: QListWidgetItem):
        kind, key = item.data(Qt.ItemDataRole.UserRole)
        if kind == "short":
            self._vcu.select_component(key)
        else:
            self._vcu.select_net(key)
        self._zoom_selected()

    def _zoom_selected(self):
        if self._selected_cid is not None:
            self._vcu.zoom_to_component(self._selected_cid)

    def _on_cu_cursor(self, xy):
        self._cu_cursor.setText("—" if xy is None else f"X {xy[0]:8.3f}   Y {xy[1]:8.3f} mm")

    def _on_net_selected(self, info):
        self._selected_cid = None if info is None else info["component"]
        self._b_zoom_net.setEnabled(info is not None)
        if info is None:
            self._net_name.setText("Nothing selected")
            self._net_status.setText("Click copper in any panel")
            self._set_status_style(self._net_status, "hint")
            for v in self._net_fields.values():
                v.setText("—")
            return
        nets = info["nets"]
        self._net_name.setText("  ↔  ".join(nets) if nets else "(unnamed copper)")
        st = info["status"]
        text, style = {
            "ok":      ("✓  Connected — one piece", "statusOk"),
            "short":   (f"✗  SHORT — this copper joins {len(nets)} nets", "statusShort"),
            "open":    (f"✗  OPEN — net split into {info['islands']} pieces "
                        "(orange = not connected)", "statusOpen"),
            "unnamed": ("Copper without a net name", "statusInfo"),
        }[st]
        self._net_status.setText(text)
        self._set_status_style(self._net_status, style)
        self._net_fields["layers"].setText(", ".join(info["layers"]))
        self._net_fields["holes"].setText(str(info["holes"]))
        self._net_fields["islands"].setText(str(info["islands"]))

    def eventFilter(self, obj, ev):
        if obj is self._scroll.viewport() and ev.type() == QEvent.Type.Resize:
            self._content.setFixedWidth(self._scroll.viewport().width())
        return super().eventFilter(obj, ev)

    def _fit_width(self):
        """Never let the panel get narrower than its widest row needs."""
        need = self._col.minimumSize().width()
        sb = self._scroll.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(max(280, need + sb + 4))

    def set_view_tab(self, index: int):
        self._view_stack.setCurrentIndex(index)
        self._help_stack.setCurrentIndex(index)
        # shrink the stack to the visible page
        for i in range(self._view_stack.count()):
            self._view_stack.widget(i).setSizePolicy(
                QSizePolicy.Policy.Preferred,
                QSizePolicy.Policy.Preferred if i == index else QSizePolicy.Policy.Ignored)
        self._view_stack.adjustSize()
        self._fit_width()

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

    def _follow_rotation(self, tilt: float, turn: float, roll: float):
        """Camera turned with the mouse: move the sliders to match. The label
        shows the real angle even when it is outside the slider's ±179° range."""
        for axis, v in (("x", tilt), ("y", turn), ("z", roll)):
            sl, val = self._rot[axis]
            sl.blockSignals(True)
            sl.setValue(int(round(max(sl.minimum(), min(sl.maximum(), v)))))
            sl.blockSignals(False)
            val.setText(f"{int(round(v))}°")

    # ── render ──────────────────────────────
    # Resolution choices: (dpi, short note shown in the tooltip)
    DPI_OPTIONS = (
        (150,  "Draft — fastest, for a quick look"),
        (300,  "Standard — quicker, fine on screen"),
        (450,  "Fine — small parts and text stay crisp"),
        (600,  "High — the default; crisp for close-up inspection"),
        (900,  "Very high — fine-pitch detail"),
        (1200, "Maximum — sharpest, slowest, most memory"),
    )

    def _build_render(self, dpi: int):
        s = Section("Render")
        self._dpi_value = dpi
        grid_box = QFrame()
        grid_box.setObjectName("segmented")
        grid = QGridLayout(grid_box)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setSpacing(2)
        self._dpi_group = QButtonGroup(self)
        self._dpi_group.setExclusive(True)
        self._dpi_buttons: Dict[int, QPushButton] = {}
        for n, (v, note) in enumerate(self.DPI_OPTIONS):
            b = QPushButton(str(v))
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"{v} dpi — {note}. Click to render at this resolution.")
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.clicked.connect(lambda _, x=v: self._on_dpi_clicked(x))
            self._dpi_group.addButton(b)
            grid.addWidget(b, n // 3, n % 3)
            self._dpi_buttons[v] = b
        s.body.addLayout(_field_row("Resolution", grid_box))
        self._sync_dpi_buttons()

        hint = _label("Resolution in dots per inch; click to render at it. Higher is "
                      "sharper but slower and uses more memory.", "hint")
        hint.setWordWrap(True)
        s.body.addWidget(hint)
        self._col.addWidget(s)

    def _sync_dpi_buttons(self):
        b = self._dpi_buttons.get(self._dpi_value)
        if b is not None:
            b.setChecked(True)
        else:                         # a value not in the list: nothing highlighted
            self._dpi_group.setExclusive(False)
            for x in self._dpi_buttons.values():
                x.setChecked(False)
            self._dpi_group.setExclusive(True)

    def _on_dpi_clicked(self, v: int):
        if v == self._dpi_value:
            return
        self._dpi_value = v
        self.rerender_requested.emit(v)     # window renders now (or on next open)

    def set_dpi(self, v: int):
        """Reflect the resolution actually in use."""
        self._dpi_value = v
        self._sync_dpi_buttons()

    def dpi(self) -> int:
        return self._dpi_value

    # ── navigation help ─────────────────────
    def _build_help(self):
        s = Section("Navigation")
        self._help_stack = QStackedWidget()
        for text in (
            "Drag  —  pan\nScroll  —  zoom at cursor\nF  —  fit to view\n"
            "Click  —  inspect the pad / track / part / hole under the cursor\n"
            "Esc  —  clear selection\nX  —  X-ray\nP  —  show / hide parts",
            "Left-drag  —  rotate\nRight-drag / Shift-drag  —  pan\nScroll  —  zoom\nR  —  reset view",
            "Click copper  —  highlight its connected net on every layer\n"
            "Drag  —  pan (all panels move together)\nScroll  —  zoom\nEsc  —  clear highlight\n\n"
            "White = the clicked net.  Orange = another piece of the same net that is "
            "NOT connected (open).  Red = copper joining two nets (short).",
        ):
            l = _label(text, "hint")
            l.setWordWrap(True)
            self._help_stack.addWidget(l)
        s.body.addWidget(self._help_stack)
        self._col.addWidget(s)
