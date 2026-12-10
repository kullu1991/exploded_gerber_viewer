import os
import re
import logging
from collections import defaultdict
from typing import Dict, Optional, Tuple

import numpy as np

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QStackedWidget, QProgressBar,
)
from PyQt6.QtCore import Qt, pyqtSignal

from .layer_config import (
    LayerInfo, LayerType, LAYER_DISPLAY_COLOR,
    TOP_LAYER_TYPES, BOTTOM_LAYER_TYPES, LAYER_ORDER,
)
from .board_shape import BoardShape, CUT_HOLE_MIN_MM

os.environ.setdefault("QT_API", "pyqt6")

try:
    import pyvista as pv
    from pyvistaqt import QtInteractor
    _HAS_PYVISTA = True
except Exception:
    _HAS_PYVISTA = False

# ── Z-slot base values for the exploded view ────────────────────────
# INNER_COPPER layers each get their own slot: base + index*step
# INNER_PLANE  layers are all composited into one slot at their base
_IC_BASE  = 4.5   # z_slot base for INNER_COPPER (G1, G2 …)
_IC_STEP  = 0.8   # z_slot step between successive inner copper layers
_IP_BASE  = 5.8   # z_slot for all INNER_PLANE layers (GG*, composited together)

_TYPE_Z: Dict[LayerType, float] = {
    LayerType.BOT_SILK:      0,
    LayerType.BOT_MASK:      1,
    LayerType.BOT_PASTE:     2,
    LayerType.BOT_COPPER:    3,
    LayerType.BOARD_OUTLINE: 4,
    LayerType.INNER_COPPER:  _IC_BASE,  # per-layer, separated by _IC_STEP
    LayerType.INNER_PLANE:   _IP_BASE,  # all merged into one plane
    LayerType.MECHANICAL:    6,
    LayerType.TOP_COPPER:    7,
    LayerType.TOP_PASTE:     8,
    LayerType.TOP_MASK:      9,
    LayerType.TOP_SILK:     10,
    LayerType.DRILL:         4,
    LayerType.UNKNOWN:      11,
}

_PCB_GREEN = np.array([28, 115, 48], dtype=np.float32)   # solder-mask green
_SPREAD_MAX_MM = 5.0   # Exploded-view spread slider maximum (0.1 mm steps)
ROTATION_MIN_DEG, ROTATION_MAX_DEG = -179, 179   # 3D tilt / turn / roll slider limits

# Camera presets as absolute (tilt, turn, roll) in degrees. Top view is 0,0,0:
#   tilt — how far the camera swings down from straight above toward the
#          south edge (90 = edge-on from the south, 180 = from below)
#   turn — then around the board's normal, counter-clockwise seen from above
#          (45 = from the south-east corner)
#   roll — about the line of sight
# North (+Y) stays toward the top of the screen in Top, Iso and Side.
_ISO_TILT = float(np.degrees(np.arccos(1.0 / np.sqrt(3.0))))     # 54.74°
CAMERA_PRESETS = {
    "top":    (0.0, 0.0, 0.0),
    "iso":    (_ISO_TILT, 45.0, 0.0),
    "side":   (90.0, 0.0, 0.0),
    "bottom": (180.0, 180.0, 0.0),   # flipped over left↔right, north still up
}
SPREAD_MAX_MM = _SPREAD_MAX_MM
_VIEWPORT_BG = "#0e1014"   # matches the 2D canvas / app theme

# Realistic Board-mode surface colours (RGB)
_C_MASK_FR4   = np.array([ 36,  66,  50], dtype=np.float32)  # mask over bare laminate
_C_MASK_CU    = np.array([ 78,  80,  58], dtype=np.float32)  # mask over copper
_C_BARE_CU    = np.array([244, 214,  38], dtype=np.float32)  # exposed copper (ENIG)
_C_BARE_FR4   = np.array([170, 150,  95], dtype=np.float32)  # mask opening, no copper
_C_SILK       = np.array([240, 240, 240], dtype=np.float32)
_C_HOLE       = np.array([ 10,  10,  20], dtype=np.float32)  # see-through hole
_C_EDGE       = "#2a3d2c"                                    # board edge / walls
_C_PLATING    = "#c8a83c"                                    # plated hole barrels


def _name_to_z_slot(layer_name: str) -> float:
    """Convert an Altium layer name (from DRR) to a Z-slot value.

    Matches: 'Top Layer', 'Bottom Layer', 'Int1 (GND)', 'Int2 (PWR)', etc.
    Uses the same constants as _layer_z so via endpoints coincide with planes.
    """
    n = layer_name.lower()
    if "top" in n:
        return float(_TYPE_Z[LayerType.TOP_COPPER])
    if "bottom" in n:
        return float(_TYPE_Z[LayerType.BOT_COPPER])
    # Inner layer: "Int1 (GND)" → index 0, "Int2 (PWR)" → index 1 …
    m = re.search(r"int\s*(\d+)", n)
    idx = (int(m.group(1)) - 1) if m else 0
    return _IC_BASE + idx * _IC_STEP


def _layer_z(info: LayerInfo, inner_index: int = 0) -> float:
    """Z-slot for a layer.  Inner copper layers are separated by _IC_STEP."""
    base = _TYPE_Z.get(info.layer_type, 11.0)
    if info.layer_type == LayerType.INNER_COPPER:
        base += inner_index * _IC_STEP
    # INNER_PLANE: all share the same _IP_BASE slot (composited together)
    return base


def _alpha_composite(layers, bg: np.ndarray, H: int, W: int) -> np.ndarray:
    """Alpha-composite a list of (RGBA arr, ...) tuples over bg → RGB uint8."""
    canvas = np.full((H, W, 3), bg, dtype=np.float32)
    for arr, *_ in layers:
        a = arr[:, :, 3:4].astype(np.float32) / 255.0
        canvas = canvas * (1.0 - a) + arr[:, :, :3].astype(np.float32) * a
    return np.clip(canvas, 0, 255).astype(np.uint8)


def _alpha_composite_rgba(layers, H: int, W: int) -> np.ndarray:
    """Alpha-composite a list of (RGBA arr, ...) tuples → RGBA uint8.

    Transparent where no layer has data, so depth-peeling transparency works.
    """
    rgb   = np.zeros((H, W, 3), dtype=np.float32)
    alpha = np.zeros((H, W, 1), dtype=np.float32)
    for arr, *_ in layers:
        a   = arr[:, :, 3:4].astype(np.float32) / 255.0
        rgb = rgb * (1.0 - a) + arr[:, :, :3].astype(np.float32) * a
        alpha = np.clip(alpha + a * 255.0, 0.0, 255.0)
    out = np.concatenate([np.clip(rgb, 0, 255).astype(np.uint8),
                          alpha.astype(np.uint8)], axis=2)
    return out


def _to_texture(arr: np.ndarray) -> "pv.Texture":
    """Create a pyvista texture from an RGB or RGBA C-contiguous uint8 array."""
    tex = pv.numpy_to_texture(np.ascontiguousarray(arr))
    # Smooth sampling: linear filtering + mipmaps keep fine traces crisp when
    # zoomed in and free of shimmer/aliasing when zoomed out.
    try:
        tex.SetInterpolate(True)
        tex.SetMipmap(True)
        tex.SetMaximumAnisotropicFiltering(16)
    except Exception:
        pass
    return tex


def _board_plane(w: float, h: float, z: float, direction=(0, 0, 1)):
    return pv.Plane(
        center=(w / 2, h / 2, z),
        direction=direction,
        i_size=w, j_size=h,
        i_resolution=1, j_resolution=1,
    )


class Viewer3D(QWidget):
    mode_changed   = pyqtSignal(str)   # "board" | "exploded"
    rotation_changed = pyqtSignal(float, float, float)  # absolute tilt, turn, roll

    def __init__(self, parent=None):
        super().__init__(parent)
        self._plotter: Optional["QtInteractor"] = None
        # {filename: (RGBA ndarray, LayerInfo, z_slot)}
        self._layer_images: Dict[str, tuple] = {}
        self._actors: Dict[str, object] = {}
        self._board_size_mm: Tuple[float, float] = (100.0, 80.0)
        self._spread = 1.0          # mm between layer slots (0.1 … _SPREAD_MAX_MM)
        self._mode = "board"
        self._visible: Dict[str, bool] = {}
        # Via / drill data
        self._via_holes: list = []
        self._via_origin: Tuple[float, float] = (0.0, 0.0)
        self._show_vias: bool = True
        self._via_actors: list = []
        # Real board outline (None → rectangular bounding box)
        self._shape: Optional[BoardShape] = None
        self._geo_cache: Optional[tuple] = None   # (key, meshes)
        # Per-layer opacity (filename → 0…1), applied in Exploded mode
        self._opacity: Dict[str, float] = {}
        # Placed parts drawn as simple boxes
        self._parts: list = []
        self._parts_origin: Tuple[float, float] = (0.0, 0.0)
        self._show_parts: bool = True
        self._part_actors: list = []
        # Absolute camera angles in degrees (see CAMERA_PRESETS); Top = 0, 0, 0
        self._rot_x: float = 0.0   # tilt
        self._rot_y: float = 0.0   # turn
        self._rot_z: float = 0.0   # roll

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        if not _HAS_PYVISTA:
            lbl = QLabel(
                "3D view requires pyvista and pyvistaqt.\n"
                "Run:  .venv\\Scripts\\pip install pyvista pyvistaqt"
            )
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(lbl)
            return

        self._stack = QStackedWidget()

        # Page 0 — placeholder + progress bar
        ph_widget = QWidget()
        ph_widget.setObjectName("viewportPlaceholder")
        ph_layout = QVBoxLayout(ph_widget)
        ph_layout.setContentsMargins(80, 0, 80, 0)
        self._placeholder = QLabel("Open a Gerber archive to build the 3D view")
        self._placeholder.setObjectName("placeholderText")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._3d_progress = QProgressBar()
        self._3d_progress.setRange(0, 100)
        self._3d_progress.setTextVisible(True)
        self._3d_progress.setFormat("Building 3D view…  %v / %m layers")
        self._3d_progress.setFixedHeight(18)
        self._3d_progress.hide()
        ph_layout.addStretch()
        ph_layout.addWidget(self._placeholder)
        ph_layout.addSpacing(14)
        ph_layout.addWidget(self._3d_progress)
        ph_layout.addStretch()
        self._stack.addWidget(ph_widget)

        self._plotter = QtInteractor(self)
        self._plotter.set_background(_VIEWPORT_BG)
        # Follow mouse rotation: after every render, compare the camera with
        # its last known orientation and report the new angles.
        self._last_frame: Optional[np.ndarray] = None
        self._applying = False
        self._plotter.ren_win.AddObserver("EndEvent", self._on_rendered)
        self._stack.addWidget(self._plotter)
        layout.addWidget(self._stack)

    # ── control API (driven by the inspector panel) ─────────────

    def mode(self) -> str:
        return self._mode

    def spread(self) -> float:
        return self._spread

    def vias_visible(self) -> bool:
        return self._show_vias

    def set_mode(self, mode: str):
        if mode == self._mode:
            return
        self._mode = mode
        self.mode_changed.emit(mode)
        if self._layer_images:
            self._render()

    def set_spread(self, mm: float):
        mm = max(0.1, min(_SPREAD_MAX_MM, float(mm)))
        if abs(mm - self._spread) < 1e-9:
            return
        self._spread = mm
        if self._layer_images and self._mode == "exploded":
            self._render()

    def set_camera(self, view: str):
        self._set_camera(view)

    def set_rotation(self, axis: str, degrees: int):
        """Absolute slider angle for axis x (tilt) / y (turn) / z (roll); see
        CAMERA_PRESETS. All three are applied together as one orientation."""
        attr = {"x": "_rot_x", "y": "_rot_y", "z": "_rot_z"}[axis]
        degrees = max(ROTATION_MIN_DEG, min(ROTATION_MAX_DEG, int(degrees)))
        if int(round(getattr(self, attr))) == degrees:
            return
        setattr(self, attr, float(degrees))
        self._apply_rotation()

    def angles(self) -> Tuple[float, float, float]:
        return self._rot_x, self._rot_y, self._rot_z

    # Camera frame = 3x3 matrix whose columns are the camera's right, up and
    # "back" (focal point → camera) unit vectors in board coordinates. The
    # Top view's frame is the identity.
    def _camera_frame(self) -> Optional[np.ndarray]:
        cam = self._plotter.camera
        back = np.subtract(cam.GetPosition(), cam.GetFocalPoint())
        n = np.linalg.norm(back)
        if n < 1e-12:
            return None
        back /= n
        up = np.asarray(cam.GetViewUp(), float)
        up = up - back * up.dot(back)
        n = np.linalg.norm(up)
        if n < 1e-12:
            return None
        up /= n
        return np.column_stack([np.cross(up, back), up, back])

    @staticmethod
    def _euler_matrix(tilt: float, turn: float, roll: float) -> np.ndarray:
        from scipy.spatial.transform import Rotation
        # Rz(turn) · Rx(tilt) · Rz(roll) applied to the Top-view frame
        return Rotation.from_euler("ZXZ", [turn, tilt, roll], degrees=True).as_matrix()

    @staticmethod
    def _angles_from_frame(frame: np.ndarray, cur) -> Tuple[float, float, float]:
        """(tilt, turn, roll) for a camera frame. Of the equivalent answers,
        pick the one nearest the current sliders so they move smoothly."""
        import warnings
        from scipy.spatial.transform import Rotation

        def wrap(a):
            return (a + 180.0) % 360.0 - 180.0
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")          # gimbal lock at top / bottom
            turn, tilt, roll = Rotation.from_matrix(frame).as_euler("ZXZ", degrees=True)
        c_tilt, c_turn, c_roll = cur
        if tilt < 0.5:            # straight down: only turn + roll is defined
            total = turn + roll
            roll = c_roll
            turn = total - roll
        elif tilt > 179.5:        # straight up: only turn − roll is defined
            diff = turn - roll
            roll = c_roll
            turn = diff + roll
        cands = [(tilt, wrap(turn), wrap(roll)),
                 (-tilt, wrap(turn + 180.0), wrap(roll + 180.0))]
        return min(cands, key=lambda c: sum(abs(wrap(a - b)) for a, b in zip(c, cur)))

    def _apply_rotation(self, fit: bool = False):
        if not self._plotter:
            return
        m = self._euler_matrix(self._rot_x, self._rot_y, self._rot_z)
        cam = self._plotter.camera
        focal = np.asarray(cam.GetFocalPoint(), float)
        dist = cam.GetDistance()
        self._applying = True
        try:
            cam.SetPosition(*(focal + m[:, 2] * dist))
            cam.SetViewUp(*m[:, 1])
            if fit:
                self._plotter.reset_camera()
            self._plotter.renderer.ResetCameraClippingRange()
            self._plotter.render()
        finally:
            self._applying = False
        self._last_frame = self._camera_frame()

    def _on_rendered(self, *_):
        """Render finished: if the user turned the camera, report its angles."""
        if self._applying:
            return
        frame = self._camera_frame()
        if frame is None or (self._last_frame is not None
                             and np.allclose(frame, self._last_frame, atol=1e-6)):
            return                                   # pan / zoom only
        self._last_frame = frame
        self._rot_x, self._rot_y, self._rot_z = self._angles_from_frame(
            frame, (self._rot_x, self._rot_y, self._rot_z))
        self.rotation_changed.emit(self._rot_x, self._rot_y, self._rot_z)

    def reset_view(self):
        """Back to the isometric view."""
        self._set_camera("iso")

    def set_vias_visible(self, visible: bool):
        self._show_vias = visible
        if self._via_actors and self._plotter:
            for actor in self._via_actors:
                actor.SetVisibility(visible)
            self._plotter.render()
        elif self._layer_images:
            self._render()

    # ── public API ─────────────────────────────

    def update_layer_images(
        self,
        layer_images: Dict[str, tuple],
        board_size_mm: Tuple[float, float],
        initial_visible: Optional[Dict[str, bool]] = None,
    ):
        self._layer_images = layer_images
        self._board_size_mm = board_size_mm
        self._visible = {k: True for k in layer_images} if initial_visible is None \
                        else dict(initial_visible)
        if _HAS_PYVISTA and self._plotter:
            self._stack.setCurrentIndex(1)
            self._render()

    def toggle_layer(self, filename: str, visible: bool):
        self._visible[filename] = visible
        if not self._layer_images or not self._plotter:
            return
        if self._mode == "exploded":
            self._update_exploded_visibility()
            self._plotter.render()
        else:
            self._render()

    def set_all_visible(self, visible: bool):
        self._visible = {k: visible for k in self._visible}
        if not self._layer_images or not self._plotter:
            return
        if self._mode == "exploded":
            self._update_exploded_visibility()
            self._plotter.render()
        else:
            self._render()

    def show_progress(self, done: int, total: int):
        if not _HAS_PYVISTA:
            return
        self._stack.setCurrentIndex(0)
        self._placeholder.setText("Building 3D view…")
        self._3d_progress.setRange(0, total)
        self._3d_progress.setValue(done)
        self._3d_progress.show()

    def hide_progress(self):
        if not _HAS_PYVISTA:
            return
        self._3d_progress.hide()
        if self._layer_images:
            self._stack.setCurrentIndex(1)

    def set_loading(self, loading: bool):
        if not _HAS_PYVISTA:
            return
        if loading:
            self._placeholder.setText("Building 3D view…")
            self._stack.setCurrentIndex(0)
        elif self._layer_images:
            self._stack.setCurrentIndex(1)

    def set_layer_opacity(self, filename: str, opacity: float):
        """Fade one layer (Exploded mode: Board mode shows the finished board)."""
        self._opacity[filename] = max(0.0, min(1.0, float(opacity)))
        if not self._layer_images or not self._plotter or self._mode != "exploded":
            return
        key = self._group_key_of(filename)
        actor = self._actors.get(key)
        groups = self._type_groups()
        items = next((v for (lt, zk), v in groups.items()
                      if f"{lt.value}|{zk:.2f}" == key), None)
        if actor is None or items is None:
            return
        H, W = self._canvas_size()
        actor.SetTexture(_to_texture(_alpha_composite_rgba(self._faded(items), H, W)))
        self._plotter.render()

    def _group_key_of(self, filename: str) -> Optional[str]:
        if filename not in self._layer_images:
            return None
        _, info, z = self._layer_images[filename]
        if info.layer_type == LayerType.INNER_COPPER:
            zk = round(z, 2)
        elif info.layer_type == LayerType.INNER_PLANE:
            zk = _IP_BASE
        else:
            zk = _TYPE_Z.get(info.layer_type, 11)
        return f"{info.layer_type.value}|{zk:.2f}"

    def _faded(self, items):
        """Items with each layer's alpha scaled by its opacity."""
        out = []
        for arr, info, z in items:
            op = self._opacity.get(info.filename, 1.0)
            if op < 0.999:
                arr = arr.copy()
                arr[:, :, 3] = (arr[:, :, 3].astype(np.float32) * op).astype(np.uint8)
            out.append((arr, info, z))
        return out

    # ── parts ──────────────────────────────────
    def set_parts(self, parts: list, gmin_x: float, gmin_y: float,
                  visible: Optional[bool] = None, render: bool = True):
        """Placed parts (placement.Part) to draw as boxes on the board.
        render=False only stores them (the next full render draws them)."""
        self._parts = list(parts or [])
        self._parts_origin = (gmin_x, gmin_y)
        if visible is not None:
            self._show_parts = visible
        if render and self._layer_images and self._plotter:
            self._render()

    def set_parts_visible(self, visible: bool):
        self._show_parts = visible
        if self._part_actors and self._plotter:
            for a in self._part_actors:
                a.SetVisibility(visible)
            self._plotter.render()
        elif visible and self._parts and self._layer_images and self._plotter:
            self._render()

    # body colours by reference prefix
    _PART_COLORS = {
        "C": "#c9a66b", "R": "#1e1e1e", "L": "#3a3a3a", "D": "#2a2a2a", "LED": "#ecebe0",
        "U": "#1b1b1b", "IC": "#1b1b1b", "Q": "#1b1b1b", "J": "#e4e4e4", "P": "#e4e4e4",
        "CN": "#e4e4e4", "USB": "#c0c0c0", "Y": "#b8b8b8", "X": "#b8b8b8", "SW": "#2b2b2b",
        "BZ": "#151515", "BT": "#a0a0a0", "ANT": "#202020", "F": "#d0c090",
    }

    def _render_parts(self, z_top: float, z_bottom: float):
        """Boxes standing on the top face (z_top, upwards) and hanging under
        the bottom face (z_bottom, downwards), one merged mesh per colour."""
        self._part_actors.clear()
        if not self._parts:
            return
        gx, gy = self._parts_origin
        by_color: Dict[str, list] = defaultdict(list)
        for p in self._parts:
            if p.height <= 0.0:
                continue
            prefix = re.match(r"[A-Za-z]*", p.ref).group(0).upper()
            color = self._PART_COLORS.get(prefix, self._PART_COLORS.get(prefix[:1], "#2a2a2a"))
            h = p.height
            z0 = z_top if p.side == "top" else z_bottom - h
            cx, cy = p.cx - gx, p.cy - gy
            box = pv.Cube(center=(cx, cy, z0 + h / 2), x_length=max(0.1, p.body_w),
                          y_length=max(0.1, p.body_h), z_length=h)
            if p.angle:
                box = box.rotate_z(p.angle, point=(cx, cy, 0.0), inplace=False)
            by_color[color].append(box)
        for color, boxes in by_color.items():
            merged = boxes[0].merge(boxes[1:]) if len(boxes) > 1 else boxes[0]
            actor = self._plotter.add_mesh(merged, color=color, show_edges=False,
                                           smooth_shading=False, specular=0.3)
            actor.SetVisibility(self._show_parts)
            self._part_actors.append(actor)

    def update_layer_color(self, filename: str, r: int, g: int, b: int):
        """Recolor a layer's stored RGBA array and re-render the scene."""
        if filename not in self._layer_images:
            return
        arr, info, z_slot = self._layer_images[filename]
        arr = arr.copy()
        mask = arr[:, :, 3] > 0
        arr[mask, 0] = r
        arr[mask, 1] = g
        arr[mask, 2] = b
        self._layer_images[filename] = (arr, info, z_slot)
        if self._layer_images and self._plotter:
            self._render()

    def set_board_shape(self, shape: Optional[BoardShape]):
        """Set the board outline + holes. Call before update_layer_images."""
        self._shape = shape
        self._geo_cache = None

    def set_vias(self, holes: list, gmin_x: float, gmin_y: float):
        """Store parsed drill holes and re-render if 3D is already built."""
        self._via_holes = list(holes)   # copy: clear() must not empty the caller's list
        self._via_origin = (gmin_x, gmin_y)
        if self._layer_images and self._plotter:
            self._render()

    def clear(self):
        self._layer_images.clear()
        self._actors.clear()
        self._visible.clear()
        self._via_holes.clear()
        self._parts = []
        self._part_actors.clear()
        self._opacity.clear()
        self._shape = None
        self._geo_cache = None
        if _HAS_PYVISTA and self._plotter:
            self._plotter.clear()
            self._plotter.render()
        if hasattr(self, "_stack"):
            self._placeholder.setText("Open a Gerber archive to build the 3D view")
            self._stack.setCurrentIndex(0)

    # ── internals ──────────────────────────────

    def _set_camera(self, mode: str):
        """Jump to a preset (absolute angles from CAMERA_PRESETS), fitted."""
        if not self._plotter:
            return
        self._rot_x, self._rot_y, self._rot_z = CAMERA_PRESETS[mode]
        self._apply_rotation(fit=True)
        self.rotation_changed.emit(self._rot_x, self._rot_y, self._rot_z)

    # ── dispatch ───────────────────────────────

    def _render(self):
        if not self._layer_images or not self._plotter:
            return
        self._plotter.clear()
        self._actors.clear()
        self._via_actors.clear()
        self._part_actors.clear()

        # Depth peeling lets RGBA textures render correctly in Exploded mode.
        # Use pyvista's high-level API which is safer than direct VTK calls.
        if self._mode == "exploded":
            try:
                self._plotter.enable_depth_peeling(number_of_peels=4,
                                                   occlusion_ratio=0.0)
            except Exception:
                pass  # GPU/driver doesn't support it; layers will be opaque
        else:
            try:
                self._plotter.disable_depth_peeling()
            except Exception:
                pass

        try:
            if self._mode == "board":
                self._render_board()
            else:
                self._render_exploded()
        except Exception as e:
            logging.warning("3D render error: %s", e, exc_info=True)
        self._set_camera("iso")

    # ── compositing helpers ────────────────────

    def _canvas_size(self):
        first = next(iter(self._layer_images.values()))[0]
        return first.shape[0], first.shape[1]   # H, W

    def _visible_items(self, type_filter=None):
        """Return list of (arr, info, z) for visible layers, optionally filtered by type."""
        out = []
        for fname, (arr, info, z) in self._layer_images.items():
            if not self._visible.get(fname, True):
                continue
            if type_filter is not None and info.layer_type not in type_filter:
                continue
            out.append((arr, info, z))
        out.sort(key=lambda x: x[2])
        return out

    def _type_groups(self) -> dict:
        """Group visible layers for the exploded view.

        Key: (LayerType, z_slot_key)
          - INNER_COPPER: one group per distinct z_slot → separate plane per G1/G2/…
          - INNER_PLANE : all merged under one fixed z_slot → one composite plane
          - Everything else: one group per type.
        """
        groups: dict = defaultdict(list)
        for arr, info, z in self._visible_items():
            if info.layer_type == LayerType.INNER_COPPER:
                key = (info.layer_type, round(z, 2))   # z already = layer's z_slot
            elif info.layer_type == LayerType.INNER_PLANE:
                key = (info.layer_type, _IP_BASE)       # all merged
            else:
                key = (info.layer_type, _TYPE_Z.get(info.layer_type, 11))
            groups[key].append((arr, info, z))
        for v in groups.values():
            v.sort(key=lambda x: x[2])
        return groups

    # ── board mode ─────────────────────────────

    _THICKNESS = 1.6

    def _render_board(self):
        w, h = self._board_size_mm
        t = self._THICKNESS

        if self._shape is None:
            self._render_board_box(w, h, t)
        else:
            slab, top, bot, barrels = self._board_geometry()
            self._plotter.add_mesh(slab, color=_C_EDGE, show_edges=False)
            self._plotter.add_mesh(top, texture=_to_texture(self._surface_rgb("top")),
                                   show_edges=False)
            self._plotter.add_mesh(bot, texture=_to_texture(self._surface_rgb("bottom")),
                                   show_edges=False)
            if barrels is not None:
                self._plotter.add_mesh(barrels, color=_C_PLATING, show_edges=False,
                                       smooth_shading=True)

        # Vias through the board — stand slightly proud of both faces so the
        # barrels show on the surface instead of being buried in the substrate.
        self._render_vias(z_bottom=-0.15, z_top=t + 0.15)
        self._render_parts(z_top=t + 0.02, z_bottom=-0.02)

    def _render_board_box(self, w, h, t):
        """Fallback when no closed board outline was found: bounding-box slab."""
        self._plotter.add_mesh(pv.Box(bounds=(0, w, 0, h, 0, t)),
                               color=_C_EDGE, show_edges=False)
        self._plotter.add_mesh(_board_plane(w, h, t + 0.02),
                               texture=_to_texture(self._surface_rgb("top")),
                               show_edges=False)
        self._plotter.add_mesh(_board_plane(w, h, -0.02, direction=(0, 0, -1)),
                               texture=_to_texture(self._surface_rgb("bottom")),
                               show_edges=False)

    # ── realistic surface ──────────────────────

    def _surface_rgb(self, side: str) -> np.ndarray:
        """Composite one side the way a fabricated board looks: laminate,
        copper, solder mask (the mask Gerber marks the *openings*), silkscreen.
        Hidden layers drop out, so toggling still works in Board mode."""
        H, W = self._canvas_size()
        if side == "top":
            cu_t, mask_t, silk_t = LayerType.TOP_COPPER, LayerType.TOP_MASK, LayerType.TOP_SILK
        else:
            cu_t, mask_t, silk_t = LayerType.BOT_COPPER, LayerType.BOT_MASK, LayerType.BOT_SILK

        def cover(ltype):
            items = self._visible_items({ltype})
            if not items:
                return None
            m = np.zeros((H, W), dtype=bool)
            for arr, *_ in items:
                m |= arr[:, :, 3] > 0
            return m

        copper = cover(cu_t)
        opening = cover(mask_t)
        silk = cover(silk_t)
        if copper is None:
            copper = np.zeros((H, W), dtype=bool)
        # No visible mask layer → show the board unmasked (bare copper / FR4).
        masked = np.zeros((H, W), dtype=bool) if opening is None else ~opening

        rgb = np.empty((H, W, 3), dtype=np.float32)
        rgb[:] = _C_BARE_FR4
        rgb[~copper & masked] = _C_MASK_FR4
        rgb[copper & masked] = _C_MASK_CU
        rgb[copper & ~masked] = _C_BARE_CU
        if silk is not None:
            rgb[silk & masked] = _C_SILK      # silkscreen is clipped by mask openings

        if self._shape is not None:
            ppm = (W - 2) / max(self._board_size_mm[0], 1e-6)
            rgb[self._shape.hole_mask((H, W), ppm)] = _C_HOLE
        return rgb.astype(np.uint8)

    # ── board geometry from the outline ────────

    def _board_geometry(self):
        """(slab, top face, bottom face, plated barrels) for the real outline.

        The outline is rasterised on a fine grid (≤0.05 mm cells on small
        boards) and the inside cells are extruded, so any outline — notches,
        castellations, cut-outs, mounting holes — comes out right.
        Cached: geometry doesn't change with layer visibility.
        """
        w, h = self._board_size_mm
        t = self._THICKNESS
        H, W = self._canvas_size()
        key = (id(self._shape), w, h, H, W)
        if self._geo_cache and self._geo_cache[0] == key:
            return self._geo_cache[1]

        shape = self._shape
        cell = max(0.05, max(w, h) / 1200.0)
        gw, gh = int(np.ceil(w / cell)), int(np.ceil(h / cell))
        geo_shape = BoardShape(shape.loops, shape.holes, width=gw * cell, height=gh * cell)
        # shift loops so the grid's top row lines up with y = h
        dy = gh * cell - h
        geo_shape.loops = [[(x, y + dy) for x, y in lp] for lp in shape.loops]
        geo_shape.holes = [type(hh)(hh.x, hh.y + dy, hh.d, hh.plated) for hh in shape.holes]
        inside = geo_shape.board_mask((gh, gw), 1.0 / cell)
        # ImageData cells run x-fastest from the bottom row up.
        cell_vals = inside[::-1, :].astype(np.uint8).ravel()
        origin_y = -dy

        def grid(nz, z0, dz):
            g = pv.ImageData(dimensions=(gw + 1, gh + 1, nz), spacing=(cell, cell, dz),
                             origin=(0.0, origin_y, z0))
            g.cell_data["inside"] = cell_vals
            return g.threshold(0.5, scalars="inside").extract_surface()

        slab = grid(2, 0.0, t)

        # Texture coordinates follow the layer canvas (row 0 = top, +2 px pad).
        ppm = (W - 2) / max(w, 1e-6)

        def textured_face(z):
            f = grid(1, z, 1.0)
            p = f.points
            u = p[:, 0] * ppm / W
            v = 1.0 - (h - p[:, 1]) * ppm / H
            f.active_texture_coordinates = np.c_[u, v].astype(np.float32)
            return f

        top = textured_face(t + 0.02)
        bot = textured_face(-0.02)

        # Copper barrels for plated holes big enough to be cut (castellations,
        # plated mounting holes) — clipped to the board so a castellation
        # shows as a half-barrel in the board edge.
        barrels = None
        tubes = []
        for hh in shape.cut_holes:
            if not hh.plated:
                continue
            c = pv.Cylinder(center=(hh.x, hh.y, t / 2), direction=(0, 0, 1),
                            radius=hh.d / 2 - 0.005, height=t + 0.04,
                            resolution=48, capping=False).triangulate()
            keep = shape.contains(c.cell_centers().points[:, :2])
            if keep.any():
                tubes.append(c.extract_cells(np.flatnonzero(keep)).extract_surface())
        if tubes:
            barrels = tubes[0].merge(tubes[1:]) if len(tubes) > 1 else tubes[0]

        geo = (slab, top, bot, barrels)
        self._geo_cache = (key, geo)
        return geo

    # ── exploded mode ──────────────────────────

    def _render_exploded(self):
        w, h   = self._board_size_mm
        H, W   = self._canvas_size()
        spread = self._spread
        groups = self._type_groups()   # {(LayerType, z_slot_key): items}

        if not groups:
            return

        for (layer_type, z_slot_key), items in sorted(
            groups.items(), key=lambda kv: kv[0][1]   # sort by z_slot_key
        ):
            z_pos     = z_slot_key * spread
            comp_rgba = _alpha_composite_rgba(self._faded(items), H, W)
            plane     = _board_plane(w, h, z_pos)
            actor     = self._plotter.add_mesh(
                plane, texture=_to_texture(comp_rgba), show_edges=False, opacity=1.0,
            )
            # Actor key: include z_slot for types that have per-layer planes
            actor_key = f"{layer_type.value}|{z_slot_key:.2f}"
            self._actors[actor_key] = actor

        # Light wireframe
        all_z = [zk * spread for (_, zk) in groups]
        z_bottom, z_top = min(all_z), max(all_z)
        try:
            zb, zt = z_bottom - spread * 0.2, z_top + spread * 0.2
            if self._shape is not None:
                # Board outline traced at the bottom and top of the stack
                for loop in self._shape.loops:
                    xy = np.asarray(loop, dtype=float)
                    for z in (zb, zt):
                        pts = np.c_[xy, np.full(len(xy), z)]
                        self._plotter.add_mesh(pv.lines_from_points(pts),
                                               color="#388e3c", line_width=1)
            else:
                box = pv.Box(bounds=(0, w, 0, h, zb, zt))
                self._plotter.add_mesh(box, color="#1b5e20", opacity=0.04,
                                       show_edges=True, edge_color="#388e3c", line_width=1)
        except Exception:
            pass

        self._render_vias(z_bottom=z_bottom, z_top=z_top)
        self._render_parts(z_top=z_top + spread * 0.25, z_bottom=z_bottom - spread * 0.25)

    def _render_vias(self, z_bottom: float, z_top: float):
        """Draw drill holes as cylinders, each spanning only its own layer pair.

        In Board mode  z_bottom/z_top are the substrate faces (fixed 1.6 mm).
        In Exploded mode they are the stack extents; each hole's cylinder
        reaches from its DRR 'from' layer plane to its 'to' layer plane,
        with a small margin so it visibly pokes through each plane.
        """
        if not self._via_holes:
            return

        gmin_x, gmin_y = self._via_origin
        w, h   = self._board_size_mm
        spread = self._spread

        # In Board mode all vias span the same fixed range.
        board_mode = (self._mode == "board")

        # Group holes by layer-pair so we can build one merged mesh per group.
        # Key: (layer_from, layer_to, plated)
        groups: dict = defaultdict(list)
        for hole in self._via_holes:
            xw = hole.x_mm - gmin_x
            yw = hole.y_mm - gmin_y
            if xw < -2 or xw > w + 2 or yw < -2 or yw > h + 2:
                continue
            # In Board mode with a real outline, big holes are cut out of the
            # board (and plated ones get a barrel), so no solid rod there.
            if board_mode and self._shape is not None and hole.diameter_mm >= CUT_HOLE_MIN_MM:
                continue
            groups[(hole.layer_from, hole.layer_to, hole.plated)].append((xw, yw, hole))

        for (lyr_from, lyr_to, plated), items in groups.items():
            if board_mode:
                z0, z1 = z_bottom, z_top
            else:
                # Cylinders stop exactly at each layer plane — no protrusion
                zf = _name_to_z_slot(lyr_from) * spread
                zt = _name_to_z_slot(lyr_to)   * spread
                z0 = min(zf, zt)
                z1 = max(zf, zt)

            height   = max(0.1, z1 - z0)
            z_center = (z0 + z1) / 2
            color    = "#c8960c" if plated else "#909090"

            meshes = []
            for xw, yw, hole in items:
                radius = max(0.15, hole.diameter_mm / 2)
                try:
                    meshes.append(pv.Cylinder(
                        center=(xw, yw, z_center),
                        direction=(0, 0, 1),
                        radius=radius,
                        height=height,
                        resolution=12,
                    ))
                except Exception:
                    continue

            if not meshes:
                continue
            merged = meshes[0]
            for m in meshes[1:]:
                merged = merged.merge(m)
            actor = self._plotter.add_mesh(merged, color=color, show_edges=False)
            actor.SetVisibility(self._show_vias)
            self._via_actors.append(actor)

    def _update_exploded_visibility(self):
        """Fast visibility update without full re-render (exploded mode only)."""
        groups = self._type_groups()
        active_keys = {f"{lt.value}|{zk:.2f}" for lt, zk in groups}
        for actor_key, actor in list(self._actors.items()):
            actor.SetVisibility(actor_key in active_keys)
