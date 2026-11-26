"""Generates the app icons. Run from the repo root: python tools/make_icons.py"""

from PIL import Image, ImageDraw

SS = 4  # supersampling factor


def bez(p0, p1, p2, n=40):
    """Points along a quadratic bezier."""
    out = []
    for i in range(n + 1):
        t = i / n
        out.append(
            (
                (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * p1[0] + t * t * p2[0],
                (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * p1[1] + t * t * p2[1],
            )
        )
    return out


def fluke(scale, ox, oy):
    """Tail fluke outline in unit coordinates, scaled and offset."""
    right = (
        [(0.565, 0.86), (0.548, 0.62)]
        + bez((0.548, 0.58), (0.66, 0.50), (0.92, 0.18))  # leading edge out to the tip
        + bez((0.92, 0.18), (0.74, 0.22), (0.52, 0.315))  # trailing edge back to the notch
        + [(0.5, 0.345)]
    )
    left = [(1 - x, y) for x, y in reversed(right)]
    pts = right + left
    return [(ox + x * scale, oy + y * scale) for x, y in pts]


def waves(draw, size, y, color, width, offset=0.0, scale=1.0, ox=0.0):
    import math

    pts = []
    for i in range(0, 201):
        x = i / 200
        pts.append((ox + x * scale * size, y * size + math.sin((x + offset) * math.pi * 6) * 0.012 * size * scale))
    draw.line(pts, fill=color, width=width, joint="curve")


def icon(px, pad, background=True):
    size = px * SS
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if background:
        top, bot = (18, 92, 112), (10, 30, 44)
        for y in range(size):
            t = y / size
            c = tuple(int(top[i] * (1 - t) + bot[i] * t) for i in range(3)) + (255,)
            d.line([(0, y), (size, y)], fill=c)
    inner = size * (1 - 2 * pad)
    o = size * pad
    ink = (236, 246, 248, 255) if background else (255, 255, 255, 255)
    d.polygon(fluke(inner, o, o), fill=ink)
    w = max(2, int(size * 0.03))
    water = o + inner * 0.72
    if background:
        # Repaint the sea over the base of the tail, then the waves.
        for y in range(int(water), size):
            t = y / size
            d.line([(0, y), (size, y)], fill=tuple(int(top[i] * (1 - t) + bot[i] * t) for i in range(3)) + (255,))
        waves(d, size, water / size, (120, 214, 230, 255), w, 0.1)
        waves(d, size, (water + inner * 0.1) / size, (70, 160, 182, 255), w, 0.4, 0.8, size * 0.1)
    else:
        d.rectangle([0, water, size, size], fill=(0, 0, 0, 0))
        waves(d, size, water / size, ink, int(w * 1.6), 0.1, (1 - 2 * pad), o)
    return img.resize((px, px), Image.LANCZOS)


if __name__ == "__main__":
    icon(192, 0.12).save("icon-192.png")
    icon(512, 0.12).save("icon-512.png")
    icon(512, 0.2).save("icon-512-maskable.png")
    icon(72, 0.06, background=False).save("badge-72.png")
    print("icons written")
