"""Asistente de primer arranque: qué falta para que la aplicación funcione y cómo arreglarlo.

Lo usan la ventana (aviso al abrir y tarjeta «Primeros pasos» en Ajustes) y `python -m local_ai_studio --doctor`. No instala nada:
solo comprueba y dice el comando exacto.
"""
from __future__ import annotations

import importlib.util
from dataclasses import dataclass

from .chat.engine import CHAT_MODELS, DEFAULT_MODEL, is_vision
from .core.i18n import t
from .core.ollama_client import get_client

VISION_MODEL = "qwen2.5vl:7b"
EMBED_MODEL = "nomic-embed-text"


@dataclass(frozen=True)
class Step:
    title: str
    ok: bool
    detail: str          # qué se encontró
    fix: str = ""        # qué hacer si no está bien
    essential: bool = False
    keys: tuple = ()     # (clave del título, clave del detalle, variables, clave del arreglo): se traducen al mostrar


def _has(installed: set[str], name: str) -> bool:
    return name in installed or f"{name}:latest" in installed


def check_setup(cfg: dict, torch: dict | None = None, installed: set[str] | None = None) -> list[Step]:
    """Los pasos necesarios, en orden. `installed` (modelos de Ollama) se consulta si no se da; `torch` es el informe de
    PyTorch (versión y CUDA) cuando ya se conoce; si no, solo se mira si está instalado (sin importarlo, que tarda)."""
    steps: list[Step] = []
    if installed is None:
        try:
            installed = {m.model for m in get_client(cfg).list().models}
        except Exception:
            installed = None
    if installed is None:
        steps.append(Step(t("fr.ollama"), False, t("fr.ollama_down"), t("fr.ollama_down_fix"), True,
                          ("fr.ollama", "fr.ollama_down", {}, "fr.ollama_down_fix")))
        installed = set()
    else:
        steps.append(Step(t("fr.ollama"), True, t("fr.ollama_ok", n=len(installed)), essential=True,
                          keys=("fr.ollama", "fr.ollama_ok", {"n": len(installed)}, "")))

    chat_models = [m for m in CHAT_MODELS if not is_vision(m) and _has(installed, m)]
    steps.append(Step(t("fr.chat"), bool(chat_models), ", ".join(chat_models) if chat_models else t("fr.none"),
                      t("fr.pull_fix", model=DEFAULT_MODEL), True,
                      ("fr.chat", "" if chat_models else "fr.none", {"raw": ", ".join(chat_models)}, "fr.pull_fix", {"model": DEFAULT_MODEL})))
    has_v = _has(installed, VISION_MODEL)
    steps.append(Step(t("fr.vision"), has_v, VISION_MODEL if has_v else t("fr.not_installed"),
                      t("fr.pull_fix", model=VISION_MODEL),
                      keys=("fr.vision", "" if has_v else "fr.not_installed", {"raw": VISION_MODEL}, "fr.pull_fix", {"model": VISION_MODEL})))
    has_e = _has(installed, EMBED_MODEL)
    steps.append(Step(t("fr.embed"), has_e, EMBED_MODEL if has_e else t("fr.embed_missing"),
                      t("fr.pull_fix", model=EMBED_MODEL),
                      keys=("fr.embed", "" if has_e else "fr.embed_missing", {"raw": EMBED_MODEL}, "fr.pull_fix", {"model": EMBED_MODEL})))

    if torch is not None and "error" not in torch:
        ok = bool(torch.get("cuda"))
        dk = "fr.torch_cuda_ok" if ok else "fr.torch_cuda_no"
        steps.append(Step(t("fr.torch_cuda"), ok, t(dk, version=torch.get("version")), t("fr.torch_cuda_fix"),
                          keys=("fr.torch_cuda", dk, {"version": torch.get("version")}, "fr.torch_cuda_fix")))
    else:
        present = importlib.util.find_spec("torch") is not None
        dk = "fr.torch_present" if present else "fr.torch_absent"
        steps.append(Step(t("fr.torch"), present, t(dk), t("fr.torch_fix"), keys=("fr.torch", dk, {}, "fr.torch_fix")))
    return steps


def essentials_missing(steps: list[Step]) -> list[Step]:
    return [s for s in steps if s.essential and not s.ok]


def _resolve(s: Step) -> tuple[str, str, str]:
    """Título, detalle y arreglo en el idioma activo (los pasos se calculan una vez y se muestran en cualquier idioma)."""
    if not s.keys:
        return s.title, s.detail, s.fix
    title_k, detail_k, vars_, fix_k, *rest = (*s.keys, {}) if len(s.keys) == 4 else s.keys
    fix_vars = rest[0] if rest else {}
    raw = vars_.get("raw") if isinstance(vars_, dict) else None
    detail = (raw if not detail_k and raw else t(detail_k, **{k: v for k, v in vars_.items() if k != "raw"})) if (detail_k or raw) else s.detail
    return t(title_k), detail, (t(fix_k, **fix_vars) if fix_k else s.fix)


def format_steps(steps: list[Step]) -> str:
    lines = []
    for s in steps:
        title, detail, fix = _resolve(s)
        lines.append(f"{'[OK]' if s.ok else '[!]' if s.essential else '[ ]'} {title}: {detail}")
        if not s.ok and fix:
            lines.append(f"    -> {fix}")
    return "\n".join(lines)
