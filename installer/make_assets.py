"""Genera el icono y las imágenes del instalador (portada y banner) con Pillow. Lo llama build_installer.ps1."""
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "assets"
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "local_ai_studio" / "__init__.py").read_text(encoding="utf-8")).group(1)

RED = (200, 30, 45)
DARK = (35, 35, 40)
GREY = (110, 110, 118)
WHITE = (255, 255, 255)


def _font(size, bold=True):
    for name in ("segoeuib.ttf" if bold else "segoeui.ttf", "arialbd.ttf" if bold else "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def _logo(size, bg=RED, fg=WHITE):
    """Cuadrado redondeado con «AI»."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=bg)
    d.text((size / 2, size / 2), "AI", font=_font(round(size * 0.46)), fill=fg, anchor="mm")
    return img


def _wizard_large(scale):
    w, h = round(164 * scale), round(314 * scale)
    img = Image.new("RGB", (w, h), WHITE)
    d = ImageDraw.Draw(img)
    band = round(h * 0.40)
    d.rectangle((0, 0, w, band), fill=RED)
    logo = _logo(round(w * 0.50), WHITE, RED)
    img.paste(logo, ((w - logo.width) // 2, round(band * 0.22)), logo)
    cx = w / 2
    y = band + round(h * 0.07)
    d.text((cx, y), "Local AI", font=_font(round(w * 0.17)), fill=DARK, anchor="ma")
    d.text((cx, y + round(w * 0.20)), "Studio", font=_font(round(w * 0.17)), fill=RED, anchor="ma")
    small = _font(round(w * 0.075), bold=False)
    y += round(w * 0.46)
    for line in ("IA 100 % local", "Sin nube · sin cuentas"):
        d.text((cx, y), line, font=small, fill=GREY, anchor="ma")
        y += round(w * 0.10)
    ybar = h - round(h * 0.09)
    d.rectangle((round(w * 0.2), ybar, round(w * 0.8), ybar + max(2, round(scale * 2))), fill=RED)
    d.text((cx, h - round(h * 0.07)), f"Versión {VERSION}", font=small, fill=GREY, anchor="ma")
    return img


def _wizard_small(scale):
    s = {1: 55, 1.5: 83, 2: 110}[scale]
    img = Image.new("RGB", (s, s), WHITE)
    logo = _logo(round(s * 0.86))
    img.paste(logo, ((s - logo.width) // 2, (s - logo.height) // 2), logo)
    return img


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    _logo(256).save(OUT / "app.ico", format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    for scale, grande, pequena in ((1, 164, 55), (1.5, 246, 83), (2, 328, 110)):
        _wizard_large(scale).save(OUT / f"wizard_{grande}.bmp")
        _wizard_small(scale).save(OUT / f"small_{pequena}.bmp")
    print(f"Imágenes del instalador generadas en {OUT} (versión {VERSION})")


if __name__ == "__main__":
    main()
