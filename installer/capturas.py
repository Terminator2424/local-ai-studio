"""Genera las capturas nuevas de docs/img con datos temporales (no toca tus resúmenes ni tus chats).

Por defecto crea solo modelos.png e instalador.png y no sobrescribe nada. Con --todo también rehace chat.png y ajustes.png.
Uso, desde la carpeta del proyecto:  venv\\Scripts\\python.exe installer\\capturas.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ["LOCAL_AI_STUDIO_HOME"] = tempfile.mkdtemp(prefix="las_capturas_")
os.environ["LOCAL_AI_STUDIO_SKIP_FIRSTRUN"] = "1"
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageGrab  # noqa: E402

from local_ai_studio.ui.app import StudioApp  # noqa: E402
from local_ai_studio.ui.model_manager import open_manager  # noqa: E402

OUT = ROOT / "docs" / "img"


def pump(win, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        win.update()
        time.sleep(0.05)


def grab(win, name: str) -> bool:
    pump(win, 0.6)
    x, y = win.winfo_rootx(), win.winfo_rooty()
    img = ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height()))
    low, high = img.convert("L").getextrema()
    if high - low < 30:
        print(f"[AVISO] {name}: la captura salió en blanco, no se guarda")
        return False
    img.save(OUT / name)
    print(f"[ok] docs/img/{name} ({img.width}x{img.height})")
    return True


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    app = StudioApp()
    app.geometry("1180x780+40+30")
    app.attributes("-topmost", True)
    try:
        pump(app, 1.5)
        if "--todo" in sys.argv:
            for key, name, wait in (("chat", "chat.png", 2.0), ("settings", "ajustes.png", 6.0)):
                app.show(key)
                pump(app, wait)
                grab(app, name)
        manager = open_manager(app, app.cfg)
        manager.geometry("740x780+300+30")
        manager.attributes("-topmost", True)
        pump(app, 3.5)
        grab(manager, "modelos.png")
        manager._close()
        pump(app, 0.3)
    finally:
        app.destroy()
    wizard = ROOT / "installer" / "assets" / "wizard_328.bmp"
    if wizard.is_file():
        Image.open(wizard).save(OUT / "instalador.png")
        print("[ok] docs/img/instalador.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
