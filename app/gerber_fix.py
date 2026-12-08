"""Work around pygerber 2.4 rasteriser gaps by rewriting the Gerber source.

pygerber 2.4's Rasterized2DLayer silently draws *nothing* for aperture-macro
flashes (%AM ... %).  KiCad (RoundRect pads) and recent Altium exports use
macros for most SMD pads, so pads and their solder-mask openings went missing.

expand_macro_flashes() evaluates every macro flash (primitives 1, 4, 5, 20,
21, 22; variables and arithmetic expressions) and replaces it with plain
G36/G37 regions, which pygerber renders correctly. Everything else in the
file is passed through untouched.
"""

import logging
import math
import re
from typing import Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

Point = Tuple[float, float]

_TOKEN = re.compile(r"%[^%]*%|[^%*]*\*", re.S)
_WORD = re.compile(r"([GDXYIJ])([+-]?[\d.]+)")
_CIRCLE_SEGS = 36


# ── macro expressions ───────────────────────────────────────────────────────

_SAFE_EXPR = re.compile(r"^[\d.+\-*/() ]*$")


def _eval(expr: str, params: Dict[int, float]) -> float:
    s = expr.strip().replace("x", "*").replace("X", "*")
    s = re.sub(r"\$(\d+)", lambda m: repr(params.get(int(m.group(1)), 0.0)), s)
    if not s:
        return 0.0
    if not _SAFE_EXPR.match(s):
        raise ValueError(f"unsupported macro expression: {expr!r}")
    return float(eval(s, {"__builtins__": {}}, {}))


def _rot(pts: List[Point], deg: float) -> List[Point]:
    if not deg:
        return pts
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in pts]


def _circle(cx: float, cy: float, d: float) -> List[Point]:
    r = d / 2
    return [(cx + r * math.cos(2 * math.pi * i / _CIRCLE_SEGS),
             cy + r * math.sin(2 * math.pi * i / _CIRCLE_SEGS)) for i in range(_CIRCLE_SEGS)]


def _rect(cx: float, cy: float, w: float, h: float) -> List[Point]:
    return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2),
            (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]


def macro_polygons(body: List[str], args: List[float]) -> List[List[Point]]:
    """Evaluate a macro body with the aperture's arguments → dark polygons
    in aperture coordinates. Clear (exposure 0) primitives are skipped."""
    params = {i + 1: v for i, v in enumerate(args)}
    polys: List[List[Point]] = []
    for stmt in body:
        stmt = stmt.strip()
        if not stmt or stmt.startswith("0"):
            continue                                   # comment
        m = re.match(r"^\$(\d+)\s*=(.*)$", stmt)
        if m:
            params[int(m.group(1))] = _eval(m.group(2), params)
            continue
        f = [p for p in stmt.replace("\n", "").split(",")]
        code = int(_eval(f[0], params))
        v = [_eval(x, params) for x in f[1:]]
        if code == 1:                                   # circle
            exp, d, cx, cy = v[0], v[1], v[2], v[3]
            rot = v[4] if len(v) > 4 else 0.0
            pts = _rot(_circle(cx, cy, d), rot)
        elif code in (20, 2):                           # vector line
            exp, w, xs, ys, xe, ye, rot = v[:7]
            L = math.hypot(xe - xs, ye - ys)
            if L == 0:
                continue
            nx, ny = -(ye - ys) / L * w / 2, (xe - xs) / L * w / 2
            pts = _rot([(xs + nx, ys + ny), (xe + nx, ye + ny),
                        (xe - nx, ye - ny), (xs - nx, ys - ny)], rot)
        elif code == 21:                                # center line
            exp, w, h, cx, cy, rot = v[:6]
            pts = _rot(_rect(cx, cy, w, h), rot)
        elif code == 22:                                # lower-left line
            exp, w, h, x, y, rot = v[:6]
            pts = _rot(_rect(x + w / 2, y + h / 2, w, h), rot)
        elif code == 4:                                 # outline
            exp, n = v[0], int(v[1])
            coords = v[2:2 + 2 * (n + 1)]
            rot = v[2 + 2 * (n + 1)] if len(v) > 2 + 2 * (n + 1) else 0.0
            pts = _rot([(coords[i], coords[i + 1]) for i in range(0, len(coords), 2)], rot)
        elif code == 5:                                 # regular polygon
            exp, n, cx, cy, d = v[0], int(v[1]), v[2], v[3], v[4]
            rot = v[5] if len(v) > 5 else 0.0
            pts = [(cx + d / 2 * math.cos(2 * math.pi * i / n),
                    cy + d / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)]
            pts = _rot(pts, rot)
        else:
            log.debug("macro primitive %s not expanded", code)
            continue
        if exp >= 1 and len(pts) >= 3:
            polys.append(pts)
    return polys


# ── file rewriting ──────────────────────────────────────────────────────────

def expand_macro_flashes(text: str) -> Optional[str]:
    """Return rewritten Gerber text, or None if the file has no macro flashes."""
    if "%AM" not in text:
        return None

    int_d, dec_d, zero = 4, 6, "L"
    macros: Dict[str, List[str]] = {}
    apertures: Dict[int, List[List[Point]]] = {}       # D-code → polygons
    cur_ap: Optional[int] = None
    x = y = 0.0
    interp = 1
    changed = False
    out: List[str] = []

    def parse_c(s: str) -> float:
        neg = s.startswith("-")
        s = s.lstrip("+-")
        if "." in s:
            v = float(s)
        else:
            if zero == "T":
                s = s.ljust(int_d + dec_d, "0")
            v = int(s or "0") / 10 ** dec_d
        return -v if neg else v

    def fmt(v: float) -> str:
        n = int(round(v * 10 ** dec_d))
        return ("-" if n < 0 else "") + f"{abs(n):0{int_d + dec_d}d}"

    for tok in _TOKEN.findall(text):
        if tok.startswith("%"):
            inner = tok.strip("%").strip()
            m = re.match(r"FS([LTD]?)A?X(\d)(\d)Y\d\d", inner)
            if m:
                zero = m.group(1) or "L"
                int_d, dec_d = int(m.group(2)), int(m.group(3))
            elif inner.startswith("AM"):
                parts = [p for p in inner[2:].split("*")]
                macros[parts[0].strip()] = [p for p in parts[1:] if p.strip()]
            elif inner.startswith("AD"):
                m = re.match(r"ADD(\d+)([^,*]+),?([^*]*)\*", inner)
                if m and m.group(2).strip() in macros:
                    args = [float(a) for a in m.group(3).split("X") if a.strip()]
                    try:
                        apertures[int(m.group(1))] = macro_polygons(macros[m.group(2).strip()], args)
                    except Exception as e:
                        log.warning("Macro aperture D%s not expanded: %s", m.group(1), e)
            out.append(tok)
            continue

        cmd = tok[:-1].strip()
        words = _WORD.findall(cmd)
        if not words or cmd.startswith("G04"):
            out.append(tok)
            continue
        d = None
        nx, ny = x, y
        for k, val in words:
            if k == "G" and val.lstrip("0") in ("1", "2", "3"):
                interp = int(val)
            elif k == "D":
                d = int(val)
            elif k == "X":
                nx = parse_c(val)
            elif k == "Y":
                ny = parse_c(val)
        if d is not None and d >= 10:
            cur_ap = d
        if d == 3 and cur_ap in apertures:
            region = []
            for poly in apertures[cur_ap]:
                pts = [(nx + px, ny + py) for px, py in poly]
                region.append("G36*\nG01*\n")
                region.append(f"X{fmt(pts[0][0])}Y{fmt(pts[0][1])}D02*\n")
                for px, py in pts[1:] + [pts[0]]:
                    region.append(f"X{fmt(px)}Y{fmt(py)}D01*\n")
                region.append("G37*\n")
            if interp != 1:
                region.append(f"G0{interp}*\n")
            region.append(f"X{fmt(nx)}Y{fmt(ny)}D02*\n")   # restore current point
            out.append("".join(region))
            changed = True
        else:
            out.append(tok)
        if d in (1, 2, 3) or "X" in cmd or "Y" in cmd:
            x, y = nx, ny
    return "".join(out) if changed else None
