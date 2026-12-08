"""Copper Nets view: every copper layer in its own panel, pan/zoom locked
together; click copper to light up its physical net on all layers."""

from typing import Dict, List, Optional

import numpy as np
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QStackedWidget,
    QFrame, QProgressBar,
)
from PyQt6.QtGui import QImage, QPixmap, QMouseEvent
from PyQt6.QtCore import Qt, pyqtSignal, QPointF

from .view_2d import PCBGraphicsView
from .connectivity import ConnResult

# Layer colours (KiCad-like): Top red, Bottom blue, inner layers cycle.
_TOP_RGB = (200, 52, 52)
_BOT_RGB = (77, 127, 196)
_INNER_RGB = [(194, 194, 0), (194, 97, 194), (78, 186, 176), (232, 145, 60),
              (140, 200, 90), (160, 120, 220)]
_BG = np.array([14, 16, 20], np.float32)
_BOARD = np.array([24, 28, 34], np.float32)
_SILK = np.array([235, 235, 235], np.float32)
_OUTLINE = np.array([210, 190, 60], np.float32)
_HOLE = np.array([6, 7, 9], np.float32)
_SEL = np.array([255, 255, 255], np.float32)
_OTHER_ISLAND = np.array([255, 150, 40], np.float32)   # same net, not connected
_SHORT = np.array([255, 70, 70], np.float32)


def layer_rgb(layer) -> tuple:
    if layer.side == "top":
        return _TOP_RGB
    if layer.side == "bottom":
        return _BOT_RGB
    return _INNER_RGB[(layer.index - 1) % len(_INNER_RGB)]


class _PanelView(PCBGraphicsView):
    """PCBGraphicsView that reports clicks (press+release without a drag)."""
    clicked = pyqtSignal(float, float)
    view_moved = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._press: Optional[QPointF] = None
        self.horizontalScrollBar().valueChanged.connect(lambda _: self.view_moved.emit())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.view_moved.emit())
        self.zoom_changed.connect(lambda _: self.view_moved.emit())

    def mousePressEvent(self, e: QMouseEvent):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e: QMouseEvent):
        super().mouseReleaseEvent(e)
        if e.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if (e.position() - self._press).manhattanLength() <= 4:
                p = self.mapToScene(e.position().toPoint())
                self.clicked.emit(p.x(), p.y())
        self._press = None


class _Panel(QFrame):
    def __init__(self, title: str, rgb: tuple, parent=None):
        super().__init__(parent)
        self.setObjectName("copperPanel")
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        head = QWidget()
        head.setObjectName("copperPanelHeader")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(10, 5, 10, 5)
        hl.setSpacing(8)
        chip = QLabel()
        chip.setFixedSize(10, 10)
        chip.setStyleSheet(f"background: rgb{rgb}; border-radius: 2px;")
        self.title = QLabel(title)
        self.title.setObjectName("copperPanelTitle")
        self.note = QLabel("")
        self.note.setObjectName("copperPanelNote")
        hl.addWidget(chip)
        hl.addWidget(self.title)
        hl.addStretch()
        hl.addWidget(self.note)
        col.addWidget(head)
        self.view = _PanelView()
        col.addWidget(self.view, 1)


class CopperView(QWidget):
    selection_changed = pyqtSignal(object)   # dict | None
    cursor_moved = pyqtSignal(object)        # (x_mm, y_mm) | None

    def __init__(self, parent=None):
        super().__init__(parent)
        self._res: Optional[ConnResult] = None
        self._panels: List[_Panel] = []
        self._sel: List[int] = []          # selected component ids (net islands)
        self._primary: Optional[int] = None
        self._mirror_bottom = False
        self._syncing = False
        self._base: List[np.ndarray] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._stack = QStackedWidget()

        ph = QWidget()
        ph.setObjectName("viewportPlaceholder")
        pl = QVBoxLayout(ph)
        pl.setContentsMargins(80, 0, 80, 0)
        pl.addStretch()
        self._ph_title = QLabel("No board loaded")
        self._ph_title.setObjectName("placeholderTitle")
        self._ph_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ph_text = QLabel("Copper connectivity is traced when you open this tab.")
        self._ph_text.setObjectName("placeholderText")
        self._ph_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ph_text.setWordWrap(True)
        self._bar = QProgressBar()
        self._bar.setFixedHeight(14)
        self._bar.hide()
        pl.addWidget(self._ph_title)
        pl.addSpacing(6)
        pl.addWidget(self._ph_text)
        pl.addSpacing(14)
        pl.addWidget(self._bar)
        pl.addStretch()
        self._stack.addWidget(ph)

        self._grid_host = QWidget()
        self._grid_host.setObjectName("copperGrid")
        self._grid = QGridLayout(self._grid_host)
        self._grid.setContentsMargins(6, 6, 6, 6)
        self._grid.setSpacing(6)
        self._stack.addWidget(self._grid_host)
        layout.addWidget(self._stack)

    # ── loading state ───────────────────────
    def show_progress(self, done: int, total: int, msg: str):
        self._stack.setCurrentIndex(0)
        self._ph_title.setText("Tracing copper connectivity…")
        self._ph_text.setText(msg)
        self._bar.setRange(0, total)
        self._bar.setValue(done)
        self._bar.show()

    def show_message(self, title: str, text: str):
        self._stack.setCurrentIndex(0)
        self._ph_title.setText(title)
        self._ph_text.setText(text)
        self._bar.hide()

    def clear(self):
        self._res = None
        self._sel, self._primary = [], None
        for p in self._panels:
            self._grid.removeWidget(p)
            p.deleteLater()
        self._panels.clear()
        self._base.clear()
        self.show_message("No board loaded",
                          "Copper connectivity is traced when you open this tab.")
        self.selection_changed.emit(None)

    def result(self) -> Optional[ConnResult]:
        return self._res

    # ── building panels ─────────────────────
    def set_result(self, res: ConnResult):
        self.clear()
        self._res = res
        n = len(res.layers)
        cols = 1 if n == 1 else 2
        for i, layer in enumerate(res.layers):
            title = {"top": "Top copper  +  top silk",
                     "bottom": "Bottom copper  +  bottom silk"}.get(layer.side, f"{layer.name} copper")
            panel = _Panel(title, layer_rgb(layer))
            panel.view.clicked.connect(lambda x, y, li=i: self._on_click(li, x, y))
            panel.view.view_moved.connect(lambda src=panel.view: self._sync_from(src))
            panel.view.cursor_moved.connect(lambda x, y, li=i: self._on_cursor(li, x, y))
            self._grid.addWidget(panel, i // cols, i % cols)
            self._panels.append(panel)
        self._base = [self._base_image(i) for i in range(n)]
        self._stack.setCurrentIndex(1)
        self._redraw()
        # fit after the layout has sized the panels
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, self.fit)

    def _base_image(self, li: int) -> np.ndarray:
        """Unselected look of one panel: board, dim copper, silk, outline, holes."""
        res, layer = self._res, self._res.layers[li]
        H, W = res.shape_hw
        rgb = np.empty((H, W, 3), np.float32)
        rgb[:] = _BG
        if res.board is not None:
            rgb[res.board] = _BOARD          # board area, so the shape reads everywhere
        rgb[layer.labels > 0] = np.array(layer_rgb(layer), np.float32)
        silk = res.silk_top if layer.side == "top" else res.silk_bottom if layer.side == "bottom" else None
        if silk is not None:
            rgb[silk] = rgb[silk] * 0.35 + _SILK * 0.65
        if res.outline is not None:
            rgb[res.outline] = _OUTLINE
        if res.holes is not None:
            rgb[res.holes] = _HOLE
        return rgb

    # ── drawing ─────────────────────────────
    def _redraw(self):
        res = self._res
        if res is None:
            return
        selected = set(self._sel)
        primary = self._primary
        shorted = primary is not None and len(res.components[primary].nets) > 1
        for li, (panel, base) in enumerate(zip(self._panels, self._base)):
            layer = res.layers[li]
            if selected:
                img = base * 0.38 + _BG * 0.62
                comp = layer.comp_of[layer.labels]          # (H, W) component id / -1
                prim = comp == primary
                others = np.isin(comp, list(selected - {primary})) if len(selected) > 1 else None
                hi = _SHORT if shorted else _SEL
                img[prim] = base[prim] * 0.25 + hi * 0.75
                if others is not None:
                    img[others] = base[others] * 0.3 + _OTHER_ISLAND * 0.7
                if res.holes is not None:
                    img[res.holes] = _HOLE
                if res.outline is not None:
                    img[res.outline] = _OUTLINE      # boundary stays crisp when dimmed
                panel.note.setText("● on this layer" if prim.any() else "—")
            else:
                img = base
                panel.note.setText("")
            arr = np.ascontiguousarray(img.clip(0, 255).astype(np.uint8))
            if self._mirror_bottom and layer.side == "bottom":
                arr = np.ascontiguousarray(arr[:, ::-1])
            h, w, _ = arr.shape
            q = QImage(arr.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
            panel.view._pixmap_item.setPixmap(QPixmap.fromImage(q))
            panel.view._scene.setSceneRect(panel.view._pixmap_item.boundingRect())

    # ── view sync ───────────────────────────
    def fit(self):
        if not self._panels:
            return
        self._panels[0].view.fit_view()
        self._sync_from(self._panels[0].view)

    def _sync_from(self, src):
        if self._syncing:
            return
        self._syncing = True
        try:
            W = self._res.shape_hw[1] if self._res else 0
            centre = src.mapToScene(src.viewport().rect().center())
            # board-space x of the centre (undo the mirror of a mirrored panel)
            x = W - centre.x() if self._is_mirrored(src) else centre.x()
            for p in self._panels:
                v = p.view
                if v is src:
                    continue
                v.setTransform(src.transform())
                v._zoom = src._zoom
                v.centerOn(W - x if self._is_mirrored(v) else x, centre.y())
        finally:
            self._syncing = False

    def _is_mirrored(self, view) -> bool:
        if not self._mirror_bottom or self._res is None:
            return False
        for p, layer in zip(self._panels, self._res.layers):
            if p.view is view:
                return layer.side == "bottom"
        return False

    def zoom_in(self):
        if self._panels:
            self._panels[0].view.zoom_in()

    def zoom_out(self):
        if self._panels:
            self._panels[0].view.zoom_out()

    def set_mirror_bottom(self, on: bool):
        self._mirror_bottom = on
        self._redraw()
        if self._panels:
            self._sync_from(self._panels[0].view)   # re-centre the flipped panel

    # ── picking ─────────────────────────────
    def _scene_to_px(self, li: int, x: float, y: float):
        col, row = int(x), int(y)
        if self._mirror_bottom and self._res.layers[li].side == "bottom":
            col = self._res.shape_hw[1] - 1 - col
        return row, col

    def _on_cursor(self, li: int, x: float, y: float):
        if self._res is None or x < 0:
            self.cursor_moved.emit(None)
            return
        row, col = self._scene_to_px(li, x, y)
        res = self._res
        self.cursor_moved.emit((res.gmin_x + col / res.ppm, res.gmax_y - row / res.ppm))

    def _on_click(self, li: int, x: float, y: float):
        if self._res is None:
            return
        row, col = self._scene_to_px(li, x, y)
        cid = self._res.component_at(li, row, col)
        if cid < 0:
            self.clear_selection()
        else:
            self.select_component(cid)

    def select_component(self, cid: int):
        """Highlight a connected piece; other pieces of the same net(s) too."""
        res = self._res
        comp = res.components[cid]
        islands = {cid}
        for net in comp.nets:
            islands.update(res.net_components.get(net, []))
        self._primary, self._sel = cid, sorted(islands)
        self._redraw()
        self.selection_changed.emit(self._describe(cid, islands))

    def select_net(self, net: str):
        res = self._res
        if res is None or net not in res.net_components:
            return
        self.select_component(res.net_components[net][0])

    def clear_selection(self):
        self._primary, self._sel = None, []
        self._redraw()
        self.selection_changed.emit(None)

    def zoom_to_component(self, cid: int):
        """Fit the selected net — every piece of it, so an open shows both
        ends — with at least ~4 mm of board in view."""
        res = self._res
        if res is None or not self._panels:
            return
        ids = set(self._sel) if cid in self._sel else {cid}
        boxes = [res.components[i].bbox for i in ids if res.components[i].bbox]
        if not boxes:
            return
        r0 = min(b[0] for b in boxes); c0 = min(b[1] for b in boxes)
        r1 = max(b[2] for b in boxes); c1 = max(b[3] for b in boxes)
        span = max(r1 - r0, c1 - c0, 4.0 * res.ppm)
        pad = span * 0.15
        cr, cc = (r0 + r1) / 2, (c0 + c1) / 2
        half = span / 2 + pad
        from PyQt6.QtCore import QRectF
        v = self._panels[0].view
        v.fitInView(QRectF(cc - half, cr - half, 2 * half, 2 * half),
                    Qt.AspectRatioMode.KeepAspectRatio)
        v._zoom = v.transform().m11()
        v.zoom_changed.emit(v._zoom)
        self._sync_from(v)

    def _describe(self, cid: int, islands) -> dict:
        res = self._res
        comp = res.components[cid]
        layers = [res.layers[i].name for i in sorted(comp.layers)]
        info = {
            "component": cid,
            "nets": comp.nets,
            "layers": layers,
            "holes": comp.holes,
            "islands": len(islands),
            "status": "ok",
        }
        if len(comp.nets) > 1:
            info["status"] = "short"
        elif len(islands) > 1:
            info["status"] = "open"
        elif not comp.nets:
            info["status"] = "unnamed"
        return info
