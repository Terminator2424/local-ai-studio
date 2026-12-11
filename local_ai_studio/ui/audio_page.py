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

from ..audio.transcriber import AUDIO_EXTENSIONS, AudioTranscriber, TranscribeResult, default_device, download_command
from ..chat.engine import ChatEngine, Params
from ..core.paths import BASE_DIR
from .theme import ACCENT, BORDER, ERR, MUTED, OK, SURFACE, TEXT, WARN, font, ghost_button, label, primary_button

log = logging.getLogger(__name__)

SUMMARY_PROMPT = (
    "Eres un asistente experto en síntesis. Lee la transcripción y devuelve un resumen ejecutivo con viñetas de los "
    "puntos más importantes. Sé objetivo y neutral, no inventes datos y responde en el idioma de la transcripción."
)
STATUS_COLORS = {"muted": MUTED, "ok": OK, "warn": WARN, "err": ERR}


class AudioPage(ctk.CTkFrame):
    title = "Transcribir audio"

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

    # ------------------------------------------------------------------ construcción
    def _build(self) -> None:
        label(self, "Transcribir audio", 20, "bold").pack(anchor="w", padx=24, pady=(18, 2))
        self.sub = label(self, "Convierte audio o vídeo en texto sin salir de tu equipo. Admite MP3, WAV, M4A, MP4 y MKV, entre otros.",
                         13, muted=True, anchor="w", justify="left", wraplength=900)
        self.sub.pack(fill="x", padx=24, pady=(0, 10))

        self.notice_box = ctk.CTkFrame(self, fg_color=SURFACE, border_width=1, border_color=BORDER, corner_radius=10)
        self.notice = label(self.notice_box, "", 13, anchor="w", justify="left", wraplength=860)
        self.notice.configure(text_color=WARN)
        self.notice.pack(fill="x", padx=14, pady=(10, 6))
        self.btn_cmd = ghost_button(self.notice_box, "Copiar comando de descarga", self._copy_command, width=230, height=30)

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=24, pady=(4, 4))
        self.btn_load = primary_button(row, "Elegir archivo…", self.load_file, width=160, height=34)
        self.btn_load.pack(side="left")
        self.lbl_file = label(row, "Ningún archivo seleccionado", 13, muted=True)
        self.lbl_file.pack(side="left", padx=12)

        row2 = ctk.CTkFrame(self, fg_color="transparent")
        row2.pack(fill="x", padx=24, pady=(4, 4))
        self.btn_transcribe = primary_button(row2, "Transcribir", self.start_transcription, width=160, height=34)
        self.btn_transcribe.pack(side="left")
        self.btn_cancel = ghost_button(row2, "Cancelar", self.cancel_transcription, width=110, height=34)
        self.btn_cancel.pack(side="left", padx=(8, 0))
        self.bar = ctk.CTkProgressBar(row2, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.pack(side="left", fill="x", expand=True, padx=14)

        self.lbl_status = label(self, "", 13, muted=True, anchor="w", justify="left", wraplength=900)
        self.lbl_status.pack(fill="x", padx=24, pady=(2, 4))

        self.txt = ctk.CTkTextbox(self, font=font(13), fg_color=SURFACE, text_color=TEXT, border_width=1,
                                  border_color=BORDER, wrap="word")
        self.txt.pack(fill="both", expand=True, padx=24, pady=(4, 8))

        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(fill="x", padx=24, pady=(0, 18))
        self.btn_summarize = ghost_button(actions, "Resumir con IA", self.summarize_text, width=150, height=32)
        self.btn_summarize.pack(side="left")
        self.btn_copy = ghost_button(actions, "Copiar", self.copy_to_clipboard, width=100, height=32)
        self.btn_copy.pack(side="left", padx=8)
        self.btn_save = ghost_button(actions, "Guardar como…", self.save_to_file, width=130, height=32)
        self.btn_save.pack(side="left")
        self.btn_folder = ghost_button(actions, "Abrir carpeta", self._open_folder, width=120, height=32)
        self.btn_folder.pack(side="left", padx=8)

    # ------------------------------------------------------------------ estado
    def _status(self, text: str, kind: str = "muted") -> None:
        self.lbl_status.configure(text=text, text_color=STATUS_COLORS[kind])

    def _check_ready(self) -> None:
        reason = self.transcriber.availability()
        self.ready = reason is None
        if reason is None:
            self.notice_box.pack_forget()
        else:
            if self.transcriber.can_download_model():
                reason += "\nPulsa «Copiar comando», pégalo en PowerShell dentro de la carpeta del proyecto y vuelve aquí cuando termine."
                self.btn_cmd.pack(anchor="w", padx=14, pady=(0, 12))
            else:
                self.btn_cmd.pack_forget()
            self.notice.configure(text=reason)
            self.notice_box.pack(fill="x", padx=24, pady=(0, 8), after=self.sub)
        self._sync()

    def _sync(self) -> None:
        idle = not self.working
        has_text = bool(self.txt.get("1.0", "end-1c").strip())
        self.btn_load.configure(state="normal" if idle else "disabled")
        self.btn_transcribe.configure(state="normal" if idle and self.current_file and self.ready else "disabled")
        self.btn_cancel.configure(state="normal" if self.working and self.stage == "transcribe" else "disabled")
        self.btn_summarize.configure(state="normal" if idle and has_text else "disabled")
        self.btn_copy.configure(state="normal" if has_text else "disabled")
        self.btn_save.configure(state="normal" if has_text else "disabled")

    # ------------------------------------------------------------------ acciones
    def load_file(self) -> None:
        patterns = " ".join(f"*{e}" for e in AUDIO_EXTENSIONS)
        filepath = filedialog.askopenfilename(title="Elige un archivo de audio o vídeo",
                                              filetypes=[("Audio y vídeo", patterns), ("Todos los archivos", "*.*")])
        if not filepath:
            return
        self.current_file = filepath
        self.lbl_file.configure(text=Path(filepath).name, text_color=TEXT)
        self.txt.delete("1.0", "end")
        self.bar.set(0)
        self._status("")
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
        self._status("Cargando el modelo y transcribiendo…")
        self._sync()
        threading.Thread(target=self._transcribe_worker, args=(self.current_file,), daemon=True).start()

    def _transcribe_worker(self, path: str) -> None:
        try:
            result = self.transcriber.transcribe(path, self.cancel, on_text=lambda t: self.q.put(("text", t)),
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
        self._status("Cancelando…")

    def summarize_text(self) -> None:
        text = self.txt.get("1.0", "end-1c")
        if len(text.strip()) < 50:
            self._status("El texto es demasiado corto para resumir.", "warn")
            return
        if self.working or not self.app.begin_job("Resumen de texto"):
            return
        self.working, self.stage, self.job_name = True, "summary", "Resumen de texto"
        self._status("La IA está preparando el resumen…")
        self._sync()
        threading.Thread(target=self._summary_worker, args=(text,), daemon=True).start()

    def _summary_worker(self, text: str) -> None:
        try:
            model = self.cfg.get("ollama", {}).get("text_model", "qwen2.5:7b")
            self.app.manager.use_llm(model)
            messages = [{"role": "system", "content": SUMMARY_PROMPT},
                        {"role": "user", "content": f"Aquí está la transcripción:\n\n{text}"}]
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
            self._status("Texto copiado al portapapeles.", "ok")

    def _copy_command(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(download_command(self.model_path))
        self._status("Comando copiado. Pégalo en PowerShell, dentro de la carpeta del proyecto.", "ok")

    def save_to_file(self) -> None:
        text = self.txt.get("1.0", "end-1c")
        if not text.strip():
            return
        self.saves_dir.mkdir(parents=True, exist_ok=True)
        filepath = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Archivo de texto", "*.txt"), ("Todos los archivos", "*.*")],
            initialdir=str(self.saves_dir), initialfile=f"transcripcion_{datetime.now():%Y%m%d}.txt")
        if filepath:
            Path(filepath).write_text(text, encoding="utf-8")
            self._status("Archivo guardado.", "ok")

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
            self.txt.insert("end", a)
            self.txt.see("end")
        elif kind == "progress":
            self.bar.set(a)
        elif kind == "done":
            self._on_done(a)
        elif kind == "error":
            self._status(a, "err")
        elif kind == "summary":
            self._status("Resumen generado.", "ok")
            self._show_summary_window(a)
        elif kind == "summary_error":
            self._status(f"Error al resumir: {a}", "err")
        elif kind == "end":
            self.working, self.stage = False, ""
            self.app.end_job(self.job_name)
            self._sync()

    def _on_done(self, result: TranscribeResult) -> None:
        cancelled = self.cancel.is_set()
        if result.text:
            self.saves_dir.mkdir(parents=True, exist_ok=True)
            stem = Path(self.current_file or "audio").stem
            target = self.saves_dir / f"{stem}_{datetime.now():%Y%m%d_%H%M%S}.txt"
            target.write_text(result.text, encoding="utf-8")
            where = f" Guardado en transcripciones/{target.name}"
        else:
            where = ""
        if cancelled:
            self._status("Transcripción cancelada. Se conserva lo ya transcrito." + where, "warn")
        else:
            self.bar.set(1)
            self._status(f"Completado. Idioma detectado: {result.language}.{where}", "ok")

    def _show_summary_window(self, summary_text: str) -> None:
        win = ctk.CTkToplevel(self)
        win.title("Resumen ejecutivo")
        win.geometry("640x520")
        win.transient(self.winfo_toplevel())
        box = ctk.CTkTextbox(win, font=font(14), fg_color=SURFACE, text_color=TEXT, border_width=1, border_color=BORDER, wrap="word")
        box.pack(fill="both", expand=True, padx=20, pady=(20, 10))
        box.insert("1.0", summary_text)
        box.configure(state="disabled")

        def copy_summary() -> None:
            win.clipboard_clear()
            win.clipboard_append(summary_text)
            btn.configure(text="Copiado")
        btn = primary_button(win, "Copiar resumen", copy_summary, width=170, height=34)
        btn.pack(pady=(0, 18))
