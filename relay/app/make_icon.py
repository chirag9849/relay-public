"""relay.ico is the mark the owner picked on 4 Dec 2026 (option C: two bars of blue squares on a dark tile).

    python make_icon.py            checks that relay.ico still is that mark. Writes nothing.
    python make_icon.py --write    draws relay.ico again from relay-c-dark.svg (the picked drawing, next to this file).

The owner's PC only, not in the pack. Needs Pillow. The old blue icon (one dot to three) is gone on purpose:
this script can only reproduce the picked drawing, so a later run cannot put the old one back. To change the
icon, change relay-c-dark.svg (his choice), then run with --write.

The SVG is drawn only with <rect>, <circle> and one <g id="dots"> in a 64 x 64 viewBox; this reader draws those
exactly and refuses anything else. Under 32 px the dot grid is left out: at that size it only turns into haze.
The extension's icon16/32/48/128.png in ../ext come from the same drawing (make_png below).
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
SVG = HERE / "relay-c-dark.svg"
ICO = HERE / "relay.ico"
EXT = HERE.parent / "ext"

NS = "{http://www.w3.org/2000/svg}"
BIG = 1024                      # drawn at this size, then scaled down for each file
ICO_SIZES = (16, 24, 32, 48, 64, 256)
EXT_SIZES = (16, 32, 48, 128)
DOTS_FROM = 32                  # sizes under this get no dot grid


def rgba(hex_: str, opacity: float = 1.0) -> tuple:
    h = hex_.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), round(255 * opacity))


def draw(svg_text: str, dots: bool):
    from PIL import Image, ImageDraw
    root = ET.fromstring(svg_text)
    vb = [float(v) for v in root.get("viewBox", "0 0 64 64").split()]
    if vb[2] != vb[3]:
        raise SystemExit("viewBox must be square")
    k = BIG / vb[2]
    X = lambda v: (float(v) - vb[0]) * k
    Y = lambda v: (float(v) - vb[1]) * k
    im = Image.new("RGBA", (BIG, BIG), (0, 0, 0, 0))

    def shapes(node, fill=None, opacity=1.0):
        for el in node:
            tag = el.tag.replace(NS, "")
            if tag == "title":
                continue
            if tag == "g":
                if el.get("id") == "dots" and not dots:
                    continue
                yield from shapes(el, el.get("fill", fill), float(el.get("opacity", opacity)))
            elif tag in ("rect", "circle"):
                yield tag, el, el.get("fill", fill), opacity
            else:
                raise SystemExit(f"unsupported SVG element <{tag}>")

    for tag, el, fill, op in shapes(root):
        layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        col = rgba(fill, op) if fill and fill != "none" else None
        if tag == "rect":
            x, y = X(el.get("x", 0)), Y(el.get("y", 0))
            w, h = float(el.get("width")) * k, float(el.get("height")) * k
            rx = float(el.get("rx", 0)) * k
            sw = float(el.get("stroke-width", 0)) * k if el.get("stroke") else 0
            box = (x, y, x + w - 1, y + h - 1)
            if rx:
                d.rounded_rectangle(box, radius=rx, fill=col)
                if sw:   # SVG centres the stroke on the edge
                    hs = sw / 2
                    d.rounded_rectangle((box[0] - hs, box[1] - hs, box[2] + hs, box[3] + hs),
                                        radius=rx + hs, outline=rgba(el.get("stroke")), width=round(sw))
            else:
                d.rectangle(box, fill=col)
        else:
            cx, cy, r = X(el.get("cx")), Y(el.get("cy")), float(el.get("r")) * k
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
        im.alpha_composite(layer)
    return im


def at(svg_text: str, size: int):
    from PIL import Image
    return draw(svg_text, dots=size >= DOTS_FROM).resize((size, size), Image.LANCZOS)


def frames(svg_text: str) -> dict:
    """size -> the picture relay.ico must hold at that size."""
    return {s: at(svg_text, s) for s in ICO_SIZES}


def in_file(path: Path) -> dict:
    """size -> the picture a .ico file holds now."""
    from PIL import Image
    out = {}
    with Image.open(path) as ico:
        for size in sorted(ico.info.get("sizes") or []):
            ico.size = size
            ico.load()
            out[size[0]] = ico.convert("RGBA").copy()
    return out


def differences(svg_text: str, path: Path = ICO) -> list:
    """Why the file is not the picked icon; [] when it is, pixel for pixel."""
    if not path.exists():
        return [f"{path.name} is missing"]
    want, have = frames(svg_text), in_file(path)
    out = []
    if sorted(want) != sorted(have):
        out.append(f"sizes {sorted(have)} in the file, {sorted(want)} expected")
    for s in sorted(set(want) & set(have)):
        if want[s].tobytes() != have[s].tobytes():
            out.append(f"the {s} px picture differs from the picked drawing")
    return out


def write(svg_text: str, path: Path = ICO) -> Path:
    f = [at(svg_text, s) for s in ICO_SIZES]
    f[-1].save(path, format="ICO", sizes=[(s, s) for s in ICO_SIZES], append_images=f[:-1])
    return path


def make_png(svg_text: str, folder: Path = EXT) -> list:
    """The extension's icon files, from the same drawing."""
    out = []
    for s in EXT_SIZES:
        p = folder / f"icon{s}.png"
        at(svg_text, s).save(p)
        out.append(p)
    return out


def main(argv: list) -> int:
    text = SVG.read_text(encoding="utf-8")
    if "--write" in argv:
        out = write(text)
        print("wrote", out, out.stat().st_size, "bytes, from", SVG.name)
        if "--ext" in argv:
            print("wrote", ", ".join(p.name for p in make_png(text)))
        return 0
    bad = differences(text)
    if bad:
        print("relay.ico is NOT the picked icon:")
        for line in bad:
            print("  " + line)
        print("Nothing was written. `python make_icon.py --write` draws it again from", SVG.name)
        return 1
    print("relay.ico is the picked icon (" + ", ".join(str(s) for s in ICO_SIZES) + " px). Nothing was written.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
