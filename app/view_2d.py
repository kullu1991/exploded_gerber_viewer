import math

from PyQt6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem, QGraphicsPathItem,
    QGraphicsSimpleTextItem, QWidget, QVBoxLayout, QLabel, QStackedWidget,
)
from PyQt6.QtGui import (
    QPixmap, QImage, QWheelEvent, QMouseEvent, QPainter, QColor, QPen, QBrush,
    QPainterPath, QPainterPathStroker, QPolygonF, QFont,
)
from PyQt6.QtCore import Qt, pyqtSignal, QPointF, QRectF

from PIL import Image


CANVAS_BG = "#0e1014"   # shared with the 3D viewport

# Part overlay colours (top / bottom side) and the click highlight
PART_TOP = QColor("#4cc9f0")
PART_BOTTOM = QColor("#f4a261")
PART_SELECTED = QColor("#ffffff")
HIGHLIGHT = QColor("#22d3ee")


def pil_to_qpixmap(image: Image.Image) -> QPixmap:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    data = image.tobytes("raw", "RGBA")
    qimg = QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


class PCBGraphicsView(QGraphicsView):
    zoom_changed = pyqtSignal(float)          # 1.0 = 100 %
    cursor_moved = pyqtSignal(float, float)   # image pixel coords; (-1,-1) = left
    clicked      = pyqtSignal(float, float)   # image pixel coords of a click (not a drag)

    _CLICK_SLOP = 4                           # px the mouse may move during a click

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pixmap_item = QGraphicsPixmapItem()
        # Smooth (bilinear) scaling instead of nearest-neighbour, so edges stay
        # clean when the render is fitted to the window or zoomed.
        self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self._scene.addItem(self._pixmap_item)

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setBackgroundBrush(QColor(CANVAS_BG))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setMouseTracking(True)
        self._zoom = 1.0
        self._press = None

    def set_image(self, image: Image.Image):
        px = pil_to_qpixmap(image)
        self._pixmap_item.setPixmap(px)
        self._scene.setSceneRect(self._pixmap_item.boundingRect())

    def fit_view(self):
        self.fitInView(self._pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = self.transform().m11()
        self.zoom_changed.emit(self._zoom)

    def _scale_by(self, factor: float):
        self.scale(factor, factor)
        self._zoom *= factor
        self.zoom_changed.emit(self._zoom)

    def wheelEvent(self, event: QWheelEvent):
        self._scale_by(1.15 if event.angleDelta().y() > 0 else 1 / 1.15)

    def zoom_in(self):
        self._scale_by(1.25)

    def zoom_out(self):
        self._scale_by(1 / 1.25)

    def zoom_level(self) -> float:
        return self._zoom

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        super().mouseReleaseEvent(event)
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        pos = event.position().toPoint()
        moved = (pos - self._press).manhattanLength()
        self._press = None
        if moved <= self._CLICK_SLOP:
            p = self.mapToScene(pos)
            self.clicked.emit(p.x(), p.y())

    def zoom_to_rect(self, rect: QRectF, min_size: float):
        """Fit *rect* (scene px), never zooming in closer than *min_size* px across."""
        r = QRectF(rect)
        grow_w = max(0.0, min_size - r.width()) / 2
        grow_h = max(0.0, min_size - r.height()) / 2
        r.adjust(-grow_w, -grow_h, grow_w, grow_h)
        m = max(r.width(), r.height()) * 0.25
        r.adjust(-m, -m, m, m)
        self.fitInView(r, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom = self.transform().m11()
        self.zoom_changed.emit(self._zoom)

    def mouseMoveEvent(self, event: QMouseEvent):
        super().mouseMoveEvent(event)
        p = self.mapToScene(event.position().toPoint())
        rect = self._pixmap_item.boundingRect()
        if rect.contains(p):
            self.cursor_moved.emit(p.x(), p.y())
        else:
            self.cursor_moved.emit(-1.0, -1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.cursor_moved.emit(-1.0, -1.0)


class Viewer2D(QWidget):
    """2D render surface. Controls live in the inspector panel."""

    side_changed = pyqtSignal(str)            # "top" | "bottom"
    zoom_changed = pyqtSignal(float)
    cursor_moved = pyqtSignal(float, float)   # image pixel coords; (-1,-1) = none
    clicked      = pyqtSignal(float, float)   # image pixel coords

    def __init__(self, parent=None):
        super().__init__(parent)
        self._image: Image.Image | None = None
        self._side = "top"

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._stack = QStackedWidget()

        empty = QWidget()
        empty.setObjectName("viewportPlaceholder")
        el = QVBoxLayout(empty)
        el.addStretch()
        title = QLabel("No board loaded")
        title.setObjectName("placeholderTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub = QLabel("Drop a ZIP / RAR / 7z of Gerber files here,\n"
                     "or use  Open…  in the Project panel")
        sub.setObjectName("placeholderText")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(title)
        el.addSpacing(6)
        el.addWidget(sub)
        el.addStretch()

        self._view = PCBGraphicsView()
        self._view.zoom_changed.connect(self.zoom_changed)
        self._view.cursor_moved.connect(self.cursor_moved)
        self._view.clicked.connect(self.clicked)

        # board mm → image px:  ((x - gmin_x) * ppm, (gmax_y - y) * ppm), mirrored
        # left↔right on the bottom side
        self._map = None                      # (gmin_x, gmax_y, ppm, width_px, mirrored)
        self._part_items: list = []
        self._hl_items: list = []

        self._stack.addWidget(empty)
        self._stack.addWidget(self._view)
        layout.addWidget(self._stack)

    def update_image(self, image: Image.Image, board_size_mm=None):
        # Keep the user's zoom / pan when only the content changes (layer
        # toggles, side switch); refit when a new board or DPI arrives.
        refit = self._image is None or self._image.size != image.size
        self._image = image
        self._view.set_image(image)
        self._stack.setCurrentIndex(1)
        if refit:
            self._view.fit_view()

    # ── control API ──────────────────────────
    def side(self) -> str:
        return self._side

    def set_side(self, side: str):
        if side != self._side:
            self._side = side
            self.side_changed.emit(side)

    def fit(self):
        self._view.fit_view()

    def zoom_in(self):
        self._view.zoom_in()

    def zoom_out(self):
        self._view.zoom_out()

    def zoom_level(self) -> float:
        return self._view.zoom_level()

    def image_size(self):
        return None if self._image is None else self._image.size

    def clear(self):
        self._image = None
        self._view._pixmap_item.setPixmap(QPixmap())
        self.set_parts([])
        self.set_highlight([])
        self._map = None
        self._stack.setCurrentIndex(0)

    # ── overlay: parts and click highlight (vector, crisp at any zoom) ──
    def set_mapping(self, gmin_x: float, gmax_y: float, ppm: float, width_px: int,
                    mirrored: bool):
        self._map = (gmin_x, gmax_y, ppm, width_px, mirrored)

    def to_scene(self, x: float, y: float) -> QPointF:
        gx, gy, ppm, wpx, mir = self._map
        px = (x - gx) * ppm
        return QPointF(wpx - px if mir else px, (gy - y) * ppm)

    def ppm(self) -> float:
        return self._map[2] if self._map else 1.0

    def _polygon(self, pts) -> QPolygonF:
        return QPolygonF([self.to_scene(x, y) for x, y in pts])

    def _add(self, item, store: list, z: float):
        item.setZValue(z)
        self._view.scene().addItem(item)
        store.append(item)

    @staticmethod
    def _pen(color: QColor, width: float, dashed: bool = False) -> QPen:
        pen = QPen(color, width)
        pen.setCosmetic(True)                 # same thickness at every zoom
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        if dashed:
            pen.setStyle(Qt.PenStyle.DashLine)
        return pen

    def set_parts(self, parts, side: str = "top", labels: bool = True,
                  other_side: bool = False, selected: str = ""):
        """Draw part outlines: the viewed side's parts solid, the other
        side's dashed and dim (only with *other_side*)."""
        scene = self._view.scene()
        for it in self._part_items:
            scene.removeItem(it)
        self._part_items = []
        if not parts or self._map is None:
            return
        ppm = self.ppm()
        for p in parts:
            near = p.side == side
            sel = p.ref == selected
            if not near and not other_side and not sel:
                continue
            base = QColor(PART_TOP if p.side == "top" else PART_BOTTOM)
            color = QColor(PART_SELECTED) if sel else base
            if not near and not sel:
                color.setAlpha(110)
            path = QPainterPath()
            path.addPolygon(self._polygon(p.polygon()))
            path.closeSubpath()
            item = QGraphicsPathItem(path)
            item.setPen(self._pen(color, 2.2 if sel else 1.2, dashed=not near and not sel))
            fill = QColor(color)
            fill.setAlpha(70 if sel else (22 if near else 0))
            item.setBrush(QBrush(fill))
            self._add(item, self._part_items, 10 if near else 9)
            if p.pin1 is not None and (near or sel):
                c = self.to_scene(*p.pin1)
                r = max(0.04, min(0.18, 0.07 * min(p.w, p.h))) * ppm
                dot = QPainterPath()
                dot.addEllipse(c, r, r)
                d = QGraphicsPathItem(dot)
                d.setPen(QPen(Qt.PenStyle.NoPen))
                d.setBrush(QBrush(color))
                self._add(d, self._part_items, 11)
            if labels and (near or sel):
                self._add_label(p, color, ppm)

    def _add_label(self, p, color: QColor, ppm: float):
        short = min(p.w, p.h)
        size_mm = max(0.25, min(1.2, short * 0.45, max(p.w, p.h) / max(1, len(p.ref)) * 1.3))
        t = QGraphicsSimpleTextItem(p.ref)
        f = QFont("Segoe UI")
        f.setPixelSize(max(4, int(round(size_mm * ppm))))
        f.setBold(True)
        t.setFont(f)
        t.setBrush(QBrush(color))
        br = t.boundingRect()
        c = self.to_scene(p.cx, p.cy)
        t.setTransformOriginPoint(br.center())
        t.setPos(c.x() - br.width() / 2, c.y() - br.height() / 2)
        # run along the part's long axis, never upside down
        a = p.angle % 180
        vertical = (p.h > p.w) != (45 < a < 135)
        if vertical:
            t.setRotation(-90)
        self._add(t, self._part_items, 12)

    def set_highlight(self, shapes, focus: bool = False):
        """shapes in board mm: ("polys", [[pts], …]) — one object's outline
        polygons, drawn as their union — or ("stroke", [pts], width_mm).
        With *focus*, zoom to them."""
        scene = self._view.scene()
        for it in self._hl_items:
            scene.removeItem(it)
        self._hl_items = []
        if not shapes or self._map is None:
            return
        ppm = self.ppm()
        bounds = QRectF()
        paths = []
        for sh in shapes:
            if sh[0] == "polys":
                # union, not winding fill: macro pieces may wind either way
                merged = QPainterPath()
                for poly in sh[1]:
                    piece = QPainterPath()
                    piece.addPolygon(self._polygon(poly))
                    piece.closeSubpath()
                    merged = piece if merged.isEmpty() else merged.united(piece)
                if not merged.isEmpty():
                    paths.append(merged.simplified())
            else:
                line = QPainterPath()
                pts = [self.to_scene(x, y) for x, y in sh[1]]
                line.moveTo(pts[0])
                for q in pts[1:]:
                    line.lineTo(q)
                if len(pts) == 1:
                    line.lineTo(pts[0] + QPointF(0.01, 0))
                st = QPainterPathStroker()
                st.setWidth(max(1.0, sh[2] * ppm))
                st.setCapStyle(Qt.PenCapStyle.RoundCap)
                st.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                paths.append(st.createStroke(line).simplified())
        for path in paths:
            item = QGraphicsPathItem(path)
            item.setPen(self._pen(HIGHLIGHT, 2.0))
            fill = QColor(HIGHLIGHT)
            fill.setAlpha(80)
            item.setBrush(QBrush(fill))
            self._add(item, self._hl_items, 20)
            bounds = bounds.united(path.boundingRect())
        if focus and not bounds.isNull():
            self._view.zoom_to_rect(bounds, 6.0 * ppm)

    def zoom_to_mm(self, x0: float, y0: float, x1: float, y1: float):
        if self._map is None:
            return
        a, b = self.to_scene(x0, y0), self.to_scene(x1, y1)
        self._view.zoom_to_rect(QRectF(a, b).normalized(), 6.0 * self.ppm())
