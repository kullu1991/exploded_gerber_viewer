"""Every graphical object in the Gerber layers, with its Gerber X2 attributes.

Used for click-to-inspect (what is under the cursor: pad, track, arc, pour,
its size, net, part and pin) and to find each part's pads, which give the
part outlines when a placement file is loaded.

Understood: FS / MO, aperture definitions (C, R, O, P and macros), D01 / D02 /
D03, linear and circular interpolation, regions (G36 / G37), polarity (LP),
aperture attributes (TA.AperFunction) and object attributes (TO.N net,
TO.P part + pin, TO.C part, TO.CVal / TO.CFtp / … part characteristics), in
both the %…*% and KiCad's "G04 #@! …" comment form. Step-and-repeat and
image transformations (LR / LM / LS) are not applied.

No Qt in here: parsing runs off the UI thread.
"""

import logging
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .gerber_fix import macro_polygons
from .layer_config import LayerInfo, LayerType

log = logging.getLogger(__name__)

Point = Tuple[float, float]

_TOKEN = re.compile(r"%[^%]*%|[^%*]*\*", re.S)
_WORD = re.compile(r"([GDXYIJ])([+-]?[\d.]+)")
_CIRCLE_SEGS = 32
_ARC_STEP_MM = 0.1

COPPER_TYPES = (LayerType.TOP_COPPER, LayerType.INNER_COPPER,
                LayerType.INNER_PLANE, LayerType.BOT_COPPER)


# ── shapes ──────────────────────────────────────────────────────────────────

def _circle(d: float, n: int = _CIRCLE_SEGS) -> List[Point]:
    r = d / 2
    return [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n))
            for i in range(n)]


def _rect(w: float, h: float) -> List[Point]:
    return [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]


def _obround(w: float, h: float) -> List[Point]:
    if abs(w - h) < 1e-9:
        return _circle(w)
    pts: List[Point] = []
    if w > h:                       # round ends left / right
        r, c = h / 2, w / 2 - h / 2
        for i in range(17):
            a = -math.pi / 2 + math.pi * i / 16
            pts.append((c + r * math.cos(a), r * math.sin(a)))
        for i in range(17):
            a = math.pi / 2 + math.pi * i / 16
            pts.append((-c + r * math.cos(a), r * math.sin(a)))
    else:                           # round ends top / bottom
        r, c = w / 2, h / 2 - w / 2
        for i in range(17):
            a = math.pi * i / 16
            pts.append((r * math.cos(a), c + r * math.sin(a)))
        for i in range(17):
            a = math.pi + math.pi * i / 16
            pts.append((r * math.cos(a), -c + r * math.sin(a)))
    return pts


def _polygon(d: float, n: int, rot: float) -> List[Point]:
    n = max(3, n)
    return [(d / 2 * math.cos(math.radians(rot) + 2 * math.pi * i / n),
             d / 2 * math.sin(math.radians(rot) + 2 * math.pi * i / n)) for i in range(n)]


def point_in_poly(x: float, y: float, poly) -> bool:
    """Even-odd point-in-polygon test."""
    p = np.asarray(poly, dtype=float)
    if len(p) < 3:
        return False
    xs, ys = p[:, 0], p[:, 1]
    xj, yj = np.roll(xs, 1), np.roll(ys, 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        cross = (ys > y) != (yj > y)
        xint = (xj - xs) * (y - ys) / (yj - ys) + xs
    return bool(np.count_nonzero(cross & (x < xint)) & 1)


def dist_to_polyline(x: float, y: float, pts, closed: bool = False) -> float:
    p = np.asarray(pts, dtype=float)
    if closed and len(p) > 2:
        p = np.vstack([p, p[:1]])
    if len(p) == 1:
        return float(math.hypot(p[0, 0] - x, p[0, 1] - y))
    a, b = p[:-1], p[1:]
    ab = b - a
    ap = np.array([x, y]) - a
    ll = (ab * ab).sum(axis=1)
    t = np.clip(np.where(ll > 0, (ap * ab).sum(axis=1) / np.where(ll > 0, ll, 1), 0), 0, 1)
    d = a + ab * t[:, None] - [x, y]
    return float(np.sqrt((d * d).sum(axis=1)).min())


# ── objects ─────────────────────────────────────────────────────────────────

class Aperture:
    __slots__ = ("code", "kind", "params", "polys", "w", "h", "func", "macro")

    def __init__(self, code, kind, params, polys, func, macro=""):
        self.code, self.kind, self.params = code, kind, params
        self.polys: List[List[Point]] = polys
        self.func: str = func            # TA.AperFunction, e.g. "SMDPad,CuDef"
        self.macro = macro
        xs = [x for poly in polys for x, _ in poly] or [0.0]
        ys = [y for poly in polys for _, y in poly] or [0.0]
        self.w, self.h = max(xs) - min(xs), max(ys) - min(ys)

    def shape_text(self) -> str:
        if self.kind == "C":
            return f"Circle Ø{self.w:.3f} mm"
        if self.kind == "R":
            return f"Rectangle {self.w:.3f} × {self.h:.3f} mm"
        if self.kind == "O":
            return f"Obround {self.w:.3f} × {self.h:.3f} mm"
        if self.kind == "P":
            n = int(self.params[1]) if len(self.params) > 1 else 0
            return f"{n}-sided polygon Ø{self.params[0]:.3f} mm"
        name = self.macro or "custom"
        if name.lower().startswith("roundrect"):
            name = "Rounded rectangle"
        return f"{name} {self.w:.3f} × {self.h:.3f} mm"


class GObj:
    """One flash, track, arc or region."""
    __slots__ = ("kind", "clear", "ap", "x", "y", "pts", "width", "length",
                 "net", "ref", "pin", "pin_func", "func", "bbox")

    def __init__(self, kind: str, clear: bool, ap: Optional[Aperture], attrs: dict):
        self.kind = kind                 # flash | track | arc | region
        self.clear = clear
        self.ap = ap
        self.x = self.y = 0.0
        self.pts = None                  # track/arc: polyline; region: contours
        self.width = 0.0
        self.length = 0.0
        self.net: str = attrs.get("N", "")
        self.ref: str = attrs.get("P_ref", "")
        self.pin: str = attrs.get("P_pin", "")
        self.pin_func: str = attrs.get("P_func", "")
        self.func: str = ap.func if ap is not None else attrs.get("TA_func", "")
        self.bbox = (0.0, 0.0, 0.0, 0.0)

    # geometry ----------------------------------------------------------
    def polygons(self) -> List[List[Point]]:
        """Outline polygons in board mm (flashes and regions)."""
        if self.kind == "flash" and self.ap is not None:
            return [[(self.x + px, self.y + py) for px, py in poly] for poly in self.ap.polys]
        if self.kind == "region":
            return [list(c) for c in self.pts]
        return []

    def centre(self) -> Point:
        if self.kind == "flash":
            return self.x, self.y
        x0, y0, x1, y1 = self.bbox
        return (x0 + x1) / 2, (y0 + y1) / 2

    def hit(self, x: float, y: float, tol: float) -> bool:
        if self.kind == "flash":
            ap = self.ap
            if ap is None:
                return math.hypot(x - self.x, y - self.y) <= tol
            if ap.kind == "C":
                return math.hypot(x - self.x, y - self.y) <= ap.w / 2 + tol
            lx, ly = x - self.x, y - self.y
            for poly in ap.polys:
                if point_in_poly(lx, ly, poly) or (
                        tol > 0 and dist_to_polyline(lx, ly, poly, closed=True) <= tol):
                    return True
            return False
        if self.kind in ("track", "arc"):
            return dist_to_polyline(x, y, self.pts) <= self.width / 2 + tol
        if self.kind == "region":
            inside = False
            for c in self.pts:
                if point_in_poly(x, y, c):
                    inside = not inside
            return inside
        return False


@dataclass
class LayerObjects:
    info: LayerInfo
    objs: List[GObj]
    boxes: np.ndarray = None             # (N, 4) x0, y0, x1, y1

    def __post_init__(self):
        self.boxes = (np.array([o.bbox for o in self.objs], dtype=float)
                      if self.objs else np.zeros((0, 4)))

    def hits(self, x: float, y: float, tol: float = 0.0) -> List[GObj]:
        """Dark objects at (x, y), topmost first. Scanning stops at a clear
        (cut-out) object: whatever lies under it is not visible there."""
        if not len(self.boxes):
            return []
        b = self.boxes
        cand = np.flatnonzero((b[:, 0] - tol <= x) & (x <= b[:, 2] + tol) &
                              (b[:, 1] - tol <= y) & (y <= b[:, 3] + tol))
        out: List[GObj] = []
        for i in cand[::-1]:             # later objects are drawn on top
            o = self.objs[int(i)]
            if o.hit(x, y, tol if not o.clear else 0.0):
                if o.clear:
                    break
                out.append(o)
        return out

    _RANK = {"flash": 0, "track": 1, "arc": 1, "region": 2}

    def hit(self, x: float, y: float, tol: float = 0.0) -> Optional[GObj]:
        """The most specific object at (x, y): a pad over the track running
        into it, a track over the pour around it."""
        hs = self.hits(x, y, tol)
        if not hs:
            return None
        return min(enumerate(hs), key=lambda t: (self._RANK.get(t[1].kind, 3), t[0]))[1]


@dataclass
class BoardObjects:
    layers: Dict[str, LayerObjects] = field(default_factory=dict)        # by filename
    # ref → [(LayerInfo, GObj)] for copper pads (TO.P)
    pads: Dict[str, List[Tuple[LayerInfo, GObj]]] = field(default_factory=dict)
    # ref → {pin: (net, pin function)}
    pins: Dict[str, Dict[str, Tuple[str, str]]] = field(default_factory=dict)
    # ref → {"Val": …, "Ftp": …, "Rot": …, "Mnt": …}  (TO.C… characteristics)
    comp_attrs: Dict[str, Dict[str, str]] = field(default_factory=dict)


# ── parser ──────────────────────────────────────────────────────────────────

def parse_layer(info: LayerInfo, comp_attrs: Optional[Dict[str, Dict[str, str]]] = None
                ) -> LayerObjects:
    with open(info.path, "r", errors="ignore") as f:
        text = f.read()

    int_d, dec_d, zero, scale = 4, 6, "L", 1.0
    macros: Dict[str, List[str]] = {}
    apertures: Dict[int, Aperture] = {}
    ta: Dict[str, str] = {}              # aperture attribute dictionary
    to: Dict[str, str] = {}              # object attribute dictionary
    cur_comp = ""
    cur_ap: Optional[Aperture] = None
    clear = False
    x = y = 0.0
    interp = 1
    last_d = 2
    in_region = False
    contours: List[List[Point]] = []
    contour: List[Point] = []
    objs: List[GObj] = []

    def coord(s: str) -> float:
        neg = s.startswith("-")
        s = s.lstrip("+-")
        if "." in s:
            v = float(s)
        else:
            if zero == "T":
                s = s.ljust(int_d + dec_d, "0")
            v = int(s or "0") / 10 ** dec_d
        return (-v if neg else v) * scale

    def obj_attrs() -> dict:
        a = dict(to)
        a["TA_func"] = ta.get("AperFunction", "")
        return a

    def attribute(body: str):
        nonlocal cur_comp
        body = body.strip().rstrip("*")
        if body.startswith("TA"):
            name, _, val = body[2:].partition(",")
            ta[name.lstrip(".")] = val
        elif body.startswith("TO"):
            name, _, val = body[2:].partition(",")
            name = name.lstrip(".")
            vals = [v.strip() for v in val.split(",")]
            if name == "N":
                to["N"] = vals[0] if vals else ""
            elif name == "P":
                to["P_ref"] = vals[0] if vals else ""
                to["P_pin"] = vals[1] if len(vals) > 1 else ""
                to["P_func"] = vals[2] if len(vals) > 2 else ""
            elif name == "C":
                cur_comp = vals[0] if vals else ""
                to["C"] = cur_comp
            elif name.startswith("C") and comp_attrs is not None and cur_comp:
                comp_attrs.setdefault(cur_comp, {})[name[1:]] = val.strip()
        elif body.startswith("TD"):
            name = body[2:].lstrip(".").strip()
            if not name:
                ta.clear()
                to.clear()
                cur_comp = ""
            elif name == "N":
                to.pop("N", None)
            elif name == "P":
                for k in ("P_ref", "P_pin", "P_func"):
                    to.pop(k, None)
            elif name == "C":
                to.pop("C", None)
                cur_comp = ""
            else:
                ta.pop(name, None)

    def define_aperture(inner: str):
        m = re.match(r"ADD(\d+)([^,]+?)(?:,(.*))?$", inner)
        if not m:
            return
        code, tmpl = int(m.group(1)), m.group(2).strip()
        try:
            params = [float(p) for p in (m.group(3) or "").split("X") if p.strip()]
        except ValueError:
            params = []
        func = ta.get("AperFunction", "")
        sp = [p * scale for p in params]
        if tmpl == "C":
            polys, kind = [_circle(sp[0] if sp else 0.0)], "C"
        elif tmpl == "R":
            polys, kind = [_rect(sp[0], sp[1] if len(sp) > 1 else sp[0])], "R"
        elif tmpl == "O":
            polys, kind = [_obround(sp[0], sp[1] if len(sp) > 1 else sp[0])], "O"
        elif tmpl == "P":
            n = int(params[1]) if len(params) > 1 else 4
            rot = params[2] if len(params) > 2 else 0.0
            polys, kind = [_polygon(sp[0], n, rot)], "P"
            sp = [sp[0], n]
        elif tmpl in macros:
            try:
                polys = [[(px * scale, py * scale) for px, py in poly]
                         for poly in macro_polygons(macros[tmpl], params)]
            except Exception as e:
                log.debug("macro %s not evaluated: %s", tmpl, e)
                polys = []
            kind = "M"
        else:
            polys, kind = [], "M"
        apertures[code] = Aperture(code, kind, sp, polys or [_circle(0.0, 4)], func, tmpl)

    def add(o: GObj, x0, y0, x1, y1):
        o.bbox = (x0, y0, x1, y1)
        objs.append(o)

    def arc_points(x0, y0, x1, y1, i, j, cw: bool) -> List[Point]:
        cx, cy = x0 + i, y0 + j
        r = math.hypot(x0 - cx, y0 - cy)
        a0 = math.atan2(y0 - cy, x0 - cx)
        a1 = math.atan2(y1 - cy, x1 - cx)
        sweep = a1 - a0
        if cw:
            if sweep >= -1e-9:
                sweep -= 2 * math.pi
        elif sweep <= 1e-9:
            sweep += 2 * math.pi
        n = int(min(256, max(4, abs(sweep) * r / _ARC_STEP_MM)))
        return [(cx + r * math.cos(a0 + sweep * k / n), cy + r * math.sin(a0 + sweep * k / n))
                for k in range(n + 1)]

    def close_contour():
        nonlocal contour
        if len(contour) >= 3:
            contours.append(contour)
        contour = []

    for tok in _TOKEN.findall(text):
        if tok.startswith("%"):
            inner = tok.strip("%").strip()
            if inner.startswith("AM"):
                parts = inner[2:].split("*")
                macros[parts[0].strip()] = [p for p in parts[1:] if p.strip()]
                continue
            for stmt in inner.split("*"):
                stmt = stmt.strip()
                if not stmt:
                    continue
                m = re.match(r"FS([LTD]?)A?X(\d)(\d)Y\d\d", stmt)
                if m:
                    zero = m.group(1) or "L"
                    int_d, dec_d = int(m.group(2)), int(m.group(3))
                elif stmt.startswith("MOIN"):
                    scale = 25.4
                elif stmt.startswith("MOMM"):
                    scale = 1.0
                elif stmt.startswith("AD"):
                    define_aperture(stmt)
                elif stmt.startswith("LP"):
                    clear = stmt[2:3] == "C"
                elif stmt.startswith(("TA", "TO", "TD")):
                    attribute(stmt)
            continue

        cmd = tok[:-1].strip()
        if not cmd:
            continue
        if cmd.startswith("G04"):
            m = re.match(r"G04\s*#@!\s*(T[AOD].*)$", cmd)
            if m:
                attribute(m.group(1))
            continue
        if cmd in ("G36", "G37") or cmd.endswith(("G36", "G37")):
            if cmd.endswith("G36"):
                in_region, contours, contour = True, [], []
            else:
                close_contour()
                if contours:
                    o = GObj("region", clear, None, obj_attrs())
                    o.pts = contours
                    allp = [p for c in contours for p in c]
                    xs = [p[0] for p in allp]
                    ys = [p[1] for p in allp]
                    add(o, min(xs), min(ys), max(xs), max(ys))
                in_region, contours, contour = False, [], []
            continue

        d = None
        nx, ny, ii, jj = x, y, 0.0, 0.0
        for k, val in _WORD.findall(cmd):
            if k == "G":
                g = int(float(val))
                if g in (1, 2, 3):
                    interp = g
            elif k == "D":
                d = int(float(val))
            elif k == "X":
                nx = coord(val)
            elif k == "Y":
                ny = coord(val)
            elif k == "I":
                ii = coord(val)
            elif k == "J":
                jj = coord(val)
        if d is not None and d >= 10:
            cur_ap = apertures.get(d)
            continue
        has_xy = "X" in cmd or "Y" in cmd
        if d is None:
            if not has_xy:
                continue
            d = last_d                   # deprecated modal operation code
        last_d = d

        if in_region:
            if d == 2:
                close_contour()
                contour = [(nx, ny)]
            elif d == 1:
                if not contour:
                    contour = [(x, y)]
                if interp == 1:
                    contour.append((nx, ny))
                else:
                    contour.extend(arc_points(x, y, nx, ny, ii, jj, interp == 2)[1:])
        elif d == 3:
            o = GObj("flash", clear, cur_ap, obj_attrs())
            o.x, o.y = nx, ny
            hw = (cur_ap.w / 2 if cur_ap else 0.0)
            hh = (cur_ap.h / 2 if cur_ap else 0.0)
            if cur_ap is not None and cur_ap.polys:
                xs = [px for poly in cur_ap.polys for px, _ in poly]
                ys = [py for poly in cur_ap.polys for _, py in poly]
                add(o, nx + min(xs), ny + min(ys), nx + max(xs), ny + max(ys))
            else:
                add(o, nx - hw, ny - hh, nx + hw, ny + hh)
        elif d == 1:
            w = 0.0
            if cur_ap is not None:
                w = cur_ap.w if cur_ap.kind == "C" else min(cur_ap.w, cur_ap.h)
            if interp == 1:
                o = GObj("track", clear, cur_ap, obj_attrs())
                o.pts = [(x, y), (nx, ny)]
                o.length = math.hypot(nx - x, ny - y)
            else:
                o = GObj("arc", clear, cur_ap, obj_attrs())
                o.pts = arc_points(x, y, nx, ny, ii, jj, interp == 2)
                o.length = sum(math.hypot(b[0] - a[0], b[1] - a[1])
                               for a, b in zip(o.pts, o.pts[1:]))
            o.width = w
            xs = [p[0] for p in o.pts]
            ys = [p[1] for p in o.pts]
            add(o, min(xs) - w / 2, min(ys) - w / 2, max(xs) + w / 2, max(ys) + w / 2)
        if d in (1, 2, 3):
            x, y = nx, ny

    return LayerObjects(info, objs)


def parse_board(layers: Sequence[LayerInfo]) -> BoardObjects:
    """Parse every Gerber (not drill) layer."""
    out = BoardObjects()
    for info in layers:
        if info.layer_type == LayerType.DRILL:
            continue
        try:
            lo = parse_layer(info, out.comp_attrs)
        except Exception as e:
            log.warning("Objects unreadable in %s: %s", info.filename, e)
            continue
        out.layers[info.filename] = lo
        if info.layer_type not in COPPER_TYPES:
            continue
        for o in lo.objs:
            if not o.ref or o.clear or o.kind not in ("flash", "region"):
                continue
            out.pads.setdefault(o.ref, []).append((info, o))
            pins = out.pins.setdefault(o.ref, {})
            if o.pin and (o.pin not in pins or not pins[o.pin][0]):
                pins[o.pin] = (o.net, o.pin_func)
    return out


# ── description for the inspector ───────────────────────────────────────────

_FUNC_NAMES = {
    "SMDPad": "SMD pad", "ComponentPad": "Through-hole pad", "ViaPad": "Via pad",
    "Conductor": "Track", "ConnectorPad": "Edge-connector pad", "WasherPad": "Washer pad",
    "TestPad": "Test pad", "HeatsinkPad": "Heatsink pad", "BGAPad": "BGA pad",
    "FiducialPad": "Fiducial", "CastellatedPad": "Castellated pad",
    "NonConductor": "Non-conductor", "Profile": "Board outline",
    "Material": "Material", "EtchedComponent": "Etched component",
}


def object_kind(obj: GObj, layer_type: LayerType) -> str:
    func = obj.func.split(",")[0] if obj.func else ""
    is_cu = layer_type in COPPER_TYPES
    if layer_type in (LayerType.TOP_MASK, LayerType.BOT_MASK):
        return "Solder-mask opening"
    if layer_type in (LayerType.TOP_PASTE, LayerType.BOT_PASTE):
        return "Paste aperture"
    if layer_type in (LayerType.TOP_SILK, LayerType.BOT_SILK):
        return "Silkscreen"
    if layer_type == LayerType.BOARD_OUTLINE:
        return "Board outline"
    if func in _FUNC_NAMES and (func != "Conductor" or obj.kind != "region"):
        name = _FUNC_NAMES[func]
        if func == "Conductor" and obj.kind == "arc":
            name = "Arc track"
        return name
    if obj.kind == "region":
        return "Copper pour" if is_cu else "Region"
    if obj.kind == "arc":
        return "Arc track" if is_cu else "Arc"
    if obj.kind == "track":
        return "Track" if is_cu else "Line"
    if obj.ref:
        return "Pad"
    return "Pad" if is_cu else "Flash"


def object_rows(obj: GObj) -> List[Tuple[str, str]]:
    """(label, value) rows describing an object's geometry and attributes."""
    rows: List[Tuple[str, str]] = []
    if obj.kind == "flash":
        rows.append(("Shape", obj.ap.shape_text() if obj.ap else "—"))
        rows.append(("Centre", f"X {obj.x:.3f}  Y {obj.y:.3f}"))
    elif obj.kind in ("track", "arc"):
        rows.append(("Width", f"{obj.width:.3f} mm"))
        rows.append(("Length", f"{obj.length:.3f} mm"))
        (x0, y0), (x1, y1) = obj.pts[0], obj.pts[-1]
        rows.append(("From", f"X {x0:.3f}  Y {y0:.3f}"))
        rows.append(("To", f"X {x1:.3f}  Y {y1:.3f}"))
    elif obj.kind == "region":
        x0, y0, x1, y1 = obj.bbox
        n = sum(len(c) for c in obj.pts)
        rows.append(("Extent", f"{x1 - x0:.3f} × {y1 - y0:.3f} mm"))
        rows.append(("Vertices", str(n)))
    if obj.net:
        rows.append(("Net", obj.net))
    if obj.ref:
        pin = f"{obj.ref} pin {obj.pin}" if obj.pin else obj.ref
        if obj.pin_func:
            pin += f" ({obj.pin_func})"
        rows.append(("Part pin", pin))
    if obj.func:
        rows.append(("Function", obj.func.replace(",", ", ")))
    return rows
