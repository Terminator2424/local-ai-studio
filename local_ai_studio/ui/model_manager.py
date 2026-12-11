"""Gestor de modelos: elegir un paquete (mínimo, recomendado, completo) o modelo a modelo, ver cuánto ocupa y descargarlos.

Las descargas las hace Ollama (la barrera de red de la aplicación sigue admitiendo solo localhost).
"""
from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from ..core import model_catalog as mc
from ..core.ollama_client import get_client
from .theme import ACCENT, BORDER, ERR, MUTED, SURFACE, TEXT

log = logging.getLogger(__name__)

RED = ERR
SEGMENTS = {**{label: key for key, label in mc.PRESET_LABELS.items()}, "Elegir": None}


class _Stop(Exception):
    """El usuario canceló la descarga."""


def _plural(n: int) -> str:
    return f"{n} modelo" if n == 1 else f"{n} modelos"


def _name_of(entry: Any) -> str | None:
    if isinstance(entry, dict):
        return entry.get("model") or entry.get("name")
    return getattr(entry, "model", None) or getattr(entry, "name", None)


class ModelManager(ctk.CTkToplevel):
    def __init__(self, master, cfg: dict, on_close=None):
        super().__init__(master)
        self.cfg = cfg
        self.on_close = on_close
        self.title("Modelos de IA")
        self.geometry("740x740")
        self.minsize(660, 600)
        self.transient(master)
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.installed: set[str] = set()
        self.ollama_ok: bool | None = None
        self.downloading = False
        self.vars: dict[str, tk.BooleanVar] = {}
        self.rows: dict[str, dict[str, Any]] = {}
        self._poll_id: str | None = None
        self._build()
        self._apply_preset("recomendado")
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._poll()
        self._load_installed()
        self.after(250, self._to_front)

    # ------------------------------------------------------------------ construcción
    def _build(self) -> None:
        bold = ctk.CTkFont(size=13, weight="bold")
        small = ctk.CTkFont(size=12)
        ctk.CTkLabel(self, text="Descarga los modelos de IA", font=ctk.CTkFont(size=22, weight="bold"),
                     text_color=TEXT, anchor="w").pack(fill="x", padx=24, pady=(20, 0))
        ctk.CTkLabel(self, text="Se guardan en tu equipo y todo funciona sin internet. Solo la descarga necesita conexión.",
                     font=small, text_color=MUTED, anchor="w", justify="left", wraplength=680).pack(fill="x", padx=24, pady=(2, 10))
        self.banner = ctk.CTkLabel(self, text="", font=small, text_color=RED, anchor="w", justify="left", wraplength=680)
        self.seg = ctk.CTkSegmentedButton(self, values=list(SEGMENTS), command=self._on_segment,
                                          selected_color=ACCENT, selected_hover_color=ACCENT)
        self.seg.pack(fill="x", padx=24, pady=(4, 4))
        self.preset_info = ctk.CTkLabel(self, text="", font=small, text_color=MUTED, anchor="w", justify="left", wraplength=680)
        self.preset_info.pack(fill="x", padx=26, pady=(0, 2))

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=BORDER)
        self.scroll.pack(fill="both", expand=True, padx=16, pady=(6, 6))
        for tier in mc.TIERS:
            ctk.CTkLabel(self.scroll, text=mc.TIER_HEADINGS[tier], font=bold, text_color=MUTED,
                         anchor="w").pack(fill="x", padx=8, pady=(10, 2))
            for m in mc.models_in_tier(tier):
                self._add_row(m, bold)

        self.summary = ctk.CTkLabel(self, text="", font=bold, text_color=TEXT, anchor="w", justify="left", wraplength=680)
        self.summary.pack(fill="x", padx=24, pady=(6, 4))
        self.bar = ctk.CTkProgressBar(self, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=24, pady=(0, 4))
        self.status_lbl = ctk.CTkLabel(self, text="", font=small, text_color=MUTED, anchor="w", justify="left", wraplength=680)
        self.status_lbl.pack(fill="x", padx=24, pady=(0, 8))

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", padx=24, pady=(0, 18))
        self.btn_download = ctk.CTkButton(foot, text="Descargar", width=150, height=36, fg_color=ACCENT,
                                          hover_color=ACCENT, command=self._start_download)
        self.btn_download.pack(side="right")
        self.btn_close = ctk.CTkButton(foot, text="Cerrar", width=140, height=36, fg_color="transparent", text_color=TEXT,
                                       border_width=1, border_color=BORDER, hover=False, command=self._on_close_button)
        self.btn_close.pack(side="right", padx=(0, 10))
        self.btn_retry = ctk.CTkButton(foot, text="Buscar de nuevo", width=140, height=36, fg_color="transparent",
                                       text_color=MUTED, border_width=1, border_color=BORDER, hover=False,
                                       command=self._load_installed)
        self.btn_retry.pack(side="left")

    def _add_row(self, m: mc.CatalogModel, bold) -> None:
        row = ctk.CTkFrame(self.scroll, fg_color=SURFACE, corner_radius=8, border_width=1, border_color=BORDER)
        row.pack(fill="x", padx=4, pady=3)
        row.grid_columnconfigure(1, weight=1)
        var = tk.BooleanVar(value=False)
        cb = ctk.CTkCheckBox(row, text="", variable=var, width=24, command=self._on_toggle,
                             fg_color=ACCENT, hover_color=ACCENT)
        cb.grid(row=0, column=0, rowspan=2, padx=(12, 4), pady=10)
        ctk.CTkLabel(row, text=m.title, font=bold, text_color=TEXT, anchor="w").grid(row=0, column=1, sticky="w", pady=(8, 0))
        ctk.CTkLabel(row, text=m.purpose, text_color=MUTED, anchor="w").grid(row=1, column=1, sticky="w", pady=(0, 8))
        ctk.CTkLabel(row, text=mc.human_size(m.size_gb), text_color=MUTED).grid(row=0, column=2, padx=14, sticky="e", pady=(8, 0))
        status = ctk.CTkLabel(row, text="", text_color=ACCENT)
        status.grid(row=1, column=2, padx=14, sticky="e", pady=(0, 8))
        self.vars[m.name] = var
        self.rows[m.name] = {"cb": cb, "status": status, "model": m}

    # ------------------------------------------------------------------ selección
    def _on_segment(self, label: str) -> None:
        preset = SEGMENTS.get(label)
        if preset:
            self._apply_preset(preset)
        else:
            self.preset_info.configure(text=mc.PRESET_INFO["custom"])
            self._refresh_summary()

    def _apply_preset(self, preset: str) -> None:
        chosen = {m.name for m in mc.preset_models(preset)}
        for name, var in self.vars.items():
            var.set(name in chosen or mc.is_installed(name, self.installed))
        self.seg.set(mc.PRESET_LABELS[preset])
        self.preset_info.configure(text=mc.PRESET_INFO[preset])
        self._refresh_rows()

    def _on_toggle(self) -> None:
        self.seg.set("Elegir")
        self.preset_info.configure(text=mc.PRESET_INFO["custom"])
        self._refresh_summary()

    def _selected(self) -> list[mc.CatalogModel]:
        return [r["model"] for n, r in self.rows.items() if self.vars[n].get()]

    def _todo(self) -> list[mc.CatalogModel]:
        return mc.pending(self._selected(), self.installed)

    # ------------------------------------------------------------------ estado de la ventana
    def _refresh_rows(self) -> None:
        for name, r in self.rows.items():
            inst = mc.is_installed(name, self.installed)
            if inst:
                self.vars[name].set(True)
            r["cb"].configure(state="disabled" if inst or self.downloading else "normal")
            if inst:
                r["status"].configure(text="✓ Instalado")
            elif not self.downloading:
                r["status"].configure(text="")
        self._refresh_summary()

    def _refresh_summary(self) -> None:
        todo = self._todo()
        need = mc.total_gb(todo)
        free = mc.free_gb()
        fits, missing = mc.space_check(need, free)
        if not todo:
            text = "Todo lo que has marcado ya está instalado." if self._selected() else "Marca al menos un modelo."
            color = MUTED
        elif fits:
            text = f"A descargar: {mc.human_size(need)} en {_plural(len(todo))} · Espacio libre: {mc.human_size(free)}"
            color = TEXT
        else:
            text = (f"No hay espacio suficiente: faltan {missing:.1f} GB "
                    f"(necesitas {mc.human_size(need)} y quedan {mc.human_size(free)} libres).")
            color = RED
        self.summary.configure(text=text, text_color=color)
        can = bool(todo) and fits and self.ollama_ok is not False and not self.downloading
        self.btn_download.configure(state="normal" if can else "disabled")
        self.btn_retry.configure(state="disabled" if self.downloading else "normal")
        self.btn_close.configure(text="Cancelar descarga" if self.downloading else "Cerrar")
        self.seg.configure(state="disabled" if self.downloading else "normal")

    def _show_banner(self, text: str) -> None:
        if text:
            self.banner.configure(text=text)
            self.banner.pack(fill="x", padx=24, pady=(0, 6), before=self.seg)
        else:
            self.banner.pack_forget()

    def _to_front(self) -> None:
        with contextlib.suppress(tk.TclError):
            self.lift()
            self.focus_force()

    # ------------------------------------------------------------------ Ollama
    def _load_installed(self) -> None:
        def work() -> None:
            try:
                resp = get_client(self.cfg).list()
                models = resp.get("models", []) if isinstance(resp, dict) else getattr(resp, "models", None) or []
                self.q.put(("installed", {n for n in (_name_of(m) for m in models) if n}, None))
            except Exception as exc:
                log.info("Ollama no responde: %s", exc)
                self.q.put(("ollama_down", None, None))
        threading.Thread(target=work, daemon=True).start()

    def _start_download(self) -> None:
        todo = self._todo()
        if not todo or self.downloading:
            return
        self.downloading = True
        self.cancel.clear()
        self.bar.set(0)
        self.status_lbl.configure(text="Empezando…", text_color=MUTED)
        for m in todo:
            self.rows[m.name]["status"].configure(text="En cola")
        self._refresh_rows()
        threading.Thread(target=self._worker, args=(todo,), daemon=True).start()

    def _worker(self, todo: list[mc.CatalogModel]) -> None:
        total = mc.total_gb(todo) or 1.0
        done = 0.0
        try:
            client = get_client(self.cfg)
            for idx, m in enumerate(todo, 1):
                self.q.put(("current", m.name, None))
                label = f"Descargando {m.title} ({idx} de {len(todo)})"
                best, last = 0.0, 0.0
                for part in client.pull(m.name, stream=True):
                    if self.cancel.is_set():
                        raise _Stop
                    size = getattr(part, "total", None) or 0
                    got = getattr(part, "completed", None) or 0
                    if size >= 50_000_000:          # solo la capa grande: se ignoran manifiestos y capas diminutas
                        best = max(best, min(1.0, got / size))
                    now = time.monotonic()
                    if now - last >= 0.2:
                        last = now
                        frac = min(0.999, (done + best * m.size_gb) / total)
                        self.q.put(("progress", frac, f"{label} · {best * 100:.0f} %"))
                done += m.size_gb
                self.q.put(("model_done", m.name, None))
            self.q.put(("finished", None, None))
        except _Stop:
            self.q.put(("cancelled", None, None))
        except Exception as exc:
            self.q.put(("error", str(exc), None))

    # ------------------------------------------------------------------ cola de mensajes
    def _poll(self) -> None:
        try:
            while True:
                self._handle(*self.q.get_nowait())
        except queue.Empty:
            pass
        with contextlib.suppress(tk.TclError):
            self._poll_id = self.after(100, self._poll)

    def _handle(self, kind: str, a: Any, b: Any) -> None:
        if kind == "installed":
            self.installed = {mc.normalize(n) for n in a}
            self.ollama_ok = True
            self._show_banner("")
            if not self.downloading:
                preset = SEGMENTS.get(self.seg.get())
                if preset:
                    self._apply_preset(preset)
                else:
                    self._refresh_rows()
        elif kind == "ollama_down":
            self.ollama_ok = False
            self._show_banner("No encuentro Ollama funcionando en este equipo. Instálalo desde ollama.com/download, "
                              "ábrelo y pulsa «Buscar de nuevo».")
            self._refresh_summary()
        elif kind == "current":
            self.rows[a]["status"].configure(text="Descargando…")
        elif kind == "progress":
            self.bar.set(a)
            self.status_lbl.configure(text=b, text_color=MUTED)
        elif kind == "model_done":
            self.installed.add(mc.normalize(a))
            self._refresh_rows()
        elif kind == "finished":
            self.downloading = False
            self.bar.set(1)
            self.status_lbl.configure(text="Listo. Los modelos ya están disponibles en la aplicación.", text_color=ACCENT)
            self._refresh_rows()
        elif kind == "cancelled":
            self.downloading = False
            self.status_lbl.configure(text="Descarga cancelada. Lo ya descargado se conserva y se reanuda la próxima vez.",
                                      text_color=MUTED)
            self._refresh_rows()
        elif kind == "error":
            self.downloading = False
            low = str(a).lower()
            msg = "Ollama no responde. Ábrelo y vuelve a intentarlo." if any(k in low for k in ("connect", "refused", "winerror")) else str(a)
            self.status_lbl.configure(text=f"No se pudo completar: {msg}", text_color=RED)
            self._refresh_rows()

    # ------------------------------------------------------------------ cierre
    def _on_close_button(self) -> None:
        if self.downloading:
            self.cancel.set()
            self.status_lbl.configure(text="Cancelando…", text_color=MUTED)
        else:
            self._close()

    def _close(self) -> None:
        if self.downloading and not messagebox.askyesno("Descarga en curso", "Hay una descarga en marcha. ¿Cancelarla y cerrar?",
                                                         parent=self):
            return
        self.cancel.set()
        if self._poll_id:
            with contextlib.suppress(tk.TclError):
                self.after_cancel(self._poll_id)
        if self.on_close:
            with contextlib.suppress(Exception):
                self.on_close()
        self.destroy()


def open_manager(master, cfg: dict, on_close=None) -> ModelManager:
    """Abre el gestor (una sola ventana a la vez)."""
    current = getattr(master, "_model_manager", None)
    if current is not None:
        try:
            if current.winfo_exists():
                current.lift()
                current.focus_force()
                return current
        except tk.TclError:
            pass
    win = ModelManager(master, cfg, on_close)
    master._model_manager = win
    return win
