"""Catálogo de modelos: paquetes, tamaños, nombres de Ollama y espacio en disco."""
import tempfile
import unittest
from pathlib import Path

from local_ai_studio.core import model_catalog as mc


class TestCatalogo(unittest.TestCase):
    def test_nombres_unicos_y_paquetes_acumulativos(self):
        names = [m.name for m in mc.CATALOG]
        self.assertEqual(len(names), len(set(names)))
        mini, rec, full = ({m.name for m in mc.preset_models(p)} for p in mc.TIERS)
        self.assertTrue(mini < rec < full)
        self.assertEqual(full, set(names))

    def test_tamanos_de_los_paquetes(self):
        self.assertEqual(mc.total_gb(mc.preset_models("minimo")), 5.17)
        self.assertEqual(mc.total_gb(mc.preset_models("recomendado")), 15.87)
        self.assertEqual(mc.total_gb(mc.preset_models("completo")), 30.37)

    def test_los_modelos_por_defecto_de_la_app_estan_en_el_catalogo(self):
        names = {m.name for m in mc.preset_models("recomendado")}
        for needed in ("llama3.1:8b", "qwen2.5:7b", "qwen2.5vl:7b", "nomic-embed-text"):
            self.assertIn(needed, names)

    def test_normalizar_y_detectar_instalados(self):
        self.assertEqual(mc.normalize("Nomic-Embed-Text"), "nomic-embed-text:latest")
        self.assertEqual(mc.normalize("llama3.1:8b"), "llama3.1:8b")
        self.assertEqual(mc.normalize("hf.co/usuario/modelo"), "hf.co/usuario/modelo:latest")
        self.assertTrue(mc.is_installed("nomic-embed-text", ["nomic-embed-text:latest"]))
        self.assertFalse(mc.is_installed("llama3.1:8b", ["llama3.1:70b"]))

    def test_pendientes_excluye_lo_instalado(self):
        todo = mc.pending(mc.preset_models("minimo"), ["llama3.1:8b"])
        self.assertEqual([m.name for m in todo], ["nomic-embed-text"])
        self.assertEqual(mc.pending(mc.preset_models("minimo"), ["llama3.1:8b", "nomic-embed-text:latest"]), [])

    def test_formato_de_tamano(self):
        self.assertEqual(mc.human_size(0.274), "274 MB")
        self.assertEqual(mc.human_size(4.9), "4.9 GB")

    def test_comprobacion_de_espacio(self):
        self.assertEqual(mc.space_check(10, 100), (True, 0.0))
        self.assertEqual(mc.space_check(10, 5), (False, 6.5))
        self.assertTrue(mc.space_check(0, 0)[0])

    def test_espacio_libre_sube_hasta_una_carpeta_que_exista(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertGreater(mc.free_gb(Path(d) / "no" / "existe"), 0)

    def test_preset_desconocido(self):
        with self.assertRaises(KeyError):
            mc.preset_models("enorme")


if __name__ == "__main__":
    unittest.main()
