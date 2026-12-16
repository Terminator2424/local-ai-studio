"""Idioma de la interfaz: mismas claves y variables en español e inglés, sin emojis, claves usadas que existen y respaldos."""
import ast
import os
import re
import string
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_ai_studio.core import i18n
from local_ai_studio.core import model_catalog as mc
from local_ai_studio.core.locales import en, es

EMOJI = re.compile("[\U0001F000-\U0001FAFF\uFE0F]")
KEY = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
SRC = Path(__file__).resolve().parent.parent / "local_ai_studio"


def variables(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def used_keys() -> dict[str, str]:
    """Claves literales pasadas a t("...") en todo el código -> archivo donde se usan."""
    keys: dict[str, str] = {}
    for path in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "t" and node.args:
                arg = node.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    keys.setdefault(arg.value, path.name)
    return keys


class TestCatalogos(unittest.TestCase):
    def test_mismas_claves_en_los_dos_idiomas(self):
        self.assertEqual(set(es.STRINGS) - set(en.STRINGS), set(), "faltan en inglés")
        self.assertEqual(set(en.STRINGS) - set(es.STRINGS), set(), "sobran en inglés")

    def test_mismas_variables_en_los_dos_idiomas(self):
        for key, text in es.STRINGS.items():
            self.assertEqual(variables(text), variables(en.STRINGS[key]), key)

    def test_sin_vacios_ni_emojis_y_claves_bien_formadas(self):
        for catalog in (es.STRINGS, en.STRINGS):
            for key, text in catalog.items():
                self.assertRegex(key, KEY)
                self.assertTrue(text.strip(), f"{key} está vacío")
                self.assertIsNone(EMOJI.search(text), f"{key} lleva emojis")

    def test_todas_las_claves_que_usa_el_codigo_existen(self):
        for key, where in used_keys().items():
            self.assertIn(key, es.STRINGS, f"{where} usa la clave {key} y no existe")

    def test_claves_dinamicas_del_gestor_y_del_menu(self):
        for page in ("pdf", "docs", "chat", "study", "gen", "edit", "audio", "settings"):
            self.assertIn(f"nav.{page}", es.STRINGS)
        for tier in ("minimo", "recomendado", "completo"):
            for prefix in ("models.seg.", "models.info.", "models.tier."):
                self.assertIn(prefix + tier, es.STRINGS)
        for key in ("models.seg.custom", "models.info.custom", "models.tier.extras", "models.status.queued", "models.status.downloading"):
            self.assertIn(key, es.STRINGS)

    def test_cada_modelo_del_gestor_tiene_descripcion(self):
        from local_ai_studio.ui import model_manager
        for item in model_manager.build_items():
            self.assertIn("models.purpose." + mc.i18n_key(item.key), es.STRINGS, item.key)


class TestIdioma(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(i18n, "pref_file", return_value=Path(self.tmp.name) / "idioma.txt")
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict("os.environ")
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("LOCAL_AI_STUDIO_LANG", None)
        i18n.set_language("es", save=False)
        self.addCleanup(i18n.set_language, "es", False)

    def test_cambia_de_idioma_y_formatea(self):
        self.assertEqual(i18n.t("common.cancel"), "Cancelar")
        i18n.set_language("en")
        self.assertEqual(i18n.t("common.cancel"), "Cancel")
        self.assertEqual(i18n.t("common.selected", n=3), "3 selected")

    def test_respaldos(self):
        self.assertEqual(i18n.t("no.existe"), "no.existe")
        with mock.patch.dict(i18n._CATALOGS["en"]):
            del i18n._CATALOGS["en"]["common.cancel"]
            i18n.set_language("en", save=False)
            self.assertEqual(i18n.t("common.cancel"), "Cancelar")      # falta en inglés: sale en español
        i18n.set_language("es", save=False)
        self.assertEqual(i18n.t("common.selected"), "{n} seleccionados")    # sin la variable: no se rompe

    def test_codigo_invalido_vuelve_al_por_defecto(self):
        i18n.set_language("en", save=False)
        self.assertEqual(i18n.set_language("zz", save=False), i18n.DEFAULT)

    def test_se_guarda_y_se_recupera(self):
        i18n.set_language("en")
        self.assertEqual(i18n.pref_file().read_text(encoding="utf-8"), "en")
        i18n.set_language("es", save=False)
        self.assertEqual(i18n.load(), "en")

    def test_sin_archivo_usa_el_idioma_del_sistema(self):
        with mock.patch.object(i18n, "system_language", return_value="en"):
            self.assertEqual(i18n.load(), "en")

    def test_el_entorno_fuerza_el_idioma(self):
        i18n.set_language("en")
        with mock.patch.dict("os.environ", {"LOCAL_AI_STUDIO_LANG": "es"}):
            self.assertEqual(i18n.load(), "es")
        with mock.patch.dict("os.environ", {"LOCAL_AI_STUDIO_LANG": "zz"}):
            self.assertEqual(i18n.load(), "en")                  # valor inválido: se ignora

    def test_avisa_una_sola_vez_por_cambio(self):
        calls = []
        i18n.on_change(calls.append)
        self.addCleanup(i18n.off_change, calls.append)
        i18n.set_language("en", save=False)
        i18n.set_language("en", save=False)
        self.assertEqual(calls, ["en"])


if __name__ == "__main__":
    unittest.main()
