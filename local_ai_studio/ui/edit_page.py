"""Página «Editar imagen»: recorte, giros, volteos, tamaño y filtros con sliders y vista previa en vivo (Pillow). Textos con t()."""
from __future__ import annotations

import logging
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from ..core.i18n import t
from ..images import clipboard, edit
from ..images.edit import EditParams
from .theme import ACCENT, BORDER, HOVER, RADIUS, SUNKEN, SURFACE, TEXT, font, label, slider
from .widgets import Card, EmptyState, PageHeader, button, section_label

log = logging.getLogger(__name__)

# id, mínimo, máximo, valor neutro (los ajustes de filtro); el nombre mostrado sale de edit.f_<id>
FILTERS = [("brightness", 0.2, 2.0, 1.0), ("contrast", 0.2, 2.0, 1.0), ("saturation", 0.0, 2.0, 1.0),
           ("blur", 0.0, 10.0, 0.0), ("sharpen", 0.0, 2.0, 0.0), ("sepia", 0.0, 1.0, 0.0)]


class EditPage(ctk.CTkFrame):
    title = "Editar imagen"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.img = None
        self.path: Path | None = None
        self.rot = 0
        self._after = None
        self._ref = None
        self._size_touched = False
        self.vars: dict[str, ctk.DoubleVar] = {}
        self.val_lbl: dict[str, ctk.CTkLabel] = {}
        self._neutral: dict[str, tuple[float, str]] = {}
        self._slider_names: list[tuple[ctk.CTkLabel, str]] = []
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = PageHeader(self)
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=0, minsize=350)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_controls(body)
        self._build_preview(body)
        self._apply_texts()

    # ------------------------------------------------------------------ protocolo de página
    def busy(self) -> bool:
        return False

    def on_theme(self):
        pass

    def on_language(self):
        self._apply_texts()
        if self.img is not None:
            self.name_lbl.configure(text=t("edit.opened", name=self.path.name if self.path else "", w=self.img.width, h=self.img.height))
            self._changed()

    def shortcut(self, name: str):
        if name == "open":
            self._open()
        elif name == "save":
            self._save()

    def _apply_texts(self):
        self.header.set_texts(t("edit.title"), t("edit.subtitle"))
        self.open_btn.configure(text=t("edit.open"))
        if self.img is None:
            self.name_lbl.configure(text=t("edit.none_open"))
        for lbl, key in ((self.lbl_rotate, "edit.section_rotate"), (self.lbl_crop, "edit.section_crop"),
                         (self.lbl_size, "edit.section_size"), (self.lbl_adjust, "edit.section_adjust")):
            lbl.configure(text=t(key).upper())
        for sw, key in ((self.sw_h, "edit.flip_h"), (self.sw_v, "edit.flip_v"), (self.sw_gray, "edit.gray")):
            sw.configure(text=t(key))
        for lbl, key in self._slider_names:
            lbl.configure(text=t(key))
        self.lock_chk.configure(text=t("edit.keep_ratio"))
        self.orig_btn.configure(text=t("edit.orig_size"))
        self.reset_btn.configure(text=t("edit.reset"))
        self.save_btn.configure(text=t("edit.save"))
        self.copy_btn.configure(text=t("edit.copy"))
        self.empty.set_texts(t("edit.empty_title"), t("edit.empty_hint"))

    # ------------------------------------------------------------------ controles
    def _build_controls(self, body):
        wrap = ctk.CTkFrame(body, fg_color="transparent", width=350)
        wrap.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        wrap.grid_propagate(False)
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(0, weight=1)
        left = ctk.CTkScrollableFrame(wrap, fg_color=SURFACE, corner_radius=RADIUS, border_width=1, border_color=BORDER,
                                      scrollbar_button_color=BORDER, scrollbar_button_hover_color=HOVER)
        left.grid(row=0, column=0, sticky="nsew")
        footer = ctk.CTkFrame(wrap, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        footer.grid_columnconfigure(0, weight=1)

        self.open_btn = button(left, "", self._open, kind="soft", icon="folder", height=38)
        self.open_btn.pack(fill="x", padx=6, pady=(6, 4))
        self.name_lbl = label(left, "", 12, muted=True, wraplength=290, justify="left", anchor="w")
        self.name_lbl.pack(anchor="w", padx=8, pady=(0, 6))

        self.lbl_rotate = section_label(left)
        self.lbl_rotate.pack(anchor="w", padx=8, pady=(12, 8))
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=6)
        for deg, text in ((-90, "−90°"), (90, "+90°"), (180, "180°")):
            button(row, text, lambda d=deg: self._rotate(d), kind="ghost", icon="refresh", height=30, width=84).pack(
                side="left", padx=(0, 6))
        self.flip_h = ctk.BooleanVar(value=False)
        self.flip_v = ctk.BooleanVar(value=False)
        self.gray = ctk.BooleanVar(value=False)
        sws = []
        for var in (self.flip_h, self.flip_v, self.gray):
            sw = ctk.CTkSwitch(left, text="", variable=var, command=self._changed, progress_color=ACCENT, font=font(12),
                               text_color=TEXT)
            sw.pack(anchor="w", padx=10, pady=(8, 0))
            sws.append(sw)
        self.sw_h, self.sw_v, self.sw_gray = sws

        self.lbl_crop = section_label(left)
        self.lbl_crop.pack(anchor="w", padx=8, pady=(18, 2))
        for key, name in (("cl", "edit.crop_l"), ("ct", "edit.crop_t"), ("cr", "edit.crop_r"), ("cb", "edit.crop_b")):
            self._slider(left, key, name, 0, 90, 0, fmt="{:.0f} %", steps=90)

        self.lbl_size = section_label(left)
        self.lbl_size.pack(anchor="w", padx=8, pady=(18, 8))
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=6)
        self.w_var, self.h_var = ctk.StringVar(), ctk.StringVar()
        self.lock = ctk.BooleanVar(value=True)
        for var, tag in ((self.w_var, "w"), (self.h_var, "h")):
            e = ctk.CTkEntry(row, textvariable=var, width=76, height=30, justify="center", fg_color=SUNKEN, border_width=0,
                             text_color=TEXT)
            e.pack(side="left", padx=(0, 6))
            e.bind("<KeyRelease>", lambda ev, tg=tag: self._size_typed(tg))
        self.lock_chk = ctk.CTkCheckBox(row, text="", variable=self.lock, width=20, checkbox_width=18, checkbox_height=18,
                                        fg_color=ACCENT, hover_color=ACCENT, text_color=TEXT, font=font(12))
        self.lock_chk.pack(side="left")
        self.orig_btn = button(left, "", self._size_reset, kind="ghost", height=30)
        self.orig_btn.pack(anchor="w", padx=6, pady=(8, 0))

        self.lbl_adjust = section_label(left)
        self.lbl_adjust.pack(anchor="w", padx=8, pady=(18, 2))
        for key, lo, hi, neutral in FILTERS:
            self._slider(left, key, f"edit.f_{key}", lo, hi, neutral, fmt="{:.2f}", steps=100)
        self.reset_btn = button(left, "", self._reset, kind="ghost", height=32)
        self.reset_btn.pack(fill="x", padx=6, pady=(18, 8))

        self.save_btn = button(footer, "", self._save, kind="primary", icon="download", height=44)
        self.save_btn.grid(row=0, column=0, sticky="ew")
        self.copy_btn = button(footer, "", self._copy, kind="ghost", icon="copy", height=32)
        self.copy_btn.grid(row=1, column=0, sticky="ew", pady=(8, 0))

    def _slider(self, parent, key, name_key, lo, hi, neutral, fmt, steps):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(8, 0))
        name = label(row, "", 12)
        name.pack(side="left")
        self._slider_names.append((name, name_key))
        val = label(row, fmt.format(neutral), 12, muted=True)
        val.pack(side="right")
        var = ctk.DoubleVar(value=neutral)
        self.vars[key], self.val_lbl[key] = var, val
        self._neutral[key] = (neutral, fmt)
        slider(parent, from_=lo, to=hi, number_of_steps=steps, variable=var,
               command=lambda v, k=key, f=fmt: (self.val_lbl[k].configure(text=f.format(float(v))), self._changed())).pack(
            fill="x", padx=6)

    # ------------------------------------------------------------------ vista previa
    def _build_preview(self, body):
        card = Card(body)
        card.grid(row=0, column=1, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        self.canvas = ctk.CTkLabel(card, text="")
        self.empty = EmptyState(card, "edit", "", "")
        self.empty.grid(row=0, column=0)
        card.bind("<Configure>", lambda e: self._changed())
        self.info = label(card, "", 12, muted=True, anchor="w", justify="left", wraplength=500)
        self.info.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

    # ------------------------------------------------------------------ estado
    def _crop(self) -> tuple[float, float, float, float]:
        left, top = self.vars["cl"].get() / 100, self.vars["ct"].get() / 100
        r, b = 1 - self.vars["cr"].get() / 100, 1 - self.vars["cb"].get() / 100
        if r - left < 0.05:
            r = min(1.0, left + 0.05)
        if b - top < 0.05:
            b = min(1.0, top + 0.05)
        return (left, top, r, b)

    def _base_size(self) -> tuple[int, int]:
        """Tamaño tras recorte y giro (antes del cambio de tamaño)."""
        left, top, r, b = self._crop()
        w, h = self.img.size
        w, h = max(1, round((r - left) * w)), max(1, round((b - top) * h))
        return (h, w) if self.rot % 180 else (w, h)

    def params(self, with_resize: bool = True) -> EditParams:
        filters: dict[str, Any] = {k: round(float(self.vars[k].get()), 3) for k, *_ in FILTERS}
        p = EditParams(crop=self._crop(), rotate=self.rot, flip_h=self.flip_h.get(), flip_v=self.flip_v.get(),
                       grayscale=self.gray.get(), **filters)
        if with_resize and self.img is not None:
            try:
                w, h = int(self.w_var.get()), int(self.h_var.get())
                if (w, h) != self._base_size() and w > 0 and h > 0:
                    p.resize = (w, h)
            except ValueError:
                pass
        return p

    def _changed(self):
        if self._after is not None:
            self.after_cancel(self._after)
        self._after = self.after(70, self._refresh)

    def _refresh(self):
        self._after = None
        if self.img is None:
            return
        try:
            self._sync_size_if_needed()
            pv = edit.preview(self.img, self.params(with_resize=False), max_side=max(300, min(self.canvas.winfo_width(), 1100)))
        except ValueError as exc:
            self.info.configure(text=str(exc))
            return
        self.empty.grid_remove()
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        w = max(200, self.canvas.winfo_width() - 24)
        h = max(200, self.canvas.winfo_height() - 24)
        sc = min(w / pv.width, h / pv.height, 1.0)
        ci = ctk.CTkImage(light_image=pv, dark_image=pv, size=(max(1, int(pv.width * sc)), max(1, int(pv.height * sc))))
        self.canvas.configure(image=ci, text="")
        self._ref = ci
        bw, bh = self._base_size()
        rw, rh = self.params().resize or (bw, bh)
        self.info.configure(text=t("edit.info", w=self.img.width, h=self.img.height, rw=rw, rh=rh))

    # ------------------------------------------------------------------ tamaño
    def _sync_size_if_needed(self):
        """Si el usuario no ha tocado el tamaño, sigue al recorte y al giro."""
        if self._size_touched:
            return
        w, h = self._base_size()
        self.w_var.set(str(w))
        self.h_var.set(str(h))

    def _size_typed(self, which: str):
        self._size_touched = True
        if self.img is None or not self.lock.get():
            self._changed()
            return
        bw, bh = self._base_size()
        try:
            if which == "w":
                self.h_var.set(str(edit.fit_size((bw, bh), w=int(self.w_var.get()))[1]))
            else:
                self.w_var.set(str(edit.fit_size((bw, bh), h=int(self.h_var.get()))[0]))
        except ValueError:
            pass
        self._changed()

    def _size_reset(self):
        self._size_touched = False
        self._changed()

    # ------------------------------------------------------------------ acciones
    def _rotate(self, deg: int):
        self.rot = (self.rot + deg) % 360
        self._size_touched = False
        self._changed()

    def _reset(self):
        self.rot = 0
        for v in (self.flip_h, self.flip_v, self.gray):
            v.set(False)
        for k, var in self.vars.items():
            neutral, fmt = self._neutral[k]
            var.set(neutral)
            self.val_lbl[k].configure(text=fmt.format(neutral))
        self._size_touched = False
        self._changed()

    def _open(self):
        path = filedialog.askopenfilename(title=t("edit.open_title"),
                                          filetypes=[(t("edit.filetype_images"), "*.png *.jpg *.jpeg *.webp *.bmp")])
        if path:
            self.open_path(path)

    def open_path(self, path: str):
        try:
            self.img = edit.load(path)
        except Exception as exc:
            messagebox.showerror(t("edit.open_fail"), f"{type(exc).__name__}: {exc}")
            return
        self.path = Path(path)
        self.name_lbl.configure(text=t("edit.opened", name=self.path.name, w=self.img.width, h=self.img.height))
        self._reset()

    def _result(self):
        if self.img is None:
            messagebox.showinfo(t("edit.no_image_title"), t("edit.no_image_body"))
            return None
        try:
            return edit.apply(self.img, self.params())
        except ValueError as exc:
            messagebox.showwarning(t("edit.check_title"), str(exc))
            return None

    def _save(self):
        out = self._result()
        if out is None:
            return
        path = filedialog.asksaveasfilename(
            title=t("edit.save_title"), initialfile=(self.path.stem + "_editada") if self.path else "imagen",
            defaultextension=".png", filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("WebP", "*.webp")])
        if path:
            saved = edit.save(out, path)
            self.info.configure(text=t("edit.saved_in", path=saved))

    def _copy(self):
        out = self._result()
        if out is not None:
            self.info.configure(text=t("edit.copied") if clipboard.copy_image(out) else t("edit.copy_fail"))
