"""Página «Generar imagen»: Stable Diffusion local (SD 1.5 y SDXL en fp16) con descarga confirmada y verificada.

La generación y las descargas corren en hilos aparte; la interfaz solo recibe mensajes por una cola. Textos con t()."""
from __future__ import annotations

import logging
import os
import queue
import threading
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ..core.errors import Cancelled
from ..core.i18n import t
from ..images import clipboard
from ..images import models as mdl
from ..images.generate import GenerationError, GenParams, ImageGenerator
from .theme import ACCENT, BORDER, HOVER, MUTED, OK, RADIUS, SUNKEN, SURFACE, TEXT, WARN, font, label, option_menu, slider
from .widgets import Card, EmptyState, PageHeader, button, section_label

log = logging.getLogger(__name__)
PRESETS = {"512 × 512": (512, 512), "512 × 768": (512, 768), "768 × 512": (768, 512), "768 × 768": (768, 768),
           "1024 × 1024": (1024, 1024), "1024 × 768": (1024, 768), "768 × 1024": (768, 1024)}


class GenPage(ctk.CTkFrame):
    title = "Generar imagen"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.gen: ImageGenerator | None = None
        self.results: list = []
        self.current = 0
        self.working = False
        self._thumb_refs: list = []
        self._img_ref = None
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
        self._refresh_model_status()
        self.after(100, self._poll)

    # ------------------------------------------------------------------ protocolo de página
    def busy(self) -> bool:
        return self.working

    def shutdown(self):
        self.cancel.set()

    def shortcut(self, name: str):
        if name == "run":
            self._generate()

    def on_theme(self):
        pass

    def on_language(self):
        self._apply_texts()
        self._refresh_model_status()
        if self.results:
            self._show(self.current)

    def _apply_texts(self):
        self.header.set_texts(t("gen.title"), t("gen.subtitle"))
        for lbl, key in ((self.lbl_model, "gen.section_model"), (self.lbl_prompt, "gen.section_prompt"),
                         (self.lbl_params, "gen.section_params")):
            lbl.configure(text=t(key).upper())
        self.lbl_negative.configure(text=t("gen.negative"))
        self.lbl_steps.configure(text=t("gen.steps"))
        self.lbl_cfg.configure(text=t("gen.cfg"))
        self.lbl_res.configure(text=t("gen.resolution"))
        self.lbl_seed.configure(text=t("gen.seed"))
        self.lbl_batch.configure(text=t("gen.batch"))
        self.seed_entry.configure(placeholder_text=t("gen.seed_placeholder"))
        self.random_chk.configure(text=t("gen.seed_random"))
        self.dl_btn.configure(text=t("gen.download_btn"))
        self.gen_btn.configure(text=t("gen.generating") if self.working else t("gen.generate"))
        self.cancel_btn.configure(text=t("gen.cancel"))
        self.empty.set_texts(t("gen.empty_title"), t("gen.empty_hint"))
        self.btn_folder.configure(text=t("gen.open_folder"))
        self.btn_edit.configure(text=t("gen.edit"))
        self.btn_copy.configure(text=t("gen.copy"))
        self.btn_save.configure(text=t("gen.save_as"))
        self._upd_labels()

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

        self.lbl_model = section_label(left)
        self.lbl_model.pack(anchor="w", padx=8, pady=(6, 8))
        self.model_menu = option_menu(left, [m.title for m in mdl.CATALOG.values()], None, self._on_model)
        self.model_menu.set(mdl.CATALOG["sd15"].title)
        self.model_menu.pack(fill="x", padx=6)
        self.model_status = label(left, "", 12, muted=True, wraplength=280, justify="left", anchor="w")
        self.model_status.pack(anchor="w", padx=8, pady=(6, 0))
        self.dl_btn = button(left, "", self._download, kind="ghost", icon="download", height=32)
        self.dl_progress = ctk.CTkLabel(left, text="", font=font(11), text_color=MUTED, wraplength=280, justify="left")

        self.lbl_prompt = section_label(left)
        self.lbl_prompt.pack(anchor="w", padx=8, pady=(18, 8))
        self.prompt = ctk.CTkTextbox(left, height=92, wrap="word", fg_color=SUNKEN, text_color=TEXT, border_width=0, font=font(13))
        self.prompt.pack(fill="x", padx=6)
        self.lbl_negative = label(left, "", 12, muted=True, anchor="w")
        self.lbl_negative.pack(anchor="w", padx=8, pady=(10, 4))
        self.negative = ctk.CTkTextbox(left, height=52, wrap="word", fg_color=SUNKEN, text_color=TEXT, border_width=0, font=font(12))
        self.negative.pack(fill="x", padx=6)
        self.negative.insert("1.0", t("gen.negative_default"))

        self.lbl_params = section_label(left)
        self.lbl_params.pack(anchor="w", padx=8, pady=(18, 4))
        self.steps_var = ctk.IntVar(value=25)
        self.cfg_var = ctk.DoubleVar(value=7.0)
        self.w_var = ctk.IntVar(value=512)
        self.h_var = ctk.IntVar(value=512)
        self.lbl_steps, self.steps_lbl = self._slider_row(left, self.steps_var, 20, 50, 30)
        self.lbl_cfg, self.cfg_lbl = self._slider_row(left, self.cfg_var, 1, 15, 28)
        self.lbl_res = label(left, "", 12)
        self.lbl_res.pack(anchor="w", padx=8, pady=(12, 4))
        self.preset = option_menu(left, list(PRESETS), None, self._on_preset)
        self.preset.set("512 × 512")
        self.preset.pack(fill="x", padx=6)
        self.res_lbl = label(left, "", 11, muted=True, anchor="w", justify="left", wraplength=280)
        self.res_lbl.pack(anchor="w", padx=8, pady=(4, 0))

        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(12, 0))
        self.lbl_seed = label(row, "", 12)
        self.lbl_seed.pack(side="left")
        self.seed_var = ctk.StringVar(value="")
        self.seed_entry = ctk.CTkEntry(row, textvariable=self.seed_var, width=100, height=30, fg_color=SUNKEN, border_width=0,
                                       text_color=TEXT, placeholder_text="")
        self.seed_entry.pack(side="left", padx=8)
        self.random_var = ctk.BooleanVar(value=True)
        self.random_chk = ctk.CTkCheckBox(row, text="", variable=self.random_var, width=20, checkbox_width=18, checkbox_height=18,
                                          fg_color=ACCENT, hover_color=ACCENT, text_color=TEXT, font=font(12))
        self.random_chk.pack(side="left")
        row2 = ctk.CTkFrame(left, fg_color="transparent")
        row2.pack(fill="x", padx=6, pady=(12, 8))
        self.lbl_batch = label(row2, "", 12)
        self.lbl_batch.pack(side="left")
        self.batch = ctk.CTkSegmentedButton(row2, values=["1", "2", "3", "4"], selected_color=ACCENT, selected_hover_color=ACCENT,
                                            unselected_color=SUNKEN, unselected_hover_color=HOVER, text_color=TEXT, font=font(12))
        self.batch.set("1")
        self.batch.pack(side="left", padx=10, fill="x", expand=True)

        self.gen_btn = button(footer, "", self._generate, kind="primary", height=44)
        self.gen_btn.grid(row=0, column=0, sticky="ew")
        self.cancel_btn = button(footer, "", self.cancel.set, kind="ghost", height=30)
        self.progress = ctk.CTkProgressBar(footer, height=5, progress_color=ACCENT, fg_color=BORDER)
        self.progress.set(0)
        self.progress.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        self.status = label(footer, "", 12, muted=True, wraplength=320, justify="left", anchor="w")
        self.status.grid(row=3, column=0, sticky="w", pady=(4, 0))

    def _slider_row(self, parent, var, lo, hi, steps):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(10, 0))
        name = label(row, "", 12)
        name.pack(side="left")
        val = label(row, "", 12, muted=True)
        val.pack(side="right")
        slider(parent, from_=lo, to=hi, number_of_steps=steps, variable=var, command=lambda v: self._upd_labels()).pack(
            fill="x", padx=6)
        return name, val

    def _upd_labels(self):
        self.steps_lbl.configure(text=str(int(self.steps_var.get())))
        self.cfg_lbl.configure(text=f"{self.cfg_var.get():.1f}")
        self.res_lbl.configure(text=t("gen.res_info", w=self.w_var.get(), h=self.h_var.get(), native=self.model.native))

    @property
    def model(self) -> mdl.ImageModel:
        title = self.model_menu.get()
        return next(m for m in mdl.CATALOG.values() if m.title == title)

    def _on_preset(self, value):
        self.w_var.set(PRESETS[value][0])
        self.h_var.set(PRESETS[value][1])
        self._upd_labels()

    def _on_model(self, _):
        n = self.model.native
        self.preset.set(f"{n} × {n}")
        self._on_preset(f"{n} × {n}")
        self.steps_var.set(25 if n == 512 else 30)
        self._refresh_model_status()

    def _refresh_model_status(self):
        m = self.model
        self._upd_labels()
        if mdl.is_installed(m):
            self.model_status.configure(text=t("gen.installed", license=m.license, note=m.note), text_color=OK)
            self.dl_btn.pack_forget()
        else:
            self.model_status.configure(text=t("gen.not_installed", gb=f"{m.size_mb / 1000:.1f}", note=m.note), text_color=WARN)
            self.dl_btn.pack(fill="x", padx=6, pady=(8, 0), after=self.model_status)

    # ------------------------------------------------------------------ descargar
    def _download(self):
        m = self.model
        if self.working:
            return
        body = t("gen.dl_body", title=m.title, repo=m.repo, rev=m.revision[:10], license=m.license, gb=f"{m.size_mb / 1000:.1f}")
        if not messagebox.askyesno(t("gen.dl_title"), body):
            return
        self.working = True
        self.gen_btn.configure(state="disabled")
        self.dl_btn.configure(state="disabled")
        self.dl_progress.pack(anchor="w", padx=8, pady=(4, 0), after=self.dl_btn)
        threading.Thread(target=self._download_worker, args=(m,), daemon=True).start()

    def _download_worker(self, m):
        try:
            mdl.download(m, lambda s: self.q.put(("dl", s)))
            self.q.put(("dl_done",))
        except Exception as exc:
            log.exception("Descarga del modelo")
            self.q.put(("dl_error", f"{type(exc).__name__}: {exc}"))

    # ------------------------------------------------------------------ generar
    def _read_params(self) -> GenParams | None:
        seed = None
        if not self.random_var.get():
            try:
                seed = int(self.seed_var.get())
            except ValueError:
                messagebox.showerror(t("gen.bad_seed_title"), t("gen.bad_seed_body"))
                return None
        return GenParams(prompt=self.prompt.get("1.0", "end").strip(), negative=self.negative.get("1.0", "end").strip(),
                         steps=int(self.steps_var.get()), cfg=round(float(self.cfg_var.get()), 1),
                         width=int(self.w_var.get()), height=int(self.h_var.get()), seed=seed, batch=int(self.batch.get()))

    def _generate(self):
        if self.working:
            return
        m = self.model
        if not mdl.is_installed(m):
            messagebox.showinfo(t("gen.need_model_title"), t("gen.need_model_body"))
            return
        params = self._read_params()
        if params is None:
            return
        try:
            params.validate(m)
        except GenerationError as exc:
            messagebox.showwarning(t("gen.check_title"), str(exc))
            return
        if not self.app.begin_job("Generar imagen"):
            return
        if self.gen is None:
            self.gen = ImageGenerator(self.app.manager)
        self.cancel.clear()
        self.working = True
        self.gen_btn.configure(state="disabled", text=t("gen.generating"))
        self.cancel_btn.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.progress.set(0)
        self.status.configure(text=t("gen.preparing"))
        threading.Thread(target=self._gen_worker, args=(m.key, params), daemon=True).start()

    def _gen_worker(self, key: str, params: GenParams):
        try:
            self._generate_all(key, params)
        finally:
            self.app.end_job("Generar imagen")

    def _generate_all(self, key: str, params: GenParams):
        try:
            if self.gen is None:
                raise RuntimeError(t("gen.not_init"))
            res = self.gen.generate(key, params, self.cancel, lambda f, s: self.q.put(("progress", f, s)))
            self.q.put(("done", res))
        except Cancelled:
            self.q.put(("cancelled",))
        except GenerationError as exc:
            self.q.put(("error", str(exc)))
        except Exception as exc:
            log.exception("Generación de imagen")
            self.q.put(("error", f"{type(exc).__name__}: {exc}"))

    # ------------------------------------------------------------------ vista previa
    def _build_preview(self, body):
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)
        card = Card(right)
        card.grid(row=0, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        self.canvas = ctk.CTkLabel(card, text="")
        self.empty = EmptyState(card, "gen", "", "")
        self.empty.grid(row=0, column=0)
        card.bind("<Configure>", lambda e: self._show(self.current))
        self.thumbs = ctk.CTkFrame(right, fg_color="transparent")
        self.thumbs.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        bar = ctk.CTkFrame(right, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        bar.grid_columnconfigure(0, weight=1)
        self.info = label(bar, "", 12, muted=True, anchor="w", justify="left", wraplength=260)
        self.info.grid(row=0, column=0, sticky="ew")
        self.btn_folder = button(bar, "", self._open_folder, kind="ghost", icon="folder", height=32)
        self.btn_edit = button(bar, "", self._to_editor, kind="ghost", icon="edit", height=32)
        self.btn_copy = button(bar, "", self._copy, kind="ghost", icon="copy", height=32)
        self.btn_save = button(bar, "", self._save_as, kind="soft", icon="download", height=32)
        for col, b in enumerate((self.btn_folder, self.btn_edit, self.btn_copy, self.btn_save), 1):
            b.grid(row=0, column=col, padx=(6, 0))

    def _show(self, idx: int):
        if not self.results:
            return
        idx = max(0, min(idx, len(self.results) - 1))
        self.current = idx
        res = self.results[idx]
        self.empty.grid_remove()
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=10, pady=10)
        w = max(200, self.canvas.winfo_width() - 24)
        h = max(200, self.canvas.winfo_height() - 24)
        iw, ih = res.image.size
        sc = min(w / iw, h / ih, 1.5)
        img = ctk.CTkImage(light_image=res.image, dark_image=res.image, size=(max(1, int(iw * sc)), max(1, int(ih * sc))))
        self.canvas.configure(image=img, text="")
        self._img_ref = img
        self.info.configure(text=t("gen.info", seed=res.seed, w=iw, h=ih, name=res.path.name))

    def _fill_thumbs(self):
        for w in self.thumbs.winfo_children():
            w.destroy()
        self._thumb_refs.clear()
        if len(self.results) < 2:
            return
        for i, r in enumerate(self.results):
            th = r.image.copy()
            th.thumbnail((84, 84))
            ci = ctk.CTkImage(light_image=th, dark_image=th, size=th.size)
            self._thumb_refs.append(ci)
            ctk.CTkButton(self.thumbs, text="", image=ci, width=90, height=90, fg_color="transparent", hover_color=HOVER,
                          border_width=1, border_color=BORDER, command=lambda i=i: self._show(i)).pack(side="left", padx=(0, 6))

    # ------------------------------------------------------------------ acciones
    def _cur(self):
        if not self.results:
            messagebox.showinfo(t("gen.no_image_title"), t("gen.no_image_body"))
            return None
        return self.results[self.current]

    def _save_as(self):
        r = self._cur()
        if r is None:
            return
        path = filedialog.asksaveasfilename(title=t("gen.save_title"), initialfile=r.path.name, defaultextension=".png",
                                            filetypes=[("PNG", "*.png"), ("JPEG", "*.jpg"), ("WebP", "*.webp")])
        if path:
            from ..images import edit
            edit.save(r.image, path)
            self.status.configure(text=t("gen.saved_in", path=path))

    def _copy(self):
        r = self._cur()
        if r is None:
            return
        ok = clipboard.copy_image(r.image)
        self.status.configure(text=t("gen.copied") if ok else t("gen.copy_fail"))

    def _open_folder(self):
        mdl.OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(str(mdl.OUTPUTS_DIR))     # noqa: S606 (carpeta local propia)

    def _to_editor(self):
        r = self._cur()
        if r is not None:
            self.app.send_to_editor(str(r.path))

    # ------------------------------------------------------------------ cola
    def _poll(self):
        try:
            for _ in range(60):
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.after(120, self._poll)

    def _end_work(self):
        self.working = False
        self.gen_btn.configure(state="normal", text=t("gen.generate"))
        self.cancel_btn.grid_forget()
        self.dl_btn.configure(state="normal")

    def _handle(self, msg):
        kind = msg[0]
        if kind == "progress":
            self.progress.set(max(0.0, min(1.0, msg[1])))
            self.status.configure(text=msg[2])
        elif kind == "done":
            self._end_work()
            self.results = msg[1]
            self.progress.set(1.0)
            self.status.configure(text=t("gen.done", n=len(self.results)))
            self._fill_thumbs()
            self._show(0)
        elif kind == "cancelled":
            self._end_work()
            self.status.configure(text=t("gen.cancelled"))
        elif kind == "error":
            self._end_work()
            self.status.configure(text=t("gen.error", error=msg[1]))
            messagebox.showerror(t("gen.fail_title"), msg[1])
        elif kind == "dl":
            self.dl_progress.configure(text=msg[1])
        elif kind == "dl_done":
            self._end_work()
            self.dl_progress.pack_forget()
            self._refresh_model_status()
            messagebox.showinfo(t("gen.dl_done_title"), t("gen.dl_done_body"))
        elif kind == "dl_error":
            self._end_work()
            self.dl_progress.pack_forget()
            self._refresh_model_status()
            messagebox.showerror(t("gen.dl_fail_title"), msg[1])
