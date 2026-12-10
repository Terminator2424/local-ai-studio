"""Resultado de una confirmación, compartido entre el hilo del agente (espera) y el de la interfaz (responde)."""
from __future__ import annotations

import threading
from dataclasses import dataclass, field


@dataclass
class ConfirmSlot:
    ok: bool = False
    ev: threading.Event = field(default_factory=threading.Event)
