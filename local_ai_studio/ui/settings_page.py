"""Página «Ajustes / Diagnóstico»: idioma, GPU, VRAM, PyTorch/CUDA, modelos de Ollama e imágenes, y control de lo cargado.

Las comprobaciones lentas (importar torch, listar modelos) corren en un hilo; las descargas solo empiezan si lo confirmas."""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
from tkinter import messagebox

import customtkinter as ctk

from ..chat.engine import MODEL_INFO, ChatEngine, model_detail, model_label
from ..core import hardware_detector as hw
from ..core import i18n, netguard, storage
from ..core.i18n import t
from ..firstrun import check_setup, essentials_missing, format_steps
from ..images import models as mdl
from . import icons
from .theme import ACCENT, ACCENT_H, BORDER, ERR, HOVER, OK, SUNKEN, TEXT, WARN, font, label
from .widgets import Card, PageHeader, autowrap, button

log = logging.getLogger(__name__)
EXTRA_MODELS = {"nomic-embed-text": "set.extra_nomic"}


def torch_report() -> dict:
    """Estado de PyTorch/CUDA. Importa torch, así que se llama desde un hilo."""
    try:
        import torch
        cuda = torch.cuda.is_available()
        return {"version": torch.__version__, "cuda": cuda, "cuda_version": torch.version.cuda,
                "device": torch.cuda.get_device_name(0) if cuda else None}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


class SettingsPage(ctk.CTkFrame):
    title = "Ajustes"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.cfg = app.cfg
        self.q: queue.Queue = queue.Queue()
        self.engine = ChatEngine(self.cfg)
        self.manager = app.manager
        self.pulling = False
        self.report_text = ""
        self.torch_text = ""
        self.cancel = threading.Event()
        self._data: dict | None = None
        self._torch: dict | None = None
        self._steps: list | None = None
        self._last_refresh = 0.0
        self._titles: list[tuple[ctk.CTkLabel, str]] = []
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = PageHeader(self)
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.btn_refresh = button(self.header.actions, "", self.refresh, kind="ghost", icon="refresh", height=32)
        self.btn_refresh.pack(side="left", padx=(0, 6))
        self.btn_copy = button(self.header.actions, "", self._copy, kind="soft", icon="copy", height=32)
        self.btn_copy.pack(side="left")
        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=BORDER,
                                             scrollbar_button_hover_color=HOVER)
        self.scroll.grid(row=1, column=0, sticky="nsew")
        self.after(100, self._poll)
        self._build()
        self._apply_texts()
        self.refresh()

    # ------------------------------------------------------------------ protocolo de página
    def busy(self) -> bool:
        return self.pulling

    def shutdown(self):
        self.cancel.set()

    def on_theme(self):
        pass

    def on_show(self):
        if time.monotonic() - self._last_refresh > 4:       # volver a la pestaña no debe relanzar las comprobaciones siempre
            self.refresh()

    def on_language(self):
        self._apply_texts()
        self._refresh_lang()
        if self._torch is not None:
            self._show_torch(self._torch)
        if self._data is not None:
            self._show_data(self._data)
        else:
            self._show_network()

    def _apply_texts(self):
        self.header.set_texts(t("set.title"), t("set.subtitle"))
        self.btn_refresh.configure(text=t("set.refresh"))
        self.btn_copy.configure(text=t("set.copy_report"))
        for lbl, key in self._titles:
            lbl.configure(text=t(key))
        self.models_btn.configure(text=t("set.models_btn"))
        self.free_btn.configure(text=t("set.free_btn"))
        self.lang_note.configure(text=t("set.lang_note"))
        self.disk_note.configure(text=t("set.disk_note"))

    # ------------------------------------------------------------------ construcción
    def _card(self, title_key: str) -> Card:
        card = Card(self.scroll)
        card.pack(fill="x", pady=(0, 12), padx=2)
        lbl = label(card, "", 14, "bold")
        lbl.pack(anchor="w", padx=18, pady=(14, 6))
        self._titles.append((lbl, title_key))
        return card

    def _text(self, card, pady=(0, 14), **kw) -> ctk.CTkLabel:
        lbl = label(card, "", 13, justify="left", anchor="w", wraplength=700, **kw)
        lbl.pack(anchor="w", padx=18, pady=pady, fill="x")
        autowrap(lbl, card, pad=40, minimum=220)
        return lbl

    def _build(self):
        card = self._card("set.card_lang")
        self.lang_note = self._text(card, pady=(0, 6), muted=True)
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(anchor="w", padx=18, pady=(0, 14))
        self.lang_btns: dict[str, ctk.CTkButton] = {}
        for code, name in i18n.LANGUAGES.items():
            b = ctk.CTkButton(row, text=name, width=110, height=32, corner_radius=8, font=font(13, "bold"),
                              command=lambda c=code: self._set_lang(c))
            b.pack(side="left", padx=(0, 8))
            self.lang_btns[code] = b
        self._refresh_lang()

        card = self._card("set.card_setup")
        self.setup_lbl = self._text(card, pady=(0, 8))
        self.models_btn = button(card, "", self._open_models, kind="primary", icon="download")
        self.models_btn.pack(anchor="w", padx=18, pady=(0, 14))

        card = self._card("set.card_hw")
        self.hw_lbl = self._text(card)
        card = self._card("set.card_cfg")
        self.cfg_lbl = self._text(card)
        card = self._card("set.card_torch")
        self.torch_lbl = self._text(card)
        card = self._card("set.card_mem")
        self.mem_lbl = self._text(card, pady=(0, 8))
        self.free_btn = button(card, "", self._free, kind="ghost", icon="chip", height=32)
        self.free_btn.pack(anchor="w", padx=18, pady=(0, 14))
        card = self._card("set.card_net")
        self.net_lbl = self._text(card)

        card = self._card("set.card_llm")
        self.llm_rows = ctk.CTkFrame(card, fg_color="transparent")
        self.llm_rows.pack(fill="x", padx=18, pady=(0, 6))
        self.llm_rows.grid_columnconfigure(0, weight=1)
        self.pull_lbl = label(card, "", 12, muted=True, anchor="w", justify="left", wraplength=700)
        self.pull_lbl.pack(anchor="w", padx=18, pady=(0, 12))
        autowrap(self.pull_lbl, card, pad=40, minimum=220)

        card = self._card("set.card_img")
        self.img_rows = ctk.CTkFrame(card, fg_color="transparent")
        self.img_rows.pack(fill="x", padx=18, pady=(0, 14))
        self.img_rows.grid_columnconfigure(0, weight=1)

        card = self._card("set.card_disk")
        self.disk_rows = ctk.CTkFrame(card, fg_color="transparent")
        self.disk_rows.pack(fill="x", padx=18, pady=(0, 6))
        self.disk_rows.grid_columnconfigure(0, weight=1)
        self.disk_note = label(card, "", 11, muted=True, justify="left", anchor="w", wraplength=700)
        self.disk_note.pack(anchor="w", padx=18, pady=(0, 14), fill="x")
        autowrap(self.disk_note, card, pad=40, minimum=220)

    def _set_lang(self, code: str):
        if code != i18n.current():
            self.app._on_language(code)

    def _refresh_lang(self):
        for code, b in self.lang_btns.items():
            on = code == i18n.current()
            b.configure(fg_color=ACCENT if on else SUNKEN, hover_color=ACCENT_H if on else HOVER,
                        text_color="#ffffff" if on else TEXT)

    # ------------------------------------------------------------------ refrescar
    def refresh(self):
        self._last_refresh = time.monotonic()
        threading.Thread(target=self._gather, daemon=True).start()

    def _gather(self):
        try:
            info = hw.detect(force=True)
            installed = self.engine.installed()
            running = self.manager.running_llms()
            data = {"info": info, "installed": installed, "running": running,
                    "cfg": hw.describe(self.cfg), "storage": storage.usage()}
        except Exception as exc:
            data = {"error": str(exc)}
        self.q.put(("data", data))
        report = torch_report()
        self.q.put(("torch", report))
        if "installed" in data:
            self.q.put(("setup", check_setup(self.cfg, torch=report, installed=data["installed"])))

    def _poll(self):
        try:
            for _ in range(20):
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.after(150, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "setup":
            self._steps = msg[1]
            missing = essentials_missing(self._steps)
            self.setup_lbl.configure(text=format_steps(self._steps), text_color=ERR if missing else TEXT)
        elif kind == "data":
            self._data = msg[1]
            self._show_data(msg[1])
        elif kind == "torch":
            self._torch = msg[1]
            self._show_torch(msg[1])
        elif kind == "pull":
            self.pull_lbl.configure(text=msg[1])
        elif kind == "pull_done":
            self.pulling = False
            self.pull_lbl.configure(text=t("set.pull_done", name=msg[1]))
            self.refresh()
        elif kind == "pull_error":
            self.pulling = False
            self.pull_lbl.configure(text=msg[1])

    def _show_torch(self, r: dict):
        if "error" in r:
            txt, col = t("set.torch_err", error=r["error"]), ERR
        elif r["cuda"]:
            txt, col = t("set.torch_ok", version=r["version"], cuda=r["cuda_version"], device=r["device"]), OK
        else:
            txt, col = t("set.torch_nocuda", version=r["version"]), WARN
        self.torch_lbl.configure(text=txt, text_color=col)
        self.torch_text = txt

    def _status_row(self, parent, row: int, have: bool, title: str, detail: str = "") -> ctk.CTkFrame:
        """Fila con icono (marca si está instalado) y título; devuelve el marco para añadir el botón a la derecha."""
        box = ctk.CTkFrame(parent, fg_color="transparent")
        box.grid(row=row, column=0, sticky="ew", pady=4)
        box.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(box, text="", image=icons.icon("check" if have else "close", "accent" if have else "muted", 14)).grid(
            row=0, column=0, padx=(0, 8), sticky="n", pady=2)
        label(box, title, 13, "bold" if have else "normal", anchor="w", justify="left", wraplength=480).grid(
            row=0, column=1, sticky="w")
        if detail:
            label(box, detail, 11, muted=True, anchor="w", justify="left", wraplength=480).grid(row=1, column=1, sticky="w")
        return box

    def _show_data(self, d):
        if "error" in d:
            self.hw_lbl.configure(text=t("set.hw_fail", error=d["error"]), text_color=ERR)
            return
        i = d["info"]
        lines = [t("set.gpu", name=i.gpu_name), t("set.vram", free=f"{i.vram_free_gb:.1f}", total=f"{i.vram_total_gb:.1f}"),
                 t("set.ram", ram=f"{i.ram_gb:.0f}"), *i.notes]
        self.hw_lbl.configure(text="\n".join(lines), text_color=TEXT)
        self.cfg_lbl.configure(text=d["cfg"], text_color=TEXT)
        self._show_network()
        running = d["running"]
        state = self.manager.state
        loaded = ", ".join(running) if running else t("set.mem_nothing")
        self.mem_lbl.configure(text=t("set.mem_text", state=state, loaded=loaded))
        self.report_text = "\n".join(["== Local AI Studio ==", *lines, d["cfg"], f"{state}", self.torch_text,
                                      "Ollama: " + ", ".join(sorted(d["installed"]))])
        for w in self.llm_rows.winfo_children():
            w.destroy()
        for n, name in enumerate((*MODEL_INFO, *EXTRA_MODELS)):
            have = any(m == name or m == name + ":latest" for m in d["installed"])
            head = model_label(name) if name in MODEL_INFO else name
            detail = model_detail(name) if name in MODEL_INFO else t(EXTRA_MODELS[name])
            box = self._status_row(self.llm_rows, n, have, head, detail)
            if not have:
                button(box, t("set.pull_btn"), lambda nm=name: self._pull(nm), kind="ghost", icon="download", height=28).grid(
                    row=0, column=2, rowspan=2, padx=(8, 0))
        for w in self.img_rows.winfo_children():
            w.destroy()
        for n, m in enumerate(mdl.CATALOG.values()):
            have = mdl.is_installed(m)
            box = self._status_row(self.img_rows, n, have, m.title, f"≈ {m.size_mb / 1000:.1f} GB · {m.license}")
            if have:
                button(box, t("set.verify_btn"), lambda mm=m: self._verify(mm), kind="ghost", height=28).grid(
                    row=0, column=2, rowspan=2, padx=(8, 0))
            else:
                label(box, t("set.from_gen"), 11, muted=True).grid(row=0, column=2, rowspan=2, padx=(8, 0))
        self._show_storage(d["storage"])

    def _show_network(self):
        """La barrera de red a la vista: activa o no, y los intentos de conexión externa que bloqueó."""
        if not netguard.is_active():
            self.net_lbl.configure(text=t("set.net_off"), text_color=ERR)
            return
        blocked = netguard.blocked_attempts()
        text = t("set.net_on") + "\n" + t("set.net_blocked", n=len(blocked))
        if blocked:
            text += "".join(f"\n  - {b}" for b in blocked[-5:])
        self.net_lbl.configure(text=text, text_color=WARN if blocked else OK)

    def _show_storage(self, rows):
        for w in self.disk_rows.winfo_children():
            w.destroy()
        for n, (area, size) in enumerate(rows):
            box = ctk.CTkFrame(self.disk_rows, fg_color="transparent")
            box.grid(row=n, column=0, sticky="ew", pady=4)
            box.grid_columnconfigure(0, weight=1)
            label(box, f"{area.title}: {storage.human(size)}", 13, "bold", anchor="w").grid(row=0, column=0, sticky="w")
            label(box, area.note, 11, muted=True, anchor="w", justify="left", wraplength=460).grid(row=1, column=0, sticky="w")
            bar = ctk.CTkFrame(box, fg_color="transparent")
            bar.grid(row=0, column=1, rowspan=2, padx=(8, 0))
            if area.clearable and size:
                button(bar, t("set.clear_btn"), lambda a=area, s=size: self._clear(a, s), kind="ghost", height=28).pack(
                    side="left", padx=(0, 6))
            button(bar, t("set.open_btn"), lambda a=area: self._open_folder(a), kind="ghost", icon="folder", height=28).pack(
                side="left")

    # ------------------------------------------------------------------ acciones
    def _clear(self, area, size: int):
        if not messagebox.askyesno(t("set.clear_title"), t("set.clear_body", size=storage.human(size), area=area.title)):
            return

        def work():
            freed = storage.clear(area.key)
            self.q.put(("pull", t("set.freed", area=area.title, size=storage.human(freed))))
            self.refresh()
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _open_folder(area):
        area.path.mkdir(parents=True, exist_ok=True)
        os.startfile(str(area.path))                # noqa: S606  (carpeta fija de la aplicación, no entrada del usuario)

    def _pull(self, name: str):
        if self.pulling:
            return
        if not messagebox.askyesno(t("set.pull_title"), t("set.pull_body", name=name)):
            return
        self.pulling = True
        self.cancel.clear()
        threading.Thread(target=self._pull_worker, args=(name,), daemon=True).start()

    def _pull_worker(self, name: str):
        try:
            self.engine.pull(name, lambda f, s: self.q.put(("pull", f"{name}: {s}" + (f" {f * 100:.0f} %" if f else ""))),
                             self.cancel)
            self.q.put(("pull_done", name))
        except Exception as exc:
            self.q.put(("pull_error", f"{type(exc).__name__}: {exc}"))

    def _open_models(self):
        """Abre el gestor de modelos de Ollama; al cerrarlo se actualiza el diagnóstico."""
        from .model_manager import open_manager
        open_manager(self.app, self.app.cfg, on_close=self.refresh)

    def _verify(self, m):
        def work():
            bad = mdl.verify(m)
            key, names = ("set.verify_ok", m.title) if not bad else ("set.verify_bad", ", ".join(bad))
            self.q.put(("pull", t(key, names=names)))
        threading.Thread(target=work, daemon=True).start()
        self.pull_lbl.configure(text=t("set.verifying", title=m.title))

    def _free(self):
        if self.app.job_busy():          # liberar la VRAM en pleno trabajo lo rompería
            return

        def work():
            try:
                self.manager.free_all()
            finally:
                self.q.put(("pull", t("set.vram_freed")))
                self.refresh()
        threading.Thread(target=work, daemon=True).start()

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.report_text)
