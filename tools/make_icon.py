"""Draw the application icon: an exploded stack of three PCB layers.

    python tools/make_icon.py        ->  assets/icon.png (1024 px), assets/icon.ico

Drawn at 1024 px and downsampled, so every size in the .ico stays smooth.
"""

import os

from PIL import Image, ImageDraw, ImageFilter

S = 1024
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets")


def _lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def _background() -> Image.Image:
    """Dark rounded tile with a soft top-to-bottom gradient."""
    grad = Image.new("RGB", (S, S))
    top, bottom = (38, 44, 58), (14, 16, 22)
    px = grad.load()
    for y in range(S):
        c = _lerp(top, bottom, y / (S - 1))
        for x in range(S):
            px[x, y] = c
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((24, 24, S - 24, S - 24), radius=210, fill=255)
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    tile.paste(grad, (0, 0), mask)
    # thin highlight rim
    ImageDraw.Draw(tile).rounded_rectangle((24, 24, S - 24, S - 24), radius=210,
                                           outline=(70, 80, 100, 255), width=6)
    return tile


def _diamond(cx, cy, w, h):
    return [(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2), (cx - w / 2, cy)]


def _iso(cx, cy, w, h, u, v):
    """Point at board coords (u, v) in [-1, 1] on a diamond centred at cx, cy."""
    return (cx + (u - v) * w / 4, cy + (u + v) * h / 4)


def _slab(d: ImageDraw.ImageDraw, cx, cy, w, h, t, face, side_l, side_r, edge):
    """Isometric board slab: two visible side faces + top face."""
    top = _diamond(cx, cy, w, h)
    left, bottom, right = top[3], top[2], top[1]
    d.polygon([left, bottom, (bottom[0], bottom[1] + t), (left[0], left[1] + t)], fill=side_l)
    d.polygon([bottom, right, (right[0], right[1] + t), (bottom[0], bottom[1] + t)], fill=side_r)
    d.polygon(top, fill=face)
    d.line(top + [top[0]], fill=edge, width=5, joint="curve")


def make() -> Image.Image:
    img = _background()
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    cx, w, h, t = S / 2, 640, 320, 30
    ys = (650, 500, 350)                       # bottom → top layer centres

    # drop shadow under the stack
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).polygon(_diamond(cx, ys[0] + 70, w * 0.95, h * 0.95), fill=(0, 0, 0, 150))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(28)))

    # via "drills" running through the stack (drawn first, layers cover them)
    for u, v in ((-0.45, 0.35), (0.4, -0.5)):
        xb, yb = _iso(cx, ys[0], w, h, u, v)
        xt, yt = _iso(cx, ys[2], w, h, u, v)
        d.line([(xb, yb), (xt, yt)], fill=(214, 170, 70, 255), width=10)

    # bottom copper (blue), inner copper (orange), top board (green)
    _slab(d, cx, ys[0], w, h, t, (52, 112, 214), (30, 66, 130), (38, 84, 160), (120, 170, 255))
    _slab(d, cx, ys[1], w, h, t, (222, 128, 44), (130, 70, 20), (160, 90, 28), (255, 190, 120))
    _slab(d, cx, ys[2], w, h, t, (32, 138, 72), (16, 76, 38), (22, 98, 50), (120, 220, 150))

    # traces + pads on the top layer
    gold = (236, 190, 72)
    y = ys[2]
    for path in (
        [(-0.7, -0.2), (-0.2, -0.2), (0.15, -0.55), (0.65, -0.55)],
        [(-0.7, 0.25), (0.1, 0.25), (0.5, 0.0)],
        [(-0.45, 0.35), (-0.45, 0.65), (0.3, 0.65)],
    ):
        d.line([_iso(cx, y, w, h, u, v) for u, v in path], fill=gold, width=14, joint="curve")
    for u, v in ((-0.7, -0.2), (0.65, -0.55), (-0.7, 0.25), (0.5, 0.0), (0.3, 0.65),
                 (-0.45, 0.35), (0.4, -0.5)):
        px, py = _iso(cx, y, w, h, u, v)
        d.ellipse((px - 22, py - 15, px + 22, py + 15), fill=gold, outline=(120, 90, 20), width=3)

    img.alpha_composite(layer)
    return img


def main():
    os.makedirs(OUT, exist_ok=True)
    img = make()
    img.save(os.path.join(OUT, "icon.png"))
    sizes = [(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]
    img.save(os.path.join(OUT, "icon.ico"), sizes=sizes)
    print("wrote", os.path.join(OUT, "icon.png"), "and icon.ico")


if __name__ == "__main__":
    main()
