"""Draw the musiclib icon (musiclib/assets/musiclib.ico + .png). Needs Pillow; run: python tools/make_icon.py

Two beamed eighth notes, white on a blue-to-indigo rounded square (the blue is the app's accent colour).
The .ico holds 16..256 px so the taskbar, tray and window title all get a sharp copy.
"""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024                                      # drawn large, then shrunk (smooth edges)
OUT = Path(__file__).resolve().parent.parent / "musiclib" / "assets"
SIZES = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)]


def background():
    grad = Image.new("RGBA", (S, S))
    top, bottom = (51, 140, 237), (74, 44, 160)        # #338ced -> #4a2ca0
    px = grad.load()
    for y in range(S):
        for x in range(S):
            t = (x * 0.35 + y * 0.65) / S
            px[x, y] = tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=255)
    grad.putalpha(mask)
    return grad


def head(cx, cy):
    """A slightly tilted note head."""
    layer = Image.new("L", (S, S), 0)
    ImageDraw.Draw(layer).ellipse((cx - 118, cy - 86, cx + 118, cy + 86), fill=255)
    return layer.rotate(22, center=(cx, cy), resample=Image.Resampling.BICUBIC)


def notes():
    ink = Image.new("L", (S, S), 0)
    d = ImageDraw.Draw(ink)
    h1, h2 = (340, 700), (700, 620)
    for cx, cy in (h1, h2):
        ink.paste(255, mask=head(cx, cy))
    stem = 36
    x1, x2 = h1[0] + 98, h2[0] + 98                    # stems rise from the right edge of each head
    d.rectangle((x1 - stem // 2, 290, x1 + stem // 2, h1[1] - 20), fill=255)
    d.rectangle((x2 - stem // 2, 215, x2 + stem // 2, h2[1] - 20), fill=255)
    d.polygon([(x1 - stem // 2, 290), (x2 + stem // 2, 215), (x2 + stem // 2, 345), (x1 - stem // 2, 420)], fill=255)
    return ink


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    img = background()
    ink = notes()
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow.paste((20, 10, 60, 90), mask=ink.point(lambda v: v * 0.5))
    img.alpha_composite(shadow.transform((S, S), Image.AFFINE, (1, 0, -10, 0, 1, -16)))
    img.alpha_composite(Image.composite(Image.new("RGBA", (S, S), (255, 255, 255, 255)), Image.new("RGBA", (S, S), (0, 0, 0, 0)), ink))
    big = img.resize((256, 256), Image.Resampling.LANCZOS)
    big.save(OUT / "musiclib.png")
    big.save(OUT / "musiclib.ico", sizes=SIZES)
    print("wrote", OUT / "musiclib.ico")


if __name__ == "__main__":
    main()
