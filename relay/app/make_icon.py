"""Draws relay.ico (the owner's PC only, not in the pack): python make_icon.py. Needs Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
BLUE, WHITE = (30, 108, 255, 255), (255, 255, 255, 255)


def draw(small: bool) -> Image.Image:
    """One message in on the left, three models on the right, the picked one lit. Small sizes: bigger shapes."""
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=BLUE)
    dim = (150, 190, 255, 255)
    r, w = (118, 92) if small else (92, 56)
    left, right = (250, 512), [(770, 230), (770, 512), (770, 794)]
    for p in right[1:]:
        d.line((left, p), fill=dim, width=w)
    d.line((left, right[0]), fill=WHITE, width=w)
    for p in right[1:]:
        d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=dim)
    for p in (left, right[0]):
        d.ellipse((p[0] - r, p[1] - r, p[0] + r, p[1] + r), fill=WHITE)
    return im


sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
frames = [draw(n <= 32).resize((n, n), Image.LANCZOS) for n in sizes]
out = Path(__file__).with_name("relay.ico")
frames[-1].save(out, format="ICO", sizes=[(n, n) for n in sizes], append_images=frames[:-1])
print(out, out.stat().st_size)
