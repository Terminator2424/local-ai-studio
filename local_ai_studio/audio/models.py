"""Catálogo y descarga del modelo de Whisper (faster-whisper) para «Transcribir audio».

Mismas garantías que images/models.py:
- La revisión del repositorio está fijada (commit exacto) y cada peso grande tiene su SHA-256 fijado aquí:
  si el archivo descargado no coincide, se borra y se avisa.
- Las descargas solo ocurren cuando el usuario lo confirma en la interfaz (download() no se llama sola).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..core.netguard import allow_network
from ..core.paths import BASE_DIR
from ..core.textutil import sha256_file

log = logging.getLogger(__name__)

MODELS_DIR = BASE_DIR / "models"


@dataclass(frozen=True)
class AudioModel:
    key: str
    title: str
    repo: str
    revision: str                     # commit exacto del repositorio
    license: str
    dir_name: str                     # carpeta dentro de models/
    files: dict = field(default_factory=dict)       # ruta -> sha256 (vacío = archivo pequeño sin hash fijado)
    size_mb: int = 0                  # tamaño aproximado de la descarga

    @property
    def dir(self) -> Path:
        return MODELS_DIR / self.dir_name


WHISPER = AudioModel(
    key="whisper-small", title="Whisper small (faster-whisper)", repo="Systran/faster-whisper-small",
    revision="536b0662742c02347bc0e980a01041f333bce120", license="MIT", dir_name="faster-whisper-small", size_mb=486,
    files={
        "config.json": "",
        "model.bin": "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
        "tokenizer.json": "",
        "vocabulary.txt": "",
    })


class HashMismatch(RuntimeError):
    pass


def is_installed(model: AudioModel = WHISPER) -> bool:
    """Instalado = todos los archivos del catálogo existen (la integridad se comprueba al descargar)."""
    return all((model.dir / rel).is_file() for rel in model.files)


def verify(model: AudioModel = WHISPER, progress: Callable[[str], None] | None = None) -> list[str]:
    """Comprueba el SHA-256 de cada peso. Devuelve la lista de archivos que NO coinciden (vacía = todo bien)."""
    bad = []
    for rel, want in model.files.items():
        if not want:
            continue
        f = model.dir / rel
        if progress:
            progress(f"Comprobando {rel}…")
        if not f.is_file() or sha256_file(f) != want:
            bad.append(rel)
    return bad


def download(progress: Callable[[str], None] | None = None, model: AudioModel = WHISPER) -> Path:
    """Descarga el modelo (SOLO tras la confirmación del usuario) y verifica los hashes."""
    from huggingface_hub import hf_hub_download
    model.dir.mkdir(parents=True, exist_ok=True)
    with allow_network(f"descarga confirmada de {model.repo}"):
        return _download_files(model, hf_hub_download, progress)


def _download_files(model: AudioModel, hf_hub_download, progress) -> Path:
    for rel in model.files:
        dest = model.dir / rel
        want = model.files[rel]
        if dest.is_file() and (not want or sha256_file(dest) == want):
            continue
        if progress:
            progress(f"Descargando {rel}…")
        got = Path(hf_hub_download(model.repo, rel, revision=model.revision, local_dir=str(model.dir)))
        if want and sha256_file(got) != want:
            got.unlink(missing_ok=True)
            raise HashMismatch(f"El archivo {rel} descargado no coincide con el hash esperado; se ha borrado.")
    if progress:
        progress("Listo: hashes verificados.")
    return model.dir
