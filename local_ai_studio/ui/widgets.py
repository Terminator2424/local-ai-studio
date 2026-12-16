"""Componentes reutilizables del sistema de diseño: cabecera de página, tarjetas, rótulos de sección, botones con icono,
zona para soltar archivos y texto que se ajusta al ancho. Todos usan la paleta de theme.py (claro y oscuro)."""
from __future__ import annotations

import tkinter as tk
from typing import Any

import customtkinter as ctk

from . import icons
from .theme import ACCENT, ACCENT_H, BORDER, HOVER, MUTED, RADIUS, RADIUS_SM, SUNKEN, SURFACE, TEXT, font

DISABLED = ("#a4abb8", "#5b6472")


def autowrap(label, container, pad: int = 0, minimum: int = 160) -> None:
    """Hace que `label` ajuste su texto al ancho de `container`: nada se corta al redimensionar la ventana.

    El ajuste se aplaza unos milisegundos (nunca bloquea el repintado) y está acotado por el ancho de la ventana, así que
    aunque una tarjeta tome su ancho del texto y el texto de la tarjeta, no puede crecer sin fin."""
    state: dict[str, Any] = {"w": 0, "job": None}

    def apply() -> None:
        state["job"] = None
        try:
            width = container.winfo_width() - pad
            limit = container.winfo_toplevel().winfo_width() - 80
            width = max(minimum, min(width, limit))
            if abs(width - state["w"]) >= 8:
                state["w"] = width
                label.configure(wraplength=width)
        except tk.TclError:
            pass                      # el widget ya se destruyó

    def on_configure(_event) -> None:
        if state["job"] is None:
            try:
                state["job"] = container.after(40, apply)
            except tk.TclError:
                pass

    container.bind("<Configure>", on_configure, add="+")


def button(parent, text, command, kind: str = "soft", icon: str | None = None, **kw) -> ctk.CTkButton:
    """Botón del sistema: «primary» (acento, uno por pantalla), «soft» (relleno neutro) o «ghost» (borde fino)."""
    kw.setdefault("height", 34)
    kw.setdefault("corner_radius", RADIUS_SM)
    kw.setdefault("font", font(13, "bold" if kind == "primary" else "normal"))
    if icon:
        kw["image"] = icons.icon(icon, "white" if kind == "primary" else "muted", 16)
        kw["compound"] = "left"
    style: dict[str, Any]
    if kind == "primary":
        style = {"fg_color": ACCENT, "hover_color": ACCENT_H, "text_color": "#ffffff", "text_color_disabled": ("#b8c4f4", "#2c3768")}
    elif kind == "ghost":
        style = {"fg_color": "transparent", "hover_color": HOVER, "text_color": TEXT, "border_width": 1, "border_color": BORDER,
                 "text_color_disabled": DISABLED}
    else:
        style = {"fg_color": SUNKEN, "hover_color": HOVER, "text_color": TEXT, "text_color_disabled": DISABLED}
    return ctk.CTkButton(parent, text=text, command=command, **style, **kw)


class Card(ctk.CTkFrame):
    """Panel blanco con borde fino: la superficie donde vive el contenido de cada pantalla."""

    def __init__(self, master, **kw):
        kw.setdefault("fg_color", SURFACE)
        kw.setdefault("corner_radius", RADIUS)
        kw.setdefault("border_width", 1)
        kw.setdefault("border_color", BORDER)
        super().__init__(master, **kw)


def section_label(parent, text: str = "", **kw) -> ctk.CTkLabel:
    """Rótulo pequeño en mayúsculas que abre una sección dentro de una tarjeta."""
    return ctk.CTkLabel(parent, text=text.upper(), font=font(11, "bold"), text_color=MUTED, anchor="w", **kw)


class PageHeader(ctk.CTkFrame):
    """Título de la página, subtítulo que se ajusta al ancho y, a la derecha, un hueco para acciones."""

    def __init__(self, master, title: str = "", subtitle: str = "", **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.grid_columnconfigure(0, weight=1)
        self.title_lbl = ctk.CTkLabel(self, text=title, font=font(30, "bold"), text_color=TEXT, anchor="w")
        self.title_lbl.grid(row=0, column=0, sticky="w")
        self.sub_lbl = ctk.CTkLabel(self, text=subtitle, font=font(14), text_color=MUTED, anchor="w", justify="left")
        self.sub_lbl.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        autowrap(self.sub_lbl, self, pad=16)
        self.actions = ctk.CTkFrame(self, fg_color="transparent", width=0, height=0)
        self.actions.grid(row=0, column=1, rowspan=2, sticky="e")

    def set_texts(self, title: str, subtitle: str = "") -> None:
        self.title_lbl.configure(text=title)
        self.sub_lbl.configure(text=subtitle)


class DropZone(ctk.CTkFrame):
    """Zona para elegir o soltar un archivo: se puede pulsar en cualquier punto."""

    def __init__(self, master, icon_name: str, title: str, hint: str, on_click, **kw):
        super().__init__(master, fg_color=SUNKEN, corner_radius=RADIUS, border_width=1, border_color=BORDER, **kw)
        self.grid_columnconfigure(0, weight=1)
        self.icon_lbl = ctk.CTkLabel(self, text="", image=icons.icon(icon_name, "accent", 32))
        self.icon_lbl.grid(row=0, column=0, pady=(22, 8))
        self.title_lbl = ctk.CTkLabel(self, text=title, font=font(14, "bold"), text_color=TEXT, justify="center")
        self.title_lbl.grid(row=1, column=0, padx=16)
        self.hint_lbl = ctk.CTkLabel(self, text=hint, font=font(12), text_color=MUTED, justify="center")
        self.hint_lbl.grid(row=2, column=0, padx=16, pady=(2, 22))
        autowrap(self.title_lbl, self, pad=36)
        autowrap(self.hint_lbl, self, pad=36)
        for widget in (self, self.icon_lbl, self.title_lbl, self.hint_lbl):
            widget.bind("<Button-1>", lambda _e: on_click())

    def set_texts(self, title: str, hint: str) -> None:
        self.title_lbl.configure(text=title)
        self.hint_lbl.configure(text=hint)


class EmptyState(ctk.CTkFrame):
    """Estado vacio: icono de linea, un titulo corto y una frase que diga que hacer."""

    def __init__(self, master, icon_name: str, title: str, hint: str = "", **kw):
        super().__init__(master, fg_color="transparent", **kw)
        self.grid_columnconfigure(0, weight=1)
        self.icon_lbl = ctk.CTkLabel(self, text="", image=icons.icon(icon_name, "muted", 40))
        self.icon_lbl.grid(row=0, column=0, pady=(0, 10))
        self.title_lbl = ctk.CTkLabel(self, text=title, font=font(14, "bold"), text_color=TEXT, justify="center")
        self.title_lbl.grid(row=1, column=0, padx=16)
        self.hint_lbl = ctk.CTkLabel(self, text=hint, font=font(12), text_color=MUTED, justify="center")
        self.hint_lbl.grid(row=2, column=0, padx=16, pady=(2, 0))
        autowrap(self.title_lbl, self, pad=32)
        autowrap(self.hint_lbl, self, pad=32)

    def set_texts(self, title: str, hint: str = "") -> None:
        self.title_lbl.configure(text=title)
        self.hint_lbl.configure(text=hint)
