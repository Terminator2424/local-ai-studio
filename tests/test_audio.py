"""Transcripción de audio: validación de rutas, disponibilidad del modelo y marcas de tiempo."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_ai_studio.audio import transcriber as tr


class TestAudio(unittest.TestCase):
    def test_validacion_de_ruta_acepta_cualquier_carpeta_pero_solo_audio_o_video(self):
        with tempfile.TemporaryDirectory() as d:
            bueno = Path(d) / "clase.MP3"
            bueno.write_bytes(b"x")
            self.assertEqual(tr.validate_audio_path(bueno), bueno.resolve())
            malo = Path(d) / "programa.exe"
            malo.write_bytes(b"x")
            with self.assertRaises(ValueError):
                tr.validate_audio_path(malo)
            with self.assertRaises(ValueError):
                tr.validate_audio_path(Path(d) / "no_existe.mp3")

    def test_disponibilidad_explica_que_falta(self):
        with tempfile.TemporaryDirectory() as d:
            sin_modelo = tr.AudioTranscriber(model_size=str(Path(d) / "no" / "existe"))
            with mock.patch("local_ai_studio.audio.transcriber.importlib.util.find_spec", return_value=object()):
                self.assertIn("modelo de Whisper", sin_modelo.availability())
                self.assertTrue(sin_modelo.can_download_model())
                self.assertIsNone(tr.AudioTranscriber(model_size=d).availability())
            with mock.patch("local_ai_studio.audio.transcriber.importlib.util.find_spec", return_value=None):
                self.assertIn("faster-whisper", sin_modelo.availability())
                self.assertFalse(sin_modelo.can_download_model())

    def test_cargar_sin_modelo_da_el_comando_exacto(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "faster-whisper-small"
            with mock.patch("local_ai_studio.audio.transcriber.importlib.util.find_spec", return_value=object()):
                with self.assertRaises(RuntimeError) as ctx:
                    tr.AudioTranscriber(model_size=str(ruta)).load_model()
            self.assertIn("snapshot_download", str(ctx.exception))
            self.assertIn(str(ruta), str(ctx.exception))

    def test_codigo_de_estado(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "x" / "y"
            with mock.patch("local_ai_studio.audio.transcriber.importlib.util.find_spec", return_value=object()):
                self.assertEqual(tr.AudioTranscriber(model_size=str(ruta)).status_code(), "no_model")
                self.assertEqual(tr.AudioTranscriber(model_size=d).status_code(), "ok")
            with mock.patch("local_ai_studio.audio.transcriber.importlib.util.find_spec", return_value=None):
                self.assertEqual(tr.AudioTranscriber(model_size=d).status_code(), "no_lib")
                with mock.patch.object(tr.sys, "frozen", True, create=True):
                    self.assertEqual(tr.AudioTranscriber(model_size=d).status_code(), "frozen")

    def test_comando_de_descarga(self):
        cmd = tr.download_command("C:\\datos\\modelo")
        self.assertIn("Systran/faster-whisper-small", cmd)
        self.assertIn("C:\\datos\\modelo", cmd)

    def test_marcas_de_tiempo(self):
        self.assertEqual(tr._stamp(75), "[01:15]")
        self.assertEqual(tr._stamp(3725), "[01:02:05]")


if __name__ == "__main__":
    unittest.main()
