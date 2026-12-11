import logging
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

# --- SEGURIDAD: Validación de rutas ---
def _is_safe_path(path: str | Path, base_dir: str | Path) -> bool:
    try:
        path_obj = Path(path).resolve()
        base_dir_obj = Path(base_dir).resolve()
        return base_dir_obj in path_obj.parents or path_obj == base_dir_obj
    except Exception:
        return False

def _validate_audio_path(path: str | Path) -> Path:
    base_dir = Path.home()
    if not _is_safe_path(path, base_dir):
        raise ValueError("Acceso denegado: El archivo de audio está fuera del directorio permitido.")
    return Path(path).resolve()
# --------------------------------------

log = logging.getLogger(__name__)


def default_device() -> str:
    """«cuda» si CTranslate2 ve una GPU NVIDIA; si no (o si la librería no está), «cpu»."""
    try:
        import ctranslate2
        return "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
    except Exception:
        return "cpu"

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
        self._model = None

    def load_model(self):
        """Carga el modelo en memoria (solo la primera vez)."""
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                if getattr(sys, "frozen", False):
                    raise RuntimeError(
                        "La transcripción de audio no viene en el instalador. Usa la instalación completa (instalar.bat y run.bat).") from exc
                raise RuntimeError(
                    "Falta la librería faster-whisper. Instálala con: python -m pip install -r requirements.txt") from exc
            ruta = Path(self.model_size)
            if ruta.is_absolute() and not ruta.is_dir():
                raise RuntimeError(
                    "Falta el modelo de Whisper. Descárgalo una vez con este comando, desde la carpeta del proyecto:\n"
                    f'venv\\Scripts\\hf download Systran/faster-whisper-small --local-dir "{ruta}"')
            log.info(f"Cargando modelo Whisper {self.model_size} en {self.device}...")
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                local_files_only=True # Seguridad: No intenta descargar nada de internet
            )
        return self._model

    def transcribe(self, audio_path: str | Path, cancel_event: threading.Event | None = None, on_text=None) -> TranscribeResult:

        # ESCUDO DE SEGURIDAD
        safe_path = _validate_audio_path(audio_path)

        model = self.load_model()

        segments, info = model.transcribe(
            str(safe_path),
            beam_size=5,
            language=None  # Auto-detectar idioma
        )

        text_parts = []
        for segment in segments:
            if cancel_event and cancel_event.is_set():
                log.warning("Transcripción cancelada por el usuario.")
                break

            # --- LÓGICA DE TIMESTAMPS ---
            start_sec = int(segment.start)
            mins, secs = divmod(start_sec, 60)
            hours, mins = divmod(mins, 60)

            if hours > 0:
                timestamp = f"[{hours:02d}:{mins:02d}:{secs:02d}]"
            else:
                timestamp = f"[{mins:02d}:{secs:02d}]"

            formatted_text = f"{timestamp} {segment.text.strip()}"
            text_parts.append(formatted_text)

            if on_text:
                on_text(formatted_text + "\n")

        return TranscribeResult(
            text="\n".join(text_parts).strip(),
            language=info.language,
            duration=info.duration
        )
