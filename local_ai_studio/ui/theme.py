"""Sistema de diseño de la interfaz: paleta (claro, oscuro), tipografía y componentes comunes.

Cada color es una tupla (claro, oscuro) para que CustomTkinter cambie solo al alternar el modo. Todas las páginas usan estos
nombres, así que cambiar un valor aquí cambia toda la aplicación. Sin emojis: los iconos se dibujan en ui/icons.py.

Capas: BG (lienzo de la ventana) -> SURFACE (tarjetas y paneles) -> SUNKEN (campos y menús dentro de una tarjeta).
"""
from __future__ import annotations

import json
import logging
import tkinter as tk

import customtkinter as ctk

from ..core.paths import CACHE_DIR

log = logging.getLogger(__name__)

BG = ("#f5f6f8", "#0d1016")
SIDEBAR = ("#ffffff", "#11141a")
SURFACE = ("#ffffff", "#161a21")
SUNKEN = ("#f2f3f5", "#1e232c")
HOVER = ("#eaecf0", "#232935")
SELECTED = ("#eef2ff", "#1a2140")
BORDER = ("#e2e5ea", "#2a303b")
TEXT = ("#14171c", "#eceef3")
MUTED = ("#667085", "#9aa3b2")
ACCENT = ("#3b5bdb", "#5c7cfa")
ACCENT_H = ("#2f4ac0", "#4a68e0")
OK = ("#15803d", "#4ade80")
WARN = ("#b45309", "#fbbf24")
ERR = ("#b91c1c", "#f87171")
LOG_COLORS = {"light": {"ok": "#15803d", "run": "#3b5bdb", "warn": "#b45309", "err": "#b91c1c", "time": "#9ca3af"},
              "dark": {"ok": "#4ade80", "run": "#7c93ff", "warn": "#fbbf24", "err": "#f87171", "time": "#6b7280"}}
UI_STATE = CACHE_DIR / "ui.json"

RADIUS = 12
RADIUS_SM = 8


def pick_font() -> str:
    """Inter si está instalada; si no, Segoe UI."""
    try:
        import tkinter.font as tkfont
        root = tk.Tk()
        root.withdraw()
        fams = set(tkfont.families(root))
        root.destroy()
        return "Inter" if "Inter" in fams else "Segoe UI"
    except Exception:
        return "Segoe UI"


FONT = pick_font()


def load_dark() -> bool:
    try:
        return bool(json.loads(UI_STATE.read_text(encoding="utf-8")).get("dark", False))
    except Exception:
        return False


def save_dark(dark: bool):
    try:
        UI_STATE.parent.mkdir(parents=True, exist_ok=True)
        UI_STATE.write_text(json.dumps({"dark": dark}), encoding="utf-8")
    except OSError as exc:
        log.warning("No se pudo guardar el modo oscuro: %s", exc)


def font(size: int = 13, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(FONT, size, weight)


def primary_button(parent, text, command, **kw) -> ctk.CTkButton:
    """La acción principal de una pantalla (una por pantalla): relleno de acento."""
    kw.setdefault("height", 36)
    kw.setdefault("corner_radius", RADIUS_SM)
    kw.setdefault("font", font(13, "bold"))
    return ctk.CTkButton(parent, text=text, command=command, fg_color=ACCENT, hover_color=ACCENT_H, text_color="#ffffff", **kw)


def ghost_button(parent, text, command, **kw) -> ctk.CTkButton:
    """Acción secundaria: borde fino y sin relleno."""
    kw.setdefault("height", 32)
    kw.setdefault("corner_radius", RADIUS_SM)
    kw.setdefault("font", font(13))
    return ctk.CTkButton(parent, text=text, command=command, fg_color="transparent", border_width=1, border_color=BORDER,
                         text_color=TEXT, hover_color=HOVER, **kw)


def label(parent, text, size=13, weight="normal", muted=False, **kw) -> ctk.CTkLabel:
    return ctk.CTkLabel(parent, text=text, font=font(size, weight), text_color=MUTED if muted else TEXT, **kw)


def option_menu(parent, values, variable=None, command=None, **kw) -> ctk.CTkOptionMenu:
    """Desplegable neutro: el campo y su flecha del mismo tono (sin el bloque de color de antes)."""
    kw.setdefault("height", 34)
    kw.setdefault("corner_radius", RADIUS_SM)
    kw.setdefault("anchor", "w")
    kw.setdefault("font", font(13))
    kw.setdefault("dropdown_font", font(13))
    return ctk.CTkOptionMenu(parent, values=values, variable=variable, command=command, fg_color=SUNKEN, button_color=SUNKEN,
                             button_hover_color=HOVER, text_color=TEXT, dropdown_fg_color=SURFACE, dropdown_text_color=TEXT,
                             dropdown_hover_color=HOVER, **kw)


def slider(parent, **kw) -> ctk.CTkSlider:
    return ctk.CTkSlider(parent, progress_color=ACCENT, button_color=ACCENT, button_hover_color=ACCENT_H,
                         fg_color=BORDER, **kw)
