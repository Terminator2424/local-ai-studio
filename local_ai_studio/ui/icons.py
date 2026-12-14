"""Iconos de línea dibujados con Pillow: sin emojis y sin archivos de imagen. Se generan una vez y se guardan en caché."""
from __future__ import annotations

import math
from collections.abc import Callable
from functools import cache

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFont

GRID = 24
SS = 4                      # sobremuestreo: se dibuja en grande y se reduce para que las líneas salgan suaves

COLORS = {
    "muted": ("#667085", "#9aa3b2"),
    "accent": ("#d62839", "#ef4444"),
    "text": ("#14171c", "#eceef3"),
    "white": ("#ffffff", "#ffffff"),
    "ok": ("#15803d", "#4ade80"),
}


class _Pen:
    def __init__(self, color: str, stroke: float = 1.8):
        self.size = GRID * SS
        self.img = Image.new("RGBA", (self.size, self.size), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)
        self.color = color
        self.w = max(1, round(stroke * SS))

    @staticmethod
    def _scale(points):
        return [(x * SS, y * SS) for x, y in points]

    def line(self, points) -> None:
        pts = self._scale(points)
        self.d.line(pts, fill=self.color, width=self.w, joint="curve")
        r = self.w / 2
        for x, y in (pts[0], pts[-1]):
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=self.color)

    def poly(self, points) -> None:
        self.line([*points, points[0]])

    def rect(self, box, radius: float = 2) -> None:
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS, y1 * SS), radius=radius * SS, outline=self.color, width=self.w)

    def circle(self, cx: float, cy: float, r: float) -> None:
        self.d.ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS), outline=self.color, width=self.w)

    def knob(self, cx: float, cy: float, r: float) -> None:
        """Anillo que borra la línea que pasa por debajo."""
        self.d.ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS), fill=(0, 0, 0, 0),
                       outline=self.color, width=self.w)

    def image(self, px: int) -> Image.Image:
        return self.img.resize((px, px), Image.Resampling.LANCZOS)


def _pdf(p: _Pen) -> None:
    p.poly([(6, 3), (14, 3), (19, 8), (19, 21), (6, 21)])
    p.line([(14, 3), (14, 8), (19, 8)])
    p.line([(9.5, 13), (15.5, 13)])
    p.line([(9.5, 16.5), (13.5, 16.5)])


def _docs(p: _Pen) -> None:
    p.circle(10.5, 10.5, 6)
    p.line([(15, 15), (20, 20)])


def _chat(p: _Pen) -> None:
    p.rect((3.5, 4.5, 20.5, 16.5), 3.5)
    p.line([(8, 16.5), (8, 20.5), (12.5, 16.5)])


def _study(p: _Pen) -> None:
    p.rect((5, 3.5, 19.5, 20.5), 2)
    p.line([(9, 3.5), (9, 20.5)])
    p.line([(12.5, 8.5), (16, 8.5)])


def _gen(p: _Pen) -> None:
    p.rect((3.5, 4.5, 20.5, 19.5), 3)
    p.circle(9, 10, 1.6)
    p.line([(4, 17), (9.5, 12), (13, 15.5), (16, 13), (20, 17)])


def _edit(p: _Pen) -> None:
    for y in (7, 12, 17):
        p.line([(4, y), (20, y)])
    for x, y in ((9, 7), (15, 12), (8, 17)):
        p.knob(x, y, 2.2)


def _audio(p: _Pen) -> None:
    for x, (a, b) in zip((5, 8.5, 12, 15.5, 19), ((10, 14), (7, 17), (4, 20), (8, 16), (10, 14)), strict=True):
        p.line([(x, a), (x, b)])


def _settings(p: _Pen) -> None:
    p.circle(12, 12, 3.2)
    p.circle(12, 12, 7)
    for k in range(8):
        a = k * math.pi / 4
        p.line([(12 + 7 * math.cos(a), 12 + 7 * math.sin(a)), (12 + 9.6 * math.cos(a), 12 + 9.6 * math.sin(a))])


def _chip(p: _Pen) -> None:
    p.rect((7, 7, 17, 17), 1.5)
    for v in (10, 14):
        p.line([(v, 3.5), (v, 7)])
        p.line([(v, 17), (v, 20.5)])
        p.line([(3.5, v), (7, v)])
        p.line([(17, v), (20.5, v)])


def _copy(p: _Pen) -> None:
    p.rect((8.5, 3.5, 20, 15.5), 2.5)
    p.rect((4, 8.5, 15.5, 20.5), 2.5)


def _download(p: _Pen) -> None:
    p.line([(12, 4), (12, 14.5)])
    p.line([(7.5, 10.5), (12, 15), (16.5, 10.5)])
    p.line([(5, 18), (5, 20), (19, 20), (19, 18)])


def _folder(p: _Pen) -> None:
    p.poly([(3.5, 7), (3.5, 19.5), (20.5, 19.5), (20.5, 9), (11, 9), (9, 6.5), (3.5, 6.5)])


def _check(p: _Pen) -> None:
    p.line([(5, 12.5), (10, 17.5), (19, 7)])


def _refresh(p: _Pen) -> None:
    pts = [(12 + 7 * math.cos(math.radians(a)), 12 + 7 * math.sin(math.radians(a))) for a in range(-40, 281, 10)]
    p.line(pts)
    x, y = pts[0]
    p.line([(x + 0.5, y - 4.2), (x, y), (x - 4.4, y - 0.4)])


def _close(p: _Pen) -> None:
    p.line([(6, 6), (18, 18)])
    p.line([(18, 6), (6, 18)])


DRAW: dict[str, Callable[[_Pen], None]] = {
    "pdf": _pdf, "docs": _docs, "chat": _chat, "study": _study, "gen": _gen, "edit": _edit,
    "audio": _audio, "settings": _settings, "chip": _chip,
    "copy": _copy, "download": _download, "folder": _folder, "check": _check, "refresh": _refresh, "close": _close,
}


def render(name: str, color: str, px: int) -> Image.Image:
    pen = _Pen(color)
    DRAW[name](pen)
    return pen.image(px)


@cache
def icon(name: str, tone: str = "muted", size: int = 20) -> ctk.CTkImage:
    """Icono para botones y etiquetas; cambia solo de color con el modo claro u oscuro."""
    light, dark = COLORS[tone]
    return ctk.CTkImage(light_image=render(name, light, size * 2), dark_image=render(name, dark, size * 2), size=(size, size))


def _font(size: int):
    for name in ("segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


@cache
def brand(size: int = 34) -> ctk.CTkImage:
    """Logotipo: cuadrado redondeado de acento con «AI»."""
    px = size * 4
    img = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, px - 1, px - 1), radius=round(px * 0.26), fill="#d62839")
    d.text((px / 2, px / 2), "AI", font=_font(round(px * 0.46)), fill="#ffffff", anchor="mm")
    small = img.resize((size * 2, size * 2), Image.Resampling.LANCZOS)
    return ctk.CTkImage(light_image=small, dark_image=small, size=(size, size))
