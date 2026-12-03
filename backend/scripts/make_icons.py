"""Draw the Mannchaha icon (voice waveform in a green disc) at every size the two sites need.

    python -m scripts.make_icons        # from backend/

Writes the dashboard's Next.js icon files (favicon.ico, icon.svg, apple-icon.png, PWA icons in public/)
and the public site's copies in app/static/. The geometry matches components/logo.tsx and
app/web_style.LOGO_SVG: keep the three in step if the mark changes.
"""

from pathlib import Path

from PIL import Image, ImageDraw

GREEN = (30, 215, 96, 255)  # #1ed760
INK = (0, 0, 0, 255)
DARK = (18, 18, 18, 255)  # #121212

# On a 32-unit grid: four bars (x, height), 3.8 wide, centred on the middle line.
BARS = [(6.6, 8), (11.6, 16), (16.6, 11), (21.6, 5)]
BAR_W = 3.8

SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    '<circle cx="16" cy="16" r="16" fill="#1ed760"/><g fill="#000">'
    + "".join(f'<rect x="{x}" y="{16 - h / 2}" width="{BAR_W}" height="{h}" rx="{BAR_W / 2}"/>' for x, h in BARS)
    + "</g></svg>\n"
)

ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / "dashboard"
STATIC = ROOT / "backend" / "app" / "static"


def draw(size: int, *, disc: bool = True, scale: float = 1.0, background=None) -> Image.Image:
    """The mark at `size` px. `disc=False` fills the square green (iOS/Android crop it themselves);
    `scale` < 1 shrinks the bars into the centre (maskable safe zone)."""
    k = 8  # supersample, then downscale for smooth edges
    s = size * k
    img = Image.new("RGBA", (s, s), background or (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if disc:
        d.ellipse((0, 0, s - 1, s - 1), fill=GREEN)
    else:
        d.rectangle((0, 0, s, s), fill=GREEN)
    u = s / 32 * scale
    off = s / 2 - 16 * u
    for x, h in BARS:
        x0, y0 = off + x * u, off + (16 - h / 2) * u
        d.rounded_rectangle((x0, y0, x0 + BAR_W * u, y0 + h * u), radius=BAR_W * u / 2, fill=INK)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    (DASH / "public").mkdir(exist_ok=True)
    STATIC.mkdir(exist_ok=True)

    ico_sizes = [16, 32, 48]
    ico = draw(256)
    for target in (DASH / "src" / "app" / "favicon.ico", STATIC / "favicon.ico"):
        ico.save(target, sizes=[(n, n) for n in ico_sizes])

    for target in (DASH / "src" / "app" / "icon.svg", STATIC / "icon.svg"):
        target.write_text(SVG, encoding="utf-8")

    apple = draw(180, disc=False, scale=0.8)  # full-bleed square; iOS rounds the corners
    apple.save(DASH / "src" / "app" / "apple-icon.png")
    apple.save(STATIC / "apple-touch-icon.png")

    # Installable dashboard (Add to Home screen): regular and maskable icons.
    draw(192, disc=False, scale=0.8).save(DASH / "public" / "icon-192.png")
    draw(512, disc=False, scale=0.8).save(DASH / "public" / "icon-512.png")
    draw(512, disc=False, scale=0.6).save(DASH / "public" / "icon-maskable-512.png")
    print("icons written")


if __name__ == "__main__":
    main()
