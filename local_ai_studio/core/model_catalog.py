"""Catálogo de modelos de Ollama que la aplicación recomienda, con su tamaño y los paquetes mínimo, recomendado y completo.

Solo lógica pura (sin interfaz ni red): la ventana de descargas vive en ui/model_manager.py.
Los tamaños son los que muestra `ollama list` (1 GB = 10^9 bytes).
"""
from __future__ import annotations

import os
import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

TIERS = ("minimo", "recomendado", "completo")
SPACE_MARGIN_GB = 1.5            # holgura para manifiestos, caché temporal y el propio sistema


@dataclass(frozen=True)
class CatalogModel:
    name: str
    title: str
    purpose: str
    size_gb: float
    tier: str


CATALOG: tuple[CatalogModel, ...] = (
    CatalogModel("llama3.1:8b", "Llama 3.1 8B", "Chat y asistente general", 4.9, "minimo"),
    CatalogModel("nomic-embed-text", "Nomic Embed", "Buscar en tus documentos", 0.274, "minimo"),
    CatalogModel("qwen2.5:7b", "Qwen 2.5 7B", "Resúmenes de PDF y estudio", 4.7, "recomendado"),
    CatalogModel("qwen2.5vl:7b", "Qwen 2.5 VL 7B", "Ver imágenes, fórmulas y gráficos", 6.0, "recomendado"),
    CatalogModel("gemma2:9b", "Gemma 2 9B", "Alternativa para redactar", 5.4, "completo"),
    CatalogModel("mistral:7b", "Mistral 7B", "Alternativa rápida para chatear", 4.4, "completo"),
    CatalogModel("qwen2.5-coder:7b", "Qwen 2.5 Coder 7B", "Ayuda con programación", 4.7, "completo"),
)

TIER_HEADINGS = {
    "minimo": "Imprescindibles",
    "recomendado": "Recomendados",
    "completo": "Opcionales",
}
PRESET_LABELS = {"minimo": "Mínimo", "recomendado": "Recomendado", "completo": "Completo"}
PRESET_INFO = {
    "minimo": "Chat y preguntas a tus documentos. Lo justo para empezar.",
    "recomendado": "Lo anterior, más resúmenes de PDF con fórmulas y ver imágenes. Pensado para una GPU de 8 GB.",
    "completo": "Todos los modelos, incluidos los alternativos y el de programación y, en la instalación completa, Stable Diffusion y Whisper.",
    "custom": "Marca los modelos que quieras.",
}


def normalize(name: str) -> str:
    """Nombre canónico de Ollama: sin mayúsculas y siempre con etiqueta («nomic-embed-text» -> «nomic-embed-text:latest»)."""
    name = name.strip().lower()
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def models_in_tier(tier: str) -> list[CatalogModel]:
    return [m for m in CATALOG if m.tier == tier]


def preset_models(preset: str) -> list[CatalogModel]:
    """Modelos de un paquete; cada paquete incluye los anteriores."""
    if preset not in TIERS:
        raise KeyError(preset)
    limit = TIERS.index(preset)
    return [m for m in CATALOG if TIERS.index(m.tier) <= limit]


def is_installed(name: str, installed: Iterable[str]) -> bool:
    return normalize(name) in {normalize(n) for n in installed}


def pending(models: Iterable[CatalogModel], installed: Iterable[str]) -> list[CatalogModel]:
    have = {normalize(n) for n in installed}
    return [m for m in models if normalize(m.name) not in have]


def total_gb(models: Iterable[CatalogModel]) -> float:
    return round(sum(m.size_gb for m in models), 2)


def human_size(gb: float) -> str:
    if gb < 1:
        return f"{round(gb * 1000)} MB"
    return f"{gb:.1f} GB"


def models_dir() -> Path:
    """Carpeta donde Ollama guarda los modelos (OLLAMA_MODELS o ~/.ollama)."""
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama"


def free_gb(path: Path | None = None) -> float:
    """Espacio libre del disco donde van los modelos (sube hasta una carpeta que exista)."""
    p = (path or models_dir()).resolve()
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(p).free / 1e9


def space_check(need_gb: float, free: float) -> tuple[bool, float]:
    """(cabe, GB que faltan) contando una holgura de seguridad."""
    if need_gb <= 0:
        return True, 0.0          # nada que descargar: no hace falta espacio
    missing = need_gb + SPACE_MARGIN_GB - free
    return missing <= 0, max(0.0, round(missing, 1))


def dir_size(path: Path | str) -> int:
    """Bytes de todos los archivos bajo una carpeta (incluidas las descargas a medias); 0 si no existe."""
    total = 0
    stack = [str(path)]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
        except OSError:
            continue
    return total


def same_drive(a: Path | str, b: Path | str) -> bool:
    """¿Las dos rutas están en la misma unidad de disco?"""
    return Path(a).resolve().anchor.lower() == Path(b).resolve().anchor.lower()


def i18n_key(name: str) -> str:
    """Parte final de la clave de traducción de un modelo («qwen2.5:7b» -> «qwen2_5_7b»)."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
