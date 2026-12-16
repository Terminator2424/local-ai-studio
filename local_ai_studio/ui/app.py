"""Ventana principal de Local AI Studio: menú lateral y páginas (Resumir PDF, Chat, Imágenes, Ajustes).

Las páginas se crean la primera vez que se abren (arranque rápido, y un módulo opcional que falte —por ejemplo torch—
no impide usar el resto). Una barra de estado muestra qué modelo ocupa la VRAM y cuánta queda libre.
"""
from __future__ import annotations

import importlib
import logging
import os
import threading
from tkinter import messagebox

import customtkinter as ctk

from ..core import hardware_detector, i18n, netguard, storage
from ..core.config import load_config
from ..core.logsetup import setup_logging
from ..core.model_manager import get_manager
from ..core.ollama_client import close_clients
from ..firstrun import check_setup, essentials_missing
from ..core.i18n import t
from . import icons, theme
from .theme import ACCENT, ACCENT_H, BG, HOVER, MUTED, SELECTED, SIDEBAR, SUNKEN, TEXT, font

try:  # arrastrar y soltar (opcional)
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    HAS_DND = False

log = logging.getLogger(__name__)

if HAS_DND:
    class _Base(ctk.CTk, TkinterDnD.DnDWrapper):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.TkdndVersion = TkinterDnD._require(self)
else:
    _Base = ctk.CTk  # type: ignore[misc]

# clave -> (texto del menú, módulo, clase)
PAGES = {
    "pdf": ("Resumir PDF", "pdf_page", "PdfPage"),
    "docs": ("Documentos", "docs_page", "DocsPage"),
    "chat": ("Chat", "chat_page", "ChatPage"),
    "study": ("Estudiar", "study_page", "StudyPage"),
    "gen": ("Generar imagen", "gen_page", "GenPage"),
    "edit": ("Editar imagen", "edit_page", "EditPage"),
    "audio": ("Transcribir Audio", "audio_page", "AudioPage"),
    "settings": ("Ajustes", "settings_page", "SettingsPage"),
}


NAV_ICONS = {"pdf": "pdf", "docs": "docs", "chat": "chat", "study": "study", "gen": "gen", "edit": "edit",
             "audio": "audio", "settings": "settings"}
SIDEBAR_W, SIDEBAR_COMPACT_W, COMPACT_BELOW = 232, 68, 1060
PREBUILD = ("chat", "docs", "study", "audio", "edit", "gen", "settings")  # precarga por turnos


class StudioApp(_Base):
    def __init__(self):
        super().__init__()
        setup_logging()
        netguard.install()          # nada de lo que ejecute esta ventana puede salir del equipo
        self.cfg = load_config()
        self.manager = get_manager(self.cfg)
        i18n.load()
        self.dark = theme.load_dark()
        self._compact = False
        self._closing = False
        self._resize_job = None
        self._tick_id = None
        self._cover: ctk.CTkFrame | None = None
        self._prebuild_failed: set[str] = set()
        self.has_dnd = HAS_DND
        self.pages: dict[str, ctk.CTkFrame] = {}
        self.active: str | None = None
        self._state_text = self.manager.state
        self.manager.listeners.append(self._on_manager_state)

        ctk.set_appearance_mode("dark" if self.dark else "light")
        ctk.set_default_color_theme("blue")
        self.title("Local AI Studio")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        sc = ctk.ScalingTracker.get_window_scaling(self)
        self.geometry(f"{min(1320, int(sw * 0.92 / sc))}x{min(780, int((sh - 120) * 0.9 / sc))}")
        self.minsize(860, 600)
        self.configure(fg_color=BG)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Configure>", self._on_resize, add="+")
        for key, name in (("<Control-o>", "open"), ("<Control-s>", "save"), ("<Control-Return>", "run")):
            self.bind(key, lambda e, n=name: self._shortcut(n))

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_sidebar()
        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew", padx=(24, 24), pady=(22, 6))
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)
        self._build_status()
        self._setup_dnd()
        self.show("pdf")
        self.after(500, self._tick_status)
        self.after(250, self._apply_size)
        self._cover = ctk.CTkFrame(self.content, fg_color=BG, corner_radius=0)
        ctk.CTkLabel(self._cover, text=t("common.loading"), font=font(14), text_color=MUTED).place(relx=0.5, rely=0.5, anchor="center")
        self._cover.place(x=0, y=0, relwidth=1, relheight=1)      # tapa el contenido hasta que todas las paginas esten construidas
        self._cover.lift()
        self.after(30, self._prebuild)
        if not os.environ.get("LOCAL_AI_STUDIO_SKIP_FIRSTRUN"):        # las pruebas automáticas lo desactivan (no hay Ollama en la CI)
            self.after(1800, self._first_run_check)
        threading.Thread(target=storage.auto_prune, daemon=True).start()      # mantiene la caché por debajo de su tope

    # ----------------------------------------------------------------- menú
    def _build_sidebar(self):
        self.side = ctk.CTkFrame(self, width=SIDEBAR_W, corner_radius=0, fg_color=SIDEBAR, border_width=0)
        self.side.grid(row=0, column=0, rowspan=2, sticky="nsw")
        self.side.pack_propagate(False)
        self.side.grid_propagate(False)

        brand = ctk.CTkFrame(self.side, fg_color="transparent")
        brand.pack(fill="x", padx=16, pady=(22, 18))
        ctk.CTkLabel(brand, text="", image=icons.brand(34)).pack(side="left")
        self.brand_text = ctk.CTkFrame(brand, fg_color="transparent")
        self.brand_text.pack(side="left", padx=(10, 0))
        self.brand_name = ctk.CTkLabel(self.brand_text, text=t("app.name"), font=font(15, "bold"), text_color=TEXT, anchor="w")
        self.brand_name.pack(anchor="w")
        self.brand_tag = ctk.CTkLabel(self.brand_text, text=t("brand.tagline"), font=font(11), text_color=MUTED, anchor="w")
        self.brand_tag.pack(anchor="w")

        self.nav: dict[str, ctk.CTkButton] = {}
        self.nav_bars: dict[str, ctk.CTkFrame] = {}
        for key in PAGES:
            row = ctk.CTkFrame(self.side, fg_color="transparent")
            row.pack(fill="x", padx=(8, 10), pady=1)
            bar = ctk.CTkFrame(row, width=3, height=20, corner_radius=2, fg_color="transparent")
            bar.pack(side="left", padx=(0, 5))
            btn = ctk.CTkButton(row, text=self._nav_text(key), image=icons.icon(NAV_ICONS[key], "muted"), compound="left",
                                anchor="w", height=40, corner_radius=10, fg_color="transparent", hover_color=HOVER,
                                text_color=MUTED, font=font(14), command=lambda k=key: self.show(k))
            btn.pack(side="left", fill="x", expand=True)
            self.nav[key] = btn
            self.nav_bars[key] = bar

        foot = ctk.CTkFrame(self.side, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=12, pady=(0, 16))
        self.btn_free_vram = ctk.CTkButton(foot, text=self._side_text("side.free_vram"), image=icons.icon("chip", "muted", 18),
                                           compound="left", anchor="w", height=34, corner_radius=8, fg_color="transparent",
                                           hover_color=HOVER, text_color=MUTED, font=font(13), command=self._free_vram)
        self.btn_free_vram.pack(fill="x", pady=(0, 8))
        langs = ctk.CTkFrame(foot, fg_color="transparent")
        langs.pack(fill="x", pady=(0, 10))
        self.lang_btns: dict[str, ctk.CTkButton] = {}
        for code in i18n.LANGUAGES:
            b = ctk.CTkButton(langs, text=code.upper(), width=52, height=28, corner_radius=8, font=font(12, "bold"),
                              command=lambda c=code: self._on_language(c))
            b.pack(side="left", padx=(0, 3))
            self.lang_btns[code] = b
        self._refresh_lang()
        self.dark_switch = ctk.CTkSwitch(foot, text=self._side_text("side.dark_mode"), command=self._toggle_dark,
                                         progress_color=ACCENT, font=font(12), text_color=MUTED)
        self.dark_switch.pack(anchor="w", padx=4)
        if self.dark:
            self.dark_switch.select()

    def _nav_text(self, key: str) -> str:
        return "" if self._compact else "  " + t(f"nav.{key}")

    def _side_text(self, key: str) -> str:
        return "" if self._compact else "  " + t(key)

    def _highlight(self, key: str):
        """Resalta la página activa en el menú: tinte, icono de acento y barra lateral."""
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=SELECTED if on else "transparent", text_color=TEXT if on else MUTED,
                        font=font(14, "bold" if on else "normal"), image=icons.icon(NAV_ICONS[k], "accent" if on else "muted"))
            self.nav_bars[k].configure(fg_color=ACCENT if on else "transparent")

    def _refresh_lang(self):
        for code, b in self.lang_btns.items():
            on = code == i18n.current()
            b.configure(fg_color=ACCENT if on else SUNKEN, hover_color=ACCENT_H if on else HOVER,
                        text_color="#ffffff" if on else MUTED)

    def _on_language(self, code: str):
        if code == i18n.current():
            return
        i18n.set_language(code)
        self._retranslate()

    def _retranslate(self):
        """Repinta los textos de la ventana principal y avisa a las páginas que sepan cambiar de idioma."""
        self.brand_name.configure(text=t("app.name"))
        self.brand_tag.configure(text=t("brand.tagline"))
        for key, btn in self.nav.items():
            btn.configure(text=self._nav_text(key))
        self.btn_free_vram.configure(text=self._side_text("side.free_vram"))
        self.dark_switch.configure(text=self._side_text("side.dark_mode"))
        self._refresh_lang()
        for p in self.pages.values():
            if hasattr(p, "on_language"):
                p.on_language()
        self._tick_status()

    def _set_compact(self, compact: bool):
        """Menú lateral reducido a iconos cuando la ventana es estrecha."""
        self._compact = compact
        self.side.configure(width=SIDEBAR_COMPACT_W if compact else SIDEBAR_W)
        if compact:
            self.brand_text.pack_forget()
        else:
            self.brand_text.pack(side="left", padx=(10, 0))
        for key, btn in self.nav.items():
            btn.configure(text=self._nav_text(key))
        self.btn_free_vram.configure(text=self._side_text("side.free_vram"))
        self.dark_switch.configure(text=self._side_text("side.dark_mode"))
        for b in self.lang_btns.values():
            b.configure(width=18 if compact else 52, font=font(10 if compact else 12, "bold"))

    def _on_resize(self, event):
        if event.widget is not self:
            return
        if self._resize_job is not None:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(150, self._apply_size)

    def _apply_size(self):
        self._resize_job = None
        compact = self.winfo_width() < COMPACT_BELOW
        if compact != self._compact:
            self._set_compact(compact)

    def _prebuild(self):
        """Crea las páginas que faltan, una por turno, mientras la ventana está en reposo: así abrirlas no se nota."""
        if self._closing:
            return
        pending = [k for k in PREBUILD if k in PAGES and k not in self.pages and k not in self._prebuild_failed]
        if not pending:
            if self._cover is not None:
                self._cover.destroy()
                self._cover = None
            return
        if self.manager.current_job is None and self.page(pending[0], quiet=True) is None:
            self._prebuild_failed.add(pending[0])
        self.after(10, self._prebuild)

    def _build_status(self):
        bar = ctk.CTkFrame(self, fg_color="transparent", height=26)
        bar.grid(row=1, column=1, sticky="ew", padx=(24, 24), pady=(0, 8))
        bar.grid_columnconfigure(0, weight=1)
        self.status_lbl = ctk.CTkLabel(bar, text="", anchor="w", font=font(11), text_color=MUTED)
        self.status_lbl.grid(row=0, column=0, sticky="ew")

    def _on_manager_state(self, state: str):
        self._state_text = state            # se muestra en el siguiente ciclo del hilo principal (no se toca Tk desde otro hilo)

    def _first_run_check(self) -> None:
        """Si falta algo imprescindible (Ollama o un modelo de chat), lo dice una vez y abre Ajustes con las instrucciones."""
        try:
            missing = essentials_missing(check_setup(self.cfg))
        except Exception:
            log.exception("No se pudo comprobar el primer arranque")
            return
        if not missing:
            return
        text = "\n\n".join(f"• {s.title}: {s.detail}\n   {s.fix}" for s in missing)
        if messagebox.askyesno(t("app.first_run_title"), f"{text}\n\n{t('app.first_run_ask')}"):
            from .model_manager import open_manager
            open_manager(self, self.cfg)
        self.show("settings")

    def job_busy(self) -> bool:
        """¿Hay un trabajo pesado en curso? Si lo hay, avisa al usuario (para comprobarlo antes de guardar nada)."""
        other = self.manager.current_job
        if other:
            self._tell_busy(other)
        return bool(other)

    def begin_job(self, name: str) -> bool:
        """Reserva la GPU para `name`; si otro trabajo la tiene, lo explica y devuelve False."""
        other = self.manager.begin_job(name)
        if other:
            self._tell_busy(other)
        return other is None

    def end_job(self, name: str) -> None:
        self.manager.end_job(name)

    @staticmethod
    def _tell_busy(other: str) -> None:
        messagebox.showinfo(t("app.busy_title"), t("app.busy_body", other=other))

    # --- FUNCIÓN PARA LIBERAR LA VRAM ---
    def _free_vram(self):
        if self.job_busy():
            return
        self.status_lbl.configure(text=t("status.freeing"))

        def work():
            try:
                self.manager.free_all()
            finally:
                self.after(0, lambda: self.status_lbl.configure(text=t("status.freed")))
                self.after(3000, self._tick_status)
        threading.Thread(target=work, daemon=True).start()
    # ------------------------------------

    def _tick_status(self):
        if self._tick_id is not None:
            self.after_cancel(self._tick_id)         # una sola cadena de actualización, aunque se llame a mano
        free = ""
        try:
            info = hardware_detector._nvml()
            if info is not None:
                free = t("status.vram", free=f"{info.vram_free_gb:.1f}", total=f"{info.vram_total_gb:.1f}")
        except Exception as exc:
            log.debug("No se pudo leer la VRAM: %s", exc)
        mem = t("status.in_memory", state=self._state_text) if self._state_text != "libre" else t("status.no_model")
        job = t("status.working", job=self.manager.current_job) if self.manager.current_job else ""
        self.status_lbl.configure(text="  ·  ".join(x for x in (job, mem, free) if x))
        self._tick_id = self.after(2500, self._tick_status)

    # --------------------------------------------------------------- páginas
    def page(self, key: str, quiet: bool = False):
        """La página `key`, creándola si hace falta (quiet: sin diálogos de error, para la precarga)."""
        if key not in self.pages:
            _, mod, cls = PAGES[key]
            try:
                klass = getattr(importlib.import_module(f"{__package__}.{mod}"), cls)
                self.pages[key] = klass(self.content, self)
            except Exception as exc:
                log.exception("No se pudo abrir la página %s", key)
                if not quiet:
                    messagebox.showerror(t("app.open_failed"), f"{t('nav.' + key)}\n\n{type(exc).__name__}: {exc}")
                return None
        return self.pages[key]

    def show(self, key: str):
        loading = None
        if key not in self.pages:
            # primera vez: se marca ya la página en el menú y se muestra «Cargando…» mientras se construye
            loading = ctk.CTkLabel(self.content, text=t("common.loading"), font=font(14), text_color=MUTED)
            loading.grid(row=0, column=0)
            self._highlight(key)
            self.update_idletasks()
        page = self.page(key)
        if loading is not None:
            loading.destroy()
        if page is None:
            current = self.pages.get(self.active or "")
            if current is not None and self.active:
                current.grid(row=0, column=0, sticky="nsew")
                self._highlight(self.active)
            return
        page.grid(row=0, column=0, sticky="nsew")      # todas las paginas comparten la celda: la activa se sube, sin redibujar
        page.tkraise()
        self.active = key
        self._highlight(key)
        if hasattr(page, "on_show"):
            page.on_show()

    def send_to_editor(self, path: str):
        """Desde «Generar imagen»: abre la imagen en «Editar imagen»."""
        page = self.page("edit")
        if page is not None:
            self.show("edit")
            page.open_path(path)

    # ------------------------------------------------------------------ tema
    def _toggle_dark(self):
        self.dark = bool(self.dark_switch.get())
        ctk.set_appearance_mode("dark" if self.dark else "light")
        theme.save_dark(self.dark)
        for p in self.pages.values():
            if hasattr(p, "on_theme"):
                p.on_theme()

    # --------------------------------------------------------------- eventos
    def _shortcut(self, name: str):
        page = self.pages.get(self.active or "")
        if page is not None and hasattr(page, "shortcut"):
            page.shortcut(name)

    def _setup_dnd(self):
        if not HAS_DND:
            return
        try:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<Drop>>", self._on_drop)
        except Exception as exc:
            log.warning("Drag & drop no disponible: %s", exc)

    def _on_drop(self, event):
        paths = [str(p) for p in self.tk.splitlist(event.data)]
        if self.active == "audio" and paths and hasattr(self.pages["audio"], "set_file"):
            self.pages["audio"].set_file(paths[0])
            return
        images = [p for p in paths if p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp"))]
        if images and self.active == "edit":
            self.pages["edit"].open_path(images[0])
        elif any(p.lower().endswith(".pdf") for p in paths):
            self.show("pdf")
            self.pages["pdf"].add_paths(paths)

    def _on_close(self):
        busy = [t(f"nav.{k}") for k, p in self.pages.items() if hasattr(p, "busy") and p.busy()]
        if busy and not messagebox.askyesno(t("app.quit_title"), t("app.quit_busy", jobs=", ".join(busy))):
            return
        self._closing = True
        for p in self.pages.values():
            if hasattr(p, "shutdown"):
                p.shutdown()
        close_clients()
        self.destroy()


def run():
    StudioApp().mainloop()
