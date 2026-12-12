"""Gestor de modelos: elegir un paquete (mínimo, recomendado, completo) o modelo a modelo, ver cuánto ocupa y descargarlos.

Modelos de Ollama (chat, resúmenes, visión, búsqueda) y, en la instalación completa, Stable Diffusion y Whisper.
Las descargas de Ollama las hace Ollama; las de imágenes y audio pasan por la barrera de red (solo con tu confirmación)
y se verifican con SHA-256.
"""
from __future__ import annotations

import contextlib
import logging
import queue
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

from ..audio import models as audio_models
from ..core import model_catalog as mc
from ..core.ollama_client import get_client
from ..core.paths import FROZEN
from ..images import models as image_models
from .theme import ACCENT, BORDER, ERR, MUTED, SURFACE, TEXT

log = logging.getLogger(__name__)

RED = ERR
SEGMENTS = {**{label: key for key, label in mc.PRESET_LABELS.items()}, "Elegir": None}
EXTRAS_HEADING = "Imágenes y audio"


class _Stop(Exception):
    """El usuario canceló la descarga."""


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    purpose: str
    size_gb: float
    group: str                 # «ollama», «image» o «audio»
    tier: str
    ref: Any = None            # CatalogModel, ImageModel o AudioModel


def build_items() -> list[Item]:
    """Modelos que el gestor ofrece; imágenes y audio solo en la instalación completa (el .exe no lleva PyTorch ni Whisper)."""
    items = [Item(m.name, m.title, m.purpose, m.size_gb, "ollama", m.tier, m) for m in mc.CATALOG]
    if not FROZEN:
        for m in image_models.CATALOG.values():
            items.append(Item(f"image:{m.key}", m.title, m.note, m.size_mb / 1000, "image", "completo", m))
        w = audio_models.WHISPER
        items.append(Item(f"audio:{w.key}", w.title, "Transcribir audio y vídeo a texto", w.size_mb / 1000, "audio", "completo", w))
    return items


def _plural(n: int) -> str:
    return f"{n} modelo" if n == 1 else f"{n} modelos"


def _name_of(entry: Any) -> str | None:
    if isinstance(entry, dict):
        return entry.get("model") or entry.get("name")
    return getattr(entry, "model", None) or getattr(entry, "name", None)


class ModelManager(ctk.CTkToplevel):
    def __init__(self, master, cfg: dict, on_close=None, preselect: tuple[str, ...] = ()):
        super().__init__(master)
        self.cfg = cfg
        self.on_close = on_close
        self.title("Modelos de IA")
        self.geometry("740x780")
        self.minsize(660, 620)
        self.transient(master)
        self.items = build_items()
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
        if preselect:
            self._preselect(preselect)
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
            for item in (i for i in self.items if i.group == "ollama" and i.tier == tier):
                self._add_row(item, bold)
        ctk.CTkLabel(self.scroll, text=EXTRAS_HEADING, font=bold, text_color=MUTED, anchor="w").pack(fill="x", padx=8, pady=(14, 2))
        extras = [i for i in self.items if i.group != "ollama"]
        if extras:
            for item in extras:
                self._add_row(item, bold)
        else:
            ctk.CTkLabel(self.scroll, text="Stable Diffusion (imágenes) y Whisper (audio) solo están en la instalación completa "
                                           "(instalar.bat y run.bat).", font=small, text_color=MUTED, anchor="w",
                         justify="left", wraplength=640).pack(fill="x", padx=10, pady=4)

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
        self.btn_close = ctk.CTkButton(foot, text="Cerrar", width=150, height=36, fg_color="transparent", text_color=TEXT,
                                       border_width=1, border_color=BORDER, hover=False, command=self._on_close_button)
        self.btn_close.pack(side="right", padx=(0, 10))
        self.btn_retry = ctk.CTkButton(foot, text="Buscar de nuevo", width=140, height=36, fg_color="transparent",
                                       text_color=MUTED, border_width=1, border_color=BORDER, hover=False,
                                       command=self._load_installed)
        self.btn_retry.pack(side="left")

    def _add_row(self, item: Item, bold) -> None:
        row = ctk.CTkFrame(self.scroll, fg_color=SURFACE, corner_radius=8, border_width=1, border_color=BORDER)
        row.pack(fill="x", padx=4, pady=3)
        row.grid_columnconfigure(1, weight=1)
        var = tk.BooleanVar(value=False)
        cb = ctk.CTkCheckBox(row, text="", variable=var, width=24, command=self._on_toggle,
                             fg_color=ACCENT, hover_color=ACCENT)
        cb.grid(row=0, column=0, rowspan=2, padx=(12, 4), pady=10)
        ctk.CTkLabel(row, text=item.title, font=bold, text_color=TEXT, anchor="w").grid(row=0, column=1, sticky="w", pady=(8, 0))
        ctk.CTkLabel(row, text=item.purpose, text_color=MUTED, anchor="w", justify="left", wraplength=430).grid(
            row=1, column=1, sticky="w", pady=(0, 8))
        ctk.CTkLabel(row, text=mc.human_size(item.size_gb), text_color=MUTED).grid(row=0, column=2, padx=14, sticky="e", pady=(8, 0))
        status = ctk.CTkLabel(row, text="", text_color=ACCENT)
        status.grid(row=1, column=2, padx=14, sticky="e", pady=(0, 8))
        self.vars[item.key] = var
        self.rows[item.key] = {"cb": cb, "status": status, "item": item}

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
        if preset == "completo":
            chosen |= {i.key for i in self.items if i.group != "ollama"}
        for key, var in self.vars.items():
            var.set(key in chosen or self._is_installed(self.rows[key]["item"]))
        self.seg.set(mc.PRESET_LABELS[preset])
        self.preset_info.configure(text=mc.PRESET_INFO[preset])
        self._refresh_rows()

    def _preselect(self, keys: tuple[str, ...]) -> None:
        """Marca solo estos modelos (por ejemplo, Whisper cuando se llega desde la página de Audio)."""
        for key, var in self.vars.items():
            var.set(key in keys or self._is_installed(self.rows[key]["item"]))
        self.seg.set("Elegir")
        self.preset_info.configure(text=mc.PRESET_INFO["custom"])
        self._refresh_rows()

    def _on_toggle(self) -> None:
        self.seg.set("Elegir")
        self.preset_info.configure(text=mc.PRESET_INFO["custom"])
        self._refresh_summary()

    def _is_installed(self, item: Item) -> bool:
        if item.group == "ollama":
            return mc.is_installed(item.key, self.installed)
        if item.group == "image":
            return image_models.is_installed(item.ref)
        return audio_models.is_installed(item.ref)

    def _selected(self) -> list[Item]:
        return [r["item"] for key, r in self.rows.items() if self.vars[key].get()]

    def _todo(self) -> list[Item]:
        return [i for i in self._selected() if not self._is_installed(i)]

    # ------------------------------------------------------------------ estado de la ventana
    def _refresh_rows(self) -> None:
        for key, r in self.rows.items():
            inst = self._is_installed(r["item"])
            if inst:
                self.vars[key].set(True)
            r["cb"].configure(state="disabled" if inst or self.downloading else "normal")
            if inst:
                r["status"].configure(text="✓ Instalado")
            elif not self.downloading:
                r["status"].configure(text="")
        self._refresh_summary()

    def _space(self, todo: list[Item]) -> tuple[bool, float, float, str]:
        """(cabe, GB que faltan, GB a descargar, texto del espacio libre) mirando el disco de Ollama y el de imágenes y audio."""
        need_o = round(sum(i.size_gb for i in todo if i.group == "ollama"), 2)
        need_x = round(sum(i.size_gb for i in todo if i.group != "ollama"), 2)
        free_o = mc.free_gb()
        free_x = mc.free_gb(image_models.MODELS_DIR)
        total = round(need_o + need_x, 2)
        if need_o and need_x and not mc.same_drive(mc.models_dir(), image_models.MODELS_DIR):
            ok_o, miss_o = mc.space_check(need_o, free_o)
            ok_x, miss_x = mc.space_check(need_x, free_x)
            text = f"{mc.human_size(free_o)} para Ollama y {mc.human_size(free_x)} para imágenes y audio"
            return ok_o and ok_x, max(miss_o, miss_x), total, text
        free = free_x if need_x and not need_o else free_o
        fits, missing = mc.space_check(total, free)
        return fits, missing, total, mc.human_size(free)

    def _refresh_summary(self) -> None:
        todo = self._todo()
        fits, missing, need, free_text = self._space(todo)
        if not todo:
            text = "Todo lo que has marcado ya está instalado." if self._selected() else "Marca al menos un modelo."
            color = MUTED
        elif fits:
            text = f"A descargar: {mc.human_size(need)} en {_plural(len(todo))} · Espacio libre: {free_text}"
            color = TEXT
        else:
            text = f"No hay espacio suficiente: faltan {missing:.1f} GB (necesitas {mc.human_size(need)}; libres: {free_text})."
            color = RED
        self.summary.configure(text=text, text_color=color)
        blocked = self.ollama_ok is False and any(i.group == "ollama" for i in todo)
        can = bool(todo) and fits and not blocked and not self.downloading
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
        for item in todo:
            self.rows[item.key]["status"].configure(text="En cola")
        self._refresh_rows()
        threading.Thread(target=self._worker, args=(todo,), daemon=True).start()

    def _worker(self, todo: list[Item]) -> None:
        total = round(sum(i.size_gb for i in todo), 2) or 1.0
        done = 0.0
        try:
            client = None
            for idx, item in enumerate(todo, 1):
                self.q.put(("current", item.key, None))
                label = f"Descargando {item.title} ({idx} de {len(todo)})"
                if item.group == "ollama":
                    client = client or get_client(self.cfg)
                    self._pull_ollama(client, item, label, done, total)
                else:
                    self._download_extra(item, label, done, total)
                done += item.size_gb
                self.q.put(("model_done", item.key, None))
            self.q.put(("finished", None, None))
        except _Stop:
            self.q.put(("cancelled", None, None))
        except Exception as exc:
            self.q.put(("error", str(exc), None))

    def _pull_ollama(self, client, item: Item, label: str, done: float, total: float) -> None:
        best, last = 0.0, 0.0
        for part in client.pull(item.key, stream=True):
            if self.cancel.is_set():
                raise _Stop
            size = getattr(part, "total", None) or 0
            got = getattr(part, "completed", None) or 0
            if size >= 50_000_000:          # solo la capa grande: se ignoran manifiestos y capas diminutas
                best = max(best, min(1.0, got / size))
            now = time.monotonic()
            if now - last >= 0.2:
                last = now
                frac = min(0.999, (done + best * item.size_gb) / total)
                self.q.put(("progress", frac, f"{label} · {best * 100:.0f} %"))

    def _download_extra(self, item: Item, label: str, done: float, total: float) -> None:
        """Imágenes y audio: descarga verificada con SHA-256; el progreso se mide por lo que va pesando la carpeta."""
        outcome: dict[str, Exception] = {}

        def progress(_msg: str) -> None:
            if self.cancel.is_set():
                raise _Stop          # se detiene al terminar el archivo en curso

        def run() -> None:
            try:
                if item.group == "image":
                    image_models.download(item.ref, progress)
                else:
                    audio_models.download(progress, item.ref)
            except Exception as exc:
                outcome["exc"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        expected = max(1.0, item.size_gb * 1e9)
        while thread.is_alive():
            thread.join(0.4)
            part = min(0.99, mc.dir_size(item.ref.dir) / expected)
            frac = min(0.999, (done + part * item.size_gb) / total)
            self.q.put(("progress", frac, f"{label} · {part * 100:.0f} %"))
        if "exc" in outcome:
            raise outcome["exc"]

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
                              "ábrelo y pulsa «Buscar de nuevo». (Stable Diffusion y Whisper no lo necesitan.)")
            self._refresh_summary()
        elif kind == "current":
            self.rows[a]["status"].configure(text="Descargando…")
        elif kind == "progress":
            self.bar.set(a)
            self.status_lbl.configure(text=b, text_color=MUTED)
        elif kind == "model_done":
            if self.rows[a]["item"].group == "ollama":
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
            self.status_lbl.configure(text="Cancelando… (se detiene al terminar el archivo en curso)", text_color=MUTED)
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


def open_manager(master, cfg: dict, on_close=None, preselect: tuple[str, ...] = ()) -> ModelManager:
    """Abre el gestor (una sola ventana a la vez). `preselect` marca de entrada modelos concretos."""
    current = getattr(master, "_model_manager", None)
    if current is not None:
        try:
            if current.winfo_exists():
                current.lift()
                current.focus_force()
                return current
        except tk.TclError:
            pass
    win = ModelManager(master, cfg, on_close, preselect)
    master._model_manager = win
    return win
