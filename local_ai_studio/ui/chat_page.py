"""Página «Chat»: conversación local con Ollama, historial en SQLite, imágenes para el modelo de visión y dictado por voz.

Los módulos pesados (numpy, sounddevice, pyttsx3, Whisper) se cargan al usarlos por primera vez, no al abrir la ventana."""
from __future__ import annotations

import contextlib
import logging
import os
import queue
import re
import tempfile
import threading
import time
import wave
from html import escape
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

from ..agent.loop import Agent
from ..agent.policy import WORKSPACE, Policy, ToolDenied, validate_new_root
from ..chat import render, roles
from ..chat.engine import CHAT_MODELS, DEFAULT_MODEL, TOOL_MODELS, ChatEngine, Params, Reply, build_messages, est_tokens, is_vision
from ..chat.store import ChatStore, load_prefs, title_from, update_prefs
from ..core.errors import Cancelled
from ..core.i18n import t
from ..core.textutil import safe_name
from . import confirm_dialog, icons
from .confirm_slot import ConfirmSlot
from .model_picker import ModelPicker
from .theme import (ACCENT, BORDER, ERR, FONT, HOVER, LOG_COLORS, MUTED, SELECTED, SUNKEN, SURFACE, TEXT, font, label,
                    option_menu, slider)
from .widgets import Card, autowrap, button

try:
    from tkinterweb import HtmlFrame
    HAS_WEB = True
except Exception:
    HAS_WEB = False

log = logging.getLogger(__name__)
VISION_MODEL = "qwen2.5vl:7b"


class ChatPage(ctk.CTkFrame):
    title = "Chat"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.cfg = app.cfg
        self.store = ChatStore()
        self.engine = ChatEngine(self.cfg)
        self._transcriber: Any = None
        self._stream: Any = None
        self._is_recording = False
        self._transcribing = False
        self._is_speaking = False
        self._audio_frames: list = []

        self.prefs = load_prefs()
        self.policy = Policy(read_roots=[WORKSPACE, *self._saved_roots()], write_roots=[WORKSPACE])
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.conv_id: int | None = None
        self.messages: list = []
        self.attachments: list[str] = []
        self.streaming = False
        self.params_open = False
        self.log_open = False
        self._live_text = ""
        self._token = 0
        self._dots = 0
        self._typing_base = ""
        self._animating = False

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self._build_list()
        self._build_main()
        self._apply_texts()
        self._refresh_list()
        self.after(100, self._poll)
        self.after(400, self._animate)
        self._show_conversation(None)

    # ------------------------------------------------------------------ protocolo de página
    @property
    def theme_name(self) -> str:
        return "dark" if self.app.dark else "light"

    def on_theme(self):
        box = self._textbox_log()
        for tag, color in LOG_COLORS[self.theme_name].items():
            box.tag_configure(tag, foreground=color)
        self._render_all()

    def on_language(self):
        self._apply_texts()
        self.role_menu.configure(values=roles.display_names())
        self.picker.relabel()
        self._sync_role()
        self._refresh_list()
        self._render_all()

    def _textbox_log(self):
        return self.log_box._textbox

    def busy(self) -> bool:
        return self.streaming

    def shutdown(self):
        self.cancel.set()
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
                stream.close()
        with contextlib.suppress(Exception):
            self.store.close()

    def shortcut(self, name: str):
        if name == "run":
            if not self.streaming:
                self._send()
        elif name == "save":
            self._export()

    # ------------------------------------------------------------------ textos
    def _send_label(self) -> str:
        if self._transcribing:
            return t("chat.transcribing")
        return t("chat.stop") if self.streaming else t("chat.send")

    def _apply_texts(self):
        self.new_btn.configure(text=t("chat.new"))
        self.tools_switch.configure(text=t("chat.tools"))
        self.params_btn.configure(text=t("chat.params"))
        self.log_btn.configure(text=t("chat.log"))
        self.attach_btn.configure(text=t("chat.attach"))
        self.mic_btn.configure(text=t("chat.stop_record") if self._is_recording else t("chat.record"))
        self.send_btn.configure(text=self._send_label())
        self.listen_btn.configure(text=t("chat.listen"))
        self.regen_btn.configure(text=t("chat.regenerate"))
        self.export_btn.configure(text=t("chat.export"))
        self.add_root_btn.configure(text=t("chat.add_root"))
        self.lbl_temp.configure(text=t("chat.temperature"))
        self.lbl_topp.configure(text=t("chat.top_p"))
        self.lbl_tokens.configure(text=t("chat.max_tokens"))
        self.lbl_ctx.configure(text=t("chat.context"))
        self.lbl_system.configure(text=t("chat.system_prompt"))
        if self.tools_var.get():
            self._refresh_tools_label()

    # ------------------------------------------------------------------ lista de conversaciones
    def _build_list(self):
        left = ctk.CTkFrame(self, fg_color="transparent", width=236)
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(1, weight=1)
        self.new_btn = button(left, "", self._new, kind="primary", icon="chat", height=38)
        self.new_btn.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        self.conv_list = ctk.CTkScrollableFrame(left, fg_color="transparent", scrollbar_button_color=BORDER, width=200)
        self.conv_list.grid(row=1, column=0, sticky="nsew")

    def _refresh_list(self):
        for w in self.conv_list.winfo_children():
            w.destroy()
        convs = list(self.store.conversations())[:80]
        if not convs:
            label(self.conv_list, t("chat.empty_list"), 12, muted=True, anchor="w", justify="left", wraplength=190).pack(
                fill="x", padx=6, pady=6)
            return
        for c in convs:
            sel = c.id == self.conv_id
            row = ctk.CTkFrame(self.conv_list, fg_color=SELECTED if sel else "transparent", corner_radius=8)
            row.pack(fill="x", pady=1)
            name = c.title if len(c.title) < 24 else c.title[:23] + "…"
            ctk.CTkButton(row, text=name, anchor="w", height=32, corner_radius=8, fg_color="transparent", hover_color=HOVER,
                          text_color=TEXT, font=font(13, "bold" if sel else "normal"),
                          command=lambda i=c.id: self._open(i)).pack(side="left", fill="x", expand=True)
            ctk.CTkButton(row, text="", image=icons.icon("close", "muted", 12), width=26, height=26, corner_radius=6,
                          fg_color="transparent", hover_color=HOVER, command=lambda i=c.id: self._delete(i)).pack(
                side="right", padx=(0, 4))

    def _delete(self, conv_id: int):
        if self.streaming:
            return
        if messagebox.askyesno(t("chat.delete_title"), t("chat.delete_body")):
            self.store.delete(conv_id)
            if conv_id == self.conv_id:
                self._new()
            self._refresh_list()

    def _open(self, conv_id: int):
        if self.streaming:
            return
        conv = self.store.get(conv_id)
        if conv is None:
            return
        self.conv_id = conv_id
        self.model_var.set(conv.model if conv.model in CHAT_MODELS else self.prefs["model"])
        self._set_system(conv.system_prompt)
        self._show_conversation(conv_id)
        self._refresh_list()
        self._on_model(self.model_var.get())

    def _new(self):
        if self.streaming:
            return
        self.conv_id = None
        self.attachments.clear()
        self._refresh_attachments()
        self._show_conversation(None)
        self._refresh_list()
        self.input.focus_set()

    # ------------------------------------------------------------------ panel principal
    def _build_main(self):
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(2, weight=1)

        head = ctk.CTkFrame(main, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew")
        head.grid_columnconfigure(2, weight=1)
        self.picker = ModelPicker(head, list(CHAT_MODELS), self.prefs["model"], self._on_model, width=240, wrap=240)
        self.picker.grid(row=0, column=0, sticky="nw")
        self.model_var = self.picker.var
        self.role_var = ctk.StringVar(value=roles.display(roles.DEFAULT_ROLE))
        self.role_menu = option_menu(head, roles.display_names(), self.role_var, self._on_role, width=160)
        self.role_menu.grid(row=0, column=1, sticky="nw", padx=(10, 0))
        actions = ctk.CTkFrame(head, fg_color="transparent")
        actions.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.tools_var = ctk.BooleanVar(value=False)
        self.tools_switch = ctk.CTkSwitch(actions, text="", variable=self.tools_var, command=self._on_tools, progress_color=ACCENT,
                                          font=font(13), text_color=TEXT, width=90)
        self.tools_switch.pack(side="left", padx=(2, 14))
        self.params_btn = button(actions, "", self._toggle_params, kind="ghost", height=30, width=110)
        self.params_btn.pack(side="left")
        self.tools_bar = Card(head, corner_radius=8)
        self.tools_lbl = ctk.CTkLabel(self.tools_bar, text="", justify="left", anchor="w", font=font(11), text_color=MUTED)
        self.tools_lbl.pack(fill="x", padx=12, pady=(8, 2))
        autowrap(self.tools_lbl, self.tools_bar, pad=28)
        self.add_root_btn = button(self.tools_bar, "", self._add_root, kind="ghost", height=28)
        self.add_root_btn.pack(anchor="w", padx=12, pady=(2, 8))

        self.params_box = Card(main, corner_radius=10)
        self._build_params(self.params_box)

        card = Card(main)
        card.grid(row=2, column=0, sticky="nsew", pady=(10, 0))
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        self.web = None
        if HAS_WEB:
            try:
                self.web = HtmlFrame(card, messages_enabled=False)
                self.web.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
            except Exception as exc:
                log.warning("tkinterweb no disponible en el chat: %s", exc)
        self.view = ctk.CTkTextbox(card, wrap="word", fg_color="transparent", font=font(14), text_color=TEXT, border_spacing=14)
        if self.web is None:
            self.view.grid(row=0, column=0, sticky="nsew")

        state = ctk.CTkFrame(main, fg_color="transparent")
        state.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        state.grid_columnconfigure(1, weight=1)
        self.typing = ctk.CTkLabel(state, text="", anchor="w", font=font(12, "bold"), text_color=ACCENT)
        self.typing.grid(row=0, column=0)
        self.progress = ctk.CTkProgressBar(state, height=4, mode="indeterminate", progress_color=ACCENT, fg_color=BORDER)
        self.stats = ctk.CTkLabel(state, text="", anchor="e", font=font(12), text_color=MUTED)
        self.stats.grid(row=0, column=2, sticky="e")
        self.attach_row = ctk.CTkFrame(main, fg_color="transparent")

        box = ctk.CTkFrame(main, fg_color="transparent")
        box.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        box.grid_columnconfigure(0, weight=1)
        self.input = ctk.CTkTextbox(box, height=78, wrap="word", fg_color=SURFACE, text_color=TEXT, border_width=1,
                                    border_color=BORDER, corner_radius=10, font=font(14))
        self.input.grid(row=0, column=0, sticky="nsew")
        self.input.bind("<Return>", self._on_enter)
        self.input.bind("<Escape>", lambda e: self.cancel.set() if self.streaming else None)
        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.grid(row=0, column=1, padx=(10, 0), sticky="ns")
        self.attach_btn = button(btns, "", self._attach, kind="ghost", icon="folder", width=112, height=30)
        self.attach_btn.pack(pady=(0, 6))
        self.mic_btn = button(btns, "", self._toggle_record, kind="ghost", icon="audio", width=112, height=30)
        self.mic_btn.pack(pady=(0, 6))
        self.send_btn = button(btns, "", self._send, kind="primary", width=112, height=36)
        self.send_btn.pack()

        bottom = ctk.CTkFrame(main, fg_color="transparent")
        bottom.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        bottom.grid_columnconfigure(1, weight=1)
        self.log_btn = button(bottom, "", self._toggle_log, kind="ghost", height=28, width=90)
        self.log_btn.grid(row=0, column=0, sticky="w")
        right = ctk.CTkFrame(bottom, fg_color="transparent")
        right.grid(row=0, column=2, sticky="e")
        self.listen_btn = button(right, "", self._speak_last, kind="ghost", height=28, width=100)
        self.listen_btn.pack(side="left", padx=(0, 6))
        self.regen_btn = button(right, "", self._regenerate, kind="ghost", height=28, width=100)
        self.regen_btn.pack(side="left", padx=(0, 6))
        self.export_btn = button(right, "", self._export, kind="ghost", height=28, width=110)
        self.export_btn.pack(side="left")

        self.log_box = ctk.CTkTextbox(main, height=110, fg_color=SURFACE, corner_radius=8, text_color=TEXT, border_width=1,
                                      border_color=BORDER, font=ctk.CTkFont("Consolas", 11), state="disabled", wrap="word")
        self.on_theme()
        self._on_model(self.model_var.get())

    def _build_params(self, box):
        box.grid_columnconfigure(1, weight=1)
        self.temp_var = ctk.DoubleVar(value=self.prefs["temperature"])
        self.topp_var = ctk.DoubleVar(value=self.prefs["top_p"])
        self.tokens_var = ctk.StringVar(value=str(self.prefs["max_tokens"]))
        self.ctx_var = ctk.StringVar(value=str(self.prefs["num_ctx"]))
        self.lbl_temp = label(box, "", 12)
        self.lbl_temp.grid(row=0, column=0, padx=(14, 10), pady=(12, 2), sticky="w")
        slider(box, from_=0, to=2, variable=self.temp_var, command=lambda _v: self._upd_lbl()).grid(
            row=0, column=1, sticky="ew", pady=(12, 2))
        self.temp_lbl = label(box, "", 12, muted=True, width=40)
        self.temp_lbl.grid(row=0, column=2, padx=(8, 14), pady=(12, 2))
        self.lbl_topp = label(box, "", 12)
        self.lbl_topp.grid(row=1, column=0, padx=(14, 10), pady=2, sticky="w")
        slider(box, from_=0, to=1, variable=self.topp_var, command=lambda _v: self._upd_lbl()).grid(
            row=1, column=1, sticky="ew", pady=2)
        self.topp_lbl = label(box, "", 12, muted=True, width=40)
        self.topp_lbl.grid(row=1, column=2, padx=(8, 14), pady=2)
        nums = ctk.CTkFrame(box, fg_color="transparent")
        nums.grid(row=2, column=0, columnspan=3, sticky="w", padx=14, pady=(6, 2))
        self.lbl_tokens = label(nums, "", 12)
        self.lbl_tokens.pack(side="left", padx=(0, 8))
        ctk.CTkEntry(nums, textvariable=self.tokens_var, width=80, height=28, justify="center", fg_color=SUNKEN,
                     border_width=0, text_color=TEXT).pack(side="left", padx=(0, 18))
        self.lbl_ctx = label(nums, "", 12)
        self.lbl_ctx.pack(side="left", padx=(0, 8))
        ctk.CTkEntry(nums, textvariable=self.ctx_var, width=80, height=28, justify="center", fg_color=SUNKEN,
                     border_width=0, text_color=TEXT).pack(side="left")
        self.lbl_system = label(box, "", 12)
        self.lbl_system.grid(row=3, column=0, padx=(14, 10), pady=(8, 2), sticky="nw")
        self.system_box = ctk.CTkTextbox(box, height=58, wrap="word", fg_color=SUNKEN, text_color=TEXT, border_width=0,
                                         font=font(12))
        self.system_box.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(0, 14), pady=(8, 2))
        self.role_note = label(box, "", 11, muted=True, anchor="w", justify="left")
        self.role_note.grid(row=4, column=1, columnspan=2, sticky="w", pady=(0, 12))
        autowrap(self.role_note, box, pad=120)
        self.system_box.bind("<KeyRelease>", lambda _: self._sync_role())
        self._set_system(self.prefs["system_prompt"])
        self._upd_lbl()

    def _upd_lbl(self):
        self.temp_lbl.configure(text=f"{self.temp_var.get():.2f}")
        self.topp_lbl.configure(text=f"{self.topp_var.get():.2f}")

    def _set_system(self, text: str):
        self.system_box.delete("1.0", "end")
        self.system_box.insert("1.0", text)
        self._sync_role()

    def _sync_role(self):
        role = roles.role_for(self.system_box.get("1.0", "end"))
        self.role_var.set(roles.display(role))
        self.role_note.configure(text=roles.describe(role))

    def _on_role(self, role: str):
        role = roles.id_for_display(role)
        prompt = roles.prompt_for(role)
        if prompt is not None:
            self._set_system(prompt)
        else:
            self.role_note.configure(text=roles.describe(role))
            self.system_box.focus_set()

    def _toggle_params(self):
        self.params_open = not self.params_open
        if self.params_open:
            self.params_box.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        else:
            self.params_box.grid_forget()
        self.params_btn.configure(fg_color=SELECTED if self.params_open else "transparent")

    def _toggle_log(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_box.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        else:
            self.log_box.grid_forget()
        self.log_btn.configure(fg_color=SELECTED if self.log_open else "transparent")

    def _params(self) -> Params | None:
        try:
            mt, cx = int(self.tokens_var.get()), int(self.ctx_var.get())
            if not (16 <= mt <= 32768 and 512 <= cx <= 131072):
                raise ValueError
        except ValueError:
            messagebox.showerror(t("chat.bad_params_title"), t("chat.bad_params_body"))
            return None
        return Params(round(self.temp_var.get(), 2), round(self.topp_var.get(), 2), mt, cx)

    def _save_prefs(self, p: Params):
        self.prefs = update_prefs({"model": self.model_var.get(), "temperature": p.temperature, "top_p": p.top_p,
                                   "max_tokens": p.max_tokens, "num_ctx": p.num_ctx,
                                   "system_prompt": self.system_box.get("1.0", "end").strip()})

    def _on_model(self, model: str):
        installed = self.engine.installed()
        self.picker.refresh_note(missing=bool(installed) and model not in installed)
        self.attach_btn.configure(state="normal" if is_vision(model) else "disabled")
        if not is_vision(model) and self.attachments:
            self.attachments.clear()
            self._refresh_attachments()

    def _ensure_model(self, model: str) -> bool:
        if model in self.engine.installed():
            return True
        if not messagebox.askyesno(t("chat.download_title"), t("chat.download_body", model=model)):
            return False
        self._start_stream_ui(t("chat.downloading", model=model), animate=False)
        threading.Thread(target=self._pull_worker, args=(model,), daemon=True).start()
        return False

    def _pull_worker(self, model: str):
        try:
            self.engine.pull(model, lambda f, s: self.q.put(("pull", f, f"{model}: {s}")), self.cancel)
            self.q.put(("pull_done", model))
        except Cancelled:
            self.q.put(("pull_error", t("chat.pull_cancelled")))
        except Exception as exc:
            self.q.put(("pull_error", f"{type(exc).__name__}: {exc}"))

    # ------------------------------------------------------------------ imágenes adjuntas
    def _attach(self):
        paths = filedialog.askopenfilenames(title=t("chat.attach_title"),
                                            filetypes=[(t("chat.filetype_images"), "*.png *.jpg *.jpeg *.webp")])
        for p in paths:
            if p not in self.attachments:
                self.attachments.append(p)
        self._refresh_attachments()

    def _refresh_attachments(self):
        for w in self.attach_row.winfo_children():
            w.destroy()
        if not self.attachments:
            self.attach_row.grid_forget()
            return
        self.attach_row.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        for p in self.attachments:
            chip = Card(self.attach_row, corner_radius=8)
            chip.pack(side="left", padx=(0, 6))
            ctk.CTkLabel(chip, text=Path(p).name[:28], font=font(12), text_color=TEXT).pack(side="left", padx=(10, 2), pady=3)
            ctk.CTkButton(chip, text="", image=icons.icon("close", "muted", 12), width=24, height=24, fg_color="transparent",
                          hover_color=HOVER, command=lambda p=p: (self.attachments.remove(p), self._refresh_attachments())
                          ).pack(side="left", padx=(0, 4))

    # ------------------------------------------------------------------ conversación en pantalla
    def _show_conversation(self, conv_id: int | None):
        self.messages = self.store.messages(conv_id) if conv_id else []
        self.stats.configure(text="")
        self._render_all()

    def _empty_body(self) -> str:
        return ('<div style="text-align:center;margin-top:70px;color:#8a93a3;font-size:15px">'
                f'{escape(t("chat.empty_title"))}<br><span style="font-size:13px">{escape(t("chat.empty_hint"))}</span></div>')

    def _render_all(self):
        if self.web is None:
            self._render_text()
            return
        theme = self.theme_name
        self._token += 1
        token = self._token
        if not self.messages:
            self.web.load_html(render.skeleton(theme, FONT, self._empty_body()))
            return
        self.web.load_html(render.skeleton(theme, FONT, render.conversation_html(self.messages, theme, FONT, formulas=False)))
        self._scroll_end()

        def work():
            try:
                self.q.put(("html", token, render.conversation_html(self.messages, theme, FONT, formulas=True)))
            except Exception as exc:
                log.warning("No se pudieron dibujar las fórmulas del chat: %s", exc)
        threading.Thread(target=work, daemon=True).start()

    def _render_text(self):
        box = self.view._textbox
        box.configure(state="normal")
        box.delete("1.0", "end")
        for m in self.messages:
            box.insert("end", f"{render.ROLE_NAMES.get(m.role, m.role)}:\n{m.content}\n\n")
        box.configure(state="disabled")
        box.see("end")

    def _scroll_end(self):
        if self.web is not None:
            self.after(60, lambda: self.web.yview_moveto(1.0))

    def _set_msgs_html(self, html: str):
        try:
            self.web.document.getElementById("msgs").innerHTML = html
        except Exception:
            self.web.load_html(render.skeleton(self.theme_name, FONT, html))

    # ------------------------------------------------------------------ envío y generación
    def _on_enter(self, event):
        if event.state & 0x1:
            return None
        if not self.streaming:
            self._send()
        return "break"

    def _send(self):
        if self.streaming:
            self.cancel.set()
            return
        text = self.input.get("1.0", "end").strip()
        if not text:
            return
        if self.app.job_busy():
            return
        model = self.model_var.get()
        images = list(self.attachments)
        if images and not is_vision(model):
            model = VISION_MODEL
            self.model_var.set(model)
            self._on_model(model)
        params = self._params()
        if params is None:
            return
        if not self._ensure_model(model):
            return
        system = self.system_box.get("1.0", "end").strip()
        if self.conv_id is None:
            self.conv_id = self.store.create(model, system, title_from(text))
        else:
            self.store.update(self.conv_id, model=model, system_prompt=system)
        history = self.store.messages(self.conv_id)
        self.store.add(self.conv_id, "user", text, images)
        self.messages = self.store.messages(self.conv_id)
        self._save_prefs(params)
        self.input.delete("1.0", "end")
        self.attachments.clear()
        self._refresh_attachments()
        self._refresh_list()
        self._start_generation(model, system, history, text, images, params)

    def _regenerate(self):
        if self.streaming or self.conv_id is None or self.app.job_busy():
            return
        msgs = self.store.messages(self.conv_id)
        if not msgs or msgs[-1].role != "assistant":
            return
        self.store.drop_last(self.conv_id, "assistant")
        msgs = self.store.messages(self.conv_id)
        last_user = msgs[-1]
        params = self._params()
        if params is None:
            return
        self.messages = msgs
        model = self.model_var.get()
        if not self._ensure_model(model):
            return
        self._start_generation(model, self.system_box.get("1.0", "end").strip(), msgs[:-1], last_user.content,
                               last_user.images, params)

    def _start_generation(self, model, system, history, text, images, params: Params):
        if not self.app.begin_job("Chat"):
            return
        msgs = build_messages(system, history, text, images, is_vision(model))
        self._live_text = ""
        self._start_stream_ui(t("chat.status_writing"))
        if self.web is not None:
            theme = self.theme_name
            body = render.conversation_html(self.messages, theme, FONT, formulas=False)
            body += render.message_html("assistant", "…", theme, FONT, formulas=False, element_id="live")
            self.web.load_html(render.skeleton(theme, FONT, body))
            self._scroll_end()
        else:
            self._render_text()
        self._log(t("chat.log_request", model=model, temp=params.temperature, top_p=params.top_p, limit=params.max_tokens,
                    ctx=params.num_ctx), "run")
        self.cancel.clear()
        target = self._agent_worker if self.tools_var.get() else self._worker
        threading.Thread(target=target, args=(model, msgs, params), daemon=True).start()

    def _worker(self, model: str, msgs: list, params: Params):
        try:
            self._stream_reply(model, msgs, params)
        finally:
            self.app.end_job("Chat")

    def _stream_reply(self, model: str, msgs: list, params: Params):
        t0 = time.time()
        try:
            self.q.put(("status", t("chat.status_vram"), True))
            self.app.manager.use_llm(model)
            self.q.put(("status", t("chat.status_writing"), True))
            reply = self.engine.stream(model, msgs, params, self.cancel, on_text=lambda txt: self.q.put(("text", txt)))
            self.q.put(("done", reply, time.time() - t0))
        except Cancelled:
            self.q.put(("cancelled", self._live_text))
        except Exception as exc:
            log.exception("Error en el chat")
            self.q.put(("error", f"{type(exc).__name__}: {exc}"))

    def _agent_worker(self, model: str, msgs: list, params: Params):
        try:
            self._agent_reply(model, msgs, params)
        finally:
            self.app.end_job("Chat")

    def _agent_reply(self, model: str, msgs: list, params: Params):
        t0 = time.time()
        try:
            self.q.put(("status", t("chat.status_vram"), True))
            self.app.manager.use_llm(model)
            self.q.put(("status", t("chat.status_tools"), False))
            agent = Agent(self.cfg, self.policy, self._confirm_from_worker)
            text = agent.run(model, msgs, params.options(), self.cancel, lambda e: self.q.put(("status", e, False)))
            el = time.time() - t0
            self.q.put(("done", Reply(text, est_tokens(text), el), el))
        except Cancelled:
            self.q.put(("cancelled", ""))
        except Exception as exc:
            log.exception("Error del asistente con herramientas")
            msg = f"{type(exc).__name__}: {exc}"
            if "does not support tools" in str(exc):
                msg = t("chat.no_tools_model", model=model)
            self.q.put(("error", msg))

    def _confirm_from_worker(self, tool: str, summary: str, tainted: bool) -> bool:
        holder = ConfirmSlot()
        self.q.put(("confirm", tool, summary, tainted, holder))
        holder.ev.wait(timeout=confirm_dialog.TIMEOUT_MS / 1000 + 20)
        if holder.ok:
            self.q.put(("log", t("chat.log_allowed", summary=summary[:100]), "ok"))
        else:
            self.q.put(("log", t("chat.log_denied", summary=summary[:100]), "warn"))
        return holder.ok

    def _saved_roots(self) -> list:
        out = []
        for r in self.prefs.get("read_roots", []):
            try:
                out.append(validate_new_root(r))
            except (ToolDenied, OSError) as exc:
                log.info("Carpeta de lectura guardada descartada (%s): %s", r, exc)
        return out

    # ------------------------------------------------------------------ herramientas
    def _on_tools(self):
        if self.tools_var.get():
            if self.model_var.get() not in TOOL_MODELS:
                self.model_var.set(DEFAULT_MODEL)
                self._on_model(DEFAULT_MODEL)
            self.tools_bar.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 0))
            self._refresh_tools_label()
        else:
            self.tools_bar.grid_forget()

    def _refresh_tools_label(self):
        reads = [str(r) for r in self.policy.read_roots]
        text = t("chat.tools_note", workspace=str(WORKSPACE))
        if len(reads) > 1:
            text += "\n" + t("chat.tools_extra", paths="; ".join(reads[1:]))
        self.tools_lbl.configure(text=text)

    def _add_root(self):
        path = filedialog.askdirectory(title=t("chat.root_title"))
        if not path:
            return
        try:
            root = validate_new_root(path)
        except ToolDenied as exc:
            messagebox.showwarning(t("chat.root_denied"), str(exc))
            return
        if not messagebox.askyesno(t("chat.root_ask_title"), t("chat.root_ask", root=root)):
            return
        if root not in self.policy.read_roots:
            self.policy.read_roots.append(root)
            self.prefs = update_prefs({"read_roots": [str(r) for r in self.policy.read_roots[1:]]})
        self._refresh_tools_label()

    # ------------------------------------------------------------------ estado de la respuesta
    def _set_typing(self, text: str, animate: bool = False):
        self._typing_base = text
        self._animating = animate
        self._dots = 0
        self.typing.configure(text=text)

    def _start_stream_ui(self, text: str, animate: bool = True):
        self.streaming = True
        self.send_btn.configure(text=self._send_label())
        self._set_typing(text, animate)
        self.progress.grid(row=0, column=1, sticky="ew", padx=10)
        self.progress.start()

    def _end_stream_ui(self):
        self.streaming = False
        self.send_btn.configure(text=self._send_label())
        self._set_typing("")
        self.progress.stop()
        self.progress.grid_forget()

    def _animate(self):
        if self.streaming and self._animating:
            self._dots = (self._dots + 1) % 4
            self.typing.configure(text=self._typing_base + "." * self._dots)
        self.after(400, self._animate)

    def _poll(self):
        latest_text = None
        try:
            for _ in range(80):
                msg = self.q.get_nowait()
                if msg[0] == "text":
                    latest_text = msg[1]
                else:
                    if latest_text is not None:
                        self._on_text(latest_text)
                        latest_text = None
                    self._handle(msg)
        except queue.Empty:
            pass
        if latest_text is not None:
            self._on_text(latest_text)
        self.after(120, self._poll)

    def _on_text(self, text: str):
        self._live_text = text
        if self.web is not None:
            try:
                self.web.document.getElementById("live").innerHTML = render.body_html(text, self.theme_name, FONT, False)
                self.web.yview_moveto(1.0)
            except Exception:
                body = render.conversation_html(self.messages, self.theme_name, FONT, formulas=False)
                body += render.message_html("assistant", text, self.theme_name, FONT, formulas=False, element_id="live")
                self.web.load_html(render.skeleton(self.theme_name, FONT, body))
        else:
            box = self.view._textbox
            box.configure(state="normal")
            box.delete("1.0", "end")
            for m in self.messages:
                box.insert("end", f"{render.ROLE_NAMES.get(m.role, m.role)}:\n{m.content}\n\n")
            box.insert("end", f"{t('chat.role_assistant')}:\n{text}")
            box.configure(state="disabled")
            box.see("end")

    def _handle(self, msg):
        kind = msg[0]
        if kind == "status":
            self._set_typing(msg[1], msg[2])
        elif kind == "log":
            self._log(msg[1], msg[2])
        elif kind == "done":
            _, reply, wall = msg
            self._finish(reply.text)
            self.stats.configure(text=t("chat.stats", tokens=reply.tokens, speed=f"{reply.tokens_per_s:.1f}", secs=f"{wall:.1f}"))
            self._log(t("chat.log_done", tokens=reply.tokens, secs=f"{reply.seconds:.1f}", speed=f"{reply.tokens_per_s:.1f}",
                        prompt=reply.prompt_tokens, wall=f"{wall:.1f}"), "ok")
        elif kind == "confirm":
            _, tool, summary, tainted, holder = msg
            holder.ok = confirm_dialog.ask(self, tool, summary, tainted)
            holder.ev.set()
        elif kind == "cancelled":
            self._finish((msg[1] + "\n\n" + t("chat.interrupted_mark")) if msg[1].strip() else "")
            self._log(t("chat.log_interrupted"), "warn")
        elif kind == "error":
            self._end_stream_ui()
            self._log(msg[1], "err")
            self._render_all()
            messagebox.showerror(t("chat.error_title"), msg[1] + "\n\n" + t("chat.error_hint"))
        elif kind == "html":
            if msg[1] == self._token and self.web is not None and not self.streaming:
                self._set_msgs_html(msg[2])
        elif kind == "pull":
            self._set_typing(msg[2][:60])
            if msg[1] is not None:
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self.progress.set(msg[1])
        elif kind == "pull_done":
            self.progress.configure(mode="indeterminate")
            self._end_stream_ui()
            self._on_model(msg[1])
            self._log(t("chat.log_model_done", model=msg[1]), "ok")
            messagebox.showinfo(t("chat.model_done_title"), t("chat.model_done_body", model=msg[1]))
        elif kind == "pull_error":
            self.progress.configure(mode="indeterminate")
            self._end_stream_ui()
            self._log(msg[1], "err")
            messagebox.showerror(t("chat.pull_fail_title"), msg[1])
        elif kind == "dictated":
            self._on_dictation_done(msg[1])
        elif kind == "dictation_error":
            messagebox.showerror(t("chat.dictation_error_title"), msg[1])
            self._on_dictation_done("")

    def _finish(self, text: str):
        self._end_stream_ui()
        if text.strip() and self.conv_id is not None:
            self.store.add(self.conv_id, "assistant", text)
        self.messages = self.store.messages(self.conv_id) if self.conv_id else []
        self._refresh_list()
        self._render_all()

    def _export(self):
        if self.conv_id is None:
            messagebox.showinfo(t("chat.export_nothing_title"), t("chat.export_nothing"))
            return
        conv = self.store.get(self.conv_id)
        path = filedialog.asksaveasfilename(title=t("chat.export_title"), initialfile=safe_name(conv.title) + ".md",
                                            defaultextension=".md", filetypes=[("Markdown", "*.md")])
        if path:
            Path(path).write_text(self.store.export_markdown(self.conv_id), encoding="utf-8")
            self._log(t("chat.log_exported", path=path), "ok")

    def _log(self, text: str, level: str | None = None):
        box = self._textbox_log()
        box.configure(state="normal")
        box.insert("end", f"{time.strftime('%H:%M:%S')}  ", "time")
        box.insert("end", text + "\n", level or ())
        box.see("end")
        box.configure(state="disabled")

    # ------------------------------------------------------------------ dictado por voz y lectura en voz alta
    def _get_transcriber(self):
        if self._transcriber is None:
            from ..audio.transcriber import AudioTranscriber, default_device
            from ..core.paths import BASE_DIR
            self._transcriber = AudioTranscriber(model_size=str(BASE_DIR / "models" / "faster-whisper-small"),
                                                 device=default_device())
        return self._transcriber

    def _set_recording_ui(self, recording: bool):
        if recording:
            self.mic_btn.configure(text=t("chat.stop_record"), fg_color=ERR, hover_color=ERR, text_color="#ffffff")
        else:
            self.mic_btn.configure(text=t("chat.record"), fg_color="transparent", hover_color=HOVER, text_color=TEXT)

    def _toggle_record(self):
        if self._is_recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self):
        self._audio_frames = []
        try:
            import sounddevice as sd
            # 16 kHz y un canal (mono): lo que espera Whisper
            self._stream = sd.InputStream(samplerate=16000, channels=1, callback=self._audio_callback)
            self._stream.start()
        except Exception as exc:
            self._stream = None
            messagebox.showerror(t("chat.mic_error_title"), t("chat.mic_error_body", error=exc))
            return
        self._is_recording = True
        self._set_recording_ui(True)

    def _audio_callback(self, indata, _frames, _time, status):
        if status:
            log.warning("Estado del audio: %s", status)
        self._audio_frames.append(indata.copy())

    def _stop_recording(self):
        self._is_recording = False
        stream, self._stream = self._stream, None
        if stream is not None:
            with contextlib.suppress(Exception):
                stream.stop()
                stream.close()
        frames, self._audio_frames = self._audio_frames, []
        self._set_recording_ui(False)
        if not frames:
            return
        self._transcribing = True
        self.mic_btn.configure(state="disabled")
        self.send_btn.configure(text=self._send_label(), state="disabled")
        # el audio se guarda en la carpeta temporal y se borra en cuanto termina la transcripción
        path = os.path.join(tempfile.gettempdir(), f"dictado_{int(time.time())}.wav")
        try:
            import numpy as np
            data = (np.concatenate(frames, axis=0) * 32767).astype(np.int16)
            with wave.open(path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(data.tobytes())
        except Exception as exc:
            messagebox.showerror(t("chat.dictation_error_title"), t("chat.audio_save_error", error=exc))
            self._on_dictation_done("")
            return

        def work():
            try:
                result = self._get_transcriber().transcribe(path)
                self.q.put(("dictated", result.text))
            except Exception as exc:
                log.exception("Error de dictado")
                self.q.put(("dictation_error", str(exc)))
            finally:
                with contextlib.suppress(OSError):
                    os.remove(path)
        threading.Thread(target=work, daemon=True).start()

    def _on_dictation_done(self, text: str):
        self._transcribing = False
        self.send_btn.configure(text=self._send_label(), state="normal")
        self.mic_btn.configure(state="normal")
        if text.strip():
            current = self.input.get("1.0", "end-1c")
            self.input.delete("1.0", "end")
            self.input.insert("1.0", current + " " + text + " ")
            self.input.focus_set()

    def _speak_last(self):
        if self._is_speaking:
            return
        last_msg = None
        for m in reversed(self.messages):
            if m.role == "assistant":
                last_msg = m.content
                break
        if not last_msg:
            messagebox.showinfo(t("chat.nothing_to_read_title"), t("chat.nothing_to_read"))
            return
        clean = re.sub(r"```.*?```", " " + t("chat.code_omitted") + " ", last_msg, flags=re.DOTALL)
        clean = re.sub(r"[*_#`]", "", clean).strip()

        def speak():
            self._is_speaking = True
            try:
                import pyttsx3
                engine = pyttsx3.init()
                engine.say(clean)
                engine.runAndWait()
            except Exception:
                log.exception("Error al leer en voz alta")
            finally:
                self._is_speaking = False
        threading.Thread(target=speak, daemon=True).start()
