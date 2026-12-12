"""Gestor de modelos (imágenes y audio): catálogo de Whisper, descarga verificada y utilidades de espacio en disco."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from local_ai_studio.audio import models as am
from local_ai_studio.core import model_catalog as mc


def _fake_download(contents):
    def fake(repo, rel, revision, local_dir):
        p = Path(local_dir) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(contents[rel])
        return str(p)
    return fake


class TestWhisper(unittest.TestCase):
    def test_catalogo_fijado(self):
        w = am.WHISPER
        self.assertRegex(w.revision, r"^[0-9a-f]{40}$")
        self.assertRegex(w.files["model.bin"], r"^[0-9a-f]{64}$")
        self.assertGreater(w.size_mb, 100)

    def test_no_esta_instalado_en_una_carpeta_vacia(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(am, "MODELS_DIR", Path(d)):
            self.assertFalse(am.is_installed())

    def test_descarga_correcta(self):
        data = {"a.bin": b"hola", "b.json": b"{}"}
        model = am.AudioModel(key="t", title="T", repo="x/y", revision="0" * 40, license="MIT", dir_name="tmodel",
                              files={"a.bin": hashlib.sha256(data["a.bin"]).hexdigest(), "b.json": ""}, size_mb=1)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(am, "MODELS_DIR", Path(d)):
            self.assertFalse(am.is_installed(model))
            am._download_files(model, _fake_download(data), None)
            self.assertTrue(am.is_installed(model))
            self.assertEqual(am.verify(model), [])

    def test_hash_incorrecto_borra_el_archivo(self):
        data = {"a.bin": b"hola"}
        model = am.AudioModel(key="t", title="T", repo="x/y", revision="0" * 40, license="MIT", dir_name="tmodel",
                              files={"a.bin": "f" * 64}, size_mb=1)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(am, "MODELS_DIR", Path(d)):
            with self.assertRaises(am.HashMismatch):
                am._download_files(model, _fake_download(data), None)
            self.assertFalse((Path(d) / "tmodel" / "a.bin").exists())


class TestEspacio(unittest.TestCase):
    def test_tamano_de_carpeta(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "sub").mkdir()
            (root / "a.bin").write_bytes(b"123")
            (root / "sub" / "b.bin").write_bytes(b"12345")
            self.assertEqual(mc.dir_size(root), 8)
            self.assertEqual(mc.dir_size(root / "no_existe"), 0)

    def test_misma_unidad(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(mc.same_drive(d, Path(d) / "otra"))


if __name__ == "__main__":
    unittest.main()
