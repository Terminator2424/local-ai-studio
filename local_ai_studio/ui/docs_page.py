"""Página «Documentos»: pregunta a tus PDFs. Respuestas con citas de página y comprobación de cifras (todo en local)."""
from __future__ import annotations

import contextlib
import logging
import queue
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

from ..chat.engine import CHAT_MODELS, ChatEngine, Params
from ..chat.store import load_prefs, update_prefs
from ..core.errors import Cancelled
from ..core.i18n import t
from ..rag import ask
from ..rag.index import EMBED_MODEL, DocIndex
from . import icons
from .htmlview import MdView
from .model_picker import ModelPicker
from .theme import ACCENT, BORDER, HOVER, MUTED, OK, SUNKEN, TEXT, WARN, font, label
from .widgets import Card, PageHeader, button, section_label

log = logging.getLogger(__name__)


class DocsPage(ctk.CTkFrame):
    title = "Documentos"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.cfg = app.cfg
        self.engine = ChatEngine(self.cfg)
        self.index = DocIndex(self.cfg)
        self.q: queue.Queue = queue.Queue()
        self.cancel = threading.Event()
        self.working = False
        self.mode: str | None = None            # "index" | "ask" mientras hay trabajo en curso
        self.selected: dict[int, ctk.BooleanVar] = {}      # documentos marcados para preguntar (por id)
        self._emb: bool | None = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = PageHeader(self)
        self.header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=0, minsize=310)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)
        self._build_left(body)
        self._build_main(body)
        self._apply_texts()
        self._refresh()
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
        self._refresh()

    def on_language(self):
        self._apply_texts()
        self._refresh()
        self.picker.relabel()
        self.view.on_language()

    def shortcut(self, name: str):
        if name == "run":
            if not self.working:
                self._ask()
        elif name == "open":
            self._add_files()

    def _apply_texts(self):
        self.header.set_texts(t("docs.title"), t("docs.subtitle"))
        self.lbl_indexed.configure(text=t("docs.indexed").upper())
        self.index_btn.configure(text=t("docs.index_btn"))
        self.folder_btn.configure(text=t("docs.folder_btn"))
        self.ask_btn.configure(text=t("docs.stop") if self.mode == "ask" else t("docs.ask"))
        if self._emb is not None:
            self._show_embeddings(self._emb)

    # ------------------------------------------------------------------ construcción
    def _build_left(self, body):
        left = Card(body, width=310)
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(3, weight=1)
        self.lbl_indexed = section_label(left)
        self.lbl_indexed.grid(row=0, column=0, sticky="w", padx=16, pady=(16, 8))
        row = ctk.CTkFrame(left, fg_color="transparent")
        row.grid(row=1, column=0, sticky="ew", padx=16)
        row.grid_columnconfigure((0, 1), weight=1)
        self.index_btn = button(row, "", self._add_files, kind="primary", icon="pdf")
        self.index_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.folder_btn = button(row, "", self._add_folder, kind="soft", icon="folder")
        self.folder_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))
        info = ctk.CTkFrame(left, fg_color="transparent")
        info.grid(row=2, column=0, sticky="ew", padx=16, pady=(8, 4))
        self.emb_lbl = label(info, "", 11, muted=True, wraplength=262, justify="left")
        self.emb_lbl.pack(anchor="w")
        self.scope_lbl = label(info, "", 11, muted=True, wraplength=262, justify="left")
        self.scope_lbl.pack(anchor="w")
        self.listbox = ctk.CTkScrollableFrame(left, fg_color="transparent", scrollbar_button_color=BORDER, width=250)
        self.listbox.grid(row=3, column=0, sticky="nsew", padx=(10, 6))
        self.prog = ctk.CTkProgressBar(left, height=5, progress_color=ACCENT, fg_color=BORDER)
        self.prog.set(0)
        self.prog.grid(row=4, column=0, sticky="ew", padx=16, pady=(8, 0))
        self.status = label(left, "", 11, muted=True, wraplength=262, justify="left")
        self.status.grid(row=5, column=0, sticky="w", padx=16, pady=(4, 14))

    def _build_main(self, body):
        main = ctk.CTkFrame(body, fg_color="transparent")
        main.grid(row=0, column=1, sticky="nsew")
        main.grid_columnconfigure(0, weight=1)
        main.grid_rowconfigure(1, weight=1)
        top = ctk.CTkFrame(main, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        top.grid_columnconfigure(0, weight=1)
        self.question = ctk.CTkTextbox(top, height=78, wrap="word", fg_color=("#ffffff", "#161a21"), text_color=TEXT,
                                       border_width=1, border_color=BORDER, corner_radius=10, font=font(14))
        self.question.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.question.bind("<Return>", self._on_enter)
        self.picker = ModelPicker(top, [m for m in CHAT_MODELS if "vl" not in m], load_prefs()["docs_model"],
                                  lambda m: update_prefs({"docs_model": m}), width=250, wrap=250)
        self.picker.grid(row=0, column=1, padx=(10, 0), sticky="ne")
        self.model_var = self.picker.var
        self.ask_btn = button(top, "", self._ask, kind="primary", height=36, width=250)
        self.ask_btn.grid(row=1, column=1, padx=(10, 0), pady=(6, 0), sticky="se")
        self.view = MdView(main, self.app, placeholder_key="docs.placeholder")
        self.view.grid(row=1, column=0, sticky="nsew")

    def _on_enter(self, event):
        if event.state & 0x1:
            return None
        if not self.working:        # una tecla nunca cancela: solo el botón «Detener»
            self._ask()
        return "break"

    # ------------------------------------------------------------------ indexar
    def _refresh(self):
        for w in self.listbox.winfo_children():
            w.destroy()
        rows = self.index.docs()
        self.selected = {i: v for i, v in self.selected.items() if i in {r["id"] for r in rows}}
        if not rows:
            label(self.listbox, t("docs.empty_list"), 12, muted=True, anchor="w", justify="left", wraplength=230).pack(
                fill="x", padx=6, pady=6)
        for r in rows:
            f = ctk.CTkFrame(self.listbox, fg_color=SUNKEN, corner_radius=8)
            f.pack(fill="x", pady=2)
            name = r["name"] if len(r["name"]) < 22 else r["name"][:21] + "…"
            var = self.selected.setdefault(r["id"], ctk.BooleanVar(value=True))
            ctk.CTkCheckBox(f, text=name, variable=var, command=self._update_scope, checkbox_width=18, checkbox_height=18,
                            fg_color=ACCENT, hover_color=ACCENT, border_color=BORDER, text_color=TEXT,
                            font=font(12, "bold")).pack(anchor="w", padx=10, pady=(6, 0))
            warn = t("docs.no_text", n=r["empty_pages"]) if r["empty_pages"] else ""
            label(f, t("docs.pages_chunks", pages=r["pages"], chunks=r["chunks"]) + warn, 11, muted=True).pack(
                anchor="w", padx=36, pady=(0, 6))
            ctk.CTkButton(f, text="", image=icons.icon("close", "muted", 12), width=24, height=24, corner_radius=6,
                          fg_color="transparent", hover_color=HOVER, command=lambda i=r["id"]: self._remove(i)).place(
                relx=1.0, x=-6, y=4, anchor="ne")
        self._update_scope()
        self.emb_lbl.configure(text=t("docs.emb_checking"), text_color=MUTED)
        threading.Thread(target=self._check_embeddings, daemon=True).start()     # Ollama puede tardar: no bloquea la ventana

    def _selected_ids(self) -> list[int]:
        return [i for i, v in self.selected.items() if v.get()]

    def _update_scope(self):
        total, chosen = len(self.selected), len(self._selected_ids())
        if not total:
            text = ""
        elif chosen == total:
            text = t("docs.scope_all")
        else:
            text = t("docs.scope_n", chosen=chosen, total=total)
        self.scope_lbl.configure(text=text)

    def _check_embeddings(self):
        names = self.engine.installed()
        self.q.put(("emb", EMBED_MODEL in names or f"{EMBED_MODEL}:latest" in names))

    def _show_embeddings(self, have: bool):
        self._emb = have
        self.emb_lbl.configure(text=t("docs.emb_on" if have else "docs.emb_off", model=EMBED_MODEL),
                               text_color=OK if have else WARN)

    def _remove(self, doc_id: int):
        if self.working:
            return
        if messagebox.askyesno(t("docs.remove_title"), t("docs.remove_body")):
            self.index.remove(doc_id)
            self._refresh()

    def _add_files(self):
        paths = filedialog.askopenfilenames(title=t("docs.pick_title"), filetypes=[("PDF", "*.pdf")])
        if paths:
            self._start_index([Path(p) for p in paths])

    def _add_folder(self):
        d = filedialog.askdirectory(title=t("docs.folder_title"))
        if d:
            pdfs = sorted(Path(d).rglob("*.pdf"))[:200]
            if not pdfs:
                messagebox.showinfo(t("docs.no_pdfs_title"), t("docs.no_pdfs_body"))
                return
            self._start_index(pdfs)

    def _start_index(self, paths: list[Path]):
        if self.working or not self.app.begin_job("Indexar documentos"):
            return
        self.working = True
        self.mode = "index"
        self.cancel.clear()
        self.status.configure(text=t("docs.indexing"))
        threading.Thread(target=self._index_worker, args=(paths,), daemon=True).start()

    def _index_worker(self, paths: list[Path]):
        try:
            self._index_all(paths)
        finally:
            self.app.end_job("Indexar documentos")

    def _index_all(self, paths: list[Path]):
        done = skipped = failed = 0
        try:
            try:
                self.app.manager.use_llm(EMBED_MODEL)
            except Exception as exc:
                log.warning("No se pudo preparar la VRAM: %s", exc)
            for n, p in enumerate(paths, 1):
                try:
                    def report(f, s, n=n, p=p):
                        self.q.put(("prog", (n - 1 + f) / len(paths), f"[{n}/{len(paths)}] {p.name}: {s}"))
                    r = self.index.add_pdf(p, report, self.cancel)
                    skipped += r.already
                    done += not r.already
                except Cancelled:
                    raise
                except Exception as exc:
                    failed += 1
                    self.q.put(("log", f"{p.name}: {exc}"))
            self.q.put(("index_done", t("docs.index_summary", done=done, skipped=skipped, failed=failed)))
        except Cancelled:
            self.q.put(("index_done", t("study.cancelled")))

    # ------------------------------------------------------------------ preguntar
    def _ask(self):
        if self.working:
            if self.mode == "ask":
                self.cancel.set()
            else:
                self.status.configure(text=t("docs.wait_index"))
            return
        q = self.question.get("1.0", "end").strip()
        if not q:
            return
        if not self.index.docs():
            messagebox.showinfo(t("docs.no_docs_title"), t("docs.no_docs_body"))
            return
        ids = self._selected_ids()
        if not ids:
            messagebox.showinfo(t("docs.none_marked_title"), t("docs.none_marked_body"))
            return
        scope = None if len(ids) == len(self.selected) else ids          # None = todos
        if not self.app.begin_job("Preguntar a documentos"):
            return
        self.working = True
        self.mode = "ask"
        self.cancel.clear()
        self.ask_btn.configure(text=t("docs.stop"))
        self.status.configure(text=t("docs.searching"))
        self.prog.configure(mode="indeterminate")
        self.prog.start()
        threading.Thread(target=self._ask_worker, args=(q, self.model_var.get(), scope), daemon=True).start()

    def _ask_worker(self, question: str, model: str, doc_ids: list[int] | None = None):
        try:
            self._answer(question, model, doc_ids)
        finally:
            self.app.end_job("Preguntar a documentos")

    def _answer(self, question: str, model: str, doc_ids: list[int] | None):
        try:
            self.app.manager.use_llm(model)
            hits = self.index.search(question, k=6, doc_ids=doc_ids)
            if not hits:
                self.q.put(("answer", f"{ask.NOT_FOUND}\n\n{t('docs.no_hits')}"))
                return
            self.q.put(("status", t("docs.thinking", model=model, n=len(hits))))
            reply = self.engine.stream(model, ask.build_messages(question, hits), Params(0.2, 0.9, 700, 8192), self.cancel)
            checked = ask.check_answer(reply.text, hits)
            src = ask.sources_markdown(hits, checked.cited)
            quotes = "\n".join(f"> **[{i}] p. {h.page}:** {ask.excerpt(h.text, checked.text)}" for i, h in enumerate(hits, 1)
                               if i in checked.cited)
            self.q.put(("answer", f"{checked.text}\n\n{src}\n\n{quotes}"))
        except Cancelled:
            self.q.put(("answer", t("docs.cancelled")))
        except Exception as exc:
            log.exception("Pregunta a documentos")
            self.q.put(("answer", t("docs.error", error=f"{type(exc).__name__}: {exc}")))

    # ------------------------------------------------------------------ cola
    def _poll(self):
        try:
            for _ in range(40):
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "prog":
                    self.prog.configure(mode="determinate")
                    self.prog.set(msg[1])
                    self.status.configure(text=msg[2][:90])
                elif kind == "status":
                    self.status.configure(text=msg[1])
                elif kind == "log":
                    self.status.configure(text=msg[1][:120])
                elif kind == "emb":
                    self._show_embeddings(msg[1])
                elif kind == "index_done":
                    self.working = False
                    self.mode = None
                    self.prog.set(1)
                    self.status.configure(text=msg[1])
                    self._refresh()
                elif kind == "answer":
                    self.working = False
                    self.mode = None
                    self.prog.stop()
                    self.prog.configure(mode="determinate")
                    self.prog.set(0)
                    self.ask_btn.configure(text=t("docs.ask"))
                    self.status.configure(text="")
                    self.view.show(msg[1])
        except queue.Empty:
            pass
        self.after(120, self._poll)
