"""Idioma de la interfaz (español e inglés): t("clave", nombre=valor) con respaldo en español.

El idioma elegido se guarda en idioma.txt (dentro de la carpeta de datos). Si no hay ninguno guardado se usa el del sistema.
La variable LOCAL_AI_STUDIO_LANG (es o en) lo fuerza: la usan las pruebas para no depender del Windows donde corren.
Los textos viven en core/locales/es.py y en.py; un test comprueba que los dos idiomas tienen las mismas claves y variables.
"""
from __future__ import annotations

import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path

from . import paths
from .locales import en as _en
from .locales import es as _es

log = logging.getLogger(__name__)

LANGUAGES = {"es": "Español", "en": "English"}
DEFAULT = "es"
_CATALOGS: dict[str, dict[str, str]] = {"es": _es.STRINGS, "en": _en.STRINGS}
_lang = DEFAULT
_listeners: list[Callable[[str], None]] = []


def pref_file() -> Path:
    return paths.BASE_DIR / "idioma.txt"


def system_language() -> str:
    """Español si Windows está en español; inglés en cualquier otro idioma."""
    if sys.platform == "win32":
        try:
            import ctypes
            primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
            return "es" if primary == 0x0A else "en"
        except Exception:
            log.debug("No se pudo leer el idioma de Windows", exc_info=True)
    return DEFAULT


def current() -> str:
    return _lang


def set_language(code: str, save: bool = True) -> str:
    """Cambia el idioma, lo guarda y avisa a quien escuche (para repintar la interfaz)."""
    global _lang
    if code not in LANGUAGES:
        code = DEFAULT
    changed = code != _lang
    _lang = code
    if save:
        try:
            pref_file().write_text(code, encoding="utf-8")
        except OSError:
            log.warning("No se pudo guardar el idioma", exc_info=True)
    if changed:
        for callback in list(_listeners):
            try:
                callback(code)
            except Exception:
                log.exception("Error al avisar del cambio de idioma")
    return _lang


def load() -> str:
    """Idioma forzado por entorno, el guardado o, si no hay, el del sistema."""
    forced = os.environ.get("LOCAL_AI_STUDIO_LANG", "").strip().lower()
    if forced in LANGUAGES:
        return set_language(forced, save=False)
    try:
        saved = pref_file().read_text(encoding="utf-8").strip().lower()
    except OSError:
        saved = ""
    return set_language(saved if saved in LANGUAGES else system_language(), save=False)


def on_change(callback: Callable[[str], None]) -> None:
    _listeners.append(callback)


def off_change(callback: Callable[[str], None]) -> None:
    if callback in _listeners:
        _listeners.remove(callback)


def t(key: str, **values: object) -> str:
    """Texto de la interfaz en el idioma activo (si falta en inglés, sale en español; si falta en ambos, la clave)."""
    text = _CATALOGS[_lang].get(key) or _CATALOGS[DEFAULT].get(key)
    if text is None:
        log.warning("Falta el texto «%s»", key)
        return key
    if values:
        try:
            return text.format(**values)
        except (KeyError, IndexError, ValueError):
            log.warning("El texto «%s» no admite estas variables: %s", key, sorted(values))
    return text
