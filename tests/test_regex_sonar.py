"""Las regex señaladas por SonarCloud se sustituyeron por código lineal: mismo resultado y sin coste cuadrático."""
import time
import unittest

from local_ai_studio.pdf import scrub, summarizer


class TestSinCosteCuadratico(unittest.TestCase):
    def test_tidy_spaces_conserva_el_resultado(self):
        f = summarizer._tidy_spaces
        self.assertEqual(f("hola  ,  mundo ."), "hola, mundo.")
        self.assertEqual(f("  uno   dos "), "uno dos")
        self.assertEqual(f("a\nb"), "a\nb")

    def test_citas_se_quitan_con_su_espacio_previo(self):
        f = summarizer._NoteBlocks._strip_cites
        self.assertEqual(f("Dato clave (p. 3) y más (págs. 4-5)."), "Dato clave y más.")
        self.assertEqual(f("sin citas"), "sin citas")

    def test_etiquetas_de_seccion(self):
        m = scrub._LABEL_RE.match
        self.assertTrue(m("### Datos"))
        self.assertTrue(m("- **Fórmulas:**  "))
        self.assertIsNone(m("### "))
        self.assertIsNone(m("texto normal"))

    def test_rachas_largas_de_espacios_son_lineales(self):
        inicio = time.perf_counter()
        summarizer._tidy_spaces(" " * 200_000 + "x")
        summarizer._NoteBlocks._strip_cites(" " * 200_000)
        scrub._LABEL_RE.match(" " * 200_000)
        self.assertLess(time.perf_counter() - inicio, 2.0)


if __name__ == "__main__":
    unittest.main()
