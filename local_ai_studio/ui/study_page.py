"""Página «Estudiar»: tarjetas, preguntas de práctica y ejercicios paso a paso, con cada igualdad verificada y el código
ejecutable en el sandbox (solo con tu permiso). Los textos salen de t()."""
from __future__ import annotations

import contextlib
import logging
import queue
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ..agent.sandbox import run_python
from ..chat.engine import CHAT_MODELS, ChatEngine, Params
from ..chat.store import load_prefs, update_prefs
from ..core import i18n
from ..core.errors import Cancelled
from ..core.i18n import t
from ..rag.index import DocIndex
from ..study import check, tasks
from . import confirm_dialog
from .htmlview import MdView
from .model_picker import ModelPicker
from .theme import ACCENT, BORDER, HOVER, RADIUS, SUNKEN, TEXT, font, label, option_menu
from .widgets import Card, PageHeader, button, section_label

log = logging.getLogger(__name__)


class StudyPage(ctk.CTkFrame):
    title = "Estudiar"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.cfg = app.cfg
        self.engine = ChatEngine(self.cfg)
        self.index = DocIndex(self.cfg)
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.working = False
        self.cards: list[dict] = []
        self.blocks: list[tuple[str, str]] = []
        self._docs: dict[str, int] = {}
        self._stats_text = ""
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
        self.after(120, self._poll)

    # ------------------------------------------------------------------ protocolo de página
    def busy(self) -> bool:
        return self.working

    def shutdown(self):
        self.cancel.set()
        with contextlib.suppress(Exception):        # cerrar al salir: si la base ya estaba cerrada no importa
            self.index.close()

    def on_theme(self):
        self.view.on_theme()

    def on_show(self):
        self._refresh_docs()

    def on_language(self):
        self._apply_texts()
        self._refresh_docs()
        self.picker.relabel()
        self.view.on_language()
        if self.blocks:
            self._show_code_panel()

    def shortcut(self, name: str):
        if name == "run":
            self._go()

    # ------------------------------------------------------------------ textos
    @staticmethod
    def _task_label(orig: str) -> str:
        key = f"study.task.{tasks.TASKS[orig]}"
        return t(key) if key in i18n._CATALOGS["es"] else orig

    def _task_id(self) -> str:
        shown = self.task_var.get()
        return next((k for k in tasks.TASKS if self._task_label(k) == shown), next(iter(tasks.TASKS)))

    def _apply_texts(self):
        self.header.set_texts(t("study.title"), t("study.subtitle"))
        self.lbl_source.configure(text=t("study.section_source").upper())
        self.lbl_task.configure(text=t("study.section_task").upper())
        self.lbl_model.configure(text=t("study.section_model").upper())
        self.lbl_pages.configure(text=t("study.pages"))
        self.lbl_support.configure(text=t("study.support"))
        self.ex_lbl.configure(text=t("study.exercise"))
        current = self._task_id()
        self.task_menu.configure(values=[self._task_label(k) for k in tasks.TASKS])
        self.task_var.set(self._task_label(current))
        self.go_btn.configure(text=t("study.stop") if self.working else t("study.generate"))
        self.csv_btn.configure(text=t("study.export_cards"))

    # ------------------------------------------------------------------ construcción
    def _build_left(self, body):
        wrap = ctk.CTkFrame(body, fg_color="transparent", width=330)
        wrap.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        wrap.grid_propagate(False)
        wrap.grid_columnconfigure(0, weight=1)
        wrap.grid_rowconfigure(0, weight=1)
        left = ctk.CTkScrollableFrame(wrap, fg_color=ctk.ThemeManager.theme["CTkFrame"]["fg_color"], corner_radius=RADIUS,
                                      border_width=1, border_color=BORDER, scrollbar_button_color=BORDER,
                                      scrollbar_button_hover_color=HOVER)
        left.configure(fg_color=("#ffffff", "#161a21"))
        left.grid(row=0, column=0, sticky="nsew")
        footer = ctk.CTkFrame(wrap, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        footer.grid_columnconfigure(0, weight=1)

        self.lbl_source = section_label(left)
        self.lbl_source.pack(anchor="w", padx=8, pady=(6, 8))
        self.doc_var = ctk.StringVar(value=t("study.paste"))
        self.doc_menu = option_menu(left, [t("study.paste")], self.doc_var, self._on_doc)
        self.doc_menu.pack(fill="x", padx=6)
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=6, pady=(10, 0))
        self.lbl_pages = label(row, "", 12)
        self.lbl_pages.pack(side="left")
        self.p1, self.p2 = ctk.StringVar(value="1"), ctk.StringVar(value="3")
        for var in (self.p1, self.p2):
            ctk.CTkEntry(row, textvariable=var, width=56, height=30, justify="center", fg_color=SUNKEN, border_width=0,
                         text_color=TEXT).pack(side="left", padx=(8, 0))
        self.lbl_support = label(left, "", 12, muted=True, anchor="w", justify="left", wraplength=270)
        self.lbl_support.pack(anchor="w", padx=8, pady=(14, 4))
        self.source = ctk.CTkTextbox(left, height=120, wrap="word", fg_color=SUNKEN, text_color=TEXT, border_width=0, font=font(12))
        self.source.pack(fill="x", padx=6)

        self.lbl_task = section_label(left)
        self.lbl_task.pack(anchor="w", padx=8, pady=(18, 8))
        self.task_var = ctk.StringVar(value=self._task_label(next(iter(tasks.TASKS))))
        self.task_menu = option_menu(left, [self._task_label(k) for k in tasks.TASKS], self.task_var, self._on_task)
        self.task_menu.pack(fill="x", padx=6)
        self.ex_lbl = label(left, "", 12, muted=True)
        self.exercise = ctk.CTkTextbox(left, height=96, wrap="word", fg_color=SUNKEN, text_color=TEXT, border_width=0, font=font(12))

        self.lbl_model = section_label(left)
        self.lbl_model.pack(anchor="w", padx=8, pady=(18, 8))
        self.picker = ModelPicker(left, [m for m in CHAT_MODELS if "vl" not in m], load_prefs()["study_model"],
                                  lambda m: update_prefs({"study_model": m}), width=262, wrap=262)
        self.picker.pack(fill="x", padx=6, pady=(0, 6))
        self.model_var = self.picker.var

        self.go_btn = button(footer, "", self._go, kind="primary", height=44)
        self.go_btn.grid(row=0, column=0, sticky="ew")
        self.prog = ctk.CTkProgressBar(footer, height=5, progress_color=ACCENT, fg_color=BORDER, mode="indeterminate")
        self.status = label(footer, "", 12, muted=True, anchor="w", justify="left", wraplength=300)
        self.status.grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.csv_btn = button(footer, "", self._export_csv, kind="ghost", icon="download", height=32)
        self._on_task(self.task_var.get())

    def _build_main(self, body):
        main = ctk.CTkFrame(body, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)
        self.stats = label(main, "", 12, muted=True, anchor="w", justify="left", wraplength=500)
        self.stats.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.view = MdView(main, self.app, placeholder_key="study.placeholder")
        self.view.grid(row=1, column=0, sticky="nsew")
        self.code_box = Card(main, corner_radius=10)
        self.code_out = ctk.CTkTextbox(self.code_box, height=90, wrap="word", fg_color="transparent", text_color=TEXT,
                                       font=ctk.CTkFont("Consolas", 11), state="disabled")

    def _on_task(self, _value):
        solve = tasks.TASKS[self._task_id()] == "solve"
        if solve:
            self.ex_lbl.pack(after=self.task_menu, anchor="w", padx=8, pady=(12, 2))
            self.exercise.pack(after=self.ex_lbl, fill="x", padx=6)
        else:
            self.ex_lbl.pack_forget()
            self.exercise.pack_forget()

    def _refresh_docs(self):
        self._docs = {r["name"]: r["id"] for r in self.index.docs()}
        keep = self.doc_var.get()
        self.doc_menu.configure(values=[t("study.paste"), *self._docs])
        if keep not in self._docs:
            self.doc_var.set(t("study.paste"))

    def _on_doc(self, value):
        if value in self._docs:
            r = next(x for x in self.index.docs() if x["id"] == self._docs[value])
            self.p1.set("1")
            self.p2.set(str(min(r["pages"], 3)))

    # ------------------------------------------------------------------ generar
    def _go(self):
        if self.working:
            self.cancel.set()
            return
        key = tasks.TASKS[self._task_id()]
        name = self.doc_var.get()
        if name in self._docs:
            try:
                a, b = int(self.p1.get()), int(self.p2.get())
            except ValueError:
                messagebox.showerror(t("study.pages_title"), t("study.pages_numbers"))
                return
            if not 1 <= a <= b <= a + 14:
                messagebox.showerror(t("study.pages_title"), t("study.pages_range"))
                return
            source = self.index.page_text(self._docs[name], a, b)
        else:
            source = self.source.get("1.0", "end").strip()
        if len(source) < 40:
            messagebox.showinfo(t("study.need_source_title"), t("study.need_source"))
            return
        exercise = self.exercise.get("1.0", "end").strip() if key == "solve" else ""
        if key == "solve" and not exercise:
            messagebox.showinfo(t("study.need_exercise_title"), t("study.need_exercise"))
            return
        if not self.app.begin_job("Estudiar"):
            return
        self.working = True
        self.cancel.clear()
        self.go_btn.configure(text=t("study.stop"))
        self.csv_btn.grid_forget()
        self.code_box.grid_forget()
        self.prog.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        self.prog.start()
        self.status.configure(text=t("study.thinking"))
        threading.Thread(target=self._worker, args=(key, source, exercise, self.model_var.get()), daemon=True).start()

    def _worker(self, key: str, source: str, exercise: str, model: str):
        try:
            self._generate(key, source, exercise, model)
        finally:
            self.app.end_job("Estudiar")

    def _generate(self, key: str, source: str, exercise: str, model: str):
        try:
            self.app.manager.use_llm(model)
            reply = self.engine.stream(model, tasks.messages(key, source, exercise), Params(0.3, 0.9, 1200, 8192), self.cancel)
            self.q.put(("done", key, reply.text))
        except Cancelled:
            self.q.put(("error", t("study.cancelled")))
        except Exception as exc:
            log.exception("Modo estudiar")
            self.q.put(("error", f"{type(exc).__name__}: {exc}"))

    def _poll(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] in ("done", "error"):
                    self.working = False
                    self.go_btn.configure(text=t("study.generate"))
                    self.prog.stop()
                    self.prog.grid_forget()
                    self.status.configure(text="")
                if msg[0] == "done":
                    self._show_result(msg[1], msg[2])
                elif msg[0] == "error":
                    self.view.show(f"**{msg[1]}**")
                elif msg[0] == "code_out":
                    self._set_code_out(msg[1])
        except queue.Empty:
            pass
        self.after(150, self._poll)

    def _show_result(self, key: str, text: str):
        self.cards = []
        self.blocks = []
        if key == "flashcards":
            self.cards = tasks.parse_flashcards(text)
            if self.cards:
                self.view.show(tasks.cards_markdown(self.cards))
                self.stats.configure(text=t("study.cards_n", n=len(self.cards)))
                self.csv_btn.grid(row=3, column=0, sticky="ew", pady=(8, 0))
                return
            self.stats.configure(text=t("study.cards_invalid"))
            self.view.show(text)
            return
        annotated, st = check.annotate(text)
        self.stats.configure(text=st.summary())
        self.view.show(annotated)
        self.blocks = list(check.code_blocks(text))
        self._show_code_panel()

    # ------------------------------------------------------------------ código
    def _show_code_panel(self):
        for w in self.code_box.winfo_children():
            w.destroy()
        py = [(i, c) for i, (lang, c) in enumerate(self.blocks) if lang in ("python", "py", "")]
        if not py:
            self.code_box.grid_forget()
            return
        self.code_box.grid(row=2, column=0, sticky="ew", pady=(10, 0))
        top = ctk.CTkFrame(self.code_box, fg_color="transparent")
        top.pack(fill="x", padx=12, pady=(10, 0))
        label(top, t("study.code_title"), 12, "bold").pack(side="left")
        for n, (_, code) in enumerate(py, 1):
            button(top, t("study.code_run", n=n), lambda c=code: self._run_code(c), kind="ghost", height=28).pack(side="left", padx=6)
        label(self.code_box, t("study.code_note"), 11, muted=True, anchor="w", justify="left", wraplength=520).pack(
            anchor="w", padx=12, pady=(4, 0))
        self.code_out = ctk.CTkTextbox(self.code_box, height=90, wrap="word", fg_color="transparent", text_color=TEXT,
                                       font=ctk.CTkFont("Consolas", 11), state="disabled")
        self.code_out.pack(fill="x", padx=12, pady=(4, 10))

    def _run_code(self, code: str):
        if not confirm_dialog.ask(self, "ejecutar_python", code, False):
            self._set_code_out(t("study.code_denied"))
            return
        self._set_code_out(t("study.code_running"))
        threading.Thread(target=lambda: self.q.put(("code_out", self._fmt(run_python(code)))), daemon=True).start()

    @staticmethod
    def _fmt(r) -> str:
        parts = []
        if r.timed_out:
            parts.append(t("study.code_timeout"))
        if r.stdout:
            parts.append(r.stdout.rstrip())
        if r.stderr:
            parts.append(t("study.code_error") + "\n" + r.stderr.rstrip())
        return "\n".join(parts) or t("study.code_none")

    def _set_code_out(self, text: str):
        box = self.code_out._textbox
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("end", text)
        box.configure(state="disabled")

    def _export_csv(self):
        if not self.cards:
            return
        path = filedialog.asksaveasfilename(
            title=t("study.export_title"), defaultextension=".txt", initialfile="tarjetas.txt",
            filetypes=[(t("study.ft_anki"), "*.txt"), (t("study.ft_csv"), "*.csv"), ("Markdown", "*.md")])
        if path:
            ext = Path(path).suffix.lower()
            text = (tasks.cards_csv(self.cards, header=True) if ext == ".csv"
                    else tasks.cards_markdown(self.cards) + "\n" if ext == ".md" else tasks.cards_anki(self.cards))
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
            self.status.configure(text=t("study.saved_in", path=path))
