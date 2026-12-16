"""Iconos de la interfaz: todos se dibujan, no están vacíos y caben en su rejilla."""
import unittest

from local_ai_studio.ui import icons


class TestIconos(unittest.TestCase):
    def test_todos_los_iconos_se_dibujan(self):
        for name in icons.DRAW:
            img = icons.render(name, "#000000", 40)
            self.assertEqual(img.size, (40, 40))
            self.assertIsNotNone(img.getbbox(), f"{name} salió vacío")

    def test_el_menu_tiene_icono_para_cada_pagina(self):
        from local_ai_studio.ui.app import NAV_ICONS, PAGES
        self.assertEqual(set(NAV_ICONS), set(PAGES))
        for icon_name in NAV_ICONS.values():
            self.assertIn(icon_name, icons.DRAW)


if __name__ == "__main__":
    unittest.main()
