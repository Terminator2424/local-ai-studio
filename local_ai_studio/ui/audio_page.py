"""Página «Transcribir audio»: convierte audio o vídeo en texto con Whisper, en tu equipo, y puede resumirlo con el modelo de texto."""
from __future__ import annotations

import contextlib
import logging
import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

from ..audio.transcriber import AUDIO_EXTENSIONS, AudioTranscriber, TranscribeResult, default_device
from ..chat.engine import ChatEngine, Params
from ..core.i18n import t
from ..core.paths import BASE_DIR
from .theme import ACCENT, BG, BORDER, ERR, MUTED, OK, SUNKEN, TEXT, WARN, font
from .widgets import Card, DropZone, PageHeader, autowrap, button, section_label

log = logging.getLogger(__name__)

SUMMARY_PROMPT = (
    "Eres un asistente experto en síntesis. Lee la transcripción y devuelve un resumen ejecutivo con viñetas de los "
    "puntos más importantes. Sé objetivo y neutral, no inventes datos y responde en el idioma de la transcripción."
)
STATUS_COLORS = {"muted": MUTED, "ok": OK, "warn": WARN, "err": ERR}
NOTICE_FILL = ("#fff7ed", "#2a2113")
NOTICE_BORDER = ("#fed7aa", "#4a3414")


def _human(n: int) -> str:
    size = float(n)
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
    return f"{n} B"


class AudioPage(ctk.CTkFrame):
    def __init__(self, master, app, **kwargs):
        kwargs.setdefault("fg_color", "transparent")
        super().__init__(master, **kwargs)
        self.app = app
        self.cfg = app.cfg
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.current_file: str | None = None
        self.working = False
        self.job_name = ""
        self.stage = ""
        self.ready = False
        self._poll_id: str | None = None
        self.saves_dir = BASE_DIR / "transcripciones"
        self.model_path = BASE_DIR / "models" / "faster-whisper-small"
        self.transcriber = AudioTranscriber(model_size=str(self.model_path), device=default_device())
        self.engine = ChatEngine(self.cfg)
        self._build()
        self._apply_texts()
        self._check_ready()
        self._poll()

    # ------------------------------------------------------------------ protocolo de página
    def busy(self) -> bool:
        return self.working

    def shutdown(self) -> None:
        self.cancel.set()

    def on_theme(self) -> None:
        pass

    def on_show(self) -> None:
        self._check_ready()

    def on_language(self) -> None:
        self._apply_texts()
        self._check_ready()

    # ------------------------------------------------------------------ construcción
    def _build(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.header = PageHeader(self)
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 18))

        self.notice = Card(self, fg_color=NOTICE_FILL, border_color=NOTICE_BORDER)
        self.notice_title = ctk.CTkLabel(self.notice, text="", font=font(14, "bold"), text_color=WARN, anchor="w")
        self.notice_title.pack(fill="x", padx=18, pady=(14, 2))
        self.notice_body = ctk.CTkLabel(self.notice, text="", font=font(13), text_color=TEXT, anchor="w", justify="left")
        self.notice_body.pack(fill="x", padx=18, pady=(0, 12))
        autowrap(self.notice_body, self.notice, pad=40)
        self.btn_models = button(self.notice, "", self._open_models, kind="soft", icon="download", width=240)

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=0, minsize=330)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        left = Card(body)
        left.grid(row=0, column=0, sticky="new", padx=(0, 16))
        left.grid_columnconfigure(0, weight=1)
        self.lbl_file_section = section_label(left)
        self.lbl_file_section.grid(row=0, column=0, sticky="w", padx=20, pady=(18, 10))
        self.drop = DropZone(left, "audio", "", "", self.load_file)
        self.drop.grid(row=1, column=0, sticky="ew", padx=20)
        self.btn_choose = button(left, "", self.load_file, kind="soft", icon="folder")
        self.btn_choose.grid(row=2, column=0, sticky="ew", padx=20, pady=(10, 0))
        self.btn_transcribe = button(left, "", self.start_transcription, kind="primary", height=42)
        self.btn_transcribe.grid(row=3, column=0, sticky="ew", padx=20, pady=(16, 0))
        self.btn_cancel = button(left, "", self.cancel_transcription, kind="ghost")
        self.btn_cancel.grid(row=4, column=0, sticky="ew", padx=20, pady=(8, 0))
        self.btn_cancel.grid_remove()
        self.bar = ctk.CTkProgressBar(left, height=6, corner_radius=3, progress_color=ACCENT, fg_color=BORDER)
        self.bar.set(0)
        self.bar.grid(row=5, column=0, sticky="ew", padx=20, pady=(18, 0))
        self.lbl_status = ctk.CTkLabel(left, text="", font=font(12), text_color=MUTED, anchor="w", justify="left")
        self.lbl_status.grid(row=6, column=0, sticky="ew", padx=20, pady=(8, 18))
        autowrap(self.lbl_status, left, pad=40)

        right = Card(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(right, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(14, 8))
        top.grid_columnconfigure(0, weight=1)
        self.lbl_result_section = section_label(top)
        self.lbl_result_section.grid(row=0, column=0, sticky="w")
        tools = ctk.CTkFrame(top, fg_color="transparent")
        tools.grid(row=0, column=1, sticky="e")
        self.btn_copy = button(tools, "", self.copy_to_clipboard, kind="soft", icon="copy", width=108, height=30)
        self.btn_copy.pack(side="left", padx=(0, 6))
        self.btn_save = button(tools, "", self.save_to_file, kind="soft", icon="download", width=150, height=30)
        self.btn_save.pack(side="left", padx=(0, 6))
        self.btn_folder = button(tools, "", self._open_folder, kind="soft", icon="folder", width=140, height=30)
        self.btn_folder.pack(side="left")

        holder = ctk.CTkFrame(right, fg_color=SUNKEN, corner_radius=10)
        holder.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 12))
        holder.grid_columnconfigure(0, weight=1)
        holder.grid_rowconfigure(0, weight=1)
        self.txt = ctk.CTkTextbox(holder, font=font(13), fg_color="transparent", text_color=TEXT, wrap="word", border_width=0)
        self.txt.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.empty = ctk.CTkLabel(holder, text="", font=font(13), text_color=MUTED, justify="center")
        self.empty.place(relx=0.5, rely=0.5, anchor="center")
        self.btn_summarize = button(right, "", self.summarize_text, kind="soft", width=190)
        self.btn_summarize.grid(row=2, column=0, sticky="w", padx=20, pady=(0, 16))

    def _apply_texts(self) -> None:
        self.header.set_texts(t("audio.title"), t("audio.subtitle"))
        self.lbl_file_section.configure(text=t("audio.section_file").upper())
        self.lbl_result_section.configure(text=t("audio.section_result").upper())
        self.btn_transcribe.configure(text=t("audio.transcribe"))
        self.btn_cancel.configure(text=t("common.cancel"))
        self.btn_copy.configure(text=t("common.copy"))
        self.btn_save.configure(text=t("audio.save_as"))
        self.btn_folder.configure(text=t("common.open_folder"))
        self.btn_summarize.configure(text=t("audio.summarize"))
        self.btn_models.configure(text=t("audio.open_models"))
        self.empty.configure(text=t("audio.empty"))
        self._refresh_drop()

    def _refresh_drop(self) -> None:
        if self.current_file:
            path = Path(self.current_file)
            size = _human(path.stat().st_size) if path.exists() else ""
            self.drop.set_texts(path.name, size)
            self.btn_choose.configure(text=t("audio.change"))
        else:
            self.drop.set_texts(t("audio.drop_title"), t("audio.drop_hint"))
            self.btn_choose.configure(text=t("audio.choose"))

    # ------------------------------------------------------------------ estado
    def _status(self, text: str, kind: str = "muted") -> None:
        self.lbl_status.configure(text=text, text_color=STATUS_COLORS[kind])

    def _check_ready(self) -> None:
        code = self.transcriber.status_code()
        self.ready = code == "ok"
        if self.ready:
            self.notice.grid_remove()
        else:
            if code == "no_model":
                self.notice_title.configure(text=t("audio.need_title"))
                self.notice_body.configure(text=t("audio.need_body"))
                self.btn_models.pack(anchor="w", padx=18, pady=(0, 14))
            else:
                self.notice_title.configure(text=t("audio.unavailable_title"))
                self.notice_body.configure(text=t("audio.unavailable_frozen" if code == "frozen" else "audio.unavailable_lib"))
                self.btn_models.pack_forget()
            self.notice.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        self._sync()

    def _refresh_empty(self) -> None:
        if self.txt.get("1.0", "end-1c").strip():
            self.empty.place_forget()
        else:
            self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def _sync(self) -> None:
        idle = not self.working
        has_text = bool(self.txt.get("1.0", "end-1c").strip())
        self.btn_choose.configure(state="normal" if idle else "disabled")
        self.btn_transcribe.configure(state="normal" if idle and self.current_file and self.ready else "disabled")
        self.btn_summarize.configure(state="normal" if idle and has_text else "disabled")
        self.btn_copy.configure(state="normal" if has_text else "disabled")
        self.btn_save.configure(state="normal" if has_text else "disabled")
        if self.working and self.stage == "transcribe":
            self.btn_cancel.grid()
        else:
            self.btn_cancel.grid_remove()
        self._refresh_empty()

    # ------------------------------------------------------------------ acciones
    def load_file(self) -> None:
        patterns = " ".join(f"*{e}" for e in AUDIO_EXTENSIONS)
        filepath = filedialog.askopenfilename(title=t("audio.choose_title"),
                                              filetypes=[(t("audio.filetype_media"), patterns), (t("audio.filetype_all"), "*.*")])
        if filepath:
            self.set_file(filepath)

    def set_file(self, filepath: str) -> None:
        """Elige el archivo a transcribir (desde el diálogo o soltándolo en la ventana)."""
        if self.working:
            return
        ext = Path(filepath).suffix.lower()
        if ext not in AUDIO_EXTENSIONS:
            self._status(t("audio.bad_format", ext=ext or "?"), "warn")
            return
        self.current_file = filepath
        self.txt.delete("1.0", "end")
        self.bar.set(0)
        self._status("")
        self._refresh_drop()
        self._sync()

    def start_transcription(self) -> None:
        if not self.current_file or self.working or not self.ready:
            return
        if not self.app.begin_job("Transcripción de audio"):
            return
        self.working, self.stage, self.job_name = True, "transcribe", "Transcripción de audio"
        self.cancel.clear()
        self.txt.delete("1.0", "end")
        self.bar.set(0)
        self._status(t("audio.status_loading"))
        self._sync()
        threading.Thread(target=self._transcribe_worker, args=(self.current_file,), daemon=True).start()

    def _transcribe_worker(self, path: str) -> None:
        try:
            result = self.transcriber.transcribe(path, self.cancel, on_text=lambda s: self.q.put(("text", s)),
                                                 on_progress=lambda f: self.q.put(("progress", f)))
            self.q.put(("done", result))
        except Exception as exc:
            self.q.put(("error", str(exc)))
        finally:
            self.transcriber.unload()
            self.q.put(("end", None))

    def cancel_transcription(self) -> None:
        self.cancel.set()
        self.btn_cancel.configure(state="disabled")
        self._status(t("audio.status_cancelling"))

    def summarize_text(self) -> None:
        text = self.txt.get("1.0", "end-1c")
        if len(text.strip()) < 50:
            self._status(t("audio.too_short"), "warn")
            return
        if self.working or not self.app.begin_job("Resumen de texto"):
            return
        self.working, self.stage, self.job_name = True, "summary", "Resumen de texto"
        self._status(t("audio.summarizing"))
        self._sync()
        threading.Thread(target=self._summary_worker, args=(text,), daemon=True).start()

    def _summary_worker(self, text: str) -> None:
        try:
            model = self.cfg.get("ollama", {}).get("text_model", "qwen2.5:7b")
            self.app.manager.use_llm(model)
            messages = [{"role": "system", "content": SUMMARY_PROMPT},
                        {"role": "user", "content": f"Transcripción / Transcript:\n\n{text}"}]
            reply = self.engine.stream(model, messages, Params(temperature=0.3))
            self.q.put(("summary", reply.text))
        except Exception as exc:
            self.q.put(("summary_error", str(exc)))
        finally:
            self.q.put(("end", None))

    def copy_to_clipboard(self) -> None:
        text = self.txt.get("1.0", "end-1c")
        if text.strip():
            self.clipboard_clear()
            self.clipboard_append(text)
            self._status(t("audio.copied"), "ok")

    def _open_models(self) -> None:
        from .model_manager import open_manager
        open_manager(self.app, self.cfg, on_close=self._check_ready, preselect=("audio:whisper-small",))

    def save_to_file(self) -> None:
        text = self.txt.get("1.0", "end-1c")
        if not text.strip():
            return
        self.saves_dir.mkdir(parents=True, exist_ok=True)
        filepath = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[(t("audio.filetype_txt"), "*.txt"), (t("audio.filetype_all"), "*.*")],
            initialdir=str(self.saves_dir), initialfile=f"transcripcion_{datetime.now():%Y%m%d}.txt")
        if filepath:
            Path(filepath).write_text(text, encoding="utf-8")
            self._status(t("audio.saved"), "ok")

    def _open_folder(self) -> None:
        self.saves_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.saves_dir))                # noqa: S606  (carpeta fija de la aplicación)

    # ------------------------------------------------------------------ cola de mensajes (los hilos no tocan Tk)
    def _poll(self) -> None:
        try:
            while True:
                self._handle(*self.q.get_nowait())
        except queue.Empty:
            pass
        with contextlib.suppress(tk.TclError):
            self._poll_id = self.after(100, self._poll)

    def _handle(self, kind: str, a) -> None:
        if kind == "text":
            self.empty.place_forget()
            self.txt.insert("end", a)
            self.txt.see("end")
        elif kind == "progress":
            self.bar.set(a)
        elif kind == "done":
            self._on_done(a)
        elif kind == "error":
            self._status(a, "err")
        elif kind == "summary":
            self._status(t("audio.summary_ready"), "ok")
            self._show_summary_window(a)
        elif kind == "summary_error":
            self._status(t("audio.summary_error", error=a), "err")
        elif kind == "end":
            self.working, self.stage = False, ""
            self.app.end_job(self.job_name)
            self._sync()

    def _on_done(self, result: TranscribeResult) -> None:
        where = ""
        if result.text:
            self.saves_dir.mkdir(parents=True, exist_ok=True)
            stem = Path(self.current_file or "audio").stem
            target = self.saves_dir / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.txt"
            target.write_text(result.text, encoding="utf-8")
            where = t("audio.saved_in", name=target.name)
        if self.cancel.is_set():
            self._status(t("audio.status_cancelled", where=where), "warn")
        else:
            self.bar.set(1)
            self._status(t("audio.status_done", lang=result.language, where=where), "ok")

    def _show_summary_window(self, summary_text: str) -> None:
        win = ctk.CTkToplevel(self)
        win.configure(fg_color=BG)
        win.title(t("audio.summary_title"))
        win.geometry("680x540")
        win.transient(self.winfo_toplevel())
        card = Card(win)
        card.pack(fill="both", expand=True, padx=20, pady=(20, 10))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(1, weight=1)
        section_label(card, t("audio.summary_title")).grid(row=0, column=0, sticky="w", padx=20, pady=(16, 8))
        box = ctk.CTkTextbox(card, font=font(14), fg_color=SUNKEN, text_color=TEXT, border_width=0, corner_radius=10, wrap="word")
        box.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 18))
        box.insert("1.0", summary_text)
        box.configure(state="disabled")

        def copy_summary() -> None:
            win.clipboard_clear()
            win.clipboard_append(summary_text)
            btn.configure(text=t("audio.copied_short"))
        btn = button(win, t("audio.copy_summary"), copy_summary, kind="primary", icon="copy", width=190, height=38)
        btn.pack(pady=(0, 20))
