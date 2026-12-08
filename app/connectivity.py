"""Copper connectivity from the fabrication artwork (Gerber + drill).

The *physical* nets are traced from the copper itself, not from CAD net
names, so layout errors show up:

  1. every copper layer is rasterised on one shared grid,
  2. touching copper on a layer becomes one island (4-connected labels),
  3. plated holes join the islands they pierce on every layer they span,
  4. Gerber X2 net attributes (TO.N) are dropped onto the islands, then
       short = one connected piece carrying 2+ net names
       open  = one net name split over 2+ separate pieces.

No Qt in here: the analysis runs in a worker thread.
"""

import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np
from scipy import ndimage

from .layer_config import LayerInfo, LayerType
from .renderer import render_layer, render_layer_to_canvas, get_global_bbox
from .board_shape import build_board_shape

log = logging.getLogger(__name__)

COPPER_TYPES = (LayerType.TOP_COPPER, LayerType.INNER_COPPER,
                LayerType.INNER_PLANE, LayerType.BOT_COPPER)

# Analysis grid: fine enough that a 0.1 mm gap is ≥ 4 px on small boards,
# capped so a large board stays within memory.
_MIN_PIXEL_MM = 0.02
_MAX_GRID_PX = 4000

_IGNORED_NETS = {"", "N/C", "NC", "<no net>"}

_FOUR_CONN = ndimage.generate_binary_structure(2, 1)


# ── data ────────────────────────────────────────────────────────────────────

@dataclass
class CopperLayer:
    info: LayerInfo
    index: int                 # 0 = top of the stack
    name: str                  # "Top", "In1", "Bottom" …
    side: str                  # "top" | "inner" | "bottom"
    labels: np.ndarray         # int32 (H, W); 0 = no copper
    n_labels: int
    comp_of: np.ndarray = None # label → component id (-1 for label 0)


@dataclass
class Component:
    id: int
    nets: List[str] = field(default_factory=list)
    layers: Set[int] = field(default_factory=set)
    holes: int = 0
    bbox: Optional[Tuple[int, int, int, int]] = None   # r0, c0, r1, c1 (px)


@dataclass
class ConnResult:
    layers: List[CopperLayer]
    shape_hw: Tuple[int, int]
    ppm: float                          # pixels per mm
    gmin_x: float
    gmax_y: float
    components: List[Component]
    net_components: Dict[str, List[int]]
    shorts: List[int]                   # component ids
    opens: List[str]                    # net names
    silk_top: Optional[np.ndarray] = None
    silk_bottom: Optional[np.ndarray] = None
    outline: Optional[np.ndarray] = None   # board boundary line (bool)
    board: Optional[np.ndarray] = None     # inside the outline (bool)
    holes: Optional[np.ndarray] = None  # all drilled holes (bool)
    has_net_names: bool = False

    @property
    def pixel_mm(self) -> float:
        return 1.0 / self.ppm

    def component_at(self, layer: int, row: int, col: int, search: int = 4) -> int:
        """Component under a pixel (nearest copper within *search* px), or -1."""
        lab = self.layers[layer].labels
        H, W = lab.shape
        if not (0 <= row < H and 0 <= col < W):
            return -1
        v = lab[row, col]
        if v == 0:
            r0, r1 = max(0, row - search), min(H, row + search + 1)
            c0, c1 = max(0, col - search), min(W, col + search + 1)
            win = lab[r0:r1, c0:c1]
            nz = np.argwhere(win > 0)
            if not len(nz):
                return -1
            d = ((nz - [row - r0, col - c0]) ** 2).sum(axis=1)
            rr, cc = nz[int(d.argmin())]
            v = win[rr, cc]
        return int(self.layers[layer].comp_of[v])


# ── Gerber net attributes ───────────────────────────────────────────────────

_TOKEN = re.compile(r"%[^%]*%|[^%*]*\*", re.S)
_WORD = re.compile(r"([GDXYIJ])([+-]?[\d.]+)")


def parse_net_points(path: str) -> List[Tuple[str, List[Tuple[float, float]]]]:
    """(net, sample points in mm) for every net-tagged object in a copper
    Gerber: flash centres, stroke end/mid points, region vertices.
    Understands both %TO.N,…*% and KiCad's "G04 #@! TO.N,…" comment form."""
    with open(path, "r", errors="ignore") as f:
        text = f.read()

    int_d, dec_d, zero, scale = 4, 6, "L", 1.0
    net: Optional[str] = None
    x = y = 0.0
    interp = 1
    in_region = False
    region_pts: List[Tuple[float, float]] = []
    out: List[Tuple[str, List[Tuple[float, float]]]] = []

    def parse_c(s: str) -> float:
        neg = s.startswith("-")
        s = s.lstrip("+-")
        if "." in s:
            v = float(s)
        else:
            if zero == "T":
                s = s.ljust(int_d + dec_d, "0")
            v = int(s or "0") / 10 ** dec_d
        return (-v if neg else v) * scale

    def attr(body: str):
        nonlocal net
        body = body.strip()
        if body.startswith("TO.N,"):
            net = body[5:].split(",")[0].strip()
        elif body == "TD" or body.startswith("TD.N") or body.startswith("TD,"):
            net = None

    for tok in _TOKEN.findall(text):
        if tok.startswith("%"):
            inner = tok.strip("%").strip().rstrip("*")
            m = re.match(r"FS([LTD]?)A?X(\d)(\d)Y\d\d", inner)
            if m:
                zero = m.group(1) or "L"
                int_d, dec_d = int(m.group(2)), int(m.group(3))
            elif inner.startswith("MOIN"):
                scale = 25.4
            elif inner.startswith("MOMM"):
                scale = 1.0
            elif inner.startswith(("TO", "TD")):
                attr(inner)
            continue

        cmd = tok[:-1].strip()
        if cmd.startswith("G04"):
            m = re.match(r"G04\s*#@!\s*(T[OD].*)$", cmd)
            if m:
                attr(m.group(1))
            continue
        if cmd == "G36" or cmd.endswith("G36"):
            in_region, region_pts = True, []
            continue
        if cmd == "G37" or cmd.endswith("G37"):
            if net is not None and region_pts:
                out.append((net, region_pts))
            in_region, region_pts = False, []
            continue

        d = None
        nx, ny = x, y
        for k, val in _WORD.findall(cmd):
            if k == "G" and val.lstrip("0") in ("1", "2", "3"):
                interp = int(val)
            elif k == "D":
                d = int(val)
            elif k == "X":
                nx = parse_c(val)
            elif k == "Y":
                ny = parse_c(val)
        if d is None and ("X" in cmd or "Y" in cmd) and not cmd.startswith("G"):
            d = 1   # deprecated modal D01
        if in_region:
            if d in (1, 2):
                region_pts.append((nx, ny))
        elif net is not None:
            if d == 3:
                out.append((net, [(nx, ny)]))
            elif d == 1:
                pts = [(x, y), (nx, ny)]
                if interp == 1:
                    pts.append(((x + nx) / 2, (y + ny) / 2))
                out.append((net, pts))
        if d in (1, 2, 3):
            x, y = nx, ny
    return out


# ── layer stack ─────────────────────────────────────────────────────────────

def _stack_position(info: LayerInfo) -> Optional[int]:
    """L-number from %TF.FileFunction,Copper,L<n>,…  (1 = top)."""
    try:
        with open(info.path, "r", errors="ignore") as f:
            head = f.read(4096)
    except OSError:
        return None
    m = re.search(r"FileFunction,Copper,L(\d+)", head)
    return int(m.group(1)) if m else None


def _is_negative(info: LayerInfo) -> bool:
    try:
        with open(info.path, "r", errors="ignore") as f:
            head = f.read(4096)
    except OSError:
        return False
    return "FilePolarity,Negative" in head or "%IPNEG*%" in head


def order_copper_layers(layers: Sequence[LayerInfo]) -> List[LayerInfo]:
    cu = [l for l in layers if l.layer_type in COPPER_TYPES]
    pos = {id(l): _stack_position(l) for l in cu}

    def key(l: LayerInfo):
        if pos[id(l)] is not None:
            return (0, pos[id(l)], l.filename)
        rank = {LayerType.TOP_COPPER: 0, LayerType.INNER_COPPER: 1,
                LayerType.INNER_PLANE: 2, LayerType.BOT_COPPER: 3}[l.layer_type]
        m = re.search(r"(\d+)", l.extension + l.filename)
        return (1, rank, int(m.group(1)) if m else 0, l.filename)

    return sorted(cu, key=key)


def _layer_names(ordered: List[LayerInfo]) -> List[Tuple[str, str]]:
    n = len(ordered)
    out = []
    for i, l in enumerate(ordered):
        if i == 0:
            out.append(("Top", "top"))
        elif i == n - 1:
            out.append(("Bottom", "bottom"))
        else:
            out.append((f"In{i}", "inner"))
    return out


def _span(hole, n_layers: int) -> Tuple[int, int]:
    """Copper layer index range a hole connects (DRR layer names; default through)."""
    def idx(name: str) -> Optional[int]:
        s = (name or "").lower()
        if "top" in s:
            return 0
        if "bottom" in s or "bot" == s:
            return n_layers - 1
        m = re.search(r"(?:int|in|mid)\s*(\d+)", s)
        if m:
            return min(n_layers - 2, max(1, int(m.group(1))))
        return None
    a, b = idx(hole.layer_from), idx(hole.layer_to)
    if a is None or b is None:
        return 0, n_layers - 1
    return min(a, b), max(a, b)


# ── analysis ────────────────────────────────────────────────────────────────

class _UF:
    def __init__(self, n: int):
        self.p = list(range(n))

    def find(self, a: int) -> int:
        p = self.p
        while p[a] != a:
            p[a] = p[p[a]]
            a = p[a]
        return a

    def union(self, a: int, b: int):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def choose_dpi(bbox: Tuple[float, float, float, float]) -> float:
    """Grid resolution: ≤ _MIN_PIXEL_MM per pixel, ≤ _MAX_GRID_PX on the long side."""
    x0, x1, y0, y1 = bbox
    longest = max(x1 - x0, y1 - y0, 1.0)
    return 25.4 / max(_MIN_PIXEL_MM, longest / _MAX_GRID_PX)


def analyse(layers: Sequence[LayerInfo], holes, rendered_2d: Sequence = (),
            dpi_2d: int = 0, outline_paths: Sequence[str] = (),
            progress: Callable[[int, int, str], None] = lambda *a: None,
            cancelled: Callable[[], bool] = lambda: False) -> Optional[ConnResult]:
    """Trace physical nets.

    *rendered_2d* / *dpi_2d*: the 2D view's layer renders. They fix the
    canvas (so coordinates match the other views), supply silkscreen and
    outline for display, and are reused for copper when they are already
    fine enough; otherwise copper is rasterised again at the analysis grid.
    """
    copper = order_copper_layers(layers)
    if not copper:
        return None
    by_name = {r.info.filename: r for r in rendered_2d}
    silk_top = next((l for l in layers if l.layer_type == LayerType.TOP_SILK), None)
    silk_bot = next((l for l in layers if l.layer_type == LayerType.BOT_SILK), None)
    outline = next((l for l in layers if l.layer_type == LayerType.BOARD_OUTLINE), None)

    if rendered_2d:
        bbox = get_global_bbox(list(rendered_2d))
    else:
        probe = [r for r in (render_layer(l, 100) for l in copper) if r]
        if not probe:
            return None
        bbox = get_global_bbox(probe)
    gx0, gx1, gy0, gy1 = bbox

    target = choose_dpi(bbox)
    reuse = (bool(rendered_2d) and dpi_2d >= target * 0.95
             and all(l.filename in by_name for l in copper))
    dpi = float(dpi_2d) if reuse else target
    ppm = dpi / 25.4

    steps = (0 if reuse else 1) + 3
    step = 0
    copper_rl = {}
    if reuse:
        for l in copper:
            copper_rl[id(l)] = by_name[l.filename]
    else:
        if cancelled():
            return None
        step += 1
        progress(step, steps,
                 f"Rasterising {len(copper)} copper layers at {dpi:.0f} dpi (in parallel)…")
        from .render_pool import render_many
        for l, rl in zip(copper, render_many(copper, int(round(dpi)))):
            if rl is not None:
                copper_rl[id(l)] = rl
        if cancelled():
            return None
    if not copper_rl:
        return None

    def to_canvas(rl) -> Optional[np.ndarray]:
        if rl is None:
            return None
        img = render_layer_to_canvas(rl, gx0, gx1, gy0, gy1, dpi)
        return np.asarray(img)[:, :, 3] >= 128

    first = to_canvas(next(iter(copper_rl.values())))
    H, W = first.shape

    shape = (build_board_shape(outline_paths, holes, gx0, gy0, gx1 - gx0, gy1 - gy0)
             if outline_paths else None)
    board = shape.board_mask((H, W), ppm, cut_holes=False) if shape is not None else None
    # Crisp board boundary drawn from the exact outline geometry
    edge = _outline_lines(shape, (H, W), ppm) if shape is not None else None

    step += 1
    progress(step, steps, "Tracing copper islands…")
    names = _layer_names(copper)
    cl: List[CopperLayer] = []
    for i, l in enumerate(copper):
        mask = to_canvas(copper_rl.get(id(l)))
        if mask is None:
            mask = np.zeros((H, W), dtype=bool)
        if _is_negative(l):
            mask = (board if board is not None else np.ones_like(mask)) & ~mask
        labels, n = ndimage.label(mask, structure=_FOUR_CONN)
        cl.append(CopperLayer(l, i, names[i][0], names[i][1], labels.astype(np.int32), int(n)))

    # node ids: offset[layer] + label  (label 0 unused)
    offsets = np.cumsum([0] + [c.n_labels + 1 for c in cl])
    uf = _UF(int(offsets[-1]))

    def px(x_mm: float, y_mm: float) -> Tuple[int, int]:
        return int(round((gy1 - y_mm) * ppm)), int(round((x_mm - gx0) * ppm))

    # plated holes tie layers together
    step += 1
    progress(step, steps, "Joining layers through plated holes…")
    hole_mask = np.zeros((H, W), dtype=bool)
    hole_hits: List[Tuple[int, Set[int]]] = []   # (node, …) per hole
    n_layers = len(cl)
    for h in holes or []:
        r, c = px(h.x_mm, h.y_mm)
        rad = max(1, int(math.ceil(h.diameter_mm / 2 * ppm)))
        r0, r1 = max(0, r - rad - 1), min(H, r + rad + 2)
        c0, c1 = max(0, c - rad - 1), min(W, c + rad + 2)
        if r0 >= r1 or c0 >= c1:
            continue
        yy, xx = np.ogrid[r0:r1, c0:c1]
        disc = (yy - r) ** 2 + (xx - c) ** 2 <= (rad + 1) ** 2
        hole_mask[r0:r1, c0:c1] |= (yy - r) ** 2 + (xx - c) ** 2 <= rad ** 2
        if not h.plated:
            continue
        lo, hi = _span(h, n_layers)
        nodes = []
        for li in range(lo, hi + 1):
            labs = np.unique(cl[li].labels[r0:r1, c0:c1][disc])
            nodes += [int(offsets[li] + v) for v in labs if v]
        for a in nodes[1:]:
            uf.union(nodes[0], a)
        if nodes:
            hole_hits.append((nodes[0], set()))

    # components
    root_id: Dict[int, int] = {}
    comps: List[Component] = []
    for li, layer in enumerate(cl):
        comp_of = np.full(layer.n_labels + 1, -1, dtype=np.int32)
        slices = ndimage.find_objects(layer.labels)
        for v in range(1, layer.n_labels + 1):
            root = uf.find(int(offsets[li] + v))
            cid = root_id.get(root)
            if cid is None:
                cid = root_id[root] = len(comps)
                comps.append(Component(cid))
            comp_of[v] = cid
            comp = comps[cid]
            comp.layers.add(li)
            sl = slices[v - 1]
            if sl is not None:
                b = (sl[0].start, sl[1].start, sl[0].stop, sl[1].stop)
                comp.bbox = b if comp.bbox is None else (
                    min(comp.bbox[0], b[0]), min(comp.bbox[1], b[1]),
                    max(comp.bbox[2], b[2]), max(comp.bbox[3], b[3]))
        layer.comp_of = comp_of
    for node, _ in hole_hits:
        rid = root_id.get(uf.find(node))
        if rid is not None:
            comps[rid].holes += 1

    # net names onto components
    step += 1
    progress(step, steps, "Matching net names…")
    nets_of: Dict[int, Counter] = defaultdict(Counter)
    any_names = False
    for li, layer in enumerate(cl):
        try:
            objs = parse_net_points(layer.info.path)
        except Exception as e:
            log.warning("Net attributes unreadable in %s: %s", layer.info.filename, e)
            continue
        for net, pts in objs:
            if net in _IGNORED_NETS:
                continue
            any_names = True
            for (x, y) in pts:
                r, c = px(x, y)
                v = _label_near(layer.labels, r, c)
                if v:
                    nets_of[int(layer.comp_of[v])][net] += 1
                    break

    net_components: Dict[str, List[int]] = defaultdict(list)
    for cid, counter in nets_of.items():
        comps[cid].nets = sorted(counter)
        for net in counter:
            net_components[net].append(cid)

    shorts = sorted((c.id for c in comps if len(c.nets) > 1),
                    key=lambda i: -len(comps[i].nets))
    opens = sorted(n for n, cs in net_components.items() if len(cs) > 1)

    def mask_of(l):
        return to_canvas(by_name.get(l.filename)) if l is not None else None

    return ConnResult(
        layers=cl, shape_hw=(H, W), ppm=ppm, gmin_x=gx0, gmax_y=gy1,
        components=comps, net_components=dict(net_components),
        shorts=shorts, opens=opens,
        silk_top=mask_of(silk_top), silk_bottom=mask_of(silk_bot),
        outline=edge if edge is not None else mask_of(outline), board=board,
        holes=hole_mask, has_net_names=any_names,
    )


def _outline_lines(shape, shape_hw, ppm: float) -> np.ndarray:
    """Board outline loops as a ~0.08 mm (≥ 2 px) line mask."""
    from PIL import Image, ImageDraw
    H, W = shape_hw
    img = Image.new("L", (W, H), 0)
    dr = ImageDraw.Draw(img)
    width = max(2, int(round(0.08 * ppm)))
    for loop in shape.loops:
        pts = [(x * ppm, (shape.height - y) * ppm) for x, y in loop]
        dr.line(pts + [pts[0]], fill=1, width=width, joint="curve")
    return np.asarray(img, dtype=bool)


def _label_near(labels: np.ndarray, r: int, c: int, radius: int = 2) -> int:
    H, W = labels.shape
    if 0 <= r < H and 0 <= c < W and labels[r, c]:
        return int(labels[r, c])
    win = labels[max(0, r - radius):r + radius + 1, max(0, c - radius):c + radius + 1]
    nz = win[win > 0]
    if nz.size:
        return int(np.bincount(nz).argmax())
    return 0
