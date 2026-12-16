"""Página «Resumir PDF»: elegir PDF, nivel, Resumir, resultado y Guardar/Copiar; lo demás, plegado.

El procesamiento corre en un hilo aparte y se comunica con la interfaz mediante una cola. Los textos salen de t()."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ..core.config import load_config
from ..core.errors import Cancelled, PDFError
from ..core.hardware_detector import describe as describe_hardware
from ..core.i18n import t
from ..core.logsetup import setup_logging
from ..core.paths import CACHE_DIR, SUMMARIES_DIR
from ..core.pdf_export import export_pdf
from ..core.textutil import fmt_time, safe_name
from ..pdf.summarizer import UI, Summarizer
from . import icons
from .theme import (ACCENT, BORDER, ERR, FONT, HOVER, LOG_COLORS, MUTED, OK, RADIUS, SELECTED, SUNKEN, SURFACE, TEXT, WARN, font,
                    label, option_menu)
from .widgets import Card, DropZone, EmptyState, PageHeader, button, section_label

try:  # visor HTML con fórmulas dibujadas (matplotlib); si falta, se usa un visor de texto
    from tkinterweb import HtmlFrame
    HAS_WEB = True
except Exception:
    HAS_WEB = False

log = logging.getLogger(__name__)

# Los ids internos no cambian (los usan la configuración y el resumidor); lo que se muestra sale de t().
LEVELS = ["Texto limpio", "Compacto IA", "Normal", "Detallado"]
LEVEL_SLUGS = {"Texto limpio": "clean", "Compacto IA": "compact", "Normal": "normal", "Detallado": "detailed"}
LANG_IDS = {"Auto-detectar": "auto", "Español": "es", "English": "en"}
STATUS_SLUGS = {"procesando": "running", "listo": "done", "caché": "done", "error": "error", "cancelado": "cancelled"}
N_STEPS = 7
STEP_ORDER = {"extract": 1, "vision": 2, "figures": 3, "map": 4, "verify": 5, "reduce": 6, "refine": 7}


class QueueUI(UI):
    """Los callbacks del hilo de trabajo solo ponen mensajes en una cola (thread-safe)."""
    def __init__(self, q: queue.Queue):
        self.q = q

    def progress(self, frac, msg):
        self.q.put(("progress", frac, msg))

    def log(self, msg):
        self.q.put(("log", msg))

    def live(self, text):
        pass

    def phase(self, key):
        self.q.put(("phase", key))

    def stats(self, **kw):
        self.q.put(("stats", kw))


class _Prefixed(UI):
    """Antepone «[k/N]» al estado de progreso cuando hay varios PDFs."""
    def __init__(self, inner: UI, n: int, total: int):
        self.inner, self.n, self.total = inner, n, total

    def progress(self, frac, msg):
        self.inner.progress(frac, f"[{self.n}/{self.total}] {msg}" if self.total > 1 else msg)

    def log(self, msg):
        self.inner.log(msg)

    def live(self, text):
        self.inner.live(text)

    def phase(self, key):
        self.inner.phase(key)

    def stats(self, **kw):
        self.inner.stats(**kw)


class QueueLogHandler(logging.Handler):
    """Muestra en el registro las advertencias y errores del logger."""
    def __init__(self, q):
        super().__init__(level=logging.WARNING)
        self.q = q

    def emit(self, record):
        self.q.put(("log", record.getMessage(), "warn"))


class PdfPage(ctk.CTkFrame):
    title = "Resumir PDF"
    QUEUE_FILE = CACHE_DIR / "queue.json"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.cfg = app.cfg
        self.q: queue.Queue = queue.Queue()
        setup_logging(QueueLogHandler(self.q))
        self.cancel = threading.Event()
        self.files: list[dict] = []          # {path, status, result}
        self.current: int | None = None
        self.current_md = ""
        self.t0, self.frac, self.step = 0.0, 0.0, 0
        self.running = False
        self.opts_open = False
        self.log_open = False
        self._html_token = 0
        self._status_key: str | None = "pdf.ready"
        self._last_stats: dict | None = None

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = PageHeader(self)
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=0, minsize=330)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_left(body)
        self._build_main(body)
        self._apply_texts()
        self._apply_log_colors()
        self.after(100, self._poll)
        self._show_empty()
        self.after(900, self._restore_queue)

    # ------------------------------------------------------------------ protocolo de página
    @property
    def dark(self) -> bool:
        return self.app.dark

    def on_theme(self):
        self._apply_log_colors()
        if self.current_md:
            self._render(self.current_md)
        else:
            self._show_empty()

    def on_language(self):
        self._apply_texts()
        self._refresh_list()
        if self._last_stats is not None:
            self._set_stats(self._last_stats)

    def busy(self) -> bool:
        return self.running

    def shutdown(self):
        self.cancel.set()

    def add_paths(self, paths):
        """Para el arrastrar y soltar de la ventana principal."""
        self._add_paths(paths)

    def shortcut(self, name: str):
        {"open": self._add_files, "save": self._save, "run": self._start}.get(name, lambda: None)()

    def _apply_log_colors(self):
        box = self.log_box._textbox
        for tag, color in LOG_COLORS["dark" if self.dark else "light"].items():
            box.tag_configure(tag, foreground=color)

    # ------------------------------------------------------------------ textos
    def _level_name(self, level_id: str) -> str:
        return t(f"pdf.level.{LEVEL_SLUGS[level_id]}")

    def _level_id(self) -> str:
        shown = self.level_var.get()
        return next((k for k in LEVELS if self._level_name(k) == shown), LEVELS[0])

    def _lang_name(self, lang_id: str) -> str:
        return t(f"pdf.lang.{LANG_IDS[lang_id]}")

    def _lang_choice(self) -> str:
        shown = self.lang_var.get()
        return next((k for k in LANG_IDS if self._lang_name(k) == shown), "Auto-detectar")

    def _apply_texts(self):
        self.header.set_texts(t("pdf.title"), t("pdf.subtitle"))
        self.lbl_doc.configure(text=t("pdf.section_doc").upper())
        self.lbl_level.configure(text=t("pdf.section_level").upper())
        self.drop.set_texts(t("pdf.drop_title") if self.app.has_dnd else t("pdf.drop_title_nodnd"), t("pdf.drop_hint"))
        self.folder_btn.configure(text=t("pdf.add_folder"))
        current = self._level_id()
        self.level_menu.configure(values=[self._level_name(k) for k in LEVELS])
        self.level_var.set(self._level_name(current))
        self.detail_hint.configure(text=t(f"pdf.hint.{LEVEL_SLUGS[current]}"))
        self.opts_btn.configure(text=t("pdf.options"))
        lang = self._lang_choice()
        self.lang_menu.configure(values=[self._lang_name(k) for k in LANG_IDS])
        self.lang_var.set(self._lang_name(lang))
        self.lbl_lang.configure(text=t("pdf.opt_language"))
        for sw, key in zip(self.switches, ("pdf.opt_math", "pdf.opt_double", "pdf.opt_verify", "pdf.opt_figures", "pdf.opt_cache"),
                           strict=True):
            sw.configure(text=t(key))
        for lbl, key in zip(self.num_labels, ("pdf.chunk", "pdf.overlap", "pdf.iter"), strict=True):
            lbl.configure(text=t(key))
        self.run_btn.configure(text=t("pdf.running") if self.running else t("pdf.run"))
        self.cancel_btn.configure(text=t("pdf.cancel"))
        self.copy_btn.configure(text=t("pdf.copy"))
        self.save_btn.configure(text=t("pdf.save"))
        self.log_btn.configure(text=t("pdf.log"))
        self.empty.set_texts(t("pdf.empty_title"), t("pdf.empty_hint"))
        if self._status_key:
            self.status_lbl.configure(text=t(self._status_key))

    def _set_status(self, key: str):
        """Estado fijo que se vuelve a traducir al cambiar de idioma."""
        self._status_key = key
        self.status_lbl.configure(text=t(key))

    def _set_status_text(self, text: str):
        self._status_key = None
        self.status_lbl.configure(text=text)

    # ------------------------------------------------------------------ columna izquierda
    def _build_left(self, body):
        wrap = ctk.CTkFrame(body, fg_color="transparent", width=330)
        wrap.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        wrap.grid_propagate(False)
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(0, weight=1)
        left = ctk.CTkScrollableFrame(wrap, fg_color=SURFACE, corner_radius=RADIUS, border_width=1, border_color=BORDER,
                                      scrollbar_button_color=BORDER, scrollbar_button_hover_color=HOVER)
        left.grid(row=0, column=0, sticky="nsew")
        footer = ctk.CTkFrame(wrap, fg_color="transparent")        # el botón principal siempre a la vista
        footer.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        footer.grid_columnconfigure(0, weight=1)

        self.lbl_doc = section_label(left)
        self.lbl_doc.pack(anchor="w", padx=8, pady=(6, 8))
        self.drop = DropZone(left, "pdf", "", "", self._add_files)
        self.drop.pack(fill="x", padx=6)
        self.folder_btn = button(left, "", self._add_folder, kind="soft", icon="folder")
        self.folder_btn.pack(fill="x", padx=6, pady=(8, 0))
        self.file_list = ctk.CTkFrame(left, fg_color="transparent", height=0)     # sin height=0 un marco vacío mide 200 px
        self.file_list.pack(fill="x", padx=6, pady=(8, 0))

        self.lbl_level = section_label(left)
        self.lbl_level.pack(anchor="w", padx=8, pady=(16, 8))
        default_detail = self.cfg["gui"]["default_detail"]
        start = default_detail if default_detail in LEVELS else LEVELS[0]
        self.level_var = ctk.StringVar(value=self._level_name(start))
        self.level_menu = option_menu(left, [self._level_name(k) for k in LEVELS], self.level_var, self._on_detail)
        self.level_menu.pack(fill="x", padx=6)
        self.detail_hint = label(left, "", 12, muted=True, anchor="w", justify="left", wraplength=262)
        self.detail_hint.pack(anchor="w", padx=8, pady=(8, 0))

        self.opts_btn = button(left, "", self._toggle_opts, kind="ghost", icon="settings", height=32)
        self.opts_btn.pack(fill="x", padx=6, pady=(18, 4))
        self.opts = ctk.CTkFrame(left, fg_color="transparent")
        self.lbl_lang = label(self.opts, "", 12, muted=True, anchor="w")
        self.lbl_lang.pack(anchor="w", padx=8, pady=(6, 4))
        saved_lang = self.cfg["gui"]["default_language"]
        self.lang_var = ctk.StringVar(value=self._lang_name(saved_lang if saved_lang in LANG_IDS else "Auto-detectar"))
        self.lang_menu = option_menu(self.opts, [self._lang_name(k) for k in LANG_IDS], self.lang_var, height=30)
        self.lang_menu.pack(fill="x", padx=6, pady=(0, 8))
        self.math_var = ctk.BooleanVar(value=True)
        self.double_var = ctk.BooleanVar(value=bool(self.cfg["extraction"].get("double_vision", True)))
        self.verify_var = ctk.BooleanVar(value=True)
        self.fig_var = ctk.BooleanVar(value=bool(self.cfg["gui"]["describe_figures"]))
        self.cache_var = ctk.BooleanVar(value=bool(self.cfg["gui"]["use_cache"]))
        self.switches = []
        for var in (self.math_var, self.double_var, self.verify_var, self.fig_var, self.cache_var):
            sw = ctk.CTkSwitch(self.opts, text="", variable=var, progress_color=ACCENT, font=font(12), text_color=TEXT)
            sw.pack(anchor="w", padx=8, pady=4)
            self.switches.append(sw)
        self.chunk_var = ctk.StringVar(value=str(self.cfg["chunking"]["chunk_size"]))
        self.overlap_var = ctk.StringVar(value=str(self.cfg["chunking"]["chunk_overlap"]))
        self.iter_var = ctk.StringVar(value="1")
        row = ctk.CTkFrame(self.opts, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(10, 0))
        self.num_labels = []
        for i, var in enumerate((self.chunk_var, self.overlap_var, self.iter_var)):
            lbl = label(row, "", 11, muted=True)
            lbl.grid(row=0, column=i, padx=4)
            self.num_labels.append(lbl)
            ctk.CTkEntry(row, textvariable=var, width=70, height=28, justify="center", fg_color=SUNKEN, border_width=0,
                         text_color=TEXT).grid(row=1, column=i, padx=4)
        self.diag_lbl = label(self.opts, describe_hardware(self.cfg), 11, muted=True, anchor="w", justify="left", wraplength=250)
        self.diag_lbl.pack(anchor="w", padx=8, pady=(12, 6))

        self.run_btn = button(footer, "", self._start, kind="primary", height=44)
        self.run_btn.grid(row=0, column=0, sticky="ew")
        self.cancel_btn = button(footer, "", self._cancel, kind="ghost", height=30)
        self._on_detail(self.level_var.get())

    def _toggle_opts(self):
        self.opts_open = not self.opts_open
        if self.opts_open:
            self.opts.pack(fill="x", after=self.opts_btn)
        else:
            self.opts.pack_forget()
        self.opts_btn.configure(fg_color=SELECTED if self.opts_open else "transparent")

    # ------------------------------------------------------------------ zona principal
    def _build_main(self, body):
        main = ctk.CTkFrame(body, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(main, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(0, weight=1)
        self.status_lbl = ctk.CTkLabel(head, text="", font=font(14, "bold"), anchor="w", text_color=TEXT)
        self.status_lbl.grid(row=0, column=0, sticky="ew")
        self.time_lbl = ctk.CTkLabel(head, text="", text_color=MUTED, font=font(12))
        self.time_lbl.grid(row=0, column=1)
        self.progress = ctk.CTkProgressBar(main, height=5, corner_radius=3, progress_color=ACCENT, fg_color=BORDER)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(6, 0))

        card = Card(main)
        card.grid(row=2, column=0, sticky="nsew", pady=(12, 0))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        self.web = None
        if HAS_WEB:
            try:
                self.web = HtmlFrame(card, messages_enabled=False)
            except Exception as exc:
                log.warning("tkinterweb no disponible, se usa el visor de texto: %s", exc)
                self.web = None
        self.view = ctk.CTkTextbox(card, wrap="word", fg_color="transparent", font=font(14), text_color=TEXT, border_spacing=16)
        self.empty = EmptyState(card, "pdf", "", "")

        bar = ctk.CTkFrame(main, fg_color="transparent")
        bar.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        bar.grid_columnconfigure(0, weight=1)
        self.stats_lbl = ctk.CTkLabel(bar, text="", text_color=MUTED, font=font(12), anchor="w", justify="left", wraplength=300)
        self.stats_lbl.grid(row=0, column=0, sticky="ew")
        # el texto de estadísticas ocupa el ancho que dejan los botones y, si no cabe, pasa a otra línea
        bar.bind("<Configure>", lambda e: self.stats_lbl.configure(
            wraplength=max(160, int(e.width / ctk.ScalingTracker.get_window_scaling(self)) - 330)))
        self.copy_btn = button(bar, "", self._copy, kind="soft", icon="copy", width=150)
        self.copy_btn.grid(row=0, column=1, padx=(8, 0))
        self.save_btn = button(bar, "", self._save, kind="soft", icon="download", width=120)
        self.save_btn.grid(row=0, column=2, padx=(8, 0))

        self.log_btn = button(main, "", self._toggle_log, kind="ghost", height=28, width=100)
        self.log_btn.grid(row=4, column=0, sticky="w", pady=(8, 0))
        self.log_box = ctk.CTkTextbox(main, height=130, fg_color=SURFACE, corner_radius=8, text_color=TEXT, border_width=1,
                                      border_color=BORDER, font=ctk.CTkFont("Consolas", 11), state="disabled", wrap="word")

    def _toggle_log(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_box.grid(row=5, column=0, sticky="ew", pady=(6, 0))
        else:
            self.log_box.grid_forget()
        self.log_btn.configure(fg_color=SELECTED if self.log_open else "transparent")

    # ------------------------------------------------------------------ archivos
    def _add_folder(self):
        """Todos los PDFs de una carpeta (y subcarpetas, hasta 300) a la cola."""
        d = filedialog.askdirectory(title=t("pdf.folder_title"))
        if not d:
            return
        pdfs = sorted(Path(d).rglob("*.pdf"))
        if not pdfs:
            messagebox.showinfo(t("pdf.no_pdfs_title"), t("pdf.no_pdfs_body"))
            return
        if len(pdfs) > 300:
            messagebox.showinfo(t("pdf.many_title"), t("pdf.many_body", n=len(pdfs)))
        self._add_paths([str(x) for x in pdfs[:300]])

    # cola persistente: si la aplicación se cierra a medias, se puede reanudar
    def _save_queue(self):
        pend = [f["path"] for f in self.files if f["status"] in ("pendiente", "procesando", "error", "cancelado")]
        try:
            if pend:
                self.QUEUE_FILE.write_text(json.dumps({"pending": pend}), encoding="utf-8")
            else:
                self.QUEUE_FILE.unlink(missing_ok=True)
        except OSError:
            pass

    def _restore_queue(self):
        try:
            pend = [p for p in json.loads(self.QUEUE_FILE.read_text(encoding="utf-8")).get("pending", []) if os.path.isfile(p)]
        except (OSError, ValueError, AttributeError):
            return
        if pend and not self.files and messagebox.askyesno(t("pdf.resume_title"), t("pdf.resume_body", n=len(pend))):
            self._add_paths(pend)

    def _add_files(self):
        self._add_paths(filedialog.askopenfilenames(title=t("pdf.select_title"), filetypes=[("PDF", "*.pdf")]))

    def _add_paths(self, paths):
        for p in paths:
            p = str(p)
            if not p.lower().endswith(".pdf"):
                self._log(t("pdf.ignored", path=p))
                continue
            if any(f["path"] == p for f in self.files):
                continue
            self.files.append({"path": p, "status": "pendiente", "result": None})
        self._refresh_list()
        if self.current is None and self.files:
            self._select(0)

    def _remove(self, i: int):
        if self.running:
            return
        del self.files[i]
        self.current = None
        self._refresh_list()
        self._show_empty()

    def _status_text(self, status: str) -> str:
        slug = STATUS_SLUGS.get(status)
        return t(f"pdf.st.{slug}") if slug else ""

    def _status_color(self, status: str):
        return {"listo": OK, "caché": OK, "error": ERR, "cancelado": WARN, "procesando": ACCENT}.get(status, MUTED)

    def _refresh_list(self):
        for w in self.file_list.winfo_children():
            w.destroy()
        for i, f in enumerate(self.files):
            sel = i == self.current and len(self.files) > 1
            row = ctk.CTkFrame(self.file_list, fg_color=SELECTED if sel else SUNKEN, corner_radius=8)
            row.pack(fill="x", pady=2)
            name = Path(f["path"]).name
            lbl = ctk.CTkLabel(row, text=(name if len(name) < 26 else name[:23] + "…"), anchor="w", text_color=TEXT, font=font(12))
            lbl.pack(side="left", padx=(10, 4), pady=6)
            ctk.CTkButton(row, text="", image=icons.icon("close", "muted", 12), width=24, height=24, corner_radius=6,
                          fg_color="transparent", hover_color=HOVER, command=lambda i=i: self._remove(i)).pack(side="right",
                                                                                                         padx=(0, 4))
            st = ctk.CTkLabel(row, text=self._status_text(f["status"]), text_color=self._status_color(f["status"]), font=font(11))
            st.pack(side="right", padx=4)
            for w in (row, lbl, st):
                w.bind("<Button-1>", lambda e, i=i: self._select(i))
        self._save_queue()

    def _select(self, i: int):
        self.current = i
        self._refresh_list()
        res = self.files[i]["result"]
        if res:
            self.current_md = res["markdown"]
            self._render(res["markdown"])
            self._set_stats(res)
        else:
            self.current_md = ""
            self._show_empty()

    # ------------------------------------------------------------------ ejecución
    def _on_detail(self, _shown):
        level = self._level_id()
        lv = self.cfg["detail_levels"].get(level, {})
        self.iter_var.set(str(lv.get("refine_iterations", 1)))
        self.detail_hint.configure(text=t(f"pdf.hint.{LEVEL_SLUGS[level]}"))

    def _read_settings(self) -> dict | None:
        try:
            cs, co, it = int(self.chunk_var.get()), int(self.overlap_var.get()), int(self.iter_var.get())
            if cs < 300 or co < 0 or co >= cs or it < 0 or it > 6:
                raise ValueError
        except ValueError:
            messagebox.showerror(t("pdf.bad_opts_title"), t("pdf.bad_opts_body"))
            return None
        return {"detail": self._level_id(), "language": LANG_IDS[self._lang_choice()], "chunk_size": cs, "chunk_overlap": co,
                "refine_iterations": it, "use_cache": self.cache_var.get(), "describe_figures": self.fig_var.get(),
                "math_vision": self.math_var.get(), "double_vision": self.double_var.get(), "verify": self.verify_var.get()}

    def _start(self):
        if self.running:
            return
        if not self.files:
            messagebox.showinfo(t("pdf.need_pdf_title"), t("pdf.need_pdf_body"))
            return
        todo = [i for i, f in enumerate(self.files) if f["status"] in ("pendiente", "error", "cancelado")] or list(range(len(self.files)))
        settings = self._read_settings()
        if not settings:
            return
        if not self.app.begin_job("Resumir PDF"):
            return
        try:   # la VRAM libre cambia con el uso del PC: se reevalúa el hardware en cada ejecución
            self.cfg = load_config()
            self.diag_lbl.configure(text=describe_hardware(self.cfg))
        except Exception as exc:
            log.warning("No se pudo releer la configuración: %s", exc)
        self.cancel.clear()
        self.running = True
        self.t0, self.frac, self.step = time.time(), 0.0, 0
        self.run_btn.configure(state="disabled", text=t("pdf.running"))
        self.cancel_btn.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        for i in todo:
            self.files[i]["status"] = "pendiente"
        self._refresh_list()
        threading.Thread(target=self._worker, args=(todo, settings), daemon=True).start()
        self._tick()

    def _worker(self, todo: list[int], settings: dict):
        """Hilo de trabajo: nunca toca widgets, solo envía mensajes a la cola."""
        try:
            self._run_queue(todo, settings)
        finally:
            self.app.end_job("Resumir PDF")
            self.q.put(("all_done",))

    def _run_queue(self, todo: list[int], settings: dict):
        ui = QueueUI(self.q)
        try:      # con 8 GB no caben a la vez un modelo de Ollama y el de imágenes: se libera el de imágenes
            self.app.manager.use_llm(self.cfg["ollama"]["vision_model"])
        except Exception as exc:
            log.warning("No se pudo preparar la VRAM: %s", exc)
        for n, i in enumerate(todo, 1):
            if self.cancel.is_set():
                break
            path = self.files[i]["path"]
            self.q.put(("file_start", i, n, len(todo)))
            try:
                result = Summarizer(self.cfg, settings, _Prefixed(ui, n, len(todo)), self.cancel).process(path)
                self.q.put(("file_done", i, result))
            except Cancelled:
                self.q.put(("file_cancel", i))
                break
            except PDFError as exc:
                log.error("%s: %s", Path(path).name, exc)
                self.q.put(("file_error", i, str(exc)))
            except Exception as exc:
                log.exception("Error procesando %s", path)
                self.q.put(("file_error", i, f"{type(exc).__name__}: {exc}"))

    def _cancel(self):
        self.cancel.set()
        self.cancel_btn.configure(state="disabled")
        self._log(t("pdf.cancelling"))

    def _tick(self):
        if not self.running:
            return
        el = time.time() - self.t0
        txt = fmt_time(el)
        if self.frac > 0.05:
            txt += " · " + t("pdf.remaining", time=fmt_time(el * (1 - self.frac) / self.frac))
        self.time_lbl.configure(text=txt)
        self.after(1000, self._tick)

    # ------------------------------------------------------------------ cola de mensajes
    def _poll(self):
        try:
            for _ in range(60):
                self._handle(self.q.get_nowait())
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def _handle(self, msg):
        kind = msg[0]
        if kind == "progress":
            self.frac = max(0.0, min(1.0, msg[1]))
            self.progress.set(self.frac)
            step = t("pdf.step", n=self.step, total=N_STEPS) + " · " if self.step else ""
            self._set_status_text(f"{step}{msg[2]}")
        elif kind == "log":
            self._log(msg[1], msg[2] if len(msg) > 2 else None)
        elif kind == "phase":
            self.step = STEP_ORDER.get(msg[1], self.step)
        elif kind == "stats":
            self._set_stats(msg[1])
        elif kind == "html":
            if msg[1] == self._html_token and self.web is not None:
                try:
                    self.web.load_html(msg[2])
                except Exception as exc:
                    log.warning("No se pudo actualizar el visor: %s", exc)
        elif kind == "file_start":
            _, i, n, total = msg
            self.files[i]["status"] = "procesando"
            self._refresh_list()
            self.frac, self.step = 0.0, 0
            self.progress.set(0)
            self.stats_lbl.configure(text="")
            self._last_stats = None
            self._set_status_text(t("pdf.file_of", n=n, total=total))
        elif kind == "file_done":
            _, i, result = msg
            self.files[i]["result"] = result
            self.files[i]["status"] = "caché" if result.get("from_cache") else "listo"
            self._refresh_list()
            self._select(i)
        elif kind == "file_error":
            _, i, err = msg
            self.files[i]["status"] = "error"
            self._refresh_list()
            self._log(f"{Path(self.files[i]['path']).name}: {err}", "err")
            messagebox.showerror(t("pdf.fail_title"), f"{Path(self.files[i]['path']).name}\n\n{err}")
        elif kind == "file_cancel":
            self.files[msg[1]]["status"] = "cancelado"
            self._refresh_list()
        elif kind == "all_done":
            self.running = False
            self.run_btn.configure(state="normal", text=t("pdf.run"))
            self.cancel_btn.grid_forget()
            self.cancel_btn.configure(state="normal")
            cancelled = self.cancel.is_set()
            self._set_status("pdf.cancelled" if cancelled else "pdf.done")
            self.time_lbl.configure(text=fmt_time(time.time() - self.t0))
            if not cancelled:
                self.progress.set(1.0)

    def _set_stats(self, res: dict):
        """Una sola línea con lo importante: páginas, tokens, ahorro y calidad."""
        self._last_stats = res
        bits = []
        if res.get("pages"):
            bits.append(t("pdf.s_pages", n=res["pages"]))
        tk_ = res.get("tokens")
        if tk_:
            bits.append(t("pdf.s_tokens", n=f"{tk_['summary']:,}".replace(",", ".")))
            key = "pdf.s_saving_less" if tk_["saving"] >= 0 else "pdf.s_saving_more"
            bits.append(t(key, n=f"{abs(tk_['saving']):.0f}"))
        fd = res.get("fidelity")
        if fd and fd.get("summary"):
            bits.append(fd["summary"])
        q = res.get("quality")
        if q and not fd:
            bits.append(t("pdf.s_cover", n=f"{q['coverage']:.0f}"))
            if q["unsupported"]:
                bits.append(t("pdf.s_unsupported", n=len(q["unsupported"])))
        if bits:
            self.stats_lbl.configure(text="  ·  ".join(bits))

    # ------------------------------------------------------------------ texto del resultado
    def _log(self, text: str, level: str | None = None):
        if level is None:
            s = text.lstrip()
            if s.startswith(("✔", "↺")):
                level = "ok"
            elif s.startswith("▶"):
                level = "run"
            elif s.startswith(("⚠", "Auditoría")):
                level = "warn"
            elif s.startswith("✖"):
                level = "err"
        box = self.log_box._textbox
        box.configure(state="normal")
        box.insert("end", f"{time.strftime('%H:%M:%S')}  ", "time")
        box.insert("end", text + "\n", level or ())
        box.see("end")
        box.configure(state="disabled")

    def _show_empty(self):
        self.current_md = ""
        if self.web is not None:
            self.web.grid_remove()
        self.view.grid_remove()
        self.empty.grid(row=0, column=0)

    def _show_viewer(self):
        self.empty.grid_remove()
        if self.web is not None:
            self.web.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        else:
            self.view.grid(row=0, column=0, sticky="nsew")

    def _render(self, md: str):
        """Visor HTML: primero una versión rápida (fórmulas en Unicode) y luego la definitiva con las fórmulas dibujadas."""
        self._show_viewer()
        if self.web is None:
            self._render_text(md)
            return
        from ..core.mdview import md_to_html
        theme = "dark" if self.dark else "light"
        self._html_token += 1
        token = self._html_token

        def page(html, css):
            return f"<html><head><meta charset='utf-8'><style>{css}</style></head><body>{html}</body></html>"
        try:
            self.web.load_html(page(*md_to_html(md, theme, FONT, formulas=False, safe=True)))
        except Exception as exc:
            log.warning("Fallo del visor HTML: %s", exc)
            self._render_text(md)
            return

        def work():
            try:
                self.q.put(("html", token, page(*md_to_html(md, theme, FONT, formulas=True, safe=True))))
            except Exception as exc:
                log.warning("No se pudieron dibujar las fórmulas: %s", exc)
        threading.Thread(target=work, daemon=True).start()

    def _render_text(self, md: str):
        """Visor de reserva (sin tkinterweb): Markdown casi en bruto con fórmulas en Unicode."""
        from ..core.latex_text import latex_to_text
        box = self.view._textbox
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", latex_to_text(md))
        box.configure(state="disabled")
        self.view.grid(row=0, column=0, sticky="nsew")

    # ------------------------------------------------------------------ guardar y copiar
    def _save(self):
        md = self.current_md
        if not md:
            messagebox.showinfo(t("pdf.nothing_title"), t("pdf.nothing_body"))
            return
        stem = safe_name(Path(self.files[self.current]["path"]).stem) + "_resumen" if self.current is not None else "resumen"
        path = filedialog.asksaveasfilename(title=t("pdf.save_title"), initialdir=SUMMARIES_DIR, initialfile=stem + ".md",
                                            defaultextension=".md", filetypes=[("Markdown", "*.md")])
        if not path:
            return
        base = Path(path).with_suffix("")
        try:
            Path(f"{base}.md").write_text(md + "\n", encoding="utf-8")
            export_pdf(md, f"{base}.pdf")
            try:
                from ..core.docx_export import md_to_docx
                md_to_docx(md, f"{base}.docx")
            except ImportError:
                log.info("python-docx no está instalado: no se genera el .docx")
        except Exception as exc:
            log.exception("Error al guardar")
            messagebox.showerror(t("pdf.save_error_title"), str(exc))
            return
        self._log(t("pdf.log_saved", base=base), "ok")
        self._set_status_text(t("pdf.status_saved", folder=base.parent.name))

    def _copy(self):
        if not self.current_md:
            return
        self.clipboard_clear()
        self.clipboard_append(self.current_md)
        self._set_status("pdf.copied")
