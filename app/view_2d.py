from PyQt6.QtWidgets import (
    QGraphicsView, QGraphicsScene, QGraphicsPixmapItem,
    QWidget, QVBoxLayout, QLabel, QStackedWidget,
)
from PyQt6.QtGui import QPixmap, QImage, QWheelEvent, QMouseEvent, QPainter, QColor
from PyQt6.QtCore import Qt, pyqtSignal

from PIL import Image


CANVAS_BG = "#0e1014"   # shared with the 3D viewport


def pil_to_qpixmap(image: Image.Image) -> QPixmap:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    data = image.tobytes("raw", "RGBA")
    qimg = QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(qimg)


class PCBGraphicsView(QGraphicsView):
    zoom_changed = pyqtSignal(float)          # 1.0 = 100 %
    cursor_moved = pyqtSignal(float, float)   # image pixel coords; (-1,-1) = left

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
        self._stack.setCurrentIndex(0)
