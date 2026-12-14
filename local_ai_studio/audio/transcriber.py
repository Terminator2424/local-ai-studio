"""Transcripción local de audio y vídeo con faster-whisper (Whisper). El audio no sale del equipo."""
from __future__ import annotations

import gc
import importlib.util
import logging
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".mp4", ".mkv", ".webm", ".ogg", ".flac", ".aac", ".mov")
WHISPER_REPO = "Systran/faster-whisper-small"


def default_device() -> str:
    """«cuda» si CTranslate2 ve una GPU NVIDIA; si no (o si la librería no está), «cpu»."""
    try:
        import ctranslate2
        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:
        return "cpu"


def validate_audio_path(path: str | Path) -> Path:
    """El archivo lo elige el usuario en el diálogo del sistema: basta con que exista y sea de audio o vídeo."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise ValueError("El archivo no existe o no es un archivo.")
    if p.suffix.lower() not in AUDIO_EXTENSIONS:
        raise ValueError(f"Formato no admitido: {p.suffix or 'sin extensión'}. Usa uno de: {', '.join(AUDIO_EXTENSIONS)}.")
    return p


def download_command(model_dir: str | Path) -> str:
    """Comando de PowerShell (desde la carpeta del proyecto) que baja el modelo de Whisper una sola vez."""
    return (".\\venv\\Scripts\\python.exe -c \"from huggingface_hub import snapshot_download; "
            f"snapshot_download('{WHISPER_REPO}', local_dir=r'{model_dir}')\"")


def _stamp(seconds: float) -> str:
    mins, secs = divmod(int(seconds), 60)
    hours, mins = divmod(mins, 60)
    return f"[{hours:02d}:{mins:02d}:{secs:02d}]" if hours else f"[{mins:02d}:{secs:02d}]"


@dataclass
class TranscribeResult:
    text: str
    language: str
    duration: float


class AudioTranscriber:
    def __init__(self, model_size: str = "small", device: str = "cuda"):
        self.model_size = model_size
        self.device = device
        self.compute_type = "float16" if device == "cuda" else "int8"
        self._model: Any = None

    def model_missing(self) -> bool:
        ruta = Path(self.model_size)
        return ruta.is_absolute() and not ruta.is_dir()

    def can_download_model(self) -> bool:
        """La librería está pero falta el modelo: se puede arreglar con download_command."""
        return self.model_missing() and importlib.util.find_spec("faster_whisper") is not None

    def availability(self) -> str | None:
        """None si todo está listo; si no, el motivo con lo que hay que hacer."""
        if importlib.util.find_spec("faster_whisper") is None:
            if getattr(sys, "frozen", False):
                return "La transcripción de audio no viene en el instalador. Usa la instalación completa (instalar.bat y run.bat)."
            return "Falta la librería faster-whisper. Instálala con: python -m pip install -r requirements.txt"
        if self.model_missing():
            return "Falta el modelo de Whisper (unos 500 MB). Hay que descargarlo una sola vez."
        return None

    def status_code(self) -> str:
        """«ok», «frozen» (instalador sin Whisper), «no_lib» o «no_model»."""
        if importlib.util.find_spec("faster_whisper") is None:
            return "frozen" if getattr(sys, "frozen", False) else "no_lib"
        return "no_model" if self.model_missing() else "ok"

    def load_model(self):
        """Carga el modelo en memoria (solo la primera vez)."""
        if self._model is None:
            problem = self.availability()
            if problem:
                if self.can_download_model():
                    problem += "\nEn PowerShell, desde la carpeta del proyecto:\n" + download_command(self.model_size)
                raise RuntimeError(problem)
            from faster_whisper import WhisperModel
            log.info("Cargando modelo Whisper %s en %s...", self.model_size, self.device)
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                local_files_only=True,       # seguridad: no intenta descargar nada de internet
            )
        return self._model

    def unload(self) -> None:
        """Libera el modelo (y su memoria de vídeo) al terminar; el siguiente trabajo lo vuelve a cargar."""
        self._model = None
        gc.collect()

    def transcribe(self, audio_path: str | Path, cancel_event: threading.Event | None = None,
                   on_text: Callable[[str], None] | None = None,
                   on_progress: Callable[[float], None] | None = None) -> TranscribeResult:
        safe_path = validate_audio_path(audio_path)
        model = self.load_model()
        segments, info = model.transcribe(str(safe_path), beam_size=5, language=None)   # idioma automático

        parts: list[str] = []
        for segment in segments:
            if cancel_event and cancel_event.is_set():
                log.warning("Transcripción cancelada por el usuario.")
                break
            line = f"{_stamp(segment.start)} {segment.text.strip()}"
            parts.append(line)
            if on_text:
                on_text(line + "\n")
            if on_progress and info.duration:
                on_progress(min(1.0, segment.end / info.duration))
        return TranscribeResult(text="\n".join(parts).strip(), language=info.language, duration=info.duration)
