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
from ..core.i18n import t
from ..core.ollama_client import get_client
from ..core.paths import FROZEN
from ..images import models as image_models
from . import icons
from .theme import ACCENT, BG, BORDER, ERR, HOVER, MUTED, OK, SURFACE, TEXT, WARN, font
from .widgets import Card, autowrap, button, section_label

log = logging.getLogger(__name__)

PRESETS = ("minimo", "recomendado", "completo")
NOTICE_FILL = ("#fff7ed", "#2a2113")
NOTICE_BORDER = ("#fed7aa", "#4a3414")


class _Stop(Exception):
    """El usuario canceló la descarga."""


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    size_gb: float
    group: str                 # «ollama», «image» o «audio»
    tier: str
    ref: Any = None            # CatalogModel, ImageModel o AudioModel


def build_items() -> list[Item]:
    """Modelos que el gestor ofrece; imágenes y audio solo en la instalación completa (el .exe no lleva PyTorch ni Whisper)."""
    items = [Item(m.name, m.title, m.size_gb, "ollama", m.tier, m) for m in mc.CATALOG]
    if not FROZEN:
        for m in image_models.CATALOG.values():
            items.append(Item(f"image:{m.key}", m.title, m.size_mb / 1000, "image", "completo", m))
        w = audio_models.WHISPER
        items.append(Item(f"audio:{w.key}", w.title, w.size_mb / 1000, "audio", "completo", w))
    return items


def _name_of(entry: Any) -> str | None:
    if isinstance(entry, dict):
        return entry.get("model") or entry.get("name")
    return getattr(entry, "model", None) or getattr(entry, "name", None)


class ModelManager(ctk.CTkToplevel):
    def __init__(self, master, cfg: dict, on_close=None, preselect: tuple[str, ...] = ()):
        super().__init__(master)
        self.configure(fg_color=BG)
        self.cfg = cfg
        self.on_close = on_close
        self.title(t("models.window_title"))
        self.geometry("780x820")
        self.minsize(640, 600)
        self.transient(master)
        self.items = build_items()
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.installed: set[str] = set()
        self.ollama_ok: bool | None = None
        self.downloading = False
        self.vars: dict[str, tk.BooleanVar] = {}
        self.rows: dict[str, dict[str, Any]] = {}
        self.seg_labels: dict[str, str | None] = {t(f"models.seg.{k}"): k for k in PRESETS}
        self.seg_labels[t("models.seg.custom")] = None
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
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=24, pady=(22, 12))
        ctk.CTkLabel(head, text=t("models.heading"), font=font(22, "bold"), text_color=TEXT, anchor="w").pack(fill="x")
        sub = ctk.CTkLabel(head, text=t("models.subtitle"), font=font(13), text_color=MUTED, anchor="w", justify="left")
        sub.pack(fill="x", pady=(2, 0))
        autowrap(sub, head, pad=8)

        self.banner = Card(self, fg_color=NOTICE_FILL, border_color=NOTICE_BORDER)
        self.banner_lbl = ctk.CTkLabel(self.banner, text=t("models.banner.ollama_down"), font=font(13), text_color=WARN,
                                       anchor="w", justify="left")
        self.banner_lbl.pack(fill="x", padx=16, pady=12)
        autowrap(self.banner_lbl, self.banner, pad=32)

        self.seg = ctk.CTkSegmentedButton(self, values=list(self.seg_labels), command=self._on_segment, height=38, corner_radius=10,
                                          border_width=4, fg_color=HOVER, selected_color=SURFACE, selected_hover_color=SURFACE,
                                          unselected_color=HOVER, unselected_hover_color=BORDER, text_color=TEXT, font=font(13, "bold"))
        self.seg.pack(fill="x", padx=24, pady=(0, 6))
        self.preset_info = ctk.CTkLabel(self, text="", font=font(12), text_color=MUTED, anchor="w", justify="left")
        self.preset_info.pack(fill="x", padx=28, pady=(0, 4))
        autowrap(self.preset_info, self, pad=56)

        # el pie va primero (side="bottom") para que la lista, que se estira, nunca lo empuje fuera de la ventana
        foot = Card(self)
        foot.pack(side="bottom", fill="x", padx=20, pady=(6, 20))
        self.summary = ctk.CTkLabel(foot, text="", font=font(13, "bold"), text_color=TEXT, anchor="w", justify="left")
        self.summary.pack(fill="x", padx=18, pady=(14, 8))
        autowrap(self.summary, foot, pad=36)
        self.bar = ctk.CTkProgressBar(foot, height=6, corner_radius=3, progress_color=ACCENT, fg_color=BORDER)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=18)
        self.status_lbl = ctk.CTkLabel(foot, text="", font=font(12), text_color=MUTED, anchor="w", justify="left")
        self.status_lbl.pack(fill="x", padx=18, pady=(8, 2))
        autowrap(self.status_lbl, foot, pad=36)
        buttons = ctk.CTkFrame(foot, fg_color="transparent")
        buttons.pack(fill="x", padx=18, pady=(8, 16))
        self.btn_download = button(buttons, t("models.btn.download"), self._start_download, kind="primary", icon="download",
                                   width=170, height=40)
        self.btn_download.pack(side="right")
        self.btn_close = button(buttons, t("common.close"), self._on_close_button, kind="soft", width=190, height=40)
        self.btn_close.pack(side="right", padx=(0, 10))
        self.btn_retry = button(buttons, t("models.btn.retry"), self._load_installed, kind="ghost", icon="refresh", width=170, height=40)
        self.btn_retry.pack(side="left")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=BORDER)
        self.scroll.pack(fill="both", expand=True, padx=14, pady=(4, 4))
        for tier in PRESETS:
            section_label(self.scroll, t(f"models.tier.{tier}")).pack(fill="x", padx=10, pady=(12, 4))
            for item in (i for i in self.items if i.group == "ollama" and i.tier == tier):
                self._add_row(item)
        section_label(self.scroll, t("models.tier.extras")).pack(fill="x", padx=10, pady=(16, 4))
        extras = [i for i in self.items if i.group != "ollama"]
        if extras:
            for item in extras:
                self._add_row(item)
        else:
            note = ctk.CTkLabel(self.scroll, text=t("models.extras_frozen"), font=font(12), text_color=MUTED, anchor="w",
                                justify="left")
            note.pack(fill="x", padx=12, pady=4)
            autowrap(note, self.scroll, pad=48)

    def _add_row(self, item: Item) -> None:
        row = Card(self.scroll)
        row.pack(fill="x", padx=4, pady=4)
        row.grid_columnconfigure(1, weight=1)
        var = tk.BooleanVar(value=False)
        cb = ctk.CTkCheckBox(row, text="", variable=var, width=24, checkbox_width=22, checkbox_height=22, corner_radius=6,
                             command=self._on_toggle, fg_color=ACCENT, hover_color=ACCENT, border_color=BORDER,
                             checkmark_color="#ffffff")
        cb.grid(row=0, column=0, rowspan=2, padx=(16, 4), pady=14)
        ctk.CTkLabel(row, text=item.title, font=font(14, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=1, sticky="w", pady=(12, 0))
        purpose = ctk.CTkLabel(row, text=t("models.purpose." + mc.i18n_key(item.key)), font=font(12), text_color=MUTED,
                               anchor="w", justify="left")
        purpose.grid(row=1, column=1, sticky="ew", pady=(0, 12))
        autowrap(purpose, row, pad=190)
        ctk.CTkLabel(row, text=mc.human_size(item.size_gb), font=font(12), text_color=MUTED).grid(
            row=0, column=2, padx=16, sticky="e", pady=(12, 0))
        status = ctk.CTkLabel(row, text="", font=font(12), text_color=ACCENT, compound="left")
        status.grid(row=1, column=2, padx=16, sticky="e", pady=(0, 12))
        self.vars[item.key] = var
        self.rows[item.key] = {"cb": cb, "status": status, "item": item}

    def _set_status(self, key: str, kind: str) -> None:
        lbl = self.rows[key]["status"]
        if kind == "installed":
            lbl.configure(text=t("models.status.installed"), text_color=OK, image=icons.icon("check", "ok", 14))
        elif kind in ("queued", "downloading"):
            lbl.configure(text=t(f"models.status.{kind}"), text_color=ACCENT, image=None)
        else:
            lbl.configure(text="", image=None)

    # ------------------------------------------------------------------ selección
    def _on_segment(self, label: str) -> None:
        preset = self.seg_labels.get(label)
        if preset:
            self._apply_preset(preset)
        else:
            self.preset_info.configure(text=t("models.info.custom"))
            self._refresh_summary()

    def _apply_preset(self, preset: str) -> None:
        chosen = {m.name for m in mc.preset_models(preset)}
        if preset == "completo":
            chosen |= {i.key for i in self.items if i.group != "ollama"}
        for key, var in self.vars.items():
            var.set(key in chosen or self._is_installed(self.rows[key]["item"]))
        self.seg.set(t(f"models.seg.{preset}"))
        self.preset_info.configure(text=t(f"models.info.{preset}"))
        self._refresh_rows()

    def _preselect(self, keys: tuple[str, ...]) -> None:
        """Marca solo estos modelos (por ejemplo, Whisper cuando se llega desde la página de Audio)."""
        for key, var in self.vars.items():
            var.set(key in keys or self._is_installed(self.rows[key]["item"]))
        self.seg.set(t("models.seg.custom"))
        self.preset_info.configure(text=t("models.info.custom"))
        self._refresh_rows()

    def _on_toggle(self) -> None:
        self.seg.set(t("models.seg.custom"))
        self.preset_info.configure(text=t("models.info.custom"))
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
                self._set_status(key, "installed")
            elif not self.downloading:
                self._set_status(key, "")
            r["cb"].configure(state="disabled" if inst or self.downloading else "normal")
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
            text = t("models.free_split", ollama=mc.human_size(free_o), other=mc.human_size(free_x))
            return ok_o and ok_x, max(miss_o, miss_x), total, text
        free = free_x if need_x and not need_o else free_o
        fits, missing = mc.space_check(total, free)
        return fits, missing, total, mc.human_size(free)

    def _refresh_summary(self) -> None:
        todo = self._todo()
        fits, missing, need, free_text = self._space(todo)
        if not todo:
            text = t("models.summary.all_installed") if self._selected() else t("models.summary.none_marked")
            color = MUTED
        elif fits:
            count = t("models.count.one" if len(todo) == 1 else "models.count.many", n=len(todo))
            text = t("models.summary.todo", size=mc.human_size(need), count=count, free=free_text)
            color = TEXT
        else:
            text = t("models.summary.no_space", missing=f"{missing:.1f}", need=mc.human_size(need), free=free_text)
            color = ERR
        self.summary.configure(text=text, text_color=color)
        blocked = self.ollama_ok is False and any(i.group == "ollama" for i in todo)
        can = bool(todo) and fits and not blocked and not self.downloading
        self.btn_download.configure(state="normal" if can else "disabled")
        self.btn_retry.configure(state="disabled" if self.downloading else "normal")
        self.btn_close.configure(text=t("models.btn.cancel_download") if self.downloading else t("common.close"))
        self.seg.configure(state="disabled" if self.downloading else "normal")

    def _show_banner(self, show: bool) -> None:
        if show:
            self.banner.pack(fill="x", padx=24, pady=(0, 10), before=self.seg)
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
        self.status_lbl.configure(text=t("models.progress.starting"), text_color=MUTED)
        for item in todo:
            self._set_status(item.key, "queued")
        self._refresh_rows()
        threading.Thread(target=self._worker, args=(todo,), daemon=True).start()

    def _worker(self, todo: list[Item]) -> None:
        total = round(sum(i.size_gb for i in todo), 2) or 1.0
        done = 0.0
        try:
            client = None
            for idx, item in enumerate(todo, 1):
                self.q.put(("current", item.key, None))
                if item.group == "ollama":
                    client = client or get_client(self.cfg)
                    self._pull_ollama(client, item, idx, len(todo), done, total)
                else:
                    self._download_extra(item, idx, len(todo), done, total)
                done += item.size_gb
                self.q.put(("model_done", item.key, None))
            self.q.put(("finished", None, None))
        except _Stop:
            self.q.put(("cancelled", None, None))
        except Exception as exc:
            self.q.put(("error", str(exc), None))

    def _progress_text(self, item: Item, idx: int, count: int, fraction: float) -> str:
        return t("models.progress.label", title=item.title, i=idx, n=count, pct=f"{fraction * 100:.0f}")

    def _pull_ollama(self, client, item: Item, idx: int, count: int, done: float, total: float) -> None:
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
                self.q.put(("progress", frac, self._progress_text(item, idx, count, best)))

    def _download_extra(self, item: Item, idx: int, count: int, done: float, total: float) -> None:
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
            self.q.put(("progress", frac, self._progress_text(item, idx, count, part)))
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
            self._show_banner(False)
            if not self.downloading:
                preset = self.seg_labels.get(self.seg.get())
                if preset:
                    self._apply_preset(preset)
                else:
                    self._refresh_rows()
        elif kind == "ollama_down":
            self.ollama_ok = False
            self._show_banner(True)
            self._refresh_summary()
        elif kind == "current":
            self._set_status(a, "downloading")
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
            self.status_lbl.configure(text=t("models.done"), text_color=OK)
            self._refresh_rows()
        elif kind == "cancelled":
            self.downloading = False
            self.status_lbl.configure(text=t("models.cancelled"), text_color=MUTED)
            self._refresh_rows()
        elif kind == "error":
            self.downloading = False
            low = str(a).lower()
            msg = t("models.error_ollama") if any(k in low for k in ("connect", "refused", "winerror")) else str(a)
            self.status_lbl.configure(text=t("models.error", error=msg), text_color=ERR)
            self._refresh_rows()

    # ------------------------------------------------------------------ cierre
    def _on_close_button(self) -> None:
        if self.downloading:
            self.cancel.set()
            self.status_lbl.configure(text=t("models.cancelling"), text_color=MUTED)
        else:
            self._close()

    def _close(self) -> None:
        if self.downloading and not messagebox.askyesno(t("models.confirm_close_title"), t("models.confirm_close"), parent=self):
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
