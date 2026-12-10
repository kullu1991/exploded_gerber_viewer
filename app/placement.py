"""Pick-and-place (centroid / XY / CPL) files → parts on the board.

Reads the common formats without being told which one it is:
  * KiCad  .csv  (Ref,Val,Package,PosX,PosY,Rot,Side) and ASCII .pos
  * Altium  Pick Place .csv / .txt (preamble lines, Center-X(mm) / Mid X …)
  * EasyEDA / JLCPCB  CPL (Designator, Mid X, Mid Y, Layer, Rotation; "mm"
    or "mil" suffixes; UTF-16 tab-separated)
  * Eagle  .mnt / .mnb (name x y rot value package, no header)
  * anything else with a designator column and X / Y columns

Each part gets an outline: from its copper pads when the Gerbers carry
X2 pad attributes (TO.P), otherwise a size guessed from the package name.
Coordinates are lined up with the Gerbers: by matching parts to their pads
when possible, otherwise by trying the usual origins.

No Qt in here.
"""

import csv
import io
import math
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

Point = Tuple[float, float]

PLACEMENT_EXTS = {".csv", ".txt", ".pos", ".mnt", ".mnb", ".xy", ".tsv", ".cpl", ".pnp"}
_NAME_HINT = re.compile(r"pos|pick|place|centroid|cpl|xy|assembly|insertion|mnt|mnb|p&p|pnp",
                        re.I)


@dataclass
class Part:
    ref: str
    x: float                       # board mm, Gerber coordinates (after alignment)
    y: float
    rot: float = 0.0               # degrees, as in the file
    side: str = "top"              # "top" | "bottom"
    value: str = ""
    package: str = ""
    # outline: rotated rectangle (centre, size along the part's own axes, angle)
    cx: float = 0.0
    cy: float = 0.0
    w: float = 1.0
    h: float = 1.0
    angle: float = 0.0             # outline rotation, degrees CCW
    height: float = 1.0            # guessed body height for 3D, mm
    body_w: float = 1.0            # 3D body size, mm
    body_h: float = 1.0
    pin1: Optional[Point] = None   # pin-1 pad centre, if known
    has_pads: bool = False

    def polygon(self) -> List[Point]:
        c, s = math.cos(math.radians(self.angle)), math.sin(math.radians(self.angle))
        out = []
        for dx, dy in ((-self.w / 2, -self.h / 2), (self.w / 2, -self.h / 2),
                       (self.w / 2, self.h / 2), (-self.w / 2, self.h / 2)):
            out.append((self.cx + dx * c - dy * s, self.cy + dx * s + dy * c))
        return out

    def contains(self, x: float, y: float) -> bool:
        c, s = math.cos(math.radians(-self.angle)), math.sin(math.radians(-self.angle))
        dx, dy = x - self.cx, y - self.cy
        lx, ly = dx * c - dy * s, dx * s + dy * c
        return abs(lx) <= self.w / 2 and abs(ly) <= self.h / 2


@dataclass
class Placement:
    parts: List[Part] = field(default_factory=list)
    sources: List[str] = field(default_factory=list)     # file names, or "Gerber X2"
    alignment: str = ""                                   # how coordinates were matched
    warnings: List[str] = field(default_factory=list)

    def by_ref(self) -> Dict[str, Part]:
        return {p.ref: p for p in self.parts}

    def count(self, side: str) -> int:
        return sum(1 for p in self.parts if p.side == side)


# ── file reading ────────────────────────────────────────────────────────────

def _read_text(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read(8 << 20)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="ignore")
    if len(raw) > 4 and raw[1:2] == b"\x00" and raw[3:4] == b"\x00":
        return raw.decode("utf-16-le", errors="ignore")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="ignore")


def _norm(h: str) -> Tuple[str, str]:
    """Header cell → (key, unit hint)."""
    h = h.strip().strip('"').strip()
    unit = ""
    m = re.search(r"\((mm|mil|mils|in|inch|inches)\)", h, re.I)
    if m:
        unit = m.group(1).lower()
        h = h[:m.start()] + h[m.end():]
    return re.sub(r"[^a-z0-9]", "", h.lower()), unit


_REF_KEYS = ("designator", "ref", "refdes", "reference", "referencedesignator", "partname",
             "component", "name", "part", "refdesignator")
_X_KEYS = ("centerx", "midx", "posx", "x", "locationx", "positionx", "cx", "centroidx",
           "refx", "padx")
_Y_KEYS = ("centery", "midy", "posy", "y", "locationy", "positiony", "cy", "centroidy",
           "refy", "pady")
_ROT_KEYS = ("rotation", "rot", "angle", "orientation", "rotate")
_SIDE_KEYS = ("side", "layer", "tb", "topbottom", "mountside", "placement", "mirror")
_VAL_KEYS = ("value", "val", "comment", "partvalue")
_PKG_KEYS = ("package", "footprint", "pattern", "fpt", "case", "packagename")


def _pick(cols: Dict[str, int], keys: Sequence[str]) -> Optional[int]:
    for k in keys:
        if k in cols:
            return cols[k]
    return None


def _unit_scale(unit: str) -> float:
    unit = (unit or "").lower()
    if unit.startswith("mil"):
        return 0.0254
    if unit.startswith("in"):
        return 25.4
    return 1.0


def _num(s: str, default_scale: float) -> Optional[float]:
    s = (s or "").strip().strip('"').strip()
    m = re.match(r"^([+-]?\d+(?:[.,]\d+)?|[+-]?[.,]\d+)\s*([a-zA-Z]*)$", s)
    if not m:
        m2 = re.search(r"[+-]?\d+(?:\.\d+)?", s)
        if not m2:
            return None
        return float(m2.group(0)) * default_scale
    v = float(m.group(1).replace(",", "."))
    suf = m.group(2).lower()
    if suf in ("mm",):
        return v
    if suf in ("mil", "mils"):
        return v * 0.0254
    if suf in ("in", "inch"):
        return v * 25.4
    return v * default_scale


def _side(s: str) -> str:
    s = (s or "").strip().strip('"').lower()
    if s.startswith(("b", "bot")) or "bottom" in s or s in ("yes", "y", "mirrored", "2"):
        return "bottom"
    return "top"


def _file_unit(text: str) -> str:
    head = text[:2000].lower()
    m = re.search(r"unit[s]?\s*(?:used)?\s*[:=]\s*(mm|mils?|inch(?:es)?|in)\b", head)
    return m.group(1) if m else ""


def _split(line: str, delim: Optional[str]) -> List[str]:
    if delim is None:
        return next(csv.reader(io.StringIO(line), delimiter=" ", skipinitialspace=True), [])
    return next(csv.reader(io.StringIO(line), delimiter=delim), [])


def parse_placement_file(path: str) -> List[Part]:
    """Parts from one placement file ([] when it isn't one)."""
    text = _read_text(path)
    lines = [l.rstrip("\r\n") for l in text.splitlines()]
    file_scale = _unit_scale(_file_unit(text))
    name = os.path.basename(path).lower()
    default_side = "bottom" if (name.endswith(".mnb") or re.search(r"(bot|bottom)", name)) \
        else "top"

    # find the header row
    header_i, delim, cols, units = None, None, {}, {}
    for i, line in enumerate(lines[:80]):
        raw = line.lstrip("#").strip()
        if not raw:
            continue
        for d in ("\t", ",", ";", None):
            if d is not None and d not in raw:
                continue
            cells = _split(raw, d)
            keys = [_norm(c) for c in cells]
            idx = {k: j for j, (k, _) in enumerate(keys) if k}
            if _pick(idx, _REF_KEYS) is not None and _pick(idx, _X_KEYS) is not None \
                    and _pick(idx, _Y_KEYS) is not None:
                header_i, delim, cols = i, d, idx
                units = {j: u for j, (_, u) in enumerate(keys)}
                break
        if header_i is not None:
            break

    parts: List[Part] = []
    if header_i is None:
        return _parse_headerless(lines, file_scale, default_side)

    ci = {k: _pick(cols, keys) for k, keys in (
        ("ref", _REF_KEYS), ("x", _X_KEYS), ("y", _Y_KEYS), ("rot", _ROT_KEYS),
        ("side", _SIDE_KEYS), ("val", _VAL_KEYS), ("pkg", _PKG_KEYS))}
    xs = _unit_scale(units.get(ci["x"], "")) if units.get(ci["x"]) else file_scale
    ys = _unit_scale(units.get(ci["y"], "")) if units.get(ci["y"]) else file_scale

    def cell(cells, key):
        j = ci[key]
        return cells[j].strip().strip('"').strip() if j is not None and j < len(cells) else ""

    for line in lines[header_i + 1:]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        cells = _split(line.strip(), delim)
        ref = cell(cells, "ref")
        x, y = _num(cell(cells, "x"), xs), _num(cell(cells, "y"), ys)
        if not ref or x is None or y is None:
            continue
        rot = _num(cell(cells, "rot"), 1.0) or 0.0
        side = _side(cell(cells, "side")) if ci["side"] is not None else default_side
        parts.append(Part(ref=ref, x=x, y=y, rot=rot, side=side,
                          value=cell(cells, "val"), package=cell(cells, "pkg")))
    return parts


def _parse_headerless(lines: List[str], scale: float, side: str) -> List[Part]:
    """Eagle .mnt / .mnb: name x y rot value package (whitespace separated)."""
    parts = []
    for line in lines:
        cells = _split(line.strip(), None)
        if len(cells) < 4 or line.lstrip().startswith(("#", ";", "*")):
            continue
        try:
            x, y, rot = float(cells[1]), float(cells[2]), float(cells[3])
        except ValueError:
            continue
        parts.append(Part(ref=cells[0], x=x * scale, y=y * scale, rot=rot, side=side,
                          value=cells[4] if len(cells) > 4 else "",
                          package=cells[5] if len(cells) > 5 else ""))
    # a few coincidental number rows are not a placement file
    return parts if len(parts) >= 2 else []


def find_placement_files(root: str) -> List[str]:
    """Likely placement files inside an extracted archive."""
    out = []
    for dirpath, _, files in os.walk(root):
        for f in sorted(files):
            ext = os.path.splitext(f)[1].lower()
            if ext not in PLACEMENT_EXTS:
                continue
            if ext in (".csv", ".txt", ".tsv") and not _NAME_HINT.search(f):
                continue
            out.append(os.path.join(dirpath, f))
    return out


def read_placement(paths: Sequence[str]) -> Placement:
    """Merge parts from one or more files (first occurrence of a ref wins:
    an 'all' file plus 'top' / 'bottom' files don't duplicate parts)."""
    pl = Placement()
    seen = set()
    for p in paths:
        try:
            parts = parse_placement_file(p)
        except Exception as e:
            pl.warnings.append(f"{os.path.basename(p)}: {e}")
            continue
        if not parts:
            continue
        pl.sources.append(os.path.basename(p))
        for part in parts:
            if part.ref not in seen:
                seen.add(part.ref)
                pl.parts.append(part)
    return pl


# ── parts from Gerber X2 pads alone ─────────────────────────────────────────

def parts_from_pads(objects) -> Placement:
    """No placement file: one part per reference designator found on the
    copper pads (TO.P), at the centre of its pads."""
    from .layer_config import LayerType
    pl = Placement(sources=["Gerber X2 pad attributes"], alignment="from pads")
    for ref, pads in sorted(objects.pads.items(), key=lambda kv: _ref_key(kv[0])):
        pts = np.array([p for _, o in pads for poly in o.polygons() for p in poly])
        if not len(pts):
            continue
        sides = {info.layer_type for info, _ in pads}
        side = "bottom" if sides == {LayerType.BOT_COPPER} else "top"
        attrs = objects.comp_attrs.get(ref, {})
        cx = (pts[:, 0].min() + pts[:, 0].max()) / 2
        cy = (pts[:, 1].min() + pts[:, 1].max()) / 2
        try:
            rot = float(attrs.get("Rot", 0) or 0)
        except ValueError:
            rot = 0.0
        pl.parts.append(Part(ref=ref, x=cx, y=cy, rot=rot, side=side,
                             value=attrs.get("Val", ""), package=attrs.get("Ftp", "")))
    return pl


def _ref_key(ref: str):
    m = re.match(r"([A-Za-z_]*)(\d*)(.*)", ref)
    return (m.group(1).upper(), int(m.group(2)) if m.group(2) else 0, m.group(3))


# ── alignment ───────────────────────────────────────────────────────────────

def _pad_centres(objects, parts: List[Part]) -> Dict[str, Point]:
    out = {}
    for p in parts:
        pads = objects.pads.get(p.ref) if objects is not None else None
        if not pads:
            continue
        pts = np.array([o.centre() for _, o in pads])
        out[p.ref] = (float((pts[:, 0].min() + pts[:, 0].max()) / 2),
                      float((pts[:, 1].min() + pts[:, 1].max()) / 2))
    return out


def align(pl: Placement, objects, bbox: Tuple[float, float, float, float]) -> None:
    """Move part coordinates onto the Gerber coordinates, in place.

    1. Parts whose pads are known: try the usual transforms (as is, Y
       flipped, X mirrored for bottom parts) and take the median offset of the
       one that fits best.
    2. Otherwise: as is, or relative to the board's lower-left corner,
       whichever puts more parts on the board.
    """
    if not pl.parts or pl.alignment == "from pads":
        return
    pads = _pad_centres(objects, pl.parts)
    gx0, gx1, gy0, gy1 = bbox

    transforms = {
        "as is":           lambda p: (p.x, p.y),
        "Y flipped":       lambda p: (p.x, -p.y),
    }
    if len(pads) >= 3:
        best = None
        for name, fn in transforms.items():
            d = np.array([[pads[p.ref][0] - fn(p)[0], pads[p.ref][1] - fn(p)[1]]
                          for p in pl.parts if p.ref in pads])
            off = np.median(d, axis=0)
            resid = np.hypot(*(d - off).T)
            score = float(np.median(resid))
            if best is None or score < best[0]:
                best = (score, name, fn, off)
        score, name, fn, off = best
        if score < 1.0:
            for p in pl.parts:
                x, y = fn(p)
                p.x, p.y = x + off[0], y + off[1]
            shift = math.hypot(*off)
            how = f"matched to pads of {len(pads)} parts"
            if name != "as is":
                how += f", {name}"
            if shift > 0.01:
                how += f", shifted {off[0]:+.2f}, {off[1]:+.2f} mm"
            pl.alignment = how
            return
        pl.warnings.append("Parts don't line up with their pads; check the file's origin.")

    def on_board(pts) -> float:
        a = np.asarray(pts)
        return float(np.mean((a[:, 0] >= gx0 - 1) & (a[:, 0] <= gx1 + 1) &
                             (a[:, 1] >= gy0 - 1) & (a[:, 1] <= gy1 + 1)))

    cands = {
        "as is": [(p.x, p.y) for p in pl.parts],
        "from the board's lower-left corner": [(p.x + gx0, p.y + gy0) for p in pl.parts],
        "Y flipped": [(p.x, -p.y) for p in pl.parts],
    }
    name, pts = max(cands.items(), key=lambda kv: on_board(kv[1]))
    for p, (x, y) in zip(pl.parts, pts):
        p.x, p.y = x, y
    frac = on_board(pts)
    pl.alignment = f"coordinates {name}"
    if frac < 0.5:
        pl.warnings.append(f"Only {frac * 100:.0f}% of parts fall on the board; "
                           "the file may use a different origin.")


# ── outlines and 3D sizes ───────────────────────────────────────────────────

# chip sizes (imperial code → length, width, height mm)
_CHIP = {
    "01005": (0.4, 0.2, 0.13), "0201": (0.6, 0.3, 0.25), "0402": (1.0, 0.5, 0.35),
    "0603": (1.6, 0.8, 0.45), "0805": (2.0, 1.25, 0.6), "1206": (3.2, 1.6, 0.6),
    "1210": (3.2, 2.5, 0.6), "1812": (4.5, 3.2, 1.0), "2010": (5.0, 2.5, 0.6),
    "2512": (6.3, 3.2, 0.6),
}
_METRIC = {"1005": "0402", "1608": "0603", "2012": "0805", "3216": "1206", "3225": "1210",
           "0603": "0201", "0402": "01005", "4532": "1812", "5025": "2010", "6332": "2512"}

_HEIGHTS = [
    (r"sot-?23|sot-?323|sc-?70|sot-?363", 1.1), (r"sot-?223", 1.7), (r"sod", 1.0),
    (r"to-?252|dpak", 2.3), (r"to-?263|d2pak", 4.5), (r"to-?220", 9.0), (r"to-?92", 5.0),
    (r"qfn|dfn|son|lga|wson|vqfn|uqfn", 0.85), (r"bga", 1.2), (r"qfp|lqfp|tqfp", 1.4),
    (r"tssop|msop|ssop|vssop", 1.1), (r"soic|so-?\d|sop", 1.6), (r"dip|pdip", 4.0),
    (r"led|ws2812|sk6812|plcc", 0.8), (r"crystal|xtal|osc", 0.9), (r"usb", 3.2),
    (r"fpc|ffc", 2.0), (r"pinheader|pin_header|header|idc", 8.5), (r"jst|molex|connector|conn", 5.0),
    (r"cp_elec|elec|electrolytic", 5.5), (r"button|switch|sw_|tact", 3.5),
    (r"inductor|_l_|choke", 1.2), (r"antenna|rfeca|ant", 0.6),
]


def _chip(package: str) -> Optional[Tuple[float, float, float]]:
    s = package.lower()
    m = re.search(r"(\d{4})metric", s)
    if m and m.group(1) in _METRIC:
        return _CHIP[_METRIC[m.group(1)]]
    m = re.search(r"(?<!\d)(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?!\d)", s)
    if m:
        return _CHIP[m.group(1)]
    return None


def _guess_height(package: str, ref: str) -> float:
    chip = _chip(package)
    if chip:
        return chip[2]
    s = package.lower()
    for pat, h in _HEIGHTS:
        if re.search(pat, s):
            return h
    prefix = re.match(r"[A-Za-z]*", ref).group(0).upper()
    return {"C": 0.6, "R": 0.4, "L": 1.0, "D": 1.0, "LED": 0.8, "U": 1.2, "IC": 1.2,
            "Q": 1.1, "J": 4.0, "P": 4.0, "CN": 4.0, "Y": 0.9, "X": 0.9, "SW": 3.5,
            "TP": 0.05, "FID": 0.02, "MH": 0.0, "H": 0.0}.get(prefix, 1.0)


def _package_size(package: str) -> Optional[Tuple[float, float]]:
    chip = _chip(package)
    if chip:
        return chip[0], chip[1]
    m = re.search(r"(\d+(?:\.\d+)?)\s*x\s*(\d+(?:\.\d+)?)\s*mm", package.lower())
    if m:
        return float(m.group(1)), float(m.group(2))
    return None


def _rotated_box(pts: np.ndarray, angle: float) -> Tuple[float, float, float, float]:
    """(cx, cy, w, h) of the box around pts, aligned to *angle* (degrees)."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    lx = pts[:, 0] * c + pts[:, 1] * s
    ly = -pts[:, 0] * s + pts[:, 1] * c
    mx, my = (lx.min() + lx.max()) / 2, (ly.min() + ly.max()) / 2
    return mx * c - my * s, mx * s + my * c, lx.max() - lx.min(), ly.max() - ly.min()


def build_outlines(pl: Placement, objects) -> None:
    """Fill in each part's outline, pin-1 mark and 3D body, in place."""
    margin = 0.15
    for p in pl.parts:
        pads = objects.pads.get(p.ref) if objects is not None else None
        p.height = _guess_height(p.package, p.ref)
        pkg = _package_size(p.package)
        if pads:
            pts = np.array([pt for _, o in pads for poly in o.polygons() for pt in poly])
        else:
            pts = None
        if pts is not None and len(pts):
            # the outline follows the part's rotation; bottom-side parts may
            # report it mirrored, so try both and keep the tighter box
            best = None
            for a in {p.rot % 180, (-p.rot) % 180, 0.0}:
                cx, cy, w, h = _rotated_box(pts, a)
                if best is None or w * h < best[2] * best[3] - 1e-6:
                    best = (cx, cy, w, h, a)
            cx, cy, w, h, a = best
            p.cx, p.cy, p.w, p.h, p.angle = cx, cy, w + 2 * margin, h + 2 * margin, a
            p.has_pads = True
            if pkg:
                # package body along the outline's long axis
                L, W = max(pkg), min(pkg)
                p.body_w, p.body_h = (L, W) if w >= h else (W, L)
            else:
                p.body_w, p.body_h = max(0.3, w * 0.8), max(0.3, h * 0.8)
            pin1 = [o for _, o in pads if o.pin in ("1", "A1", "a1")]
            if pin1:
                p.pin1 = pin1[0].centre()
        else:
            L, W = pkg if pkg else (1.2, 1.2)
            p.cx, p.cy, p.angle = p.x, p.y, p.rot
            p.w, p.h = L + 2 * margin, W + 2 * margin
            p.body_w, p.body_h = L, W


def load(paths: Sequence[str], objects, bbox) -> Placement:
    """Read, align and outline placement files; falls back to X2 pads."""
    pl = read_placement(paths) if paths else Placement()
    if pl.parts:
        align(pl, objects, bbox)
    elif objects is not None and objects.pads:
        pl = parts_from_pads(objects)
    build_outlines(pl, objects)
    pl.parts.sort(key=lambda p: _ref_key(p.ref))
    return pl
