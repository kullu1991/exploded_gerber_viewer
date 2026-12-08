"""Board shape from the Gerber profile (board outline) layer.

Parses the outline's line and arc draws into closed loops, then turns
loops + drill holes into:
  * raster masks (board area, holes) for texturing, and
  * point-in-board tests for clipping 3D geometry.

All coordinates handed out are millimetres *relative to the global bounding
box origin* (gmin_x, gmin_y) used by the rest of the viewer, Y pointing up.
"""

import logging
import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

Point = Tuple[float, float]

# Holes at least this big are cut out of the board geometry; smaller ones
# (vias) are only drawn as holes in the surface texture.
CUT_HOLE_MIN_MM = 0.5

_ARC_SEG_MM = 0.05          # max chord length when flattening arcs
_JOIN_TOL_MM = 0.02         # endpoint tolerance when chaining segments


# ── Gerber profile parsing ──────────────────────────────────────────────────

def _arc_points(p0: Point, p1: Point, centre: Point, cw: bool) -> List[Point]:
    cx, cy = centre
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    a1 = math.atan2(p1[1] - cy, p1[0] - cx)
    r = math.hypot(p0[0] - cx, p0[1] - cy)
    if cw:
        sweep = a0 - a1
        if sweep <= 1e-9:
            sweep += 2 * math.pi
        sweep = -sweep
    else:
        sweep = a1 - a0
        if sweep <= 1e-9:
            sweep += 2 * math.pi
    n = max(2, int(abs(sweep) * r / _ARC_SEG_MM) + 1)
    pts = [(cx + r * math.cos(a0 + sweep * i / n), cy + r * math.sin(a0 + sweep * i / n))
           for i in range(n + 1)]
    pts[-1] = p1
    return pts


def parse_profile_segments(path: str) -> List[List[Point]]:
    """Return the outline's draws as polylines (absolute mm)."""
    with open(path, "r", errors="ignore") as f:
        text = f.read()

    int_d, dec_d = 4, 6
    zero_mode = "L"
    scale = 1.0                         # to mm
    m = re.search(r"%FS([LTD]?)A?X(\d)(\d)Y\d\d\*%", text)
    if m:
        zero_mode = m.group(1) or "L"
        int_d, dec_d = int(m.group(2)), int(m.group(3))
    if "%MOIN*%" in text:
        scale = 25.4

    def coord(s: str) -> float:
        neg = s.startswith("-")
        s = s.lstrip("+-")
        if zero_mode == "T":
            s = s.ljust(int_d + dec_d, "0")
        v = int(s) / (10 ** dec_d) if s else 0.0
        return (-v if neg else v) * scale

    # Drop extended (%...%) commands, then split into word-commands.
    body = re.sub(r"%[^%]*%", "", text)
    interp = "G01"
    x = y = 0.0
    polylines: List[List[Point]] = []
    word = re.compile(r"([GXYIJD])([+-]?\d+)")
    for cmd in body.split("*"):
        cmd = cmd.strip()
        if not cmd or cmd.startswith("G04") or cmd.startswith("M0"):
            continue
        fields = word.findall(cmd)
        vals = {}
        for k, v in fields:
            if k == "G":
                g = int(v)
                if g in (1, 2, 3):
                    interp = f"G0{g}"
            else:
                vals[k] = v
        nx = coord(vals["X"]) if "X" in vals else x
        ny = coord(vals["Y"]) if "Y" in vals else y
        d = int(vals["D"]) if "D" in vals else None
        if d == 1:
            if interp == "G01":
                polylines.append([(x, y), (nx, ny)])
            else:
                ci = coord(vals.get("I", "0"))
                cj = coord(vals.get("J", "0"))
                polylines.append(_arc_points((x, y), (nx, ny), (x + ci, y + cj),
                                             cw=(interp == "G02")))
        if d in (1, 2) or (d is None and ("X" in vals or "Y" in vals)):
            x, y = nx, ny
    return polylines


def _close(a: Point, b: Point) -> bool:
    return abs(a[0] - b[0]) <= _JOIN_TOL_MM and abs(a[1] - b[1]) <= _JOIN_TOL_MM


def chain_loops(polylines: List[List[Point]]) -> List[List[Point]]:
    """Join polylines end-to-end into closed loops. Open chains are dropped."""
    pending = [list(p) for p in polylines if len(p) >= 2]
    loops: List[List[Point]] = []
    while pending:
        chain = pending.pop()
        grown = True
        while grown and not _close(chain[0], chain[-1]):
            grown = False
            for i, seg in enumerate(pending):
                if _close(chain[-1], seg[0]):
                    chain.extend(seg[1:])
                elif _close(chain[-1], seg[-1]):
                    chain.extend(reversed(seg[:-1]))
                elif _close(chain[0], seg[-1]):
                    chain[:0] = seg[:-1]
                elif _close(chain[0], seg[0]):
                    chain[:0] = list(reversed(seg[1:]))
                else:
                    continue
                pending.pop(i)
                grown = True
                break
        if len(chain) >= 4 and _close(chain[0], chain[-1]):
            loops.append(chain)
    return loops


# ── Board shape ─────────────────────────────────────────────────────────────

@dataclass
class ShapeHole:
    x: float           # mm, relative to (gmin_x, gmin_y)
    y: float
    d: float
    plated: bool


@dataclass
class BoardShape:
    loops: List[List[Point]]              # relative mm; even-odd = board area
    holes: List[ShapeHole] = field(default_factory=list)
    width: float = 0.0                    # extent of the viewer's canvas (mm)
    height: float = 0.0

    @property
    def cut_holes(self) -> List[ShapeHole]:
        return [h for h in self.holes if h.d >= CUT_HOLE_MIN_MM]

    # -- rasterising ----------------------------------------------------
    def _blank(self, shape_hw):
        return Image.new("L", (shape_hw[1], shape_hw[0]), 0)

    def _to_px(self, pts, ppm, H):
        # Row 0 is the top of the canvas (y = height).
        return [(px * ppm, (self.height - py) * ppm) for px, py in pts]

    def board_mask(self, shape_hw: Tuple[int, int], ppm: float,
                   cut_holes: bool = True) -> np.ndarray:
        """bool (H, W): True inside the board (even-odd over loops), minus
        holes ≥ CUT_HOLE_MIN_MM when *cut_holes*."""
        H, W = shape_hw
        acc = np.zeros((H, W), dtype=bool)
        for loop in self.loops:
            img = self._blank(shape_hw)
            ImageDraw.Draw(img).polygon(self._to_px(loop, ppm, H), fill=1, outline=1)
            acc ^= np.asarray(img, dtype=bool)
        if cut_holes:
            acc &= ~self.hole_mask(shape_hw, ppm, self.cut_holes)
        return acc

    def hole_mask(self, shape_hw: Tuple[int, int], ppm: float,
                  holes: Optional[Sequence[ShapeHole]] = None) -> np.ndarray:
        H, W = shape_hw
        img = self._blank(shape_hw)
        dr = ImageDraw.Draw(img)
        for h in (self.holes if holes is None else holes):
            cx, cy = h.x * ppm, (self.height - h.y) * ppm
            r = max(0.5, h.d / 2 * ppm)
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], fill=1)
        return np.asarray(img, dtype=bool)

    # -- geometry tests -------------------------------------------------
    def contains(self, xy: np.ndarray) -> np.ndarray:
        """Even-odd point-in-board test (ignores holes). xy: (N, 2)."""
        from matplotlib.path import Path
        inside = np.zeros(len(xy), dtype=bool)
        for loop in self.loops:
            inside ^= Path(np.asarray(loop)).contains_points(xy)
        return inside


def build_board_shape(outline_paths: Sequence[str], holes, gmin_x: float,
                      gmin_y: float, width: float, height: float) -> Optional[BoardShape]:
    """Board shape from the outline Gerber(s) and parsed drill holes.

    Returns None when no closed outline can be found — callers then fall
    back to the rectangular bounding box.
    """
    polylines: List[List[Point]] = []
    for p in outline_paths:
        try:
            polylines += parse_profile_segments(p)
        except Exception as e:
            log.warning("Outline parse failed for %s: %s", p, e)
    loops = chain_loops(polylines)
    if not loops:
        return None
    rel = [[(x - gmin_x, y - gmin_y) for x, y in loop] for loop in loops]
    sh = [ShapeHole(h.x_mm - gmin_x, h.y_mm - gmin_y, h.diameter_mm, h.plated)
          for h in (holes or [])]
    return BoardShape(loops=rel, holes=sh, width=width, height=height)
